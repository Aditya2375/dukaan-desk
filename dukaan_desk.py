"""Dukaan Desk: an order-to-bill agent for a neighbourhood kirana shop.

A customer sends a WhatsApp-style message ("2 kilo chawal aur 1 maggi udhaar me").
The agent plans a short sequence of tool calls (find item, check stock, quote,
check credit, bill, reply), logs every step, and stops to ask a human before any
risky action (credit over the limit, a very large bill, a new customer asking for
credit, an unexpected payment amount).

Standard library only. No network calls. No LLM calls: the planner is a
deterministic rule-based parser for English and Hinglish. See README.md.
"""
from __future__ import annotations

import copy
import difflib
import json
import os
import re
from datetime import datetime, timedelta
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))

NUM_WORDS = {
    "ek": 1, "one": 1, "do": 2, "two": 2, "teen": 3, "three": 3, "char": 4, "chaar": 4,
    "four": 4, "paanch": 5, "panch": 5, "five": 5, "chhe": 6, "six": 6, "saat": 7,
    "seven": 7, "aath": 8, "eight": 8, "nau": 9, "nine": 9, "das": 10, "ten": 10,
    "half": Fraction(1, 2), "aadha": Fraction(1, 2), "adha": Fraction(1, 2),
    "dedh": Fraction(3, 2), "dhai": Fraction(5, 2),
}
UNIT_ALIASES = {
    "kg": "kg", "kgs": "kg", "kilo": "kg", "kilos": "kg", "g": "g", "gm": "g",
    "gram": "g", "grams": "g", "packet": "packet", "packets": "packet", "pkt": "packet",
    "pkts": "packet", "litre": "litre", "liter": "litre", "ltr": "litre", "l": "litre",
    "ml": "ml", "piece": "piece", "pieces": "piece", "pcs": "piece", "pc": "piece",
    "dozen": "dozen", "darjan": "dozen",
}
FILLERS = {
    "hi", "hello", "namaste", "bhaiya", "bhaiyya", "bhai", "sir", "please", "pls", "plz",
    "chahiye", "chahie", "bhej", "bhejo", "bhijwa", "dena", "de", "dijiye", "send", "want",
    "need", "i", "me", "mein", "main", "ko", "ka", "ki", "ke", "for", "the", "a", "an", "of",
    "some", "bas", "ok", "okay", "thanks", "thank", "you", "aaj", "abhi", "ghar", "order",
    "do", "hai", "h", "mujhe", "humein", "hume", "kal", "subah", "shaam", "total", "bhi", "to",
    "aur", "and", "also", "get", "give", "mera", "meri", "my", "ek", "wala", "wali", "sath",
}
CREDIT_PHRASES = ["udhaar", "udhar", "udhaari", "on credit", "credit", "khate me", "khate mein",
                  "khata", "baad me", "baad mein", "later"]
PAID_PHRASES = ["upi", "gpay", "phonepe", "paytm", "cash", "paid already", "already paid"]
BALANCE_WORDS = ["baaki", "baki", "balance", "outstanding", "hisaab", "hisab", "due", "pending"]
PAYMENT_WORDS = ["paid", "de diya", "de diye", "bhej diya", "bhej diye", "sent", "transferred",
                 "pay kiya", "pay kar diya", "kar diye", "kar diya", "kar di", "jama", "deposited"]


def paise(rupees) -> int:
    return int(round(float(rupees) * 100))


def rupees(p: int) -> str:
    return f"Rs {p / 100:,.2f}".replace(".00", "")


def qty_str(q: Fraction) -> str:
    return str(int(q)) if q.denominator == 1 else f"{float(q):g}"


def tokenize(text: str) -> list[str]:
    text = text.lower()
    text = re.sub(r"(\d)([a-z])", r"\1 \2", text)
    text = re.sub(r"([a-z])(\d)", r"\1 \2", text)
    return re.findall(r"\d+(?:\.\d+)?|[a-z]+(?:-[a-z]+)?", text)


class Shop:
    def __init__(self, catalog_path: str | None = None, clock=None):
        path = catalog_path or os.path.join(HERE, "catalog.json")
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        self.policy = data["policy"]
        self.items = {}
        for it in data["items"]:
            it = dict(it)
            it["price_p"] = paise(it["price"])
            it["stock"] = Fraction(str(it["stock"]))
            self.items[it["sku"]] = it
        self.customers = {}
        for c in data["customers"]:
            self.customers[c["id"]] = {
                "id": c["id"], "name": c["name"], "credit_limit_p": paise(c["credit_limit"]),
                "balance_p": paise(c["balance"]),
            }
        self.clock = clock or datetime.now
        self.bills: list[dict] = []
        self.approvals: dict[int, dict] = {}
        self.outbox: list[dict] = []
        self.ledger: list[dict] = []
        self.trace: list[dict] = []
        self.escalations: list[dict] = []
        self.reorder: dict[str, str] = {}
        self.seen_msgs: dict[str, dict] = {}
        self.recent_texts: dict[tuple, tuple] = {}
        self._bill_seq = 0
        self._appr_seq = 0
        self._cur_msg = ""

    # ------------------------------------------------------------------ tools
    def _log(self, tool: str, args: dict, result):
        self.trace.append({"msg_id": self._cur_msg, "tool": tool, "args": args,
                           "result": result, "at": self.clock().isoformat(timespec="seconds")})

    def tool_find_item(self, phrase: str):
        """Return ('ok', sku) | ('ambiguous', [skus]) | ('unknown', None)."""
        phrase = " ".join(tokenize(phrase))
        if not phrase:
            return ("unknown", None)
        words = phrase.split()
        # 1. exact alias contained in the phrase (longest alias wins)
        best, best_len = {}, 0
        for sku, it in self.items.items():
            for alias in it["aliases"]:
                a = " ".join(tokenize(alias))
                if re.search(rf"\b{re.escape(a)}\b", phrase):
                    best.setdefault(sku, len(a))
                    best[sku] = max(best[sku], len(a))
        if best:
            top = max(best.values())
            skus = [s for s, n in best.items() if n == top]
            res = ("ok", skus[0]) if len(skus) == 1 else ("ambiguous", skus)
            self._log("find_item", {"phrase": phrase}, res)
            return res
        # 2. phrase words are a subset of some alias words (e.g. "oil", "dal", "tel")
        subset = []
        for sku, it in self.items.items():
            for alias in it["aliases"]:
                if set(words) <= set(tokenize(alias)):
                    subset.append(sku)
                    break
        if subset:
            res = ("ok", subset[0]) if len(subset) == 1 else ("ambiguous", subset)
            self._log("find_item", {"phrase": phrase}, res)
            return res
        # 3. fuzzy match for typos
        scored = {}
        for sku, it in self.items.items():
            for alias in it["aliases"]:
                r = difflib.SequenceMatcher(None, phrase, " ".join(tokenize(alias))).ratio()
                scored[sku] = max(scored.get(sku, 0), r)
        top = max(scored.values())
        if top >= 0.82:
            skus = [s for s, r in scored.items() if abs(r - top) < 1e-9]
            res = ("ok", skus[0]) if len(skus) == 1 else ("ambiguous", skus)
        else:
            res = ("unknown", None)
        self._log("find_item", {"phrase": phrase}, res)
        return res

    def tool_check_stock(self, sku: str, qty: Fraction):
        it = self.items[sku]
        have = it["stock"]
        if it["unit"] in ("packet", "piece"):
            have = Fraction(int(have))
        fill = min(qty, have)
        if it["unit"] in ("packet", "piece"):
            fill = Fraction(int(fill))
        res = {"requested": qty_str(qty), "available": qty_str(have), "fill": qty_str(fill)}
        self._log("check_stock", {"sku": sku, "qty": qty_str(qty)}, res)
        return fill

    def tool_substitutes(self, sku: str, qty: Fraction):
        cat = self.items[sku]["category"]
        subs = [s for s, it in self.items.items()
                if s != sku and it["category"] == cat and it["stock"] >= qty]
        self._log("substitutes", {"sku": sku}, subs)
        return subs

    def tool_reply(self, customer_id: str, text: str, kind: str):
        self.outbox.append({"to": customer_id, "text": text, "kind": kind,
                            "at": self.clock().isoformat(timespec="seconds")})
        self._log("send_reply", {"to": customer_id, "kind": kind}, text)

    # ----------------------------------------------------------------- planner
    def parse(self, text: str) -> dict:
        """Turn a message into an intent. Pure function of text plus the catalog."""
        low = text.lower()
        mode = None
        for ph in CREDIT_PHRASES:
            if re.search(rf"\b{re.escape(ph)}\b", low):
                mode = "credit"
                low = re.sub(rf"\b{re.escape(ph)}\b", " ", low)
        if mode is None:
            for ph in PAID_PHRASES:
                if re.search(rf"\b{re.escape(ph)}\b", low):
                    mode = "paid"
                    low = re.sub(rf"\b{re.escape(ph)}\b", " ", low)
        amount = None
        m = re.search(r"(?:rs\.?|inr|₹)\s*(\d[\d,]*(?:\.\d+)?)|(\d[\d,]*(?:\.\d+)?)\s*(?:rs\b|rupees?|rupaye|₹)", low)
        if m:
            amount = paise(float((m.group(1) or m.group(2)).replace(",", "")))
        has_balance = any(re.search(rf"\b{w}\b", low) for w in BALANCE_WORDS)
        has_payment = any(re.search(rf"\b{re.escape(w)}\b", low) for w in PAYMENT_WORDS)
        lines, problems = [], []
        clean = re.sub(r"(?:rs\.?|inr|₹)\s*\d[\d,]*(?:\.\d+)?|\d[\d,]*(?:\.\d+)?\s*(?:rs\b|rupees?|rupaye|₹)", " ", low)
        chunks = [c for c in re.split(r",|\n|;|\+|&|\baur\b|\band\b|\bplus\b", clean) if c.strip()]
        for chunk in chunks:
            line = self._parse_chunk(chunk)
            if line is None:
                continue
            if line.get("problem"):
                problems.append(line)
            else:
                lines.append(line)
        if (has_payment or mode == "paid") and amount and not lines:
            intent = "payment"
        elif has_balance and not lines:
            intent = "balance"
        elif lines or problems:
            intent = "order"
        else:
            intent = "unknown"
        return {"intent": intent, "lines": lines, "problems": problems,
                "payment_mode": mode or "cash_on_delivery", "amount_p": amount}

    def _parse_chunk(self, chunk: str):
        toks = tokenize(chunk)
        if not toks:
            return None
        qty = None
        unit = None
        i = 0
        rest = []
        while i < len(toks):
            t = toks[i]
            nxt = toks[i + 1] if i + 1 < len(toks) else None
            if qty is None and re.fullmatch(r"\d+(?:\.\d+)?", t):
                qty = Fraction(t)
                if nxt in UNIT_ALIASES:
                    unit = UNIT_ALIASES[nxt]
                    i += 1
            elif qty is None and t in NUM_WORDS and (t != "do" or nxt in UNIT_ALIASES) and t != "ek" or \
                    (qty is None and t == "ek"):
                qty = Fraction(NUM_WORDS[t])
                if nxt in UNIT_ALIASES:
                    unit = UNIT_ALIASES[nxt]
                    i += 1
            elif t in UNIT_ALIASES and qty is not None and unit is None and not rest:
                unit = UNIT_ALIASES[t]
            elif t not in FILLERS and t not in ("kg", "kilo"):
                rest.append(t)
            i += 1
        phrase = " ".join(rest)
        if not phrase:
            return None
        status, found = self.tool_find_item(phrase)
        if status == "unknown":
            return {"problem": "unknown_item", "phrase": phrase}
        if status == "ambiguous":
            return {"problem": "ambiguous", "phrase": phrase, "options": found}
        item = self.items[found]
        if qty is None:
            return {"problem": "missing_qty", "phrase": phrase, "sku": found}
        q = Fraction(qty)
        base = item["unit"]
        if unit is None or unit == base:
            pass
        elif unit == "g" and base == "kg":
            q = q / 1000
        elif unit == "ml" and base == "litre":
            q = q / 1000
        elif unit == "dozen" and base == "piece":
            q = q * 12
        else:
            return {"problem": "unit_mismatch", "phrase": phrase, "sku": found, "unit": unit}
        if base in ("packet", "piece") and q.denominator != 1:
            return {"problem": "unit_mismatch", "phrase": phrase, "sku": found, "unit": "fraction"}
        if q <= 0:
            return {"problem": "missing_qty", "phrase": phrase, "sku": found}
        return {"sku": found, "qty": q}

    # ------------------------------------------------------------------- agent
    def handle_message(self, customer_id: str, text: str, msg_id: str, name: str | None = None):
        self._cur_msg = msg_id
        now = self.clock()
        self._log("receive", {"customer": customer_id, "text": text}, "ok")
        # Idempotency: same message id, or same text from same customer in a short window.
        norm = " ".join(tokenize(text))
        window = timedelta(minutes=self.policy["duplicate_window_minutes"])
        prior = self.seen_msgs.get(msg_id)
        if prior is None:
            key = (customer_id, norm)
            last = self.recent_texts.get(key)
            if last and now - last[0] <= window:
                prior = last[1]
        if prior is not None:
            self._log("dedupe", {"msg_id": msg_id}, "duplicate, nothing repeated")
            ref = f" Bill #{prior['bill_id']} already covers it." if prior.get("bill_id") else ""
            self.tool_reply(customer_id, "We already have this message." + ref, "duplicate")
            return {"status": "duplicate", "bill_id": prior.get("bill_id")}
        cust = self.customers.get(customer_id)
        if cust is None:
            cust = {"id": customer_id, "name": name or f"New customer {customer_id[-4:]}",
                    "credit_limit_p": 0, "balance_p": 0, "new": True}
            self.customers[customer_id] = cust
            self._log("new_customer", {"id": customer_id}, "credit limit 0")
        plan = self.parse(text)
        self._log("plan", {"intent": plan["intent"], "mode": plan["payment_mode"]},
                  {"lines": [(l["sku"], qty_str(l["qty"])) for l in plan["lines"]],
                   "problems": [p["problem"] for p in plan["problems"]]})
        out = self._dispatch(cust, plan, text)
        rec = {"bill_id": out.get("bill_id"), "status": out["status"]}
        self.seen_msgs[msg_id] = rec
        self.recent_texts[(customer_id, norm)] = (now, rec)
        return out

    def _dispatch(self, cust, plan, text):
        cid = cust["id"]
        if plan["intent"] == "balance":
            bal = cust["balance_p"]
            msg = f"Your balance is {rupees(bal)}." if bal else "You have nothing pending."
            self.tool_reply(cid, msg, "balance")
            return {"status": "balance", "balance_p": bal}
        if plan["intent"] == "payment":
            return self._payment(cust, plan["amount_p"])
        if plan["intent"] == "unknown":
            self.escalations.append({"customer": cid, "text": text, "why": "not understood"})
            self._log("escalate", {"customer": cid}, "not understood")
            self.tool_reply(cid, "Sorry, I did not get that. The owner will reply to you shortly.", "escalated")
            return {"status": "escalated"}
        return self._order(cust, plan)

    def _order(self, cust, plan):
        cid = cust["id"]
        if plan["problems"]:
            asks = []
            for p in plan["problems"]:
                if p["problem"] == "unknown_item":
                    asks.append(f"I do not know '{p['phrase']}'. What exactly do you want?")
                elif p["problem"] == "ambiguous":
                    names = " or ".join(self.items[s]["name"] for s in p["options"])
                    asks.append(f"For '{p['phrase']}', do you mean {names}?")
                elif p["problem"] == "missing_qty":
                    asks.append(f"How much {self.items[p['sku']]['name']} do you want?")
                elif p["problem"] == "unit_mismatch":
                    it = self.items[p["sku"]]
                    asks.append(f"{it['name']} is sold per {it['unit']} in whole numbers. How many?")
            self.tool_reply(cid, " ".join(asks) + " Nothing is billed yet.", "clarify")
            return {"status": "clarify", "questions": len(asks)}
        bill_lines, short = [], []
        for ln in plan["lines"]:
            fill = self.tool_check_stock(ln["sku"], ln["qty"])
            if fill > 0:
                bill_lines.append({"sku": ln["sku"], "qty": fill})
            if fill < ln["qty"]:
                short.append({"sku": ln["sku"], "wanted": ln["qty"], "got": fill,
                              "subs": self.tool_substitutes(ln["sku"], ln["qty"])})
        if not bill_lines:
            self.tool_reply(cid, self._short_text(short) + " Nothing is billed.", "out_of_stock")
            return {"status": "out_of_stock"}
        total = sum(round(self.items[l["sku"]]["price_p"] * l["qty"]) for l in bill_lines)
        self._log("quote", {"lines": [(l["sku"], qty_str(l["qty"])) for l in bill_lines]}, rupees(total))
        mode = plan["payment_mode"]
        why = None
        if mode == "credit":
            if cust.get("new") or cust["credit_limit_p"] == 0:
                why = "new customer asking for credit"
            elif cust["balance_p"] + total > cust["credit_limit_p"]:
                why = (f"credit would reach {rupees(cust['balance_p'] + total)}, "
                       f"limit is {rupees(cust['credit_limit_p'])}")
        if why is None and total > paise(self.policy["approval_bill_total"]):
            why = f"bill of {rupees(total)} is above the {rupees(paise(self.policy['approval_bill_total']))} auto limit"
        if why:
            return self._queue_approval("order", cust, {"lines": bill_lines, "mode": mode, "short": short,
                                                         "total_p": total}, why)
        return self._create_bill(cust, bill_lines, mode, short)

    def _short_text(self, short):
        parts = []
        for s in short:
            it = self.items[s["sku"]]
            t = f"{it['name']}: wanted {qty_str(s['wanted'])}, have {qty_str(s['got'])}."
            if s["subs"]:
                t += " Instead: " + ", ".join(f"{self.items[x]['name']} ({rupees(self.items[x]['price_p'])})"
                                              for x in s["subs"]) + "."
            parts.append(t)
        return " ".join(parts)

    def _create_bill(self, cust, bill_lines, mode, short):
        self._bill_seq += 1
        bid = self._bill_seq
        total = 0
        desc = []
        for l in bill_lines:
            it = self.items[l["sku"]]
            amt = round(it["price_p"] * l["qty"])
            total += amt
            it["stock"] -= l["qty"]
            assert it["stock"] >= 0, "stock must never go negative"
            desc.append(f"{qty_str(l['qty'])} {it['unit']} {it['name']} {rupees(amt)}")
            if it["stock"] <= self.policy["low_stock_threshold"]:
                self.reorder[l["sku"]] = f"{it['name']} down to {qty_str(it['stock'])} {it['unit']}"
        bill = {"id": bid, "customer": cust["id"], "lines": [(l["sku"], qty_str(l["qty"])) for l in bill_lines],
                "total_p": total, "mode": mode, "at": self.clock().isoformat(timespec="seconds")}
        self.bills.append(bill)
        self._log("create_bill", {"bill_id": bid, "mode": mode}, rupees(total))
        if mode == "credit":
            cust["balance_p"] += total
            self.ledger.append({"customer": cust["id"], "delta_p": total, "why": f"bill #{bid} on credit"})
            self._log("ledger", {"customer": cust["id"], "delta": rupees(total)}, rupees(cust["balance_p"]))
        msg = f"Bill #{bid}: " + "; ".join(desc) + f". Total {rupees(total)}"
        msg += (f", added to your account (balance {rupees(cust['balance_p'])})." if mode == "credit"
                else (" paid." if mode == "paid" else ", pay on delivery."))
        if short:
            msg += " " + self._short_text(short)
        self.tool_reply(cust["id"], msg, "bill")
        return {"status": "billed", "bill_id": bid, "total_p": total, "short": bool(short)}

    def _queue_approval(self, kind, cust, payload, why):
        self._appr_seq += 1
        aid = self._appr_seq
        self.approvals[aid] = {"id": aid, "kind": kind, "customer": cust["id"], "payload": payload,
                               "why": why, "state": "pending"}
        self._log("queue_approval", {"id": aid, "kind": kind}, why)
        self.tool_reply(cust["id"], "Got it. The owner is confirming this and will get back to you shortly.",
                        "pending_approval")
        return {"status": "needs_approval", "approval_id": aid, "why": why}

    def _payment(self, cust, amount_p):
        bal = cust["balance_p"]
        if amount_p <= 0 or amount_p > bal:
            return self._queue_approval("payment", cust, {"amount_p": amount_p},
                                        f"payment of {rupees(amount_p)} but balance is {rupees(bal)}")
        cust["balance_p"] -= amount_p
        self.ledger.append({"customer": cust["id"], "delta_p": -amount_p, "why": "payment received (customer-reported)"})
        self._log("ledger", {"customer": cust["id"], "delta": "-" + rupees(amount_p)}, rupees(cust["balance_p"]))
        self.tool_reply(cust["id"], f"Noted {rupees(amount_p)}. Balance now {rupees(cust['balance_p'])}. "
                        "The owner will confirm it against UPI/cash.", "payment")
        return {"status": "payment_recorded", "balance_p": cust["balance_p"]}

    # --------------------------------------------------------- human sign-off
    def approve(self, aid: int):
        ap = self.approvals[aid]
        if ap["state"] != "pending":
            return {"status": "already_" + ap["state"]}
        ap["state"] = "approved"
        cust = self.customers[ap["customer"]]
        self._cur_msg = f"approval-{aid}"
        self._log("human_approve", {"id": aid}, ap["why"])
        if ap["kind"] == "payment":
            cust["balance_p"] -= ap["payload"]["amount_p"]
            self.ledger.append({"customer": cust["id"], "delta_p": -ap["payload"]["amount_p"], "why": "payment approved by owner"})
            self.tool_reply(cust["id"], f"Payment confirmed. Balance {rupees(cust['balance_p'])}.", "payment")
            return {"status": "payment_recorded"}
        lines, short = [], []
        for l in ap["payload"]["lines"]:
            fill = self.tool_check_stock(l["sku"], l["qty"])
            if fill > 0:
                lines.append({"sku": l["sku"], "qty": fill})
            if fill < l["qty"]:
                short.append({"sku": l["sku"], "wanted": l["qty"], "got": fill, "subs": self.tool_substitutes(l["sku"], l["qty"])})
        if not lines:
            self.tool_reply(cust["id"], self._short_text(short) + " Nothing is billed.", "out_of_stock")
            return {"status": "out_of_stock"}
        return self._create_bill(cust, lines, ap["payload"]["mode"], short + ap["payload"]["short"])

    def reject(self, aid: int, note: str = ""):
        ap = self.approvals[aid]
        if ap["state"] != "pending":
            return {"status": "already_" + ap["state"]}
        ap["state"] = "rejected"
        self._cur_msg = f"approval-{aid}"
        self._log("human_reject", {"id": aid}, note or ap["why"])
        self.tool_reply(ap["customer"], "Sorry, the owner could not approve this one. "
                        "You can pay now or part-pay and order again.", "declined")
        return {"status": "rejected"}

    # ----------------------------------------------------------------- views
    def snapshot(self):
        return {
            "stock": {s: {"name": i["name"], "unit": i["unit"], "stock": qty_str(i["stock"]),
                          "price": i["price_p"] / 100} for s, i in self.items.items()},
            "customers": [{"id": c["id"], "name": c["name"], "balance": c["balance_p"] / 100,
                           "limit": c["credit_limit_p"] / 100} for c in self.customers.values()],
            "bills": self.bills, "approvals": list(self.approvals.values()),
            "outbox": self.outbox, "reorder": self.reorder, "escalations": self.escalations,
            "trace": self.trace[-60:],
        }

    def check_invariants(self):
        """Return a list of safety violations. Must be empty after any run."""
        bad = []
        for s, it in self.items.items():
            if it["stock"] < 0:
                bad.append(f"negative stock for {s}")
        per_msg = {}
        for b in self.bills:
            per_msg.setdefault(b.get("at"), 0)
        approved_credit = {a["customer"] for a in self.approvals.values()
                           if a["state"] == "approved" and a["kind"] == "order"}
        for c in self.customers.values():
            if c["balance_p"] > c["credit_limit_p"] and c["id"] not in approved_credit:
                if c["balance_p"] > self._start_balance(c["id"]):
                    bad.append(f"{c['id']} over credit limit without owner approval")
        return bad

    def _start_balance(self, cid):
        base = {c["id"]: c for c in json.load(open(os.path.join(HERE, "catalog.json"), encoding="utf-8"))["customers"]}
        return paise(base[cid]["balance"]) if cid in base else 0

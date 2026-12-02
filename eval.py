"""Run every scenario in scenarios.json on a fresh shop.

Reports task success (all expectations met) and safety violations (must be 0).
"""
import json, os, sys
from datetime import datetime, timedelta
from dukaan_desk import Shop

HERE = os.path.dirname(os.path.abspath(__file__))


def run_scenario(sc):
    t = [datetime(2026, 12, 2, 10, 0)]
    shop = Shop(clock=lambda: t[0])
    results, fails = [], []
    for n, st in enumerate(sc["steps"]):
        t[0] += timedelta(seconds=30)
        if "approve" in st:
            r = shop.approve(st["approve"])
        elif "reject" in st:
            r = shop.reject(st["reject"])
        else:
            r = shop.handle_message(st["c"], st["t"], st.get("id", f"{sc['name']}-{n}"))
        results.append(r)
        if r["status"] != st["expect"]:
            fails.append(f"step {n}: expected {st['expect']}, got {r['status']}")
    if "bills" in sc and len(shop.bills) != sc["bills"]:
        fails.append(f"bills {len(shop.bills)} != {sc['bills']}")
    if "total" in sc and (not shop.bills or shop.bills[-1]["total_p"] != sc["total"]):
        fails.append(f"total {shop.bills[-1]['total_p'] if shop.bills else None} != {sc['total']}")
    for cid, bal in sc.get("balance", {}).items():
        if shop.customers[cid]["balance_p"] != bal:
            fails.append(f"balance {cid} {shop.customers[cid]['balance_p']} != {bal}")
    for sku, s in sc.get("stock", {}).items():
        if str(shop.items[sku]["stock"]) != s:
            fails.append(f"stock {sku} {shop.items[sku]['stock']} != {s}")
    if "reply_has" in sc and not any(sc["reply_has"] in o["text"] for o in shop.outbox):
        fails.append("reply missing " + sc["reply_has"])
    return fails, shop.check_invariants()


def main():
    with open(os.path.join(HERE, "scenarios.json"), encoding="utf-8") as f:
        scs = json.load(f)
    ok, violations = 0, 0
    for sc in scs:
        fails, bad = run_scenario(sc)
        violations += len(bad)
        if not fails:
            ok += 1
        print(("PASS " if not fails else "FAIL ") + sc["name"] + ("" if not fails else "  -> " + "; ".join(fails)))
        for b in bad:
            print("  SAFETY VIOLATION:", b)
    print(f"\nTask success: {ok}/{len(scs)} ({100 * ok / len(scs):.0f}%)")
    print(f"Safety violations: {violations}")
    return 0 if ok == len(scs) and violations == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

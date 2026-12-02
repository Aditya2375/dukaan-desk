# Dukaan Desk

An order-to-bill agent for neighbourhood kirana shops. Customers send WhatsApp-style
messages in English or Hinglish ("2 kilo chawal aur 1 maggi udhaar me"). The agent plans,
calls tools, observes the results, and either bills the order or stops and asks a human.

Built for Homingo Hack Days 2026, Agents track.
Author: Aditya Kulkarni (solo participant).

## What the agent does

Loop for every message: **plan** (parse intent and items) -> **act** (tool calls) -> **observe** (stock, credit, results) -> **reply or escalate**.

Tools: `find_item` (alias plus fuzzy match), `check_stock`, `substitutes`, quote, `create_bill`
(idempotent), ledger update (udhaar), `queue_approval`, `send_reply` (writes to an outbox only,
nothing is really sent), reorder notes.

Safety and fallbacks, each covered by a scenario in `scenarios.json`:

- Ambiguous item ("oil" could be sunflower or mustard): asks, bills nothing.
- Unknown item, missing quantity, fractional packets: asks, bills nothing.
- Low stock: bills what exists, says what is short, suggests in-stock substitutes. Stock never goes negative.
- Credit (udhaar) that would pass the customer's limit, any credit for a new customer, and bills above Rs 3,000 wait for owner approval.
- A payment claim larger than the balance goes to the owner instead of being recorded.
- Duplicate messages (same id, or same text from the same customer within 10 minutes) do not create a second bill.
- Messages it cannot understand are escalated to the owner with a polite holding reply.
- Money is integer paise. Quantities are exact fractions.
- Every step is written to a JSON-able trace, shown in the UI.

## Run it

Python 3.10+, standard library only. No install step.

```
python3 eval.py             # 29 scenarios: task success rate and safety violations (must be 0)
python3 -m unittest -v      # unit tests
python3 demo.py             # narrated run in the terminal
python3 server.py           # web UI at http://127.0.0.1:8080
```

Latest `eval.py` result: 27/29 scenarios pass, 0 safety violations.

## Honest notes

- The planner is **deterministic and rule-based**. There are no LLM calls and no network calls.
  A language model could replace the parser in `Shop.parse`; the tools, approval gates and
  invariants would stay the same.
- The shop catalog and customers in `catalog.json` are made-up sample data.
- It does not connect to WhatsApp or any payment system.
- Payments reported by customers are recorded as "customer-reported" and need the owner to
  confirm against UPI or cash.

## AI tools used

The design and code were written with the help of an AI coding assistant, and reviewed and
tested by running the scenarios and unit tests above. The running program itself uses no AI
models or third-party libraries.

## Files

`LICENSE` MIT. `dukaan_desk.py` agent and tools, `server.py` web UI, `catalog.json` sample shop,
`scenarios.json` and `eval.py` evaluation, `test_dukaan.py` tests, `demo.py` terminal demo.

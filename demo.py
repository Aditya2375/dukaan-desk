"""Narrated terminal demo of Dukaan Desk."""
import sys, time
from dukaan_desk import Shop

PAUSE = float(sys.argv[1]) if len(sys.argv) > 1 else 0.0
shop = Shop()
n = 0


def say(cid, text):
    global n
    n += 1
    print(f"\n> customer {cid[-4:]}: {text}", flush=True)
    start = len(shop.trace)
    r = shop.handle_message(cid, text, f"d{n}")
    for e in shop.trace[start:]:
        if e["tool"] in ("receive",):
            continue
        print(f"    [{e['tool']}] {e['args']} -> {e['result']}")
    for o in shop.outbox[-1:]:
        print(f"  reply: {o['text']}")
    print(f"  status: {r['status']}", flush=True)
    time.sleep(PAUSE)
    return r


print("Dukaan Desk demo: Hinglish orders -> plan, tools, bills, safety gates")
say("9810000003", "bhaiya 2 kilo chawal aur 1 kilo cheeni chahiye")
say("9810000001", "1 packet maggi, 2 packet doodh udhaar me")
say("9810000003", "1 litre oil bhej do")
say("9810000003", "5 kg moong dal")
say("9810000003", "3 packet parle-g")
r = say("9810000002", "2 kg toor dal udhaar")
say("9810000003", "1 kg cheeni chahiye")
say("9810000003", "1 kg cheeni chahiye!")
print("\n  owner approves #%d from the dashboard" % r["approval_id"])
print("  ->", shop.approve(r["approval_id"])["status"])
say("9810000001", "mera baaki kitna hai")
say("9810000001", "maine 200 rupaye gpay kar diye")
print("\nSafety invariant violations:", shop.check_invariants() or 0)

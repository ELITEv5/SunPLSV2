"""Step 2, part two: how much of the controller's output is the observation
convention rather than the chain?

Same transmission function, same measured history, six different answers to
"when is the controller allowed to look and act".
"""
import json, os
import rpc, controller

S = json.load(open(os.path.join(rpc.DATA, "observation_streams.json")))
A, B = S["A"], S["B"]


def forced(stream, health=10000):
    return [dict(r, healthBps=health) for r in stream]


def pct(x):
    return (x - 1) * 100


rows = []


def add(name, res, detail):
    rows.append({"rule": name, "final_bias_pct": pct(res["final_bias"]),
                 "steps": len(res["steps"]), "detail": detail})


add("A. per-V4-update, emitted health (the event replay)",
    controller.simulate_dashboard(A), "%d rows" % len(A))
add("A. per-V4-update, health forced 100% (keeper assumed)",
    controller.simulate_dashboard(forced(A)), "%d rows" % len(A))
add("B. dashboard logging rule, health read on chain",
    controller.simulate_dashboard(B), "%d rows" % len(B))
add("B. dashboard logging rule, health forced 100%",
    controller.simulate_dashboard(forced(B)), "%d rows" % len(B))

# clocked spec, driven by the real index series
readings = [{"ts": r["time_ms"] // 1000, "functionalAccepted": r["functionalAccepted"],
             "nativeAccepted": r["nativeAccepted"], "indexTs": r["time_ms"] // 1000,
             "healthBps": r["healthBps"]} for r in A]
start, end = readings[0]["ts"], readings[-1]["ts"]
for ep in (6, 24):
    for regime in ("measured", "keeper"):
        rr = readings if regime == "measured" else [dict(x, healthBps=10000) for x in readings]
        res = controller.simulate_clocked(rr, epoch_seconds=ep * 3600,
                                          start_ts=start, end_ts=end)
        rows.append({"rule": "C. clocked spec, %dh epochs, %s health" % (ep, regime),
                     "final_bias_pct": pct(res["final_bias"]),
                     "steps": len(res["steps"]),
                     "detail": "%d epochs, %d skipped stale, %d skipped on health"
                               % (res["epochs"], res["skipped_stale"], res["skipped_health"])})

# D. confirmation expiry: does a pending streak survive a stale stretch?
keeper = [dict(x, healthBps=10000) for x in readings]
expiry_rows = []
for policy, lab in (("hold", "streak held across any staleness"),
                    ("expire", "streak expires after 3 stale epochs"),
                    ("reset", "confirmations must be consecutive fresh epochs")):
    for regime, rr in (("measured", readings), ("keeper", keeper)):
        res = controller.simulate_clocked(rr, epoch_seconds=86400, stale_policy=policy,
                                          expire_epochs=3, start_ts=start, end_ts=end)
        r = {"rule": "D. %s, %s health" % (lab, regime),
             "policy": policy, "regime": regime,
             "final_bias_pct": pct(res["final_bias"]), "steps": len(res["steps"]),
             "detail": "%d epochs, %d stale" % (res["epochs"], res["skipped_stale"])}
        rows.append(r)
        expiry_rows.append(r)
json.dump(expiry_rows, open(os.path.join(rpc.DATA, "confirm_expiry.json"), "w"), indent=2)

print("%-58s %12s %7s  %s" % ("observation / decision rule", "final bias", "steps", "detail"))
for r in rows:
    print("%-58s %+11.4f%% %7d  %s" % (r["rule"], r["final_bias_pct"], r["steps"], r["detail"]))
json.dump(rows, open(os.path.join(rpc.DATA, "step2_brackets.json"), "w"), indent=2)

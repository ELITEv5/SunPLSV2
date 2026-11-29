"""The +0.1854% figure, reproduced from the recovered observation log.

The dashboard's localStorage observation log was the only copy of the stream
behind the +0.1854% adjustment, and the backtest could explain that figure but
not reproduce it: two of its three inputs (the wall-clock time each row was
written, and the health value read at refresh) were never written to chain.

Exported 2026-11-29 from the browser profile that accumulated it, 187 rows
spanning 2026-07-10 19:25 to 2026-11-29 02:33 UTC, and committed as
data/obs_log_export.json. The figure is now reproducible, and reproducing it
confirms the diagnosis: +0.1854% is what the dashboard's controller produces
when the stream is NOT filtered by oracleAddress, because the anchor is then
taken from a pre-V4 row belonging to the v3 oracle's baseline (0.9522 instead
of 1.0000). With the filter that native-index-monitor.html now applies, the
same stream gives +0.0443%.

So the published +0.1854% was inflated about 4.2x by the anchor bug, and the
honest figure for the dashboard's own observation stream is +0.0443%.
"""
import json, os, sys
import controller, rpc

V4 = "0x3eE7E0E9c22DD8f3e7D2376515F1B0436B313D1f"
SRC = os.path.join(rpc.DATA, "obs_log_export.json")
OUT = os.path.join(rpc.DATA, "obslog_reconciliation.json")


def prep(rows):
    return [{"time_ms": r["time"], "nativeAccepted": r["nativeAccepted"],
             "functionalAccepted": r["functionalAccepted"], "healthBps": r["healthBps"]}
            for r in rows]


def main():
    doc = json.load(open(SRC))
    obs = doc["observations"]
    complete = [r for r in obs
                if r.get("nativeAccepted") is not None
                and r.get("functionalAccepted") is not None
                and r.get("healthBps") is not None]
    v4only = [r for r in complete if (r.get("oracleAddress") or None) == V4]

    res = {"source": os.path.basename(SRC), "exportedAt": doc["exportedAt"],
           "rows_total": len(obs), "rows_complete": len(complete),
           "rows_v4": len(v4only),
           "span_ms": [obs[0]["time"], obs[-1]["time"]], "variants": {}}

    for key, label, rows in (
            ("unfiltered", "as the dashboard did it (no oracleAddress filter)", complete),
            ("v4_only", "with the oracleAddress fix (V4 rows only)", v4only)):
        s = controller.simulate_dashboard(prep(rows))
        res["variants"][key] = {
            "label": label, "rows": len(rows),
            "anchor_functional_accepted": rows[0]["functionalAccepted"],
            "final_bias_pct": (s["final_bias"] - 1) * 100,
            "steps": len(s["steps"])}

    hs = [r["healthBps"] for r in v4only]
    res["health"] = {
        "rows_at_100pct": sum(1 for h in hs if h >= 10000), "rows": len(hs),
        "longest_consecutive_100pct_run": controller.longest_run(hs, lambda h: h >= 10000),
        "gate_requires": controller.SIM_CONFIRM_UPDATES}

    print("%-46s %6s %8s %7s %8s" % ("stream", "rows", "anchor", "steps", "final"))
    for v in res["variants"].values():
        print("%-46s %6d %8.4f %7d %+7.4f%%"
              % (v["label"], v["rows"], v["anchor_functional_accepted"],
                 v["steps"], v["final_bias_pct"]))
    h = res["health"]
    print("\nlongest consecutive health=100%% run: %d (gate needs %d); %d of %d rows at 100%%"
          % (h["longest_consecutive_100pct_run"], h["gate_requires"],
             h["rows_at_100pct"], h["rows"]))
    print("\nPUBLISHED +0.1854%% reproduced: %s"
          % ("YES" if abs(res["variants"]["unfiltered"]["final_bias_pct"] - 0.1854) < 5e-4 else "NO"))
    json.dump(res, open(OUT, "w"), indent=1)
    print("wrote %s" % OUT)


if __name__ == "__main__":
    sys.exit(main())

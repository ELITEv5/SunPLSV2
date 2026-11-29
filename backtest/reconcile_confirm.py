"""Step 2: reconcile the dashboard's +0.1854% adjustment with the event replay's
zero adjustment, under identical rules.

Hypothesis under test: the two results come from the same transmission function
fed DIFFERENT observation streams, not from different maths.

  Stream A - "chain updates": one row per real V4 update() tx, healthBps as the
             contract itself emitted it. 87 rows.
  Stream B - "dashboard log": the dashboard appends a row whenever EITHER oracle's
             stored timestamp changes (recordObservation / isNewOracleUpdate), and
             fills healthBps from a LIVE read taken at UI-refresh time. Rebuilt
             here from chain: rows = union of V4 and Native update blocks, with
             V4.lastIndex(), Native.peek() and V4.currentHealthBps() read at each
             of those blocks.

Both streams are then run through the SAME ported simulateController().
"""
import json, sys
import rpc, consts, controller

V4_LASTIDX = rpc.sel("lastIndex()")
V4_HEALTH = rpc.sel("currentHealthBps()")
V4_PEEK = rpc.sel("peek()")
NATIVE_PEEK = rpc.sel("peek()")


def read_state(blocks):
    reqs, keys = [], []
    for b in blocks:
        reqs.append(rpc.eth_call(consts.V4, V4_LASTIDX, b)); keys.append(("f", b))
        reqs.append(rpc.eth_call(consts.V4, V4_HEALTH, b)); keys.append(("h", b))
        reqs.append(rpc.eth_call(consts.V4, V4_PEEK, b)); keys.append(("fts", b))
        reqs.append(rpc.eth_call(consts.NATIVE, NATIVE_PEEK, b)); keys.append(("n", b))
    res = rpc.call_many(reqs, batch=25, workers=8,
                        progress=lambda d, t, s: sys.stderr.write("\r  state %d/%d %.0fs" % (d, t, s)))
    sys.stderr.write("\n")
    out = {}
    for (kind, b), r in zip(keys, res):
        row = out.setdefault(b, {})
        if isinstance(r, dict):
            row[kind] = None
            continue
        if kind == "fts":
            w = rpc.dec_uints(r, 3)
            row["f_ts"] = w[1] if w else None
        elif kind == "n":
            w = rpc.dec_uints(r, 2)
            row["n"] = w[0] if w else None
        else:
            w = rpc.dec_uints(r, 1)
            row[kind] = w[0] if w else None
    return out


def main():
    v4 = [json.loads(l) for l in open(rpc.DATA + "/v4_events.jsonl")]
    nat = [json.loads(l) for l in open(rpc.DATA + "/native_events.jsonl")]
    blocks = sorted(set([e["block"] for e in v4] + [e["block"] for e in nat]))
    print("reading V4/native state at %d event blocks" % len(blocks))
    st = read_state(blocks)

    # ── Stream A: chain updates only, emitted health ──────────────────────────
    nat_by_block = dict((e["block"], e) for e in nat)
    stream_a = []
    for e in v4:
        s = st.get(e["block"], {})
        stream_a.append({"time_ms": e["timestamp"] * 1000,
                         "functionalAccepted": e["acceptedIndex"] / 1e18,
                         "nativeAccepted": (s.get("n") or 0) / 1e18,
                         "healthBps": e["healthBps"], "block": e["block"],
                         "src": "v4"})

    # ── Stream B: dashboard logging rule, rebuilt from chain ──────────────────
    stream_b = []
    for b in blocks:
        s = st.get(b, {})
        if s.get("f") is None or s.get("n") is None or s.get("h") is None:
            continue
        # the dashboard's row timestamp is wall clock at refresh; block timestamp
        # is the faithful stand-in (same second-scale ordering)
        ts = None
        if b in nat_by_block:
            ts = nat_by_block[b]["timestamp"]
        for e in v4:
            if e["block"] == b:
                ts = e["timestamp"]
        stream_b.append({"time_ms": ts * 1000,
                         "functionalAccepted": s["f"] / 1e18,
                         "nativeAccepted": s["n"] / 1e18,
                         "healthBps": s["h"], "block": b,
                         "src": "v4" if any(e["block"] == b for e in v4) else "native"})
    stream_b.sort(key=lambda r: r["time_ms"])

    out = {}
    for name, stream in (("A_chain_updates", stream_a), ("B_dashboard_log", stream_b)):
        res = controller.simulate_dashboard(stream, mode="v4-bias")
        resn = controller.simulate_dashboard(stream, mode="native-direct")
        hruns = controller.longest_run(stream, lambda r: r["healthBps"] >= 10000)
        n_health100 = sum(1 for r in stream if r["healthBps"] >= 10000)
        out[name] = {
            "rows": len(stream),
            "rows_health_100pct": n_health100,
            "longest_health_100pct_run": hruns,
            "v4_final_bias_pct": (res["final_bias"] - 1) * 100,
            "v4_steps": len(res["steps"]),
            "native_final_bias_pct": (resn["final_bias"] - 1) * 100,
            "native_steps": len(resn["steps"]),
            "step_detail": [{"ts": s["time_ms"] // 1000, "step_pct": s["step"] * 100,
                             "elapsed_days": round(s["elapsed_days"], 3)}
                            for s in res["steps"]],
        }
        print("\n%s: %d rows, %d at health=100%%, longest 100%% run = %d"
              % (name, len(stream), n_health100, hruns))
        print("  v4-target-seeking final bias: %+.4f%% in %d steps"
              % ((res["final_bias"] - 1) * 100, len(res["steps"])))
        print("  native-direct  final bias: %+.4f%% in %d steps"
              % ((resn["final_bias"] - 1) * 100, len(resn["steps"])))
        for s in res["steps"]:
            import datetime
            print("    step %+.4f%% at %s (elapsed %.2f d, gap %+.5f)"
                  % (s["step"] * 100,
                     datetime.datetime.utcfromtimestamp(s["time_ms"] / 1000).strftime("%Y-%m-%d %H:%M"),
                     s["elapsed_days"], s["gap"]))

    # truncated replays: what the dashboard would have shown on the dates in the log
    import datetime
    cut_points = ["2026-08-26", "2026-08-28", "2026-09-05", "2026-09-12", "2026-11-28"]
    out["B_truncated"] = {}
    for cp in cut_points:
        t = datetime.datetime.strptime(cp, "%Y-%m-%d").replace(tzinfo=datetime.timezone.utc).timestamp()
        sub = [r for r in stream_b if r["time_ms"] / 1000 <= t + 86400]
        if len(sub) < 2:
            continue
        r = controller.simulate_dashboard(sub, mode="v4-bias")
        out["B_truncated"][cp] = {"rows": len(sub),
                                  "final_bias_pct": (r["final_bias"] - 1) * 100}
        print("  dashboard-log replay as of %s: %d rows -> %+.4f%%"
              % (cp, len(sub), (r["final_bias"] - 1) * 100))

    json.dump(out, open(rpc.DATA + "/reconciliation.json", "w"), indent=2)
    json.dump({"A": stream_a, "B": stream_b},
              open(rpc.DATA + "/observation_streams.json", "w"), indent=2)


if __name__ == "__main__":
    main()

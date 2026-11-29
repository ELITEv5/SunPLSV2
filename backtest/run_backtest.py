"""Driver: builds every table and the chart series, writes data/results.json."""
import json, os, sys
import rpc, backtest, gasseries, oracle_paths, basket, controller

OUT = os.path.join(rpc.DATA, "results.json")

# The basket is a day of activity, so its gas leg is priced at the median basefee
# over the 24h window (8,640 blocks) starting at each sample. See gasseries.py.
GAS_WINDOW = 8640


def downsample(series, interval_s):
    """one row per interval, keeping the row's real values (no averaging)"""
    out, nxt = [], None
    for s in series:
        if nxt is None or s["ts"] >= nxt:
            out.append({k: s[k] for k in ("ts", "block", "cost", "pp_wpls", "pp_sun",
                                          "pp_hyp", "pp_sun_net", "pp_hyp_net", "bias",
                                          "p_market", "R", "oracle_p", "gas_share",
                                          "basefee_window_median")})
            nxt = s["ts"] + interval_s
    if series and out[-1]["ts"] != series[-1]["ts"]:
        s = series[-1]
        out.append({k: s[k] for k in ("ts", "block", "cost", "pp_wpls", "pp_sun",
                                      "pp_hyp", "pp_sun_net", "pp_hyp_net", "bias",
                                      "p_market", "R", "oracle_p", "gas_share",
                                      "basefee_window_median")})
    return out


def main(stride=360):
    grid, allrows = oracle_paths.load_grid(stride)
    proto = backtest.load_protocol(8640)
    print("grid: %d usable of %d rows; protocol: %d rows" % (len(grid), len(allrows), len(proto)))
    res = {"meta": {"grid_rows": len(grid), "grid_total": len(allrows),
                    "first_ts": grid[0]["timestamp"], "last_ts": grid[-1]["timestamp"],
                    "first_block": grid[0]["block"], "last_block": grid[-1]["block"]}}

    # ── Table 1: the two real positions, no policy, three baskets ────────────
    t1 = {}
    for profile in ("retail", "treasury", "whale"):
        r = backtest.run(oracle_cadence="actual", epoch_hours=24,
                         health_regime="measured", tracking="none",
                         profile=profile, grid_rows=grid, proto=proto,
                         gas_window=GAS_WINDOW)
        t1[profile] = {"wpls": r["metrics"]["wpls"], "sun": r["metrics"]["sun"],
                       "common": r["metrics_common"],
                       "entry_pp_wpls": r["series"][0]["pp_wpls"],
                       "entry_pp_sun": r["series"][0]["pp_sun"],
                       "cost_entry": r["series"][0]["cost"],
                       "cost_final": r["series"][-1]["cost"]}
        if profile == "retail":
            res["cost_series_retail"] = downsample(r["series"], 6 * 3600)
    res["table1_real_positions"] = t1

    # Common-denominator view at two position sizes, so round-trip friction
    # (which dominates a 1,000 WPLS position because gas does) can be told
    # apart from anything the monetary policy does.
    t1b_common = {}
    for size in (1000, 100_000):
        for profile in ("retail", "treasury", "whale"):
            rr = backtest.run(oracle_cadence="actual", epoch_hours=24,
                              health_regime="measured", tracking="none",
                              profile=profile, grid_rows=grid, proto=proto,
                              gas_window=GAS_WINDOW, entry_wpls=size * 10**18)
            t1b_common[(size, profile)] = rr["metrics_common"]
    res["table1b_common"] = dict(
        ("%d/%s" % k, v) for k, v in t1b_common.items())

    # entry-friction sensitivity: the same comparison at 1,000x the position size
    t1b = {}
    for size in (1000, 10_000, 100_000, 1_000_000):
        r = backtest.run(oracle_cadence="actual", epoch_hours=24,
                         health_regime="measured", tracking="none", profile="retail",
                         grid_rows=grid, proto=proto, gas_window=GAS_WINDOW,
                         entry_wpls=size * 10**18)
        t1b[size] = {"entry_gas_wpls": r["config"]["entry_gas_wpls"],
                     "entry_drag_pct": r["config"]["entry_drag_pct"],
                     "sun": r["metrics"]["sun"], "sun_net": r["metrics"]["sun_net"]}
    res["table1b_entry_friction"] = t1b

    # ── Table 2: hypothetical policy, by tracking model ─────────────────────
    t2 = {}
    for policy in ("reset", "hold"):
        for regime in ("measured", "keeper"):
            for tracking in ("immediate", "lagged", "weak", "none"):
                r = backtest.run(oracle_cadence="hourly", epoch_hours=24,
                                 health_regime=regime, tracking=tracking,
                                 profile="retail", grid_rows=grid, proto=proto,
                                 gas_window=GAS_WINDOW, stale_policy=policy)
                t2["%s/%s/%s" % (policy, regime, tracking)] = {
                    "controller": r["controller"], "metrics": r["metrics"],
                    "metrics_common": r["metrics_common"],
                    "index_final": r["index_final"]}
                if policy == "reset" and regime == "keeper" and tracking == "immediate":
                    res["chart"] = downsample(r["series"], 6 * 3600)
    res["table2_policy"] = t2

    # ── Table 3: cadence sensitivity (oracle side and controller side) ──────
    t3 = {}
    for cad in ("actual", "2day", "daily", "6h", "hourly"):
        path = (oracle_paths.actual_path() if cad == "actual"
                else oracle_paths.replay_cadence(grid, {"hourly": 1, "6h": 6,
                                                        "daily": 24, "2day": 48}[cad]))
        s = path["series"]
        t3[cad] = {"updates": len(s), "accepted_final": s[-1]["accepted"],
                   "raw_final": s[-1]["raw"],
                   "accepted_max": max(x["accepted"] for x in s),
                   "accepted_min": min(x["accepted"] for x in s),
                   "capped_share": sum(1 for x in s if x["capped"]) / float(len(s))}
        if "blockspace" in s[-1]:
            t3[cad].update({"blockspace_final": s[-1]["blockspace"],
                            "market_final": s[-1]["market"],
                            "depth_final": s[-1]["depth"]})
        for regime in ("measured", "keeper"):
            for policy in ("reset", "hold"):
                r = backtest.run(oracle_cadence=cad, epoch_hours=24,
                                 health_regime=regime, tracking="immediate",
                                 profile="retail", grid_rows=grid, proto=proto,
                                 gas_window=GAS_WINDOW, stale_policy=policy)
                suf = regime if policy == "reset" else regime + "_hold"
                t3[cad]["bias_%s" % suf] = r["controller"]["final_bias"]
                t3[cad]["steps_%s" % suf] = r["controller"]["steps"]
                t3[cad]["pp_hyp_%s" % suf] = r["metrics"]["hyp"]["final_rel"]
    res["table3_cadence"] = t3

    # ── Table 4: V4's own scorecard vs the baskets ──────────────────────────
    idx = oracle_paths.actual_path()["series"]
    bs = []
    for r in grid[::24]:
        c = {}
        w = gasseries.window(r["block"], GAS_WINDOW)
        rw = dict(r, basefee=(w["median"] if w else r["basefee"]))
        for p in ("retail", "treasury", "whale"):
            bc = basket.basket_cost(rw, p)
            if bc:
                c[p] = bc["total_wpls"]
        bs.append({"ts": r["timestamp"], "costs": c})
    res["basket_series"] = bs
    res["index_series"] = [{"ts": e["ts"], "accepted": e["accepted"], "raw": e["raw"]}
                           for e in idx]
    json.dump(res, open(OUT, "w"), indent=1)
    print("wrote %s" % OUT)

    # ── print the headline tables ───────────────────────────────────────────
    print("\nTABLE 1b - COMMON denominator (position / entry basket cost), net of entry+exit")
    print("%-9s %8s %12s %12s %14s" % (
        "basket", "size", "WPLS final", "SunPLS final", "SunPLS at entry"))
    for size in (1000, 100_000):
        for p in ("retail", "treasury", "whale"):
            c = t1b_common[(size, p)]
            print("%-9s %8s %+11.2f%% %+11.2f%% %+13.2f%%" % (
                p, "{:,}".format(size), (c["wpls"]["final_rel"] - 1) * 100,
                (c["sun"]["final_rel"] - 1) * 100, (c["sun"]["entry_rel"] - 1) * 100))

    print("\nTABLE 1 - 1,000 WPLS held two real ways, purchasing power vs basket (each indexed to own entry)")
    print("%-9s %12s %12s | %9s %9s %9s | %9s %9s %9s" % (
        "basket", "cost entry", "cost final", "WPLS fin", "WPLS min", "WPLS dd",
        "SUN fin", "SUN min", "SUN dd"))
    for p, v in t1.items():
        print("%-9s %12.1f %12.1f | %+8.2f%% %+8.2f%% %+8.2f%% | %+8.2f%% %+8.2f%% %+8.2f%%" % (
            p, v["cost_entry"], v["cost_final"],
            (v["wpls"]["final_rel"] - 1) * 100, (v["wpls"]["min_rel"] - 1) * 100,
            v["wpls"]["max_drawdown"] * 100,
            (v["sun"]["final_rel"] - 1) * 100, (v["sun"]["min_rel"] - 1) * 100,
            v["sun"]["max_drawdown"] * 100))

    print("\nTABLE 2 - hypothetical SunPLS under the proposed controller (hourly oracle, daily decisions, retail basket)")
    print("%-32s %10s %7s %8s %10s %10s %10s" % (
        "stale-rule / health / P-tracking", "bias", "steps", "skipped", "PP final", "PP min", "PP dd"))
    for k, v in t2.items():
        print("%-32s %+9.3f%% %7d %8d %+9.2f%% %+9.2f%% %+9.2f%%" % (
            k, (v["controller"]["final_bias"] - 1) * 100, v["controller"]["steps"],
            v["controller"]["skipped_stale"] + v["controller"]["skipped_health"],
            (v["metrics"]["hyp"]["final_rel"] - 1) * 100,
            (v["metrics"]["hyp"]["min_rel"] - 1) * 100,
            v["metrics"]["hyp"]["max_drawdown"] * 100))

    print("\nTABLE 3 - cadence sensitivity (same contract, same measured inputs)")
    print("%-8s %8s %10s %10s %8s %12s %12s" % (
        "cadence", "updates", "accepted", "raw", "capped",
        "bias keep/fresh", "bias keep/hold"))
    for k, v in t3.items():
        print("%-8s %8d %10.4f %10.4f %7.0f%% %+11.3f%% %+11.3f%%" % (
            k, v["updates"], v["accepted_final"], v["raw_final"],
            v["capped_share"] * 100,
            (v["bias_keeper"] - 1) * 100, (v["bias_keeper_hold"] - 1) * 100))


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 360)

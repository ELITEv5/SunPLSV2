"""Point 1 of the review: separate SAMPLING effects from SMOOTHING effects.

Holding the contract's "10% per update() call" alpha fixed while changing the
poke schedule changes two things at once: which moments the filter sees, and how
long the filter remembers. This module runs the same cadences under two filters:

  per_call   alpha = 10% per update - the deployed contract, verbatim.
  time_ema   alpha = 1 - 2^(-dt / H) - the same wall-clock memory whatever the
             schedule, parameterised by HALF-LIFE H directly. (Writing
             alpha = 1 - exp(-dt/tau) makes tau a time CONSTANT, whose half-life
             is tau*ln2 - an earlier version of this file set tau = 10 days and
             described it as a 10-day half-life, which was 6.93 days. Fixed by
             parameterising on H.) The matched comparison uses the half-life the
             deployed per-call filter actually has at the real mean poke
             interval, computed from the event log rather than assumed.
  trail_med the proposal that follows from the solvency arithmetic: feed the
             MEDIAN basefee over a long trailing window and let that be the
             smoothing (alpha passes through, so no EMA of samples sits on top of
             it). A median over N blocks cannot be moved by a spike in any
             minority of them, so neither the schedule nor a single congested
             block can set the index - and because the 15 Oct event reverted in
             full, a filter that never chased it never owed borrowers anything
             for it. Warm-up is explicit: the window expands from the series
             start until the full width exists (min_width = 1 day), and the
             estimator error from subsampling is measured, not assumed
             (check_median_estimator: max 0.89% over the windows used here).
  block_mean same memory, but fed the mean basefee over all blocks in the
             interval instead of the basefee of the poke block. Note this is a
             BLOCK-weighted mean, not strictly time-weighted: it would only be
             time-weighted if every block took the same time. Measured over the
             3,243 hourly intervals of this period, block time averages 10.37s
             with a standard deviation of 1.9% of the mean (p05-p95
             10.17-10.64s), so the two differ by about that much and the
             conclusion below does not turn on the difference.

Under time_ema, any remaining spread across cadences is sampling alone.
Cadences are taken as exact subsets of the hourly grid, so every sample carries
a real block number and a real block timestamp; nothing is interpolated.
"""
import json, math, os, sys
import consts, gasseries, oracle_paths, rpc, v4model
from v4model import V4Oracle, Route

# Filled at run time: [1 day, the half-life the deployed per-call filter has at
# the real mean poke interval]. Expressed in seconds.
HALF_LIVES = [1 * 86400, None]
CADENCES = [("hourly", 1), ("every 6h", 6), ("every 12h", 12), ("daily", 24),
            ("every 2 days", 48), ("weekly", 168)]
# Trailing-median window widths, in days, for the "don't chase spikes" filter.
MEDIAN_WIDTHS_DAYS = [7, 30]


def alpha_bps_for(dt, half_life):
    """1 - 2^(-dt/H), in bps, clamped to [1, 10000]. H is a HALF-LIFE: after H
    seconds the filter has given up half the weight on everything before it."""
    a = 1.0 - math.exp(-math.log(2) * float(dt) / half_life)
    return max(1, min(10_000, int(round(a * 10_000))))


def interval_mean_basefee(b0, b1):
    """BLOCK-weighted mean basefee over [b0, b1), from the full per-block series.
    (Not strictly time-weighted - see the module docstring for the measured
    difference, which is about 2%.)
    This is what the contract CANNOT see: it reads block.basefee at the poke
    block only. Included to show how much of the schedule dependence is the
    point sampling rather than the filter."""
    first, vals = gasseries.load()
    i0, i1 = b0 - first, b1 - first
    seg = [v for v in vals[max(0, i0):max(0, i1)] if v > 0]
    if not seg:
        return None
    return sum(seg) // len(seg)


def run(grid, every, filt, half_life=None, cap_mode="per_update",
        median_width_days=30):
    o = oracle_paths.fresh_oracle(oracle_paths.deploy_state())
    rows = list(range(0, len(grid), every))
    prev_ts = grid[rows[0]]["timestamp"]
    prev_block = None
    out = None
    n_capped = 0
    med = None
    if filt == "trailing_median":
        width = int(median_width_days * 8640)
        med = gasseries.trailing_median_series(
            [grid[j]["block"] for j in rows], width, stride=60, min_width=8640)
    peak_acc = peak_gas = 0.0
    for n, j in enumerate(rows):
        r = grid[j]
        dt = max(1, r["timestamp"] - prev_ts)
        prev_ts = r["timestamp"]
        if filt == "per_call":
            a = None
        elif filt == "trailing_median":
            a = 10_000          # the median IS the smoothing; no EMA on top
        else:
            a = alpha_bps_for(dt, half_life)
        gas_in = r["basefee"]
        if filt == "block_mean":
            m = interval_mean_basefee(prev_block, r["block"]) if prev_block else None
            gas_in = m or r["basefee"]
        elif filt == "trailing_median":
            if med[n] is None:
                prev_block = r["block"]
                continue        # inside warm-up: no window, so no update
            gas_in = med[n]
        cap = None
        if cap_mode == "per_day":
            cap = max(1, int(round(100 * dt / 86400.0)))   # 1%/day instead of 1%/update
        out = o.step(gas_in, [(r["plsx"][1], r["plsx"][0]),
                                    (r["inc"][1], r["inc"][0])],
                     timestamp=r["timestamp"], alpha_bps=a, cap_bps=cap)
        n_capped += 1 if out["capped"] else 0
        peak_acc = max(peak_acc, out["acceptedIndex"] / 1e18)
        peak_gas = max(peak_gas, out["blockspace"] / 1e18)
        prev_block = r["block"]
    return {"updates": len(rows), "accepted": out["acceptedIndex"] / 1e18,
            "raw": out["rawIndex"] / 1e18,
            "blockspace": out["blockspace"] / 1e18,
            "market": out["market"] / 1e18, "depth": out["depth"] / 1e18,
            "capped_share": n_capped / float(len(rows)),
            # the PEAK matters as much as the endpoint: it is the largest
            # obligation the policy would have placed on borrowers along the way.
            "accepted_peak": peak_acc, "blockspace_peak": peak_gas}


def main(stride=360):
    grid, _ = oracle_paths.load_grid(stride)
    ev = [json.loads(l) for l in open(os.path.join(rpc.DATA, "v4_events.jsonl"))]
    gaps = [ev[i + 1]["timestamp"] - ev[i]["timestamp"] for i in range(len(ev) - 1)]
    mean_gap_h = (sum(gaps) / float(len(gaps))) / 3600.0
    implied_hl_days = math.log(2) / math.log(1 / 0.9) * mean_gap_h / 24.0
    HALF_LIVES[1] = int(round(implied_hl_days * 86400))
    res = {"mean_actual_gap_hours": mean_gap_h,
           "per_call_implied_halflife_days_at_actual_cadence": implied_hl_days,
           "grid_rows": len(grid), "per_call": {}, "time_ema": {}, "per_day_cap": {}}

    print("actual mean poke interval %.1f h -> a 10%%/call filter there has a "
          "%.2f-day half-life; that is the matched half-life used below\n"
          % (mean_gap_h, implied_hl_days))
    print("%-13s %8s | %-28s | %s" % ("cadence", "updates",
                                      "deployed filter (10%/call)", "time filter, by half-life"))
    print("%-13s %8s | %9s %9s %8s | %s" % ("", "", "accepted", "raw", "gas", "  ".join(
        "H=%.1fd acc/gas" % (h / 86400.0) for h in HALF_LIVES)))
    for label, every in CADENCES:
        pc = run(grid, every, "per_call")
        res["per_call"][label] = pc
        line = "%-13s %8d | %9.4f %9.4f %8.3f |" % (label, pc["updates"], pc["accepted"],
                                                    pc["raw"], pc["blockspace"])
        res["time_ema"][label] = {}
        for h in HALF_LIVES:
            te = run(grid, every, "time_ema", half_life=h)
            res["time_ema"][label]["hl_1d" if h == 86400 else "hl_matched"] = te
            line += "  %7.4f/%5.3f" % (te["accepted"], te["blockspace"])
        im = run(grid, every, "block_mean", half_life=HALF_LIVES[1])
        res.setdefault("block_mean", {})[label] = im
        line += "  |  %7.4f/%5.3f" % (im["accepted"], im["blockspace"])
        pd = run(grid, every, "time_ema", half_life=HALF_LIVES[1], cap_mode="per_day")
        res["per_day_cap"][label] = pd
        line += "   percap %7.4f" % pd["accepted"]
        for wd in MEDIAN_WIDTHS_DAYS:
            tm = run(grid, every, "trailing_median", median_width_days=wd)
            res.setdefault("trailing_median_%dd" % wd, {})[label] = tm
            line += "  med%dd %7.4f/%5.3f" % (wd, tm["accepted"], tm["blockspace"])
        print(line)

    def spread(d, key="accepted"):
        vals = [v[key] for v in d.values()]
        return max(vals) - min(vals)
    res["spread_accepted_per_call"] = spread(res["per_call"])
    res["spread_accepted_time_ema"] = max(
        v["hl_matched"]["accepted"] for v in res["time_ema"].values()) - min(
        v["hl_matched"]["accepted"] for v in res["time_ema"].values())
    res["spread_gas_per_call"] = spread(res["per_call"], "blockspace")
    res["spread_gas_time_ema"] = max(
        v["hl_matched"]["blockspace"] for v in res["time_ema"].values()) - min(
        v["hl_matched"]["blockspace"] for v in res["time_ema"].values())
    res["spread_accepted_block_mean"] = spread(res["block_mean"])
    res["spread_gas_block_mean"] = spread(res["block_mean"], "blockspace")
    res["matched_half_life_days"] = HALF_LIVES[1] / 86400.0
    for wd in MEDIAN_WIDTHS_DAYS:
        d = res["trailing_median_%dd" % wd]
        res["spread_accepted_median_%dd" % wd] = spread(d)
        res["spread_gas_median_%dd" % wd] = spread(d, "blockspace")
        res["peak_accepted_median_%dd" % wd] = max(v["accepted_peak"] for v in d.values())
    res["peak_accepted_per_call"] = max(v["accepted_peak"] for v in res["per_call"].values())
    res["peak_accepted_time_ema"] = max(
        v["hl_matched"]["accepted_peak"] for v in res["time_ema"].values())
    print("\naccepted-index spread across cadences: deployed filter %.4f, "
          "time filter (matched half-life) %.4f" % (res["spread_accepted_per_call"],
                                                    res["spread_accepted_time_ema"]))
    print("blockspace spread across cadences:     deployed filter %.4f, "
          "time filter %.4f, time filter on block means %.4f"
          % (res["spread_gas_per_call"], res["spread_gas_time_ema"],
             res["spread_gas_block_mean"]))
    print("accepted spread, time filter on block means: %.4f"
          % res["spread_accepted_block_mean"])
    print("\nTRAILING-MEDIAN INPUT (median is the smoothing; no EMA on top)")
    print("  %-22s %12s %12s %14s" % ("filter", "spread acc", "spread gas", "worst peak acc"))
    print("  %-22s %12.4f %12.4f %14.4f" % (
        "deployed 10%/call", res["spread_accepted_per_call"],
        res["spread_gas_per_call"], res["peak_accepted_per_call"]))
    print("  %-22s %12.4f %12.4f %14.4f" % (
        "time EMA, matched HL", res["spread_accepted_time_ema"],
        res["spread_gas_time_ema"], res["peak_accepted_time_ema"]))
    for wd in MEDIAN_WIDTHS_DAYS:
        print("  %-22s %12.4f %12.4f %14.4f" % (
            "trailing median %dd" % wd, res["spread_accepted_median_%dd" % wd],
            res["spread_gas_median_%dd" % wd], res["peak_accepted_median_%dd" % wd]))
    json.dump(res, open(os.path.join(rpc.DATA, "smoothing.json"), "w"), indent=2)


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 360)

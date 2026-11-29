"""The comparison itself (steps 1, 4, 5-lite).

1,000 WPLS on 2026-07-11 23:53 UTC (block 27008995, V4's deploy), three ways:

  A  hold WPLS
  B  hold actual SunPLS      (bought on the real pair, real fee + impact + gas)
  C  hold hypothetical SunPLS under the proposed controller, for a stated
     oracle cadence, controller clock, health regime and P-to-R tracking model

Identical dates, identical entry mechanics, identical basket. Everything is
denominated in WPLS; no USD, no external price feed is consulted anywhere.

Purchasing power = position value (net of what it would cost to exit and spend)
divided by the cost of a fixed basket of chain activity at that same moment.
"""
import json, math, os, sys
import rpc, consts, basket, controller, gasseries, oracle_paths, v4model

GRID_STRIDE = 360
ENTRY_WPLS = 1000 * 10**18
SWAP_GAS = 150_000


# ── protocol state lookup ────────────────────────────────────────────────────
def load_protocol(stride=8640):
    p = os.path.join(rpc.DATA, "protocol_%d.jsonl" % stride)
    if not os.path.exists(p):
        return []
    return [json.loads(l) for l in open(p)]


def attach_block_times(proto, grid_rows):
    """protocol_*.jsonl rows carry a BLOCK but no timestamp, and step_lookup()
    keys on "timestamp" - so before this existed, every protocol lookup returned
    None and the measured system CR never reached the health function or the
    controller. Fixed by joining on the block number against the grid, which
    carries each block's real measured timestamp.

    Exact block matches only. The protocol stride (8,640) is a multiple of the
    grid stride (360), so all 136 rows match exactly; a row that did not match
    would be dropped rather than given a neighbouring block's time, because that
    would be presenting an interpolated observation as a measured one.

    Blast radius of the bug, checked rather than assumed: with system_cr_bps=None
    the CR branch of _currentHealthBps is skipped entirely, and the measured CR
    (154.56%) is above MIN_CR, bad debt is zero and pool coverage is 1,548,322
    bps - so every CR-dependent term would have been a no-op anyway. The
    published health results are unchanged; what the bug did block was pricing
    what a step costs borrowers.
    """
    gb = {r["block"]: r["timestamp"] for r in grid_rows}
    out = []
    for r in proto:
        ts = gb.get(r["block"])
        if ts is not None:
            out.append(dict(r, timestamp=ts))
    return out


def step_lookup(rows, key="timestamp"):
    """last-known-value lookup, no interpolation"""
    rows = [r for r in rows if r.get(key) is not None]
    rows.sort(key=lambda r: r[key])

    def f(ts):
        lo, hi, best = 0, len(rows) - 1, None
        while lo <= hi:
            mid = (lo + hi) // 2
            if rows[mid][key] <= ts:
                best = rows[mid]; lo = mid + 1
            else:
                hi = mid - 1
        return best
    return f


# ── health (excluding the index-staleness term, which the controller owns) ───
def health_at(grid_row, proto_row, regime):
    oracle_healthy = True if regime == "keeper" else grid_row.get("oracleHealthy")
    cr = proto_row.get("systemHealth") if proto_row else None
    return v4model.health_bps(oracle_healthy, cr,
                              proto_row.get("badDebt") if proto_row else 0,
                              proto_row.get("totalDebt") if proto_row else 0,
                              proto_row.get("poolDeposits") if proto_row else None,
                              index_age_s=None)


# ── transmission of the policy bias into the market price ────────────────────
def transmission(bias_series, model, halflife_days=14.0, beta=0.3):
    """bias_series: [(ts, bias)] step function. Returns [(ts, factor)]."""
    if model == "none":
        return [(ts, 1.0) for ts, _ in bias_series]
    if model == "immediate":
        return list(bias_series)
    if model == "weak":
        return [(ts, b ** beta) for ts, b in bias_series]
    if model == "lagged":
        out = []
        cur = 0.0  # log-space follower
        prev_ts = bias_series[0][0] if bias_series else 0
        lam = math.log(2) / (halflife_days * 86400.0)
        for ts, b in bias_series:
            dt = max(0, ts - prev_ts)
            prev_ts = ts
            w = 1 - math.exp(-lam * dt)
            cur += w * (math.log(b) - cur)
            out.append((ts, math.exp(cur)))
        return out
    raise ValueError(model)


# ── the run ──────────────────────────────────────────────────────────────────
def run(oracle_cadence="hourly", epoch_hours=24, health_regime="measured",
        tracking="immediate", profile="retail", grid_rows=None, proto=None,
        daily_cap=controller.SIM_DAILY_BIAS_CAP, k=controller.SIM_CONVERGENCE_K,
        confirm=controller.SIM_CONFIRM_UPDATES, require_health=10000,
        gas_window=360, entry_wpls=ENTRY_WPLS, stale_policy="reset",
        solvency_floor_bps=controller.SIM_SOLVENCY_FLOOR_BPS):
    cadence_map = {"hourly": 1, "6h": 6, "daily": 24, "2day": 48}
    if oracle_cadence == "actual":
        path = oracle_paths.actual_path()
    else:
        path = oracle_paths.replay_cadence(grid_rows, cadence_map[oracle_cadence],
                                           label=oracle_cadence)
    if proto and proto[0].get("timestamp") is None:
        proto = attach_block_times(proto, grid_rows)
    pr = step_lookup(proto) if proto else (lambda ts: None)
    gr = step_lookup(grid_rows)

    readings = []
    for p in path["series"]:
        g = gr(p["ts"]) or {}
        proto_row = pr(p["ts"]) or {}
        h = health_at(g, proto_row, health_regime)
        # systemHealth is the vault's own systemCR in bps (SunPLS_Vault_RAI.sol
        # getSystemState). Passed through so the controller can price what a step
        # costs borrowers instead of only how fast it is allowed to take it.
        readings.append({"ts": p["ts"], "functionalAccepted": p["accepted"],
                         "nativeAccepted": p["accepted"], "indexTs": p["ts"],
                         "healthBps": h,
                         "crBps": proto_row.get("systemHealth")})
    sim = controller.simulate_clocked(
        readings, epoch_seconds=epoch_hours * 3600, mode="v4-bias",
        daily_bias_cap=daily_cap, k=k, confirm_epochs=confirm,
        require_health_bps=require_health, stale_policy=stale_policy,
        solvency_floor_bps=solvency_floor_bps,
        start_ts=grid_rows[0]["timestamp"], end_ts=grid_rows[-1]["timestamp"])
    bias = [(t["ts"], t["bias"]) for t in sim["trajectory"]]
    if not bias:
        bias = [(grid_rows[0]["timestamp"], 1.0)]
    factor = transmission(bias, tracking)
    fl = step_lookup([{"timestamp": ts, "f": f} for ts, f in factor])

    # entry
    e = grid_rows[0]
    we = gasseries.window(e["block"], gas_window)
    if we is None:
        raise RuntimeError("no gas window at the entry block %d" % e["block"])
    entry_gas = SWAP_GAS * we["median"]
    swap_in = entry_wpls - entry_gas
    sun_r0, sun_r1 = e["sun"][0], e["sun"][1]   # token0 = SunPLS, token1 = WPLS
    tokens = basket.amount_out(swap_in, sun_r1, sun_r0)

    series = []
    skipped_no_window = 0
    for r in grid_rows:
        w = gasseries.window(r["block"], gas_window)
        if w is None:
            # no full gas window for this block (it sits past the end of the
            # measured basefee series). Skipped, not substituted: falling back to
            # the block's spot basefee would turn one sample of a 500x-tailed
            # variable into a day's cost.
            skipped_no_window += 1
            continue
        rr = dict(r, basefee=w["median"])
        bc = basket.basket_cost(rr, profile)
        if bc is None:
            continue
        cost = bc["total_wpls"]
        s0, s1 = r["sun"][0], r["sun"][1]
        exit_gas = SWAP_GAS * rr["basefee"] / 1e18
        out_wpls = basket.amount_out(tokens, s0, s1) / 1e18
        p_market = (s1 / s0) if s0 else None
        f = (fl(r["timestamp"]) or {"f": 1.0})["f"]
        v_wpls = entry_wpls / 1e18
        v_sun = out_wpls                      # mark to market, gross
        v_hyp = out_wpls * f
        v_sun_net = max(0.0, out_wpls - exit_gas)
        v_hyp_net = max(0.0, out_wpls * f - exit_gas)
        series.append({
            "ts": r["timestamp"], "block": r["block"], "cost": cost,
            "bias": (fl(r["timestamp"]) or {"f": 1.0})["f"],
            "p_market": p_market,
            "oracle_p": (r.get("oracleP") or 0) / 1e18,
            "R": (r.get("R") or 0) / 1e18,
            "pp_wpls": v_wpls / cost, "pp_sun": v_sun / cost, "pp_hyp": v_hyp / cost,
            "pp_sun_net": v_sun_net / cost, "pp_hyp_net": v_hyp_net / cost,
            "v_wpls": v_wpls, "v_sun": v_sun, "v_hyp": v_hyp,
            "exit_gas_wpls": exit_gas, "basefee_window_median": rr["basefee"],
            "basefee_spot": r["basefee"], "gas_share": bc["gas_wpls"] / cost,
        })

    def metrics(key, base=None):
        """base=None indexes the series to its own entry, which measures
        preservation AFTER entry and makes entry costs cancel. Passing a common
        base (the WPLS position's entry purchasing power) instead measures how
        much of the ORIGINAL 1,000 WPLS of purchasing power survives, entry and
        exit costs included. Both are reported; the common base is the headline."""
        vals = [(s["ts"], s[key]) for s in series]
        if base is None:
            base = vals[0][1]
        idx = [(ts, v / base) for ts, v in vals]
        peak = -1e30
        dd = 0.0
        dd_ts = None
        for ts, v in idx:
            peak = max(peak, v)
            d = v / peak - 1
            if d < dd:
                dd, dd_ts = d, ts
        mn = min(idx, key=lambda x: x[1])
        return {"final_rel": idx[-1][1], "min_rel": mn[1], "min_ts": mn[0],
                "max_drawdown": dd, "max_drawdown_ts": dd_ts,
                "entry_rel": idx[0][1], "entry_abs": base,
                "final_abs": idx[-1][1] * base}

    return {
        "config": {"oracle_cadence": oracle_cadence, "epoch_hours": epoch_hours,
                   "health_regime": health_regime, "tracking": tracking,
                   "profile": profile, "daily_cap": daily_cap, "k": k,
                   "confirm_epochs": confirm, "require_health_bps": require_health,
                   "stale_policy": stale_policy,
                   "solvency_floor_bps": solvency_floor_bps,
                   "oracle_updates": len(path["series"]),
                   "rows_skipped_no_gas_window": skipped_no_window,
                   "entry_wpls": entry_wpls / 1e18,
                   "entry_gas_wpls": entry_gas / 1e18,
                   "entry_drag_pct": 100 * (1 - (basket.amount_out(
                       swap_in, e["sun"][1], e["sun"][0]) / 1e18 * (e["sun"][1] / e["sun"][0]))
                       / (entry_wpls / 1e18))},
        "controller": {"final_bias": sim["final_bias"], "steps": len(sim["steps"]),
                       "epochs": sim["epochs"], "skipped_stale": sim["skipped_stale"],
                       "skipped_health": sim["skipped_health"],
                       "clamped_solvency": sim["clamped_solvency"],
                       "frozen_solvency": sim["frozen_solvency"],
                       "min_cr_bps": sim["min_cr_bps"],
                       "peak_bias": sim["peak_bias"]},
        "metrics": {"wpls": metrics("pp_wpls"), "sun": metrics("pp_sun"),
                    "hyp": metrics("pp_hyp"), "sun_net": metrics("pp_sun_net"),
                    "hyp_net": metrics("pp_hyp_net")},
        # One denominator for all three: 1,000 WPLS / the basket cost at entry.
        "metrics_common": {
            "basis": "1000 WPLS / entry basket cost; net of entry and exit costs",
            "entry_pp": series[0]["pp_wpls"],
            "wpls": metrics("pp_wpls", series[0]["pp_wpls"]),
            "sun": metrics("pp_sun_net", series[0]["pp_wpls"]),
            "hyp": metrics("pp_hyp_net", series[0]["pp_wpls"])},
        "index_final": path["series"][-1]["accepted"] if path["series"] else None,
        "series": series,
        "bias_series": bias,
    }

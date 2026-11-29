"""Fix 1, measured: what raising R costs borrowers, and the bound that stops it.

Raising R to defend holder purchasing power is not a free lunch and not a policy
knob - it is a transfer. Borrower debt is denominated in SunPLS, so

    CR = C / (D * R)

and every 1% added to R subtracts 1% from every borrower's collateral ratio. The
protocol manufactures no purchasing power by raising R; it moves collateral from
borrowers to holders, and the capacity to do that is the collateral surplus,
which is a STOCK that is consumed once.

The deployed-style policy limit (0.25%/day) bounds the RATE and says nothing
about the stock. This script measures three things against the real measured
index path and the real measured system CR:

  1. the budget      - how far R may rise before each vault threshold, from the
                       measured system CR and from a fresh mint at the 150% floor
  2. the exposure    - what full tracking of the measured V4 index, and of the
                       measured retail basket, would have done to that CR
  3. the bound       - the same controller with solvency_floor_bps engaged

Vault thresholds are read from SunPLS_Vault_RAI.sol, not assumed:
MIN_CR 150% (mint) / REDEEM_CR 130% / LIQ_CR 110%.

Nothing here touches a deployed contract. This is the simulator only.
"""
import json, math, os, sys
import backtest, controller, oracle_paths, rpc

OUT = os.path.join(rpc.DATA, "solvency.json")
GAS_WINDOW = 8640

MIN_CR, REDEEM_CR, LIQ_CR = 1.50, 1.30, 1.10


def budget_table(cr_now):
    """The one-time stock, from two starting points."""
    rows = []
    for label, cr0 in (("measured system CR", cr_now), ("fresh mint at the 150% floor", MIN_CR)):
        row = {"label": label, "cr0": cr0}
        for name, T in (("redeem_130", REDEEM_CR), ("liq_110", LIQ_CR)):
            row[name] = cr0 / T - 1.0
            for yrs in (1, 3, 5, 10):
                row["%s_per_yr_%dy" % (name, yrs)] = math.exp(math.log(cr0 / T) / yrs) - 1.0
        rows.append(row)
    return rows


def cr_after(cr0, x):
    """CR once R has risen by factor x."""
    return cr0 / x


def main(stride=360):
    grid, allrows = oracle_paths.load_grid(stride)
    proto = backtest.load_protocol(8640)
    cr_bps = [p["systemHealth"] for p in proto if p.get("systemHealth")]
    cr_now = (sum(cr_bps) / float(len(cr_bps))) / 10_000.0
    res = {"meta": {"grid_rows": len(grid), "proto_rows": len(proto),
                    "cr_measured_bps_min": min(cr_bps), "cr_measured_bps_max": max(cr_bps),
                    "cr_used": cr_now,
                    "thresholds": {"mint": MIN_CR, "redeem": REDEEM_CR, "liq": LIQ_CR}}}
    res["budget"] = budget_table(cr_now)

    print("measured system CR %.2f%% (range %.2f-%.2f%% over %d samples)\n"
          % (cr_now * 100, min(cr_bps) / 100.0, max(cr_bps) / 100.0, len(cr_bps)))
    print("THE BUDGET - how far R may rise, total, ever (absent fresh collateral)")
    for r in res["budget"]:
        print("  from %-28s  %+6.1f%% to the 130%% redemption zone, %+6.1f%% to 110%% liquidation"
              % (r["label"], r["redeem_130"] * 100, r["liq_110"] * 100))
    r = res["budget"][1]
    print("  spread over time, with the stability fee at zero:")
    for yrs in (1, 3, 5, 10):
        print("     %2d yr -> %5.2f%%/yr (to 130%%)   %5.2f%%/yr (to 110%%)"
              % (yrs, r["redeem_130_per_yr_%dy" % yrs] * 100, r["liq_110_per_yr_%dy" % yrs] * 100))

    # ── 2. the exposure ─────────────────────────────────────────────────────
    idx = oracle_paths.actual_path()["series"]
    idx_final = idx[-1]["accepted"]
    idx_peak = max(x["accepted"] for x in idx)
    exposure = {}
    for label, x in (("V4 accepted index, final", idx_final),
                     ("V4 accepted index, peak", idx_peak),
                     ("retail basket cost, 140d drift", 1.323),
                     ("retail basket cost, 15 Oct peak", 14.90),
                     ("what 0.25%/day PERMITS over 140d", 1.0025 ** 140)):
        exposure[label] = {"x": x, "cr_from_measured": cr_after(cr_now, x),
                           "cr_from_floor_mint": cr_after(MIN_CR, x),
                           "liquidates_floor_mint": cr_after(MIN_CR, x) < LIQ_CR,
                           "redeemable_floor_mint": cr_after(MIN_CR, x) < REDEEM_CR}
    res["exposure"] = exposure
    print("\nTHE EXPOSURE - what fully defending each move would do to a vault minted at 150%")
    print("  %-38s %9s %12s %12s" % ("move R would have to make", "factor", "CR after", "verdict"))
    for k, v in exposure.items():
        verdict = ("LIQUIDATED" if v["liquidates_floor_mint"]
                   else ("redeemable" if v["redeemable_floor_mint"] else "safe"))
        print("  %-38s %9.3f %11.2f%% %12s" % (k, v["x"], v["cr_from_floor_mint"] * 100, verdict))

    # ── 3. the bound ────────────────────────────────────────────────────────
    # Same measured index path, same clock, same health regime. The only
    # difference is whether the controller is allowed to price what a step costs.
    scenarios = [
        ("deployed-style: k=0.5, 0.25%/day", dict(k=0.5, daily_cap=0.0025)),
        ("aggressive: k=1.0, 2%/day",        dict(k=1.0, daily_cap=0.02)),
        ("full tracking: k=1.0, no rate cap", dict(k=1.0, daily_cap=1e9)),
    ]
    runs = {}
    print("\nTHE BOUND - same index path and clock, solvency floor %d bps (130%% + 5%%)"
          % controller.SIM_SOLVENCY_FLOOR_BPS)
    print("  %-36s %-10s %9s %9s %10s %8s %8s"
          % ("controller", "bound", "final R", "peak R", "min CR", "clamped", "frozen"))
    for label, kw in scenarios:
        for bound, floor in (("off", None), ("on", controller.SIM_SOLVENCY_FLOOR_BPS)):
            r = backtest.run(oracle_cadence="hourly", epoch_hours=24,
                             health_regime="keeper", tracking="immediate",
                             profile="retail", grid_rows=grid, proto=proto,
                             gas_window=GAS_WINDOW, stale_policy="reset",
                             solvency_floor_bps=floor, **kw)
            c = r["controller"]
            mincr = (c["min_cr_bps"] or 0) / 100.0
            runs["%s | bound %s" % (label, bound)] = {
                "controller": c,
                "pp_hyp_final_rel": r["metrics"]["hyp"]["final_rel"],
                "pp_hyp_common_final_rel": r["metrics_common"]["hyp"]["final_rel"],
                "pp_wpls_common_final_rel": r["metrics_common"]["wpls"]["final_rel"],
                "floor_mint_cr_after": MIN_CR / c["peak_bias"],
                "floor_mint_liquidated": (MIN_CR / c["peak_bias"]) < LIQ_CR,
                "floor_mint_redeemable": (MIN_CR / c["peak_bias"]) < REDEEM_CR,
            }
            print("  %-36s %-10s %+8.2f%% %+8.2f%% %9.2f%% %8d %8d"
                  % (label, bound, (c["final_bias"] - 1) * 100,
                     (c["peak_bias"] - 1) * 100, mincr,
                     c["clamped_solvency"], c["frozen_solvency"]))
    res["runs"] = runs

    # what the holder actually got for it, in the one scenario that moves
    print("\n  holder purchasing power, retail basket, common denominator:")
    for k, v in runs.items():
        print("     %-46s hyp %+7.2f%%  (WPLS %+7.2f%%)"
              % (k, (v["pp_hyp_common_final_rel"] - 1) * 100,
                 (v["pp_wpls_common_final_rel"] - 1) * 100))

    json.dump(res, open(OUT, "w"), indent=1)
    print("\nwrote %s" % OUT)


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 360)

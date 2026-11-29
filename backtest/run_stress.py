import json, sys
import rpc, stress

SCEN = [
    dict(label="S0 calm, immediate tracking", tracking="immediate"),
    dict(label="S1 gas shock x4 (7d) then decay", tracking="immediate",
         gas_shock=(30, 4.0, 7, 14)),
    dict(label="S2 liquidity -40% over 30d", tracking="immediate",
         liq_withdraw=(30, 0.40, 30)),
    dict(label="S3 bust: liq -40% + gas x4", tracking="immediate",
         liq_withdraw=(30, 0.40, 30), gas_shock=(30, 4.0, 7, 14)),
    dict(label="S4 bust, delayed tracking (14d half-life)", tracking="lagged",
         liq_withdraw=(30, 0.40, 30), gas_shock=(30, 4.0, 7, 14)),
    dict(label="S5 bust, weak tracking (beta=0.3)", tracking="weak",
         liq_withdraw=(30, 0.40, 30), gas_shock=(30, 4.0, 7, 14)),
    dict(label="S6 bust, no tracking (P ignores R)", tracking="none",
         liq_withdraw=(30, 0.40, 30), gas_shock=(30, 4.0, 7, 14)),
    dict(label="S7 bust + keeper outage 10d", tracking="immediate",
         liq_withdraw=(30, 0.40, 30), gas_shock=(30, 4.0, 7, 14),
         keeper_outage=(32, 10)),
    dict(label="S8 bust, 10 vaults spread 140-200%", tracking="immediate",
         liq_withdraw=(30, 0.40, 30), gas_shock=(30, 4.0, 7, 14), book="spread_10"),
    dict(label="S9 bust, 10 vaults wide 132-300%", tracking="immediate",
         liq_withdraw=(30, 0.40, 30), gas_shock=(30, 4.0, 7, 14), book="wide_10"),
    dict(label="S10 bust, 10 vaults wide, daily pokes", tracking="immediate",
         liq_withdraw=(30, 0.40, 30), gas_shock=(30, 4.0, 7, 14), book="wide_10",
         poke_hours=24),
    dict(label="S11 bust, 10 vaults wide, 2-day pokes (real cadence)",
         tracking="immediate", liq_withdraw=(30, 0.40, 30),
         gas_shock=(30, 4.0, 7, 14), book="wide_10", poke_hours=48),
    dict(label="S12 bust, 10 vaults wide, DELAYED tracking", tracking="lagged",
         liq_withdraw=(30, 0.40, 30), gas_shock=(30, 4.0, 7, 14), book="wide_10"),
    dict(label="S13 bust, 10 vaults wide, WEAK tracking", tracking="weak",
         liq_withdraw=(30, 0.40, 30), gas_shock=(30, 4.0, 7, 14), book="wide_10"),
    dict(label="S14 bust, 10 vaults wide, NO tracking", tracking="none",
         liq_withdraw=(30, 0.40, 30), gas_shock=(30, 4.0, 7, 14), book="wide_10"),
    dict(label="S15 bust, 10 vaults spread, DELAYED tracking", tracking="lagged",
         liq_withdraw=(30, 0.40, 30), gas_shock=(30, 4.0, 7, 14), book="spread_10"),
    dict(label="S16 calm, 10 vaults wide, DELAYED tracking", tracking="lagged",
         book="wide_10"),
    dict(label="S17 bust, wide, delayed, keeper outage 10d", tracking="lagged",
         liq_withdraw=(30, 0.40, 30), gas_shock=(30, 4.0, 7, 14), book="wide_10",
         keeper_outage=(32, 10)),
    # Initialization: activating on inherited oracle state vs. a defined warm-up
    dict(label="W0 calm, activate on inherited state", tracking="immediate"),
    dict(label="W1 calm, 14-day warm-up then anchor", tracking="immediate",
         warmup_days=14),
    dict(label="W2 calm, 30-day warm-up then anchor", tracking="immediate",
         warmup_days=30),
    dict(label="W3 calm, 60-day warm-up then anchor", tracking="immediate",
         warmup_days=60),
    dict(label="W4 bust, wide, delayed, 30-day warm-up", tracking="lagged",
         liq_withdraw=(30, 0.40, 30), gas_shock=(30, 4.0, 7, 14), book="wide_10",
         warmup_days=30),
]

def main():
    st = stress.live_state()
    print("live state: P=%.6f R=%.6f debt=%.2f coll=%.2f basefee=%d gwei=%.0f"
          % (st["P"] / 1e18, st["R"] / 1e18, st["totalDebt"] / 1e18,
             st["totalCollateral"] / 1e18, st["basefee"], st["basefee"] / 1e9))
    out = []
    print("\n%-44s %9s %6s %8s %8s %8s %7s %8s %12s %12s" % (
        "scenario", "bias", "steps", "PPsun", "PPsunmin", "PPwpls",
        "minCR", "maxelig", "gross extr", "net extr"))
    for s in SCEN:
        r = stress.simulate(st, **s)
        res = r["result"]
        print("%-44s %+8.3f%% %6d %7.2f%% %7.2f%% %7.2f%% %6.1f%% %7.1f%% %12.0f %12.0f" % (
            s["label"], (res["final_bias"] - 1) * 100, res["steps_taken"],
            (res["holder_sun"]["final"] - 1) * 100, (res["holder_sun"]["min"] - 1) * 100,
            (res["holder_wpls"]["final"] - 1) * 100,
            res["min_cr_sys"] * 100, res["max_eligible_frac"] * 100,
            res["max_extract_wpls"], res["max_extract_net_wpls"]))
        out.append({k: v for k, v in r.items() if k != "rows"})
        out[-1]["rows_daily"] = [x for x in r["rows"] if x["h"] % 24 == 0]
    # Pin the live starting state into the output: this simulation begins from
    # chain head, so re-running it on another day legitimately gives different
    # numbers. Recording the snapshot makes any two runs comparable.
    out = {"live_state": {k: (v if not isinstance(v, list) else [str(x) for x in v])
                          for k, v in st.items()},
           "generated_at": int(__import__("time").time()),
           "scenarios": out}
    json.dump(out, open(rpc.DATA + "/stress_results.json", "w"), indent=1)
    print("\nwrote data/stress_results.json")

if __name__ == "__main__":
    main()

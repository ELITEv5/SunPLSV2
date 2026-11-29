"""Step 3, gas leg in isolation: does V4's blockspace reading describe gas, or
does it describe when somebody happened to poke it?

Uses the full-resolution basefee series (every block from V4's deploy to head,
measured, zero missing) and replays only the gas EMA - no reserves, no index -
at the real update cadence and at candidate fixed cadences. The comparison
targets are the time-weighted statistics of the same series, which are what
"the price of blockspace over this period" actually means.
"""
import json, os, statistics as stat, struct, sys
import rpc, consts

ALPHA = 1000
INIT = consts.V4_CFG["initialGasPrice"]


def load():
    man = json.load(open(os.path.join(rpc.DATA, "basefee_manifest.json")))
    raw = open(os.path.join(rpc.DATA, "basefee.bin"), "rb").read()
    vals = struct.unpack("<%dQ" % man["count"], raw)
    return man["first_block"], vals


def ema_over(samples):
    s = INIT
    for v in samples:
        if v > 0:
            s = (ALPHA * v + (10_000 - ALPHA) * s) // 10_000
    return s


def main():
    first, vals = load()
    ev = [json.loads(l) for l in open(os.path.join(rpc.DATA, "v4_events.jsonl"))]
    nz = [v for v in vals if v > 0]
    out = {"blocks": len(vals), "period_mean_x": stat.mean(nz) / INIT,
           "period_median_x": stat.median(nz) / INIT,
           "period_p95_x": sorted(nz)[int(0.95 * len(nz))] / INIT,
           "period_max_x": max(nz) / INIT,
           "chain_smoothed_now_x": ev[-1]["smoothedGas"] / INIT,
           "chain_rawgas_at_last_update_x": ev[-1]["rawGas"] / INIT,
           "updates": len(ev)}

    # EMA fed by the actual update blocks (reproduces the live contract exactly)
    actual = ema_over([vals[e["block"] - first] for e in ev])
    out["ema_actual_cadence_x"] = actual / INIT
    out["ema_actual_matches_chain"] = (actual == ev[-1]["smoothedGas"])

    # candidate fixed cadences, same window
    lo = ev[0]["block"] - first
    hi = ev[-1]["block"] - first
    out["cadences"] = {}
    for label, stride in (("30min", 175), ("1h", 350), ("6h", 2100),
                          ("12h", 4200), ("daily", 8400), ("2day", 16800),
                          ("weekly", 58800)):
        samples = [vals[i] for i in range(lo, hi + 1, stride)]
        e = ema_over(samples)
        out["cadences"][label] = {"samples": len(samples), "ema_x": e / INIT,
                                  "sample_mean_x": stat.mean(samples) / INIT,
                                  "sample_median_x": stat.median(samples) / INIT}

    # how much of the 20%-weighted index leg each reading implies
    def leg(x):
        return 0.2 * x
    out["index_contribution"] = {
        "chain_smoothed": leg(out["chain_smoothed_now_x"]),
        "true_period_mean": leg(out["period_mean_x"]),
        "true_period_median": leg(out["period_median_x"]),
        "hourly_ema": leg(out["cadences"]["1h"]["ema_x"]),
        "daily_ema": leg(out["cadences"]["daily"]["ema_x"]),
    }
    print(json.dumps(out, indent=2))
    json.dump(out, open(os.path.join(rpc.DATA, "gas_sampling.json"), "w"), indent=2)


if __name__ == "__main__":
    main()

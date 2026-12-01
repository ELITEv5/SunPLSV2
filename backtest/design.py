"""Candidate index designs, scored against what collateral can actually fund.

The question this answers is not "which index tracks chain cost best" but
"which index can a 150%-floor CDP fund for a decade without expropriating
borrowers". Those are different questions and the second one is binding.

For each candidate: the drift it would ask R to make, how much cadence
dependence it carries, the worst peak obligation it would place on a vault
minted at the floor, how many years of runway a 150% floor gives it, and the
floor it would need for 10 and 20 years.

Nothing here touches a deployed contract.
"""
import json, math, os, sys
import consts, gasseries, oracle_paths, rpc
from v4model import V4Oracle, Route

OUT = os.path.join(rpc.DATA, "design.json")
WINDOW_DAYS = 140.0
LIQ, RED, MINT = 1.10, 1.30, 1.50
CADENCES = [("hourly", 1), ("every 6h", 6), ("daily", 24), ("every 2 days", 48),
            ("weekly", 168)]


def oracle_with(weights, deploy):
    cfg = dict(consts.V4_CFG)
    cfg["blockspaceWeightBps"], cfg["marketAccessWeightBps"], \
        cfg["liquidityDepthWeightBps"] = weights
    routes = []
    for i, name in enumerate(("plsx", "inc")):
        rin, rout = deploy[name]
        routes.append(Route(name, oracle_paths.TRADE[i], oracle_paths.INIT_SLIP[i],
                            0, rin, rout, token_in_is_wpls=True))
    return V4Oracle(cfg, routes, initial_wpls_depth=cfg["initialWplsDepth"])


def run(grid, every, weights, deploy, gas="per_call", median_days=30):
    o = oracle_with(weights, deploy)
    idx = list(range(0, len(grid), every))
    med = None
    if gas == "median":
        med = gasseries.trailing_median_series(
            [grid[j]["block"] for j in idx], int(median_days * 8640),
            stride=60, min_width=8640)
    out, peak = None, 0.0
    for n, j in enumerate(idx):
        r = grid[j]
        gas_in, a = r["basefee"], None
        if gas == "median":
            if med[n] is None:
                continue
            gas_in, a = med[n], 10_000
        out = o.step(gas_in, [(r["plsx"][1], r["plsx"][0]), (r["inc"][1], r["inc"][0])],
                     timestamp=r["timestamp"], alpha_bps=a)
        peak = max(peak, out["acceptedIndex"] / 1e18)
    return {"updates": len(idx), "accepted": out["acceptedIndex"] / 1e18, "peak": peak}


def score(final, peak):
    g = final ** (365.0 / WINDOW_DAYS) - 1.0
    runway = (math.log(MINT / RED) / math.log(1 + g)) if g > 0 else float("inf")
    need = {}
    for T in (10, 20):
        need[T] = RED * (1 + g) ** T if g > 0 else RED
    return {"drift_annual": g, "runway_years_at_150": runway,
            "floor_needed_10y": need[10], "floor_needed_20y": need[20],
            "floor_mint_cr_at_peak": MINT / peak if peak else None}


def main(stride=360):
    grid, _ = oracle_paths.load_grid(stride)
    deploy = oracle_paths.deploy_state()
    cands = [
        ("A  deployed: 20/40/40, per-call gas EMA", (2000, 4000, 4000), "per_call"),
        ("B  deployed weights, 30-day median gas", (2000, 4000, 4000), "median"),
        ("C  gas at 5%: 500/4750/4750, 30d median", (500, 4750, 4750), "median"),
        ("D  no blockspace: 0/50/50", (0, 5000, 5000), "per_call"),
    ]
    res = {"window_days": WINDOW_DAYS, "thresholds": {"mint": MINT, "redeem": RED, "liq": LIQ},
           "candidates": {}}
    print("%-40s %8s %8s %9s %8s %9s %9s %9s" % (
        "candidate", "final", "peak", "drift/yr", "spread", "runway", "floor 10y", "CR@peak"))
    for label, w, gas in cands:
        byc = {}
        for cl, every in CADENCES:
            byc[cl] = run(grid, every, w, deploy, gas=gas)
        base = byc["hourly"]
        spread = max(v["accepted"] for v in byc.values()) - min(v["accepted"] for v in byc.values())
        worst_peak = max(v["peak"] for v in byc.values())
        sc = score(base["accepted"], worst_peak)
        res["candidates"][label] = {"weights": w, "gas_input": gas, "by_cadence": byc,
                                    "cadence_spread": spread, "worst_peak": worst_peak,
                                    "hourly_final": base["accepted"], **sc}
        print("%-40s %8.4f %8.4f %+8.1f%% %8.4f %8.2fy %8.0f%% %8.1f%%" % (
            label, base["accepted"], worst_peak, sc["drift_annual"] * 100, spread,
            min(sc["runway_years_at_150"], 99.99), min(sc["floor_needed_10y"] * 100, 99999),
            sc["floor_mint_cr_at_peak"] * 100))
    json.dump(res, open(OUT, "w"), indent=1)
    print("\nwrote %s" % OUT)


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 360)

"""Step 4: purchasing power measured independently of the controller.

A basket is a FIXED set of chain activities, fixed once and never re-weighted.
Its cost is recomputed at each sample from measured chain state (basefee, pool
reserves) and expressed in WPLS. Nothing here consults V4, so "did tracking V4
preserve useful access?" becomes a question this series can answer rather than
assume.

Three profiles are priced, because the answer turns out to depend on trade size
(V4's market-access leg is calibrated to a 520,615,512 WPLS trade):

  retail     100 PLS transfers, 20 ERC-20 transfers, 5 swaps of 10,000 WPLS,
             2 vault interactions
  treasury   1,000 PLS transfers, 200 ERC-20 transfers, 50 swaps of
             1,000,000 WPLS, 20 vault interactions
  whale      100 PLS transfers, 50 swaps of 10,000,000 WPLS, 20 vault
             interactions

Cost of a swap = WPLS given up versus executing at the pool's spot price, i.e.
the 0.29% PulseX fee PLUS price impact. V4's market-access leg measures only the
impact part, which is why both are reported separately.

Swap volume is split evenly between the PLSX/WPLS and INC/WPLS routes - the same
two routes V4 reads, so no route the index cannot see enters the basket.
"""
PULSEX_FEE_NUM = 9971   # PulseX V1: 0.29%
PULSEX_FEE_DEN = 10000
SWAP_GAS = 150_000

PROFILES = {
    "retail":   {"gas": [(100, 21_000), (20, 65_000), (5, SWAP_GAS), (2, 250_000)],
                 "swaps": [("plsx", 10_000, 3), ("inc", 10_000, 2)]},
    "treasury": {"gas": [(1000, 21_000), (200, 65_000), (50, SWAP_GAS), (20, 250_000)],
                 "swaps": [("plsx", 1_000_000, 25), ("inc", 1_000_000, 25)]},
    "whale":    {"gas": [(100, 21_000), (50, SWAP_GAS), (20, 250_000)],
                 "swaps": [("plsx", 10_000_000, 25), ("inc", 10_000_000, 25)]},
}


def amount_out(amount_in, reserve_in, reserve_out):
    """PulseX V1 getAmountOut (fee included)."""
    ain = amount_in * PULSEX_FEE_NUM
    return (ain * reserve_out) // (reserve_in * PULSEX_FEE_DEN + ain)


def swap_costs_wpls(amount_in, reserve_in, reserve_out):
    """(total cost, impact-only cost) in WPLS wei, valued back at spot."""
    spot_out = (amount_in * reserve_out) // reserve_in
    if spot_out == 0:
        return None
    out_fee = amount_out(amount_in, reserve_in, reserve_out)
    out_nofee = (amount_in * reserve_out) // (reserve_in + amount_in)
    total = ((spot_out - out_fee) * reserve_in) // reserve_out
    impact = ((spot_out - out_nofee) * reserve_in) // reserve_out
    return total, impact


def _routes(row):
    """Both V4 routes have token0 = PLSX/INC and token1 = WPLS, so the WPLS side
    (reserve_in for a WPLS-funded swap) is r1."""
    return {"plsx": (row["plsx"][1], row["plsx"][0]),
            "inc": (row["inc"][1], row["inc"][0])}


def basket_cost(row, profile="retail"):
    if row.get("basefee") is None or row.get("plsx") is None or row.get("inc") is None:
        return None
    spec = PROFILES[profile]
    gas_units = sum(n * g for n, g in spec["gas"])
    gas_cost = gas_units * row["basefee"]
    res = _routes(row)
    trade_total = trade_impact = 0
    for route, size, count in spec["swaps"]:
        rin, rout = res[route]
        c = swap_costs_wpls(size * 10**18, rin, rout)
        if c is None:
            return None
        trade_total += c[0] * count
        trade_impact += c[1] * count
    return {"profile": profile, "gas_units": gas_units,
            "gas_wpls": gas_cost / 1e18,
            "trade_wpls": trade_total / 1e18,
            "trade_impact_wpls": trade_impact / 1e18,
            "total_wpls": (gas_cost + trade_total) / 1e18}


def access_metrics(row):
    """Not costs - capacity measures, for context."""
    if row.get("plsx") is None:
        return None
    res = _routes(row)
    out = {}
    for name, (rin, rout) in res.items():
        out[name + "_wpls_depth"] = rin / 1e18
        # WPLS in needed to move the marginal price 1%
        out[name + "_wpls_for_1pct"] = (rin * 100 // 19900 * 2) / 1e18
    return out

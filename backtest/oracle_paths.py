"""Step 3: replay V4 at candidate cadences over the measured history.

The actual-cadence path is NOT reconstructed - it is the 87 emitted events, used
verbatim. Counterfactual cadences are replayed with the validated model over
measured basefee and reserve samples at real blocks. No observation is
interpolated; a cadence can only sample blocks the grid actually measured.
"""
import json, os
import rpc, consts, v4model
from v4model import V4Oracle, Route

TRADE = [520615511834076749713742271, 172439310499695614980795047]
INIT_SLIP = [5 * 10**15, 5 * 10**15]


def load_grid(stride=360):
    path = os.path.join(rpc.DATA, "grid_%d.jsonl" % stride)
    rows = [json.loads(l) for l in open(path)]
    return [r for r in rows if not r.get("missing")], rows


def fresh_oracle(deploy_reserves):
    """deploy_reserves: {'plsx': (rin, rout), 'inc': (rin, rout)}"""
    routes = []
    for i, name in enumerate(("plsx", "inc")):
        rin, rout = deploy_reserves[name]
        routes.append(Route(name, TRADE[i], INIT_SLIP[i], 0, rin, rout,
                            token_in_is_wpls=True))
    return V4Oracle(consts.V4_CFG, routes,
                    initial_wpls_depth=consts.V4_CFG["initialWplsDepth"])


def deploy_state():
    """Reserves as the constructor saw them (end of block deploy-1; this matched
    79/87 of the real updates, see data/exact_validation.json)."""
    out = {}
    for name, pair in (("plsx", consts.PAIR_PLSX), ("inc", consts.PAIR_INC)):
        r = rpc.call_one("eth_call", [{"to": pair, "data": "0x0902f1ac"},
                                      hex(consts.V4_DEPLOY_BLOCK - 1)])
        w = rpc.dec_uints(r, 3)
        out[name] = (w[1], w[0])
    return out


def replay_cadence(grid_rows, every=1, label=None):
    """Step the oracle once per `every`-th grid row. Returns a series of dicts."""
    o = fresh_oracle(deploy_state())
    series = []
    for i in range(0, len(grid_rows), every):
        r = grid_rows[i]
        out = o.step(r["basefee"],
                     [(r["plsx"][1], r["plsx"][0]), (r["inc"][1], r["inc"][0])],
                     timestamp=r["timestamp"])
        series.append({"block": r["block"], "ts": r["timestamp"],
                       "raw": out["rawIndex"] / 1e18,
                       "accepted": out["acceptedIndex"] / 1e18,
                       "capped": out["capped"],
                       "blockspace": out["blockspace"] / 1e18,
                       "market": out["market"] / 1e18,
                       "depth": out["depth"] / 1e18,
                       "smoothedGas": out["smoothedGas"]})
    return {"label": label or ("every_%d_grid_rows" % every), "series": series}


def actual_path():
    ev = [json.loads(l) for l in open(os.path.join(rpc.DATA, "v4_events.jsonl"))]
    return {"label": "actual_manual_updates",
            "series": [{"block": e["block"], "ts": e["timestamp"],
                        "raw": e["rawIndex"] / 1e18,
                        "accepted": e["acceptedIndex"] / 1e18,
                        "capped": e["capped"],
                        "smoothedGas": e["smoothedGas"],
                        "healthBps": e["healthBps"]} for e in ev]}

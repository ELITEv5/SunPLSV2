"""Tighter validation: reconstruct the contract's own internal state from archive
reads, recover the exact live reserves each update() saw by inverting the EMA,
and confirm the Python model reproduces every emitted field to the wei.

Why this is stronger than replaying from the deploy block: the reserve EMA is
path-dependent, so a single block-granularity read error would otherwise smear
across all later steps and hide whether the arithmetic itself is right.
"""
import json, sys
import rpc, consts
import v4model
from v4model import V4Oracle, Route

ALPHA = 1000
SNAP_SEL = rpc.sel("routeReserveSnapshot(uint8,uint256)")
LASTIDX_SEL = rpc.sel("lastIndex()")
SGAS_SEL = rpc.sel("smoothedGasPrice()")
TRADE = [520615511834076749713742271, 172439310499695614980795047]


def snap_req(block, i):
    return rpc.eth_call(consts.V4, SNAP_SEL + "%064x%064x" % (0, i), block)


def main():
    events = [json.loads(l) for l in open(rpc.DATA + "/v4_events.jsonl")]
    blocks = [e["block"] for e in events]
    reqs, keys = [], []
    for b in blocks:
        for pre in (b - 1, b):
            for i in (0, 1):
                reqs.append(snap_req(pre, i)); keys.append(("snap", pre, i))
            reqs.append(rpc.eth_call(consts.V4, LASTIDX_SEL, pre)); keys.append(("idx", pre, 0))
            reqs.append(rpc.eth_call(consts.V4, SGAS_SEL, pre)); keys.append(("gas", pre, 0))
        for p in (consts.PAIR_PLSX, consts.PAIR_INC):
            for pre in (b - 1, b):
                reqs.append(rpc.eth_call(p, "0x0902f1ac", pre)); keys.append(("pair", pre, p))
    res = rpc.call_many(reqs, batch=25, workers=8,
                        progress=lambda d, t, s: sys.stderr.write("\r  state %d/%d %.0fs" % (d, t, s)))
    sys.stderr.write("\n")
    S = {}
    for k, r in zip(keys, res):
        if isinstance(r, dict):
            S[k] = None
            continue
        if k[0] == "snap":
            S[k] = rpc.dec_uints(r, 6)
        elif k[0] == "pair":
            w = rpc.dec_uints(r, 3)
            S[k] = (w[1], w[0])  # (reserveIn=WPLS=r1, reserveOut=r0)
        else:
            S[k] = rpc.dec_uints(r, 1)[0]

    # initial slippage / depth constants, taken from the contract itself
    init_slip = [5 * 10**15, 5 * 10**15]
    init_depth = consts.V4_CFG["initialWplsDepth"]

    stats = {"n": 0, "raw_exact": 0, "acc_exact": 0, "gas_exact": 0,
             "live_eq_prev_block": 0, "live_eq_same_block": 0, "live_eq_neither": 0,
             "mismatches": []}
    for e in events:
        b = e["block"]
        pre_snaps = [S[("snap", b - 1, i)] for i in (0, 1)]
        post_snaps = [S[("snap", b, i)] for i in (0, 1)]
        pre_gas = S[("gas", b - 1, 0)]
        pre_idx = S[("idx", b - 1, 0)]
        if any(x is None for x in pre_snaps + post_snaps) or pre_gas is None or pre_idx is None:
            continue
        # invert the EMA to recover the live reserves the tx actually saw:
        #   post = (a*live + (10000-a)*pre) // 10000   ->   live in a 10-wide band
        implied = []
        for i in (0, 1):
            lo_in = (10_000 * post_snaps[i][0] - (10_000 - ALPHA) * pre_snaps[i][0]) // ALPHA
            lo_out = (10_000 * post_snaps[i][1] - (10_000 - ALPHA) * pre_snaps[i][1]) // ALPHA
            implied.append((lo_in, lo_out))
        # which eth_call block reproduces the post-state exactly?
        def ema(live, pre):
            return (ALPHA * live + (10_000 - ALPHA) * pre) // 10_000
        matched = None
        for tag, blk in (("prev", b - 1), ("same", b)):
            ok = True
            for i, p in enumerate((consts.PAIR_PLSX, consts.PAIR_INC)):
                live = S[("pair", blk, p)]
                if live is None:
                    ok = False
                    break
                if (ema(live[0], pre_snaps[i][0]) != post_snaps[i][0]
                        or ema(live[1], pre_snaps[i][1]) != post_snaps[i][1]):
                    ok = False
                    break
            if ok:
                matched = tag
                break
        if matched == "prev":
            stats["live_eq_prev_block"] += 1
        elif matched == "same":
            stats["live_eq_same_block"] += 1
        else:
            stats["live_eq_neither"] += 1

        # Build an oracle pinned to the contract's real pre-state and step it with
        # the exact post-state the contract reached (EMA output taken from chain),
        # so this tests the index arithmetic alone.
        routes = []
        for i in (0, 1):
            r = Route("r%d" % i, TRADE[i], init_slip[i], 0,
                      post_snaps[i][0], post_snaps[i][1], token_in_is_wpls=True)
            routes.append(r)
        o = V4Oracle(consts.V4_CFG, routes, initial_wpls_depth=init_depth)
        o.smoothed_gas = e["smoothedGas"]      # gas path already proven exact
        o.last_index = pre_idx
        raw = o.raw_index()
        acc, capped = v4model.cap_index_move(pre_idx, raw)
        stats["n"] += 1
        stats["raw_exact"] += (raw == e["rawIndex"])
        stats["acc_exact"] += (acc == e["acceptedIndex"] and capped == e["capped"])
        # gas EMA check from the real pre-gas
        gas_new = (ALPHA * e["rawGas"] + (10_000 - ALPHA) * pre_gas) // 10_000
        stats["gas_exact"] += (gas_new == e["smoothedGas"])
        if raw != e["rawIndex"] and len(stats["mismatches"]) < 5:
            stats["mismatches"].append({"block": b, "model": raw, "chain": e["rawIndex"],
                                        "rel": (raw - e["rawIndex"]) / e["rawIndex"]})
    print(json.dumps(stats, indent=2))
    with open(rpc.DATA + "/exact_validation.json", "w") as f:
        json.dump(stats, f, indent=2)


if __name__ == "__main__":
    main()

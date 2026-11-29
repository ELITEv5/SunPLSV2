"""Step 0 of the backtest: prove the Python model reproduces the deployed oracle.

Replays V4 over its own 87 real update() transactions using archive state, then
compares every emitted field. If this does not match exactly, no counterfactual
cadence result from this harness is trustworthy.

State-read ambiguity, handled explicitly: a tx in block b sees the state left by
block b-1 plus any earlier txs in b. eth_call can only pin whole blocks, so both
candidates (b-1 and b) are tried and the match rate for each is reported.
"""
import json, sys
import rpc, consts
from v4model import V4Oracle, Route

GETRESERVES = "0x0902f1ac"
PAIRS = [consts.PAIR_PLSX, consts.PAIR_INC]


def reserves_at(block_list):
    """-> {(pair, block): (r0, r1) or None}"""
    reqs = []
    keys = []
    for b in block_list:
        for p in PAIRS:
            reqs.append(rpc.eth_call(p, GETRESERVES, b))
            keys.append((p, b))
    res = rpc.call_many(reqs, batch=25, workers=8,
                        progress=lambda d, t, s: sys.stderr.write(
                            "\r  reserves %d/%d %.0fs" % (d, t, s)))
    sys.stderr.write("\n")
    out = {}
    for k, r in zip(keys, res):
        w = rpc.dec_uints(r, 3) if not (isinstance(r, dict)) else None
        out[k] = (w[0], w[1]) if w else None
    return out


def basefees_at(blocks):
    reqs = [rpc.get_block(b) for b in blocks]
    res = rpc.call_many(reqs, batch=25, workers=8,
                        progress=lambda d, t, s: sys.stderr.write(
                            "\r  blocks %d/%d %.0fs" % (d, t, s)))
    sys.stderr.write("\n")
    out = {}
    for b, r in zip(blocks, res):
        if isinstance(r, dict) and "__missing__" not in r:
            out[b] = (int(r["baseFeePerGas"], 16), int(r["timestamp"], 16))
        else:
            out[b] = None
    return out


def route_in_out(r0r1):
    """Both live routes have token0 = PLSX/INC and token1 = WPLS, and tokenIn =
    WPLS, so tokenInIsToken0 = False -> reserveIn = r1, reserveOut = r0."""
    r0, r1 = r0r1
    return (r1, r0)


def build_oracle(deploy_reserves):
    routes = []
    cfgs = [("PLSX", 520615511834076749713742271, consts.PAIR_PLSX),
            ("INC", 172439310499695614980795047, consts.PAIR_INC)]
    for sym, ts, pair in cfgs:
        rin, rout = route_in_out(deploy_reserves[pair])
        init_slip = __import__("v4model").slippage(rin, rout, ts)
        routes.append(Route(sym, ts, init_slip, rin, rin, rout, token_in_is_wpls=True))
    return V4Oracle(consts.V4_CFG, routes, initial_wpls_depth=None)


def main():
    events = [json.loads(l) for l in open(rpc.DATA + "/v4_events.jsonl")]
    print("%d V4 events" % len(events))
    ev_blocks = [e["block"] for e in events]
    need_blocks = sorted(set(ev_blocks + [b - 1 for b in ev_blocks]
                             + [consts.V4_DEPLOY_BLOCK, consts.V4_DEPLOY_BLOCK - 1]))
    print("fetching basefees + reserves for %d blocks..." % len(need_blocks))
    bf = basefees_at(need_blocks)
    rs = reserves_at(need_blocks)

    report = {}
    for mode in ("prev", "same"):
        dep = consts.V4_DEPLOY_BLOCK - (1 if mode == "prev" else 0)
        deploy_res = dict((p, rs[(p, dep)]) for p in PAIRS)
        if any(v is None for v in deploy_res.values()):
            print("  %s: missing deploy reserves" % mode)
            continue
        o = build_oracle(deploy_res)
        ok_raw = ok_acc = ok_gas = 0
        first_bad = None
        rows = []
        for e in events:
            b = e["block"] - (1 if mode == "prev" else 0)
            gas_b = e["block"]   # basefee is a property of the block the tx is in
            if bf.get(gas_b) is None or any(rs.get((p, b)) is None for p in PAIRS):
                first_bad = first_bad or ("missing state at %d" % b)
                break
            out = o.step(bf[gas_b][0], [route_in_out(rs[(p, b)]) for p in PAIRS],
                         timestamp=e["timestamp"], health_bps=e["healthBps"])
            # force the contract's own accepted value back into state so a single
            # mismatch cannot cascade through the whole series
            drift_raw = out["rawIndex"] - e["rawIndex"]
            drift_acc = out["acceptedIndex"] - e["acceptedIndex"]
            drift_gas = out["smoothedGas"] - e["smoothedGas"]
            ok_raw += (drift_raw == 0)
            ok_acc += (drift_acc == 0)
            ok_gas += (drift_gas == 0)
            if drift_raw and first_bad is None:
                first_bad = "blk %d raw model %d vs chain %d (%.3e rel)" % (
                    e["block"], out["rawIndex"], e["rawIndex"],
                    abs(drift_raw) / e["rawIndex"])
            rows.append({"block": e["block"], "drift_raw_rel": drift_raw / e["rawIndex"],
                         "drift_gas_rel": drift_gas / e["smoothedGas"]})
            o.last_index = e["acceptedIndex"]
            o.smoothed_gas = e["smoothedGas"]
        n = len(rows)
        worst = max((abs(r["drift_raw_rel"]) for r in rows), default=None)
        report[mode] = {"n": n, "exact_raw": ok_raw, "exact_accepted": ok_acc,
                        "exact_smoothed_gas": ok_gas,
                        "worst_raw_rel_err": worst, "first_mismatch": first_bad}
        print("  state=%s: %d/%d raw exact, %d/%d accepted exact, %d/%d gas exact, worst rel %s"
              % (mode, ok_raw, n, ok_acc, n, ok_gas, n,
                 ("%.3e" % worst) if worst is not None else "n/a"))
        if first_bad:
            print("    first mismatch: %s" % first_bad)
    with open(rpc.DATA + "/replay_validation.json", "w") as f:
        json.dump(report, f, indent=2)


if __name__ == "__main__":
    main()

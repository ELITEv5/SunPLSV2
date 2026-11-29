"""Reconstruct the missing history: a fixed block-stride sample grid of every
input V4 consumes, plus the protocol state the controller would gate on.

Sampling is by BLOCK STRIDE, not by wall-clock interpolation: each row carries
the real block number and the real block timestamp, so nothing is invented. A
row whose state could not be read is written with nulls and counted as missing.

usage: python3 fetch_samples.py grid [stride]     # default 360 blocks ~= 1h
       python3 fetch_samples.py protocol [stride] # default 8640 blocks ~= 1d
       python3 fetch_samples.py gas               # every block's basefee
"""
import json, os, struct, sys, time
import rpc, consts

GETRESERVES = "0x0902f1ac"
PAIRS = [("plsx", consts.PAIR_PLSX), ("inc", consts.PAIR_INC),
         ("sun", consts.PAIR_SUN), ("dai", consts.PAIR_DAI)]
R_SEL = rpc.sel("R()")
PEEK_SEL = rpc.sel("peek()")
HEALTHY_SEL = rpc.sel("isHealthy()")
VAULT_CALLS = [("totalDebt", rpc.sel("totalDebt()")),
               ("totalCollateral", rpc.sel("totalCollateral()")),
               ("systemHealth", rpc.sel("systemHealth()")),
               ("badDebt", rpc.sel("badDebtAccumulated()"))]


def head():
    return int(rpc.call_one("eth_blockNumber", [], cache=False), 16)


def prog(label):
    def f(d, t, s):
        sys.stderr.write("\r  %s %d/%d  %.0fs" % (label, d, t, s))
        sys.stderr.flush()
    return f


def grid(stride=360):
    h = head()
    blocks = list(range(consts.V4_DEPLOY_BLOCK, h + 1, stride))
    print("grid: %d samples, stride %d blocks, %d..%d" % (len(blocks), stride, blocks[0], blocks[-1]))
    reqs, keys = [], []
    for b in blocks:
        reqs.append(rpc.get_block(b)); keys.append(("blk", b, None))
        for name, p in PAIRS:
            reqs.append(rpc.eth_call(p, GETRESERVES, b)); keys.append(("pair", b, name))
        reqs.append(rpc.eth_call(consts.CTRL, R_SEL, b)); keys.append(("R", b, None))
        reqs.append(rpc.eth_call(consts.ORACLE, PEEK_SEL, b)); keys.append(("P", b, None))
        reqs.append(rpc.eth_call(consts.ORACLE, HEALTHY_SEL, b)); keys.append(("Phealthy", b, None))
    print("  %d rpc calls" % len(reqs))
    res = rpc.call_many(reqs, batch=25, workers=8, progress=prog("grid"))
    sys.stderr.write("\n")
    rows = {}
    for k, r in zip(keys, res):
        kind, b, name = k
        row = rows.setdefault(b, {"block": b})
        miss = isinstance(r, dict) and "__missing__" in r
        if kind == "blk":
            if miss or r is None:
                row["timestamp"] = None; row["basefee"] = None
            else:
                row["timestamp"] = int(r["timestamp"], 16)
                row["basefee"] = int(r["baseFeePerGas"], 16)
                row["gasUsed"] = int(r["gasUsed"], 16)
                row["gasLimit"] = int(r["gasLimit"], 16)
        elif kind == "pair":
            w = None if miss else rpc.dec_uints(r, 3)
            row[name] = None if w is None else [w[0], w[1]]
        elif kind == "R":
            w = None if miss else rpc.dec_uints(r, 1)
            row["R"] = None if w is None else w[0]
        elif kind == "P":
            w = None if miss else rpc.dec_uints(r, 2)
            row["oracleP"] = None if w is None else w[0]
            row["oraclePts"] = None if w is None else w[1]
        elif kind == "Phealthy":
            w = None if miss else rpc.dec_uints(r, 1)
            row["oracleHealthy"] = None if w is None else bool(w[0])
    out = os.path.join(rpc.DATA, "grid_%d.jsonl" % stride)
    miss = 0
    with open(out, "w") as f:
        for b in blocks:
            row = rows[b]
            if row.get("timestamp") is None or any(row.get(n) is None for n, _ in PAIRS):
                miss += 1
                row["missing"] = True
            f.write(json.dumps(row) + "\n")
    man = {"kind": "grid", "stride": stride, "samples": len(blocks), "missing": miss,
           "from_block": blocks[0], "to_block": blocks[-1], "rpc": rpc.ARCHIVE_RPC,
           "fetched_at": int(time.time())}
    json.dump(man, open(os.path.join(rpc.DATA, "grid_%d_manifest.json" % stride), "w"), indent=2)
    print(json.dumps(man, indent=2))


def protocol(stride=8640):
    h = head()
    blocks = list(range(consts.V4_DEPLOY_BLOCK, h + 1, stride))
    reqs, keys = [], []
    for b in blocks:
        for name, s in VAULT_CALLS:
            reqs.append(rpc.eth_call(consts.VAULT, s, b)); keys.append((name, b))
        reqs.append(rpc.eth_call(consts.SPOOL, rpc.sel("totalDeposits()"), b))
        keys.append(("poolDeposits", b))
        reqs.append(rpc.eth_call(consts.VAULT, rpc.sel("vaultCount()"), b))
        keys.append(("vaultCount", b))
        reqs.append(rpc.get_block(b)); keys.append(("blk", b))
    print("protocol: %d samples, %d calls" % (len(blocks), len(reqs)))
    res = rpc.call_many(reqs, batch=25, workers=8, progress=prog("protocol"))
    sys.stderr.write("\n")
    rows = {}
    for (name, b), r in zip(keys, res):
        row = rows.setdefault(b, {"block": b})
        if isinstance(r, dict):
            row[name] = None
        elif name == "blk":
            row["timestamp"] = int(r["timestamp"], 16)
        else:
            w = rpc.dec_uints(r, 1)
            row[name] = w[0] if w else None
    out = os.path.join(rpc.DATA, "protocol_%d.jsonl" % stride)
    with open(out, "w") as f:
        for b in blocks:
            f.write(json.dumps(rows[b]) + "\n")
    print("wrote %s (%d rows)" % (out, len(blocks)))


def gas():
    """Every block's basefee via eth_feeHistory (1024 per call). Stored as a flat
    uint64 array so the full-resolution series is exact and compact."""
    h = head()
    lo, hi = consts.V4_DEPLOY_BLOCK, h
    reqs, starts = [], []
    b = lo + 1023
    while b <= hi + 1023:
        reqs.append(("eth_feeHistory", ["0x400", hex(min(b, hi)), []]))
        starts.append(min(b, hi))
        b += 1024
    print("gas: %d feeHistory calls covering blocks %d..%d" % (len(reqs), lo, hi))
    res = rpc.call_many(reqs, batch=8, workers=6, progress=prog("gas"))
    sys.stderr.write("\n")
    series = {}
    for r in res:
        if isinstance(r, dict) and "__missing__" in r:
            continue
        oldest = int(r["oldestBlock"], 16)
        for i, v in enumerate(r["baseFeePerGas"]):
            series[oldest + i] = int(v, 16)
    n = hi - lo + 1
    buf = bytearray(8 * n)
    missing = 0
    for i in range(n):
        v = series.get(lo + i)
        if v is None:
            missing += 1
            v = 0  # 0 == not measured; never interpolated
        struct.pack_into("<Q", buf, 8 * i, v)
    open(os.path.join(rpc.DATA, "basefee.bin"), "wb").write(bytes(buf))
    man = {"kind": "basefee", "first_block": lo, "count": n, "missing": missing,
           "dtype": "uint64-le", "zero_means": "not measured",
           "rpc": rpc.ARCHIVE_RPC, "fetched_at": int(time.time())}
    json.dump(man, open(os.path.join(rpc.DATA, "basefee_manifest.json"), "w"), indent=2)
    print(json.dumps(man, indent=2))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "grid"
    arg = int(sys.argv[2]) if len(sys.argv) > 2 else None
    if cmd == "grid":
        grid(arg or 360)
    elif cmd == "protocol":
        protocol(arg or 8640)
    elif cmd == "gas":
        gas()
    else:
        print(__doc__)

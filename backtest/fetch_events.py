"""Pull the real on-chain V4 update history (ground truth) from event logs.

This is the actual manual-update history the plan asks to preserve as its own
comparison series: one row per real update() transaction, with the values the
contract itself emitted. No reconstruction, no interpolation.
"""
import json, os, sys, time
import rpc, consts

OUT = os.path.join(rpc.DATA, "v4_events.jsonl")
NATIVE_OUT = os.path.join(rpc.DATA, "native_events.jsonl")
MANIFEST = os.path.join(rpc.DATA, "events_manifest.json")
CHUNK = 50_000


def fetch_logs(address, topic, from_block, to_block):
    out = []
    reqs = []
    spans = []
    b = from_block
    while b <= to_block:
        e = min(b + CHUNK - 1, to_block)
        spans.append((b, e))
        reqs.append(("eth_getLogs", [{"fromBlock": hex(b), "toBlock": hex(e),
                                      "address": address, "topics": [topic]}]))
        b = e + 1
    res = rpc.call_many(reqs, batch=4, workers=4,
                        progress=lambda d, t, s: sys.stderr.write(
                            "\r  logs %d/%d spans %.0fs" % (min(d, t), t, s)))
    sys.stderr.write("\n")
    for (lo, hi), r in zip(spans, res):
        if isinstance(r, dict) and "__missing__" in r:
            raise RuntimeError("log span %d-%d failed: %s" % (lo, hi, r["__missing__"]))
        out.extend(r)
    return out


def decode_v4(log):
    words = rpc.dec_uints(log["data"], 7)
    return {
        "block": int(log["blockNumber"], 16),
        "tx": log["transactionHash"],
        "logIndex": int(log["logIndex"], 16),
        "rawIndex": words[0],
        "acceptedIndex": words[1],
        "healthBps": words[2],
        "smoothedGas": words[3],
        "rawGas": words[4],
        "timestamp": words[5],
        "capped": bool(words[6]),
    }


def decode_native(log):
    words = rpc.dec_uints(log["data"], 4)
    return {
        "block": int(log["blockNumber"], 16),
        "tx": log["transactionHash"],
        "rawIndex": words[0],
        "acceptedIndex": words[1],
        "timestamp": words[2],
        "capped": bool(words[3]),
    }


def main():
    head = int(rpc.call_one("eth_blockNumber", [], cache=False), 16)
    print("chain head %d; V4 deploy %d (%d blocks)" % (head, consts.V4_DEPLOY_BLOCK,
                                                       head - consts.V4_DEPLOY_BLOCK))
    print("fetching V4 FunctionalIndexUpdated logs...")
    v4 = [decode_v4(l) for l in fetch_logs(consts.V4, consts.V4_EVENT_TOPIC,
                                           consts.V4_DEPLOY_BLOCK, head)]
    v4.sort(key=lambda r: (r["block"], r["logIndex"]))
    with open(OUT, "w") as f:
        for r in v4:
            f.write(json.dumps(r) + "\n")

    nt = "0x" + rpc.keccak(b"NativeIndexUpdated(uint256,uint256,uint256,bool)").hex()
    print("fetching NativeIndexUpdated logs (topic %s)..." % nt[:14])
    nat = [decode_native(l) for l in fetch_logs(consts.NATIVE, nt,
                                                consts.V4_DEPLOY_BLOCK, head)]
    nat.sort(key=lambda r: r["block"])
    with open(NATIVE_OUT, "w") as f:
        for r in nat:
            f.write(json.dumps(r) + "\n")

    man = {"fetched_at": int(time.time()), "rpc": rpc.ARCHIVE_RPC, "head_block": head,
           "from_block": consts.V4_DEPLOY_BLOCK, "v4_events": len(v4),
           "native_events": len(nat),
           "v4_first_ts": v4[0]["timestamp"] if v4 else None,
           "v4_last_ts": v4[-1]["timestamp"] if v4 else None}
    with open(MANIFEST, "w") as f:
        json.dump(man, f, indent=2)
    print(json.dumps(man, indent=2))


if __name__ == "__main__":
    main()

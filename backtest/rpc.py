"""Cached, batched, parallel JSON-RPC client for the SunPLS purchasing-power backtest.

Design rules (reproducibility is the point of this harness):
  * Every response for a PINNED block is cached on disk (sqlite). Re-runs are
    deterministic and offline-capable. 'latest' is never cached.
  * No interpolation, ever. A call that fails is recorded as missing, not filled.
  * One archive endpoint is used for state reads (rpc.pulsechain.com is the only
    public PulseChain endpoint verified to serve archive state back to 2026-07).
"""
import json, os, sqlite3, threading, time, urllib.request, urllib.error
import concurrent.futures as cf

ARCHIVE_RPC = os.environ.get("SUNPLS_RPC", "https://rpc.pulsechain.com")
HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
CACHE_DB = os.path.join(DATA, "rpc_cache.sqlite")

_local = threading.local()
_cache_lock = threading.Lock()


def _db():
    if getattr(_local, "db", None) is None:
        os.makedirs(DATA, exist_ok=True)
        db = sqlite3.connect(CACHE_DB, timeout=60)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT)")
        db.commit()
        _local.db = db
    return _local.db


def _key(method, params):
    return method + "|" + json.dumps(params, separators=(",", ":"))


def cache_get_many(keys):
    db = _db()
    out = {}
    CH = 400
    for i in range(0, len(keys), CH):
        chunk = keys[i:i + CH]
        q = "SELECT k, v FROM kv WHERE k IN (%s)" % ",".join("?" * len(chunk))
        for k, v in db.execute(q, chunk):
            out[k] = json.loads(v)
    return out


def cache_put_many(items):
    if not items:
        return
    with _cache_lock:
        db = _db()
        db.executemany("INSERT OR REPLACE INTO kv (k, v) VALUES (?, ?)",
                       [(k, json.dumps(v)) for k, v in items])
        db.commit()


def _post(payload, url, timeout=120):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def call_one(method, params, url=None, cache=True, retries=5):
    """Single RPC call. Returns result or raises RuntimeError."""
    url = url or ARCHIVE_RPC
    k = _key(method, params)
    if cache:
        hit = cache_get_many([k])
        if k in hit:
            return hit[k]
    last = None
    for a in range(retries):
        try:
            res = _post({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, url)
            if "error" in res:
                last = RuntimeError("%s: %s" % (method, res["error"]))
                time.sleep(0.6 * (a + 1))
                continue
            out = res["result"]
            if cache:
                cache_put_many([(k, out)])
            return out
        except Exception as e:  # network / timeout / decode
            last = e
            time.sleep(0.8 * (a + 1))
    raise RuntimeError("call_one failed after %d tries: %s" % (retries, last))


def call_many(reqs, url=None, cache=True, batch=25, workers=8, retries=4,
              progress=None):
    """reqs: list of (method, params). Returns list aligned to reqs; each entry is
    the result, or {'__missing__': reason}. Cached entries cost nothing."""
    url = url or ARCHIVE_RPC
    keys = [_key(m, p) for m, p in reqs]
    out = [None] * len(reqs)
    todo = []
    if cache:
        hits = cache_get_many(list(set(keys)))
        for i, k in enumerate(keys):
            if k in hits:
                out[i] = hits[k]
            else:
                todo.append(i)
    else:
        todo = list(range(len(reqs)))

    if not todo:
        if progress:
            progress(len(reqs), len(reqs), 0)
        return out

    chunks = [todo[i:i + batch] for i in range(0, len(todo), batch)]
    done_calls = [len(reqs) - len(todo)]
    t0 = time.time()
    lock = threading.Lock()

    def run_chunk(idxs):
        payload = [{"jsonrpc": "2.0", "id": j, "method": reqs[i][0], "params": reqs[i][1]}
                   for j, i in enumerate(idxs)]
        last_err = None
        for a in range(retries):
            try:
                res = _post(payload, url)
                if isinstance(res, dict):  # whole-batch error
                    last_err = str(res.get("error"))
                    time.sleep(1.0 * (a + 1))
                    continue
                by_id = dict((r["id"], r) for r in res)
                pairs, fails = [], []
                for j, i in enumerate(idxs):
                    r = by_id.get(j)
                    if r is None or "error" in r:
                        fails.append(i)
                        out[i] = {"__missing__": (r or {}).get("error", "no response")}
                    else:
                        out[i] = r["result"]
                        if cache:
                            pairs.append((keys[i], r["result"]))
                if cache:
                    cache_put_many(pairs)
                return fails
            except Exception as e:
                last_err = repr(e)
                time.sleep(1.0 * (a + 1))
        for i in idxs:
            out[i] = {"__missing__": "batch failed: %s" % last_err}
        return list(idxs)

    with cf.ThreadPoolExecutor(workers) as ex:
        futs = [ex.submit(run_chunk, c) for c in chunks]
        for f in cf.as_completed(futs):
            f.result()
            with lock:
                done_calls[0] += batch
                if progress:
                    progress(min(done_calls[0], len(reqs)), len(reqs), time.time() - t0)
    return out


# ── small helpers ────────────────────────────────────────────────────────────
def eth_call(to, data, block):
    return ("eth_call", [{"to": to, "data": data}, hex(block) if isinstance(block, int) else block])


def get_block(n, full=False):
    return ("eth_getBlockByNumber", [hex(n) if isinstance(n, int) else n, full])


def dec_uints(hexstr, n):
    """Decode n consecutive 32-byte words as unsigned ints."""
    if not isinstance(hexstr, str) or not hexstr.startswith("0x"):
        return None
    b = hexstr[2:]
    if len(b) < 64 * n:
        return None
    return [int(b[i * 64:(i + 1) * 64], 16) for i in range(n)]


def sel(sig):
    """4-byte selector for a solidity signature, via keccak (pure-python)."""
    return "0x" + keccak(sig.encode())[:4].hex()


# ── minimal keccak-256 (so the harness has zero pip dependencies) ────────────
_RC = [0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000,
       0x000000000000808B, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
       0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
       0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
       0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
       0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008]
_ROT = [[0, 36, 3, 41, 18], [1, 44, 10, 45, 2], [62, 6, 43, 15, 61],
        [28, 55, 25, 21, 56], [27, 20, 39, 8, 14]]
_MASK = (1 << 64) - 1


def _rotl(x, n):
    return ((x << n) | (x >> (64 - n))) & _MASK


def _keccak_f(A):
    for rnd in range(24):
        C = [A[x][0] ^ A[x][1] ^ A[x][2] ^ A[x][3] ^ A[x][4] for x in range(5)]
        D = [C[(x - 1) % 5] ^ _rotl(C[(x + 1) % 5], 1) for x in range(5)]
        for x in range(5):
            for y in range(5):
                A[x][y] ^= D[x]
        B = [[0] * 5 for _ in range(5)]
        for x in range(5):
            for y in range(5):
                B[y][(2 * x + 3 * y) % 5] = _rotl(A[x][y], _ROT[x][y])
        for x in range(5):
            for y in range(5):
                A[x][y] = B[x][y] ^ ((~B[(x + 1) % 5][y]) & B[(x + 2) % 5][y] & _MASK)
        A[0][0] ^= _RC[rnd]
    return A


def keccak(data, rate=136, outlen=32):
    A = [[0] * 5 for _ in range(5)]
    m = bytearray(data)
    m.append(0x01)
    while len(m) % rate != 0:
        m.append(0x00)
    m[-1] ^= 0x80
    for off in range(0, len(m), rate):
        blk = m[off:off + rate]
        for i in range(rate // 8):
            lane = int.from_bytes(blk[i * 8:(i + 1) * 8], "little")
            A[i % 5][i // 5] ^= lane
        _keccak_f(A)
    out = bytearray()
    while len(out) < outlen:
        for i in range(rate // 8):
            out += (A[i % 5][i // 5]).to_bytes(8, "little")
            if len(out) >= outlen:
                break
        if len(out) < outlen:
            _keccak_f(A)
    return bytes(out[:outlen])

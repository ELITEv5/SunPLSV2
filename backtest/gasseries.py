"""Window statistics over the full-resolution basefee series.

Pricing a basket of 100+ transactions off ONE block's basefee makes the result a
property of which block the grid happened to land on - PulseChain basefee hits
500x the V4 baseline in single blocks. The cost of doing a day's transactions is
the window median, and the whole per-block series is on disk, so that is what is
used. The single-block value is kept alongside it for comparison.
"""
import json, os, struct
import rpc

_FIRST = None
_VALS = None


def load():
    global _FIRST, _VALS
    if _VALS is None:
        man = json.load(open(os.path.join(rpc.DATA, "basefee_manifest.json")))
        raw = open(os.path.join(rpc.DATA, "basefee.bin"), "rb").read()
        _VALS = struct.unpack("<%dQ" % man["count"], raw)
        _FIRST = man["first_block"]
    return _FIRST, _VALS


_MEMO = {}


def window(block, width):
    """Memoised: the same (block, width) windows are re-priced by every scenario."""
    key = (block, width)
    if key in _MEMO:
        return _MEMO[key]
    _MEMO[key] = _window(block, width)
    return _MEMO[key]


def _window(block, width):
    """TRAILING window of `width` blocks ending at `block` - "what a day of
    activity cost over the day just ended". Always full width where the series
    allows it: near the start of the series the window is the first `width`
    blocks instead, and it is never silently truncated, because a truncated
    window would quietly turn into a point sample of a variable whose single
    blocks reach 500x the median."""
    first, vals = load()
    n = len(vals)
    i = block - first
    if i < 0 or i >= n:
        return None
    end = min(n, i + 1)
    start = end - width
    if start < 0:
        start, end = 0, min(n, width)
    seg = [v for v in vals[start:end] if v > 0]
    if not seg:
        return None
    seg.sort()
    n = len(seg)
    return {"median": seg[n // 2], "mean": sum(seg) // n, "max": seg[-1],
            "min": seg[0], "p95": seg[int(0.95 * (n - 1))], "n": n}


# ── long trailing medians, for the "don't chase spikes" filter ───────────────
def trailing_median_series(blocks, width, stride=60, min_width=None):
    """Median basefee over a TRAILING window of `width` blocks, for each block in
    `blocks` (which must be ascending), computed on every `stride`-th block of
    the window.

    Why subsample: a 30-day window is ~250,000 blocks and the callers ask for
    thousands of windows, so the exact median is O(n log n) per sample. Taking
    every 60th block (one value per ~10 minutes) is an ESTIMATOR of the median,
    not the median, and check_median_estimator() below measures the error rather
    than asserting it is small. It is a subsample of measured blocks - no value
    is invented, and no gap is filled.

    Windows shorter than `width` at the start of the series are returned as None,
    not silently truncated: a short window on a variable whose single blocks
    reach 500x the median is a point sample wearing a median's name. That makes
    the first `width` blocks of any long-window filter a warm-up period the
    caller has to account for explicitly.
    """
    import bisect
    first, vals = load()
    n = len(vals)
    out = []
    sl = []          # sorted window contents
    lo_j = hi_j = 0  # subsample indices [lo_j, hi_j) currently in sl
    for b in blocks:
        i = b - first
        if i < 0 or i >= n:
            out.append(None)
            continue
        start = i - width + 1
        if start < 0:
            # Warm-up. With min_width set, use the window that EXISTS (series
            # start .. i) provided it is at least min_width blocks wide - still a
            # median of measured blocks, just a shorter one, and it grows into
            # the full width. Without min_width, refuse: a 3-block "median" is a
            # point sample wearing a median's name.
            if min_width is None or i + 1 < min_width:
                out.append(None)
                continue
            start = 0
        want_hi = i // stride + 1
        want_lo = (start + stride - 1) // stride
        while hi_j < want_hi:
            v = vals[hi_j * stride]
            if v > 0:
                bisect.insort(sl, v)
            hi_j += 1
        while lo_j < want_lo:
            v = vals[lo_j * stride]
            if v > 0:
                k = bisect.bisect_left(sl, v)
                if k < len(sl) and sl[k] == v:
                    sl.pop(k)
            lo_j += 1
        out.append(sl[len(sl) // 2] if sl else None)
    return out


def check_median_estimator(blocks, width, stride=60):
    """Measure the subsampling error instead of assuming it away: exact median
    over the full window vs the strided estimate, at the given blocks."""
    first, vals = load()
    est = trailing_median_series(blocks, width, stride)
    rows = []
    for b, e in zip(blocks, est):
        i = b - first
        if e is None or i - width + 1 < 0:
            continue
        seg = sorted(v for v in vals[i - width + 1:i + 1] if v > 0)
        if not seg:
            continue
        exact = seg[len(seg) // 2]
        rows.append({"block": b, "exact": exact, "estimate": e,
                     "rel_err": (e - exact) / float(exact)})
    return rows

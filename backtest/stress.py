"""Step 5: market response and borrower stress, together.

A forward simulation that closes the loop the earlier models left open:

    gas / liquidity shock -> V4 index -> controller bias -> R -> P (via a stated
    tracking model) -> vault CR -> health gate -> back into the controller

and reports, at every step and in the same table, the three quantities that have
only ever been looked at separately: what a holder's 1,000 WPLS can buy, how
much debt has become redemption-eligible, and how large the extractable prize
is. Starts from live chain state; everything after t=0 is synthetic and labelled
as such.

Not modelled: stability-fee accrual on debt, liquidations actually executing,
new vaults opening, and any P dynamics other than the stated tracking model.
"""
import json, math, os, sys
import rpc, consts, basket, controller, v4model
from v4model import V4Oracle, Route

TRADE = [520615511834076749713742271, 172439310499695614980795047]
INIT_SLIP = [5 * 10**15, 5 * 10**15]
REDEEM_CR = 1.30
HEALTH_CR_BPS = 15000
HOUR = 3600


def live_state():
    """V4's internal state + protocol state at chain head (not cached)."""
    snap = []
    for i in (0, 1):
        d = rpc.sel("routeReserveSnapshot(uint8,uint256)") + "%064x%064x" % (0, i)
        w = rpc.dec_uints(rpc.call_one("eth_call", [{"to": consts.V4, "data": d}, "latest"],
                                       cache=False), 6)
        snap.append((w[0], w[1], w[2], w[3]))
    def one(addr, sig, n=1):
        return rpc.dec_uints(rpc.call_one("eth_call", [{"to": addr, "data": rpc.sel(sig)},
                                                       "latest"], cache=False), n)
    return {
        "smoothed": [(s[0], s[1]) for s in snap],
        "raw": [(s[2], s[3]) for s in snap],
        "smoothedGas": one(consts.V4, "smoothedGasPrice()")[0],
        "lastIndex": one(consts.V4, "lastIndex()")[0],
        "R": one(consts.CTRL, "R()")[0],
        "P": one(consts.ORACLE, "peek()", 2)[0],
        "totalDebt": one(consts.VAULT, "totalDebt()")[0],
        "totalCollateral": one(consts.VAULT, "totalCollateral()")[0],
        "poolDeposits": one(consts.SPOOL, "totalDeposits()")[0],
        "sun": rpc.dec_uints(rpc.call_one(
            "eth_call", [{"to": consts.PAIR_SUN, "data": "0x0902f1ac"}, "latest"],
            cache=False), 3)[:2],   # [SunPLS, WPLS]
        "basefee": median_recent_basefee(),
        "basefee_latest_block": int(rpc.call_one(
            "eth_getBlockByNumber", ["latest", False], cache=False)["baseFeePerGas"], 16),
    }


def median_recent_basefee(blocks=8640):
    """Baseline gas for the forward sim = MEDIAN basefee over the last ~24h of
    blocks, read from the full-resolution series. A single 'latest' block is a
    point sample of a very fat-tailed variable (period max 500x the V4 baseline),
    and using one would be the same sampling mistake this harness exists to find."""
    import struct, json, os
    man = json.load(open(os.path.join(rpc.DATA, "basefee_manifest.json")))
    raw = open(os.path.join(rpc.DATA, "basefee.bin"), "rb").read()
    n = man["count"]
    vals = struct.unpack("<%dQ" % n, raw)
    seg = sorted(v for v in vals[-blocks:] if v > 0)
    return seg[len(seg) // 2]


def oracle_from_live(st):
    routes = []
    for i, name in enumerate(("plsx", "inc")):
        rin, rout = st["smoothed"][i]
        routes.append(Route(name, TRADE[i], INIT_SLIP[i], 0, rin, rout,
                            token_in_is_wpls=True))
    o = V4Oracle(consts.V4_CFG, routes,
                 initial_wpls_depth=consts.V4_CFG["initialWplsDepth"])
    o.smoothed_gas = st["smoothedGas"]
    o.last_index = st["lastIndex"]
    return o


def amount_in_for(amount_out, reserve_in, reserve_out):
    """PulseX V1 getAmountIn (0.29% fee). None if the pool cannot deliver it."""
    if amount_out >= reserve_out:
        return None
    num = reserve_in * amount_out * 10_000
    den = (reserve_out - amount_out) * 9971
    return num // den + 1


def acquisition_cost_wpls(q_sunpls, sun_reserves, P, P0):
    """WPLS paid above spot to ACQUIRE q SunPLS, on a pool scaled so its spot
    price is the simulated P while its product (depth) is held constant.
    Returns (premium, feasible)."""
    if q_sunpls <= 0:
        return 0.0, True
    scale = math.sqrt(max(1e-12, P / P0))
    r_sun = int(sun_reserves[0] / scale)
    r_wpls = int(sun_reserves[1] * scale)
    need = int(q_sunpls * 1e18)
    ain = amount_in_for(need, r_wpls, r_sun)
    if ain is None:
        return float("inf"), False
    return max(0.0, ain / 1e18 - q_sunpls * P), True


def best_redemption_profit(eligible, sun_reserves, P, P0, R, gas_wpls):
    """Profit is maximised at some quantity, not necessarily the whole eligible
    pool: the per-unit prize (R - P) is flat while the marginal cost of buying
    SunPLS rises with size. Ternary-search q in (0, eligible] on

        profit(q) = q*(R - P) - acquisition_premium(q) - gas

    and report the best q as well as the value. Two numbers come out, because
    they answer different questions:
      * acquired   - what an attacker who must BUY the SunPLS can net.
      * held       - eligible * (R - P), what someone already holding the token
                     can take; no acquisition cost applies to them.
    Neither is a bound across all strategies. Not modelled: redeeming in
    tranches as P recovers, borrowing the SunPLS, competition from other
    redeemers and liquidators, and the cost of moving the index to create the
    gap in the first place."""
    gap = R - P
    held = max(0.0, eligible * gap)
    if eligible <= 0 or gap <= 0:
        return {"held": held, "acquired": 0.0, "best_q": 0.0,
                "best_q_frac": 0.0, "acq_cost": 0.0}

    def profit(q):
        if q <= 0:
            return 0.0
        prem, ok = acquisition_cost_wpls(q, sun_reserves, P, P0)
        if not ok:
            return -1e30
        return q * gap - prem - gas_wpls

    lo, hi = 0.0, eligible
    for _ in range(60):
        m1 = lo + (hi - lo) / 3.0
        m2 = hi - (hi - lo) / 3.0
        if profit(m1) < profit(m2):
            lo = m1
        else:
            hi = m2
    q = (lo + hi) / 2.0
    best = max(0.0, profit(q))
    if profit(eligible) > best:          # corner: the whole pool is still best
        q, best = eligible, max(0.0, profit(eligible))
    prem, _ = acquisition_cost_wpls(q, sun_reserves, P, P0)
    return {"held": held, "acquired": best, "best_q": q,
            "best_q_frac": (q / eligible) if eligible else 0.0, "acq_cost": prem}


def vault_book(kind, debt_scale, P0):
    """[(coll_WPLS, debt_SunPLS)] -- same convention as analysis/multivault_squeeze.py"""
    def v(target_cr, debt):
        return (target_cr * debt * P0, debt)
    if kind == "live_single":
        return [(10_000.0, 6458.63)]
    if kind == "homogeneous_10":
        return [v(1.5456, debt_scale) for _ in range(10)]
    if kind == "spread_10":
        return [v(x, debt_scale) for x in
                (1.40, 1.45, 1.50, 1.55, 1.60, 1.65, 1.70, 1.80, 1.90, 2.00)]
    if kind == "wide_10":
        return [v(1.32, debt_scale), v(1.35, debt_scale), v(1.40, debt_scale),
                v(1.60, debt_scale), v(1.80, 2 * debt_scale), v(2.00, 2 * debt_scale),
                v(2.20, 2 * debt_scale), v(2.50, 3 * debt_scale),
                v(2.80, 3 * debt_scale), v(3.00, 3 * debt_scale)]
    raise ValueError(kind)


def simulate(st, days=180, poke_hours=6, epoch_hours=24, tracking="immediate",
             gas_shock=None, liq_withdraw=None, keeper_outage=None,
             book="live_single", debt_scale=100_000, profile="retail",
             warmup_days=0,
             daily_cap=controller.SIM_DAILY_BIAS_CAP, k=controller.SIM_CONVERGENCE_K,
             confirm=controller.SIM_CONFIRM_UPDATES, label=""):
    """gas_shock: (start_day, mult, hold_days, decay_days)
       liq_withdraw: (start_day, fraction, over_days)
       keeper_outage: (start_day, days)"""
    o = oracle_from_live(st)
    P0 = st["P"] / 1e18
    R0 = st["R"] / 1e18
    base_gas = st["basefee"]
    base_res = [list(r) for r in st["raw"]]
    vaults = vault_book(book, debt_scale, P0)
    tot_coll = sum(c for c, _ in vaults)
    tot_debt = sum(d for _, d in vaults)

    def gas_mult(day):
        if not gas_shock:
            return 1.0
        s, m, hold, decay = gas_shock
        if day < s:
            return 1.0
        if day < s + hold:
            return m
        if day < s + hold + decay:
            frac = (day - s - hold) / float(decay)
            return 1.0 + (m - 1.0) * (1 - frac)
        return 1.0

    def liq_mult(day):
        if not liq_withdraw:
            return 1.0
        s, frac, over = liq_withdraw
        if day < s:
            return 1.0
        if day < s + over:
            return 1.0 - frac * (day - s) / float(over)
        return 1.0 - frac

    def poking(day):
        if not keeper_outage:
            return True
        s, d = keeper_outage
        return not (s <= day < s + d)

    # ── run the oracle + controller forward ──────────────────────────────────
    log_bias = 0.0
    pending_dir, pending_count = None, 0
    # Anchor policy. With warmup_days = 0 the controller activates on INHERITED
    # oracle state (today's smoothed gas, today's accepted index) and starts
    # chasing a target set by that inherited level. With warmup_days > 0 the
    # keeper runs first with policy disabled, and the anchor is taken at the end
    # of warm-up - a predefined initialization procedure rather than whatever
    # state the research keeper happened to leave behind.
    f_anchor = None if warmup_days > 0 else o.last_index / 1e18
    last_poke_ts = 0
    index_ts = 0
    index_val = o.last_index / 1e18
    rows = []
    skipped = {"stale": 0, "health": 0, "cr": 0}
    acted = 0
    for h in range(0, days * 24 + 1):
        day = h / 24.0
        ts = h * HOUR
        gm, lm = gas_mult(day), liq_mult(day)
        # poke the oracle on its cadence, if a keeper is alive
        if h % poke_hours == 0 and poking(day):
            res = [(int(base_res[i][0] * lm), int(base_res[i][1] * lm)) for i in (0, 1)]
            out = o.step(int(base_gas * gm), res, timestamp=ts)
            index_val = out["acceptedIndex"] / 1e18
            index_ts = ts
        # policy decision on the controller's own clock
        decision = (h % epoch_hours == 0 and h > 0)
        bias = math.exp(log_bias)
        R = R0 * bias
        f = {"immediate": bias, "none": 1.0, "weak": bias ** 0.3,
             "lagged": None}[tracking] if tracking != "lagged" else None
        if tracking == "lagged":
            # 14-day half-life follower in log space
            if not rows:
                f_prev = 0.0
            else:
                f_prev = math.log(rows[-1]["P"] / P0)
            lam = math.log(2) / (14 * 86400.0)
            w = 1 - math.exp(-lam * HOUR)
            f_log = f_prev + w * (log_bias - f_prev)
            f = math.exp(f_log)
        P = P0 * f
        cr_sys = tot_coll / (tot_debt * P)
        elig = sum(d for c, d in vaults if (c / (d * P)) <= REDEEM_CR)
        redeem_gas = 250_000 * int(base_gas * gm) / 1e18
        ext = best_redemption_profit(elig, st["sun"], P, P0, R, redeem_gas)
        extract = ext["held"]            # capacity for an existing holder
        extract_net = ext["acquired"]    # best net for a buyer, size-optimised
        acq = ext["acq_cost"]
        feasible = True
        health = v4model.health_bps(True, int(cr_sys * 10000), 0,
                                    int(tot_debt * 1e18), st["poolDeposits"],
                                    index_age_s=None)
        if decision and day < warmup_days:
            decision = False          # keeper runs, policy does not
        if decision:
            if f_anchor is None:
                f_anchor = index_val
            age = ts - index_ts
            if age > controller.MAX_INDEX_AGE:
                skipped["stale"] += 1
            else:
                gap = math.log(index_val / f_anchor) - log_bias
                direction = "up" if gap > 0 else ("down" if gap < 0 else None)
                if health < 10000:
                    skipped["health"] += 1
                    if int(cr_sys * 10000) < HEALTH_CR_BPS:
                        skipped["cr"] += 1
                    pending_dir, pending_count = None, 0
                elif direction is None:
                    pending_dir, pending_count = None, 0
                else:
                    if pending_dir == direction:
                        pending_count += 1
                    else:
                        pending_dir, pending_count = direction, 1
                    if pending_count >= confirm:
                        step = (1 if gap > 0 else -1) * min(
                            abs(k * gap), daily_cap * epoch_hours / 24.0)
                        log_bias += step
                        acted += 1
        # holder purchasing power against the synthetic basket
        srow = {"basefee": int(base_gas * gm),
                "plsx": [int(base_res[0][1] * lm), int(base_res[0][0] * lm)],
                "inc": [int(base_res[1][1] * lm), int(base_res[1][0] * lm)]}
        bc = basket.basket_cost(srow, profile)
        rows.append({"h": h, "day": day, "bias": bias, "R": R, "P": P,
                     "index": index_val, "cr_sys": cr_sys, "health": health,
                     "eligible_debt": elig, "eligible_frac": elig / tot_debt,
                     "extract_wpls": extract, "extract_net_wpls": extract_net,
                     "acquisition_cost_wpls": acq, "acq_feasible": feasible,
                     "best_q": ext["best_q"], "best_q_frac": ext["best_q_frac"],
                     "cost": bc["total_wpls"],
                     "pp_wpls": 1000.0 / bc["total_wpls"],
                     "pp_sun": (1000.0 / P0 * P) / bc["total_wpls"]})
    base_pp_w = rows[0]["pp_wpls"]
    base_pp_s = rows[0]["pp_sun"]

    def dd(key, base):
        peak, worst = -1e30, 0.0
        mn = 1e30
        for r in rows:
            v = r[key] / base
            peak = max(peak, v)
            worst = min(worst, v / peak - 1)
            mn = min(mn, v)
        return {"final": rows[-1][key] / base, "min": mn, "max_drawdown": worst}

    return {
        "label": label, "config": {
            "days": days, "poke_hours": poke_hours, "epoch_hours": epoch_hours,
            "tracking": tracking, "gas_shock": gas_shock,
            "liq_withdraw": liq_withdraw, "keeper_outage": keeper_outage,
            "book": book, "vaults": len(vaults), "total_debt": tot_debt,
            "profile": profile, "warmup_days": warmup_days},
        "result": {
            "final_bias": rows[-1]["bias"], "steps_taken": acted,
            "skipped": skipped,
            "index_final": rows[-1]["index"],
            "holder_wpls": dd("pp_wpls", base_pp_w),
            "holder_sun": dd("pp_sun", base_pp_s),
            "min_cr_sys": min(r["cr_sys"] for r in rows),
            "max_eligible_frac": max(r["eligible_frac"] for r in rows),
            "max_extract_wpls": max(r["extract_wpls"] for r in rows),
            "max_extract_net_wpls": max(r["extract_net_wpls"] for r in rows),
            "acq_cost_at_max_wpls": max(rows, key=lambda r: r["extract_net_wpls"])["acquisition_cost_wpls"],
            "best_q_at_max": max(rows, key=lambda r: r["extract_net_wpls"])["best_q"],
            "best_q_frac_at_max": max(rows, key=lambda r: r["extract_net_wpls"])["best_q_frac"],
            "hours_with_eligible_debt": sum(1 for r in rows if r["eligible_frac"] > 0),
            "hours_with_extraction": sum(1 for r in rows if r["extract_wpls"] > 0),
        },
        "rows": rows,
    }

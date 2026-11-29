"""Exact Python port of SunPLS_FunctionalIndexOracle_EMA_V4.

Integer arithmetic only, floor division everywhere, so every intermediate value
matches the deployed contract bit-for-bit. Validated against the 87 real
FunctionalIndexUpdated events in validate_replay.py.
"""
PRECISION = 10**18
BPS = 10_000
MAX_INDEX_MOVE_BPS = 100
MAX_INDEX_AGE = 2 * 3600
MIN_HEALTH_BPS = 7000


def slippage(reserve_in, reserve_out, amount_in):
    """_slippageFromReserves — reverts on zero reserves / zero spotOut."""
    if reserve_in <= 0 or reserve_out <= 0:
        raise ValueError("No liquidity")
    spot_out = (amount_in * reserve_out) // reserve_in
    if spot_out == 0:
        raise ValueError("Trade too small")
    actual_out = (amount_in * reserve_out) // (reserve_in + amount_in)
    return ((spot_out - actual_out) * PRECISION) // spot_out


def cap_index_move(previous, raw, cap_bps=None):
    """_capIndexMove (cap_bps overrides the contract's 1%-per-update constant)"""
    if previous == 0:
        return raw, False
    max_move = (previous * (MAX_INDEX_MOVE_BPS if cap_bps is None else cap_bps)) // BPS
    if max_move == 0:
        max_move = 1
    if raw > previous + max_move:
        return previous + max_move, True
    if raw + max_move < previous:
        return previous - max_move, True
    return raw, False


class Route(object):
    def __init__(self, symbol, trade_size, initial_slippage, initial_wpls_depth,
                 reserve_in, reserve_out, token_in_is_wpls=True):
        self.symbol = symbol
        self.trade_size = trade_size
        self.initial_slippage = initial_slippage
        self.initial_wpls_depth = initial_wpls_depth
        self.smoothed_in = reserve_in      # tokenIn units (WPLS for both live routes)
        self.smoothed_out = reserve_out
        self.token_in_is_wpls = token_in_is_wpls

    def wpls_depth_smoothed(self):
        return self.smoothed_in if self.token_in_is_wpls else self.smoothed_out

    def slippage_smoothed(self):
        return slippage(self.smoothed_in, self.smoothed_out, self.trade_size)


class V4Oracle(object):
    """State machine. `step()` is one update() call."""

    def __init__(self, cfg, routes, initial_wpls_depth=None):
        self.w_block = cfg["blockspaceWeightBps"]
        self.w_market = cfg["marketAccessWeightBps"]
        self.w_depth = cfg["liquidityDepthWeightBps"]
        self.w_coll = cfg["collateralAccessWeightBps"]
        self.gas_alpha = cfg["gasEmaAlphaBps"]
        self.res_alpha = cfg["reserveEmaAlphaBps"]
        self.initial_gas = cfg["initialGasPrice"]
        self.routes = routes
        self.initial_wpls_depth = (initial_wpls_depth if initial_wpls_depth is not None
                                   else sum(r.initial_wpls_depth for r in routes))
        self.last_gas = self.initial_gas
        self.smoothed_gas = self.initial_gas
        self.last_index = PRECISION
        self.last_raw_index = PRECISION
        self.last_health_bps = None
        self.last_update_ts = None

    # ── components ────────────────────────────────────────────────────────────
    def blockspace_component(self):
        return (self.smoothed_gas * PRECISION) // self.initial_gas

    def market_component(self):
        total = 0
        for r in self.routes:
            total += (r.slippage_smoothed() * PRECISION) // r.initial_slippage
        return total // len(self.routes)

    def depth_component(self):
        depth = sum(r.wpls_depth_smoothed() for r in self.routes)
        if depth == 0:
            return None  # uint256 max in Solidity; treated as a hard fault here
        return (self.initial_wpls_depth * PRECISION) // depth

    def raw_index(self):
        weighted = 0
        if self.w_block:
            weighted += self.w_block * self.blockspace_component()
        if self.w_market:
            weighted += self.w_market * self.market_component()
        if self.w_depth:
            weighted += self.w_depth * self.depth_component()
        return weighted // BPS

    # ── the write path ────────────────────────────────────────────────────────
    def step(self, raw_gas, reserves, timestamp=None, health_bps=None,
             alpha_bps=None, cap_bps=None):
        """One update() call.

        reserves: list aligned to self.routes of (reserve_in, reserve_out).
        alpha_bps: overrides BOTH EMA alphas for this step. The deployed contract
            has no such parameter - its alpha is 10% per call, full stop. Passing
            a per-step alpha is how the time-denominated variant is modelled:
            alpha = 1 - exp(-dt/tau), so the filter's memory is the same wall-clock
            half-life whatever the poke schedule. Clearly a variant, not the
            deployed behaviour.
        cap_bps: overrides the 1%-per-update accepted-index cap (used to model a
            per-DAY cap instead of a per-update one)."""
        ga = self.gas_alpha if alpha_bps is None else alpha_bps
        ra = self.res_alpha if alpha_bps is None else alpha_bps
        if raw_gas and raw_gas > 0:
            self.last_gas = raw_gas
            self.smoothed_gas = (ga * raw_gas + (BPS - ga) * self.smoothed_gas) // BPS
        for r, (lin, lout) in zip(self.routes, reserves):
            r.smoothed_in = (ra * lin + (BPS - ra) * r.smoothed_in) // BPS
            r.smoothed_out = (ra * lout + (BPS - ra) * r.smoothed_out) // BPS
        raw = self.raw_index()
        accepted, capped = cap_index_move(self.last_index, raw, cap_bps)
        self.last_raw_index = raw
        self.last_index = accepted
        self.last_health_bps = health_bps
        self.last_update_ts = timestamp
        return {"rawIndex": raw, "acceptedIndex": accepted, "capped": capped,
                "smoothedGas": self.smoothed_gas, "rawGas": raw_gas,
                "timestamp": timestamp, "healthBps": health_bps,
                "blockspace": self.blockspace_component(),
                "market": self.market_component(),
                "depth": self.depth_component()}


def health_bps(price_oracle_healthy, system_cr_bps, bad_debt, total_debt,
               pool_deposits, index_age_s):
    """_currentHealthBps, with every input stated explicitly."""
    h = 10_000
    if price_oracle_healthy is False:
        h = min(h, 5_000)
    if system_cr_bps is not None:
        if system_cr_bps < 12_000:
            h = min(h, 0)
        elif system_cr_bps < 15_000:
            h = min(h, 5_000)
        if bad_debt and bad_debt > 0:
            h = min(h, 6_000)
        if total_debt and total_debt > 0 and pool_deposits is not None:
            coverage = (pool_deposits * 10_000) // total_debt
            if coverage < 1_000:
                h = min(h, 6_000)
            elif coverage < 5_000:
                h = min(h, 8_000)
    if index_age_s is not None and index_age_s > MAX_INDEX_AGE:
        h = min(h, 5_000)
    return h

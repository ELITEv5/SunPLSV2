"""Addresses, ABIs-by-selector and fixed facts for the SunPLS V4 backtest.

All values verified on-chain 2026-11-28 unless noted.
"""
WPLS   = "0xA1077a294dDE1B09bB078844df40758a5D0f9a27"
V4     = "0x3eE7E0E9c22DD8f3e7D2376515F1B0436B313D1f"   # FunctionalIndexOracle EMA v4
NATIVE = "0x1aE9903839B7A3f8a16107625e96CE16cC98049A"   # NativeIndexOracle
V3     = "0x510B3b62653685A4801f62b0aFd37A6f80b4BfB5"   # FunctionalIndexOracle EMA v3
V2IDX  = "0x5BA562ebb9402Fd25aA9aa8766ca07b5f966Ba1b"   # FunctionalIndexOracle v2
ORACLE = "0xC74b5d405276FF87Ad798acCF104c6E727cfe66b"   # price oracle (P, creeping)
CTRL   = "0x6828BD8c3eF04aA927374a45b4796A3cb6C54945"   # controller (R)
VAULT  = "0xfbBd23B115FE4540e07A2d57004D0503Bb37B29e"
SPOOL  = "0xeec42299EC0564A1804e8D7De87bE9463bf151B2"

PAIR_PLSX  = "0x1b45b9148791d3a104184Cd5DFE5CE57193a3ee9"  # PLSX/WPLS   (route 0)
PAIR_INC   = "0xf808Bb6265e9Ca27002c0A04562Bf50d4FE37EAA"  # INC/WPLS    (route 1)
PAIR_SUN   = "0x4803EB64649d6647900149D6e60E3b45B13561E1"  # SunPLS/WPLS token0=SunPLS
PAIR_DAI   = "0xe56043671df55de5cdf8459710433c10324de0ae"  # WPLS/DAI  token0=WPLS (USD ref)

V4_DEPLOY_BLOCK = 27008995          # 2026-07-11 23:53:16 UTC
V4_EVENT_TOPIC = "0x7d77925edfa651cff8ef5c05003197242e11799ddc3886c0e74ec9ad5d7ee1ed"
# keccak("FunctionalIndexUpdated(uint256,uint256,uint256,uint256,uint256,uint256,bool)")
NATIVE_EVENT_TOPIC = None  # filled by fetch_events (keccak at import time is cheap)

# V4 immutable configuration, read from chain (constructor args are immutable).
V4_CFG = {
    "blockspaceWeightBps": 2000,
    "marketAccessWeightBps": 4000,
    "liquidityDepthWeightBps": 4000,
    "collateralAccessWeightBps": 0,
    "gasEmaAlphaBps": 1000,
    "reserveEmaAlphaBps": 1000,
    "initialGasPrice": 0x17f6df74ba912,
    "initialWplsDepth": 0x1bda3055f0e98f443ed73ac05,
    "MAX_INDEX_MOVE_BPS": 100,
    "MAX_INDEX_AGE": 2 * 3600,
    "MIN_HEALTH_BPS": 7000,
    "PRECISION": 10**18,
}
# Routes, in contract order. tokenIn is WPLS for both (tokenInIsToken0 verified true).
V4_ROUTES = [
    {"symbol": "PLSX", "pair": PAIR_PLSX, "tokenInIsToken0": True,
     "tradeSizeIn": None, "initialSlippage": 5 * 10**15},
    {"symbol": "INC", "pair": PAIR_INC, "tokenInIsToken0": True,
     "tradeSizeIn": None, "initialSlippage": 5 * 10**15},
]

SELECTORS = {
    "getReserves()": "0x0902f1ac",
}

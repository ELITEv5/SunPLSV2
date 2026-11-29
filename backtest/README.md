# SunPLS V4 purchasing-power backtest

A reproducible backtest of the V4 functional index and the proposed controller,
built 2026-11-28. **Nothing here writes to chain.** Every RPC call is a read at
a pinned historical block, and every response is cached on disk, so a re-run
reproduces the same numbers without touching the network.

The deployed research oracle is unchanged. No `update()`, no `triggerEpoch()`,
no transaction of any kind was sent while building this.

## What question it answers

> 1,000 WPLS on 2026-07-11, when V4 began. What could it buy over time held as
> WPLS, held as actual SunPLS, and held as hypothetical SunPLS under the proposed
> controller — how much did each lose at its worst point, and did the proposed
> policy improve that without creating unacceptable borrower or manipulation risk?

## Layout

| file | what it is |
|---|---|
| `rpc.py` | cached/batched/parallel JSON-RPC, zero pip dependencies (includes a pure-python keccak) |
| `consts.py` | addresses and V4's immutable configuration, all read from chain |
| `v4model.py` | exact integer port of `SunPLS_FunctionalIndexOracle_EMA_V4.sol` |
| `controller.py` | A: 1:1 port of the dashboard's `simulateController()`. B: the same transmission function with an explicit decision clock |
| `basket.py` | the cost-of-chain-activity baskets (retail / treasury / whale) |
| `oracle_paths.py` | the actual update history, plus replays at candidate cadences |
| `backtest.py` | the three-position comparison and its purchasing-power metrics |
| `stress.py`, `run_stress.py` | the joint market-response / borrower-stress forward simulation |
| `fetch_events.py` | pulls the real `FunctionalIndexUpdated` / `NativeIndexUpdated` history |
| `fetch_samples.py` | reconstructs the missing history: block-stride grid, protocol state, every block's basefee |
| `validate_replay.py`, `validate_exact.py` | proves the port reproduces the deployed contract |
| `reconcile_confirm.py` | the dashboard-vs-event-replay reconciliation |
| `reconcile_obslog.py` | reproduces the dashboard's +0.1854% from the recovered observation log, and shows it was the anchor bug |
| `gas_sampling.py` | the gas leg under different sampling schedules |
| `gasseries.py` | window statistics over the full per-block basefee series, including the long trailing medians |
| `smoothing.py` | sampling vs smoothing: the deployed per-call filter, a time-denominated EMA, a block-mean input, and the trailing-median input |
| `solvency.py` | what raising R costs borrowers: the collateral budget, the exposure, and the solvency bound measured against it |
| `build_report.py`, `build_note.py` | generate `report.html` / `report_standalone.html` and the follow-up note |

## Re-running

```sh
python3 fetch_events.py          # 87 V4 updates + 86 native updates
python3 fetch_samples.py gas     # every block's basefee, 1,167,369 blocks
python3 fetch_samples.py grid 360        # ~1h stride state grid
python3 fetch_samples.py protocol 8640   # ~1d stride protocol state
python3 validate_exact.py        # must print 87/87 exact before trusting anything
python3 reconcile_confirm.py
python3 gas_sampling.py
python3 run_backtest.py
python3 run_stress.py
python3 smoothing.py             # sampling vs smoothing, incl. trailing-median input
python3 solvency.py              # the collateral budget and the solvency bound
python3 reconcile_obslog.py      # +0.1854% from data/obs_log_export.json
```

`data/obs_log_export.json` is the dashboard's `localStorage` observation log,
exported 2026-11-29 from the browser profile that accumulated it: 187 rows,
2026-07-10 19:25 to 2026-11-29 02:33 UTC. It cannot be regenerated from chain —
the wall-clock row times and the refresh-time health reads were never written
there — so it is committed rather than treated as derivable.

All outputs land in `data/` as JSON/JSONL with manifests recording the RPC
endpoint, block range, fetch time and the count of missing observations.

## Data rules

* **No interpolation.** Samples are taken at real blocks by block stride, and
  each row carries the real block number and the real block timestamp. A row
  whose state could not be read is written with nulls and counted in the
  manifest as missing — never filled in.
* **Archive source.** `https://rpc.pulsechain.com` is the only public PulseChain
  endpoint verified to serve archive state back to July 2026 (`g4mm4` did not
  resolve; `publicnode` returns "missing trie node"). Single-source data; a
  second archive node would be worth cross-checking against.
* **Measured vs. modelled.** The actual update history is used verbatim from
  events. Everything labelled "replay" or "hypothetical" is computed by the
  validated model from measured inputs, and is labelled as such in the outputs.

## The solvency bound

`controller.simulate_clocked(..., solvency_floor_bps=...)` caps each upward step
at `log(CR_sim / floor)` as well as by the rate limit, and freezes instead of
stepping when there is no headroom. `CR_sim = CR_measured / bias`, because the
measured CR is the one the chain had at the *actual* R.

This exists because a rate limit is not a solvency limit. `CR = C / (D · R)`, so
raising R to defend holders dilutes borrowers one for one; the capacity to do it
is the collateral surplus, a **stock**. 0.25%/day compounds to +41.8% over 140
days, which takes a vault minted at the 150% floor to 105.75% CR — below the 110%
liquidation threshold. Default floor 13650 bps (the 130% redemption threshold
plus 5%). Pass `solvency_floor_bps=None` for the old unbounded behaviour; both
are published so they can be compared.

## Validation (`data/exact_validation.json`)

The Python port was replayed against all 87 real `update()` transactions, with
the contract's own pre-state read from archive at each one:

| field | result |
|---|---|
| `rawIndex` | **87/87 exact** (to the wei) |
| `acceptedIndex` + `capped` flag | **87/87 exact** |
| gas EMA (`smoothedGasPrice`) | **87/87 exact** |

Independently, replaying only the gas EMA over the 87 real update blocks from
the full-resolution basefee series reproduces the live contract's
`smoothedGasPrice` exactly (`gas_sampling.py`, `ema_actual_matches_chain: true`).

One known limit, measured rather than assumed: `eth_call` can only pin whole
blocks, while a transaction sees mid-block state. Inverting the reserve EMA
recovers the reserves each update actually saw — they equal the end of block
`b-1` for 79/87 updates, the end of block `b` for 7/87, and neither for 1/87
(a swap landed in the same block ahead of the oracle). Replaying from the deploy
block with end-of-`b-1` reads therefore drifts by at most `3.2e-5` relative on
the raw index. Counterfactual cadences are unaffected by this (they sample
blocks at which no oracle transaction exists).

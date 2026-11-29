"""Two controllers: the one the dashboard simulates today, and a specified one.

A. simulate_dashboard() is a 1:1 port of simulateController() in
   native-index-monitor.html (target-seeking, 2026-08-15 revision). Same
   constants, same float arithmetic, same ordering. It is driven by an
   "observation" stream, and that stream is exactly what the two prior results
   disagreed about.

B. simulate_clocked() is the same transmission function with the policy clock
   made explicit, which is what the dashboard version leaves implicit:

     * A DECISION EPOCH is a fixed wall-clock interval (default 24h). Policy is
       evaluated once per epoch, at the epoch boundary, and at no other time.
     * At a decision the controller reads the index ONCE. The reading is usable
       only if its age <= MAX_INDEX_AGE (2h, the oracle's own staleness bound).
       A stale reading is a SKIP: no step, and the confirmation counter is held,
       not reset (a missing observation is not evidence against the direction).
     * HEALTH is evaluated at the decision instant only. Health readings between
       decisions are irrelevant, so a 50%-health reading produced by an
       unrelated poke cannot reset anything.
     * An INDEPENDENT CONFIRMATION is one decision epoch whose required-gap sign
       matches the pending direction. N_CONFIRM consecutive confirming epochs
       (default 3) are needed before any step is taken. Because epochs are fixed
       and spaced, "3 confirmations" always means the same elapsed time, and
       cannot be manufactured by poking an oracle three times in five minutes.
     * The step cap scales with the epoch length, not with the gap between
       whatever pokes happened to occur.

   Everything else (target-seeking form, k, the 0.25%/day cap) is unchanged, so
   A and B differ only in when the controller is allowed to look and act.

C. SOLVENCY BOUND (added 2026-11-29).

   Raising R is not free. Borrower debt is denominated in SunPLS, so collateral
   ratio CR = C / (D * R): every 1% added to R removes 1% of every borrower's
   collateral ratio. The protocol creates nothing by raising R - it transfers
   collateral from borrowers to holders, and the transfer capacity is the
   collateral surplus, which is a STOCK.

   The 0.25%/day cap alone does not bound that stock. Compounded over the 140-day
   measurement window it permits 1.0025**140 = +41.8%, which takes a vault minted
   at the 150% floor to 150/1.418 = 105.75% CR - below the 110% liquidation
   threshold. The deployed-style policy cap is therefore, on its own, sufficient
   to liquidate the entire book inside one window while reporting that it obeyed
   its own limit.

   solvency_floor_bps closes that. At each decision the simulated system CR is

       cr_sim = cr_measured / bias

   (the measured CR is the one the chain had at the ACTUAL R; if the hypothetical
   R is `bias` times higher, every CR is `bias` times lower), and the upward step
   is additionally capped at log(cr_sim / floor), clipped at zero. Downward steps
   are never solvency-capped - they raise CR. When the bound binds at zero the
   controller is FROZEN: it holds R, and says so, rather than stepping into
   liquidation. This makes "no unsustainable obligation for borrowers" a property
   of the arithmetic instead of a hope about parameter choice.

   The floor defaults to the 130% redemption threshold with a 5% buffer, because
   130% is where holders may begin redeeming against vaults - i.e. where the
   transfer stops being notional. Passing solvency_floor_bps=None restores the
   old unbounded behaviour, which is kept so the two can be compared.
"""
import math

SIM_DAILY_BIAS_CAP = 0.0025
SIM_CONVERGENCE_K = 0.5
SIM_CONFIRM_UPDATES = 3
SIM_REQUIRE_HEALTH_BPS = 10000
MAX_INDEX_AGE = 2 * 3600

# Vault thresholds, read from SunPLS_Vault_RAI.sol (not guessed):
#   MIN_CR_BPS 15000 (mint floor) / REDEEM_CR_BPS 13000 / LIQ_CR_BPS 11000
VAULT_MIN_CR_BPS = 15000
VAULT_REDEEM_CR_BPS = 13000
VAULT_LIQ_CR_BPS = 11000
SIM_SOLVENCY_FLOOR_BPS = int(VAULT_REDEEM_CR_BPS * 1.05)   # 13650


def headroom_log(cr_bps, floor_bps):
    """How far R may rise, in log space, before CR reaches the floor. Zero when
    already at or under it. This is the whole economic budget for purchasing-power
    indexation: a stock, consumed once, not a rate that can be paid forever."""
    if not cr_bps or not floor_bps or cr_bps <= floor_bps:
        return 0.0
    return math.log(float(cr_bps) / float(floor_bps))


def simulate_dashboard(observations, mode="v4-bias",
                       daily_bias_cap=SIM_DAILY_BIAS_CAP, k=SIM_CONVERGENCE_K,
                       confirm_updates=SIM_CONFIRM_UPDATES,
                       require_health_bps=SIM_REQUIRE_HEALTH_BPS):
    """observations: [{time_ms, nativeAccepted, functionalAccepted, healthBps}]"""
    log_bias = 0.0
    pending_dir, pending_count = None, 0
    f_anchor = None
    traj = []
    prev_time = observations[0]["time_ms"] if observations else 0
    steps = []
    for obs in observations:
        elapsed_days = max(0.0, (obs["time_ms"] - prev_time) / 86400000.0)
        prev_time = obs["time_ms"]
        if mode == "baseline":
            traj.append({"time_ms": obs["time_ms"], "bias": math.exp(log_bias)})
            continue
        index_value = obs["nativeAccepted"] if mode == "native-direct" else obs["functionalAccepted"]
        if f_anchor is None:
            f_anchor = index_value
        log_target = math.log(index_value / f_anchor)
        gap = log_target - log_bias
        health_ok = obs["healthBps"] >= require_health_bps
        direction = "up" if gap > 0 else ("down" if gap < 0 else None)
        if not health_ok or direction is None:
            pending_dir, pending_count = None, 0
            traj.append({"time_ms": obs["time_ms"], "bias": math.exp(log_bias),
                         "pending": 0, "acted": False})
            continue
        if pending_dir == direction:
            pending_count += 1
        else:
            pending_dir, pending_count = direction, 1
        acted = False
        if pending_count >= confirm_updates:
            max_step = daily_bias_cap * elapsed_days
            step = (1 if gap > 0 else -1) * min(abs(k * gap), max_step)
            log_bias += step
            acted = True
            steps.append({"time_ms": obs["time_ms"], "step": step,
                          "elapsed_days": elapsed_days, "gap": gap})
        traj.append({"time_ms": obs["time_ms"], "bias": math.exp(log_bias),
                     "pending": pending_count, "acted": acted})
    return {"trajectory": traj, "steps": steps,
            "final_bias": math.exp(log_bias), "n_obs": len(observations)}


def simulate_clocked(readings, epoch_seconds=86400, mode="v4-bias",
                     daily_bias_cap=SIM_DAILY_BIAS_CAP, k=SIM_CONVERGENCE_K,
                     confirm_epochs=SIM_CONFIRM_UPDATES,
                     require_health_bps=SIM_REQUIRE_HEALTH_BPS,
                     max_index_age=MAX_INDEX_AGE, anchor_index=None,
                     start_ts=None, end_ts=None, stale_policy="hold",
                     expire_epochs=3,
                     solvency_floor_bps=SIM_SOLVENCY_FLOOR_BPS):
    """stale_policy decides what a stale (unusable) epoch does to a pending
    confirmation streak. This is a real design choice, not a detail, because it
    decides whether confirmations separated by an outage may add up:

      "hold"       keep the streak across any number of stale epochs. Treats a
                   missing observation as no evidence either way. Permissive:
                   three confirmations can span an arbitrary stretch.
      "reset"      a stale epoch clears the streak. Confirmations must be
                   CONSECUTIVE FRESH epochs. Strictest.
      "expire"     the streak survives up to expire_epochs stale epochs, then
                   clears. Bounded staleness."""
    """readings: a time-ordered list of what a watcher could observe:
         {ts, functionalAccepted, nativeAccepted, indexTs, healthBps}
       where indexTs is the oracle's own lastUpdateTimestamp (for the staleness
       test). The decision clock runs independently of this list; at each epoch
       boundary the controller takes the most recent reading at or before that
       instant."""
    if not readings:
        return {"trajectory": [], "steps": [], "final_bias": 1.0, "epochs": 0}
    t0 = start_ts if start_ts is not None else readings[0]["ts"]
    t1 = end_ts if end_ts is not None else readings[-1]["ts"]
    log_bias = 0.0
    pending_dir, pending_count = None, 0
    f_anchor = anchor_index
    traj, steps = [], []
    i = 0
    cur = None
    stale_run = 0
    skipped_stale = 0
    skipped_health = 0
    clamped_solvency = 0     # a step shortened by the bound
    frozen_solvency = 0      # a step refused outright: no headroom left
    min_cr_bps = None
    t = t0
    while t <= t1:
        while i < len(readings) and readings[i]["ts"] <= t:
            cur = readings[i]
            i += 1
        if cur is None:
            t += epoch_seconds
            continue
        epoch_days = epoch_seconds / 86400.0
        index_value = cur["nativeAccepted"] if mode == "native-direct" else cur["functionalAccepted"]
        index_ts = cur.get("indexTs", cur["ts"])
        age = t - index_ts
        if index_value is None or age > max_index_age:
            skipped_stale += 1
            stale_run += 1
            if stale_policy == "reset" or (stale_policy == "expire"
                                           and stale_run > expire_epochs):
                pending_dir, pending_count = None, 0
            traj.append({"ts": t, "bias": math.exp(log_bias), "skip": "stale",
                         "age_s": age, "pending": pending_count})
            t += epoch_seconds
            continue
        stale_run = 0
        if f_anchor is None:
            f_anchor = index_value
        log_target = math.log(index_value / f_anchor)
        gap = log_target - log_bias
        health = cur.get("healthBps", 0)
        direction = "up" if gap > 0 else ("down" if gap < 0 else None)
        if health < require_health_bps:
            skipped_health += 1
            pending_dir, pending_count = None, 0
            traj.append({"ts": t, "bias": math.exp(log_bias), "skip": "health",
                         "healthBps": health, "pending": 0})
            t += epoch_seconds
            continue
        if direction is None:
            pending_dir, pending_count = None, 0
            traj.append({"ts": t, "bias": math.exp(log_bias), "pending": 0})
            t += epoch_seconds
            continue
        if pending_dir == direction:
            pending_count += 1
        else:
            pending_dir, pending_count = direction, 1
        # Simulated CR under the hypothetical R: the measured CR is the one the
        # chain had at the ACTUAL R, so a bias of x lowers every CR by x.
        cr_measured = cur.get("crBps")
        cr_sim = (cr_measured / math.exp(log_bias)) if cr_measured else None
        if cr_sim is not None:
            min_cr_bps = cr_sim if min_cr_bps is None else min(min_cr_bps, cr_sim)

        acted = False
        clamped = frozen = False
        if pending_count >= confirm_epochs:
            max_step = daily_bias_cap * epoch_days
            step = (1 if gap > 0 else -1) * min(abs(k * gap), max_step)
            if step > 0 and solvency_floor_bps and cr_sim is not None:
                room = headroom_log(cr_sim, solvency_floor_bps)
                if room <= 0.0:
                    frozen = True
                    frozen_solvency += 1
                    step = 0.0
                elif step > room:
                    clamped = True
                    clamped_solvency += 1
                    step = room
            if step != 0.0:
                log_bias += step
                acted = True
                steps.append({"ts": t, "step": step, "gap": gap,
                              "cr_bps": cr_sim, "clamped": clamped})
        traj.append({"ts": t, "bias": math.exp(log_bias), "pending": pending_count,
                     "acted": acted, "index": index_value, "healthBps": health,
                     "cr_bps": cr_sim,
                     "solvency": ("frozen" if frozen else
                                  ("clamped" if clamped else None))})
        t += epoch_seconds
    return {"trajectory": traj, "steps": steps, "final_bias": math.exp(log_bias),
            "epochs": len(traj), "skipped_stale": skipped_stale,
            "skipped_health": skipped_health, "anchor": f_anchor,
            "stale_policy": stale_policy,
            "solvency_floor_bps": solvency_floor_bps,
            "clamped_solvency": clamped_solvency,
            "frozen_solvency": frozen_solvency,
            "min_cr_bps": min_cr_bps,
            "peak_bias": max([math.exp(0.0)] + [x["bias"] for x in traj])}


def longest_run(values, pred):
    best = cur = 0
    for v in values:
        cur = cur + 1 if pred(v) else 0
        best = max(best, cur)
    return best

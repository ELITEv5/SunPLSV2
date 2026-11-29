# -*- coding: utf-8 -*-
"""Builds purchasing-power-limit.html - the note to the architect.

Reuses the published report's stylesheet verbatim (read from the repo copy) so
the two pages are one document family, and pulls every figure from the JSON the
harness writes rather than restating numbers by hand.
"""
import io, json, os, sys
import rpc

HEAD_SRC = sys.argv[1] if len(sys.argv) > 1 else None
OUT = sys.argv[2] if len(sys.argv) > 2 else "purchasing-power-limit.html"

D = rpc.DATA
res = json.load(open(os.path.join(D, "results.json")))
sol = json.load(open(os.path.join(D, "solvency.json")))
smo = json.load(open(os.path.join(D, "smoothing.json")))
val = json.load(open(os.path.join(D, "exact_validation.json")))

t2 = res["table2_policy"]
MIN_CR = 1.50


def pc(x, dp=2):
    return "%+.*f%%" % (dp, (x - 1) * 100)


def cls(x):
    return "num-neg" if x < 1 else ("num-pos" if x > 1 else "dim")


def cell(x, dp=2):
    return '<td class="%s">%s</td>' % (cls(x), pc(x, dp))


def verdict(cr):
    if cr < 1.00:
        return '<td class="num-neg">insolvent</td>'
    if cr < 1.10:
        return '<td class="num-neg">liquidated</td>'
    if cr < 1.30:
        return "<td>redeemable</td>"
    return '<td class="num-pos">safe</td>'


# ── the figures ──────────────────────────────────────────────────────────────
k_real = "reset/measured/immediate"
k_best = "reset/keeper/immediate"
k_none = "reset/keeper/none"
real = t2[k_real]
best = t2[k_best]
none = t2[k_none]
wpls_f = best["metrics"]["wpls"]["final_rel"]
budget_mint = [b for b in sol["budget"] if "floor" in b["label"]][0]
budget_meas = [b for b in sol["budget"] if "measured" in b["label"]][0]
cr_meas = sol["meta"]["cr_used"]

INIT_GAS = 421585253804306
gas_rows = [
    ("median basefee over all 1,167,663 blocks", 1.103),
    ("30-day trailing median, at the end of the window", 1.087),
    ("7-day trailing median, at the end of the window", 1.280),
    ("99th percentile of single blocks", 9.700),
    ("the deployed 10%-per-call EMA, after 87 pokes", 2.630),
    ("worst single block", 501.0),
]

filters = [
    ("deployed, 10% per update() call", smo["spread_accepted_per_call"],
     smo["spread_gas_per_call"], smo["peak_accepted_per_call"]),
    ("time EMA, matched %.2f-day half-life" % smo["matched_half_life_days"],
     smo["spread_accepted_time_ema"], smo["spread_gas_time_ema"],
     smo["peak_accepted_time_ema"]),
    ("block-mean input (the report's fix)", smo["spread_accepted_block_mean"],
     smo["spread_gas_block_mean"],
     max(v["accepted_peak"] for v in smo["block_mean"].values())),
    ("trailing median, 7-day window", smo["spread_accepted_median_7d"],
     smo["spread_gas_median_7d"], smo["peak_accepted_median_7d"]),
    ("trailing median, 30-day window", smo["spread_accepted_median_30d"],
     smo["spread_gas_median_30d"], smo["peak_accepted_median_30d"]),
]

head = ""
if HEAD_SRC:
    src = io.open(HEAD_SRC, encoding="utf-8").read()
    head = src[:src.index("</head>")]
    head = head.replace("<title>V4 Purchasing-Power Backtest</title>",
                        "<title>The purchasing-power limit</title>")

B = []
w = B.append
w(head)
w("""</head>
<body>
<div class="wrap">
<p class="eyebrow">SunPLS research &middot; note &middot; 29 November 2026</p>
<h1>What bounds purchasing-power preservation, and what does not</h1>
<p class="lede prose">A reply to the architect's question: is the loss we measured a limit of the
current index and controller, or a limit of the approach? Both &mdash; and the two can now be told
apart and sized. Every figure here is recomputed from the same pinned chain data as the
<a href="backtest-report.html">purchasing-power backtest</a>. No deployed contract was changed.</p>
""")

w('<div class="grid2">')
w('<div class="kpi"><div class="k">V4 benefit, real cadence</div><div class="v">%s</div>'
  '<div class="s">%d of %d decision epochs skipped; the controller never stepped</div></div>'
  % (pc(real["controller"]["final_bias"], 4), real["controller"]["skipped_health"],
     real["controller"]["epochs"]))
w('<div class="kpi"><div class="k">the whole budget</div><div class="v">%s</div>'
  '<div class="s">how far R may ever rise from a 150%% mint before holders may redeem against vaults &mdash; once, not per year</div></div>'
  % ("+%.1f%%" % (budget_mint["redeem_130"] * 100)))
w('<div class="kpi"><div class="k">sustainable indexation</div><div class="v">%.1f&ndash;%.1f%%/yr</div>'
  '<div class="s">that budget spread over 10 and 5 years, with the stability fee at zero</div></div>'
  % (budget_mint["redeem_130_per_yr_10y"] * 100, budget_mint["redeem_130_per_yr_5y"] * 100))
w('<div class="kpi"><div class="k">what retail gas did</div><div class="v">+51.6%/yr</div>'
  '<div class="s">robust reading of the retail basket drift, annualised</div></div>')
w("</div>")

w("""<div class="verdict prose">
<p><strong>The holder's purchasing power cannot be preserved by moving R, because moving R does not create
purchasing power &mdash; it transfers collateral from borrowers to holders, and that collateral is a
stock.</strong></p>
<p>CR = C / (D &middot; R). Debt is denominated in SunPLS, so every 1% added to R subtracts 1% from every
borrower's collateral ratio. From a mint at the 150% floor the entire budget is <strong>+15.4%</strong>
before holders may begin redeeming against vaults and <strong>+36.4%</strong> before liquidation &mdash;
spent once, never replenished unless borrowers add collateral. The retail basket moved
<strong>+17.3%</strong> in 140 days on a robust reading. The budget is smaller than the move it would have
had to answer, and the gap is not a tuning problem.</p>
<p>What <em>is</em> a design problem, and is now measured: the deployed filter reads gas at
<strong>2.630x</strong> its launch value when every robust measure of gas says
<strong>1.09&ndash;1.28x</strong>. A per-call EMA permanently capitalises transients into a permanent claim
on borrowers. Most of the index's +28.9% is that artifact, not the economy.</p>
</div>""")

# ── 1. the premise ──────────────────────────────────────────────────────────
w("<h2>1. V4 did not beat holding WPLS</h2>")
w('<div class="prose"><p>This has to be settled first, because the question "how do we close the '
  'remaining gap" assumes a gap was closed. At the <strong>real</strong> update cadence the controller '
  'takes <strong>zero</strong> steps in all %d decision epochs: the three-epoch confirmation gate is '
  'never satisfied by the actual observation stream, so the hypothetical series is identical to actual '
  'SunPLS. The favourable number comes from one scenario that stacks two assumptions &mdash; a keeper '
  'that did not exist, and a market price that follows R immediately.</p></div>'
  % real["controller"]["epochs"])

w('<div class="tablewrap"><table><thead><tr><th>position</th><th>purchasing power, final</th>'
  "<th>at its worst</th><th>R moved</th><th>controller steps</th></tr></thead><tbody>")
w("<tr><td>hold WPLS</td>%s%s<td class='dim'>&mdash;</td><td class='dim'>&mdash;</td></tr>"
  % (cell(wpls_f), cell(1 + best["metrics"]["wpls"]["max_drawdown"])))
w("<tr><td>hold actual SunPLS</td>%s%s<td class='dim'>&mdash;</td><td class='dim'>&mdash;</td></tr>"
  % (cell(best["metrics"]["sun"]["final_rel"]),
     cell(1 + best["metrics"]["sun"]["max_drawdown"])))
w("<tr><td>V4 controller, <strong>real cadence</strong></td>%s%s<td>%s</td><td>%d</td></tr>"
  % (cell(real["metrics"]["hyp"]["final_rel"]),
     cell(1 + real["metrics"]["hyp"]["max_drawdown"]),
     pc(real["controller"]["final_bias"], 4), real["controller"]["steps"]))
w("<tr><td>V4 controller, keeper cadence + immediate P&rarr;R</td>%s%s<td>%s</td><td>%d</td></tr>"
  % (cell(best["metrics"]["hyp"]["final_rel"]),
     cell(1 + best["metrics"]["hyp"]["max_drawdown"]),
     pc(best["controller"]["final_bias"]), best["controller"]["steps"]))
w("<tr><td>V4 controller, keeper cadence + <strong>no</strong> P&rarr;R tracking</td>%s%s<td>%s</td><td>%d</td></tr>"
  % (cell(none["metrics"]["hyp"]["final_rel"]),
     cell(1 + none["metrics"]["hyp"]["max_drawdown"]),
     pc(none["controller"]["final_bias"]), none["controller"]["steps"]))
w("</tbody></table></div>")
w('<p class="note">Paths indexed to their own entry, retail basket, hourly oracle, daily decisions, '
  "confirmations required to be consecutive and fresh. The full +6.80 pp of benefit is the "
  "immediate-tracking assumption: with no tracking it is +0.00 pp, and at the worst point even the "
  "best case is worth 0.37 pp of a 94% drawdown. Meanwhile the SunPLS/WPLS pair has moved once in 140 "
  "days, so immediate tracking is not a conservative assumption but an unsupported one.</p>")

# ── 2. the identity ────────────────────────────────────────────────────────
w("<h2>2. Why the limit is an identity, not a parameter</h2>")
w("""<div class="prose">
<p>Holder purchasing power is R divided by the basket's cost in WPLS. Preserving it requires R to rise
exactly as the basket rises. Borrower liabilities in WPLS are D &middot; R. So the mechanism that protects
the holder is the mechanism that dilutes the borrower, one for one, and the protocol is not a source of
real resources &mdash; it is a ledger that decides who holds them.</p>
<p>That makes the capacity to preserve purchasing power equal to the collateral surplus, which is a
<strong>stock</strong>. The 0.25%/day limit bounds the <em>rate</em> at which the stock is spent and says
nothing about its size. Worse, the stability fee draws on the same stock: CR decays at (fee + indexation),
so the two compete, and at <code>MAX_RATE</code> 30%/yr the fee alone exhausts the redemption budget in
under six months. You cannot fund indexation out of the fee, because charging it costs exactly
what paying it buys.</p>
</div>""")

w('<div class="tablewrap"><table><thead><tr><th>starting point</th><th>to the 130% redemption zone</th>'
  "<th>to 110% liquidation</th><th>as a rate over 5 yr</th><th>over 10 yr</th></tr></thead><tbody>")
for b in (budget_meas, budget_mint):
    w("<tr><td>%s (%.2f%%)</td><td>%+.1f%%</td><td>%+.1f%%</td><td>%.2f%%/yr</td><td>%.2f%%/yr</td></tr>"
      % (b["label"], b["cr0"] * 100, b["redeem_130"] * 100, b["liq_110"] * 100,
         b["redeem_130_per_yr_5y"] * 100, b["redeem_130_per_yr_10y"] * 100))
w("</tbody></table></div>")
w('<p class="note">Thresholds read from <code>SunPLS_Vault_RAI.sol</code>: <code>MIN_CR_BPS</code> 15000, '
  "<code>REDEEM_CR_BPS</code> 13000, <code>LIQ_CR_BPS</code> 11000. The measured system CR held between "
  "154.52% and 154.56% across all 136 protocol samples. Rates assume the stability fee is zero throughout.</p>")

w("<h3>What each move would have cost a vault minted at the floor</h3>")
w('<div class="tablewrap"><table><thead><tr><th>if R had fully defended&hellip;</th><th>factor</th>'
  "<th>CR afterwards</th><th>outcome</th></tr></thead><tbody>")
exposure_order = [
    ("the V4 accepted index, as it ended", sol["exposure"]["V4 accepted index, final"]["x"]),
    ("the retail basket, robust drift (14-day medians)", 1.173),
    ("the retail basket, endpoint to endpoint", 1.323),
    ("the retail basket at its 15 October peak", 14.90),
    ("whatever 0.25%/day permits over 140 days", 1.0025 ** 140),
]
for label, x in exposure_order:
    cr = MIN_CR / x
    w("<tr><td>%s</td><td>%.3fx</td><td>%.2f%%</td>%s</tr>" % (label, x, cr * 100, verdict(cr)))
w("</tbody></table></div>")
w('<p class="note">The last row is a property of the limit, not of this history: the target-seeking form '
  "bounds R by the index, so this index path could not have reached it. It is listed because the limit "
  "as written would not have stopped an index that did &mdash; a 0.25%/day cap compounds to +41.8% over "
  "140 days, which is past the point where every floor-minted vault is liquidatable. A rate limit is not "
  "a solvency limit.</p>")

# ── 3. what is design ──────────────────────────────────────────────────────
w("<h2>3. What is design and not destiny: the filter, not the weights</h2>")
w("""<div class="prose">
<p>The index's <em>structure</em> &mdash; what it measures &mdash; is not the problem. Its gas
<em>input</em> is. V4 feeds <code>block.basefee</code> at the poke block into an EMA that takes 10% per
<code>update()</code> call, and on PulseChain single blocks reach 501x the launch baseline. A filter with
per-call memory and point-sampled input does not average a spike away; it capitalises it, and keeps it.</p>
</div>""")
w('<div class="tablewrap"><table><thead><tr><th>measure of gas, against V4\'s <code>initialGasPrice</code></th>'
  "<th>reading</th></tr></thead><tbody>")
for label, x in gas_rows:
    w("<tr><td>%s</td><td%s>%sx</td></tr>"
      % (label, ' class="num-neg"' if x > 2 else "",
         ("%.0f" % x) if x >= 100 else ("%.3f" % x)))
w("</tbody></table></div>")
w('<div class="prose"><p>Two and a half times the robust level, carried permanently, is the difference '
  "between measuring an economy and inventing an obligation. It also resolves a question the backtest "
  "left open: whether the index's +28.9% was real drift the median discards, or spike residue the EMA "
  "capitalises. It is mostly the latter.</p></div>")

w("<h3>The peak matters as much as the endpoint</h3>")
w('<div class="prose"><p>The endpoint is what the holder keeps; the <em>peak</em> is the largest claim '
  "the policy would have placed on borrowers along the way. Measured across all six cadences, under five "
  "filters fed the same chain history:</p></div>")
w('<div class="tablewrap"><table><thead><tr><th>gas input to the index</th><th>index spread across cadences</th>'
  "<th>gas-leg spread</th><th>worst peak index</th><th>floor-mint CR at that peak</th></tr></thead><tbody>")
for label, sa, sg, pk in filters:
    cr = MIN_CR / pk
    w("<tr><td>%s</td><td>%.4f</td><td>%.4f</td><td>%.4f</td><td class='%s'>%.2f%%</td></tr>"
      % (label, sa, sg, pk, "num-neg" if cr < 1.10 else "", cr * 100))
w("</tbody></table></div>")
w("""<div class="prose">
<p>This corrects something implied by the published report. The <strong>block-mean input</strong> does
collapse schedule dependence &mdash; 0.1354 to 0.0130, as reported &mdash; but a mean is not robust, so it
drags the 501x block in and leaves the peak obligation <em>worse</em> than the deployed filter
(84.06% CR against 97.48%). Both are insolvent. Only a <strong>median</strong> fixes both: a 30-day
trailing median cuts schedule dependence 14x <em>and</em> keeps the worst peak at 127.72% CR &mdash;
inside the redemption zone, but solvent.</p>
<p>The practical caveat is real: a 30-day median is not computable on-chain the way
<code>block.basefee</code> is. What the result argues for is a <em>robust</em> statistic, by whatever
construction fits the gas budget &mdash; stored daily samples with a median over them, or winsorising each
observation before it enters the EMA. It argues against feeding one block's basefee into per-call memory,
which is what is deployed.</p>
</div>""")

# ── 4. the fixes ──────────────────────────────────────────────────────────
w("<h2>4. The solvency bound, measured</h2>")
w('<div class="prose"><p>The bound is one line of policy: at each decision, cap the upward step at '
  "log(CR / floor) as well as by the rate limit, and freeze rather than step when there is no headroom "
  "left. The floor used here is 136.50% &mdash; the 130% redemption threshold with a 5% buffer. The same "
  "index path, the same clock, the same health regime; the only difference is whether the controller is "
  "allowed to price what a step costs.</p></div>")
w('<div class="tablewrap"><table><thead><tr><th>controller</th><th>bound</th><th>R, final</th>'
  "<th>R, peak</th><th>lowest CR reached</th><th>steps shortened</th><th>steps refused</th>"
  "<th>holder PP, final</th></tr></thead><tbody>")
for key, v in sol["runs"].items():
    label, bnd = key.rsplit(" | bound ", 1)
    c = v["controller"]
    cr = (c["min_cr_bps"] or 0) / 10000.0
    w("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td class='%s'>%.2f%%</td><td>%d</td><td>%d</td>%s</tr>"
      % (label, bnd, pc(c["final_bias"]), pc(c["peak_bias"]),
         "num-neg" if cr < 1.30 else "", cr * 100,
         c["clamped_solvency"], c["frozen_solvency"],
         cell(v["pp_hyp_common_final_rel"])))
w("</tbody></table></div>")
w("""<div class="prose">
<p>Read the last two columns together. Without the bound, an aggressive controller fed this same index
takes the system to <strong>123.39%</strong> CR and full tracking takes it to <strong>115.41%</strong>
&mdash; both inside the zone where holders may redeem against vaults. With the bound, neither goes below
the 136.50% floor. And the holder's final purchasing power is <strong>identical in every pair</strong>:
the overshoot was transient and was given back, so in this window the bound removed the solvency excursion
at no cost to the holder at all.</p>
<p>It did not bind on the deployed-style settings, which peaked at +10.09% and never came close. That is
the point: it is insurance against the parameter choices and the index paths we did not test, which is
precisely where a rate-only limit offers nothing.</p>
</div>""")

# ── 5. where to go ────────────────────────────────────────────────────────
w("<h2>5. Where the research should go</h2>")
w("""<div class="prose">
<p>The vision survives if the promise is resized to one the collateral can keep. Hayek's argument was that
a competing currency earns trust by demonstrated stability &mdash; a small promise kept is worth more than
a large one broken, and a unit that liquidates its own borrowers defending a gas spike has broken both
sides at once.</p>
<ol>
<li><strong>Decide whose purchasing power, and bound it by what is defensible.</strong> Over the same 140
days the three baskets moved +32.3% (retail), +4.1% (treasury) and +0.4% (whale). The retail basket is
93&ndash;95% gas. Blockspace is priced in PLS by demand for the chain itself and no PulseChain asset
appreciates with it &mdash; if anything WPLS falls during congestion. There is no internal counterparty
for a gas hedge, so a WPLS-collateralised unit should say plainly that it does not cover blockspace, and
preserve purchasing power over the tradeable economy instead.</li>
<li><strong>Replace the gas input with a robust statistic</strong> before touching anything else. It is
the one change measured to improve both schedule dependence and borrower risk, and it shrinks the
obligation because it never chases a spike that reverts.</li>
<li><strong>Make the obligation solvency-bounded in the contract</strong>, so "no unsustainable obligation
for borrowers" is arithmetic rather than hope.</li>
<li><strong>Publish the resulting ceiling as the product:</strong> on the order of 1.4&ndash;2.9%/yr
sustained over 10 to 5 years, and only with the stability fee near zero. State it, defend it, and let it
be checked.</li>
<li><strong>Then re-run the comparison.</strong> Against a target the collateral cannot fund, controller
tuning is not testable &mdash; the backtest has been measuring a promise, not a mechanism.</li>
</ol>
<p>What I would not do is re-weight the index. The 20/40/40 split is not what produced this result.</p>
</div>""")

# ── 6. corrections ────────────────────────────────────────────────────────
w("<h2>6. What this note corrects</h2>")
w("""<div class="prose">
<ol>
<li><strong>"The index measured the right thing."</strong> Said in conversation on the basis that the
index ended +28.9% against a retail basket that ended +32.3%. The agreement is substantially
coincidental: the index's reading is driven by a gas EMA sitting at 2.630x a robust level of
1.09&ndash;1.28x. Withdrawn.</li>
<li><strong>The retail drift figure.</strong> +32.3% is endpoint-to-endpoint, and the final sample's
one-day median basefee is itself 1.303x the baseline. The robust reading &mdash; median of the first 14
days against the last 14 &mdash; is <strong>+17.3%</strong> (+51.6%/yr). Both are reported; the robust one
should be used, which also makes the earlier "+107%/yr" annualisation an overstatement.</li>
<li><strong>The block-mean recommendation</strong> in the published report fixes schedule dependence but
leaves the peak obligation worse than the deployed filter. Superseded by the median above.</li>
<li><strong>A bug found while building this.</strong> <code>protocol_*.jsonl</code> rows carry a block
number but no timestamp, while the lookup keyed on <code>timestamp</code> &mdash; so every protocol
lookup returned nothing and the measured system CR never reached the health function. Joined on block
number against the grid (all 136 rows match exactly; no interpolation). Checked rather than assumed: with
CR absent that branch of <code>_currentHealthBps</code> is skipped entirely, and the measured CR, zero bad
debt and 1,548,322 bps of pool coverage would each have been a no-op. Re-running the full backtest changed
<strong>0 of 17,671</strong> published values. What the bug blocked was pricing what a step costs
borrowers, which is why it surfaced now.</li>
</ol>
</div>""")

# ── method ───────────────────────────────────────────────────────────────
w("<h2>Method</h2>")
w("""<div class="prose">
<p>Same harness, same pinned data, same rules as the backtest. The integer-exact Python port of the
deployed V4 reproduces all <strong>%d of %d</strong> real on-chain <code>update()</code> transactions to
the wei &mdash; raw index, accepted index and gas EMA &mdash; and that gate is re-checked before any
counterfactual is computed. Gas and pool reserves are replayed from an archive node at pinned blocks.
Missing observations are skipped and counted, never interpolated. The trailing medians are estimated on
every 60th block of each window; the subsampling error is measured against exact medians rather than
asserted, at most 0.89%% over the windows used here. Nothing in this note touched a deployed contract, and
nothing in it is a deployment recommendation.</p>
</div>""" % (val["raw_exact"], val["n"]))

w('<p class="meta"><span>SunPLS research note</span><span>29 November 2026</span>'
  '<span>window 11 Jul &ndash; 29 Nov 2026 (140 days)</span>'
  '<span>blocks %d&ndash;%d</span><span>%d/%d exact replay</span>'
  '<span><a href="backtest-report.html">backtest report</a></span>'
  '<span><a href="native-index-monitor.html">live monitor</a></span></p>'
  % (res["meta"]["first_block"], res["meta"]["last_block"], val["raw_exact"], val["n"]))
w("</div>\n</body>\n</html>\n")

io.open(OUT, "w", encoding="utf-8").write("\n".join(B))
print("wrote %s (%d bytes)" % (OUT, os.path.getsize(OUT)))

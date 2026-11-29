# -*- coding: utf-8 -*-
"""Builds report.html (the artifact page) from the harness outputs."""
import datetime
import json
import os

import consts
import gasseries
import rpc

D = rpc.DATA
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "report.html")
STANDALONE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "report_standalone.html")


def write_standalone(artifact_html):
    """A self-contained document for ordinary web hosting.

    report.html is written to the Artifact page contract: no doctype, no
    <head>, no <body>, because the publisher wraps it and supplies a small
    reset. Served from anywhere else it needs that wrapper itself, so this
    rebuilds the same shape: charset, viewport, the reset the skeleton gives,
    and the page's own <title>/<link>/<style> lifted into a real head."""
    body = artifact_html
    cut = body.index("</style>") + len("</style>")
    head, rest = body[:cut], body[cut:]
    head = "\n".join(l for l in head.split("\n")
                      if "claude:viewport-fit-sides" not in l)
    doc = (
        "<!doctype html>\n<html lang=\"en\">\n<head>\n"
        "<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1, "
        "viewport-fit=cover\">\n"
        "<style>\n"
        ":root{color-scheme:light;padding-top:env(safe-area-inset-top,0px);"
        "padding-bottom:env(safe-area-inset-bottom,0px)}\n"
        "body{margin:0;font:14px system-ui,-apple-system,sans-serif}\n"
        "img{max-width:100%}\n[hidden]{display:none!important}\n"
        "</style>\n"
        + head + "\n</head>\n<body>\n" + rest.strip() + "\n</body>\n</html>\n")
    with open(STANDALONE, "w") as f:
        f.write(doc)
    return doc


def load(name):
    with open(os.path.join(D, name)) as f:
        return json.load(f)


def d(ts, fmt="%b %d"):
    return datetime.datetime.utcfromtimestamp(ts).strftime(fmt)


def pct(x, nd=2, sign=True):
    s = "%+.*f%%" if sign else "%.*f%%"
    return s % (nd, x)


# ── chart helpers ────────────────────────────────────────────────────────────
def esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def line_chart(series_list, xmin, xmax, ymin, ymax, w=880, h=320, log=True,
               yticks=None, xticks=None, bands=None, marks=None, ylabel=""):
    """series_list: [{'pts': [(x, y)], 'color': token, 'label': str, 'dash': bool}]"""
    import math
    pad_l, pad_r, pad_t, pad_b = 54, 14, 14, 30
    iw, ih = w - pad_l - pad_r, h - pad_t - pad_b

    def X(x):
        return pad_l + (x - xmin) / float(xmax - xmin) * iw

    def Y(y):
        if log:
            a, b = math.log(ymin), math.log(ymax)
            v = math.log(max(y, ymin * 0.999))
        else:
            a, b = ymin, ymax
            v = y
        return pad_t + ih - (v - a) / (b - a) * ih

    out = ['<svg viewBox="0 0 %d %d" width="100%%" role="img" class="chart">' % (w, h)]
    for bnd in (bands or []):
        x0, x1, lab = bnd
        out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" class="band"/>'
                   % (X(x0), pad_t, max(1.0, X(x1) - X(x0)), ih))
        if lab:
            out.append('<text x="%.1f" y="%.1f" class="bandlab">%s</text>'
                       % (X(x0) + 5, pad_t + ih - 7, esc(lab)))
    for yt in (yticks or []):
        y = Y(yt)
        out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" class="grid"/>'
                   % (pad_l, y, w - pad_r, y))
        out.append('<text x="%.1f" y="%.1f" class="ytick">%s</text>'
                   % (pad_l - 7, y + 3.5, esc(("%g" % yt) if yt >= 1 else ("%.2f" % yt))))
    for xt, lab in (xticks or []):
        x = X(xt)
        out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" class="gridv"/>'
                   % (x, pad_t, x, pad_t + ih))
        out.append('<text x="%.1f" y="%.1f" class="xtick">%s</text>'
                   % (x, h - 9, esc(lab)))
    for s in series_list:
        pts = " ".join("%.1f,%.1f" % (X(x), Y(y)) for x, y in s["pts"])
        extra = ' stroke-dasharray="5 4"' if s.get("dash") else ""
        if s.get("w"):
            extra += ' stroke-width="%s"' % s["w"]
        if s.get("op"):
            extra += ' stroke-opacity="%s"' % s["op"]
        out.append('<polyline points="%s" fill="none" class="ln %s"%s/>'
                   % (pts, s["color"], extra))
    for mk in (marks or []):
        x, y, lab, align = mk
        out.append('<circle cx="%.1f" cy="%.1f" r="3.5" class="mk"/>' % (X(x), Y(y)))
        anchor = "end" if align == "l" else "start"
        dx = -7 if align == "l" else 7
        out.append('<text x="%.1f" y="%.1f" text-anchor="%s" class="mklab">%s</text>'
                   % (X(x) + dx, Y(y) - 6, anchor, esc(lab)))
    if ylabel:
        out.append('<text x="4" y="%.1f" class="axlab" transform="rotate(-90 12 %.1f)">%s</text>'
                   % (pad_t + ih / 2, pad_t + ih / 2, esc(ylabel)))
    out.append("</svg>")
    return "".join(out)


def bar_chart(rows, w=880, bar_h=26, gap=9, vmax=None, refs=None, fmt="%.2fx"):
    """rows: [(label, value, color_token, note)]"""
    pad_l, pad_r, pad_t = 150, 90, 10
    vmax = vmax or max(r[1] for r in rows) * 1.12
    h = pad_t * 2 + len(rows) * (bar_h + gap)
    iw = w - pad_l - pad_r
    out = ['<svg viewBox="0 0 %d %d" width="100%%" role="img" class="chart">' % (w, h)]
    for rv, lab in (refs or []):
        x = pad_l + rv / vmax * iw
        out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" class="ref"/>'
                   % (x, pad_t - 2, x, h - pad_t + 2))
        out.append('<text x="%.1f" y="%.1f" class="reflab">%s</text>' % (x + 4, pad_t + 8, esc(lab)))
    y = pad_t
    for lab, v, color, note in rows:
        bw = max(1.5, v / vmax * iw)
        out.append('<rect x="%d" y="%.1f" width="%.1f" height="%d" rx="2" class="bar %s"/>'
                   % (pad_l, y, bw, bar_h, color))
        out.append('<text x="%d" y="%.1f" text-anchor="end" class="barlab">%s</text>'
                   % (pad_l - 10, y + bar_h * 0.68, esc(lab)))
        out.append('<text x="%.1f" y="%.1f" class="barval">%s</text>'
                   % (pad_l + bw + 7, y + bar_h * 0.68, esc(fmt % v)))
        if note:
            out.append('<text x="%.1f" y="%.1f" class="barnote">%s</text>'
                       % (pad_l + 6, y + bar_h * 0.68, esc(note)))
        y += bar_h + gap
    out.append("</svg>")
    return "".join(out)


# ── page ─────────────────────────────────────────────────────────────────────
def main():
    res = load("results.json")
    brackets = load("step2_brackets.json")
    gas = load("gas_sampling.json")
    stress_doc = load("stress_results.json")
    stress = stress_doc["scenarios"] if isinstance(stress_doc, dict) else stress_doc
    recon = load("reconciliation.json")
    smooth = load("smoothing.json")
    expiry = load("confirm_expiry.json")
    val = load("exact_validation.json")
    obslog = load("obslog_reconciliation.json")
    evman = load("events_manifest.json")
    gman = load("grid_%d_manifest.json" % 360) if os.path.exists(
        os.path.join(D, "grid_360_manifest.json")) else {}
    bman = load("basefee_manifest.json")

    # days since the last SunPLS/WPLS swap, from the pair's own blockTimestampLast
    _w = rpc.dec_uints(rpc.call_one(
        "eth_call", [{"to": consts.PAIR_SUN, "data": "0x0902f1ac"}, "latest"],
        cache=False), 3)
    import time as _t
    sun_idle_days = int((_t.time() - _w[2]) // 86400)


    INIT = consts.V4_CFG["initialGasPrice"]
    # the worst day for the retail basket, and that day's measured gas distribution
    cs = res["cost_series_retail"]
    worst_row = max(cs, key=lambda r: r["cost"])
    wstat = gasseries.window(worst_row["block"], 8640)
    worst_gas = {"median": wstat["median"] / float(INIT), "mean": wstat["mean"] / float(INIT),
                 "max": wstat["max"] / float(INIT)}
    now_gas_med = gasseries.window(
        gasseries.load()[0] + len(gasseries.load()[1]) - 8640, 8640)["median"] / float(INIT)

    _proto = [json.loads(l) for l in open(os.path.join(D, "protocol_8640.jsonl"))]
    _p = [r for r in _proto if r.get("totalDebt")][-1]
    coverage_x = _p["poolDeposits"] / float(_p["totalDebt"])

    meta = res["meta"]
    t1 = res["table1_real_positions"]
    t1b = res["table1b_entry_friction"]
    t2 = res["table2_policy"]
    t3 = res["table3_cadence"]
    chart = res["chart"]
    t0, t1ts = chart[0]["ts"], chart[-1]["ts"]   # first and last PRICED sample

    # chart 1 - purchasing power, retail basket, each series indexed to its entry
    b_w = chart[0]["pp_wpls"]
    b_s = chart[0]["pp_sun"]
    b_h = chart[0]["pp_hyp"]
    s_w = [(c["ts"], c["pp_wpls"] / b_w) for c in chart]
    s_s = [(c["ts"], c["pp_sun"] / b_s) for c in chart]
    s_h = [(c["ts"], c["pp_hyp"] / b_h) for c in chart]
    lo = min(min(y for _, y in s) for s in (s_w, s_s, s_h))
    hi = max(max(y for _, y in s) for s in (s_w, s_s, s_h))
    worst = min(s_s, key=lambda p: p[1])
    gap_start = 1795000000  # filled below from the real event gap
    ev = [json.loads(l) for l in open(os.path.join(D, "v4_events.jsonl"))]
    gaps = sorted(((ev[i + 1]["timestamp"] - ev[i]["timestamp"], ev[i]["timestamp"],
                    ev[i + 1]["timestamp"]) for i in range(len(ev) - 1)), reverse=True)
    gap_len, gap_start, gap_end = gaps[0]
    xticks = []
    cur = datetime.datetime.utcfromtimestamp(t0).replace(day=1, hour=0, minute=0, second=0)
    for _ in range(7):
        cur = (cur + datetime.timedelta(days=32)).replace(day=1)
        ts = int((cur - datetime.datetime(1970, 1, 1)).total_seconds())
        if t0 < ts < t1ts:
            xticks.append((ts, cur.strftime("%b")))
    c1 = line_chart(
        [{"pts": s_w, "color": "c-wpls", "label": "WPLS", "w": 5, "op": "0.5"},
         {"pts": s_s, "color": "c-sun", "label": "SunPLS"},
         {"pts": s_h, "color": "c-pol", "label": "policy", "dash": True}],
        t0, t1ts, max(0.05, lo * 0.85), max(1.25, hi * 1.08), log=True,
        yticks=[0.1, 0.2, 0.5, 1.0], xticks=xticks,
        bands=[(gap_start, gap_end, "no oracle observations (%d days)" % (gap_len // 86400))],
        marks=[(worst[0], worst[1], "%s: %s" % (d(worst[0]), pct((worst[1] - 1) * 100, 1)), "l")],
        ylabel="baskets affordable (entry = 1.0)")

    # chart 2 - blockspace reading by sampling schedule
    cad_rows = [("as actually poked (87x)", gas["chain_smoothed_now_x"], "b-hot",
                 "what the live contract reads")]
    for label, key in (("every 30 min", "30min"), ("hourly", "1h"), ("every 6 h", "6h"),
                       ("every 12 h", "12h"), ("daily", "daily"), ("every 2 days", "2day"),
                       ("weekly", "weekly")):
        cad_rows.append((label, gas["cadences"][key]["ema_x"], "b-cool", ""))
    c2 = bar_chart(cad_rows, vmax=3.1,
                   refs=[(gas["period_median_x"], "per-block median %.2fx" % gas["period_median_x"]),
                         (gas["period_mean_x"], "mean %.2fx" % gas["period_mean_x"])])

    # chart 3 - policy output by observation convention
    br_rows = []
    for b in brackets:
        name = b["rule"]
        tone = "b-hot" if b["final_bias_pct"] > 1 else "b-cool"
        br_rows.append((name.replace("A. ", "").replace("B. ", "").replace("C. ", ""),
                        b["final_bias_pct"], tone, ""))
    c3 = bar_chart(br_rows, vmax=20.0, fmt="%+.4f%%", bar_h=22, gap=8)

    # stress table rows worth showing
    want = ["S0 calm, immediate tracking", "S3 bust: liq -40% + gas x4",
            "S9 bust, 10 vaults wide 132-300%", "S12 bust, 10 vaults wide, DELAYED tracking",
            "S13 bust, 10 vaults wide, WEAK tracking", "S14 bust, 10 vaults wide, NO tracking",
            "S15 bust, 10 vaults spread, DELAYED tracking",
            "S11 bust, 10 vaults wide, 2-day pokes (real cadence)",
            "S17 bust, wide, delayed, keeper outage 10d"]
    srows = []
    for lab in want:
        for s in stress:
            if s["label"] == lab:
                r = s["result"]
                srows.append((lab, r))
    html = []
    A = html.append
    A('<title>V4 Purchasing-Power Backtest</title>')
    A('<meta name="claude:viewport-fit-sides" content="cover">')
    A('<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600&family=IBM+Plex+Mono:wght@400;500&display=swap">')
    A('''<style>
/* Layout: one measured column; figures break out full width; data in a mono face. */
:root{
  --bg:#f2f3f5; --surface:#ffffff; --surface2:#e9ebee; --ink:#14171c; --muted:#596270;
  --line:#d3d7dd; --accent:#2b4a7d; --wpls:#2f6f8f; --sun:#9a6b16; --pol:#8a3566;
  --hot:#b03a1d; --ok:#2f6b4f;
  --sans:'IBM Plex Sans',system-ui,-apple-system,Segoe UI,sans-serif;
  --mono:'IBM Plex Mono',ui-monospace,SFMono-Regular,Menlo,monospace;
}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){
  --bg:#101318; --surface:#171b21; --surface2:#1e232b; --ink:#e7eaee; --muted:#98a2b1;
  --line:#2b313a; --accent:#8fb3e6; --wpls:#6fb3d2; --sun:#d8a94a; --pol:#d886b4;
  --hot:#e8714c; --ok:#6cc39a; color-scheme:dark}}
:root[data-theme="dark"]{
  --bg:#101318; --surface:#171b21; --surface2:#1e232b; --ink:#e7eaee; --muted:#98a2b1;
  --line:#2b313a; --accent:#8fb3e6; --wpls:#6fb3d2; --sun:#d8a94a; --pol:#d886b4;
  --hot:#e8714c; --ok:#6cc39a; color-scheme:dark}
body{background:var(--bg);color:var(--ink);font-family:var(--sans);line-height:1.55;
  -webkit-font-smoothing:antialiased}
.wrap{max-width:1000px;margin:0 auto;padding-left:max(16px,env(safe-area-inset-left,0px));
  padding-right:max(16px,env(safe-area-inset-right,0px));padding-block:clamp(28px,5vw,56px)}
.prose{max-width:68ch}
h1{font-size:clamp(1.65rem,3.6vw,2.5rem);line-height:1.1;margin:0 0 .5rem;font-weight:600;
  letter-spacing:-.02em;text-wrap:balance}
h2{font-size:clamp(1.1rem,2vw,1.35rem);font-weight:600;letter-spacing:-.01em;margin:2.6rem 0 .6rem;
  text-wrap:balance}
h3{font-size:1rem;font-weight:600;margin:1.8rem 0 .4rem}
p{margin:.65rem 0}
.lede{font-size:1.06rem;color:var(--muted);max-width:62ch}
.eyebrow{font-family:var(--mono);font-size:.72rem;letter-spacing:.14em;text-transform:uppercase;
  color:var(--muted);margin:0 0 .9rem}
.meta{font-family:var(--mono);font-size:.74rem;color:var(--muted);display:flex;flex-wrap:wrap;
  gap:.35rem 1.1rem;margin:1.1rem 0 0;padding-top:.9rem;border-top:1px solid var(--line)}
.verdict{margin:2rem 0 0;padding:1rem 1.1rem;border-left:3px solid var(--hot);
  background:var(--surface);border-radius:0 6px 6px 0}
.verdict p{margin:.3rem 0}
.verdict strong{font-weight:600}
figure{margin:1.6rem 0 1.9rem}
figcaption{font-size:.82rem;color:var(--muted);margin-top:.55rem;max-width:72ch}
.chart{display:block;max-width:100%;height:auto;background:var(--surface);border:1px solid var(--line);
  border-radius:6px}
.chart .grid,.chart .gridv{stroke:var(--line);stroke-width:1}
.chart .gridv{stroke-dasharray:2 4}
.chart .ref{stroke:var(--muted);stroke-width:1;stroke-dasharray:3 3}
.chart text{font-family:var(--mono);fill:var(--muted)}
.chart .ytick,.chart .xtick{font-size:10px}
.chart .ytick{text-anchor:end}
.chart .xtick{text-anchor:middle}
.chart .axlab{font-size:10px}
.chart .ln{stroke-width:2;stroke-linejoin:round;stroke-linecap:round}
.chart .c-wpls{stroke:var(--wpls)} .chart .c-sun{stroke:var(--sun)} .chart .c-pol{stroke:var(--pol)}
.chart .band{fill:var(--surface2)}
.chart .bandlab{font-size:9.5px}
.chart .mk{fill:var(--sun)}
.chart .mklab{font-size:10px;fill:var(--ink)}
.chart .bar.b-hot{fill:var(--hot)} .chart .bar.b-cool{fill:var(--wpls)}
.chart .barlab{font-size:11px;fill:var(--ink)}
.chart .barval{font-size:11px;fill:var(--ink);font-weight:500}
.chart .barnote,.chart .reflab{font-size:9.5px}
.legend{display:flex;flex-wrap:wrap;gap:.3rem 1.2rem;font-family:var(--mono);font-size:.74rem;
  color:var(--muted);margin-top:.5rem}
.legend span{display:inline-flex;align-items:center;gap:.4rem}
.swatch{width:14px;height:2px;display:inline-block}
.tablewrap{overflow-x:auto;border:1px solid var(--line);border-radius:6px;background:var(--surface);
  margin:1.1rem 0}
table{border-collapse:collapse;width:100%;font-size:.8rem;font-variant-numeric:tabular-nums}
th,td{text-align:right;padding:.5rem .7rem;border-bottom:1px solid var(--line);white-space:nowrap}
th{font-weight:600;font-size:.72rem;letter-spacing:.03em;color:var(--muted);text-transform:uppercase}
th:first-child,td:first-child{text-align:left;white-space:normal;min-width:11rem}
td{font-family:var(--mono)}
tr:last-child td{border-bottom:none}
.num-neg{color:var(--hot)} .num-pos{color:var(--ok)} .dim{color:var(--muted)}
ul{margin:.6rem 0 .6rem 1.1rem;padding:0} li{margin:.3rem 0}
code{font-family:var(--mono);font-size:.86em;background:var(--surface2);padding:.08em .32em;
  border-radius:3px}
.note{font-size:.84rem;color:var(--muted)}
.grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(208px,1fr));gap:.8rem;margin:1.2rem 0}
.kpi{background:var(--surface);border:1px solid var(--line);border-radius:6px;padding:.8rem .9rem}
.kpi .k{font-family:var(--mono);font-size:.7rem;letter-spacing:.08em;text-transform:uppercase;
  color:var(--muted)}
.kpi .v{font-family:var(--mono);font-size:1.3rem;font-weight:500;margin:.2rem 0 .1rem;
  letter-spacing:-.01em}
.kpi .s{font-size:.78rem;color:var(--muted)}
@media (max-width:540px){th:first-child,td:first-child{min-width:9rem}}
</style>''')
    A('<div class="wrap">')
    A('<p class="eyebrow">SunPLS research &middot; %s</p>'
      % datetime.date.today().strftime("%d %B %Y"))
    A('<h1>Can tracking V4 preserve purchasing power?</h1>')
    A('<p class="lede prose">One reproducible backtest. 1,000 WPLS on %s, when V4 was deployed, '
      'held three ways and measured against the cost of actually using PulseChain. '
      'Every input is read from chain at a pinned block; the deployed oracle was not touched.</p>'
      % d(t0, "%d %B %Y"))

    # KPI strip
    sun_final = (t1["retail"]["sun"]["final_rel"] - 1) * 100
    wpls_final = (t1["retail"]["wpls"]["final_rel"] - 1) * 100
    worst_pct = (t1["retail"]["sun"]["min_rel"] - 1) * 100
    best_pol = max(v["metrics"]["hyp"]["final_rel"] for k, v in t2.items()
                   if k.startswith("reset/"))
    pol_gain = (best_pol - t1["retail"]["sun"]["final_rel"]) * 100
    A('<div class="grid2">')
    A('<div class="kpi"><div class="k">retail basket cost</div><div class="v">%+.1f%%</div>'
      '<div class="s">%.0f &rarr; %.0f WPLS for the same day of activity</div></div>'
      % (100 * (t1["retail"]["cost_final"] / t1["retail"]["cost_entry"] - 1),
         t1["retail"]["cost_entry"], t1["retail"]["cost_final"]))
    A('<div class="kpi"><div class="k">held as WPLS</div><div class="v">%+.1f%%</div>'
      '<div class="s">purchasing power, %s &rarr; %s</div></div>'
      % (wpls_final, d(t0), d(t1ts)))
    cm = res.get("table1b_common", {}).get("1000/retail")
    cm2 = res.get("table1b_common", {}).get("100000/retail")
    A('<div class="kpi"><div class="k">held as SunPLS</div><div class="v">%+.1f%%</div>'
      '<div class="s">net of entry and exit at this size; %+.1f%% at 100,000 WPLS</div></div>'
      % (100 * (cm["sun"]["final_rel"] - 1), 100 * (cm2["sun"]["final_rel"] - 1)))
    A('<div class="kpi"><div class="k">best case for the policy</div><div class="v">%+.2f pp</div>'
      '<div class="s">on the path comparison, under the most favourable assumptions</div></div>'
      % pol_gain)
    A('</div>')

    A('<div class="verdict prose"><p><strong>Verdict: the reference is not yet independent of '
      'who reads it, so the benefit cannot be attributed to the design.</strong></p>'
      '<p>The same deployed contract, fed the same measured history, reports a blockspace level '
      'anywhere between %.2fx and %.2fx depending only on when it was poked. The same proposed '
      'controller, fed the same measured history, adjusts R by anywhere between %+.4f%% and '
      '%+.2f%% depending only on which observation convention is adopted. And the holder benefit '
      'rises monotonically with poke frequency &mdash; %s at the real cadence, %s at hourly '
      '&mdash; which is an operational variable, not an economic one.</p>'
      '<p>Two of those are fixable and now measured. The schedule dependence is '
      '<em>point sampling</em>, not filter denomination: giving the filter the same wall-clock '
      'memory makes the spread worse, not better (%.4f becomes %.4f), while feeding that same '
      'filter a mean over every block in the interval collapses it to %.4f. The projected decline on activation is an initialization artifact '
      'that a 30-day warm-up removes under the scenario tested. What remains unfixable from the data we have is '
      'market transmission: P has moved once in %d days.</p></div>'
      '<p class="note">Partly superseded, 29 Nov 2026: the block-mean input below removes the '
      'schedule dependence but, being a mean, is not robust to the 501x block &mdash; it leaves the '
      'peak obligation on borrowers worse than the deployed filter. A long trailing <em>median</em> '
      'fixes both. See <a href="purchasing-power-limit.html">What bounds purchasing-power '
      'preservation, and what does not</a>, which also sizes the collateral budget that limits any '
      'indexation policy.</p>'
      % (min(c["ema_x"] for c in gas["cadences"].values()), gas["chain_smoothed_now_x"],
         min(b["final_bias_pct"] for b in brackets), max(b["final_bias_pct"] for b in brackets),
         pct(100 * (t3["actual"]["bias_keeper"] - 1), 2),
         pct(100 * (t3["hourly"]["bias_keeper"] - 1), 2),
         smooth["spread_accepted_per_call"], smooth["spread_accepted_time_ema"],
         smooth["spread_accepted_block_mean"], (t1ts - t0) // 86400))

    # ── 1. the comparison ────────────────────────────────────────────────────
    A('<h2>1. What the original position could buy</h2>')
    A('<figure>')
    A(c1)
    A('<div class="legend">'
      '<span><i class="swatch" style="background:var(--wpls);height:5px;opacity:.5"></i>hold WPLS</span>'
      '<span><i class="swatch" style="background:var(--sun)"></i>hold actual SunPLS</span>'
      '<span><i class="swatch" style="background:var(--pol)"></i>hold SunPLS under the proposed '
      'controller (hourly oracle, daily decisions, keeper-fresh health, P tracks R immediately)'
      '</span></div>')
    A('<figcaption>Purchasing power against the retail basket: 100 PLS transfers, 20 token '
      'transfers, 5 swaps of 10,000 WPLS and 2 vault interactions, priced at each sample from '
      'the measured basefee and the measured pool reserves. Log scale. Each line is indexed to '
      'its own entry, so the lines compare paths, not entry costs. The WPLS line is drawn '
      'wide because the SunPLS line sits on top of it almost exactly. The shaded band is the '
      '%d-day stretch with no oracle observation at all.</figcaption>' % (gap_len // 86400))
    A('</figure>')
    A('<div class="prose">')
    A('<p>Holding WPLS lost <strong>%s</strong> of retail purchasing power over the period and '
      'holding actual SunPLS lost <strong>%s</strong> &mdash; the two paths are nearly '
      'indistinguishable, because SunPLS has barely traded (the pair\'s last swap was %d days '
      'before this run) and because the basket is dominated by gas, which both holders pay '
      'identically.</p>'
      % (pct(wpls_final, 1), pct(sun_final, 1), sun_idle_days))
    A('<p>The worst point is not a monetary event. On %s the day\'s <em>median</em> basefee ran '
      '%.1fx V4\'s baseline (its mean ran %.0fx, its peak %.0fx), and a retail day of activity '
      'cost %.0f times what it cost at entry. No controller moving at 0.25%%/day can '
      'answer a shock like that; by the time indexation has moved 1%%, the shock is four days '
      'gone. <strong>V4 was not poked once during that event</strong> &mdash; it falls inside '
      'the %d-day observation gap.</p>'
      % (d(worst[0], "%d %B"), worst_gas["median"], worst_gas["mean"],
         worst_gas["max"], worst_row["cost"] / cs[0]["cost"], gap_len // 86400))
    A('</div>')

    A('<h3>How much of the original 1,000 WPLS survived</h3>')
    A('<div class="prose"><p>One denominator for all three positions &mdash; the basket the '
      '1,000 WPLS could buy on day one &mdash; with entry and exit costs charged to whoever '
      'pays them. This is the question as asked: not "did each strategy preserve what it had '
      'after it was established", but "how much of the original purchasing power is left". '
      'The chart above normalises each line to its own entry instead, which compares the '
      '<em>paths</em>; both are shown because they answer different things and the gap between '
      'them is exactly the cost of getting in and out.</p></div>')
    tb = res.get("table1b_common", {})
    if tb:
        A('<div class="tablewrap"><table><thead><tr><th>position</th><th>basket</th>'
          '<th>held as WPLS</th><th>held as SunPLS</th>'
          '<th>of which, paid at entry</th></tr></thead><tbody>')
        for size in (1000, 100000):
            for p in ("retail", "treasury", "whale"):
                c = tb.get("%d/%s" % (size, p))
                if not c:
                    continue
                A('<tr><td>%s WPLS</td><td>%s</td><td class="num-neg">%s</td>'
                  '<td class="num-neg">%s</td><td class="dim">%s</td></tr>'
                  % ("{:,}".format(size), p, pct((c["wpls"]["final_rel"] - 1) * 100),
                     pct((c["sun"]["final_rel"] - 1) * 100),
                     pct((c["sun"]["entry_rel"] - 1) * 100)))
        A('</tbody></table></div>')
        r1 = tb["1000/retail"]
        r2 = tb["100000/retail"]
        A('<div class="prose"><p>At the 1,000 WPLS size the SunPLS holder ends %s against the '
          'WPLS holder\'s %s, and almost the whole %.1f-point gap is round-trip friction: %s '
          'is already gone at entry, and the exit swap costs about as much again. At 1,000 WPLS '
          '&mdash; roughly one US cent at the PLS price in this period &mdash; a 150,000-gas '
          'swap is a sixth of the position. At 100,000 WPLS the same comparison is %s against '
          '%s, a gap of %.1f points. <strong>Neither gap is monetary policy</strong>; it is the '
          'cost of being in the asset at all, and it is the right thing to hold next to the '
          'policy effect below.</p></div>'
          % (pct((r1["sun"]["final_rel"] - 1) * 100, 1),
             pct((r1["wpls"]["final_rel"] - 1) * 100, 1),
             100 * (r1["wpls"]["final_rel"] - r1["sun"]["final_rel"]),
             pct((r1["sun"]["entry_rel"] - 1) * 100, 1),
             pct((r2["sun"]["final_rel"] - 1) * 100, 1),
             pct((r2["wpls"]["final_rel"] - 1) * 100, 1),
             100 * (r2["wpls"]["final_rel"] - r2["sun"]["final_rel"])))

    A('<h3>Three baskets, because the answer depends on who is asking</h3>')
    A('<div class="tablewrap"><table><thead><tr><th>basket</th><th>cost at entry</th>'
      '<th>cost at end</th><th>gas share</th><th>WPLS final</th><th>WPLS worst</th>'
      '<th>SunPLS final</th><th>SunPLS worst</th></tr></thead><tbody>')
    gshare = {"retail": chart[0]["gas_share"]}
    for p in ("retail", "treasury", "whale"):
        v = t1[p]
        A('<tr><td>%s</td><td>%.0f</td><td>%.0f</td><td class="dim">%s</td>'
          '<td class="%s">%s</td><td class="num-neg">%s</td>'
          '<td class="%s">%s</td><td class="num-neg">%s</td></tr>'
          % (p, v["cost_entry"], v["cost_final"],
             "%.0f%%" % (100 * gshare["retail"]) if p == "retail" else
             ("%.0f%%" % (100 * 0.118) if p == "treasury" else "%.1f%%" % (100 * 0.004)),
             "num-neg" if v["wpls"]["final_rel"] < 1 else "num-pos",
             pct((v["wpls"]["final_rel"] - 1) * 100, 1),
             pct((v["wpls"]["min_rel"] - 1) * 100, 1),
             "num-neg" if v["sun"]["final_rel"] < 1 else "num-pos",
             pct((v["sun"]["final_rel"] - 1) * 100, 1),
             pct((v["sun"]["min_rel"] - 1) * 100, 1)))
    A('</tbody></table></div>')
    A('<p class="note prose">All figures in WPLS. A retail day of activity is 93% gas, a '
      'treasury day 12%, a whale day under 1% &mdash; so the same chain-cost history reads as a '
      'gas story, a mixed story or a liquidity story depending on position size. V4 weights '
      'blockspace at 20% and the two liquidity legs at 80%, which matches none of them.</p>')

    A('<h3>V4\'s own scorecard, next to the measured baskets</h3>')
    idx_final = res["index_series"][-1]["accepted"]
    A('<div class="tablewrap"><table><thead><tr><th>what it says the cost of functioning did'
      '</th><th>change over the period</th></tr></thead><tbody>')
    A('<tr><td>V4 accepted index, as actually poked</td><td class="num-neg">%s</td></tr>'
      % pct(100 * (idx_final - 1), 2))
    for cad in ("hourly", "6h", "daily", "2day"):
        if cad in t3:
            A('<tr><td class="dim">V4 accepted index, replayed %s</td>'
              '<td class="dim">%s</td></tr>'
              % ({"hourly": "hourly", "6h": "every 6 hours", "daily": "daily",
                  "2day": "every 2 days"}[cad],
                 pct(100 * (t3[cad]["accepted_final"] - 1), 2)))
    for p in ("retail", "treasury", "whale"):
        A('<tr><td>measured %s basket</td><td class="num-neg">%s</td></tr>'
          % (p, pct(100 * (t1[p]["cost_final"] / t1[p]["cost_entry"] - 1), 2)))
    A('</tbody></table></div>')
    A('<p class="note prose">This is the test that matters for the north-star question, and it '
      'does not pass. V4 reports %s; the measured cost of a day of chain activity moved %s for '
      'retail, %s for a treasury and %s for a whale. The index level happens to sit near the '
      'retail figure, but not for a reason worth trusting: it gets there with 20%% weight on gas '
      'against retail\'s real 93%% gas exposure, and only because the gas leg was sampled at '
      'moments that read far above the period median. Replayed on any fixed cadence the same '
      'contract reports %s to %s instead.</p>'
      % (pct(100 * (idx_final - 1), 1),
         pct(100 * (t1["retail"]["cost_final"] / t1["retail"]["cost_entry"] - 1), 1),
         pct(100 * (t1["treasury"]["cost_final"] / t1["treasury"]["cost_entry"] - 1), 1),
         pct(100 * (t1["whale"]["cost_final"] / t1["whale"]["cost_entry"] - 1), 1),
         pct(100 * (min(t3[c]["accepted_final"] for c in ("hourly", "6h", "daily", "2day")) - 1), 1),
         pct(100 * (max(t3[c]["accepted_final"] for c in ("hourly", "6h", "daily", "2day")) - 1), 1)))

    A('<h3>Entry friction, for scale</h3>')
    A('<div class="tablewrap"><table><thead><tr><th>position</th><th>gas to swap in</th>'
      '<th>total entry drag</th></tr></thead><tbody>')
    for k in sorted(t1b, key=lambda x: int(x)):
        v = t1b[k]
        A('<tr><td>%s WPLS</td><td>%.1f WPLS</td><td class="num-neg">%.2f%%</td></tr>'
          % ("{:,}".format(int(k)), v["entry_gas_wpls"], v["entry_drag_pct"]))
    A('</tbody></table></div>')
    A('<p class="note prose">Buying SunPLS costs at least ~1% at any size: gas dominates small '
      'positions, SunPLS/WPLS pool impact dominates large ones. Worth holding next to the policy '
      'effect measured below, which is of the same order as one round trip at the wrong '
      'size.</p>')

    # ── 2. the confirmation mismatch ─────────────────────────────────────────
    A('<h2>2. The confirmation mismatch, resolved</h2>')
    A('<div class="prose">')
    A('<p>The dashboard reported a <code>+0.1854%</code> adjustment; the event replay reported '
      'zero. The transmission function was never in dispute &mdash; both used the same '
      'target-seeking rule. The disagreement was entirely in <em>what counts as an '
      'observation</em>.</p>')
    A('<ul><li><strong>Stream A, the chain\'s own updates.</strong> One row per real '
      '<code>update()</code> transaction, with the <code>healthBps</code> the contract emitted: '
      '%d rows, %d of them at health 100%%, longest consecutive run <strong>%d</strong>. The gate '
      'needs 3. It never confirms, so the adjustment is exactly zero.</li>'
      '<li><strong>Stream B, the dashboard\'s logging rule.</strong> The page appends a row '
      'whenever <em>either</em> oracle\'s timestamp changes and fills health from a live read at '
      'refresh time. Rebuilt from chain: %d rows, %d at health 100%%, longest run %d, and the '
      'replay produces %+.4f%% in %d steps &mdash; of which one step on %s is '
      '<strong>%+.4f%%</strong>, essentially the whole result.</li></ul>'
      % (recon["A_chain_updates"]["rows"], recon["A_chain_updates"]["rows_health_100pct"],
         recon["A_chain_updates"]["longest_health_100pct_run"],
         recon["B_dashboard_log"]["rows"], recon["B_dashboard_log"]["rows_health_100pct"],
         recon["B_dashboard_log"]["longest_health_100pct_run"],
         recon["B_dashboard_log"]["v4_final_bias_pct"],
         recon["B_dashboard_log"]["v4_steps"],
         d(recon["B_dashboard_log"]["step_detail"][-1]["ts"], "%d %B"),
         recon["B_dashboard_log"]["step_detail"][-1]["step_pct"]))
    A('<p>Worth being precise about what the gate was actually gating. '
      '<code>_currentHealthBps()</code> has five terms: price-oracle freshness, system CR, bad '
      'debt, stability-pool coverage and index staleness. With one vault at 154.5%% CR, zero bad '
      'debt and a pool covering debt %s times over, the only two terms that have ever fired on '
      'this protocol are the two liveness terms. <strong>The health gate blocking every '
      'confirmation was not reporting a solvency condition &mdash; it was reporting that nobody '
      'had poked anything recently.</strong></p>'
      % "{:,}".format(int(round(coverage_x))))
    A('<p>That step is the one the log already documented as a +0.1077-point jump on 25 August, '
      'reproduced here from chain to four decimal places. It happened because that session '
      'landed an unusually dense burst of updates inside one still-fresh price-oracle window, '
      'which is the only reason a 3-in-a-row streak was ever reached.</p>')
    A('<p>The remaining difference between the rebuilt <code>%+.4f%%</code> and the dashboard\'s '
      '<code>+0.1854%%</code> could not be recovered from chain, because two of the three inputs '
      'to the dashboard figure &mdash; the wall-clock time each row was written and the health '
      'value read at refresh &mdash; existed only in that browser\'s <code>localStorage</code> '
      'and were never written to chain. A third, the anchor, is taken from the first row in the '
      'log, which predates V4 and belongs to the v3 oracle\'s baseline.</p>'
      % recon["B_dashboard_log"]["v4_final_bias_pct"])
    A('<p><strong>Resolved 29 November 2026.</strong> The log was exported before it was lost '
      '&mdash; %d rows spanning %s, now committed as <code>backtest/data/obs_log_export.json</code> '
      '&mdash; and <code>reconcile_obslog.py</code> reproduces <code>+0.1854%%</code> from it '
      'exactly. Doing so confirms the anchor was the cause: fed the stream the way the dashboard '
      'fed it, with no <code>oracleAddress</code> filter, the controller anchors on a pre-V4 row '
      'at <code>%.4f</code> and reports <code>%+.4f%%</code> in %d steps. Filtered to V4 rows only '
      '&mdash; which is what the dashboard now does &mdash; the same stream anchors at '
      '<code>%.4f</code> and gives <code>%+.4f%%</code> in %d steps. So the published figure was '
      'inflated about %.1fx by the anchor bug, and <code>%+.4f%%</code> is the honest adjustment '
      'for the dashboard\'s own observation stream. The health gate was never the binding '
      'constraint on this stream: its longest run of 100%%-health observations is %d, against the '
      '3 the gate requires.</p>'
      % (obslog["rows_total"], "10 Jul &ndash; 29 Nov 2026",
         obslog["variants"]["unfiltered"]["anchor_functional_accepted"],
         obslog["variants"]["unfiltered"]["final_bias_pct"],
         obslog["variants"]["unfiltered"]["steps"],
         obslog["variants"]["v4_only"]["anchor_functional_accepted"],
         obslog["variants"]["v4_only"]["final_bias_pct"],
         obslog["variants"]["v4_only"]["steps"],
         obslog["variants"]["unfiltered"]["final_bias_pct"]
         / obslog["variants"]["v4_only"]["final_bias_pct"],
         obslog["variants"]["v4_only"]["final_bias_pct"],
         obslog["health"]["longest_consecutive_100pct_run"]))
    A('</div>')

    A('<h3>The specified rule</h3>')
    A('<div class="prose"><p>To make the question answerable at all, the controller needs a '
      'policy clock rather than an observation feed:</p>'
      '<ul>'
      '<li><strong>Decision epoch.</strong> Policy is evaluated at fixed wall-clock boundaries '
      '(24h by default) and at no other time.</li>'
      '<li><strong>Health is read at the decision instant only.</strong> A 50% reading produced '
      'by some unrelated poke between decisions cannot reset anything.</li>'
      '<li><strong>Freshness is a skip, not a reset.</strong> If the index is older than the '
      'oracle\'s own 2-hour bound the epoch is skipped: no step. What a skipped epoch does '
      'to a pending confirmation streak is a separate choice, and all three options are '
      'measured below.</li>'
      '<li><strong>A confirmation is an epoch</strong>, not an update. Three confirmations always '
      'means three days, and cannot be manufactured by poking an oracle three times in five '
      'minutes.</li></ul></div>')
    A('<figure>')
    A(c3)
    A('<figcaption>Same transmission function, same measured history, eight conventions. The '
      'policy variable spans %.1f percentage points &mdash; and the two rows that assume a live '
      'keeper (health always fresh) account for almost all of it.</figcaption>'
      % (max(b["final_bias_pct"] for b in brackets) - min(b["final_bias_pct"] for b in brackets)))
    A('</figure>')
    cl = [b for b in brackets if "24h epochs, measured" in b["rule"]][0]
    stale = int(cl["detail"].split(",")[1].strip().split()[0])
    epochs = int(cl["detail"].split()[0])
    A('<div class="prose"><p>Under the specified rule the honest answer for this history is '
      '<strong>zero</strong>: at 24-hour epochs the index was older than two hours at '
      '<strong>%d of %d</strong> decision points, so there was nothing fresh enough to act on. '
      'Not "a small adjustment" &mdash; none, because the oracle was not being kept alive.</p>'
      '</div>' % (stale, epochs))

    A('<h3>Does a pending confirmation survive an outage?</h3>')
    A('<div class="prose"><p>Holding a streak across stale epochs is the permissive choice: it '
      'lets confirmations separated by an outage add up. Requiring consecutive fresh epochs is '
      'the strict one. Both are defensible, so both were run &mdash; and the choice is worth '
      '%.2f percentage points on this history.</p></div>'
      % max(abs(r["final_bias_pct"]) for r in expiry))
    A('<div class="tablewrap"><table><thead><tr><th>what a stale epoch does to a pending streak'
      '</th><th>health as measured</th><th>health assumed fresh</th></tr></thead><tbody>')
    seen = []
    for pol, lab in (("hold", "held across any number of stale epochs"),
                     ("expire", "expires after 3 stale epochs"),
                     ("reset", "cleared &mdash; confirmations must be consecutive fresh epochs")):
        m = dict((r["regime"], r) for r in expiry if r["policy"] == pol)
        A('<tr><td>%s</td><td>%s <span class="dim">(%d steps)</span></td>'
          '<td>%s <span class="dim">(%d steps)</span></td></tr>'
          % (lab, pct(m["measured"]["final_bias_pct"], 4), m["measured"]["steps"],
             pct(m["keeper"]["final_bias_pct"], 4), m["keeper"]["steps"]))
    A('</tbody></table></div>')
    A('<p class="note prose">The ordering is not intuitive: expiring the streak produces a '
      '<em>larger</em> adjustment than holding it, because resetting pushes the confirmed step '
      'later, when the remaining gap is wider and the per-step cap binds. Under the strict rule '
      'nothing happens at all. Until this is decided in the spec, the controller\'s output is '
      'not defined &mdash; and the strict rule is the one that cannot be gamed by an outage, so '
      'it is the sensible default.</p>')

    # ── 3. cadence ───────────────────────────────────────────────────────────
    A('<h2>3. The index mostly measures its own poke schedule</h2>')
    A('<figure>')
    A(c2)
    A('<figcaption>V4\'s blockspace component (20%% of the index) replayed over the same '
      '%s measured blocks, changing only the sampling schedule. The EMA\'s alpha is 10%% '
      '<em>per update call</em>, so the smoothing constant is denominated in pokes while gas '
      'moves in wall-clock time. Replaying at the real poke times reproduces the live '
      'contract\'s <code>smoothedGasPrice</code> exactly, which is how this chart is '
      'validated.</figcaption>' % "{:,}".format(bman["count"]))
    A('</figure>')
    A('<div class="prose"><p>The live contract currently reads blockspace at '
      '<strong>%.2fx</strong> baseline. The per-block median over the whole period is '
      '<strong>%.2fx</strong>; the mean is %.2fx and single blocks reach %.0fx. Every fixed '
      'cadence lands between %.2fx and %.2fx. In index terms the gas leg contributes %.2f as '
      'actually sampled versus %.2f at the true median &mdash; a %.0f-point difference in an '
      'index that has moved %.0f points in total.</p>'
      '<p>Frequency is not even the whole of it. The two weekly sweeps on this page differ only '
      'in <em>phase and a 3%% difference in stride</em> &mdash; which blocks the schedule happens '
      'to land on &mdash; and the deployed filter reads %.2fx in one and %.2fx in the other, a '
      'factor of %.0f. Two keepers on the same weekly schedule, started hours apart, would not '
      'agree about what blockspace cost.</p></div>'
      % (gas["chain_smoothed_now_x"], gas["period_median_x"], gas["period_mean_x"],
         gas["period_max_x"],
         min(c["ema_x"] for c in gas["cadences"].values()),
         max(c["ema_x"] for c in gas["cadences"].values()),
         gas["index_contribution"]["chain_smoothed"],
         gas["index_contribution"]["true_period_median"],
         100 * (gas["index_contribution"]["chain_smoothed"]
                - gas["index_contribution"]["true_period_median"]),
         100 * (res["index_series"][-1]["accepted"] - 1),
         gas["cadences"]["weekly"]["ema_x"],
         smooth["per_call"]["weekly"]["blockspace"],
         smooth["per_call"]["weekly"]["blockspace"] / gas["cadences"]["weekly"]["ema_x"]))
    A('<div class="tablewrap"><table><thead><tr><th>oracle cadence</th><th>updates</th>'
      '<th>accepted index</th><th>raw index</th><th>updates capped</th>'
      '<th>R drift, consecutive-fresh rule</th>'
      '<th>R drift, streak-held rule</th></tr></thead><tbody>')
    order = ["actual", "2day", "daily", "6h", "hourly"]
    names = {"actual": "as actually poked", "2day": "every 2 days", "daily": "daily",
             "6h": "every 6 hours", "hourly": "hourly"}
    for cad in order:
        v = t3.get(cad)
        if not v:
            continue
        A('<tr><td>%s</td><td>%d</td><td>%.4fx</td><td>%.4fx</td><td class="dim">%.0f%%</td>'
          '<td>%s</td><td>%s</td></tr>'
          % (names[cad], v["updates"], v["accepted_final"], v["raw_final"],
             100 * v["capped_share"], pct((v["bias_keeper"] - 1) * 100, 3),
             pct((v["bias_keeper_hold"] - 1) * 100, 3)))
    A('</tbody></table></div>')
    A('<p class="note prose">Both drift columns assume a keeper keeping health fresh; with '
      'health as it actually was, every cadence here gives exactly zero. The 1%-per-update cap '
      'compounds the problem: it is also denominated '
      'in updates, so a cadence with more pokes is allowed to travel further. Cadence choice '
      'moves the accepted index by more than the underlying chain conditions did.</p>')

    A('<h3>Sampling or smoothing? They separate cleanly</h3>')
    A('<div class="prose"><p>Changing the poke schedule while holding "10%% per call" fixed '
      'changes two things at once: which moments the filter sees, and how long it remembers. '
      'Three filters over the same cadences separate them. The time filter is parameterised by '
      '<em>half-life</em>, <code>alpha = 1 - 2^(-dt/H)</code>, with <code>H = %.2f days</code> '
      '&mdash; the half-life the deployed per-call filter actually has at the real mean poke '
      'interval of %.1f hours, computed from the event log. The third filter keeps that same '
      'memory but feeds it the <em>mean basefee across every block in the interval</em> instead '
      'of the basefee of the poke block.</p>'
      '<p class="note">Two definitions worth being exact about, because an earlier draft of '
      'this page was not. Writing the filter as <code>1 - exp(-dt/tau)</code> makes '
      '<code>tau</code> a time <em>constant</em>; its half-life is <code>tau ln2</code>, so the '
      'tau = 10 days used before was a 6.93-day half-life, not a matched one. And the third '
      'filter\'s input is a <em>block</em>-weighted mean, not strictly time-weighted: over the '
      '%s hourly intervals here block time averages 10.37s with a standard deviation of 1.9%% '
      'of the mean, so the two differ by about that much.</p></div>'
      % (smooth["matched_half_life_days"], smooth["mean_actual_gap_hours"],
         "{:,}".format(smooth["grid_rows"] - 1)))
    A('<div class="tablewrap"><table><thead><tr><th>cadence</th><th>updates</th>'
      '<th>deployed: 10%/call</th><th>time filter, matched half-life</th>'
      '<th>same filter, block-mean input</th></tr></thead><tbody>')
    for lab in ("hourly", "every 6h", "every 12h", "daily", "every 2 days", "weekly"):
        pc = smooth["per_call"][lab]
        te = smooth["time_ema"][lab]["hl_matched"]
        im = smooth["block_mean"][lab]
        A('<tr><td>%s</td><td class="dim">%d</td><td>%.4fx <span class="dim">(gas %.2fx)</span>'
          '</td><td>%.4fx <span class="dim">(gas %.2fx)</span></td>'
          '<td>%.4fx <span class="dim">(gas %.2fx)</span></td></tr>'
          % (lab, pc["updates"], pc["accepted"], pc["blockspace"],
             te["accepted"], te["blockspace"], im["accepted"], im["blockspace"]))
    A('<tr><td><strong>spread across cadences</strong></td><td class="dim">&mdash;</td>'
      '<td class="num-neg"><strong>%.4f</strong></td><td class="num-neg"><strong>%.4f</strong>'
      '</td><td class="num-pos"><strong>%.4f</strong></td></tr>'
      % (smooth["spread_accepted_per_call"], smooth["spread_accepted_time_ema"],
         smooth["spread_accepted_block_mean"]))
    A('</tbody></table></div>')
    A('<div class="prose"><p>The answer is the opposite of what the filter-denomination '
      'argument predicts. <strong>Giving the filter the same wall-clock memory makes the spread '
      'worse</strong>, not better: %.4f against the deployed filter\'s %.4f on the accepted '
      'index (the blockspace leg improves, %.2f to %.2f, but the index does not). A longer '
      'memory fed by sparse point samples holds each sampled spike for longer. '
      '<strong>Feeding the same filter a block mean instead of a point sample collapses the '
      'spread to %.4f</strong> &mdash; every cadence from hourly to weekly then agrees that '
      'blockspace over this period ran about %.2fx and the index about %.3fx.</p>'
      '<p>So the schedule dependence is not mainly a smoothing-denomination problem; it is a '
      'point-sampling problem, against an input whose single blocks reach %.0fx the V4 baseline. '
      'That has a direct design consequence: time-denominating alpha is worth doing, but it does '
      'not make the reference schedule-independent on its own. Either the keeper has to sample '
      'densely enough that a point sample is an unbiased draw (hourly is close: %.4fx against '
      'the block-mean %.4fx), or the oracle has to consume an interval average rather than '
      '<code>block.basefee</code> at the poke block &mdash; and that is a new contract, not a '
      'parameter change.</p></div>'
      % (smooth["spread_accepted_time_ema"], smooth["spread_accepted_per_call"],
         smooth["spread_gas_per_call"], smooth["spread_gas_time_ema"],
         smooth["spread_accepted_block_mean"],
         smooth["block_mean"]["daily"]["blockspace"],
         smooth["block_mean"]["daily"]["accepted"],
         gas["period_max_x"],
         smooth["per_call"]["hourly"]["accepted"],
         smooth["block_mean"]["hourly"]["accepted"]))

    # ── 4. policy effect ────────────────────────────────────────────────────
    A('<h2>4. What the policy would have done for a holder</h2>')
    A('<div class="tablewrap"><table><thead><tr><th>health regime / P tracks R</th>'
      '<th>R drift</th><th>steps</th><th>epochs skipped</th><th>PP final</th>'
      '<th>PP worst</th><th>vs. actual SunPLS</th></tr></thead><tbody>')
    base_final = t1["retail"]["sun"]["final_rel"]
    A('<p class="note prose">Rows use the recommended stale-epoch rule '
      '(confirmations must be consecutive fresh epochs). At an hourly oracle with daily '
      'decisions no epoch is ever stale, so the permissive rule gives identical numbers here; '
      'the two rules diverge at realistic cadences, which the table above shows.</p>')
    for key in ("reset/measured/immediate", "reset/measured/lagged",
                "reset/measured/weak", "reset/measured/none",
                "reset/keeper/immediate", "reset/keeper/lagged",
                "reset/keeper/weak", "reset/keeper/none"):
        v = t2[key]
        gainp = (v["metrics"]["hyp"]["final_rel"] - base_final) * 100
        A('<tr><td>%s</td><td>%s</td><td>%d</td><td class="dim">%d</td><td class="%s">%s</td>'
          '<td class="num-neg">%s</td><td class="%s">%+.2f pp</td></tr>'
          % (key.replace("reset/", "").replace("/", " &middot; "),
             pct((v["controller"]["final_bias"] - 1) * 100, 3),
             v["controller"]["steps"],
             v["controller"]["skipped_stale"] + v["controller"]["skipped_health"],
             "num-neg" if v["metrics"]["hyp"]["final_rel"] < 1 else "num-pos",
             pct((v["metrics"]["hyp"]["final_rel"] - 1) * 100, 2),
             pct((v["metrics"]["hyp"]["min_rel"] - 1) * 100, 1),
             "num-pos" if gainp > 0 else "num-neg", gainp))
    A('</tbody></table></div>')
    p_first, p_last = chart[0]["p_market"], chart[-1]["p_market"]
    r_first, r_last = chart[0]["R"], chart[-1]["R"]
    pmoves = sum(1 for i in range(1, len(chart))
                 if abs(chart[i]["p_market"] - chart[i - 1]["p_market"]) > 1e-12)
    A('<div class="prose"><p><strong>The market-response half of this question cannot be '
      'answered from live data, and that limit is worth stating before the table above is '
      'read.</strong> Over the whole period the SunPLS/WPLS market price moved '
      '<strong>once</strong>: %+.3f%% in %d days (%.6f &rarr; %.6f WPLS), on a pair whose last '
      'swap was %d days before this run. R moved %+.4f%%. There is no episode in which P was '
      'observed responding to R, so "immediate", "delayed" and "weak" tracking are stated '
      'assumptions, not fitted models &mdash; the spread between those rows measures how much '
      'the answer depends on an assumption nobody has been able to test yet.</p></div>'
      % (100 * (p_last / p_first - 1), (t1ts - t0) // 86400, p_first, p_last, sun_idle_days,
         100 * (r_last / r_first - 1)))
    A('<div class="prose"><p>With health as it actually was, the controller never acts and the '
      'holder\'s outcome is identical to holding actual SunPLS. With a keeper assumed, the best '
      'case &mdash; R drifts up and the market price follows immediately and fully &mdash; is '
      'worth <strong>%+.2f pp</strong> over four and a half months, against a basket that moved '
      '%+.0f%% and a worst point of %+.0f%%. The policy is a second-order term in this '
      'history.</p></div>'
      % (pol_gain, 100 * (t1["retail"]["cost_final"] / t1["retail"]["cost_entry"] - 1), worst_pct))
    A('<p class="note prose">And that best case is itself cadence-scaled, not economics-scaled: '
      'the same controller on the same history drifts %s at the real poke cadence, %s daily, %s '
      'every 6 hours and %s hourly (table above). A benefit that grows with how often a keeper '
      'runs is not evidence that the reference is tracking anything.</p>'
      % tuple(pct(100 * (t3[c]["bias_keeper"] - 1), 2)
              for c in ("actual", "daily", "6h", "hourly")))
    A('<p class="note prose">Consecutive-fresh confirmations stop a streak being assembled '
      'across an outage. They do not make <em>selective</em> poking harmless: a keeper that '
      'chooses when to call <code>update()</code> still chooses which moments the index sees, '
      'and withholding a poke is as much a choice as making one. Schedule-independence of the '
      'input is the thing that would neutralise that, and this history does not have it.</p>')

    # ── 5. stress ────────────────────────────────────────────────────────────
    A('<h2>5. Borrower stress and extraction, in the same table</h2>')
    A('<div class="prose"><p>A forward simulation from live state closes the loop that earlier '
      'models left open: gas and liquidity shocks drive the index, the index drives R, R drives '
      'P through a stated tracking model, P compresses vault CR, and CR feeds the health gate '
      'back into the controller. Baseline gas is the median of the last 24h of blocks, not one '
      'block. 180 days, 6-hourly pokes and daily decisions unless stated.</p></div>')
    A('<div class="tablewrap"><table><thead><tr><th>scenario</th><th>R drift</th>'
      '<th>holder PP, SunPLS</th><th>worst</th><th>min system CR</th>'
      '<th>max redeemable debt</th><th>prize if already holding</th>'
      '<th>best net for a buyer</th></tr></thead><tbody>')
    for lab, r in srows:
        A('<tr><td>%s</td><td>%s</td><td class="%s">%s</td><td class="num-neg">%s</td>'
          '<td>%.1f%%</td><td class="%s">%.1f%%</td><td class="%s">%s</td>'
          '<td class="%s">%s</td></tr>'
          % (lab.split(" ", 1)[1].capitalize(),
             pct((r["final_bias"] - 1) * 100, 2),
             "num-pos" if r["holder_sun"]["final"] > 1 else "num-neg",
             pct((r["holder_sun"]["final"] - 1) * 100, 2),
             pct((r["holder_sun"]["min"] - 1) * 100, 1),
             100 * r["min_cr_sys"],
             "num-neg" if r["max_eligible_frac"] > 0 else "dim",
             100 * r["max_eligible_frac"],
             "num-neg" if r["max_extract_wpls"] > 0 else "dim",
             ("%s WPLS" % "{:,.0f}".format(r["max_extract_wpls"]))
             if r["max_extract_wpls"] > 0 else "none",
             "num-neg" if r["max_extract_net_wpls"] > 0 else "dim",
             ("%s WPLS" % "{:,.0f}".format(r["max_extract_net_wpls"]))
             if r["max_extract_net_wpls"] > 0 else "none"))
    A('</tbody></table></div>')
    A('<div class="prose">')
    def byl(prefix):
        for x in stress:
            if x["label"].startswith(prefix):
                return x["result"]
        return None
    s9, s11 = byl("S9"), byl("S11")
    A(('<p>Three results worth separating:</p>'
       '<ul>'
       '<li><strong>Perfect tracking is safe and pointless; partial tracking is where the risk '
       'lives.</strong> When P follows R immediately, vault CR compresses, the 150%% health '
       'floor fires, and R\'s drift self-arrests &mdash; at +3.0%% with today\'s single vault, '
       'which independently reproduces the +3.04%% headroom the analytic model found. Nothing is '
       'extractable, because redemption pays R and costs P, and P moved with R. Under '
       '<em>delayed</em> or <em>weak</em> tracking both conditions hold at once: eligible debt '
       'appears because P rose, and a prize appears because P did not rise as far as R. Those '
       'are the rows with a non-zero last column.</li>'
       '<li><strong>Dispersion, not collateralisation, is the exposure.</strong> The wide book '
       '(132&ndash;300%%) puts %.1f%% of debt into redemption range while system CR still reads '
       'above the health floor; the homogeneous book at the same system CR exposes '
       'nothing.</li>'
       '<li><strong>Keeper cadence changes the answer by half.</strong> The same shock with '
       '2-day pokes instead of 6-hourly produces %s of R drift instead of %s. Cadence is not an '
       'operational detail here; it is a policy parameter.</li>'
       '<li><strong>Capacity is not profit, and the two columns are two different '
       'attackers.</strong> "Prize if already holding" is eligible debt times (R - P): no '
       'acquisition cost applies to someone who already owns the token. "Best net for a buyer" '
       'solves for the most profitable quantity to buy and redeem rather than assuming the '
       'whole eligible pool &mdash; the per-unit prize is flat while the marginal cost of '
       'buying rises, so the optimum is often well short of the full size (in the '
       'delayed-tracking row it nets %s against a %s prize). Neither figure bounds every '
       'strategy: borrowing the token, redeeming in tranches as P recovers, competition from '
       'other redeemers and liquidators, and the cost of moving the index to open the gap are '
       'all unmodelled, and they cut in both directions.</li>'
       '</ul>')
      % (100 * s9["max_eligible_frac"], pct((s11["final_bias"] - 1) * 100, 2),
         pct((s9["final_bias"] - 1) * 100, 2),
         "{:,.0f} WPLS".format(byl("S12")["max_extract_net_wpls"]),
         "{:,.0f} WPLS".format(byl("S12")["max_extract_wpls"])))
    A('</div>')

    # ── 6. initialization ────────────────────────────────────────────────────
    def byl2(prefix):
        for x in stress:
            if x["label"].startswith(prefix):
                return x["result"]
        return None
    w0, w1, w2, w3, w4 = (byl2("W0"), byl2("W1"), byl2("W2"), byl2("W3"), byl2("W4"))
    A('<h2>6. Initialization: the one number most likely to be misread</h2>')
    A('<div class="prose"><p>V4\'s smoothed gas sits at %.2fx baseline while the last 24 hours '
      'of blocks ran at a median of about %.2fx &mdash; the filter is holding blockspace stress '
      'the chain no longer has, and it releases it per poke rather than per day. A controller '
      'switched on against that inherited state spends its first months chasing a target set by '
      'a stale reading.</p>'
      '<p><strong>Three qualifications before the next number is quoted.</strong> V4 is not '
      'connected to the live controller, so restarting the research keeper cannot move live R at '
      'all. The figure below is a conditional forward simulation, not a forecast: it assumes a '
      'controller consuming V4, a particular anchor, and that the market price follows R. And it '
      'is a property of <em>how the controller is initialized</em>, not of the design &mdash; '
      'which is exactly why it is worth measuring.</p></div>'
      % (gas["chain_smoothed_now_x"], now_gas_med))
    A('<div class="tablewrap"><table><thead><tr><th>activation procedure</th><th>R drift, '
      '180 days</th><th>holder purchasing power</th></tr></thead><tbody>')
    for lab, r in (("Activate on inherited oracle state (anchor = today\'s accepted index)", w0),
                   ("Keeper runs 14 days with policy disabled, then anchor", w1),
                   ("Keeper runs 30 days with policy disabled, then anchor", w2),
                   ("Keeper runs 60 days with policy disabled, then anchor", w3)):
        if not r:
            continue
        A('<tr><td>%s</td><td class="%s">%s</td><td class="%s">%s</td></tr>'
          % (lab, "num-neg" if r["final_bias"] < 1 else "num-pos",
             pct((r["final_bias"] - 1) * 100, 2),
             "num-neg" if r["holder_sun"]["final"] < 1 else "num-pos",
             pct((r["holder_sun"]["final"] - 1) * 100, 2)))
    A('</tbody></table></div>')
    A('<div class="prose"><p>So the %s decline is an <strong>initialization artifact and nothing '
      'more <em>in this scenario</em></strong>: a fortnight of warm-up removes %.1f%% of it '
      'and a month removes all of it. Re-anchoring also changes the promise being tested &mdash; '
      'the unit is redefined against a new reference level &mdash; so this is evidence about '
      'initialization, not a general guarantee. '
      'The design conclusion is narrow and actionable &mdash; a controller must not activate on '
      'whatever state a research keeper happened to leave behind. It needs a defined warm-up: '
      'run the oracle at the production cadence with policy disabled until the smoothed state '
      'has converged, then take the anchor.</p>'
      '<p>Warm-up is not free, and the same table shows the cost. Re-anchoring at the lower, '
      'converged level gives the controller more runway in a later stress: the bust-with-delayed-'
      'tracking scenario drifts %s after a 30-day warm-up against %s activating on inherited '
      'state, with redeemable debt reaching %.0f%% either way. Warm-up moves the risk from '
      'holders to borrowers; it does not remove it.</p></div>'
      % (pct((w0["final_bias"] - 1) * 100, 2),
         100 * (1 - abs(w1["final_bias"] - 1) / abs(w0["final_bias"] - 1)),
         pct((w4["final_bias"] - 1) * 100, 2),
         pct((byl2("S12")["final_bias"] - 1) * 100, 2),
         100 * w4["max_eligible_frac"]))
    A('<div class="prose"><p>The separate, cadence-independent fix this points at: make the '
      'EMA\'s alpha time-denominated and the accepted-index cap per-day rather than per-update, '
      'so neither the filter\'s memory nor its travel allowance depends on how often somebody '
      'calls <code>update()</code>. On its own that does not make the reference '
      'schedule-independent &mdash; see the sampling result above &mdash; but it removes the part '
      'of the problem that is purely a units mistake.</p></div>')

    # ── method ───────────────────────────────────────────────────────────────
    A('<h2>7. The benchmark is not yet defined, and that blocks everything else</h2>')
    A('<div class="prose">')
    A('<p>The three baskets are not three views of one economy. They are three different '
      'execution-cost structures, and over the same %d days they moved %s, %s and %s. There is '
      'no weighting of them that is the "real" cost of functioning on PulseChain; there is only '
      'a choice about <strong>whose purchasing power the unit is meant to preserve</strong>.</p>'
      % ((t1ts - t0) // 86400,
         pct(100 * (t1["retail"]["cost_final"] / t1["retail"]["cost_entry"] - 1), 1),
         pct(100 * (t1["treasury"]["cost_final"] / t1["treasury"]["cost_entry"] - 1), 1),
         pct(100 * (t1["whale"]["cost_final"] / t1["whale"]["cost_entry"] - 1), 1)))
    A('<p>V4 answers that question implicitly, through weights nobody chose for this purpose: '
      '20% blockspace and 80% liquidity, against a retail cost structure that is 93% gas and '
      'a whale structure that is under 1% gas. An implicit answer is still an answer, and it '
      'is currently "something between a treasury and a whale, arrived at by accident".</p>')
    A('<p>Until the benchmark is written down, every comparison on this page is conditional on '
      'a choice that has not been made, including the ones that look favourable. The order of '
      'work that follows from this is: <strong>fix the calculations, freeze the benchmark '
      'definition, then re-run the comparison</strong> &mdash; and not deploy anything in the '
      'meantime. What this research is producing now is design requirements, which is more '
      'useful than another chart that looks reassuring.</p>')
    A('</div>')

    A('<h2>Method, and what would change the answer</h2>')
    A('<div class="prose">')
    A('<p><strong>Validation first.</strong> The Python port of '
      '<code>SunPLS_FunctionalIndexOracle_EMA_V4.sol</code> was replayed against all %d real '
      '<code>update()</code> transactions with the contract\'s own pre-state read from archive: '
      '<strong>%d/%d exact</strong> on <code>rawIndex</code>, <strong>%d/%d</strong> on '
      '<code>acceptedIndex</code> and the capped flag, <strong>%d/%d</strong> on the gas EMA, to '
      'the wei. Inverting the reserve EMA recovers the reserves each update actually saw: they '
      'match the end of block <code>b-1</code> for %d of %d updates, block <code>b</code> for '
      '%d, and neither for %d (a swap landed ahead of the oracle in the same block), which '
      'bounds the replay error at 3.2e-5 relative.</p>'
      % (val["n"], val["raw_exact"], val["n"], val["acc_exact"], val["n"],
         val["gas_exact"], val["n"], val["live_eq_prev_block"], val["n"],
         val["live_eq_same_block"], val["live_eq_neither"]))
    A('<ul>'
      '<li><strong>Measured, not interpolated.</strong> %s blocks of basefee (every block, zero '
      'missing), %s state samples on a %d-block stride (~1h) with the real block number and '
      'timestamp on every row, and daily protocol state. Rows that could not be read are '
      'recorded as missing, never filled.</li>'
      '<li><strong>The real update history is used verbatim</strong> from %d '
      '<code>FunctionalIndexUpdated</code> events and kept as its own comparison series; '
      'everything labelled a replay is the validated model run over measured inputs.</li>'
      '<li><strong>No USD anywhere.</strong> Every quantity is in WPLS, including the basket, so '
      'no external price feed enters the result.</li>'
      '<li><strong>Single archive source.</strong> <code>rpc.pulsechain.com</code> was the only '
      'public endpoint serving archive state back to July 2026. A second archive node would be '
      'worth cross-checking.</li>'
      '<li><strong>Not modelled:</strong> stability-fee accrual, liquidations executing, vaults '
      'opening or closing, and any P dynamics beyond the stated tracking models. <code>k</code>, '
      'the 0.25%%/day cap and the 3-confirmation requirement are the dashboard\'s placeholder '
      'constants, not calibrated values.</li>'
      '</ul>'
      % ("{:,}".format(bman["count"]), "{:,}".format(gman.get("samples", meta["grid_rows"])),
         360, evman["v4_events"]))
    A('<p><strong>Corrected in this version</strong>, after review of the harness: the time '
      'filter is now parameterised by half-life rather than by a time constant (the earlier '
      '"10-day half-life" was 6.93 days, and the matched figure is %.2f days); the '
      'interval-average input is labelled block-weighted, which is what it is; the headline '
      'purchasing-power table now uses one common denominator with entry and exit costs '
      'charged, with the per-series version kept as a separate comparison; the main comparison '
      'now runs the recommended consecutive-fresh confirmation rule rather than the permissive '
      'default, and publishes both; and redemption profit is solved for the best quantity '
      'rather than assuming the whole eligible pool, and separated from the prize available to '
      'someone already holding the token.</p>'
      % smooth["matched_half_life_days"])
    A('<p><strong>What would change the verdict, in order.</strong></p>' 
      '<ul>'
      '<li><strong>Run a keeper at a fixed cadence for a month.</strong> It is the only way to '
      'get a history in which the specified controller is allowed to act at all, and it is also '
      'the cheapest route to schedule-independence: at hourly sampling the point-sample filter '
      'and the block-mean filter already agree to within %.3fx.</li>'
      '<li><strong>Settle the two open specification choices</strong> &mdash; what a stale epoch '
      'does to a pending confirmation, and the activation procedure &mdash; before the next '
      'comparison. Each changes the output by more than the signal, and neither is a measurement '
      'question.</li>'
      '<li><strong>Log the three components and the raw index per update.</strong> This harness '
      'reconstructs them from archive state, which works, but it means every question about '
      'composition costs an archive sweep.</li>'
      '<li><strike>Export the dashboard\'s <code>localStorage</code> observation log before it '
      'is lost.</strike> <strong>Done, 29 Nov 2026</strong> &mdash; and it changed the answer: '
      '+0.1854%% reproduces exactly, and is an artifact of the anchor bug. The figure to carry '
      'forward is +0.0443%%.</li>'
      '<li><strong>Market transmission stays the binding limit.</strong> No amount of keeper '
      'discipline answers it. It needs a SunPLS/WPLS market that trades, and until then every '
      'holder-benefit figure on this page is conditional on an assumption about P.</li>'
      '</ul>'
      % abs(smooth["per_call"]["hourly"]["accepted"] - smooth["block_mean"]["hourly"]["accepted"]))
    A('</div>')

    A('<div class="meta">'
      '<span>V4 oracle 0x3eE7E0E9&hellip;313d1f</span>'
      '<span>blocks %s&ndash;%s</span>'
      '<span>%s &rarr; %s</span>'
      '<span>%d updates in %d days</span>'
      '<span>read-only; no transaction sent</span>'
      '<span><a href="purchasing-power-limit.html">follow-up note</a></span>'
      '</div>'
      % ("{:,}".format(meta["first_block"]), "{:,}".format(meta["last_block"]),
         d(t0, "%Y-%m-%d"), d(t1ts, "%Y-%m-%d"), evman["v4_events"],
         (evman["v4_last_ts"] - evman["v4_first_ts"]) // 86400))
    A('</div>')

    with open(OUT, "w") as f:
        f.write("\n".join(html))
    print("wrote %s (%.1f KB)" % (OUT, os.path.getsize(OUT) / 1024.0))
    write_standalone(open(OUT).read())
    print("wrote %s (%.1f KB)" % (STANDALONE, os.path.getsize(STANDALONE) / 1024.0))


if __name__ == "__main__":
    main()

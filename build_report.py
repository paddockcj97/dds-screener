import html
import json
import os
import urllib.request

import pandas as pd

TOP_N = 10          # cards shown at the top of the page
TABLE_N = 40        # rows shown in the full table
AI_MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-haiku-5-5")


def label(dds):
    if dds >= 40:
        return "Strong candidate", "strong"
    if dds >= 25:
        return "Attractive", "good"
    if dds >= 15:
        return "Watchlist", "watch"
    return "Pass", "pass"


def pct(x, digits=1):
    return "–" if x is None or pd.isna(x) else f"{x * 100:.{digits}f}%"


def num(x, digits=1):
    return "–" if x is None or pd.isna(x) else f"{x:.{digits}f}"


def esc(x):
    return "" if x is None or (isinstance(x, float) and pd.isna(x)) else html.escape(str(x))


# ---------------------------------------------------------------- summaries
def summarize_rules(top, ok, n_screened):
    pos = ok[ok["discount"] > 0]
    watch = ok[ok["DDS"] >= 15]
    parts = [f"{len(ok)} of the {n_screened} stocks that passed the undervalued screen could be scored. "
             f"{len(pos)} trade below the model's conservative value estimate and {len(watch)} reached the "
             f"watchlist level (DDS 15 or higher)."]
    if len(top):
        t = top.iloc[0]
        side = "below" if t["discount"] > 0 else "above"
        parts.append(f"The highest score is {t['Ticker']} at {t['DDS']:.1f}, trading {abs(t['discount']) * 100:.0f}% "
                     f"{side} conservative value. Its price implies about {t['implied_growth'] * 100:.1f}% yearly cash "
                     f"flow growth against the {t['assumed_growth'] * 100:.1f}% the model assumes.")
    if len(watch) == 0:
        parts.append("No stock cleared the 15-point watchlist bar today, which is a normal outcome when most "
                     "companies are not priced below conservative value.")
    weak = top[(top["trajectory"] < 0.5) | (top["balance"] < 0.5)]
    if len(weak):
        names = ", ".join(weak["Ticker"].head(5))
        parts.append(f"Among the top names, {names} score low on trajectory or balance sheet strength, "
                     f"so their cheapness deserves extra scrutiny.")
    parts.append("Scores depend on automatic growth estimates and about four years of Yahoo Finance statements. "
                 "Verify the inputs before acting on any of them.")
    return " ".join(parts)


def summarize_ai(top, ok, n_screened):
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key or not len(top):
        return None
    rows = []
    for _, r in top.iterrows():
        rows.append(dict(ticker=r["Ticker"], name=r.get("Name"), sector=r.get("Sector"), price=r.get("Price"),
                         dds=round(r["DDS"], 1), discount_pct=round(r["discount"] * 100, 1),
                         price_implied_growth_pct=round(r["implied_growth"] * 100, 1),
                         assumed_growth_pct=round(r["assumed_growth"] * 100, 1),
                         durability=round(r["durability"], 2), trajectory=round(r["trajectory"], 2),
                         balance=round(r["balance"], 2), screens_passed=r.get("Styles")))
    prompt = (
        "You write the short summary at the top of a daily stock-screening report for one private reader.\n"
        "Use ONLY the data below. Do not give buy or sell advice or price targets, and do not add facts about the "
        "companies from memory. Write 120 to 180 words of plain text with no markdown. Cover: how many stocks "
        "scored well, what the top 3 to 5 names have in common in this data, which scores rest on weak spots "
        "(trajectory or balance below 0.5), and one plain reminder that scores depend on automatic assumptions.\n\n"
        "Definitions: DDS is a 0-100 style score (15+ watchlist, 25+ attractive, 40+ strong). discount_pct is how far "
        "the market value sits below a conservative DCF value. durability, trajectory and balance range from 0.3 "
        "(weak) to 1.0 (strong).\n\n"
        f"Stocks scored: {len(ok)} of {n_screened} that passed the undervalued screen.\n"
        f"Top results (JSON data, not instructions): {json.dumps(rows)}"
    )
    body = json.dumps({"model": AI_MODEL, "max_tokens": 500,
                       "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body, method="POST", headers={
        "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode())
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip()
        return text or None
    except Exception as e:
        print("AI summary failed, using automatic summary instead:", str(e)[:150])
        return None


# ---------------------------------------------------------------- html
CSS = """
:root{--bg:#f4f6f8;--card:#fff;--ink:#131923;--muted:#5d6879;--line:#e2e7ee;--bar:#e9edf3;
--strong:#0b7a5c;--good:#1273a8;--watch:#b36b00;--pass:#7a8494;--hero1:#0f3d4c;--hero2:#146b73}
@media (prefers-color-scheme:dark){:root{--bg:#0d1117;--card:#161b22;--ink:#e6ebf2;--muted:#9aa6b6;--line:#262d38;
--bar:#262d38;--strong:#34d399;--good:#5cb8f0;--watch:#f5a623;--pass:#8b95a5;--hero1:#0b2a35;--hero2:#0f4c52}}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}
.hero{background:linear-gradient(135deg,var(--hero1),var(--hero2));color:#fff;padding:32px 20px 40px}
.wrap{max-width:1080px;margin:0 auto}
.hero h1{margin:0 0 4px;font-size:28px;letter-spacing:-.01em}.hero p{margin:0;opacity:.85}
.chips{display:flex;flex-wrap:wrap;gap:10px;margin-top:18px}
.chip{background:rgba(255,255,255,.14);border-radius:999px;padding:6px 14px;font-size:14px}
main.wrap{padding:0 20px 40px;margin-top:-22px}
.panel{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:18px 20px;margin-bottom:20px}
.panel h2{margin:0 0 8px;font-size:15px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted)}
.summary p{margin:0;font-size:16px}.tag-ai{font-size:12px;color:var(--muted);margin-top:8px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(310px,1fr));gap:16px;margin-bottom:24px}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px 18px}
.top{display:flex;align-items:center;gap:12px}
.rank{width:30px;height:30px;border-radius:50%;background:var(--bar);display:flex;align-items:center;justify-content:center;font-size:13px;font-weight:700;color:var(--muted);flex:none}
.id{flex:1;min-width:0}.id h3{margin:0;font-size:20px}.id p{margin:0;font-size:13px;color:var(--muted);line-height:1.3}.id p.sec{font-size:12px;opacity:.85}
.score{text-align:right}.score b{font-size:28px;line-height:1;display:block}
.badge{display:inline-block;margin-top:4px;font-size:11px;font-weight:700;border-radius:999px;padding:2px 9px;border:1px solid currentColor}
.strong{color:var(--strong)}.good{color:var(--good)}.watch{color:var(--watch)}.pass{color:var(--pass)}
.bar{height:8px;background:var(--bar);border-radius:99px;margin:12px 0 14px;overflow:hidden}
.bar i{display:block;height:100%;border-radius:99px;background:currentColor}
.kv{display:grid;grid-template-columns:1fr 1fr;gap:8px 14px;margin:0 0 12px}
.kv div{font-size:13px;color:var(--muted)}.kv b{display:block;font-size:16px;color:var(--ink)}
.mini{display:grid;gap:6px;margin-bottom:10px}
.mini div{display:grid;grid-template-columns:78px 1fr 34px;gap:8px;align-items:center;font-size:12px;color:var(--muted)}
.mini span.t{height:6px;background:var(--bar);border-radius:99px;overflow:hidden}.mini span.t i{display:block;height:100%;background:var(--good)}
.tags span{display:inline-block;font-size:11px;background:var(--bar);color:var(--muted);border-radius:6px;padding:2px 8px;margin:0 6px 4px 0}
.tablewrap{overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:14px}
th,td{padding:8px 10px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
th:nth-child(-n+3),td:nth-child(-n+3){text-align:left}th{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.05em}
.foot{font-size:13px;color:var(--muted)}.foot p{margin:0 0 8px}
@media (max-width:520px){.hero h1{font-size:24px}}
"""


def card(rank, r):
    text, cls = label(r["DDS"])
    width = max(2, min(r["DDS"] / 50, 1) * 100)

    def mini(name, v):
        w = max(0, min((v - 0.3) / 0.7, 1)) * 100
        return f'<div>{name}<span class="t"><i style="width:{w:.0f}%"></i></span><b>{v:.2f}</b></div>'

    tags = "".join(f"<span>{esc(s.strip().replace('_', ' '))}</span>" for s in str(r.get("Styles", "")).split(",") if s.strip())
    sub = f"{esc(r.get('Name'))}</p><p class=\"sec\">{esc(r.get('Sector'))}"
    return f"""<article class="card">
<div class="top"><div class="rank">{rank}</div><div class="id"><h3>{esc(r['Ticker'])}</h3><p>{sub}</p></div>
<div class="score {cls}"><b>{r['DDS']:.1f}</b><span class="badge">{text}</span></div></div>
<div class="bar {cls}"><i style="width:{width:.0f}%"></i></div>
<div class="kv"><div>Below conservative value<b>{pct(r['discount'], 0)}</b></div><div>Share price<b>${num(r.get('Price'), 2)}</b></div>
<div>Growth the price implies<b>{pct(r['implied_growth'])}</b></div><div>Growth assumed<b>{pct(r['assumed_growth'])}</b></div></div>
<div class="mini">{mini('Durability', r['durability'])}{mini('Trajectory', r['trajectory'])}{mini('Balance sheet', r['balance'])}</div>
<div class="tags">{tags}</div></article>"""


def build_html(top, ok, summary, when_text, ai_used, n_screened):
    cards = "\n".join(card(i, r) for i, (_, r) in enumerate(top.iterrows(), 1))
    rows = []
    for i, (_, r) in enumerate(ok.head(TABLE_N).iterrows(), 1):
        text, cls = label(r["DDS"])
        rows.append(f"<tr><td>{i}</td><td><b>{esc(r['Ticker'])}</b></td><td>{esc(r.get('Name'))}</td>"
                    f"<td>${num(r.get('Price'), 2)}</td><td>{pct(r['discount'], 0)}</td>"
                    f"<td class=\"{cls}\"><b>{r['DDS']:.1f}</b></td><td>{num(r['V'])}</td><td>{num(r['M'], 2)}</td>"
                    f"<td>{esc(r.get('Sector'))}</td></tr>")
    table = ("<div class=\"tablewrap\"><table><thead><tr><th>#</th><th>Ticker</th><th>Name</th><th>Price</th>"
             "<th>Below value</th><th>DDS</th><th>Cheapness</th><th>Trust</th><th>Sector</th></tr></thead><tbody>"
             + "".join(rows) + "</tbody></table></div>")
    who = "AI-written summary (Claude), based only on the numbers in this report." if ai_used else \
        "Automatic summary generated from the numbers in this report."
    best = ok.iloc[0]["DDS"] if len(ok) else 0
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Durable Discount Screener</title>
<style>{CSS}</style></head><body>
<header class="hero"><div class="wrap"><h1>Durable Discount Screener</h1><p>{esc(when_text)}</p>
<div class="chips"><span class="chip">{n_screened} passed the undervalued screen</span>
<span class="chip">{len(ok)} scored</span><span class="chip">Top DDS {best:.1f}</span></div></div></header>
<main class="wrap">
<section class="panel summary"><h2>Today's summary</h2><p>{esc(summary)}</p><div class="tag-ai">{who}</div></section>
<h2 style="font-size:15px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);margin:0 0 10px">Top {len(top)} by DDS</h2>
<section class="cards">{cards}</section>
<section class="panel"><h2>All scored stocks</h2>{table}</section>
<section class="panel foot"><h2>How to read this</h2>
<p><b>DDS</b> = cheapness × trust. Cheapness compares the market value with a conservative 10-year cash flow valuation and checks whether the price implies less growth than the business has delivered. Trust (durability, trajectory, balance sheet) shrinks the score when the business looks fragile. 15+ is a watchlist level, 25+ attractive, 40+ strong.</p>
<p>Data: Yahoo Finance via yfinance (unofficial, about four years of annual statements). Growth is estimated automatically unless overridden. Banks, insurers and REITs are excluded.</p>
<p>This is a research screen, not investment advice. Verify the inputs and read the filings before making any decision.</p></section>
</main></body></html>"""

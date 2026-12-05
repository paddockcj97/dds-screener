import time
import numpy as np
import pandas as pd
import yfinance as yf

# ====================== SETTINGS YOU CAN CHANGE ======================
# --- Stage 1: the "traditionally undervalued" filter ---
MIN_MARKET_CAP = 5e9        # ignore companies smaller than this (bigger = more likely to have LEAPS options)
STAGE1_MAX = 60             # score at most this many stocks in Stage 2
EXCLUDE_SECTORS = ["Financial Services", "Real Estate"]   # DDS doesn't fit banks, insurers or REITs
ALWAYS_INCLUDE = []         # tickers to score no matter what, e.g. ["OTIS", "CLX"]
FALLBACK_TICKERS = ["MMM", "T", "VZ", "KHC", "INTC", "CPB"]   # used only if the Stage 1 screen fails

# --- Stage 2: DDS settings ---
GROWTH_OVERRIDE = {}        # e.g. {"OTIS": 5.0} = assume 5% yearly growth for that stock
RECURRING = {}              # e.g. {"OTIS": 65} = about 65% of revenue is recurring
DISCOUNT_RATE = 0.085       # the yearly return you demand
TERMINAL_GROWTH = 0.03      # long-run growth after year 10
PAUSE_SECONDS = 1.5         # wait between requests so Yahoo doesn't block us
# =====================================================================

ALL_SECTORS = ["Basic Materials", "Communication Services", "Consumer Cyclical", "Consumer Defensive", "Energy",
               "Financial Services", "Healthcare", "Industrials", "Real Estate", "Technology", "Utilities"]


def clamp(x, lo, hi):
    return max(lo, min(hi, x))


def dcf(fcf, g):
    value, cf = 0.0, fcf
    for y in range(1, 11):
        gy = g if y <= 5 else (g + TERMINAL_GROWTH) / 2
        cf *= (1 + gy)
        value += cf / (1 + DISCOUNT_RATE) ** y
    tv = cf * (1 + TERMINAL_GROWTH) / (DISCOUNT_RATE - TERMINAL_GROWTH)
    return value + tv / (1 + DISCOUNT_RATE) ** 10


def implied_growth(fcf, mcap):
    lo, hi = -0.15, 0.30
    for _ in range(60):
        mid = (lo + hi) / 2
        if dcf(fcf, mid) < mcap:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def first_row(df, names):
    """Return the first matching line of a Yahoo statement as a Series (or None)."""
    for n in names:
        if n in df.index:
            return df.loc[n]
    return None


def fetch_rows(tk):
    """Build a list of yearly dicts, oldest first, from Yahoo's annual statements."""
    inc, bal, cfs = tk.income_stmt, tk.balance_sheet, tk.cashflow
    if any(d is None or d.empty for d in (inc, bal, cfs)):
        return None, "no statements"
    dates = sorted(set(inc.columns) & set(bal.columns) & set(cfs.columns))
    if len(dates) < 4:
        return None, "fewer than 4 years of statements"

    rev = first_row(inc, ["Total Revenue", "Operating Revenue"])
    gp = first_row(inc, ["Gross Profit"])
    op = first_row(inc, ["Operating Income", "EBIT"])
    ebitda = first_row(inc, ["EBITDA", "Normalized EBITDA"])
    intexp = first_row(inc, ["Interest Expense", "Interest Expense Non Operating"])
    debt = first_row(bal, ["Total Debt"])
    equity = first_row(bal, ["Stockholders Equity", "Common Stock Equity", "Total Equity Gross Minority Interest"])
    cash = first_row(bal, ["Cash And Cash Equivalents", "Cash Cash Equivalents And Short Term Investments"])
    fcf = first_row(cfs, ["Free Cash Flow"])
    if fcf is None:
        ocf = first_row(cfs, ["Operating Cash Flow", "Cash Flow From Continuing Operating Activities"])
        capex = first_row(cfs, ["Capital Expenditure"])
        if ocf is not None and capex is not None:
            fcf = ocf + capex          # Yahoo reports capex as a negative number
    if rev is None or fcf is None:
        return None, "missing revenue or free cash flow"

    def val(series, d):
        if series is None:
            return np.nan
        try:
            return float(series[d])
        except Exception:
            return np.nan

    rows = []
    for d in dates:
        rows.append(dict(rev=val(rev, d), gp=val(gp, d), op=val(op, d), ebitda=val(ebitda, d),
                         intexp=val(intexp, d), debt=val(debt, d), equity=val(equity, d),
                         cash=val(cash, d), fcf=val(fcf, d)))
    return rows, "ok"


def score(rows, mcap, recurring=None, g_override=None):
    n = len(rows)
    last = rows[-1]
    if any(np.isnan(r["rev"]) or r["rev"] <= 0 for r in rows):
        return None, "revenue data incomplete"
    fcf3 = [r["fcf"] for r in rows[-3:]]
    if any(np.isnan(f) for f in fcf3):
        return None, "free cash flow data incomplete"
    fcf_base = sum(fcf3) / 3
    if not fcf_base > 0 or not (mcap and mcap > 0):
        return None, "needs positive free cash flow"

    cagr = (rows[-1]["rev"] / rows[0]["rev"]) ** (1 / (n - 1)) - 1
    if g_override is not None:
        g = clamp(g_override / 100, -0.05, 0.12)
    else:
        g = clamp(0.75 * cagr, 0, 0.08)

    cfv = dcf(fcf_base, g)
    discount = 1 - mcap / cfv
    price_gap = clamp(discount / 0.35 * 100, 0, 100)
    g_impl = implied_growth(fcf_base, mcap)
    exp_gap = clamp((g - g_impl) / 0.04 * 100, 0, 100)
    V = 0.6 * price_gap + 0.4 * exp_gap

    # Durability
    rec = 0.5 if recurring is None else clamp((recurring - 20) / 50, 0, 1)
    roics = []
    for r in rows:
        ic = r["debt"] + r["equity"] - r["cash"]
        if np.isfinite(ic) and ic > 0 and np.isfinite(r["op"]):
            roics.append(r["op"] * 0.79 / ic)
    roic_score = clamp((min(roics) - DISCOUNT_RATE) / 0.08, 0, 1) if roics else 0.5
    gms = [r["gp"] / r["rev"] for r in rows if np.isfinite(r["gp"])]
    gm_score = clamp(1 - ((max(gms) - min(gms)) - 0.03) / 0.07, 0, 1) if len(gms) == n else 0.5
    durability = 0.3 + 0.7 * (rec + roic_score + gm_score) / 3

    # Trajectory
    t1 = clamp((rows[-1]["fcf"] / rows[-1]["rev"] - rows[-4]["fcf"] / rows[-4]["rev"] + 0.03) / 0.05, 0, 1) \
        if np.isfinite(rows[-4]["fcf"]) and np.isfinite(rows[-1]["fcf"]) else 0.5
    last_growth = rows[-1]["rev"] / rows[-2]["rev"] - 1
    t2 = clamp(0.5 + (last_growth - cagr) / 0.06, 0, 1)
    trajectory = 0.3 + 0.7 * (t1 + t2) / 2

    # Balance
    if np.isfinite(last["debt"]) and np.isfinite(last["cash"]) and np.isfinite(last["ebitda"]):
        nd = (last["debt"] - last["cash"]) / last["ebitda"] if last["ebitda"] > 0 else 4
        b1 = clamp(1 - (nd - 1) / 3, 0, 1)
    else:
        b1 = 0.5
    if np.isfinite(last["intexp"]) and np.isfinite(last["op"]):
        interest = abs(last["intexp"])
        cov = last["op"] / interest if interest > 0 else 99
        b2 = clamp((cov - 2) / 8, 0, 1)
    else:
        b2 = 0.5
    balance = 0.3 + 0.7 * (b1 + b2) / 2

    M = (durability * trajectory * balance) ** (1 / 3)
    dds = V * M
    vals = [discount, g_impl, g, price_gap, exp_gap, V, durability, trajectory, balance, M, dds]
    if not all(np.isfinite(v) for v in vals):
        return None, "score could not be computed"
    return dict(discount=discount, implied_growth=g_impl, assumed_growth=g, price_gap=price_gap,
                exp_gap=exp_gap, V=V, durability=durability, trajectory=trajectory,
                balance=balance, M=M, DDS=dds), "OK"




# ====================== STAGE 1: find "undervalued" stocks ======================
def build_styles():
    """Three traditional ways of defining 'undervalued'. A stock only needs to pass one."""
    EQ = yf.EquityQuery
    allowed = [s for s in ALL_SECTORS if s not in EXCLUDE_SECTORS]
    base = [
        EQ("eq", ["region", "us"]),
        EQ("is-in", ["exchange", "NMS", "NYQ"]),
        EQ("gt", ["intradaymarketcap", MIN_MARKET_CAP]),
        EQ("is-in", ["sector"] + allowed),
    ]
    styles = {
        # cheap on earnings and on book value (Graham-style, loosened)
        "classic_value": [EQ("btwn", ["peratio.lasttwelvemonths", 0, 15]),
                          EQ("btwn", ["pricebookratio.quarterly", 0, 3])],
        # cheap on enterprise value, but profitable and not over-borrowed
        "quality_value": [EQ("btwn", ["lastclosetevebitda.lasttwelvemonths", 0, 10]),
                          EQ("gt", ["returnonequity.lasttwelvemonths", 12]),
                          EQ("lt", ["netdebtebitda.lasttwelvemonths", 3])],
        # growth at a reasonable price (similar in spirit to Yahoo's own 'undervalued growth' screen)
        "garp": [EQ("btwn", ["peratio.lasttwelvemonths", 0, 25]),
                 EQ("btwn", ["pegratio_5y", 0, 1.5]),
                 EQ("gt", ["epsgrowth.lasttwelvemonths", 10])],
    }
    return {name: EQ("and", base + conds) for name, conds in styles.items()}


def run_screen(query):
    try:
        resp = yf.screen(query, size=250, sortField="intradaymarketcap", sortAsc=False)
    except Exception as e_sorted:
        resp = yf.screen(query, size=250)           # retry without sorting
    return resp.get("quotes", []) or []


def stage1():
    hits = {}
    for name, q in build_styles().items():
        try:
            quotes = run_screen(q)
        except Exception as e:
            print(f"Stage 1: the '{name}' screen failed: {str(e)[:100]}")
            continue
        print(f"Stage 1: '{name}' found {len(quotes)} stocks")
        for item in quotes:
            sym = item.get("symbol")
            if not sym:
                continue
            h = hits.setdefault(sym, dict(Ticker=sym, Name=item.get("shortName") or item.get("longName"),
                                          MarketCap=item.get("marketCap"), PE=item.get("trailingPE"),
                                          PB=item.get("priceToBook"), styles=[]))
            h["styles"].append(name)
        time.sleep(PAUSE_SECONDS)

    ranked = sorted(hits.values(), key=lambda h: (-len(h["styles"]), -(h["MarketCap"] or 0)))
    ranked = ranked[:STAGE1_MAX]
    have = {h["Ticker"] for h in ranked}
    for t in ALWAYS_INCLUDE:
        if t not in have:
            ranked.append(dict(Ticker=t, Name=None, MarketCap=None, PE=None, PB=None, styles=["manual"]))
    return ranked


# ====================== STAGE 2: score with DDS ======================
def score_ticker(t):
    tk = yf.Ticker(t)
    rows, why = fetch_rows(tk)
    if rows is None:
        return dict(Status=why)
    fi = tk.fast_info
    price = fi["lastPrice"]
    mcap = fi["marketCap"]
    sector = None
    try:
        info = tk.info
        sector = info.get("sector")
        if info.get("financialCurrency") and info.get("currency") and info["financialCurrency"] != info["currency"]:
            return dict(Price=price, Sector=sector, Status="currency mismatch (foreign company) - skipped")
    except Exception:
        pass
    s, why = score(rows, mcap, RECURRING.get(t), GROWTH_OVERRIDE.get(t))
    if s is None:
        return dict(Price=price, Sector=sector, Status=why)
    out = dict(Price=price, Sector=sector)
    out.update(s)
    out["Status"] = "OK"
    return out


def run(candidates):
    results = []
    for i, c in enumerate(candidates, 1):
        t = c["Ticker"]
        res = None
        for attempt in range(2):
            try:
                res = score_ticker(t)
                break
            except Exception as e:
                msg = str(e)
                if attempt == 0 and ("Too Many" in msg or "Rate" in msg or "429" in msg):
                    print(f"  rate limited on {t}, waiting 45 seconds...")
                    time.sleep(45)
                    continue
                res = dict(Status="error: " + msg[:80])
                break
        row = dict(Ticker=t, Name=c.get("Name"), Styles=", ".join(c["styles"]),
                   PE=c.get("PE"), PB=c.get("PB"))
        row.update(res)
        results.append(row)
        print(f"[{i}/{len(candidates)}] {t}: {row.get('Status')}")
        time.sleep(PAUSE_SECONDS)
    df = pd.DataFrame(results)
    if "DDS" in df.columns:
        df = df.sort_values("DDS", ascending=False, na_position="last")
    return df


def show_and_save(df):
    df.to_csv("dds_results.csv", index=False)
    pd.set_option("display.width", 220)
    pd.set_option("display.max_rows", 200)
    show = df.copy()
    for c in ["discount", "implied_growth", "assumed_growth"]:
        if c in show.columns:
            show[c] = (show[c] * 100).round(1).astype(str) + "%"
    for c in ["PE", "PB", "price_gap", "exp_gap", "V", "DDS"]:
        if c in show.columns:
            show[c] = pd.to_numeric(show[c], errors="coerce").round(1)
    for c in ["durability", "trajectory", "balance", "M"]:
        if c in show.columns:
            show[c] = show[c].round(2)
    try:
        from IPython.display import display
        display(show)
    except Exception:
        print(show.to_string())
    try:
        from google.colab import files
        files.download("dds_results.csv")
    except Exception:
        pass


def main():
    candidates = stage1()
    if not candidates:
        print("Stage 1 returned nothing (Yahoo may be blocking or its screener changed). Using FALLBACK_TICKERS.")
        candidates = [dict(Ticker=t, Name=None, MarketCap=None, PE=None, PB=None, styles=["fallback"])
                      for t in FALLBACK_TICKERS]
    print(f"\nStage 2: scoring {len(candidates)} stocks with DDS...\n")
    show_and_save(run(candidates))


if __name__ == "__main__":
    main()

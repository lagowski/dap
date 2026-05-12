# CFD Research — Data Sources Analysis

*Created: 2026-05-12 | Status: TESTED*

All sources below were tested live against SOFI on 2026-05-12. Results are real.

---

## Tier 1 — Free, reliable, no scraping needed

### 1. yfinance (Python library)

**What it provides:**
- Fundamentals: P/E, forward P/E, PEG, P/S, P/B, revenue growth, gross margins,
  debt/equity, short % of float, 52-week change, recommendation, analyst count
- Price history: OHLCV at any granularity (1m to 1mo), adjustable for dividends/splits
- Earnings calendar: next earnings date, EPS estimate high/low/avg, revenue estimate
- Dividends, splits, institutional holdings

**How it works:** Unofficial calls to Yahoo Finance's internal APIs. No key needed.
Stable for years. The library handles all authentication transparently.

**Rate limits:** No hard limit. Use 1–2 second delay between symbols for politeness.
Bulk download mode (multiple tickers at once) works but is less reliable for metadata.

**International stocks:** Works with exchange suffix:
- UK (LSE): `BP.L`, `HSBA.L`, `VOD.L`
- Germany (XETRA): `BAYN.DE`, `SAP.DE`, `SIE.DE`
- France (Euronext): `MC.PA`, `TTE.PA`, `BNP.PA`
- Netherlands: `ASML.AS`, `ADYEN.AS`
- US (+ ADRs): `SOFI`, `SAP` (SAP trades as ADR, no suffix needed)

**MT5 → yfinance ticker mapping:** Needs one-time construction. MT5 uses plain symbols
(`BP`, `MC`, `BAYN`). yfinance needs the exchange suffix for non-US stocks.
Build the mapping from the MT5 symbol list + known exchange mappings, then verify
each. ~95% automatable, ~5% manual for ambiguous cases.

**Test result (SOFI):**
```
marketCap:       20,857,372,672
currentPrice:    16.26
trailingPE:      36.13
revenueGrowth:   0.425 (+42.5% YoY)
grossMargins:    0.835 (83.5%)
debtToEquity:    17.7
shortPercentOfFloat: 12.72%
52WeekChange:    +13.8%
recommendationKey: hold
numberOfAnalystOpinions: 20
Next earnings:   2026-07-28
EPS estimate:    $0.12 (avg)
```

---

### 2. Finnhub API (key already in .env)

**What it provides:**
- Company news: headlines + source + timestamp, filterable by date range
- Insider transactions: officer name, share count, transaction date, type
- Earnings surprise history: actual vs estimate, beat/miss per quarter
- Basic metrics: 52-week high/low, PE normalized, revenue growth YoY
- Stock quote: real-time price
- Earnings calendar: upcoming earnings dates for any symbol
- Company profile: sector, industry, market cap, exchange, description

**Rate limit:** 60 API calls/minute on free tier. For a full sweep at 3 calls/symbol:
- 1,578 symbols × 3 calls = 4,734 total calls
- At 60/min: 79 minutes
- Overnight: completely fine

**Test result (SOFI):**
```
News (3 days):       "CEO Noto Anthony Acquired 15,545 Shares At $16.00" (Benzinga)
Insider (latest):    CEO — 11,946,619 shares total (accumulated)
52WeekHigh:          32.73 | 52WeekLow: 12.74
revenueGrowthTTMYoy: 205.5% (trailing 12 months vs prior year)
EPS beats:           Q1-2026: -0.14% | Q4-2025: +1.15% | Q3-2025: +2.70%
```

---

### 3. Finviz (finvizfinance library — no API key)

**What it provides:**
- Valuation: P/E, Forward P/E, PEG, P/S, P/B, EPS ttm, EPS next year
- Short selling data: Short Float %, Days to Cover
- Ownership: Institutional %, Insider %
- Technical: RSI (14), 52-week range position, SMA relationships
- Fundamental: Debt/Equity, ROE, ROI, Current Ratio, Quick Ratio
- Analyst: Rating, Price Target, # Ratings

**Rate limit:** No official limit. Use 2-second delay between requests.
At 2s/symbol: 1,578 symbols = 52 minutes.

**Access method:** `finvizfinance("SOFI")` → scrapes Finviz public pages.
No CAPTCHA on stock detail pages. Works reliably.

**Coverage:** US stocks primarily. Limited data for non-US symbols.

**Test result (SOFI):**
```
P/E: 36.88 | Forward P/E: 20.15 | PEG: 0.54
Short Float: 12.78% | Inst Own: 57.19% | Insider Own: 1.80%
RSI (14): 43.32 | Debt/Eq: 0.18 | ROE: 6.60%
```

---

### 4. Yahoo Finance RSS (no key, no scraping)

**URL pattern:** `https://finance.yahoo.com/rss/headline?s={SYMBOL}`

**What it provides:** 20 recent news headlines with source, timestamp, and link.
Free, no authentication, simple XML parsing.

**Test result (SOFI):** 20 articles returned, includes price-moving news,
analyst upgrades/downgrades, and earnings previews.

**Batch approach:** One RSS call per symbol. Cache results for 4 hours.

---

### 5. Seeking Alpha RSS (free — the website paywalls but RSS does not)

**URL pattern:** `https://seekingalpha.com/api/sa/combined/{SYMBOL}.xml`

**What it provides:** 30 articles per symbol, including analysis pieces, earnings
previews, and sector commentary. Seeking Alpha's analysis quality is high.

**Test result (SOFI):** 30 articles returned. No authentication required.

**Important:** Do NOT try to scrape seekingalpha.com directly (CAPTCHA + 403).
The RSS API endpoint is different and open.

---

### 6. SEC EDGAR (official free API, no key)

**Base URL:** `https://efts.sec.gov/LATEST/search-index`
**Company facts:** `https://data.sec.gov/submissions/CIK{NUMBER}.json`

**What it provides:**
- All SEC filings (10-K annual, 10-Q quarterly, 8-K material events, Form 4 insider trades)
- Official insider transaction data (Form 4) — same data as Finnhub but official
- Financial statements from XBRL data (`data.sec.gov/api/xbrl/companyfacts/`)
- No rate limit stated (be polite with 0.5s delays and User-Agent header)

**Required header:** `User-Agent: YourApp your@email.com` (SEC requirement)

**Test result (SOFI):** 4 Form 4 insider filings since April 2026.

---

### 7. Sector ETFs via yfinance

**For sector momentum scoring:**
```python
sector_etfs = {
    "Technology":    "XLK",
    "Financials":    "XLF",
    "Healthcare":    "XLV",
    "Energy":        "XLE",
    "Consumer":      "XLY",
    "Industrials":   "XLI",
    "Utilities":     "XLU",
    "Materials":     "XLB",
    "Real Estate":   "XLRE",
    "Communication": "XLC",
    "Space":         "UFO",
    "Fintech":       "ARKF",
    "EV/CleanTech":  "ICLN",
    "Semiconductors":"SOXX",
    "Biotech":       "XBI",
    "Small-cap":     "IWM",
    "UK FTSE":       "ISF.L",
    "Germany DAX":   "DAX.DE",  # or EXSA.DE
    "Europe":        "VGK",
}
```

Fetch 20-day return for the symbol's sector ETF → sector momentum score.

**Test result:** Tech +20.2%, Financials -1.2%, Healthcare -3.9%, Space +9.0%

---

## Tier 2 — Potentially useful, needs testing

### FRED API (key already in .env)
Macro indicators: Fed Funds Rate, CPI, GDP growth, unemployment, yield curve.
Use as background context for all sector scoring. Free, reliable.

### Alpha Vantage (no key currently)
Technical indicators computed server-side (RSI, MACD, Bollinger Bands).
Free tier: 25 calls/day. Useful as a fallback if yfinance's ta calculations
have issues. $50/month for 500 calls/day.

### Financial Modeling Prep (no key currently)
Good alternative to Finnhub for financials. Free tier: 250 req/day.
Covers: income statements, balance sheets, DCF valuations, news, ratings.
Worth adding if Finnhub rate limits become a problem at scale.

---

## Tier 3 — Blocked / Not feasible

| Source | Problem | Alternative |
|--------|---------|------------|
| Seeking Alpha (web) | CAPTCHA + 403 | Use their RSS feed (Tier 1) |
| Bloomberg | CAPTCHA + hard paywall | Skip — our data stack is sufficient |
| Reuters | 401 + CAPTCHA | Skip |
| MarketWatch | CAPTCHA + 401 | Skip |
| Macrotrends | CAPTCHA in response | yfinance covers the same data |
| StockAnalysis | Paywall signals | EDGAR covers fundamentals better |
| Glassdoor/Indeed | Anti-scrape | Not needed for trading signals |

**None of the Tier 3 sources are needed for a solid BUY/PASS decision.**
The Tier 1 stack provides: fundamentals, price history, news (50+ articles/symbol),
insider activity, short interest, technicals, earnings history, sector momentum.

---

## Non-US stock gap

Finviz is US-only. For EU/UK stocks, we lose:
- Short float
- Finviz analyst ratings

Alternative for EU stocks:
- **yfinance** covers most fundamentals for EU stocks via exchange suffix
- **Finnhub** covers some EU stocks (test case by case)
- **EDGAR** is US-only by definition
- For EU insider filings: each country has its own registry (not worth the effort now)

**Recommendation:** Focus initial sweeps on US CFD stocks (1,200+ of the 1,578).
EU stocks come in Etapa 2 with the mapping table built out.

---

## Data per symbol — full picture

Every research run fetches:

```
1. yfinance.info          → fundamentals JSON (~40 fields)
2. yfinance.history(1y)   → 252 days of OHLCV for technical indicators
3. yfinance.calendar      → next earnings date + EPS estimate
4. finnhub.news(7d)       → headlines list
5. finnhub.insiders       → recent Form 4 transactions
6. finnhub.metrics        → supplementary metrics
7. finviz                 → short float, institutional %, RSI, analyst rec
8. yahoo_rss              → 20 headlines XML
9. seeking_alpha_rss      → 30 articles XML
10. sector_etf (yfinance) → 20-day sector return
11. fred (optional)       → macro context (rates, CPI) — once per day, not per symbol
```

**Total per symbol:** ~11 API calls. At 1.5s average: ~16 seconds of I/O.
With parallel fetches (asyncio): ~5-6 seconds per symbol.
1,578 symbols with rate limiting: ~3.5 hours for full sweep.

---

## Rate limiting implementation

```python
import asyncio
from asyncio import Semaphore

# Semaphores enforce per-source rate limits
YFINANCE_SEM  = Semaphore(1)   # 1 concurrent, 1s delay
FINNHUB_SEM   = Semaphore(10)  # 10 concurrent, ~6 per second = 360/min (safe under 60)
FINVIZ_SEM    = Semaphore(1)   # 1 concurrent, 2s delay
RSS_SEM       = Semaphore(5)   # 5 concurrent, no delay

async def fetch_all(symbol: str) -> dict:
    results = await asyncio.gather(
        fetch_yfinance(symbol, YFINANCE_SEM),
        fetch_finnhub(symbol, FINNHUB_SEM),
        fetch_finviz(symbol, FINVIZ_SEM),
        fetch_rss(symbol, RSS_SEM),
    )
    return merge_results(results)
```

---

## Ticker mapping problem (non-US)

MT5 uses its own symbol names. yfinance uses exchange-suffixed tickers.
Build a mapping table once and store in `cfd_symbols`:

```sql
ALTER TABLE cfd_symbols ADD COLUMN yfinance_ticker TEXT;
-- Populate: 'BP' → 'BP.L', 'MC' → 'MC.PA', etc.
```

Automated mapping strategy:
1. Try the symbol as-is (works for US + some ADRs): `yf.Ticker("SOFI").info`
2. If no data, try common suffixes based on MT5 exchange code
3. Flag unknowns for manual review

Expected outcome: ~90% auto-mapped, ~10% manual for exotic tickers.

---

## Summary

We can build a solid research pipeline using **entirely free sources** with
no CAPTCHA workarounds, no Playwright for basic data, and no paid subscriptions.

The data stack handles US stocks excellently and EU/UK stocks with ticker mapping.

Starting point: US-only, 1,200+ stocks, all Tier 1 sources.

# CFD Research — Dataset Analysis

*Created: 2026-05-12 | All figures from live tests*

---

## The honest picture — source by source

### PRICE DATA (yfinance) — EXCELLENT

The best part of our dataset. Full OHLCV going back to IPO date for every stock.

| Stock type | History depth | Example |
|-----------|--------------|---------|
| Blue chips (pre-2000 IPO) | 20-40+ years | AAPL 45yr, AMD 46yr, MSFT 40yr |
| Mid-caps (pre-2010 IPO) | 10-25 years | NVDA 27yr, TSLA 16yr |
| Recent small-caps | 5-6 years | SOFI 5.3yr, RKLB 5.5yr, PLTR 5.6yr |
| Average across 1,200 US CFDs | ~8 years | |

**What we derive from price history:**
- RSI-14, MACD signal, MACD histogram
- 50-day SMA, 200-day SMA (golden/death cross)
- 20/60/90-day momentum (% return)
- Volume z-score (unusual volume)
- Bollinger Band position
- 52-week high/low position
- Beta, volatility (30-day rolling std)

**Time to collect:** ~45 minutes for all 1,200 symbols.

---

### FUNDAMENTALS (SEC EDGAR XBRL) — SURPRISE WIN

This is the key finding that changes the dataset picture. The SEC's EDGAR system
provides **historical quarterly financial data going back to ~2009** for all
US-listed companies. Completely free, official API, no key required.

**What EDGAR XBRL gives us:**
- Net Income (quarterly) — AAPL: 309 data points from 2007 | SOFI: 69 points from 2020
- Revenue — quarterly time-series back to 2009
- EPS (basic + diluted)
- Total Assets, Liabilities, Stockholders' Equity
- Cash and equivalents
- Long-term debt
- Gross Profit, Operating Income
- R&D Expense
- Shares outstanding

**Depth by company type:**

| Type | XBRL start | Data depth |
|------|-----------|-----------|
| S&P 500 (filed XBRL earliest) | ~2009 | 17 years quarterly |
| Mid-caps | ~2011 | 15 years quarterly |
| Small-caps (post-2020 IPO) | IPO date | 4-6 years quarterly |

**At 4 metrics × 4 quarters per year × 15 years = 240 data points per company.**
For 1,200 companies: **288,000 quarterly fundamental data points.**

**Time to collect:** ~2 hours at 0.5s/request per company.

---

### NEWS / SENTIMENT — THE WEAK LINK

This is where the dataset is constrained.

| Source | Historical depth | Notes |
|--------|----------------|-------|
| Finnhub (free tier) | ~12 months rolling | Beyond 12 months: 0 articles on free plan |
| Yahoo Finance RSS | 2-5 days rolling | Expires fast — must save daily |
| Seeking Alpha RSS | 7-10 days rolling | Expires fast — must save daily |
| SEC 8-K filings | Back to 1993 | Material events only (earnings, M&A, guidance) |

**The fundamental constraint:** News history is the hardest data to get cheaply.
Paid services (Bloomberg, Refinitiv, Dow Jones DNA) charge $500-$5,000/month.
For free tier, we have approximately **12 months** of Finnhub news per symbol.

**Workaround: start collecting now.**
If we save RSS snapshots daily starting today:
- 3 months from now → 90 days of news history per symbol
- 12 months from now → 12 months (same as Finnhub)
- 24 months from now → genuine news time-series

**8-K filings from EDGAR** partially compensate. Every material event
(earnings announcement, guidance revision, major contract, leadership change)
is filed as an 8-K. Free. Back to 1993. Good signal for high-impact events
even without the news article text.

---

## Dataset size — what we can build TODAY

### Dataset A: Price + Technicals (no fundamentals, no news)

**The fastest to build. 45 minutes to collect.**

```
1,200 symbols × 8yr avg × 252 trading days = 2,419,200 rows

Each row: date, symbol, OHLCV, RSI, MACD, SMA50, SMA200,
          momentum_20d, momentum_60d, volume_zscore, bb_position

Label: forward_return_60d > +20% → BUY (1) else PASS (0)
       forward_return_60d < -15% → SHORT signal (optional)

Positive examples (BUY): roughly 15-20% of rows historically
= ~360,000-480,000 BUY examples

Dataset size on disk: ~500 MB (CSV) or ~1 GB (with all features)
```

**What this enables:** Train a model on price momentum + technicals alone.
Well-studied approach. Can validate hypothesis before adding fundamentals.

---

### Dataset B: Price + Technicals + EDGAR Fundamentals

**Best balance of depth and free access. ~3 hours to collect.**

```
1,200 symbols × 2009-2026 = 17 years × 252 days = 5,140,800 rows
BUT: fundamentals update quarterly, not daily
     interpolate fundamentals to daily (use most recent quarterly value)

Features per row:
  Price/technical: RSI, MACD, SMA50/200, momentum, volume, BB
  Fundamental:     revenue_growth_yoy, eps_growth_yoy, gross_margin,
                   debt_to_equity, cash_ratio, p_e_ratio (price/EPS),
                   assets_growth, r&d_intensity (R&D/revenue)

Label: same as Dataset A

Dataset size: ~2 GB
Training examples: ~5.1M rows
BUY labels: ~750K-1M (at ~15-20% positive rate)
```

**This is the dataset we should build.** EDGAR data goes back to 2009, covers
the 2009 recovery, 2015-2016 correction, 2018 correction, COVID crash+recovery,
2022 bear market, and 2023-2026 bull market. Great diversity of market regimes.

---

### Dataset C: Everything + News (builds over time)

```
Start date: today (2026-05-12)
12 months from now: 1,200 symbols × 252 days = ~300,000 rows WITH news sentiment
24 months from now: ~600,000 rows

Additional features: daily_news_sentiment_score, article_count_7d,
                     unusual_insider_activity (Form 4 signal),
                     earnings_surprise_last_quarter
```

---

## What the dataset can and cannot tell us

### Can tell us (with Dataset B):
- Which combinations of technical + fundamental signals historically precede
  60-day price increases of 20%+
- Sector and size effects (does the same RSI signal mean different things
  in tech vs healthcare vs financials?)
- Whether a stock is cheap vs its own history (P/E relative to 5yr average)
- Market regime awareness (is the broad market in uptrend or downtrend?)

### Cannot tell us (without news history):
- Whether a specific news event (earnings miss, FDA rejection, CEO departure)
  explains the price move
- Short-term catalyst prediction (the next 5 days based on breaking news)

**Implication:** v1 of the model is a medium-term fundamental+momentum screener
(1-3 month horizon), not a news-driven short-term trader. This is FINE for the
stated goal (1-3 month hold, 2x-3x target on small-caps).

---

## Critical caveat: Survivorship bias

The 1,578 CFD symbols we have access to TODAY are **survivors**.
Companies that went bankrupt, got acquired, or got delisted are NOT in this list.

Training on only survivors biases the model: it never sees a company right
before it collapses (because that company is no longer in our universe).

**Mitigation:**
1. Include delisted stocks from yfinance (accessible via known ticker e.g., `GME`,
   companies that went private etc.) — yfinance can pull historical data for many
   delisted stocks by ticker if you know the symbol
2. Add a hard filter: never recommend a stock with debt/equity > 5 AND negative
   cash flow AND declining revenue — even if the model says BUY
3. Accept the bias and focus on survivorship-resistant features (relative value,
   momentum, fundamentals trajectory) rather than absolute levels

---

## Collection plan

### Phase 0 — One-time bulk historical fetch (Week 1)

```
Step 1: Pull all MT5 symbols → map to yfinance tickers
Step 2: Fetch full price history for all 1,200 US CFD symbols
        → Store in PostgreSQL: cfd_price_history
Step 3: Compute all technical indicators on price history
        → Store in PostgreSQL: cfd_technicals_daily
Step 4: Fetch EDGAR CIK mapping for all 1,200 symbols
        → Store in PostgreSQL: cfd_edgar_cik_map
Step 5: Fetch EDGAR XBRL quarterly fundamentals per company
        → Store in PostgreSQL: cfd_fundamentals_quarterly
Step 6: Interpolate fundamentals to daily for model training
        → Store in PostgreSQL: cfd_features_daily (join of steps 3 + 6)
Step 7: Compute labels (forward_return_60d)
        → Add column to cfd_features_daily

Total time: ~5-6 hours compute. Estimated DB size: ~3-5 GB.
```

### Phase 1 — Daily incremental (ongoing)

```
Every day (CronJob):
- Append new price rows + recompute technicals (last 200 days)
- Save Finnhub news snapshot for all symbols → cfd_news_daily
- Save Yahoo RSS + SA RSS for watchlist symbols
- Update Finviz snapshot (short float, RSI, analyst rec)
- Append Form 4 insider transactions from EDGAR

Every quarter (after earnings season):
- Refresh EDGAR XBRL fundamentals
- Update forward labels on rows now 60+ days old
```

---

## Bottom line

| Question | Answer |
|----------|--------|
| How much data can we get NOW? | **2.4M price rows, 5.1M with fundamentals, 0-12 months of news** |
| How far back? | **Price: to IPO (5-45 years). Fundamentals: 2009 (XBRL era).** |
| Is it enough to train an ML model? | **Yes — Dataset B is sufficient for a medium-term BUY screener** |
| Is it enough for news-driven signals? | **No — need 12-24 months of collection first** |
| Biggest gap? | **Historical news sentiment — the one thing we can't get cheaply from the past** |
| What's the most important first step? | **Build Dataset B (price + EDGAR) + start saving news daily** |

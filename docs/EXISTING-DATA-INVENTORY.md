# Existing Data Inventory — PostgreSQL at 10.0.0.5

*Created: 2026-05-12 | Audited live against the actual database*

---

## Server: 10.0.0.5:30432 (NodePort from k8s `database` namespace)
## Access: `ssh rla@10.0.0.5` + kubectl exec into `postgresql-trading-6cdbc5f565-*`

22 databases found. Relevant ones for CFD research:

---

## Database: `ai_model` — the news-sentiment pipeline store

### Table: `market_events` — **17,653 rows | 13 MB**

The most useful existing dataset. Geopolitical and macro news events
already classified by Gemma4/political-monitor with relevance scoring.

| Field | What |
|-------|------|
| `event_date` | Date of the event |
| `title` | Headline |
| `source` | News source (CNBC, BBC, NYT, MarketWatch, TASS, etc.) |
| `relevance` | CRITICAL / HIGH / MEDIUM / LOW / NOISE / UNKNOWN |
| `confidence` | 0.00–1.00 |
| `market_direction` | BULLISH / BEARISH / NEUTRAL / MIXED |
| `urgency` | IMMEDIATE / TODAY / THIS_WEEK / LOW |
| `affected_forex_pairs` | e.g. `{EURUSD, USDJPY}` |
| `affected_regions` | e.g. `{US, EU, MIDDLE_EAST}` |
| `impact_score` | 0.00–1.00 |
| `tags` | Topic labels |
| `raw_text` | Full article text |
| `source_url` | Original article URL |
| `reasoning` | Gemma4/LLM reasoning for classification |

**Date range:** 2013-07-14 → 2026-05-13 (but bulk is 2026: 17,385 events)
**CRITICAL/HIGH events:** 1,363
**Sources (top 10):** TASS (3,573), CNA (2,033), TheHill (1,656), AlJazeera (1,348),
MiddleEastEye (1,185), NHK (1,150), Euronews (1,145), France24 (996),
NYTimes (960), CNBC (959), MarketWatch (808), BBC (676)

**For CFD research:** Macro/geopolitical context. Use to score "is market
environment favourable for stocks right now?" — sector-level signal.
Already classified. 0 additional collection cost.

**SQL to query:**
```sql
SELECT event_date, title, source, relevance, market_direction, impact_score, affected_regions
FROM market_events
WHERE relevance IN ('CRITICAL','HIGH')
  AND event_date >= CURRENT_DATE - INTERVAL '30 days'
ORDER BY impact_score DESC NULLS LAST;
```

---

### Table: `economic_events` — **8,300 rows | 7.4 MB**

ForexFactory economic calendar data. Every high/medium/low impact macro
event with actual vs forecast comparison and a sentiment score.

| Field | What |
|-------|------|
| `timestamp` | Event datetime |
| `currency` | Affected currency (USD, EUR, GBP, JPY, CAD, AUD, CHF, CNY, NZD, CHF) |
| `event_name` | "Non-Farm Employment Change", "CPI m/m", "Fed Rate Decision" etc. |
| `impact` | High / Medium / Low / Holiday |
| `actual` | Released value |
| `forecast` | Expected value |
| `previous` | Prior period value |
| `sentiment_score` | 0.0 → positive, negative → bearish |

**Date range:** 2021-01-02 → 2026-05-12
**Total events:** 8,300 | High-impact: 1,333 | Unique event types: 425 currencies: 10

**For CFD research:** Macro timing signal. Rising rates = headwind for growth stocks.
Strong employment = bullish for consumer stocks. CPI surprises = risk-off.
Use as background feature for all stock scores.

**SQL to query:**
```sql
SELECT currency, event_name, actual, forecast, sentiment_score, timestamp
FROM economic_events
WHERE impact = 'High'
  AND currency = 'USD'
  AND timestamp >= CURRENT_DATE - INTERVAL '90 days'
ORDER BY timestamp DESC;
```

---

### Table: `reddit_posts` — **20,321 rows | 17 MB**

Reddit posts collected by the news-sentiment symbol_monitor.
14 subreddits, spanning Nov 2022 – May 2026. All have sentiment scores.

| Subreddit | Posts | Date range |
|-----------|-------|-----------|
| r/wallstreetbets | 4,211 | Nov 2025 – May 2026 |
| r/Silverbugs | 3,110 | Jan 2026 – May 2026 |
| r/Economics | 2,696 | Sep 2024 – May 2026 |
| r/Gold | 2,613 | Jan 2026 – May 2026 |
| r/Bitcoin | 2,279 | Oct 2025 – May 2026 |
| r/Forex | 2,250 | Nov 2025 – May 2026 |
| r/CryptoCurrency | 2,202 | Jan 2026 – May 2026 |
| r/Commodities | 496 | Jun 2025 – May 2026 |
| r/stocks | 50 | Sep 2025 – Nov 2025 |
| Other (forex_trades, investing, options, finance) | 114 | 2024–2025 |

**Schema:** `reddit_id, subreddit, title, body, url, score, num_comments,
flair, timestamp, sentiment_score, symbols[], symbol_sentiments{}`

**Stock symbol coverage:** Very limited. Only a handful of stock mentions
(NVDA×1, JPM×1, WMT×1, TGT×1) vs hundreds of forex/crypto mentions.
The collection was **configured for forex symbols, not CFD stocks.**

**For CFD research:**
- r/wallstreetbets posts ARE useful — WSB discusses individual stocks
- r/Economics posts give macro sentiment
- **To expand:** add `r/stocks`, `r/investing`, `r/ValueInvesting`,
  `r/SecurityAnalysis` to the news-sentiment scraper configuration.
  All the infrastructure is already there — just change which subreddits are scraped.

---

### Table: `model_chats` — **53,233 rows | 28 MB** (largest table)

LLM decision logs: symbol, decision (BUY/SELL/HOLD), confidence, raw data.
**Only covers Dec 3–12, 2025 (9 days).** All rows have `symbol = NULL`.
This appears to be forex trading model decisions from a specific experiment,
not news content.

**For CFD research:** Not directly useful. The decision-logging infrastructure
exists and can be reused.

---

## Database: `markets` — Forex OHLCV candle archive

**328 tables.** Structure: one table per forex pair per timeframe (e.g. `eurusd_h1_rates`).

Pairs covered: EURUSD, GBPUSD, USDJPY, USDCHF, USDCAD, EURCAD, EURGBP,
EURJPY, NZDUSD, GBPJPY, and more.

Timeframes: H1 and M30 for most pairs.

**Date range (EURUSD H1):** 2009-12-13 → 2026-05-12 — **16+ years of hourly bars**
Format: `rate_time` (unix bigint), `open`, `high`, `low`, `close`

**For CFD research:** Forex candle data — not stock data. Useful for:
- Sector context (USD strength → USD-priced commodities/stocks impact)
- Correlation analysis (AUDUSD tracks commodity stocks)
- The infrastructure pattern is reusable for stock OHLC storage

---

## Database: `tradingsys` — MT5 OHLC data (direct from broker)

4 tables: `ohlc`, `market_config`, `tick_config`, `tick_data`

**`ohlc` table — 59 MB (largest)**

Columns: `symbol, timeframe_minutes, time_unix, time_utc, open, high, low, close, tick_volume, spread, real_volume`

| Symbol | Timeframe | Bars | From | To |
|--------|-----------|------|------|----|
| EURUSD | D1 (1440 min) | 15,543 | **1971-01-02** | 2025-11-20 |
| EURUSD | H1 (60 min) | 50,000 | 2017-10-24 | 2025-11-21 |
| EURUSD | M5 (5 min) | 50,000 | 2025-03-24 | 2025-11-21 |
| EURUSD | M1 (1 min) | 50,000 | 2025-10-05 | 2025-11-21 |
| GBPUSD | H1 | 50,000 | 2017-10-25 | 2025-11-21 |
| USDJPY | H1 | 50,000 | 2017-10-23 | 2025-11-21 |

**Note:** Only forex pairs currently. Daily data goes back to 1971!
**For CFD research:** Schema is the model for stock OHLC storage. The 1971 daily
forex data is a useful baseline for macro context over 50 years.

---

## Database: `dap` — DAP engine database

The active platform database. Contains pipeline definitions, runs, agents.
This is where CFD research pipeline runs and results will be stored.

---

## Other databases (not news-relevant)

| Database | Purpose |
|----------|---------|
| `cortex_project` | Cortex pipeline (archived, migrated to dap) |
| `examtopics` | ExamTopics web app |
| `langfuse` | LLM observability (empty — never configured) |
| `mlflow` | ML experiment tracking |
| `optuna` | Hyperparameter tuning |
| `mt5_panel` | MT5 dashboard |
| `lagoboard` | Lagoboard app |
| `speacher` | Speech-to-text app |
| `frontend_trading` | Trading frontend |

---

## What exists that helps CFD research — summary

| Dataset | Rows | Value for CFD | Effort to use |
|---------|------|--------------|---------------|
| `market_events` (macro news, classified) | 17,653 | HIGH — macro context, already classified | Zero — just query |
| `economic_events` (ForexFactory) | 8,300 | HIGH — macro timing (rates, CPI, employment) | Zero — just query |
| `reddit_posts` (WSB + forex subs) | 20,321 | MEDIUM — WSB has some stocks, forex gives macro | Low — extend scraper to stock subs |
| `markets` OHLCV (forex, H1, 16yr) | ~5M bars | LOW — forex only, schema is reusable | None |
| `tradingsys` OHLC (forex/MT5, to 1971) | ~350K bars | LOW — forex only | None |

## What does NOT exist yet (needs to be built)

- ❌ Company-specific CFD stock news
- ❌ Stock-focused Reddit posts (r/stocks, r/ValueInvesting, r/SecurityAnalysis)
- ❌ Earnings call transcripts
- ❌ Stock OHLCV historical data
- ❌ Fundamental/financial statement data per stock
- ❌ Short interest, institutional ownership per stock

## Recommended actions

1. **Add stock subreddits to news-sentiment scraper** (1 line config change):
   Add `r/stocks`, `r/investing`, `r/ValueInvesting`, `r/SecurityAnalysis`
   to the PRAW scraper config. Data starts flowing into `reddit_posts` immediately.

2. **Use `market_events` as macro context feature** — already classified, 17K rows,
   free to use. Feed into the stock scoring model as "macro environment score".

3. **Use `economic_events` as macro timing signal** — 8,300 rows, Fed decisions,
   CPI, employment — direct impact on stock market direction.

4. **Start Finnhub daily collection for CFD stocks** — store into a new
   `cfd_news` table in `ai_model`. Reuses the Finnhub key already in .env.

5. **Fix collation warnings** on `tradingsys` and `langfuse` databases:
   ```sql
   ALTER DATABASE tradingsys REFRESH COLLATION VERSION;
   ALTER DATABASE langfuse REFRESH COLLATION VERSION;
   ```

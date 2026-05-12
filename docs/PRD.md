# CFD Research System — Product Requirements Document

*Created: 2026-05-12 | Status: DRAFT*

---

## Problem Statement

We have access to 1,578 CFD stocks across all major exchanges via the MT5 gateway at
`10.0.0.1:8003`. The question on every position is the same: **BUY or PASS?**

Two distinct strategies need different answers:

- **Small-cap hunting**: Find cheap, overlooked stocks (< $20) with 2×–3× upside.
  Low risk per position because the entry cost is low. Diversify across 10–20 picks.
- **Large-cap conviction**: Confirm that expensive but reliable names (AAPL, NVDA, AMZN)
  are still worth holding. Requires reading macro + sector, not just the stock.

Both require the same raw inputs — fundamentals, news sentiment, sector health,
technicals — but weight them differently.

---

## Goals

1. **Automated research pipeline**: Given a symbol (e.g. `SOFI`, `RKLB`, `NVDA`),
   produce a structured one-page research report within 5 minutes.
2. **BUY / PASS decision**: A scored recommendation with confidence and rationale.
3. **Dataset accumulation**: Every run is stored. Over 3–6 months we have labeled
   outcomes (predicted vs actual price) to train or calibrate the model.
4. **Human-in-the-loop gate**: Before any position, a human sees the full report
   and approves or rejects. No automatic trading — research only.
5. **Sector sweep**: Run the pipeline across an entire sector or watchlist overnight.

---

## Non-Goals (this version)

- Automatic order execution via MT5.
- Real-time tick data processing.
- Options, futures, or leveraged CFD strategies.
- Multi-portfolio management.

---

## User Stories

**US-1** — Symbol research on demand
> As a trader, I run `research SOFI` and within 5 minutes get a structured report
> covering fundamentals, recent news, sector health, technicals, and a BUY/PASS score.

**US-2** — Sector sweep
> As a trader, I trigger a sweep of all US small-cap tech CFDs (< $20, market cap
> < $2B) overnight. In the morning I see a ranked list sorted by score, with the
> top 10 candidates highlighted.

**US-3** — Historical validation
> As a trader, I can look at past BUY calls from 90 days ago and see what actually
> happened to the price, letting me calibrate whether the model's scoring is working.

**US-4** — Large-cap conviction check
> As a trader, I run a conviction report on NVDA before adding to my position.
> The report shows the last 3 months of news, institutional activity, earnings trend,
> and a HOLD / ADD / REDUCE recommendation.

---

## Scoring Model (v1)

A weighted sum over five dimensions. All inputs normalised 0.0–1.0.

```
score = (
  0.30 × fundamentals_score   # revenue growth YoY, P/S vs sector, debt/equity
  0.20 × news_sentiment_score # 7-day rolling from news-sentiment pipeline
  0.20 × sector_momentum      # sector ETF 20-day trend + breadth
  0.20 × technicals_score     # RSI, MACD signal, price vs 50/200 SMA
  0.10 × risk_score           # inverse: high short interest, low float = penalty
)

BUY_THRESHOLD = 0.65   # small-cap
BUY_THRESHOLD = 0.70   # large-cap (higher bar)
```

Output:
```json
{
  "symbol": "SOFI",
  "date": "2026-05-12",
  "strategy": "small-cap",
  "score": 0.71,
  "decision": "BUY",
  "confidence": "HIGH",
  "fundamentals": 0.75,
  "news_sentiment": 0.68,
  "sector_momentum": 0.72,
  "technicals": 0.65,
  "risk": 0.78,
  "rationale": "...",
  "sources": ["yfinance", "news-sentiment-api", "finnhub"]
}
```

---

## Data Sources

| Source | What | How | Rate limit |
|--------|------|-----|-----------|
| MT5 gateway `10.0.0.1:8003` | Symbol list, current price | REST | None |
| yfinance | Fundamentals, price history, earnings | Python lib | Soft (no key) |
| news-sentiment pipeline | 7-day news sentiment per symbol | HTTP `dixter-pc:PORT` | None (local) |
| Finnhub API | Real-time news, insider transactions, earnings | REST (key in .env) | 60/min free |
| FRED API | Macro indicators (rates, inflation, GDP) | REST (key in .env) | 120/min |
| Alpha Vantage or yfinance | Technical indicators (RSI, MACD, SMA) | Python | Soft |
| Finviz scrape | Short interest, float, analyst ratings | HTTP scrape | Respectful |

---

## LLM Processing

| Task | Model | Why |
|------|-------|-----|
| News synthesis + rationale | Gemma4:e2b via Ollama (dixter-pc) | Free, local, ~100s per call |
| Fundamentals analysis | Gemma4:e2b or DeepSeek API | DeepSeek faster for structured JSON |
| Conviction report (large-cap) | claude -p bridge (`:3580`) | Higher quality for complex reasoning |
| Sector context summary | Gemma4:e2b | Sufficient for sector-level analysis |

Fallback chain: claude-p bridge → DeepSeek API → Gemma4 local.

---

## Output Artefacts

1. **Research report** (Markdown) — stored in PostgreSQL `ai_model.cfd_research_runs`
2. **Score record** (JSON) — stored for historical tracking
3. **Decision log** — all BUY/PASS decisions with timestamp, score, actual outcome (filled in later)
4. **Dashboard view** — visible in dap's Next.js UI at `localhost:3000`

---

## Acceptance Criteria

- [ ] `research SOFI` completes in < 5 minutes and returns a structured report
- [ ] BUY/PASS score is reproducible (same inputs → same score ± 0.02)
- [ ] All runs persisted to DB with full input snapshot
- [ ] Sector sweep of 50 symbols completes overnight (< 8 hours)
- [ ] Historical lookup: given a past BUY call, show actual 30/60/90 day return
- [ ] Human gate works: dashboard shows pending decisions, approve/reject persisted

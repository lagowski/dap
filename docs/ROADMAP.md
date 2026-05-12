# CFD Research System — Roadmap

*Created: 2026-05-12 | Status: DRAFT*

---

## Guiding principle

Build the simplest thing that gives a BUY/PASS on a single symbol first.
Add breadth (sector sweeps, historical tracking) after the single-symbol
path is working and trustworthy.

---

## Etapa 0 — Foundation (Week 1)

**Goal:** DB schema + symbol list + prove we can fetch the data.

### 0.1 — Database schema

Create tables in PostgreSQL at `10.0.0.5` (database: `ai_model`):

```sql
-- Research runs: one row per symbol per date
CREATE TABLE cfd_research_runs (
  id            SERIAL PRIMARY KEY,
  symbol        TEXT NOT NULL,
  run_date      DATE NOT NULL,
  strategy      TEXT CHECK (strategy IN ('small-cap', 'large-cap')),
  score         FLOAT,
  decision      TEXT CHECK (decision IN ('BUY', 'PASS', 'HOLD', 'REDUCE')),
  confidence    TEXT CHECK (confidence IN ('HIGH', 'MEDIUM', 'LOW')),
  fundamentals  FLOAT,
  news_sentiment FLOAT,
  sector_momentum FLOAT,
  technicals    FLOAT,
  risk          FLOAT,
  rationale     TEXT,
  raw_inputs    JSONB,   -- full snapshot of all fetched data
  report_md     TEXT,    -- full markdown report
  dap_run_id    TEXT,    -- links to dap run for audit trail
  created_at    TIMESTAMPTZ DEFAULT now()
);

-- Outcome tracking: fill in actual price change after 30/60/90 days
CREATE TABLE cfd_outcomes (
  id              SERIAL PRIMARY KEY,
  research_run_id INT REFERENCES cfd_research_runs(id),
  price_at_call   FLOAT,
  price_30d       FLOAT,
  price_60d       FLOAT,
  price_90d       FLOAT,
  return_30d      FLOAT,  -- (price_30d - price_at_call) / price_at_call
  return_60d      FLOAT,
  return_90d      FLOAT,
  filled_at       TIMESTAMPTZ
);

-- Watchlists: user-defined symbol groups
CREATE TABLE cfd_watchlists (
  id          SERIAL PRIMARY KEY,
  name        TEXT NOT NULL,
  symbols     TEXT[],   -- e.g. ['SOFI', 'RKLB', 'PLTR']
  strategy    TEXT,
  created_at  TIMESTAMPTZ DEFAULT now()
);
```

### 0.2 — Symbol catalogue

Pull all CFDs from MT5 gateway and store locally:

```bash
curl -s http://10.0.0.1:8003/api/market/symbols \
  | python3 -c "import json,sys; d=json.load(sys.stdin); \
    stocks = [s for s in d['symbols'] if s.get('asset_class') == 'CFD_STOCK']; \
    print(f'{len(stocks)} stocks'); [print(s['name'], s.get('description','')) for s in stocks[:10]]"
```

Store the full catalogue in `cfd_symbols` table. Re-sync weekly.

### 0.3 — Data fetch proof-of-concept

Write `fetch_symbol.py` — given a symbol, fetch and print:
- Price, market cap, P/E, revenue growth (yfinance)
- RSI-14, MACD (yfinance or ta-lib)
- Last 5 news headlines (Finnhub)
- Sector ETF 20-day return

Target: < 30 seconds for all data combined.

---

## Etapa 1 — Single-symbol pipeline in dap (Week 2–3)

**Goal:** `research SOFI` → full report via dap pipeline.

### 1.1 — Create `cfd-research` pipeline in dap

Pipeline DAG with 6 nodes:

```
fetch_fundamentals
      │
fetch_news_sentiment ──┐
      │                │
fetch_technicals        │
      │                ├──▶ score_and_decide ──▶ write_report
fetch_sector           │
      │                │
[fetch_risk] ─────────┘
```

Node specs:

| Node | Runtime adapter | LLM | Output |
|------|----------------|-----|--------|
| `fetch_fundamentals` | `python-func` | None | JSON: revenue_growth, pe_ratio, debt_equity, market_cap, float |
| `fetch_news_sentiment` | `http` → news-sentiment API | None | JSON: 7-day sentiment score per symbol |
| `fetch_technicals` | `python-func` | None | JSON: RSI, MACD_signal, price_vs_50sma, price_vs_200sma |
| `fetch_sector` | `python-func` | None | JSON: sector ETF 20d return, sector breadth |
| `score_and_decide` | `api-call` (DeepSeek/Gemma4) | YES | JSON: score, decision, confidence, rationale |
| `write_report` | `python-func` | None | Markdown report + DB write |

### 1.2 — news-sentiment HTTP bridge

Expose a `/api/sentiment/{symbol}` endpoint from the news-sentiment container
so dap can call it:

```
GET http://dixter-pc:PORT/api/sentiment/SOFI
→ { "symbol": "SOFI", "score": 0.68, "window_days": 7, "articles": 12 }
```

news-sentiment already has the data in PostgreSQL. This is a 20-line FastAPI route.

### 1.3 — Gemma4 prompt for `score_and_decide`

The node receives all fetched data as JSON and calls Gemma4 via Ollama:

```
You are a financial research analyst. Given this data for {symbol}, 
score each dimension 0.0–1.0 and explain your reasoning.

STRATEGY: {strategy}  (small-cap: focus on growth potential and risk;
                        large-cap: focus on stability and sector position)

DATA:
{json_inputs}

Respond with ONLY valid JSON matching this schema:
{
  "fundamentals": float,
  "news_sentiment": float,
  "sector_momentum": float,
  "technicals": float,
  "risk": float,
  "rationale": "2-3 sentence summary",
  "key_risks": ["risk1", "risk2"],
  "key_catalysts": ["catalyst1", "catalyst2"]
}
```

For large-cap conviction reports: escalate to `claude -p bridge` at `:3580` for
richer reasoning. Add a `--large-cap` flag to the pipeline trigger.

### 1.4 — Human gate (optional on first version)

dap supports `interrupt_before` on any node. Add a gate before `write_report`:
the dap dashboard shows the draft report and score; the trader approves or edits.

---

## Etapa 2 — Sector sweep (Week 4)

**Goal:** Run overnight sweep across a watchlist or sector, wake up to ranked list.

### 2.1 — Watchlist management

CLI: `dap project run cfd-sweep --watchlist small-cap-tech`

A sweep pipeline runs `cfd-research` in parallel for each symbol in the watchlist,
respects rate limits (yfinance: 1 req/sec, Finnhub: 60/min).

### 2.2 — Ranking dashboard

After sweep completes, a summary view in dap shows:

| Rank | Symbol | Score | Decision | Sector | Price | Market Cap |
|------|--------|-------|----------|--------|-------|-----------|
| 1    | RKLB   | 0.81  | BUY      | Space  | $8.20 | $3.8B     |
| 2    | SOFI   | 0.74  | BUY      | Fintech| $7.50 | $8.1B     |
| ...  | ...    | ...   | ...      | ...    | ...   | ...       |

### 2.3 — Scheduled sweeps via k8s CronJob

Deploy a k8s CronJob in the `trading` namespace that triggers the sweep:
- **Weekly full sweep**: all 1,578 CFD stocks (Saturday 02:00 UTC)
- **Daily watchlist sweep**: user-defined watchlists (Mon–Fri 06:00 UTC)
- **Earnings sweep**: symbols with earnings in next 7 days (Sunday 20:00 UTC)

---

## Etapa 3 — Historical tracking & model calibration (Month 2–3)

**Goal:** Know if the model's BUY calls actually make money.

### 3.1 — Outcome filler CronJob

Every day, for each `cfd_research_runs` row where decision = 'BUY' and
the run_date was 30/60/90 days ago, fetch the current price and fill in
`cfd_outcomes`. This requires no manual work.

### 3.2 — Calibration dashboard

A simple report: "Of my last 50 BUY calls, 30 are up, 20 are down. Average
return at 60 days: +12.3%. Sector breakdown shows tech picks outperform
by 8 percentage points vs industrials."

### 3.3 — Weight tuning

Once we have 50+ labeled outcomes, use `scipy.optimize` or manual inspection
to retune the 5 weights in the scoring formula. This is the prototype RL step —
gradient-free optimisation of the weights against realised returns.

---

## Etapa 4 — RL / ML model (Month 4–6)

**Goal:** Replace the hand-tuned weighted sum with a trained model.

At this point we have 200–500 labeled research runs. Options:

- **Gradient-boosted tree** (XGBoost/LightGBM) — fast to train, very interpretable.
  Features: the 5 scoring dimensions + derived features (sector, market cap bucket,
  earnings proximity). Label: return_60d > 10% → BUY.
- **Simple RL** (Q-learning or PPO via Stable-Baselines3) — state = research features,
  action = BUY/PASS, reward = 60-day return. Requires more data.

Recommendation: start with XGBoost (week 1 of Etapa 4), move to RL later.

---

## Resource allocation

| Resource | Use |
|----------|-----|
| dixter-pc Gemma4:e2b Ollama | Primary LLM for all analysis nodes |
| claude -p bridge `:3580` | Large-cap conviction reports (fallback) |
| DeepSeek API | Fast structured JSON extraction (fallback when Gemma4 slow) |
| PostgreSQL 10.0.0.5 ai_model | Research runs, outcomes, watchlists |
| MT5 gateway 10.0.0.1:8003 | Symbol catalogue, current prices |
| news-sentiment pipeline | 7-day news sentiment per symbol |
| dap engine + dashboard | Pipeline orchestration, run history, human gates |
| k8s trading namespace | Scheduled sweeps via CronJob |
| Finnhub API key (in .env) | News, insider transactions, earnings dates |
| FRED API key (in .env) | Macro indicators |

---

## What NOT to build now

- Real-time streaming data processing
- Automated order execution
- Portfolio-level risk management
- Multi-user / multi-portfolio support
- Options or derivatives analysis

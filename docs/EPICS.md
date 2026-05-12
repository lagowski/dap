# CFD Research System — Epics & Work Breakdown

*Created: 2026-05-12*

---

## Epic 0 — Foundation (Etapa 0, Week 1)
**Outcome:** Database ready, symbol catalogue loaded, data fetch verified.

| # | Task | Owner | Notes |
|---|------|-------|-------|
| 0.1 | Write DB migration for `cfd_symbols`, `cfd_research_runs`, `cfd_outcomes`, `cfd_watchlists` | Agent | See schema in ROADMAP.md |
| 0.2 | Run migration on PostgreSQL 10.0.0.5 (ai_model DB) | Human | `kubectl exec -n database postgresql-trading-... -- psql` |
| 0.3 | Write `scripts/sync_symbols.py` — pull all CFD symbols from MT5 and upsert to `cfd_symbols` | Agent | Runs once weekly |
| 0.4 | Write `scripts/fetch_fundamentals.py` — yfinance pull for one symbol | Agent | Test with SOFI, NVDA |
| 0.5 | Write `scripts/fetch_technicals.py` — RSI-14, MACD, 50/200 SMA | Agent | Use `ta` or `pandas_ta` |
| 0.6 | Verify Finnhub API key works and fetch 5 headlines for SOFI | Agent | Key in .env: `FINNHUB_API_KEY` |
| 0.7 | Write `scripts/test_full_fetch.py` — run all fetches for one symbol, print result | Agent | Target: < 30s |

**Done when:** `python test_full_fetch.py SOFI` prints all data fields without error.

---

## Epic 1 — Single-symbol pipeline in dap (Etapa 1, Week 2–3)
**Outcome:** `dap project run cfd-research --symbol SOFI` produces a BUY/PASS report.

| # | Task | Owner | Notes |
|---|------|-------|-------|
| 1.1 | Create `packages/cfd` in rafeekpro/dap monorepo | Agent | Mirror `packages/cortex` structure |
| 1.2 | Implement `fetch_fundamentals` node (python-func adapter) | Agent | Wraps `scripts/fetch_fundamentals.py` |
| 1.3 | Implement `fetch_news_sentiment` node (http adapter) | Agent | Calls news-sentiment API |
| 1.4 | Add `/api/sentiment/{symbol}` route to news-sentiment container | Agent | 20-line FastAPI route + DB query |
| 1.5 | Implement `fetch_technicals` node (python-func adapter) | Agent | Wraps `scripts/fetch_technicals.py` |
| 1.6 | Implement `fetch_sector` node (python-func adapter) | Agent | Sector ETF 20-day return via yfinance |
| 1.7 | Implement `score_and_decide` node (api-call adapter, Gemma4) | Agent | See prompt in ARCHITECTURE.md |
| 1.8 | Implement `write_report` node (python-func adapter) | Agent | Markdown generation + DB insert |
| 1.9 | Write `cfd-research.pipeline-bundle.json` | Agent | DAG definition for dap |
| 1.10 | Register pipeline + project in dap | Human | Via dashboard or `dap init` |
| 1.11 | Add `interrupt_before=write_report` human gate | Agent | Edit pipeline bundle |
| 1.12 | End-to-end smoke test: `dap project run cfd-research --symbol SOFI` | Human | Approve gate in dashboard |

**Done when:** Full report for SOFI stored in `cfd_research_runs` with all 5 dimension scores.

---

## Epic 2 — LLM quality & routing (Etapa 1 hardening)
**Outcome:** Reliable LLM responses, fallback chain works.

| # | Task | Owner | Notes |
|---|------|-------|-------|
| 2.1 | Test Gemma4 prompt for structured JSON output (score_and_decide) | Agent | Verify no hallucinated fields |
| 2.2 | Add JSON schema validation to `score_and_decide` output | Agent | Retry once if validation fails |
| 2.3 | Add DeepSeek API fallback when Gemma4 > 120s | Agent | DeepSeek key in .env |
| 2.4 | Add claude-p bridge integration for `--strategy large-cap` | Agent | HTTP call to `:3580` |
| 2.5 | Benchmark: compare Gemma4 vs DeepSeek vs claude-p on 5 test symbols | Human | Record scores + time |

**Done when:** Routing logic working, < 5 min per symbol on DeepSeek path.

---

## Epic 3 — Sector sweep (Etapa 2, Week 4)
**Outcome:** Overnight sweep of 50+ symbols with ranked output.

| # | Task | Owner | Notes |
|---|------|-------|-------|
| 3.1 | Create `cfd-sweep` pipeline in dap (parallel fan-out over watchlist) | Agent | |
| 3.2 | Add rate limiting to data fetches (yfinance 1/sec, Finnhub 60/min) | Agent | `asyncio.Semaphore` |
| 3.3 | Add `cfd_watchlists` CRUD to dap dashboard or via CLI | Agent | Simple UI or just DB inserts |
| 3.4 | Write `scripts/create_watchlists.py` — create initial watchlists | Human | small-cap-tech, small-cap-fintech, large-cap |
| 3.5 | Post-sweep summary: ranked list query + markdown output | Agent | `SELECT * FROM cfd_research_runs WHERE run_date = today ORDER BY score DESC` |
| 3.6 | k8s CronJob for weekly full sweep | Agent | YAML in `trading` namespace |
| 3.7 | k8s CronJob for daily watchlist sweep | Agent | Mon–Fri 06:00 UTC |

**Done when:** Saturday morning shows a ranked list of 50+ stocks in dap dashboard.

---

## Epic 4 — Historical tracking (Etapa 3, Month 2)
**Outcome:** Know if BUY calls are making money.

| # | Task | Owner | Notes |
|---|------|-------|-------|
| 4.1 | Write `scripts/fill_outcomes.py` — fetch 30/60/90d prices for past BUY calls | Agent | Run daily as CronJob |
| 4.2 | k8s CronJob: daily outcome filler | Agent | `trading` namespace |
| 4.3 | Calibration report query: win rate, avg return by sector/strategy | Agent | SQL + simple markdown output |
| 4.4 | Dashboard panel: "My track record" — past 50 BUY calls with outcomes | Agent | Next.js component in dap dashboard |

**Done when:** 30-day return available for all BUY calls older than 30 days.

---

## Epic 5 — Model calibration (Etapa 3, Month 3)
**Outcome:** Weights tuned against actual outcomes.

| # | Task | Owner | Notes |
|---|------|-------|-------|
| 5.1 | Export labeled dataset from DB: features + 60d return | Agent | pandas DataFrame |
| 5.2 | Run `scipy.optimize.minimize` on scoring weights (minimise negative mean return) | Agent | Simple grid search first |
| 5.3 | Update weights in scoring config | Human | Review before deploying |
| 5.4 | A/B comparison: old weights vs new weights on holdout set | Agent | |

---

## Epic 6 — ML model (Etapa 4, Month 4–6)
**Outcome:** Replace weighted sum with trained model.

| # | Task | Owner | Notes |
|---|------|-------|-------|
| 6.1 | Feature engineering: encode sector, market cap bucket, earnings proximity | Agent | |
| 6.2 | Train XGBoost on labeled dataset (target: return_60d > 10%) | Agent | |
| 6.3 | Evaluate: precision, recall, Sharpe ratio of the model's BUY calls | Agent | |
| 6.4 | Replace `score_and_decide` weighted sum with model inference | Agent | Keep LLM rationale, replace numeric score |
| 6.5 | Monitor model drift: retrain when accuracy drops > 5 percentage points | Agent | Monthly check |

---

## Key decisions to make before starting

1. **New repo or inside dap monorepo?**
   Recommendation: `packages/cfd` inside `rafeekpro/dap`. Same pattern as `packages/cortex`.
   Keeps all orchestration in one place. No new repo needed.

2. **news-sentiment API: new endpoint or direct DB query?**
   Recommendation: new FastAPI endpoint (easier to call from dap's http adapter,
   no cross-DB connection config needed).

3. **Gemma4 timeout budget?**
   For interactive use: 120s max per LLM call (fall back to DeepSeek).
   For overnight sweeps: 300s max (Gemma4 fine, no timeout needed).

4. **Human gate: always on or optional?**
   Recommendation: on by default for first 3 months while calibrating.
   Auto-approve after model is validated (Etapa 3+).

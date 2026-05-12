# CFD Research System

*Created: 2026-05-12*

A personal trading research system that produces BUY/PASS decisions on CFD stocks
by combining fundamentals, news sentiment, sector analysis, and technical indicators.

---

## Documents

| File | What it covers |
|------|----------------|
| [PRD.md](PRD.md) | Problem statement, goals, scoring model, data sources, acceptance criteria |
| [ROADMAP.md](ROADMAP.md) | 4-stage roadmap from DB setup to ML model (Etapa 0–4) |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Full system diagram, LLM routing, integration points, platform decision |
| [EPICS.md](EPICS.md) | Work breakdown into 6 epics with task-level detail and owners |

---

## One-line summary

```
MT5 symbols + yfinance + Finnhub + news-sentiment
    → dap pipeline (cfd-research)
    → Gemma4 / DeepSeek / claude-p scores each dimension
    → BUY/PASS stored in PostgreSQL
    → human approves via dap dashboard
    → 60-day outcome tracked automatically
    → model calibrated from outcomes
```

---

## Platform stack

| Component | What | Where |
|-----------|------|-------|
| dap engine | Pipeline orchestration | `rafeekpro/dap` — dixter-pc |
| dap dashboard | Run history, human gates | `localhost:3000` |
| `packages/cfd` | CFD pipeline nodes | inside dap monorepo |
| PostgreSQL | Research runs, outcomes | `10.0.0.5:30432` db `ai_model` |
| Gemma4:e2b | Local LLM analysis | Ollama on dixter-pc |
| claude -p bridge | High-quality large-cap analysis | `:3580` on dixter-pc |
| DeepSeek API | Fast structured JSON extraction | API key in .env |
| MT5 gateway | 1,578 CFD symbols, prices | `10.0.0.1:8003` |
| news-sentiment | 7-day news sentiment per symbol | Docker, dixter-pc |
| k8s trading | Scheduled sweeps (CronJob) | `10.0.0.5` cluster |

---

## First step

Read [EPICS.md](EPICS.md) → start Epic 0, task 0.1 (DB migration).

# CFD Research

BUY/PASS signal generation for CFD stocks using fundamentals, news sentiment, sector analysis, and technicals.

## What this is

A research pipeline that takes a CFD stock symbol and produces a structured investment
report with a scored BUY/PASS recommendation. Designed for 1–3 month hold periods.

Two strategies:
- **Small-cap**: Find cheap (< $20) stocks with 2×–3× upside. Low risk per position.
- **Large-cap**: Conviction checks on established names (NVDA, AAPL, AMZN).

## Universe

1,630 CFD stocks across 12 countries accessible via MT5 gateway at `10.0.0.1:8003`:

| Country | Stocks | Exchange |
|---------|--------|---------|
| 🇺🇸 US | 804 | NYSE / NASDAQ |
| 🇬🇧 UK | 171 | LSE |
| 🇫🇷 France | 141 | Euronext Paris |
| 🇩🇪 Germany | 138 | XETRA |
| 🇪🇸 Spain | 54 | BME |
| 🇸🇪🇩🇰🇫🇮 Nordics | 95 | Nasdaq Nordic |
| 🇵🇱 Poland | 45 | GPW |
| 🇳🇱🇧🇪🇵🇹 Benelux/PT | 95 | Euronext |

## Platform

Built on [rafeekpro/dap](https://github.com/rafeekpro/dap) — deterministic agent pipeline.
PostgreSQL at `10.0.0.5`. Gemma4:e2b via Ollama on dixter-pc.

## Documentation

All design documents are in [`docs/`](docs/):

| Doc | What |
|-----|------|
| [PRD.md](docs/PRD.md) | Problem statement, scoring model, acceptance criteria |
| [ROADMAP.md](docs/ROADMAP.md) | 4-stage plan from DB setup to ML model |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | System diagram, LLM routing, integration points |
| [EPICS.md](docs/EPICS.md) | 6 epics, 40+ tasks with owners |
| [DATA-SOURCES.md](docs/DATA-SOURCES.md) | All data sources tested live with results |
| [NEWS-SOURCES.md](docs/NEWS-SOURCES.md) | News sources by type, depth, rate limits |
| [NEWSROOMS-AND-REDDIT.md](docs/NEWSROOMS-AND-REDDIT.md) | Company newsrooms + Reddit scraper reuse |
| [REGULATORY-DISCLOSURES-BY-COUNTRY.md](docs/REGULATORY-DISCLOSURES-BY-COUNTRY.md) | SEC 8-K equivalents for all 12 countries |
| [EXISTING-DATA-INVENTORY.md](docs/EXISTING-DATA-INVENTORY.md) | What already exists in PostgreSQL at 10.0.0.5 |
| [DATASET-ANALYSIS.md](docs/DATASET-ANALYSIS.md) | Historical data depth and dataset size estimates |

## Getting started

See [ROADMAP.md](docs/ROADMAP.md) → start at **Epic 0, task 0.1** (DB migration).

## Status

🔴 Pre-development — documentation phase complete, implementation not started.

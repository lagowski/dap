# CFD Research System — Architecture

*Created: 2026-05-12*

---

## System overview

```
┌─────────────────────────────────────────────────────────────────────┐
│  USER (trader)                                                       │
│  dap CLI: dap project run cfd-research --symbol SOFI                │
│  dap dashboard: localhost:3000 (approve/reject, view history)       │
└───────────────────────────────┬─────────────────────────────────────┘
                                │
                                ▼
┌─────────────────────────────────────────────────────────────────────┐
│  DAP ENGINE (rafeekpro/dap) — dixter-pc                             │
│  FastAPI + LangGraph + SQLite/Postgres                              │
│  Pipeline: cfd-research                                             │
│  ┌──────────────┐ ┌──────────────┐ ┌──────────────┐                │
│  │fetch_         │ │fetch_news_   │ │fetch_        │                │
│  │fundamentals  │ │sentiment     │ │technicals    │                │
│  └──────┬───────┘ └──────┬───────┘ └──────┬───────┘                │
│         │                │                │                         │
│         └────────────────┼────────────────┘                        │
│                          ▼                                          │
│                  ┌──────────────┐                                   │
│                  │score_and_    │ ◀── Gemma4 / claude-p / DeepSeek  │
│                  │decide        │                                   │
│                  └──────┬───────┘                                   │
│                         │                                           │
│                  ┌──────▼───────┐                                   │
│                  │[HUMAN GATE]  │ ◀── dap dashboard approval        │
│                  └──────┬───────┘                                   │
│                         │                                           │
│                  ┌──────▼───────┐                                   │
│                  │write_report  │ ──▶ PostgreSQL cfd_research_runs  │
│                  └──────────────┘                                   │
└─────────────────────────────────────────────────────────────────────┘

External data fetched by pipeline nodes:

┌──────────────────┐    ┌──────────────────┐    ┌──────────────────┐
│ MT5 gateway      │    │ yfinance / ta    │    │ Finnhub API      │
│ 10.0.0.1:8003    │    │ (Python library) │    │ (key in .env)    │
│ symbol list,     │    │ fundamentals,    │    │ news, insiders,  │
│ current prices   │    │ price history,   │    │ earnings dates   │
└──────────────────┘    │ technical inds   │    └──────────────────┘
                        └──────────────────┘

┌──────────────────┐    ┌──────────────────┐    ┌──────────────────┐
│ news-sentiment   │    │ FRED API         │    │ Finviz scrape    │
│ (Docker, dixter) │    │ (key in .env)    │    │ (HTTP, polite)   │
│ /api/sentiment/  │    │ macro indicators │    │ short interest,  │
│ {symbol}         │    │ rates, inflation │    │ analyst ratings  │
└──────────────────┘    └──────────────────┘    └──────────────────┘
```

---

## LLM routing

Three models available. Routing logic in `score_and_decide` node:

```python
def get_llm(strategy: str, symbol: str) -> LLMClient:
    if strategy == "large-cap" or is_conviction_report:
        return ClaudePBridge(url="http://localhost:3580")   # highest quality
    elif os.getenv("DEEPSEEK_API_KEY"):
        return DeepSeekAPI()                                 # fast + cheap
    else:
        return OllamaClient(                                 # free, local
            url="http://192.168.1.100:11434",
            model="gemma4:e2b"
        )
```

**Claude -p bridge** is already running on dixter-pc at `:3580`. Used today by
the political-monitor for high-quality classification. Same bridge, new use case.

**Gemma4:e2b** processes at 19.5 tok/s. A 2000-token response takes ~100 seconds.
Acceptable for overnight sweeps. For interactive single-symbol research, prefer
DeepSeek (< 5 seconds) or claude-p bridge.

---

## Database design

All in PostgreSQL `10.0.0.5`, database `ai_model`.

```
cfd_symbols          — full MT5 symbol catalogue (1,578 stocks)
cfd_research_runs    — one row per symbol per research date
cfd_outcomes         — 30/60/90 day actual returns (filled by CronJob)
cfd_watchlists       — user-defined symbol groups
```

Migration files live in `dap/packages/cfd/migrations/`.

---

## Deployment

### Development (now)
```
dap engine:    docker compose up -d dap-engine   (on dixter-pc)
dap dashboard: docker compose up -d dap-dashboard
Ollama:        running natively on dixter-pc (systemd)
```

### Scheduled sweeps (Etapa 2)
```
k8s CronJob in trading namespace:
  - name: cfd-sweep-weekly
    schedule: "0 2 * * 6"    # Saturday 02:00 UTC
    command: dap project run cfd-sweep --watchlist all-cfd
```

### news-sentiment bridge
Add one FastAPI route to the news-sentiment container:
```
GET /api/sentiment/{symbol}?days=7
→ JSON: { symbol, score, article_count, window_days }
```
Mount is already volume-mounted (`./src`), so adding the route needs no rebuild.

---

## Platform decision: dap over cortex-project

| Factor | cortex-project | dap |
|--------|---------------|-----|
| Status | Read-only archive | Active development |
| Runtime adapters | claude_cli only | 7 adapters (api-call, bash, http, python-func, claude-code, gemini, codex) |
| Dashboard | None | Next.js + React Flow |
| Multi-pipeline | No | Yes |
| Scheduled runs | Manual | CronJob via k8s |
| Human gates | CLI approve | CLI + browser |

Use dap. cortex-project code lives in `packages/cortex` inside dap already.
Build `packages/cfd` as a new package in the same dap monorepo.

---

## Key integration points

### 1. MT5 gateway symbol list
```bash
# All CFD stocks
curl -s http://10.0.0.1:8003/api/market/symbols \
  | python3 -c "import json,sys; [print(s['name']) for s in json.load(sys.stdin)['symbols'] if 'STOCK' in s.get('asset_class','')]"

# Current price for a symbol
curl -s http://10.0.0.1:8003/api/market/quote/SOFI
```

### 2. news-sentiment pipeline (existing)
The news-sentiment symbol_monitor already tracks sentiment for EURUSD, BTCUSD etc.
Extend it to also track CFD stock symbols by adding them to the `symbols` config.
Then query `ai_model.sentiment_scores` table directly:
```sql
SELECT score, created_at FROM sentiment_scores
WHERE symbol = 'SOFI' AND created_at > now() - interval '7 days'
ORDER BY created_at DESC;
```

### 3. Gemma4 via Ollama
```python
import httpx
resp = httpx.post(
    "http://192.168.1.100:11434/api/generate",
    json={"model": "gemma4:e2b", "prompt": prompt, "stream": False},
    timeout=180
)
result = resp.json()["response"]
```

### 4. claude -p bridge
The bridge is already running for political-monitor. Same HTTP interface:
```python
resp = httpx.post("http://localhost:3580/ask", json={"prompt": prompt})
result = resp.json()["response"]
```

### 5. dap pipeline trigger
```bash
# Single symbol
dap project run cfd-research --symbol SOFI --strategy small-cap

# Watchlist sweep
dap project run cfd-sweep --watchlist my-watchlist

# Large-cap conviction
dap project run cfd-research --symbol NVDA --strategy large-cap
```

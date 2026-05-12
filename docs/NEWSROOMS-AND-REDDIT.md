# Company Newsrooms + Reddit Scraper

*Created: 2026-05-12 | All tested live*

---

## Part 1: Company Newsrooms

### The finding

Company newsrooms exist for large-caps but are NOT standardised. Most don't expose
a clean RSS feed. Scraping them individually at 1,578 scale is not practical.

**What was tested:**

| Company | Newsroom URL | RSS? | Result |
|---------|-------------|------|--------|
| NVIDIA | nvidianews.nvidia.com | ❌ | Returns HTML, no RSS found |
| Amazon | aboutamazon.com/news | ❌ | Returns HTML, no RSS |
| Apple | apple.com/newsroom | ⚠️ | RSS exists but 0 items returned |
| Microsoft | news.microsoft.com | ✅ | RSS works, 10 items |
| Meta | about.fb.com/news | ✅ | RSS works, 10 items |
| Google | blog.google | ✅ | RSS works, 20 items |
| Tesla | tesla.com/blog | ❌ | 404 |
| SoFi | sofi.com/press | ❌ | 403 blocked |
| Palantir | palantir.com/newsroom | ❌ | HTML only |
| Rocket Lab | rocketlabusa.com/updates | ❌ | 404 |

**PRNewswire/BusinessWire RSS**: Returns the same 20 generic articles regardless
of company filter. Not useful for targeted company research.

### The solution: SEC 8-K filings = the universal official newsroom

Every US-listed public company is legally required to file an 8-K with the SEC
for any material event: earnings releases, major contracts, executive departures,
M&A, guidance revisions, product launches. This IS the newsroom — official,
machine-readable, free, complete.

**Tested for NVIDIA (CIK 0001045810):**
```
62 8-K filings found:
  [2026-05-08] Q1 2026 Earnings
  [2026-04-27] Annual Meeting results
  [2026-03-06] Q4 2025 Earnings
  ...going back to IPO
```

**How to fetch the full text:**
```python
# Step 1: Get all 8-K filings for a company
r = requests.get(
    f"https://data.sec.gov/submissions/CIK{CIK_10DIGIT}.json",
    headers={"User-Agent": "CFD-Research your@email.com"}
)
filings = r.json()["filings"]["recent"]
eightks = [(f, d, a, doc) for f, d, a, doc in zip(
    filings["form"], filings["filingDate"],
    filings["accessionNumber"], filings["primaryDocument"]
) if f == "8-K"]

# Step 2: Fetch the actual document text
for form, date, acc, doc in eightks[:5]:
    acc_clean = acc.replace("-", "")
    cik_int = str(int(cik))  # remove leading zeros
    url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_clean}/{doc}"
    text = requests.get(url, headers={"User-Agent": "CFD-Research your@email.com"}).text
    # Parse HTML → extract readable text
```

**Coverage:** All US-listed companies. Free. Goes back to 1993.
No CAPTCHAs. Official government data. Rate limit: ~10 req/second with polite delay.

### Newsroom discovery strategy

For the 1,578 CFD symbols, the approach is:

1. **All US companies**: SEC 8-K via EDGAR. Zero discovery needed — CIK lookup
   by ticker is available: `https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&company=NVIDIA&type=8-K`

2. **Top 50 large-caps**: Manually curate a newsroom RSS list (Microsoft, Meta,
   Google, Apple all have working RSS). Worth the one-time effort for these.

3. **Wire services**: PRNewswire/BusinessWire general RSS feeds (~20 items each).
   Filter articles in post-processing by checking if the company name appears
   in the headline. Noisy but catches press releases from any company.

4. **European companies**: Local investor relations services:
   - UK: `investegate.co.uk/rss/?cat=2` (Regulatory News Service)
   - Germany: `dgap.de/dgap/News/rss` (Deutsche Gesellschaft für Ad-hoc-Publizität)
   - France: `boursier.com/actions/actualites/rss/rss.html`

---

## Part 2: Reddit Scraper — reuse from news-sentiment

### The existing scraper

**Location:** `news-sentiment/src/news_sentiment/scraper/reddit_scraper.py`
**Lines:** 231 | **Status:** Production-ready, tested, deployed

**Credentials:** Already in `.env`:
```
REDDIT_CLIENT_ID=MvY9EP8jLmh-3n6qqVgnIg
REDDIT_CLIENT_SECRET=CVy33B-vwjdAravKFAf48KFlSziXNw
```

**Capabilities:**
```python
scraper = RedditScraper(subreddits=["stocks", "wallstreetbets"])
posts = scraper.scrape_hot(limit=25)       # Top trending posts
posts = scraper.scrape_new(limit=25)       # Latest posts
posts = scraper.scrape_top(time_filter="week", limit=50)  # Top posts this week
```

Each post returns:
```python
{
    "reddit_id": "abc123",
    "subreddit": "wallstreetbets",
    "title": "SOFI is massively undervalued",
    "body": "Here's my DD...",
    "url": "https://...",
    "score": 1247,
    "num_comments": 89,
    "flair": "DD",
    "timestamp": datetime(2026, 5, 11, ...)
}
```

Features already built:
- PRAW OAuth2 authentication
- Exponential backoff on rate limits
- Configurable subreddits
- Context manager support
- Type hints throughout

### What's missing for CFD stock research

The DEFAULT_SUBREDDITS are forex/commodity focused:
```python
DEFAULT_SUBREDDITS = [
    "wallstreetbets", "stocks", "investing",
    "options", "finance", "economics"
]
```

Current active scraping in news-sentiment symbol_monitor targets:
`Forex, forex_trades, ForexFactory, Economics, wallstreetbets, Bitcoin,
CryptoCurrency, Gold, Silverbugs, commodities`

**Missing stock-focused subreddits:**
- `r/ValueInvesting` — deep fundamental analysis
- `r/SecurityAnalysis` — institutional-grade DD posts
- `r/StockMarket` — broad stock discussion
- `r/pennystocks` — small-cap speculation (matches our small-cap strategy)
- `r/{SYMBOL}` — dedicated subreddits for large caps:
  - `r/NVDA_Stock`, `r/TSLA`, `r/apple`, `r/Palantir`, `r/PLTR`

Also missing: **symbol-specific search**. PRAW supports searching within a subreddit:
```python
# Search for specific ticker symbol
subreddit = reddit.subreddit("all")
for post in subreddit.search(query="SOFI stock", sort="new", limit=25):
    print(post.title)
```

### How to reuse for CFD research

The scraper can be imported directly into the CFD pipeline:

```python
# In the dap cfd-research pipeline (fetch_reddit node)
import sys
sys.path.insert(0, "/app/src")  # news-sentiment src is volume-mounted
from news_sentiment.scraper.reddit_scraper import RedditScraper

CFD_SUBREDDITS = [
    "wallstreetbets",   # high volume, retail sentiment
    "stocks",           # company discussion
    "investing",        # fundamental analysis
    "ValueInvesting",   # deep DD
    "SecurityAnalysis", # institutional-quality posts
    "pennystocks",      # small-cap specific
    "StockMarket",      # broad coverage
]

def fetch_reddit_for_symbol(symbol: str) -> list:
    """Get Reddit mentions + sentiment for a specific stock symbol."""
    scraper = RedditScraper(subreddits=CFD_SUBREDDITS)
    # Search all subreddits for ticker mentions
    reddit = scraper._reddit
    results = []
    for post in reddit.subreddit("all").search(
        query=f"{symbol} stock",
        sort="new", time_filter="week", limit=20
    ):
        results.append({
            "title": post.title,
            "score": post.score,
            "comments": post.num_comments,
            "subreddit": post.subreddit.display_name,
            "url": post.url,
            "timestamp": post.created_utc
        })
    return results
```

### Already in the database

The `reddit_posts` table in `ai_model` already has:
- 20,321 posts from 14 subreddits
- All with `sentiment_score` populated by the existing pipeline
- Full `symbol_sentiments` JSONB field
- Going back to 2022

**To extend for stocks:** Add the 7 stock-focused subreddits to the
`symbol_monitor` or `political_monitor` scraper configuration.
Posts will flow into the existing `reddit_posts` table immediately.
The `symbols[]` extraction needs extending to recognise US stock tickers
(currently tuned for Forex symbols like EURUSD, BTCUSD).

---

## Summary: Best news sources by coverage

```
┌─────────────────────────────────────────────────────────────────┐
│  COMPANY-SPECIFIC NEWS (for a single CFD stock)                  │
│                                                                  │
│  SEC 8-K EDGAR     → ALL official announcements, free, 1993+    │
│  Finnhub API       → 12mo news headlines, already have key      │
│  Seeking Alpha RSS → 30 analysis articles, 10 days, free        │
│  Reddit search     → "SOFI stock" across all subreddits         │
│  Yahoo Finance RSS → 20 headlines, 5 days, free                 │
│                                                                  │
│  REUSE FROM news-sentiment:                                      │
│  ✅ RedditScraper  → import directly, credentials in .env       │
│  ✅ market_events  → 17K macro events, already classified       │
│  ✅ economic_events→ 8K economic calendar events                │
└─────────────────────────────────────────────────────────────────┘

┌─────────────────────────────────────────────────────────────────┐
│  SCALE (1,578 symbols overnight sweep)                          │
│                                                                  │
│  Finnhub batch     → 60 req/min, ~79 min for all symbols        │
│  Yahoo RSS         → fast, but only 5 days depth                │
│  SEC 8-K           → once per quarter per symbol (earnings)     │
│  Reddit search     → PRAW rate-limited, ~1 req/sec              │
│                                                                  │
│  Newsrooms (top 50 large-caps): manual curation, one-time       │
│  Wire services (PRNewswire/BusinessWire): general RSS,          │
│    filter by company name, catch most press releases            │
└─────────────────────────────────────────────────────────────────┘
```

---

## Next concrete steps

1. **Extend Reddit scraper config** in news-sentiment `symbol_monitor`:
   Add `r/stocks, r/ValueInvesting, r/SecurityAnalysis, r/pennystocks`
   → 1 line change, stock posts immediately flow into `reddit_posts`

2. **Build SEC 8-K fetcher script** (`packages/cfd/scripts/fetch_8k.py`):
   Given a ticker + CIK, return last N 8-K filings with full text.
   Every company, every official announcement, free forever.

3. **Import RedditScraper into CFD pipeline**:
   `from news_sentiment.scraper.reddit_scraper import RedditScraper`
   credentials already in `.env`. Zero new setup required.

4. **Curate top-50 newsroom RSS list** for large-caps (one-time, ~2 hours):
   Microsoft ✅, Meta ✅, Google ✅ already confirmed working.
   Add AAPL, NVDA, AMZN, TSLA, MSFT confirmed variants.

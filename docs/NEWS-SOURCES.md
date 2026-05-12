# CFD Research — News & Information Sources

*Created: 2026-05-12 | All tested live*

---

## The core problem

For a BUY/PASS decision on a company we need to answer:
> "What is the market saying about this company RIGHT NOW,
>  and what has happened to it in the last 6-12 months?"

The news landscape splits into two very different problems:

1. **Current signal** (last 7-30 days) — for the live BUY/PASS call
2. **Historical archive** (1-5 years back) — for training the ML model

These need completely different solutions.

---

## PART 1: Current news — what we can get TODAY

### ✅ Source 1: Finnhub API (key already in .env)

**Best general-purpose news source for stock-specific stories.**

- 232 articles for SOFI spanning Dec 2025 → May 2026 (~5 months)
- Sources: Benzinga, Reuters, Yahoo Finance, MarketWatch, Nasdaq
- Includes: earnings coverage, analyst upgrades/downgrades, insider activity,
  M&A rumours, product launches, regulatory events
- **Free tier depth: ~12 months rolling**
- Coverage: US stocks excellent. EU stocks partial.

```python
GET https://finnhub.io/api/v1/company-news?symbol=SOFI&from=2026-04-01&to=2026-05-12
Header: X-Finnhub-Token: {key from .env}
→ 232 articles with: headline, source, datetime, url, image, summary
```

### ✅ Source 2: Seeking Alpha RSS (no key, no paywall)

**Highest quality analysis — written by investors for investors.**

- 30 articles for SOFI, last 10 days
- Includes: deep analysis pieces, earnings previews, valuation assessments,
  bull/bear thesis articles. The kind of content that moves stock prices.
- The WEBSITE is paywalled. The RSS feed is NOT.
- **Depth: 10 days rolling** — must save snapshots daily to build history

```
GET https://seekingalpha.com/api/sa/combined/{SYMBOL}.xml
→ 30 articles with: title, pubDate, description, link
```

Sample output for SOFI:
```
[2026-05-11] "SoFi Technologies to acquire most of PrimaryBid - report"
[2026-05-08] "SoFi Technologies: Record Q1 Results, Yet The Stock Looks Undervalued"
[2026-05-07] "SoFi: Buying The Drawdown After A Record-Breaking Q1"
```

### ✅ Source 3: Reddit (4 subreddits — PRAW, same as news-sentiment)

**Retail sentiment. Early signals that institutions haven't priced in yet.**

We already use PRAW in news-sentiment for Reddit scraping. Same setup, new symbols.

Subreddits that cover CFD stocks:
- `r/stocks` — broad stock discussion, company-specific posts
- `r/wallstreetbets` — high volatility, retail FOMO signals
- `r/investing` — value-oriented, longer-term perspective
- `r/ValueInvesting` — quality analysis, earnings deep-dives
- `r/SecurityAnalysis` — institutional-grade analysis posted publicly
- `r/{TICKER}` — dedicated subreddits for large stocks (NVDA, AAPL, TSLA)

For SOFI: 5 recent posts in each subreddit. For NVDA/TSLA: much higher volume.

**Depth:** Going back 2 years via Reddit search. Reddit's Pushshift archive
goes back to 2005 but has API restrictions.

### ✅ Source 4: PR Newswire RSS (press releases — official company statements)

**The company itself speaking. Highest signal-to-noise for material events.**

- Official press releases: earnings announcements, product launches, M&A deals,
  executive changes, guidance revisions
- 20 articles in general feed; can filter by company name
- Free RSS: `https://www.prnewswire.com/rss/news-releases-list.rss`
- Company-specific URL works: append `?company=SoFi+Technologies`

```
GET https://www.prnewswire.com/rss/news-releases-list.rss?company=SoFi+Technologies
→ Official press releases only. No noise, no speculation.
```

### ✅ Source 5: SEC 8-K Filings (EDGAR, free, goes back to 1993)

**Legally required disclosures of all material events.**

Any event the company MUST tell investors about: earnings, M&A, executive changes,
debt issuance, guidance changes, SEC investigations, lawsuits.

- Free, official, no key needed
- Goes back to 1993 for large-caps
- For SOFI: all material events since 2021 IPO
- Includes the full text of the announcement

```python
# All 8-K filings for SOFI since 2024
GET https://efts.sec.gov/LATEST/search-index?q="SoFi"&forms=8-K&dateRange=custom&startdt=2024-01-01&enddt=2026-05-12
→ Filing date, description, full document URL
```

### ✅ Source 6: The Guardian API (free API key, $0)

**Quality journalism for macro and sector news.**

- Free API key at developer.theguardian.com
- 3,383 business articles matching "SoFi Technologies" across years
- Better for sector/macro context than company-specific signals
- `GET https://content.guardianapis.com/search?q=NVIDIA&section=business&api-key={key}`

### ⚠️ Source 7: NewsAPI (key already in .env — but LIMITED)

Free tier: **last 30 days only**. Beyond 30 days → HTTP 426 (Upgrade Required).

- Developer plan: $149/month → up to 5 years back
- 434 articles for NVDA in last 12 days (very high volume)
- Good aggregator of Reuters, Bloomberg, WSJ (headlines only on free)

**Verdict:** Use for the current 30-day window. If we need to upgrade for history,
$149/month unlocks deep archives. Consider after v1 is validated.

---

## PART 2: Historical news — the hard problem

This is where honest constraints matter.

### Option A: GDELT Project (free, goes back to 2013, rate-limited)

The biggest free news archive on earth. Indexes every English-language article
published since 2013. Includes sentiment analysis (tone score) per article.

- **FREE** via API or Google BigQuery
- Coverage: 2013 → present
- Rate-limited: 429 errors when hammered. Works fine at moderate rate.
- Search by company name (keyword-based, some false positives)

**Via API (rate-limited):**
```
GET https://api.gdeltproject.org/api/v2/doc/doc?query="SoFi+Technologies"&mode=artlist&maxrecords=250&format=json&timespan=1year
→ Up to 250 articles, article URL, domain, tone score, date
```

**Via Google BigQuery (best for bulk historical):**
```sql
SELECT Title, GKGRECORDID, DATE, Tone, DocumentIdentifier
FROM `gdelt-biz.gdeltv2.gkg`
WHERE LOWER(Themes) LIKE '%sofi%' OR LOWER(V2Persons) LIKE '%sofi technologies%'
  AND DATE >= 20200101
LIMIT 10000
```
BigQuery free tier: 1 TB of queries/month. Querying GDELT for all 1,200 CFD
symbols over 5 years is feasible within free tier if done efficiently.

**Quality concern:** GDELT catches everything — financial blogs, niche sites,
and major newspapers alike. Needs filtering by domain quality.

### Option B: NewsAPI Developer Plan ($149/month)

- Up to 5 years of archived news
- High quality sources (Reuters, AP, Bloomberg headlines)
- Clean API, already have the key
- For 1,200 symbols × 5 years: ~$1,500-2,000 total if done in batches
- If we want this, 2 months of the plan + bulk collection = done

### Option C: Build the archive going forward (free)

Start saving daily snapshots from today. In 12 months we have 12 months of history.
For a model trained on 60-day outcomes, we need > 60 days of data to label the first
training examples. So:

- Day 1: start collecting
- Day 90: first 30 labeled examples (60-day outcomes from day 1)
- Day 180: enough data for first meaningful model test (~2,160 labeled examples)
- Day 365: ~7,200 labeled examples with news features

### Option D: SEC 8-K + Form 4 (free, deep, but narrow scope)

All material events + all insider trades since 1993. Not "news" in the broad sense,
but the highest-quality signals (legally verified, timing-precise, company-specific).

For training: "CEO bought $5M of stock" → stock went up 40% in 90 days.
This is a strong signal with clean, free, historical data going back decades.

---

## The honest news architecture

```
┌─────────────────────────────────────────────────────────┐
│  FOR A LIVE BUY/PASS CALL (current signal)              │
│                                                         │
│  Finnhub API        → 12 months, ~200 articles/symbol  │
│  Seeking Alpha RSS  → 10 days, 30 analysis articles     │
│  Reddit (PRAW)      → 7 days, retail sentiment          │
│  PR Newswire RSS    → official press releases           │
│  SEC 8-K EDGAR      → all material events (legal)       │
│                                                         │
│  TOTAL: 200-300 data points per symbol                  │
│  LLM input: summarize → sentiment score + key risks     │
└─────────────────────────────────────────────────────────┘

┌─────────────────────────────────────────────────────────┐
│  FOR ML TRAINING (historical signal)                    │
│                                                         │
│  Finnhub API        → 12 months per symbol              │
│  GDELT BigQuery     → 2013-present (free, bulk query)   │
│  SEC 8-K + Form 4   → 1993-present (deepest free data)  │
│  Saved snapshots    → builds from day 1 of collection   │
│                                                         │
│  HONEST VERDICT:                                        │
│  News sentiment as ML feature = 12 months quality data  │
│  Price + fundamentals = 5-17 years quality data         │
│  Start with price+fundamentals, add news in v2          │
└─────────────────────────────────────────────────────────┘
```

---

## Per-symbol news volume (what to expect)

| Symbol type | Finnhub articles/yr | SA articles/yr | Reddit posts/yr |
|-------------|--------------------|--------------|-----------------| 
| NVDA (mega-cap) | 2,000+ | 300+ | 50,000+ |
| AAPL (mega-cap) | 2,000+ | 300+ | 50,000+ |
| SOFI (mid-cap) | 200-400 | 100-150 | 5,000-10,000 |
| RKLB (small-cap) | 50-100 | 30-50 | 500-2,000 |
| Obscure EU stock | 0-20 | 0-10 | 0-100 |

**This matters for EU/UK stocks:** Non-US CFDs may have very little English-language
news coverage. For small EU companies: SEC 8-K doesn't apply, Finnhub coverage
is thin, Reddit is minimal. Primary source would be company IR pages + local
financial press RSS feeds per exchange (German: boerse-frankfurt.de,
French: boursier.com, UK: investegate.co.uk).

---

## What we CAN'T get cheaply

| Source | Why blocked | Cost to fix |
|--------|------------|-------------|
| Bloomberg full-text | Hard paywall + CAPTCHA | $2,000+/mo enterprise |
| Reuters full articles | 401 + CAPTCHA | $500+/mo |
| Wall Street Journal | Paywall | $400/yr consumer |
| Seeking Alpha (web) | CAPTCHA | $240/yr (not worth vs RSS) |
| Barron's | Paywall | $175/yr |
| Refinitiv / Eikon | Enterprise data | $10,000+/yr |

**None of these are needed.** Our free stack (Finnhub + SA RSS + Reddit +
PR Newswire + EDGAR 8-K) gives 200-300 data points per symbol — more than
enough for LLM synthesis.

---

## Recommended news stack for v1

```python
NEWS_SOURCES = {
    "finnhub":         {"type": "api", "depth": "12mo", "coverage": "US+partial EU"},
    "seeking_alpha":   {"type": "rss", "depth": "10d",  "coverage": "US (high quality)"},
    "reddit":          {"type": "praw","depth": "7d",   "coverage": "US focus"},
    "pr_newswire":     {"type": "rss", "depth": "30d",  "coverage": "global press releases"},
    "edgar_8k":        {"type": "api", "depth": "since IPO", "coverage": "US-listed only"},
}

# For EU stocks — additional sources needed in v2:
EU_NEWS_SOURCES = {
    "investegate":     "https://www.investegate.co.uk/rss/?cat=2",  # UK RNS
    "boerse_frankfurt":"https://www.boerse-frankfurt.de/news/rss",   # German
    "euronext_news":   "https://www.euronext.com/en/news/rss",       # French/EU
}
```

# Hosted DAP: design for level 3

Status: design only, nothing here is built (issue #1095, 2026-11-30).

Today a visitor who generates a pipeline has two ways to run it. They can download the
bundle, or they can start it with one Docker command on their own machine using their own
key (level 2, [`run-it-yourself.md`](run-it-yourself.md)). Level 3 would run that pipeline
**on our servers**: on a schedule or on a trigger, under the visitor's own account, with
connectors that reach their data. That means taking money from outside customers and holding
their data, so this document lays out the design and leaves the decisions to the owner. The
list of those decisions is the last section.

What DAP already has, and what this design builds on:

- Every pipeline, project and run has an owning user. The repository layer filters by
  `actor_id`, and `is_superuser` lifts the filter
  (`apps/engine/src/dap_engine/api/runs.py`).
- Each run records `tokens_used` and `cost_usd`, and each node records `duration_ms`. Cost
  comes from the provider's reported usage and the price table in
  `packages/runtimes/src/dap_runtimes/adapters/_providers/`.
- Pipelines carry `budget_limit_usd`, `max_attempts` and a `timeout_ms` per agent.
- Secrets are referenced by env var name and never pasted into config. Output goes through
  redaction (`tests/test_redaction.py`). See [`security.md`](security.md).
- A pipeline bundle (`pipeline-export/1`) imports as a new, independent pipeline.

## 1. Accounts and tenancy

**One workspace per customer.** The workspace is the tenant. A person signs up and gets a
workspace. Seats are users invited into that workspace. Billing, quotas, secrets,
connectors, pipelines, runs and files all belong to the workspace, never directly to a user.

**Isolation rules.** "A never sees B, even for the same pipeline":

| What | How it is kept apart |
| --- | --- |
| Rows (pipelines, agents, runs, node logs, checkpoints, audit) | A `workspace_id` column on every tenant table. The repository layer filters by it on every query. PostgreSQL row-level security (`SET app.workspace_id` per request) is the second line of defence, so a missed filter returns nothing instead of another tenant's rows. |
| The same pipeline in two workspaces | It is never shared. A template or a generated bundle is **imported as a copy** into each workspace (this is what import already does). Runs, state and checkpoints are keyed by run id, and the run belongs to one workspace. |
| Inputs, outputs, uploaded files | Object storage under a `workspaces/<id>/` prefix, reachable only through short-lived signed URLs issued after the workspace check. |
| Secrets (provider keys, connector tokens) | Envelope encryption: each workspace has its own data key, wrapped by a key-management key. A secret is decrypted only inside the worker running that workspace's node. It never goes into prompts, logs, exports or support views (redaction stays on). |
| Admin access | `is_superuser` no longer reads tenant data. Support access is a time-boxed, audited break-glass grant that the customer can see in their audit log. |

**Tests that must exist before launch.** A cross-tenant suite creates two workspaces with the
same pipeline and asserts that every list and get endpoint, every file URL and every run
stream returns 404 to the other workspace. It covers all routes, so a new route without a
workspace check fails CI.

**Retention.** Run detail (prompts, outputs, node logs, checkpoints) is kept for the plan's
retention window (section 5) and then deleted by a nightly job. Run totals (counts, tokens,
cost) are kept for billing for as long as the law requires.

**Deletion.** Deleting a workspace first offers an export (every pipeline as a bundle, plus
its runs as JSON). After that the workspace is soft-deleted and locked for 30 days, so it can
be restored, and then it is hard-deleted: rows, objects and the workspace data key. Once the
data key is destroyed, every encrypted secret is unreadable, including any copy in a
backup. Backups expire after 35 days, so no data outlives a deletion by more than 65 days.
A single run or file can be deleted on request at any time.

## 2. Running, queues and quotas

**Triggers.**

- **Schedule**: cron syntax, with the shortest interval set by the plan. Schedules are stored
  per workspace, and one scheduler process enqueues them, so no tenant gets a cron of its own.
- **Webhook**: a per-pipeline URL with a secret token, for "run when X happens".
- **Connector event**: for example an email arriving or a file added to a watched folder
  (section 3).
- **Manual**: the dashboard or the API, as today.

**Queue.** Every trigger enqueues a run request tagged with its workspace and plan. Workers
take requests in a **fair-share** order: round robin across workspaces, then by plan
priority. That way one tenant with 10,000 queued runs cannot starve the others. Each
workspace has a concurrency cap (its number of runs in flight).

**What runs where.** The measurements in section 5 decide it. The engine costs about
**0.05 CPU-seconds per node** but holds about **230 MB of memory per engine process**. A
Kubernetes namespace and engine per tenant would therefore cost about 230 MB per customer
even when idle. So:

- **Starter and Pro use shared workers with tenant scoping.** A pool of engine workers, with
  every query and object path scoped by `workspace_id` as in section 1. This is cheap, and it
  is safe as long as only the runtimes below are allowed.
- **Team gets a namespace per tenant.** Its own engine pod, its own database schema, network
  policy and resource quota. This is sold as the isolation upgrade.

**Runtimes allowed on hosted workers.** The LLM runtimes (`api-call`, `agent`) and the
approved connectors. Runtimes that run arbitrary code or tools on the host are **off at
launch**: `bash`, `python-func`, `claude-code`, `codex`, `aider` and similar ones. They come
later only inside a per-run sandbox: a gVisor or Firecracker Job with no service account,
egress through the allowlist proxy, and wiped after the run. Pipelines that need them keep
running on level 2.

**Limits per run.** The plan sets the ceiling, and the pipeline can set a lower one:

| Limit | Starter | Pro | Team |
| --- | --- | --- | --- |
| Wall time per run | 5 min | 15 min | 60 min |
| Tokens per run | 50k | 200k | 1M |
| Cost per run (`budget_limit_usd`) | $0.25 | $1 | $5 |
| Input or output file | 10 MB | 25 MB | 100 MB |
| Runs in flight | 1 | 3 | 10 |

When a run hits a limit it ends `failed` with the limit named, as DAP's budget stop does
today. Monthly quotas (runs, model credit) are checked when a run is enqueued. Hitting a
quota pauses the schedules and sends a notice. Runs are never silently dropped.

## 3. Connectors

The free tier and level 2 have none of these today. A connector is a runtime with a narrow,
declared surface, and every one gets a security review before it ships.

| Order | Connector | Why this order | Auth | Security review focus |
| --- | --- | --- | --- | --- |
| 1 | Web fetch with allowlist | Most generated pipelines read a page or an API. It needs no customer account. | None, or an API key the workspace stores | Server-side request forgery: egress only through a proxy that resolves the domain, blocks private and metadata ranges, and enforces the workspace allowlist, a size cap and a timeout. |
| 2 | Email in | It triggers pipelines ("summarise what I forward here") with no OAuth. | A per-workspace inbound address with a secret part | Spam and abuse, attachment size and type, prompt injection carried in by email. |
| 3 | Slack and Telegram (send, then receive) | This is where people want the results. | Slack: OAuth per workspace install. Telegram: a bot token the customer brings | Token storage, scopes kept to posting in chosen channels. |
| 4 | Google Drive and OneDrive | Read inputs from and write outputs to the customer's files. | OAuth per user, the narrowest scopes (a picked file or folder, not the whole drive) | OAuth app verification (Google's review for sensitive scopes), refresh-token storage, revocation. |
| 5 | Databases, read-only | Reports over the customer's data. | Customer-supplied credentials for a read-only role | Credential handling, a statement allowlist (`SELECT` only), row and time caps, network reachability (often needs an allowlisted egress IP). |

**Auth model.** OAuth is per user and stored per workspace, encrypted with the workspace key
(section 1). A node uses a connection that a workspace member granted, and the run's audit log
shows which connection it was. Revoking the connection, or removing the member, stops it at
once. DAP's existing OAuth account table (`oauth_accounts`) covers sign-in only. Connector
grants need their own table, because a grant carries scopes and refresh tokens.

## 4. Provider keys

Two modes per workspace, and a workspace can switch between them:

- **Bring your own key.** The customer stores an Anthropic or OpenAI key, encrypted with the
  workspace key. Model usage is billed by the provider to the customer, and we charge only
  for the platform. This is the lowest risk for us, the only mode on Starter, and needed by
  customers whose data policy requires their own provider contract.
- **Our key, metered.** We call the provider with our key. Each run's `cost_usd` (already
  recorded from provider usage and the price table) is charged against the plan's included
  credit, and usage beyond it is billed at **provider price + 20%**. Requirements: the price
  table stays current (a stale price is a margin leak, so it is checked against the provider
  invoice monthly), a hard monthly spend cap per workspace, and a provider-side rate limit per
  workspace so one tenant cannot exhaust our provider quota.

## 5. Cost model

### Measured

Measured on 2026-11-30 on `develop`: the engine (`python -m dap_engine`, SQLite) ran 30 runs
of the sample pipeline `examples/run-it-yourself/hello.pipeline-bundle.json` (one `api-call`
node, `claude-haiku-4-5`, `max_tokens` 512). The provider was a local stub, so these figures
are the engine's own cost; provider latency and real token counts are not in them.

| What | Measured |
| --- | --- |
| Runs | 30 runs, all `success` |
| Engine CPU per run (one node) | 0.05 s median (0.056 s mean) |
| Engine wall time per run, provider excluded | 0.09 s median, 0.24 s max |
| Engine memory | 226 MB idle, 231 MB after 30 runs |
| Storage per run (SQLite, after checkpoint) | ≤ 40 KB: `state.db` 508 KiB + `state.checkpoints.db` 640 KiB for 30 runs, the fixed baseline included |
| Stored prompt / stdout / output per node | 1,068 / 153 / 196 characters on average |
| Provider request per node | 1,237 bytes, about 310 input tokens |

With real tokens, a run of the sample pipeline at the price table's `claude-haiku-4-5` rates
($1 / $5 per million input / output tokens) costs about **$0.0008**: 310 input tokens and
about 100 output tokens.

The private instance's real run history is not public and was not read for this document.
Before prices are set, a maintainer runs this read-only query there and replaces the
**assumed pipeline** below with its result:

```sql
SELECT count(*) AS runs,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY tokens_used) AS median_tokens,
       percentile_cont(0.9) WITHIN GROUP (ORDER BY tokens_used) AS p90_tokens,
       avg(cost_usd) AS avg_cost_usd
FROM runs
WHERE final_status = 'success' AND created_at > now() - interval '30 days';
```

### Assumed (replace with the query above and the real hosting bill)

- **Assumed pipeline**: 4 LLM nodes, each with 2,000 input and 500 output tokens. That is
  **$0.018 per run** on `claude-haiku-4-5` and **$0.054 per run** on `claude-sonnet-4-5`
  ($3 / $15). Engine CPU is 0.2 s per run, which is negligible: 10,000 runs a month is about
  half a CPU-hour. Storage is about 160 KB per run (4 nodes × 40 KB).
- **Hosting**: $5 per GB of memory per month and $0.10 per GB of storage per month, all in. A
  shared engine pool costs about $0.10 per Starter or Pro workspace a month. A Team namespace
  reserves about 1 GB (engine pod plus database share): about $5 a month.
- **Card fees**: 3% + $0.30 per charge.
- **Support and operations allowance**: $2 (Starter), $4 (Pro) and $15 (Team) per workspace
  per month. This is the largest and least certain cost.

### Price options (per month, USD)

| Plan | Price | Seats | Runs | Model use | Shortest schedule | Retention | Workers |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **Starter** | $12 | 1 | 500 | Bring your own key only | 1 hour | 30 days | Shared |
| **Pro** | $39 | 1 | 3,000 | Your own key, or ours with $10 included, then provider price + 20% | 15 min | 90 days | Shared |
| **Team** | $149 | 5 | 15,000 | Your own key, or ours with $40 included, then provider price + 20% | 5 min | 365 days | Namespace per tenant |

Cost and margin per workspace at the full run quota, with the assumed pipeline:

| Plan | Model credit | Infrastructure | Storage at full retention | Card fee | Support | Total cost | Margin |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Starter | $0 | $0.10 | $0.01 | $0.66 | $2 | $2.77 | 77% |
| Pro | $10 | $0.10 | $0.14 | $1.47 | $4 | $15.71 | 60% |
| Team | $40 | $5.00 | $2.88 | $4.77 | $15 | $67.65 | 55% |

Model use beyond the included credit carries its own margin of about 17% (20% markup on the
provider price). A Pro workspace that uses all 3,000 runs on our key spends $54 of model
credit: the $10 included plus $44 billed at $52.80. The margin depends most on the support
assumption and on keeping the price table matched to the provider's invoice, so both are
reviewed after the first month with paying customers.

## 6. Legal and operations

These are the owner's to decide, not engineering's. The engineering consequence of each is
noted.

- **Terms of service and an acceptable use policy.** Covers what may not run (spam, scraping
  against a site's terms, illegal content), our right to stop a run, and limits of liability
  for what a customer's pipeline does. The limits in section 2 and the connector reviews in
  section 3 put the policy into practice.
- **GDPR and data processing.** Customers' pipelines will process personal data, so we are a
  processor and need: a data processing agreement, a list of sub-processors (hosting, model
  providers on our key, email, payments), an EU hosting region, a record of processing, and a
  process for breach notification and data-subject requests. Section 1's export and deletion
  are what we use to answer an access or erasure request. With our key, customer content goes
  to the model provider, so the provider's data terms (no training on API data, retention)
  are part of what we promise.
- **Support.** The channel (email, in-app), the hours and response times per plan, and who
  answers. Section 5 assumes $2, $4 and $15 per workspace per month.
- **Payments.** A payment provider, the billing entity, VAT handling for EU customers, the
  refund policy, and what happens to the workspace when a payment fails. The suggestion is to
  pause schedules after 7 days and delete only under the deletion rules.
- **Domain and brand.** Which domain hosts the product and the customer dashboard. It needs
  its own cookie scope, apart from any private instance. It also needs to be decided whether
  hosted DAP carries the DAP name or a separate product name.
- **Abuse and security operations.** Who is paged for a cross-tenant incident or a stolen key,
  and a public security contact.

## Owner decision list

One line per decision. Each says what I recommend and what the decision changes.

1. **Build level 3 at all, and when?** It means taking money and customer data. Recommended:
   yes, only after level 2 shows demand (bundle downloads and `dap-run` starts).
2. **Tenancy model.** Recommended: shared workers with tenant scoping for Starter and Pro, a
   namespace per tenant for Team. This decides most of the hosting cost (section 5).
3. **Runtimes allowed at launch.** Recommended: LLM runtimes and connectors only, with code
   runtimes later in a sandbox. This decides which generated pipelines can be hosted.
4. **First connectors.** Recommended: web fetch with allowlist, then email in, then
   Slack/Telegram. Drive/OneDrive (it needs Google's OAuth verification) and databases come
   later.
5. **Key mode.** Recommended: offer both, Starter on your own key only, with metering at
   provider price + 20%.
6. **Plans and prices.** Recommended: Starter $12, Pro $39, Team $149. Confirm or change the
   quotas in section 5 after the instance query replaces the assumed pipeline.
7. **Retention.** Recommended: 30, 90 and 365 days by plan, with a 30-day soft delete before
   hard deletion.
8. **Legal entity, terms, DPA, sub-processors and EU region.** Required before the first paid
   customer (section 6).
9. **Payment provider and VAT handling.** Required before the first paid customer.
10. **Support channel and response times per plan.** These set the largest cost line.
11. **Domain and product name.** Decide before any public sign-up page.
12. **Launch shape.** Recommended: invite-only beta, bring-your-own key only, 10 workspaces,
    free for one month, to measure real cost per workspace before charging.

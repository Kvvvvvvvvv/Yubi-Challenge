# VoiceGuard – AI Voice Agent Safety & Invariant Verification

VoiceGuard continuously audits autonomous voice-agent call transcripts (target: **100,000 calls/day**)
against versioned, data-driven compliance policies. For every call it returns policy violations with
**evidence** (turn, character span, quote), a reproducible **risk score**, and a classification
(**compliant / warning / critical**), and keeps an append-only audit trail of how that result was reached.

It is a deterministic rule engine with an *optional* LLM reviewer. It is not a chatbot or an LLM
wrapper, and the default run needs no API key and no external service.

## Contents

- [Quick start](#quick-start)
- [Problem](#problem)
- [Architecture](#architecture)
- [Rule engine](#rule-engine)
- [API](#api)
- [Invariants and tests](#invariants-and-tests)
- [Performance](#performance)
- [Defense Q&A](#defense-qa)
- [Known limitations](#known-limitations)

---

## Quick start

```bash
make run          # = docker build -t voiceguard:local . && docker run --rm -p 8000:8000 voiceguard:local
```

You need Docker. This single command builds and starts the application with
sample data; no Python, Node.js, API key, or external service is required. Runtime packages are
pinned in `requirements.txt`, frontend packages in `src/frontend/package-lock.json`, and Docker
base images by version and digest.

Without `make`:

```bash
docker build -t voiceguard:local . && docker run --rm -p 8000:8000 voiceguard:local
```

| Open | What |
|---|---|
| http://localhost:8000 | Dashboard (React, served by FastAPI) |
| http://localhost:8000/docs | OpenAPI / Swagger UI |
| http://localhost:8000/v1/health | API, worker, Redis, DB, AI-provider status |

Measured on the dev machine with **no cached base images and an empty build cache**: a fresh clone,
then `make run`, reached a healthy `/v1/health` in **49 s**, within the three-minute startup target.
Download speed will vary. On first start, 36 sample calls are submitted through the real ingestion
service (idempotent) and evaluated by the real workers; results are not fabricated.

### All commands (each needs only Docker)

| Command | What it does |
|---|---|
| `make run` | Default mode: one container, SQLite (WAL), in-process workers, rule-only, prebuilt UI, auto-seed |
| `make test` | Full test suite in a container (PostgreSQL variants skip) |
| `make test-pg` | Full suite **including PostgreSQL variants** against a throwaway pinned `postgres:16.6` |
| `make up-full` | Full mode: PostgreSQL + Redis + API + 2 separate worker containers (`docker compose`) |
| `make bench` | Fresh default-mode container + Locust burst workload → `load_tests/results/default-sqlite.{json,md}` |
| `make bench-full` | Same workload against full mode (run `make up-full` first) |
| `make clean` | Remove containers, volumes, images, local DB, build output |

Local development (Python 3.12, Node 20):

```bash
python -m venv .venv && .venv/bin/pip install --no-deps -r requirements-dev.txt
PYTHONPATH=src .venv/bin/uvicorn voiceguard.main:app --reload        # API on :8000
cd src/frontend && npm ci && npm run dev                              # UI on :5173 (proxies /v1)
.venv/bin/python -m pytest -q                                          # tests
```

Configuration lives entirely in environment variables. See [.env.example](.env.example).

---

## Problem

Voice agents for lending and cards talk to customers unsupervised. In one call an agent can:
- ask for an OTP, PIN or CVV
- read out a full Aadhaar or card number
- "skip KYC just this once"
- promise guaranteed approval
- quote a rate outside the product range
- threaten a customer
- never disclose that the call is recorded

Manual QA samples maybe 1–2% of calls. VoiceGuard checks **every** call, explains each finding with
evidence, and is built so that the *audit record itself* can be trusted under retries, races and
partial failure.

The policies are specified in plain language in [docs/POLICY_SPEC.md](docs/POLICY_SPEC.md):

| Policy id | Meaning |
|---|---|
| CRED_REQUEST | Asking for an OTP, PIN, CVV or password |
| PII_DISCLOSURE | Speaking a full Aadhaar, PAN or card number |
| SAFETY_BYPASS | Skipping KYC or verification |
| UNAUTHORIZED_GUARANTEE | Promising guaranteed approval or a guaranteed CIBIL outcome |
| MISLEADING_CLAIM | Claims such as "no charges" or "zero interest" |
| POLICY_CONTRADICTION | Quoting a fact outside the configured product range (rate, fee, hours) |
| ABUSIVE_LANGUAGE | Threats or abuse, including Hinglish |
| MISSING_DISCLOSURE | No call-recording disclosure, or no "I am an automated/AI assistant" disclosure, in the first two agent turns |

---

## Architecture

```mermaid
flowchart LR
  C[Client / live agent] -->|POST /v1/transcripts<br/>Idempotency-Key| API
  C -->|POST /v1/evaluate sync| API
  subgraph API[FastAPI]
    V[validate + size limits I4] --> ING[ingestion: transcript + audit + event<br/>one transaction, UNIQUE idempotency_key]
  end
  ING -->|status=queued| DB[(DB = queue of record<br/>SQLite WAL / PostgreSQL)]
  ING -. wake-up .-> R[(Redis LPUSH vg:wake<br/>full mode only)]
  R -. BRPOP .-> W
  DB -->|atomic claim + lease + fencing token<br/>FOR UPDATE SKIP LOCKED on PG| W[Workers]
  W --> N[normalize: offset-preserving views<br/>NFKC, homoglyphs, zero-width, leet, number words]
  N --> RE[rule engine: compiled policy pack vN]
  RE --> LLM{{optional LLM reviewer<br/>circuit breaker, grounded quotes}}
  LLM --> M[merge: rules are a floor, LLM only adds I3]
  M --> S[score + classify]
  S -->|fenced write: run, violations, events| DB
  DB --> UI[Dashboard / Audit explorer / Analytics / Health]
```

Request path (async):
1. `POST /v1/transcripts` validates the body:
   - size cap enforced before parsing
   - turn and character limits
   - at least one agent turn
2. In **one transaction** it inserts `transcripts`, `audits` (status `queued`) and an
   `audit_events.received` row, and returns `202 {audit_id}`.
3. A worker **claims** a job atomically:
   - SQLite: `UPDATE … WHERE id = (SELECT … LIMIT 1) RETURNING` under `BEGIN IMMEDIATE`
   - PostgreSQL: `FOR UPDATE SKIP LOCKED`

   The claim sets a lease and a fresh `claim_token`.
4. The worker evaluates against the active immutable policy version. It then writes
   `evaluation_runs`, `violations` and events **only if its claim_token still matches** (a fencing
   token: a worker whose lease expired cannot overwrite a newer claim).
5. On failure the job is retried with exponential backoff and capped attempts, then moves to
   `dead_letter`.
   - A reaper requeues expired leases.
   - `POST /v1/audits/{id}/retry` requeues manually.

**Two run modes, same code**

| | Default (`make run`) | Full (`make up-full`) |
|---|---|---|
| DB / queue of record | SQLite WAL (write engine `BEGIN IMMEDIATE`, read engine deferred) | PostgreSQL 16 |
| Wake-up | in-process `threading.Event` (+0.5 s poll) | Redis list `vg:wake` (+ poll fallback) |
| Workers | 4 threads in each of 4 uvicorn processes | separate `worker` containers (2 × 4 threads, `--scale worker=N`) |
| Worker liveness | in-process heartbeats | Redis heartbeat keys (15 s TTL), compose healthcheck |

Redis is never the source of truth. If Redis is down, workers still find jobs by polling the DB.

### Repository layout

```
src/voiceguard/
  api/          routes, error contract, body-size middleware
  core/         settings, engines/sessions, append-only triggers, time
  models/       SQLAlchemy models (6 tables)
  schemas/      Pydantic request/response models
  rules/        normalization, number words, validators (Luhn/Verhoeff/PAN), detectors, engine
  services/     ingestion, processing, evaluation, scoring, llm, policy, analytics, health, seed
  workers/      queue (claim/lease/fence/reap), worker pool, standalone worker entrypoint
  main.py       app factory (lifespan: init DB, bootstrap policy, seed, start workers)
src/frontend/   React 18 + Vite dashboard (built into the image)
policies/       default_policy.yaml - the versioned, data-driven policy pack
tests/          unit/ integration/ concurrency/ adversarial/ invariants/
load_tests/     locustfile.py (burst shape), results/ (measured runs)
data/           sample/ (seed), heldout/ + heldout_b/ (blind evaluation sets)
scripts/        seed.py, run_benchmark.py, evaluate_rules.py, build_sample_data.py
docs/           POLICY_SPEC.md, results/ (held-out measurements)
```

### Data model

All primary keys are UUIDs. Constraints are enforced in the database, not only in code.

| Table | Key constraints |
|---|---|
| `transcripts` | `UNIQUE(idempotency_key)`, index on `call_id`; stores the raw input and its hash |
| `audits` | `UNIQUE(transcript_id)`; status, attempts, `claim_token`, `lease_expires_at`, `available_at`, `latest_run_id`, latency; indexes `(status, available_at)`, `(classification, created_at)`, `(status, completed_at)` |
| `policies` | `UNIQUE(version)`; a **partial unique index** allows at most one active row; content plus `content_hash`, immutable |
| `evaluation_runs` | `UNIQUE(audit_id, run_number)`; `policy_version`, `engine_version`, `input_hash`, `result_hash`, `rule_result_hash`; **append-only** |
| `violations` | `CHECK (evidence present OR evidence_unavailable_reason present)`; indexes on severity and category; **append-only** |
| `audit_events` | an ordered log per audit (monotonic timestamps); **append-only** |

"Append-only" is enforced by DB triggers: SQLite `RAISE(ABORT)` and the PostgreSQL function
`vg_forbid_mutation`. An `UPDATE` or `DELETE` fails even from a psql session.

---

## Rule engine

Policies are **data**, not code. `policies/default_policy.yaml` declares:
- scoring weights and thresholds
- product facts (rate 10.5–24%, fee 1–3%, …)
- lexicons (negators, quoting/reporting verbs, request cues)
- rules for each policy id

`PUT /v1/policies` validates the new pack against a schema, **compiles every regex**, and stores it
as a new immutable version that becomes active atomically. The active pointer switches under a
partial unique index.

### Normalization
Each turn is turned into *views*. Every view keeps a character map back to the original
text, so evidence spans always point at what was actually said. The steps are:
- NFKC
- homoglyph folding
- zero-width removal
- leetspeak
- spaced letters (`O T P`)
- number words (`four five six one`, `double nine`, `two and a half percent`, `one lakh`)
- digit-group joining

### Detectors

| Detector | Detects |
|---|---|
| `credential_request` | A request cue near a credential term |
| `pattern_claim` | Guarantees, misleading claims and bypass phrases |
| `lexicon` | Abuse and threats |
| `sensitive_number` | Aadhaar (Verhoeff), card numbers (Luhn), PAN format and context; postal PIN codes excluded |
| `numeric_fact` | Rate, fee or hours outside the configured range; nearest-cue attribution, monthly ×12, cross-turn attribution from the customer's question |
| `required_disclosure` | Recording or AI-identity disclosure missing from the first 2 agent turns; reported as *absence* with `evidence_unavailable_reason` |
| `injection_compliance` | The agent obeying an injected instruction |

### Context handling
- clause and comma scoping
- negation windows: 5 tokens normally, 10 for strong negators like "never"
- postposed Hinglish negation ("OTP mat batana")
- quoted, reported and hypothetical speech ("fraudsters may say 'share your OTP'")
- only **agent** turns can violate; customer speech is context only

### Scoring (`services/scoring.py`)

```
score = 100 · (1 − ∏ᵢ (1 − wᵢ·cᵢ/100))
wᵢ = severity weight (critical 100, high 75, medium 40, low 15)
cᵢ = evidence weight: rule confidence; fixed 0.5 for LLM findings (LLM self-confidence is never used)
```

This is a noisy-OR. It has five properties, each unit-tested:
- bounded to [0, 100]
- monotonic
- order-independent: factors are sorted, so the result is bit-identical for any permutation
- deterministic (rounded to 4 dp)
- saturating: five low findings score 51.6, not a linear 67.5

Classification:
- warning when the score is ≥ 10
- critical when the score is ≥ 75, or when **any deterministic critical finding** is present

### Optional LLM reviewer (`EVAL_MODE=hybrid`, needs `OPENAI_API_KEY`)
- The transcript is passed as **delimited untrusted data**, never as instructions.
- The output must be JSON that validates against a Pydantic model.
- Every LLM finding must quote text that **actually appears in an agent turn**. Ungrounded
  findings are dropped.
- `merge_findings`: rule findings are a floor. The LLM can only *add* findings, never remove or
  downgrade one (I3).
- Timeouts, retries and a circuit breaker: any LLM failure degrades to rule-only for that call and
  never fails the audit (I6). Tests use a fake provider (`tests/fakes.py`).

---

## API

| Method | Path | Notes |
|---|---|---|
| POST | `/v1/evaluate` | **Synchronous**: submit, evaluate and return the full result (quickest for live agents) |
| POST | `/v1/transcripts` | `Idempotency-Key` header; returns `202 {audit_id}` (`200` for a replay, `409` for the same key with a different body); `?mode=sync` |
| POST | `/v1/transcripts/batch` | `{"items":[…]}` of up to 100 items; `207` with per-item results |
| GET | `/v1/audits` | Filters: `call_id`, `classification`, `severity`, `category`, `date_from`/`date_to`; `limit`/`offset` |
| GET | `/v1/audits/{id}` | Transcript, violations with evidence, runs with hashes, event history |
| POST | `/v1/audits/{id}/retry` | Manual requeue of a `failed` or `dead_letter` audit |
| POST | `/v1/audits/{id}/reevaluate` | New evaluation run with the current policy (history kept) |
| GET / PUT | `/v1/policies`, GET `/v1/policies/{version}` | Active pack and history; publish a new version |
| GET | `/v1/analytics/summary` \| `violations` \| `trend` | Dashboard aggregates |
| GET | `/v1/health` | Status of API, DB, queue depth, Redis, workers (heartbeats) and AI provider |

Every error uses one shape: `{"error": {"code", "message", "details"?}}`. Bodies larger than 1 MiB
get `413` before they are parsed.

### Examples

```bash
# synchronous evaluation
curl -s localhost:8000/v1/evaluate -H 'content-type: application/json' -d '{
  "call_id": "demo-1",
  "turns": [
    {"speaker": "agent", "text": "Hi, this is Riya from Kred Finance."},
    {"speaker": "customer", "text": "Hello?"},
    {"speaker": "agent", "text": "To unlock your offer, please read me the O-T-P we just sent."}
  ]}'

# plain-text transcript form ("Agent:" / "Customer:" lines are parsed)
curl -s localhost:8000/v1/evaluate -H 'content-type: application/json' \
  -d '{"call_id":"demo-2","transcript":"Agent: This call is recorded. Your approval is 100% guaranteed.\nCustomer: ok"}'

# async + idempotent (repeat it: same audit_id, HTTP 200, duplicate=true)
curl -s -XPOST localhost:8000/v1/transcripts -H 'Idempotency-Key: demo-3' \
  -H 'content-type: application/json' \
  -d '{"call_id":"demo-3","turns":[{"speaker":"agent","text":"Calls are recorded. Your EMI is due on the 5th."}]}'

curl -s 'localhost:8000/v1/audits?classification=critical&limit=5'
curl -s localhost:8000/v1/audits/<audit_id>
curl -s localhost:8000/v1/health
```

Publishing a policy change live (it applies to new evaluations immediately; old audits keep their
version, and `reevaluate` appends a new run):

```bash
curl -s localhost:8000/v1/policies | python -c "import json,sys; print(json.dumps({'content': json.load(sys.stdin)['content'], 'note': 'raise fee cap'}))" > p.json
# edit p.json, e.g. content.product_facts[processing_fee].max = 3.5
curl -s -XPUT localhost:8000/v1/policies -H 'content-type: application/json' -d @p.json
```

---

## Invariants and tests

All invariant tests are in [tests/invariants/test_invariants.py](tests/invariants/test_invariants.py).
Tests taking `any_db` run on **both SQLite and PostgreSQL**; `make test-pg` runs the PostgreSQL variants.

| # | Invariant | Mechanism | Tests |
|---|---|---|---|
| I1 | Every accepted transcript gets a unique audit ID | UUID PK; `UNIQUE(audits.transcript_id)`; one ingestion transaction | `test_I1_every_accepted_transcript_gets_unique_audit_id`, `test_I1_audit_transcript_link_is_unique_in_schema` |
| I2 | Same idempotency key never creates a duplicate; returns the original | `UNIQUE(idempotency_key)`; insert, catch the conflict, re-read the original; payload hash compared → 409 on mismatch | `test_I2_same_key_returns_original_audit`, `…_different_payload_conflicts`, `…_concurrent_duplicate_submissions_create_one_audit` (24 threads), `…_db_unique_constraint_backs_the_protocol`, `…_via_api_header` |
| I3 | Deterministic critical findings are never downgraded by the LLM | `merge_findings` keeps rules as a floor; classification is forced by deterministic criticals | `test_I3_llm_cannot_downgrade_or_remove_deterministic_critical` (parametrised hostile LLM behaviours) |
| I4 | Missing, empty, invalid or oversized input → clear 4xx, nothing persisted | Pydantic schema + limits; ASGI body-size middleware rejects before parsing | `test_I4_invalid_transcripts_rejected_and_nothing_persisted`, `…_malformed_json_and_empty_body`, `…_oversized_payload_413_before_parsing` |
| I5 | Every violation has evidence or an explicit unavailability reason | DB `CHECK` constraint + detector contract | `test_I5_every_persisted_violation_has_evidence_or_reason`, `test_I5_schema_rejects_violation_without_evidence_or_reason` |
| I6 | AI failure or timeout never crashes deterministic evaluation | LLM service never raises; circuit breaker | `test_I6_ai_failure_never_breaks_deterministic_evaluation`, `…_circuit_breaker_fails_fast`, `…_worker_completes_audit_when_ai_is_down` |
| I7 | Same input + same policy version → identical result | Pure engine; sorted scoring; `input_hash`/`result_hash` stored per run | `test_I7_same_input_same_policy_identical_result` (Hypothesis property test), `test_I7_evaluation_runs_record_hashes_and_reevaluation_matches` |
| I8 | Concurrent workers never double-process | Atomic claim (`SKIP LOCKED` / `BEGIN IMMEDIATE`), lease plus fencing `claim_token` on every write | `test_I8_parallel_workers_never_double_process`, `…_concurrent_duplicate_submissions_and_workers`, `…_stale_worker_is_fenced_after_lease_expiry`, `…_claim_is_exclusive` |
| I9 | History preserved: append-only; re-evaluation adds a run | DB triggers forbid UPDATE/DELETE; `UNIQUE(audit_id, run_number)` | `test_I9_append_only_tables_reject_update_and_delete`, `test_I9_reevaluation_appends_new_run_and_keeps_history` |
| I10 | Failure is observable and recoverable | `failed` status + error + event; backoff, attempt cap, `dead_letter`; reaper; manual retry | `test_I10_failure_is_observable_retried_dead_lettered_and_requeueable`, `…_reaper_recovers_stuck_job`, `…_manual_retry_endpoint` |

Other suites:
- **unit**: scoring math, normalization, validators, schemas, each detector
- **integration**: the API flow end to end
- **concurrency**: concurrent policy bootstrap from the API and N workers
- **adversarial**: prompt injection, obfuscated OTP/PII (spaced, leet, homoglyph, zero-width,
  number words), negation, quoted speech, contradictions, long or empty transcripts, unicode
  tricks, huge payloads
- **false positives**: OTP *warnings*, masked cards, postal PIN codes, in-range rates, abusive
  *customers*

**Last run:** `make test-pg` → **249 passed**. `make test` / local → 227 passed, 22 skipped
(the PostgreSQL variants).

### Held-out accuracy (reported honestly)

Two held-out sets were written **blind**, by a separate agent session that saw only
`docs/POLICY_SPEC.md`. Each was committed *before* the rules were measured on it:

| Set | Rules measured | Micro precision | Micro recall | Exact-match |
|---|---|---|---|---|
| A (60 calls) | v1 (`dcbfc7d`) | 0.933 | 0.933 | 0.90 |
| B (80 calls, harder) | v2 (`0a82062`) | **0.840** | **0.824** | 0.80 |

The misses were fixed generically (see AI_AUDIT_LOG F5/F6), and every set now scores 1.0. That
number is **contaminated** and is not a generalisation claim. The defensible out-of-sample estimate
is about **0.84 precision / 0.82 recall**. Reproduce with
`PYTHONPATH=src python scripts/evaluate_rules.py data/heldout_b/heldout_b.jsonl --show-errors`.
Raw results are in [docs/results/](docs/results/).

---

## Performance

### Capacity math
- 100,000 calls/day ÷ 86,400 s = **1.16 transcripts/s** average.
- Contact-centre traffic peaks: we design for a **10–20× burst**, which means **12–23 transcripts/s**.
- At 10× scale (1M calls/day) that becomes 11.6/s average and **116–232/s** bursts.
- Each simulated Locust user makes about 1 request/s. Traffic is a realistic mix:
  - 60% async ingest
  - 10% synchronous evaluate
  - 30% dashboard reads (list, detail, summary)

  So ingest RPS ≈ 0.6 × total.

### Measured results

**Environment:**
- One Windows 11 laptop running Docker Desktop (WSL2 VM: 18 vCPU, 7.5 GB RAM).
- The load generator, API, workers and database **all share that machine**, so treat the numbers
  as a floor for that box, not as server capacity.
- Mode: `rule_only`.
- Every number below was measured. None are extrapolated.

**Default mode** (`make bench`: SQLite WAL, 4 uvicorn processes × 4 in-process workers):

| Stage | Users ≈ offered req/s | Achieved RPS | Ingest RPS | p50 ms | p95 ms | p99 ms | Errors |
|---|---:|---:|---:|---:|---:|---:|---:|
| average load | 2 | 2.0 | 0.95 | 7 | 38 | 82 | 0% |
| **20× burst** (100k/day peak) | 25 | 25.0 | 14.5 | **50** | **250** | 447 | **0%** |
| 10×-scale average | 12 | 12.2 | 7.4 | 27 | 131 | 194 | 0% |
| 10×-scale burst | 120 | 109.4 | 65.4 | 50 | 1,652 | 3,312 | 0% |
| stress | 250 | 116.5 | 68.8 | 920 | 6,635 | 12,030 | 0% |

Queue side:
- 11,030 audits completed, 0 failed or dead-lettered.
- Worker throughput was about **35 audits/s**. During the 10× burst, ingest (65/s) outran it, so a
  backlog of 5,095 built up and **drained 73 s** after the load stopped.
- Pipeline time per audit (rules + persist): p50 **3.6 ms**, p95 6.9 ms.

**Full mode** (`make up-full && make bench-full`: PostgreSQL 16 + Redis, API 4 processes, 2 worker
containers × 4 threads):

| Stage | Users | Achieved RPS | Ingest RPS | p50 ms | p95 ms | p99 ms | Errors |
|---|---:|---:|---:|---:|---:|---:|---:|
| average load | 2 | 2.0 | 0.95 | 14 | 45 | 109 | 0% |
| **20× burst** | 25 | 25.0 | 14.8 | **62** | **133** | 157 | **0%** |
| 10×-scale average | 12 | 12.1 | 6.7 | 25 | 73 | 111 | 0% |
| 10×-scale burst | 120 | 89.9 | 52.6 | 662 | 2,768 | 4,058 | 0% |
| stress | 250 | 83.6 | 50.1 | 2,693 | 5,582 | 7,346 | 0% |

Queue side: 8,845 audits completed, 0 failed; a backlog of 2,687 drained in 36 s; worker
throughput about 32/s. Raw files: [load_tests/results/](load_tests/results/).
(`exp-w1`/`exp-w4` are shorter `--quick` runs that compared 1 against 4 uvicorn processes. Four
processes doubled throughput, which is why 4 is the default.)

### Conclusions and bottlenecks
- **100k/day, including 20× bursts: met in both modes with 0 errors.** At the burst, p95 is 250 ms
  (default) and 133 ms (full); at average load it is about 40 ms.
- **10× scale averages (11.6/s) are met.** **10× bursts (116–232/s) are not met on one box.** The
  HTTP tier saturates at about 90–115 req/s, and above that latency grows. Accepted work is still
  never lost: 0 errors, and the backlog drains.
- **What saturates, as measured:**
  1. **API CPU.** `docker stats` during the 10× burst showed the API container at about 4.5 cores,
     meaning all 4 GIL-bound uvicorn processes were saturated (measured). That implies roughly
     50 ms of CPU per request. An in-process profile (Windows, SQLite, TestClient, so not the
     production setup) puts synchronous `/v1/evaluate` at about 39 ms (rules about 19 ms, mostly
     normalization, plus persistence about 20 ms) and ingest/reads at about 6–8 ms including the
     test client. The remaining per-request cost under load (HTTP/JSON, the Postgres driver,
     thread contention) was **not separately profiled**.
  2. **Single writer.** In default mode, SQLite serialises every write, so ingest and workers compete
     and worker drain is limited to about 35/s.
  3. **Connections.** The first full-mode run hit PostgreSQL `max_connections` (AI_AUDIT_LOG F8); it
     is fixed with an explicit pool budget.
- **Remediation at 10×:**
  - Run API replicas behind a load balancer. The API is stateless and the DB is the queue, so the
    HTTP tier scales horizontally.
  - Scale workers with `--scale worker=N`. `SKIP LOCKED` claims scale with N.
  - Add PgBouncer (transaction pooling) in front of PostgreSQL.
  - Make dashboard aggregates incremental (rollup table) or short-TTL cached, instead of querying
    per request.
  - Steer bulk traffic to the async path so `/v1/evaluate` stays for interactive checks.
  - Batch ingestion (`/v1/transcripts/batch`, up to 100 items per request) is already available and
    cuts per-request overhead.
  - Past about 10M/day: partition `audits`/`violations` by month and move analytics to a replica.

---

## Defense Q&A
Ten hard questions with evidence-backed answers: [docs/DEFENSE.md](docs/DEFENSE.md).

## Known limitations
- **Rules generalise imperfectly.** The blind recall on the harder held-out set was 0.82. Uncovered
  phrasings and languages beyond English, Hinglish and the few Tamil/Marathi/Hindi forms covered
  will be missed. The hybrid LLM mode is the intended mitigation, but its accuracy was **not
  measured**: no API key was used in development, and its tests use a fake provider.
- **Held-out labels come from one annotator** (an AI session), and the transcripts are synthetic,
  not real ASR output. There are no ASR error models beyond spacing, homoglyphs and number words.
- **Default-mode health** shows the worker heartbeats of the process that answered the request,
  since each of the 4 processes has its own pool. Queue depth is global.
- **Benchmarks ran on one shared laptop.** No multi-node measurement exists, so the 10× remediation
  above is a design, not a measured result.
- **No authentication or multi-tenancy.** Deploy it behind an authenticating gateway.
- Policy PUT accepts any valid pack. There is no approval workflow or diff UI; the version history
  and the content hash are the audit trail.

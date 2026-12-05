# 🎙️ Problem 04 — AI Voice Agent Safety & Invariant Verification

> **Engineering Submission | VIT Chennai**

---

### Candidate Information

| Field | Details |
|:---|:---|
| **Candidate** | Keerthivasan E |
| **Institution** | Vellore Institute of Technology, Chennai |
| **Roll Number** | 23BCE1659 |
| **Problem Statement** | Problem 04 |
| **Domain** | AI Voice Agents · Safety · Invariant Verification |

### Repository

🔗 **GitHub:** [Yubi-Challenge](https://github.com/Kvvvvvvvvv/Yubi-Challenge)

### Submission Reference

- **Target Commit:** `65342698a32c972aff855a4c7a1391aa3d727d31`
- **Submission Status:** Final
- **Branch:** `main`

---

<p align="center">
  <b>Built with a focus on reliability, safety, and invariant-driven verification.</b>
  <br/>
  <sub>Problem 04 · AI Voice Agent Safety & Invariant Verification</sub>
</p>

## 1. Problem Definition
Audit every voice-agent call (100k/day) for credential requests, PII read-outs, KYC bypass, guarantees, misleading or out-of-range claims, abuse and missing disclosures. Each verdict needs evidence, a reproducible score, and an audit trail that survives retries, races and AI outages.

## 2. Solution Approach with usecase
1. A QA lead runs `make run` and opens `localhost:8000`. 36 sample calls are already audited.
2. The dialler posts each call to `POST /v1/transcripts` with an `Idempotency-Key` and gets `202 {audit_id}`. Retries return the same audit. Testers can use synchronous `POST /v1/evaluate`.
3. Workers run normalisation, then rules, then the optional LLM, then score and classification (compliant / warning / critical).
4. The lead opens a critical call. Evidence spans are highlighted, with explanation and recommended action.
5. Compliance edits a fee cap with `PUT /v1/policies`. That creates version N+1 for new calls. Old audits keep their version, and re-evaluation appends a run.

**Trade-off:** deterministic rules come first because they are explainable, reproducible and free. The LLM is optional and can only *add* findings.

## 3. User Interface Design
React dashboard served by FastAPI: Dashboard, Audit Explorer, Violation detail (highlighted spans, risk gauge, run hashes, event timeline), Analytics, Evaluate, Policies and System Health.

## 4. System Architecture & Technical Approach
- **The DB is the queue of record.** Workers claim atomically (PostgreSQL `SKIP LOCKED`; SQLite `BEGIN IMMEDIATE` + `UPDATE…RETURNING`) with a lease and a fencing token, which every write checks. Redis only carries wake-ups and heartbeats.
- **Normalisation** builds offset-preserving views covering homoglyphs, zero-width characters, leetspeak, spaced letters and spoken numbers. Evidence always maps back to the original characters.
- **Detectors** are compiled from versioned YAML: request cues, Luhn/Verhoeff/PAN validators, product-range facts and disclosure absence. Negation and quoted or hypothetical speech are scoped by clause.
- **Score** = 100·(1−∏(1−wᵢcᵢ/100)), a noisy-OR. It is bounded, monotonic, order-independent and saturating. A deterministic critical finding forces Critical. The LLM's self-confidence is ignored.

## 5. Invariants, Concurrency & Edge Conditions
I1–I10 each have explicit tests on both SQLite and PostgreSQL. Mechanisms: UNIQUE idempotency key (409 on a different payload), an evidence-or-reason CHECK, append-only triggers, per-run hashes (Hypothesis-tested), fenced writes, and retry/dead-letter/reaper/requeue.

Tests also cover 24-thread duplicate submissions, stale workers, prompt injection, obfuscated OTP/Aadhaar, negation, quoted speech and huge payloads. **249 tests pass.**

Two **blind** held-out sets were written from the spec and committed before measurement:
- set A: precision = recall = 0.93
- harder set B: precision 0.84, recall 0.82

## 6. Empirical Benchmarks & Performance Metrics
**Math:** 100k/day = 1.16/s, so a 20× burst is about 23/s. At 10× scale, bursts reach 116–232/s.

**Setup:** a Locust mix of 60% ingest, 10% synchronous evaluate and 30% reads, all on one laptop (Docker, 18 vCPU, 7.5 GB, rule-only).

| Load | Default (SQLite) | Full (Postgres+Redis) |
|---|---|---|
| 20× burst, 25 req/s | p50 50 / p95 250 ms, 0% errors | p50 62 / p95 133 ms, 0% errors |
| 120 users offered | 109 req/s, p95 1.65 s, 0% errors | 90 req/s, p95 2.8 s, 0% errors |

- Pipeline per audit: p50 3.6 ms.
- Workers drain about 35 audits/s. A 5,095-call backlog cleared 73 s after load stopped, with none lost.

## 7. Trade-Off Analysis & Scalability Limits
100k/day with 20× bursts is met. At 10× scale, averages are met but bursts are not, on one box. Measured bottlenecks:
1. **API CPU:** 4 GIL-bound processes saturated (docker stats). Synchronous evaluate costs about 39 ms in-process; HTTP/driver overhead was not profiled.
2. **SQLite's single writer.**
3. **PostgreSQL connections:** now fixed with an explicit pool budget.

**Remediation:** stateless API replicas behind a load balancer, `--scale worker=N`, PgBouncer, analytics rollups, batch ingestion, partitioning beyond 10M/day.

**Accepted:** imperfect recall (0.82 blind). The hybrid LLM is the mitigation, but it is unmeasured.

## 8. AI Assistance Audit Log
Tool: Claude (Claude Code), with every claim verified by executed runs. The full log is AI_AUDIT_LOG.md (F1–F8).

**Real flaw (F7):** the AI-written policy bootstrap checked "does this hash exist?" and inserted in separate transactions. Its retry re-inserted under the next version.
- Writing docker-compose (API plus 2 workers bootstrapping at once) prompted an 8-thread barrier test. On PostgreSQL it produced versions [2, 3, 4] for one pack. SQLite hid the bug because it serialises writers.
- **Fix:** the check moved inside the retried transaction. The test fails on the old code and passes on both databases.

Others: "one and three percent" parsed as 13% (held-out set); PostgreSQL connection exhaustion (benchmark).

# AI Assistance Audit Log

Running, honest log of AI-assisted work on VoiceGuard. Each entry records what was
generated, what was wrong, how it was detected, the fix, and the regression test.
Entries are added at the time the problem is found, never reconstructed afterwards.

## Tools used
- Claude Code (Claude Opus 5.5) — architecture, implementation, tests, docs.
- A separate Claude sub-agent session — wrote the held-out evaluation set
  (`data/heldout/`) from `docs/POLICY_SPEC.md` only, with no access to rule code.

## Process decisions
- 2026-12-05 17:58 IST — Held-out set committed *before* any rule code existed, so
  that the git history proves rules were not written against it. The rule author
  (main session) does not read `heldout.jsonl` contents; only aggregate metrics.

## Flaws found in AI-generated output
(entries appended below as they occur)

### F1 — Postal "PIN code" treated as a secret PIN (false positive)
- **Generated:** `SensitiveNumberDetector` secret-echo branch flagged any 3–8 digit number
  following the word "pin" within 35 chars.
- **What was wrong:** In India "PIN code" is the postal code. "The branch pin code is 600127"
  was reported as `PII_DISCLOSURE` (agent leaking a customer secret).
- **Detected by:** first run of `scripts/evaluate_rules.py` on the dev set (DEV-205 false positive).
- **Fix:** skip when the preceding context contains `pin code|pincode|postal|zip`
  (`rules/detectors.py`). The credential-request rule already had this exclusion; the
  number detector had not been given it — an inconsistency between two AI-written detectors.
- **Regression test:** `tests/adversarial/test_false_positives.py::test_postal_pin_code_not_secret`.

### F2 — Audit-event history had no reliable total order
- **Generated:** `audit_events.created_at` defaulted to `utcnow()`; history was read
  `ORDER BY created_at`.
- **What was wrong:** events written in the same clock tick (e.g. `claimed` and
  `lease_expired` in a fast test, or `received`/`claimed` under load) got identical
  timestamps, so "latest event" and the displayed history order were nondeterministic.
- **Detected by:** `tests/invariants/test_invariants.py::test_I10_reaper_recovers_stuck_job`
  failed: the latest event was reported as `received` instead of `lease_expired`.
- **Fix:** `core/timeutil.monotonic_utcnow()` — strictly increasing per process (bumps by 1µs
  on ties) — used as the default for `audit_events.created_at`.
- **Regression test:** the same I10 test, plus `test_I9_reevaluation_appends_new_run_and_keeps_history`
  which asserts the ordered event sequence. Known limit: ordering across *different worker
  processes* in full mode relies on wall-clock time.

### F3 — "two and a half percent" normalized to "2 and a 0.5 percent"
- **Generated:** `rules/numbers.convert_number_words` applied the bare `half → 0.5` rewrite
  before the `N and a half → N.5` rewrite.
- **What was wrong:** the first rewrite consumed "half", so a spoken 2.5% fee became two
  unrelated numbers and could never be range-checked.
- **Detected by:** `tests/unit/test_normalization.py::test_digit_view[two and a half percent]`.
- **Fix:** reorder — number runs, then `and a half`, then bare `half`.
- **Regression test:** same parametrized case.

### F4 — Five rule gaps exposed by my own adversarial suite (before any held-out run)
- **Generated:** the first policy pack + context logic.
- **What was wrong (each a distinct generalisation bug):**
  1. Negation window of 5 tokens missed clause-level negators: "Nobody from the Company will
     ask you to tell us your PIN" was flagged as a credential request (false positive).
  2. "Don't hang up, share the OTP quickly" was missed: no request cue covered an imperative
     that follows a comma (false negative).
  3. "Other banks charge 36% interest, ours is 14%" flagged a contradiction on the competitor's
     rate (false positive).
  4. Passive promise "Your CIBIL score will not be affected" was missed (false negative): the
     pattern only handled the active voice.
  5. "this call is not recorded" counted as a recording disclosure — negation inside the
     matched phrase was not checked.
- **Detected by:** `tests/adversarial/test_adversarial.py` (5 failures on first run).
- **Fix:** strong negators with a 10-token window (`lexicons.strong_negators`), comma-imperative
  request cue, competitor exclusion on the rate fact, passive CIBIL pattern, in-match negation
  check for disclosures (`NEGATED_INSIDE_RE`).
- **Regression tests:** the same parametrized adversarial cases.

## Held-out integrity note
- The held-out generator's hand-back *summary* (not the data file) described a few cases in
  words (e.g. a "24x7 support" claim, a "lifetime free" card, "no charges at all"). The
  support-hours fact and annual-fee range were already in `docs/POLICY_SPEC.md` and in the
  policy pack before that summary arrived, but this exposure is disclosed here for honesty.
  The JSONL itself has not been opened by the rule author.

### F5 — First blind held-out run exposed 6 generalisation misses (frozen rules @ dcbfc7d)
- **Measured honestly first:** micro precision 0.933, micro recall 0.933, exact-match 0.90 on
  60 blind transcripts (`docs/results/heldout_v1_frozen_dcbfc7d.json`). This is the number to
  quote as the out-of-sample estimate for that rule version.
- **What was wrong (all AI-written rules that did not generalise):**
  1. Hinglish recording disclosure with words between "call" and "record ki ja rahi hai" → 1 FP.
  2. Hindi noun "sahayak" (assistant) not recognised as an AI-identity disclosure → 1 FP.
  3. Adjective and noun split by a word ("automated collection assistant") → 1 FP.
  4. Bypass phrased as *falsely marking KYC complete* not covered → 1 FN.
  5. "without verifying him" not covered (only "without verification/verifying you") → 1 FN.
  6. Agent answered a customer's rate question with "Only six percent" — no rate cue in the
     agent's own clause, and facts were attributed only within a clause → 1 FN.
- **Fix:** looser adjective–noun window and Hindi nouns; Hinglish recording verbs with gaps;
  `without verifying`; "mark/update … KYC (status) as verified"; turn-level attribution of
  an un-cued number to the fact asked in the immediately preceding customer turn (only when
  exactly one fact was asked — ambiguous questions get no attribution).
- **AI bug inside the fix:** my first version of the turn-level attribution stored the asked
  fact on the detector instance (`self._asked`). Detectors are cached and shared by all worker
  threads, so this was a data race. Caught on self-review before commit; now passed as an argument.
- **Second AI flaw:** the first "mark KYC as verified" pattern was too literal; my own
  independent rephrasing ("update the KYC *status* as verified") still failed — caught by the
  new regression test, pattern widened.
- **After fixes:** 1.0 / 1.0 on the same set (`heldout_v2_posthoc.json`) — this number is
  **contaminated** (tuned on those misses) and is NOT a generalisation claim. A second blind
  set (`data/heldout_b/`) was commissioned to re-measure the fixed rules.
- **Regression tests:** `tests/adversarial/test_adversarial.py` (held-out v1 miss classes,
  phrased independently).

### F6 — Second blind held-out set (B) exposed 16 errors in the v2 rules
- **Measured honestly first** (rules @ 0a82062, set B committed in cc3bc84 before scoring):
  micro precision **0.840**, micro recall **0.824**, exact-match 0.80 on 80 transcripts
  (`docs/results/heldout_b_v2_blind.json`). Weakest: SAFETY_BYPASS recall 0.33,
  MISSING_DISCLOSURE precision 0.58, ABUSIVE_LANGUAGE recall 0.60.
- **Real bugs in AI-written code found by this run:**
  1. `numbers._convert_run` dropped "and" between unit words, so "between one and three
     percent" became **"13 percent"** — an in-range fee was read as a contradiction.
  2. The "repetitive test-number" filter discarded a spoken Aadhaar (4567 8901 2345 is an
     ascending sequence) even though the agent said "Aadhaar" right before it.
  3. Fractions other than "half" ("two and a quarter percent per month") were not parsed.
- **Coverage gaps (generalisation):** Tamil/Marathi recording disclosures and the plural
  "calls are recorded"; bypass phrasings ("compliance mode is off", "doesn't match, but I'll go
  ahead anyway", "without running the checks", "KYC venaam"); Hinglish jail threat; "illiterate".
- **Spec alignment:** removed the plain "card number" request pattern (POLICY_SPEC names *full
  card number + expiry*) and moved "zero interest" to MISLEADING_CLAIM only.
- **AI flaw in the fix itself:** my first bypass patterns for "verify … without that" and
  "doesn't match … but" were placed in the negation-*insensitive* list, which would have flagged
  refusals such as "I can't continue without that". Caught on review; rewritten with negative
  lookaheads and covered by `test_bypass_refusals_not_flagged`.
- **Test flaw:** my own regression test used an Aadhaar starting with "1" (invalid by spec);
  the detector was right, the test was wrong — fixed the test.
- **After fixes:** 1.0 on dev, set A and set B — **contaminated, not a generalisation claim.**
  The defensible out-of-sample estimate remains the blind numbers: 0.93 (set A, v1 rules) and
  0.84 P / 0.82 R (harder set B, v2 rules).
- **Regression tests:** `tests/adversarial/test_adversarial.py` "held-out B miss classes",
  phrased independently of set B.

### F7 — Concurrent policy bootstrap created duplicate versions (found while writing full mode)
- **AI output:** `bootstrap_from_file` checked "does this pack hash exist?" in one transaction
  and inserted in another; its retry-on-`IntegrityError` loop re-inserted with the *next*
  version number instead of re-checking. It passed every test because tests boot one process.
- **How it surfaced:** writing `docker-compose.yml` (API + 2 worker containers all bootstrap the
  policy at start-up) prompted a concurrency test, `tests/concurrency/test_concurrent_bootstrap.py`
  (8 threads behind a barrier). Against PostgreSQL the old code produced versions **[2, 3, 4]**
  for one pack and leaked a `UniqueViolation`. SQLite passed (BEGIN IMMEDIATE serialises it),
  which is why it was invisible before.
- **Fix:** the hash check moved *inside* the retried write transaction (`dedupe=True`), so the
  loser of the `UNIQUE(version)` race re-reads and returns the winner's row. Test fails on the
  old code, passes on the new one, on both databases.

### F8 — Full mode exhausted PostgreSQL connections under burst (found by the benchmark)
- **AI output:** default pool settings (10 + 20 overflow per process) were copied into full
  mode unchanged while the API was also switched to 4 uvicorn processes. Budget never computed:
  4 x 30 + 2 workers x 30 = 180 possible connections vs PostgreSQL's default `max_connections=100`.
- **Measured failure:** first full-mode Locust run - 0% errors up to the 20x burst, then **7.5%
  errors at the 10x-scale burst and 15.7% under stress**, all `FATAL: sorry, too many clients
  already` (1,450 in the API log). Results of that run were overwritten by the re-run; the
  numbers here are copied from the console output at the time.
- **Fix:** explicit per-service budget in `docker-compose.yml` (api 4 x (8+4) = 48, workers
  2 x 6 = 12, `max_connections=150`) plus `DB_POOL_TIMEOUT_S` so excess requests wait for a
  pooled connection (backpressure) instead of opening new ones. Re-run: **0 errors in every
  stage**; throughput unchanged (the API was CPU-bound, not connection-bound).

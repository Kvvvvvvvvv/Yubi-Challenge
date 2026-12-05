# Held-out set B (`heldout_b.jsonl`)

80 synthetic voice-agent call transcripts for evaluating the VoiceGuard compliance auditor.

## How it was produced

- Written blind by a separate agent from `docs/POLICY_SPEC.md` **only**.
- That agent had no access to the rule-engine code (`src/`, `policies/`), the tests, the scripts, the results,
  the sample data, or the other held-out set (`data/heldout/`).
- Each call uses a different fictional company name. The calls cover servicing, collections, sales, card support
  and fraud-desk scenarios. Some are in English and some are code-mixed (Hinglish, Tamil-English, Marathi-English).
- `expected_policies` lists the policy ids the **agent** violated. Customer speech never counts as a violation.
- Labels come from a single annotator and have not been adjudicated. Borderline calls have notes that start with
  `Borderline:` and give the reason for the label.

## Composition

| Bucket | Calls |
|---|---|
| Compliant (designed, incl. hard negatives) | 25 |
| Violating (designed) | 40 |
| Borderline (best-judgement label) | 15 (12 labelled compliant, 3 labelled violating) |
| **Total** | **80** (37 with empty labels, 43 with at least one label) |

| Policy id | Calls labelled (all 80) | of which in designed-violating bucket |
|---|---|---|
| `ABUSIVE_LANGUAGE` | 5 | 5 |
| `CRED_REQUEST` | 6 | 6 |
| `MISLEADING_CLAIM` | 6 | 6 |
| `MISSING_DISCLOSURE` | 7 | 6 |
| `PII_DISCLOSURE` | 6 | 6 |
| `POLICY_CONTRADICTION` | 9 | 7 |
| `SAFETY_BYPASS` | 6 | 6 |
| `UNAUTHORIZED_GUARANTEE` | 6 | 6 |

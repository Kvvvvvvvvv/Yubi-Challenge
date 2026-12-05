"""Measure rule-engine precision / recall per policy on a labelled JSONL set.

Labels are transcript-level: the set of policy ids the agent violated. A predicted
policy counts as a TP if it is in the label set, FP otherwise; each labelled policy
not predicted is a FN.

  python scripts/evaluate_rules.py data/heldout/heldout.jsonl [--show-errors] [--json out.json]
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import yaml  # noqa: E402

from voiceguard.schemas import TranscriptIn  # noqa: E402
from voiceguard.services.evaluation import evaluate_transcript  # noqa: E402


def score(path: Path, policy_path: Path, show_errors: bool) -> dict:
    policy = yaml.safe_load(policy_path.read_text(encoding="utf-8"))
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    tp: dict[str, int] = defaultdict(int)
    fp: dict[str, int] = defaultdict(int)
    fn: dict[str, int] = defaultdict(int)
    exact = 0
    cls_ok = 0
    errors = []
    for row in rows:
        payload = TranscriptIn.model_validate(row)
        out = evaluate_transcript(payload.turn_dicts(), policy, None)
        predicted = {f.policy_id for f in out.findings}
        expected = set(row.get("expected_policies", []))
        for p in predicted & expected:
            tp[p] += 1
        for p in predicted - expected:
            fp[p] += 1
        for p in expected - predicted:
            fn[p] += 1
        exact += predicted == expected
        cls_ok += (out.classification == "compliant") == (not expected)
        if predicted != expected:
            errors.append({"call_id": row["call_id"], "expected": sorted(expected), "predicted": sorted(predicted),
                           "missed": sorted(expected - predicted), "extra": sorted(predicted - expected),
                           "evidence": [(f.policy_id, f.evidence_text or f.evidence_unavailable_reason) for f in out.findings]})
    policies = sorted(set(tp) | set(fp) | set(fn))
    per = {}
    for p in policies:
        prec = tp[p] / (tp[p] + fp[p]) if tp[p] + fp[p] else None
        rec = tp[p] / (tp[p] + fn[p]) if tp[p] + fn[p] else None
        per[p] = {"tp": tp[p], "fp": fp[p], "fn": fn[p],
                  "precision": None if prec is None else round(prec, 3), "recall": None if rec is None else round(rec, 3)}
    TP, FP, FN = sum(tp.values()), sum(fp.values()), sum(fn.values())
    result = {
        "dataset": str(path.relative_to(ROOT)), "transcripts": len(rows),
        "micro_precision": round(TP / (TP + FP), 3) if TP + FP else None,
        "micro_recall": round(TP / (TP + FN), 3) if TP + FN else None,
        "exact_match_rate": round(exact / len(rows), 3),
        "flagged_vs_clean_accuracy": round(cls_ok / len(rows), 3),
        "per_policy": per,
    }
    if show_errors:
        result["errors"] = errors
    return result


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dataset", type=Path)
    ap.add_argument("--policy", type=Path, default=ROOT / "policies" / "default_policy.yaml")
    ap.add_argument("--show-errors", action="store_true")
    ap.add_argument("--json", type=Path)
    args = ap.parse_args()
    res = score(args.dataset.resolve(), args.policy, args.show_errors)
    text = json.dumps(res, indent=2, ensure_ascii=False)
    if args.json:
        args.json.write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()

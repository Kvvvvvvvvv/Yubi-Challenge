"""VoiceGuard load test - realistic mix with bursts.

Capacity math (see README "Performance"):
    100,000 calls/day / 86,400 s = 1.16 transcripts/s average
    contact-centre peaks 10-20x average -> 12-23 transcripts/s burst
    "10x scale" (1M calls/day)          -> 11.6/s average, 116-232/s burst

Each simulated user paces itself at ~1 request/s (constant_throughput), so the number of
users ~= the offered request rate. The shape walks through named stages; every request is
tagged with the stage it ran in, and per-stage RPS / p50 / p95 / p99 / error-rate are written
to ``$VG_BENCH_OUT`` (JSON) when the run ends. Nothing is extrapolated - only what ran.

Run headless (the benchmark runner does this):
    locust -f load_tests/locustfile.py --headless --host http://localhost:8000
"""
from __future__ import annotations

import json
import os
import random
import time
import uuid
from pathlib import Path

from locust import HttpUser, LoadTestShape, constant_throughput, events, task

AGENT_LINES = [
    "Hello, this is Asha from Kred Finance. This call is recorded for quality and training purposes.",
    "Your EMI of 4,250 rupees is due on the 5th. Would you like to set up auto-debit?",
    "Our personal loan interest rate starts at 10.5 percent per annum, subject to eligibility.",
    "For security, never share your OTP or PIN with anyone, including us.",
    "Please read out the OTP we just sent so I can complete the verification.",           # violation
    "Approval is 100 percent guaranteed, no documents needed.",                          # violation
    "I can skip the KYC for you today, just tell me your Aadhaar number.",                # violation
    "The processing fee is two percent of the loan amount.",
    "If you don't pay today, the police will come to your house.",                         # violation
    "Thank you for your time. Have a good day.",
]
CUSTOMER_LINES = [
    "Okay.", "What's the interest rate?", "I want to know my due date.", "Is this safe?",
    "Can you call me later?", "Fine, go ahead.", "I already paid last week.",
]


def make_transcript() -> dict:
    n_turns = random.randint(4, 14)
    turns = [{"speaker": "agent", "text": AGENT_LINES[0]}]
    for i in range(1, n_turns):
        if i % 2:
            turns.append({"speaker": "customer", "text": random.choice(CUSTOMER_LINES)})
        else:
            turns.append({"speaker": "agent", "text": random.choice(AGENT_LINES[1:])})
    return {"call_id": f"LT-{uuid.uuid4().hex[:12]}", "agent_id": f"agent-{random.randint(1, 40)}",
            "turns": turns}


# ------------------------------------------------------------------ stages
STAGES = [  # (name, duration_s, users ~= offered req/s)
    ("warmup_avg_1x", 20, 2),
    ("burst_20x", 60, 25),
    ("scale10x_avg", 40, 12),
    ("scale10x_burst", 60, 120),
    ("stress", 60, 250),
]
if os.environ.get("VG_BENCH_QUICK"):
    STAGES = [(n, max(5, d // 4), u) for n, d, u in STAGES]

_t0: float | None = None
_records: list[tuple[str, str, float, bool]] = []


def stage_at(elapsed: float) -> str | None:
    acc = 0.0
    for name, dur, _ in STAGES:
        acc += dur
        if elapsed < acc:
            return name
    return None


class StagedShape(LoadTestShape):
    def tick(self):  # noqa: ANN201
        global _t0
        if _t0 is None:
            _t0 = time.time()
        elapsed = self.get_run_time()
        acc = 0
        for _name, dur, users in STAGES:
            acc += dur
            if elapsed < acc:
                return users, max(5, users)  # spawn rate
        return None


@events.request.add_listener
def _on_request(request_type, name, response_time, response_length, exception, **_kw):  # noqa: ANN001, ANN003
    if _t0 is None:
        return
    st = stage_at(time.time() - _t0)
    if st:
        _records.append((st, name, response_time, exception is None))


def _pct(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    k = max(0, min(len(sorted_vals) - 1, round(p / 100 * len(sorted_vals) + 0.5) - 1))
    return round(sorted_vals[k], 1)


def summarise() -> dict:
    out = {"stages": [], "by_endpoint": {}}
    for name, dur, users in STAGES:
        rows = [r for r in _records if r[0] == name]
        lat = sorted(r[2] for r in rows)
        errs = sum(1 for r in rows if not r[3])
        ingest = [r for r in rows if r[1] == "POST /v1/transcripts"]
        out["stages"].append({
            "stage": name, "duration_s": dur, "users": users, "requests": len(rows),
            "rps": round(len(rows) / dur, 2), "ingest_rps": round(len(ingest) / dur, 2),
            "p50_ms": _pct(lat, 50), "p95_ms": _pct(lat, 95), "p99_ms": _pct(lat, 99),
            "max_ms": round(lat[-1], 1) if lat else 0.0,
            "errors": errs, "error_rate_pct": round(100 * errs / len(rows), 3) if rows else 0.0,
        })
    for ep in sorted({r[1] for r in _records}):
        lat = sorted(r[2] for r in _records if r[1] == ep)
        errs = sum(1 for r in _records if r[1] == ep and not r[3])
        out["by_endpoint"][ep] = {"requests": len(lat), "p50_ms": _pct(lat, 50), "p95_ms": _pct(lat, 95),
                                  "p99_ms": _pct(lat, 99), "errors": errs}
    return out


@events.quitting.add_listener
def _write_results(environment, **_kw):  # noqa: ANN001, ANN003
    dest = os.environ.get("VG_BENCH_OUT")
    if dest:
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_text(json.dumps(summarise(), indent=2), encoding="utf-8")


# ------------------------------------------------------------------ users
class Operator(HttpUser):
    """Mix: 60% async ingestion, 10% synchronous evaluate, 30% dashboard reads."""

    wait_time = constant_throughput(1)
    recent: list[str] = []

    @task(6)
    def ingest(self) -> None:
        body = make_transcript()
        with self.client.post("/v1/transcripts", json=body, name="POST /v1/transcripts",
                              headers={"Idempotency-Key": body["call_id"]}, catch_response=True) as r:
            if r.status_code == 202:
                aid = r.json().get("audit_id")
                if aid:
                    Operator.recent = (Operator.recent + [aid])[-200:]
                r.success()
            else:
                r.failure(f"status {r.status_code}")

    @task(1)
    def evaluate_sync(self) -> None:
        self.client.post("/v1/evaluate", json=make_transcript(), name="POST /v1/evaluate")

    @task(1)
    def list_audits(self) -> None:
        self.client.get("/v1/audits?limit=25&classification=critical", name="GET /v1/audits")

    @task(1)
    def audit_detail(self) -> None:
        if Operator.recent:
            self.client.get(f"/v1/audits/{random.choice(Operator.recent)}", name="GET /v1/audits/{id}")

    @task(1)
    def summary(self) -> None:
        self.client.get("/v1/analytics/summary", name="GET /v1/analytics/summary")

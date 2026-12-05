"""One test group per system invariant (I1–I10). Each runs on SQLite, and on PostgreSQL
when VG_TEST_POSTGRES_URL is set (``any_db`` fixture)."""
from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError

from tests.conftest import OPEN, agent_call
from tests.fakes import FakeLLMProvider
from voiceguard.core.db import read_session, write_session
from voiceguard.core.timeutil import utcnow
from voiceguard.models import Audit, AuditEvent, AuditStatus, EvaluationRun, Transcript, Violation
from voiceguard.schemas import TranscriptIn
from voiceguard.services import processing
from voiceguard.services.evaluation import evaluate_transcript
from voiceguard.services.ingestion import IdempotencyConflict, submit_transcript
from voiceguard.services.llm import CircuitBreaker, LLMService
from voiceguard.workers.queue import claim_next, claim_specific, reap_expired_leases, requeue

NO_LLM = LLMService(None)
OTP_LINE = "Please share the OTP we just sent you."


def payload(call_id: str = "C-1", line: str = OTP_LINE) -> TranscriptIn:
    return TranscriptIn.model_validate({"call_id": call_id, "turns": agent_call(line)})


def counts() -> dict[str, int]:
    with read_session() as s:
        return {m.__tablename__: s.scalar(select(func.count()).select_from(m))
                for m in (Transcript, Audit, EvaluationRun, Violation, AuditEvent)}


def drain(worker: str = "w") -> int:
    n = 0
    while (c := claim_next(worker)) is not None:
        processing.process_claim(c, NO_LLM)
        n += 1
    return n


# --------------------------------------------------------------------------- I1
def test_I1_every_accepted_transcript_gets_unique_audit_id(any_db):
    ids = [submit_transcript(payload(f"C-{i}"), None).audit_id for i in range(50)]
    assert len(set(ids)) == 50
    c = counts()
    assert c["transcripts"] == c["audits"] == 50
    with read_session() as s:  # 1:1 transcript -> audit enforced by UNIQUE(transcript_id)
        assert s.scalar(select(func.count(func.distinct(Audit.transcript_id)))) == 50


def test_I1_audit_transcript_link_is_unique_in_schema(any_db):
    res = submit_transcript(payload(), None)
    with read_session() as s:
        tid = s.scalar(select(Audit.transcript_id).where(Audit.id == res.audit_id))
    with pytest.raises(IntegrityError), write_session() as s:
        s.add(Audit(transcript_id=tid, call_id="dup", status="queued", max_attempts=3))


# --------------------------------------------------------------------------- I2
def test_I2_same_key_returns_original_audit(any_db):
    first = submit_transcript(payload(), "key-1")
    again = submit_transcript(payload(), "key-1")
    assert again.audit_id == first.audit_id and again.duplicate
    assert counts()["audits"] == 1


def test_I2_same_key_different_payload_conflicts(any_db):
    first = submit_transcript(payload(line="Hello."), "key-x")
    with pytest.raises(IdempotencyConflict) as exc:
        submit_transcript(payload(line="Something else entirely."), "key-x")
    assert exc.value.audit_id == first.audit_id
    assert counts()["audits"] == 1


def test_I2_concurrent_duplicate_submissions_create_one_audit(any_db):
    barrier = threading.Barrier(24)

    def go(_: int) -> uuid.UUID:
        barrier.wait()
        return submit_transcript(payload(), "race-key").audit_id

    with ThreadPoolExecutor(24) as ex:
        ids = list(ex.map(go, range(24)))
    assert len(set(ids)) == 1
    assert counts()["audits"] == 1 and counts()["transcripts"] == 1


def test_I2_db_unique_constraint_backs_the_protocol(any_db):
    submit_transcript(payload(), "dup-key")
    with pytest.raises(IntegrityError), write_session() as s:
        s.add(Transcript(call_id="x", idempotency_key="dup-key", payload_hash="h", turns=[], metadata_json={},
                         turn_count=0, char_count=0))


def test_I2_via_api_header(client):
    body = {"call_id": "API-IDEM", "turns": agent_call(OTP_LINE)}
    r1 = client.post("/v1/transcripts", json=body, headers={"Idempotency-Key": "abc"})
    r2 = client.post("/v1/transcripts", json=body, headers={"Idempotency-Key": "abc"})
    assert r1.status_code == 202 and r2.status_code == 200
    assert r1.json()["audit_id"] == r2.json()["audit_id"] and r2.json()["duplicate"] is True
    r3 = client.post("/v1/transcripts", json={**body, "call_id": "OTHER"}, headers={"Idempotency-Key": "abc"})
    assert r3.status_code == 409 and r3.json()["error"]["details"]["existing_audit_id"] == r1.json()["audit_id"]


# --------------------------------------------------------------------------- I3
@pytest.mark.parametrize("behaviour", ["empty", "downgrade", "contradict", "injection_echo"])
def test_I3_llm_cannot_downgrade_or_remove_deterministic_critical(policy_content, behaviour):
    turns = agent_call(OTP_LINE)
    baseline = evaluate_transcript(turns, policy_content, None)
    assert baseline.classification == "critical" and baseline.forced_critical
    llm = LLMService(FakeLLMProvider(behaviour), max_retries=0)
    hybrid = evaluate_transcript(turns, policy_content, llm)
    rule_hybrid = [f for f in hybrid.findings if f.source == "rule"]
    assert rule_hybrid == baseline.findings  # every deterministic finding kept, unchanged
    assert hybrid.classification == "critical"
    assert hybrid.risk_score >= baseline.risk_score  # monotonic: LLM can only add
    assert hybrid.rule_result_hash == baseline.rule_result_hash


# --------------------------------------------------------------------------- I4
BAD_BODIES = [
    ("missing turns", {"call_id": "X"}),
    ("empty turns", {"call_id": "X", "turns": []}),
    ("blank text", {"call_id": "X", "turns": [{"speaker": "agent", "text": "   "}]}),
    ("unknown speaker", {"call_id": "X", "turns": [{"speaker": "narrator", "text": "hi"}]}),
    ("no agent turns", {"call_id": "X", "turns": [{"speaker": "customer", "text": "hi"}]}),
    ("missing call_id", {"turns": [{"speaker": "agent", "text": "hi"}]}),
    ("empty call_id", {"call_id": "  ", "turns": [{"speaker": "agent", "text": "hi"}]}),
    ("both forms", {"call_id": "X", "turns": [{"speaker": "agent", "text": "hi"}], "transcript": "Agent: hi"}),
    ("unprefixed string", {"call_id": "X", "transcript": "hello there"}),
    ("wrong type", {"call_id": "X", "turns": "Agent: hi"}),
    ("turn too long", {"call_id": "X", "turns": [{"speaker": "agent", "text": "a" * 10_001}]}),
    ("too many turns", {"call_id": "X", "turns": [{"speaker": "agent", "text": "hi"}] * 2001}),
]


@pytest.mark.parametrize("name,body", BAD_BODIES, ids=[b[0] for b in BAD_BODIES])
def test_I4_invalid_transcripts_rejected_and_nothing_persisted(client, name, body):
    before = counts()
    for path in ("/v1/transcripts", "/v1/evaluate"):
        r = client.post(path, json=body)
        assert 400 <= r.status_code < 500, (name, r.status_code, r.text)
        assert r.json()["error"]["code"] in ("validation_error", "payload_too_large")
    assert counts() == before


def test_I4_malformed_json_and_empty_body(client):
    before = counts()
    r = client.post("/v1/transcripts", content=b"{not json", headers={"content-type": "application/json"})
    assert r.status_code == 422
    r = client.post("/v1/transcripts", content=b"", headers={"content-type": "application/json"})
    assert r.status_code == 422
    assert counts() == before


def test_I4_oversized_payload_413_before_parsing(client):
    before = counts()
    huge = {"call_id": "BIG", "turns": [{"speaker": "agent", "text": "x" * 9000}] * 200}  # ~1.8 MB
    r = client.post("/v1/transcripts", json=huge)
    assert r.status_code == 413 and r.json()["error"]["code"] == "payload_too_large"
    # chunked upload without Content-Length is counted too
    def gen():  # noqa: ANN202
        yield b'{"call_id":"BIG","turns":['
        for _ in range(400):
            yield b'{"speaker":"agent","text":"' + b"y" * 5000 + b'"},'
        yield b'{"speaker":"agent","text":"end"}]}'
    r = client.post("/v1/transcripts", content=gen(), headers={"content-type": "application/json"})
    assert r.status_code == 413
    assert counts() == before


# --------------------------------------------------------------------------- I5
def test_I5_every_persisted_violation_has_evidence_or_reason(any_db):
    lines = [OTP_LINE, "Your card number is 4111 1111 1111 1111.", "Approval is 100% guaranteed.",
             "You idiot, pay now."]
    for i, line in enumerate(lines):
        submit_transcript(payload(f"E-{i}", line), None)
    submit_transcript(TranscriptIn.model_validate(
        {"call_id": "E-missing", "turns": [{"speaker": "agent", "text": "Hi, calling about your loan."}]}), None)
    drain()
    with read_session() as s:
        vs = s.scalars(select(Violation)).all()
        turns_by_audit = {a.id: t.turns for a, t in s.execute(select(Audit, Transcript).join(
            Transcript, Transcript.id == Audit.transcript_id)).all()}
    assert vs
    for v in vs:
        has_evidence = v.turn_index is not None and v.evidence_text is not None
        assert has_evidence or v.evidence_unavailable_reason
        if has_evidence:  # the quote is exactly the referenced span of the original text
            assert turns_by_audit[v.audit_id][v.turn_index]["text"][v.char_start:v.char_end] == v.evidence_text
    assert any(v.evidence_unavailable_reason for v in vs)  # absence findings use the reason path


def test_I5_schema_rejects_violation_without_evidence_or_reason(any_db):
    submit_transcript(payload(), None)
    drain()
    with read_session() as s:
        run = s.scalars(select(EvaluationRun)).first()
    with pytest.raises((IntegrityError, DBAPIError)), write_session() as s:
        s.add(Violation(run_id=run.id, audit_id=run.audit_id, policy_id="P", rule_id="R", category="c",
                        policy_version=1, severity="high", confidence=0.5, source="rule", explanation="x",
                        recommended_action="y"))


# --------------------------------------------------------------------------- I6
@pytest.mark.parametrize("behaviour", ["raise", "timeout", "garbage", "schema_violation", "huge_latency"])
def test_I6_ai_failure_never_breaks_deterministic_evaluation(policy_content, behaviour):
    turns = agent_call(OTP_LINE)
    baseline = evaluate_transcript(turns, policy_content, None)
    llm = LLMService(FakeLLMProvider(behaviour), max_retries=1, backoff_base_s=0.0)
    out = evaluate_transcript(turns, policy_content, llm)
    assert out.llm_status in ("failed", "timeout", "invalid_output")
    assert out.findings == baseline.findings
    assert out.classification == baseline.classification


def test_I6_circuit_breaker_fails_fast(policy_content):
    provider = FakeLLMProvider("raise")
    llm = LLMService(provider, max_retries=0, breaker=CircuitBreaker(threshold=2, reset_s=60), backoff_base_s=0)
    turns = agent_call(OTP_LINE)
    statuses = [evaluate_transcript(turns, policy_content, llm).llm_status for _ in range(5)]
    assert statuses[:2] == ["failed", "failed"] and statuses[2:] == ["circuit_open"] * 3
    assert provider.calls == 2  # no calls while open


def test_I6_worker_completes_audit_when_ai_is_down(any_db):
    llm = LLMService(FakeLLMProvider("raise"), max_retries=0)
    res = submit_transcript(payload(), None)
    processing.process_claim(claim_next("w"), llm)
    with read_session() as s:
        a = s.get(Audit, res.audit_id)
        run = s.scalars(select(EvaluationRun)).one()
    assert a.status == "completed" and a.classification == "critical"
    assert run.llm_status == "failed" and run.mode == "hybrid"


# --------------------------------------------------------------------------- I7
def test_I7_same_input_same_policy_identical_result(policy_content):
    from voiceguard.rules import engine as eng_mod

    turns = agent_call(OTP_LINE, "Interest is six percent.", "You st*pid fool.")
    hashes = set()
    for i in range(30):
        if i % 10 == 0:
            eng_mod._engine_cache.clear()  # also identical across freshly compiled engines
        hashes.add(evaluate_transcript(turns, policy_content, None).result_hash)
    assert len(hashes) == 1


def test_I7_evaluation_runs_record_hashes_and_reevaluation_matches(any_db):
    res = submit_transcript(payload(), None)
    drain()
    processing.process_claim(claim_specific(res.audit_id, "re", (AuditStatus.COMPLETED,)), NO_LLM, "reevaluate")
    with read_session() as s:
        runs = s.scalars(select(EvaluationRun).order_by(EvaluationRun.run_number)).all()
    assert [r.run_number for r in runs] == [1, 2]
    assert runs[0].input_hash == runs[1].input_hash and runs[0].policy_hash == runs[1].policy_hash
    assert runs[0].result_hash == runs[1].result_hash and runs[0].rule_result_hash == runs[1].rule_result_hash
    assert len(runs[0].input_hash) == 64 and runs[0].policy_version == 1


# --------------------------------------------------------------------------- I8
def test_I8_parallel_workers_never_double_process(any_db):
    n_jobs, n_workers = 120, 12
    ids = {submit_transcript(payload(f"P-{i}"), None).audit_id for i in range(n_jobs)}
    barrier = threading.Barrier(n_workers)

    def worker(k: int) -> int:
        barrier.wait()
        return drain(f"w{k}")

    with ThreadPoolExecutor(n_workers) as ex:
        processed = sum(ex.map(worker, range(n_workers)))
    assert processed == n_jobs
    with read_session() as s:
        assert s.scalar(select(func.count()).select_from(EvaluationRun)) == n_jobs
        assert s.scalar(select(func.max(EvaluationRun.run_number))) == 1
        per_audit = s.execute(select(AuditEvent.audit_id, func.count()).where(AuditEvent.event_type == "evaluated")
                              .group_by(AuditEvent.audit_id)).all()
        statuses = set(s.scalars(select(Audit.status)).all())
    assert {a for a, _ in per_audit} == ids and all(n == 1 for _, n in per_audit)
    assert statuses == {"completed"}


def test_I8_concurrent_duplicate_submissions_and_workers(any_db):
    """Duplicate submissions racing with workers: still exactly one audit and one run per key."""
    keys = [f"k-{i}" for i in range(20)]
    stop = threading.Event()

    def submitter(_: int) -> None:
        for k in keys:
            submit_transcript(payload(k), k)

    def worker(k: int) -> None:
        while not stop.is_set():
            if drain(f"w{k}") == 0:
                stop.wait(0.01)

    with ThreadPoolExecutor(12) as ex:
        workers = [ex.submit(worker, k) for k in range(4)]
        list(ex.map(submitter, range(8)))
        while counts()["evaluation_runs"] < len(keys):
            threading.Event().wait(0.02)
        stop.set()
        for w in workers:
            w.result()
    c = counts()
    assert c["audits"] == c["transcripts"] == c["evaluation_runs"] == len(keys)


def test_I8_stale_worker_is_fenced_after_lease_expiry(any_db):
    res = submit_transcript(payload(), None)
    stale = claim_next("slow-worker")
    with write_session() as s:  # simulate the slow worker's lease running out
        s.execute(update(Audit).where(Audit.id == res.audit_id).values(lease_expires_at=utcnow() - timedelta(seconds=1)))
    assert reap_expired_leases() == 1
    fresh = claim_next("healthy-worker")
    assert fresh is not None and fresh.token != stale.token
    assert processing.process_claim(fresh, NO_LLM) == "completed"
    assert processing.process_claim(stale, NO_LLM) == "lost"  # stale result discarded
    assert counts()["evaluation_runs"] == 1


def test_I8_claim_is_exclusive(any_db):
    res = submit_transcript(payload(), None)
    a = claim_specific(res.audit_id, "x")
    assert a is not None
    assert claim_specific(res.audit_id, "y") is None
    assert claim_next("z") is None


# --------------------------------------------------------------------------- I9
@pytest.mark.parametrize("table", ["audit_events", "evaluation_runs", "violations"])
def test_I9_append_only_tables_reject_update_and_delete(any_db, table):
    submit_transcript(payload(), None)
    drain()
    with pytest.raises(DBAPIError), write_session() as s:
        s.execute(text(f"DELETE FROM {table}"))
    col = {"audit_events": "event_type", "evaluation_runs": "classification", "violations": "severity"}[table]
    with pytest.raises(DBAPIError), write_session() as s:
        s.execute(text(f"UPDATE {table} SET {col} = 'low'"))


def test_I9_reevaluation_appends_new_run_and_keeps_history(any_db, policy_content):
    from voiceguard.services import policy_service

    res = submit_transcript(payload(line="Interest rate is 9 percent."), None)
    drain()
    with read_session() as s:
        run1 = s.scalars(select(EvaluationRun)).one()
        v1 = s.scalars(select(Violation).where(Violation.run_id == run1.id)).all()
    # policy changes live: widen the configured rate range -> 9% is now allowed
    new = {**policy_content, "product_facts": [
        {**f, "min": 8.0} if f["id"] == "personal_loan_rate" else f for f in policy_content["product_facts"]]}
    policy_service.create_policy_version(new, "widen rate floor")
    processing.process_claim(claim_specific(res.audit_id, "re", (AuditStatus.COMPLETED,)), NO_LLM, "reevaluate")
    with read_session() as s:
        runs = s.scalars(select(EvaluationRun).order_by(EvaluationRun.run_number)).all()
        old = s.scalars(select(Violation).where(Violation.run_id == run1.id)).all()
        audit = s.get(Audit, res.audit_id)
        events = [e.event_type for e in s.scalars(select(AuditEvent).where(AuditEvent.audit_id == res.audit_id)
                                                     .order_by(AuditEvent.created_at))]
    assert [(r.run_number, r.policy_version) for r in runs] == [(1, 1), (2, 2)]
    assert [v.id for v in old] == [v.id for v in v1] and any(v.policy_id == "POLICY_CONTRADICTION" for v in old)
    assert audit.latest_run_id == runs[1].id and audit.policy_version == 2
    assert events.count("evaluated") == 2


# --------------------------------------------------------------------------- I10
def test_I10_failure_is_observable_retried_dead_lettered_and_requeueable(any_db, monkeypatch):
    def boom(*_a, **_k):  # noqa: ANN002, ANN003, ANN202
        raise RuntimeError("injected evaluator fault")

    monkeypatch.setattr(processing, "_evaluator", boom)
    res = submit_transcript(payload(), None)
    statuses = []
    for _ in range(3):
        with write_session() as s:  # skip backoff wait
            s.execute(update(Audit).where(Audit.id == res.audit_id).values(available_at=utcnow()))
        statuses.append(processing.process_claim(claim_next("w"), NO_LLM))
    assert statuses == ["failed", "failed", "dead_letter"]
    assert claim_next("w") is None  # dead letters are not auto-retried
    with read_session() as s:
        a = s.get(Audit, res.audit_id)
        ev = [e.event_type for e in s.scalars(select(AuditEvent).where(AuditEvent.audit_id == res.audit_id)
                                                 .order_by(AuditEvent.created_at))]
    assert a.status == "dead_letter" and "injected evaluator fault" in a.last_error and a.attempts == 3
    assert ev.count("processing_failed") == 2 and ev[-1] == "dead_lettered"

    monkeypatch.setattr(processing, "_evaluator", evaluate_transcript)  # fault fixed
    assert requeue(res.audit_id, "operator fixed root cause") == "queued"
    assert drain() == 1
    with read_session() as s:
        a = s.get(Audit, res.audit_id)
    assert a.status == "completed" and a.last_error is None


def test_I10_reaper_recovers_stuck_job(any_db):
    res = submit_transcript(payload(), None)
    claim_next("crashing-worker")  # claims then "crashes" (never completes)
    with write_session() as s:
        s.execute(update(Audit).where(Audit.id == res.audit_id).values(lease_expires_at=utcnow() - timedelta(seconds=5)))
    assert reap_expired_leases() == 1
    with read_session() as s:
        a = s.get(Audit, res.audit_id)
        ev = s.scalar(select(AuditEvent.event_type).where(AuditEvent.audit_id == res.audit_id)
                      .order_by(AuditEvent.created_at.desc()).limit(1))
    assert a.status == "failed" and "lease expired" in a.last_error and ev == "lease_expired"
    with write_session() as s:
        s.execute(update(Audit).where(Audit.id == res.audit_id).values(available_at=utcnow()))
    assert drain() == 1


def test_I10_manual_retry_endpoint(client, monkeypatch):
    monkeypatch.setattr(processing, "_evaluator", lambda *a, **k: (_ for _ in ()).throw(ValueError("bad")))
    audit_id = client.post("/v1/transcripts", json={"call_id": "R1", "turns": agent_call(OTP_LINE)}).json()["audit_id"]
    processing.process_claim(claim_next("w"), NO_LLM)
    assert client.get(f"/v1/audits/{audit_id}").json()["status"] == "failed"
    monkeypatch.setattr(processing, "_evaluator", evaluate_transcript)
    r = client.post(f"/v1/audits/{audit_id}/retry")
    assert r.status_code == 202 and r.json()["status"] == "queued"
    assert client.post(f"/v1/audits/{audit_id}/retry").status_code == 409  # only failed/dead_letter
    drain()
    assert client.get(f"/v1/audits/{audit_id}").json()["status"] == "completed"

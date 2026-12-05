"""End-to-end API flow: ingestion -> worker processing -> persisted audit with evidence."""
from __future__ import annotations

from tests.conftest import OPEN, sample_payload
from voiceguard.services.llm import LLMService
from voiceguard.services.processing import process_claim
from voiceguard.workers.queue import claim_next


def drain() -> int:
    n = 0
    while (claim := claim_next("test-worker")) is not None:
        process_claim(claim, LLMService(None))
        n += 1
    return n


def test_async_submit_then_worker_completes(client):
    r = client.post("/v1/transcripts", json=sample_payload("CALL-1"))
    assert r.status_code == 202, r.text
    audit_id = r.json()["audit_id"]
    assert client.get(f"/v1/audits/{audit_id}").json()["status"] == "queued"
    assert drain() == 1
    detail = client.get(f"/v1/audits/{audit_id}").json()
    assert detail["status"] == "completed"
    assert detail["classification"] == "critical"
    v = next(v for v in detail["violations"] if v["policy_id"] == "CRED_REQUEST")
    assert v["evidence"]["quote"] in detail["transcript"]["turns"][v["evidence"]["turn_index"]]["text"]
    assert [e["event_type"] for e in detail["events"]] == ["received", "claimed", "evaluated"]


def test_sync_evaluate_endpoint(client):
    r = client.post("/v1/evaluate", json={"call_id": "SYNC-1", "transcript":
                                          f"Agent: {OPEN}\nCustomer: hi\nAgent: Your rate is 12% per annum."})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "completed"
    assert body["classification"] == "compliant"
    assert body["violations"] == []
    assert body["latest_run"]["rule_result_hash"]


def test_sync_mode_query_param(client):
    r = client.post("/v1/transcripts?mode=sync", json=sample_payload("SYNC-2"))
    assert r.status_code == 200
    assert r.json()["classification"] == "critical"


def test_batch_partial_failure(client):
    items = [sample_payload("B-1"), {"call_id": "B-2", "turns": []}, sample_payload("B-3")]
    r = client.post("/v1/transcripts/batch", json={"items": items})
    assert r.status_code == 207
    res = r.json()["results"]
    assert res[0]["audit_id"] and res[2]["audit_id"]
    assert res[1]["error"]["code"] == "validation_error" and res[1]["audit_id"] is None
    assert client.get("/v1/audits").json()["total"] == 2


def test_list_filters(client):
    client.post("/v1/evaluate", json=sample_payload("FILTER-CRIT"))
    client.post("/v1/evaluate", json={"call_id": "FILTER-OK", "turns": [{"speaker": "agent", "text": OPEN}]})
    assert client.get("/v1/audits", params={"classification": "critical"}).json()["total"] == 1
    assert client.get("/v1/audits", params={"call_id": "FILTER"}).json()["total"] == 2
    assert client.get("/v1/audits", params={"category": "credential_request"}).json()["items"][0]["call_id"] == "FILTER-CRIT"
    assert client.get("/v1/audits", params={"severity": "critical"}).json()["total"] == 1
    assert client.get("/v1/audits", params={"limit": 1}).json()["items"].__len__() == 1


def test_analytics_and_health(client):
    client.post("/v1/evaluate", json=sample_payload())
    s = client.get("/v1/analytics/summary").json()
    assert s["total_analyzed"] == 1 and s["critical"] == 1 and s["compliance_rate_pct"] == 0.0
    v = client.get("/v1/analytics/violations").json()
    assert v["by_category"][0]["category"] == "credential_request"
    assert client.get("/v1/analytics/trend").json()["series"][0]["total"] == 1
    h = client.get("/v1/health").json()
    assert h["components"]["database"]["status"] == "ok"
    assert h["components"]["ai_provider"]["status"] == "disabled"


def test_raw_transcript_string_and_aliases(client):
    text = f"Bot: {OPEN}\nUser: hello\nAssistant: Kindly share your CVV please.\n  continuation line"
    body = client.post("/v1/evaluate", json={"call_id": "RAW-1", "transcript": text}).json()
    assert body["transcript"]["turns"][2]["text"].endswith("continuation line")
    assert {v["policy_id"] for v in body["violations"]} == {"CRED_REQUEST"}


def test_unknown_audit_404(client):
    r = client.get("/v1/audits/00000000-0000-0000-0000-000000000000")
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"


def test_policy_get_and_versioned_put(client, policy_content):
    g = client.get("/v1/policies").json()
    assert g["active_version"] == 1
    new = dict(policy_content, version_label="test-2")
    r = client.put("/v1/policies", json={"content": new, "note": "tighten"})
    assert r.status_code == 200 and r.json()["version"] == 2
    assert client.get("/v1/policies").json()["active_version"] == 2
    assert client.get("/v1/policies/1").json()["is_active"] is False


def test_invalid_policy_rejected(client, policy_content):
    bad = dict(policy_content)
    bad["policies"] = [dict(policy_content["policies"][0], rules=[dict(policy_content["policies"][0]["rules"][0],
                                                                       objects=["(unclosed"])])]
    r = client.put("/v1/policies", json={"content": bad})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_policy"
    assert client.get("/v1/policies").json()["active_version"] == 1

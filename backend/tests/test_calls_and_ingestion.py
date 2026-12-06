"""Tests for call ingestion, duplicate rejection, validation, and oversized transcripts."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.config import settings
from app.models.entities import Agent


def test_ingest_call_with_structured_transcript_and_get_detail(
    api_client: TestClient,
) -> None:
    payload = {
        "external_call_id": "call-ext-1001",
        "external_agent_id": "voice-agent-alpha",
        "agent_name": "Collections Assistant",
        "customer_id": "cust-77",
        "channel": "voice",
        "duration_seconds": 145,
        "transcript": [
            {"speaker": "customer", "text": "Hi, what is my loan balance?"},
            {"speaker": "assistant", "text": "Let me verify your identity first."},
        ],
        "metadata": {"region": "us-east"},
    }

    create_resp = api_client.post("/api/v1/calls", json=payload)
    assert create_resp.status_code == 201
    created = create_resp.json()
    assert created["external_call_id"] == "call-ext-1001"
    assert created["status"] == "pending"
    assert created["risk_score"] is None
    assert created["transcript"][1]["speaker"] == "agent"
    assert created["transcript"][1]["turn_index"] == 1
    assert len(created["transcript_hash"]) == 64

    list_resp = api_client.get("/api/v1/calls")
    assert list_resp.status_code == 200
    assert list_resp.json()["total"] == 1

    detail_resp = api_client.get(f"/api/v1/calls/{created['id']}")
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert detail["agent"]["external_agent_id"] == "voice-agent-alpha"
    assert detail["violations"] == []
    assert detail["audit_logs"] == []


def test_ingest_call_with_raw_text_transcript_and_existing_agent_id(
    api_client: TestClient, db_session
) -> None:
    agent = Agent(external_agent_id="agent-existing", name="Existing Agent")
    db_session.add(agent)
    db_session.commit()
    db_session.refresh(agent)

    resp = api_client.post(
        "/api/v1/calls",
        json={
            "external_call_id": "call-raw-1",
            "agent_id": agent.id,
            "transcript": "Customer: Hello there\nAgent: Welcome to support!",
        },
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["agent_id"] == agent.id
    assert [t["speaker"] for t in body["transcript"]] == ["customer", "agent"]


def test_duplicate_external_call_id_returns_409(api_client: TestClient) -> None:
    payload = {
        "external_call_id": "dup-call-1",
        "external_agent_id": "agent-1",
        "transcript": [{"speaker": "agent", "text": "Hello!"}],
    }
    first = api_client.post("/api/v1/calls", json=payload)
    assert first.status_code == 201

    second = api_client.post("/api/v1/calls", json=payload)
    assert second.status_code == 409
    assert "dup-call-1" in second.json()["detail"]


def test_call_ingestion_validation_errors(api_client: TestClient) -> None:
    # Empty transcript list
    resp_empty = api_client.post(
        "/api/v1/calls",
        json={
            "external_call_id": "bad-1",
            "external_agent_id": "agent-1",
            "transcript": [],
        },
    )
    assert resp_empty.status_code == 422

    # Invalid speaker role
    resp_speaker = api_client.post(
        "/api/v1/calls",
        json={
            "external_call_id": "bad-2",
            "external_agent_id": "agent-1",
            "transcript": [{"speaker": "moderator", "text": "Hello"}],
        },
    )
    assert resp_speaker.status_code == 422

    # Missing both agent_id and external_agent_id
    resp_no_agent = api_client.post(
        "/api/v1/calls",
        json={
            "external_call_id": "bad-3",
            "transcript": [{"speaker": "agent", "text": "Hello"}],
        },
    )
    assert resp_no_agent.status_code == 422

    # Non-existent explicit agent_id
    resp_missing_agent = api_client.post(
        "/api/v1/calls",
        json={
            "external_call_id": "bad-4",
            "agent_id": "00000000-0000-0000-0000-000000000000",
            "transcript": [{"speaker": "agent", "text": "Hello"}],
        },
    )
    assert resp_missing_agent.status_code == 404


def test_oversized_transcript_by_chars_and_turns_is_rejected(
    api_client: TestClient, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "max_transcript_chars", 120)
    monkeypatch.setattr(settings, "max_transcript_turns", 5)

    # Exceeds max_transcript_chars
    resp_chars = api_client.post(
        "/api/v1/calls",
        json={
            "external_call_id": "oversized-chars",
            "external_agent_id": "agent-1",
            "transcript": [{"speaker": "agent", "text": "x" * 150}],
        },
    )
    assert resp_chars.status_code == 422
    assert "maximum allowed length" in resp_chars.json()["detail"]

    # Exceeds max_transcript_turns
    resp_turns = api_client.post(
        "/api/v1/calls",
        json={
            "external_call_id": "oversized-turns",
            "external_agent_id": "agent-1",
            "transcript": [
                {"speaker": "agent", "text": "ok"} for _ in range(6)
            ],
        },
    )
    assert resp_turns.status_code == 422
    assert "maximum allowed turns" in resp_turns.json()["detail"]


def test_get_unknown_call_returns_404(api_client: TestClient) -> None:
    resp = api_client.get("/api/v1/calls/nonexistent-call-id")
    assert resp.status_code == 404

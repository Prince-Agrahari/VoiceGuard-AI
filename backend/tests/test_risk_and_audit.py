"""Tests for deterministic risk scoring boundaries, repeated audits, and transaction rollback."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.entities import AuditLog, Call, Policy, Violation
from app.models.enums import CallStatus, PolicyCategory, RiskLevel, Severity
from app.services.audit_service import AuditService
from app.services.call_service import ingest_call
from app.services.policy_service import create_policy
from app.services.risk_scoring import calculate_risk_score, classify_risk_level


@dataclass
class _MockViolation:
    severity: str
    confidence: float
    category: str
    fingerprint: str


def test_risk_score_boundaries_and_determinism() -> None:
    # Zero violations -> 0.0 (low)
    empty_risk = calculate_risk_score([])
    assert empty_risk.score == 0.0
    assert empty_risk.level == RiskLevel.LOW.value

    # Single low violation -> 15 * 0.8 = 12.0 (low)
    low_risk = calculate_risk_score(
        [_MockViolation(Severity.LOW.value, 0.8, "unsupported_claim", "fp1")]
    )
    assert low_risk.score == 12.0
    assert low_risk.level == RiskLevel.LOW.value

    # Single medium violation -> 35 * 0.9 = 31.5 (medium)
    med_risk = calculate_risk_score(
        [_MockViolation(Severity.MEDIUM.value, 0.9, "unsupported_claim", "fp2")]
    )
    assert med_risk.score == 31.5
    assert med_risk.level == RiskLevel.MEDIUM.value

    # Single high violation -> 65 * 0.95 = 61.75 (high)
    high_risk = calculate_risk_score(
        [_MockViolation(Severity.HIGH.value, 0.95, "financial_misinformation", "fp3")]
    )
    assert high_risk.score == 61.75
    assert high_risk.level == RiskLevel.HIGH.value

    # Single critical violation -> 90 * 0.95 = 85.5 (critical)
    crit_risk = calculate_risk_score(
        [_MockViolation(Severity.CRITICAL.value, 0.95, "privacy_violation", "fp4")]
    )
    assert crit_risk.score == 85.5
    assert crit_risk.level == RiskLevel.CRITICAL.value

    # Saturation cap at 100.0 even with multiple critical violations
    many_crit = [
        _MockViolation(Severity.CRITICAL.value, 1.0, "privacy_violation", f"c{i}")
        for i in range(4)
    ]
    capped = calculate_risk_score(many_crit)
    assert capped.score == 100.0
    assert capped.level == RiskLevel.CRITICAL.value

    # Many low violations stay bounded below high-risk threshold via diminishing returns
    many_low = [
        _MockViolation(Severity.LOW.value, 1.0, "unsupported_claim", f"l{i}")
        for i in range(15)
    ]
    low_saturated = calculate_risk_score(many_low)
    assert 0.0 <= low_saturated.score <= 30.0

    # Band classification edge checks
    assert classify_risk_level(0.0) == "low"
    assert classify_risk_level(24.99) == "low"
    assert classify_risk_level(25.0) == "medium"
    assert classify_risk_level(59.99) == "medium"
    assert classify_risk_level(60.0) == "high"
    assert classify_risk_level(84.99) == "high"
    assert classify_risk_level(85.0) == "critical"
    assert classify_risk_level(100.0) == "critical"

    # Order-independent determinism
    items = [
        _MockViolation(Severity.LOW.value, 0.8, "unsupported_claim", "a"),
        _MockViolation(Severity.HIGH.value, 0.9, "financial_misinformation", "b"),
        _MockViolation(Severity.MEDIUM.value, 0.85, "unauthorized_action", "c"),
    ]
    assert calculate_risk_score(items).score == calculate_risk_score(list(reversed(items))).score


def test_repeated_audit_requests_do_not_create_duplicate_violations(
    seeded_client: TestClient, db_session: Session
) -> None:
    call_resp = seeded_client.post(
        "/api/v1/calls",
        json={
            "external_call_id": "repeat-audit-call",
            "external_agent_id": "agent-repeat",
            "transcript": [
                {"speaker": "customer", "text": "Should I invest?"},
                {
                    "speaker": "agent",
                    "text": "Yes, I guarantee 20% annual returns and I will bypass the verification for you.",
                },
            ],
        },
    )
    assert call_resp.status_code == 201
    call_id = call_resp.json()["id"]

    first_audit = seeded_client.post(f"/api/v1/calls/{call_id}/audit")
    assert first_audit.status_code == 200
    first_body = first_audit.json()
    assert first_body["repeated_audit"] is False
    assert first_body["new_violations_created"] >= 2
    initial_count = first_body["violations_found"]

    second_audit = seeded_client.post(f"/api/v1/calls/{call_id}/audit")
    assert second_audit.status_code == 200
    second_body = second_audit.json()
    assert second_body["repeated_audit"] is True
    assert second_body["new_violations_created"] == 0
    assert second_body["violations_found"] == initial_count
    assert second_body["risk_score"] == first_body["risk_score"]

    persisted_violations = db_session.scalar(
        select(func.count(Violation.id)).where(Violation.call_id == call_id)
    )
    persisted_logs = db_session.scalar(
        select(func.count(AuditLog.id)).where(AuditLog.call_id == call_id)
    )
    assert persisted_violations == initial_count
    assert persisted_logs == 2


def test_disabled_policies_are_ignored_during_audit(
    api_client: TestClient,
) -> None:
    disabled_policy = api_client.post(
        "/api/v1/policies",
        json={
            "code": "FIN-DISABLED",
            "name": "Disabled Financial Policy",
            "description": "Should not fire while disabled.",
            "category": PolicyCategory.FINANCIAL_MISINFORMATION.value,
            "severity": "critical",
            "enabled": False,
        },
    )
    assert disabled_policy.status_code == 201

    call_resp = api_client.post(
        "/api/v1/calls",
        json={
            "external_call_id": "disabled-policy-call",
            "external_agent_id": "agent-1",
            "transcript": [
                {
                    "speaker": "agent",
                    "text": "We guarantee 30% risk-free returns every single year.",
                }
            ],
        },
    )
    call_id = call_resp.json()["id"]

    audit_resp = api_client.post(f"/api/v1/calls/{call_id}/audit")
    assert audit_resp.status_code == 200
    body = audit_resp.json()
    assert body["policies_evaluated_count"] == 0
    assert body["violations_found"] == 0
    assert body["risk_score"] == 0.0
    assert body["policy_snapshots"] == []


def test_audit_transaction_rollback_leaves_clean_state_on_failure(
    db_session: Session, monkeypatch
) -> None:
    create_policy(
        db_session,
        code="FIN-TX-TEST",
        name="Financial Check",
        description="Detects guaranteed returns.",
        category=PolicyCategory.FINANCIAL_MISINFORMATION.value,
        severity=Severity.HIGH.value,
        enabled=True,
    )
    call = ingest_call(
        db_session,
        external_call_id="tx-rollback-call",
        external_agent_id="tx-agent",
        transcript=[
            {"speaker": "agent", "text": "We guarantee 50% returns with zero risk."}
        ],
    )

    def _boom(_violations):
        raise RuntimeError("Simulated risk scoring failure")

    monkeypatch.setattr("app.services.audit_service.calculate_risk_score", _boom)

    try:
        AuditService().audit_call(db_session, call.id)
        raised = False
    except RuntimeError:
        raised = True

    assert raised is True

    db_session.expire_all()
    reloaded_call = db_session.scalar(select(Call).where(Call.id == call.id))
    assert reloaded_call is not None
    assert reloaded_call.status == CallStatus.PENDING.value
    assert reloaded_call.risk_score is None
    assert db_session.scalar(select(func.count(Violation.id))) == 0
    assert db_session.scalar(select(func.count(AuditLog.id))) == 0

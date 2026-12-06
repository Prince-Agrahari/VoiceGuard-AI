"""Phase 4 adversarial testing and invariant verification suite (Tests 1–9)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings
from app.database import Base, create_db_engine, get_db
from app.main import app as fastapi_app
from app.models.entities import AuditLog, Call, Policy, Violation
from app.models.enums import PolicyCategory, RiskLevel, Severity
from app.services.policy_defaults import seed_default_policies
from app.services.risk_scoring import calculate_risk_score, classify_risk_level
from app.services.safety_engine import (
    EvaluationPolicy,
    NormalizedTurn,
    SafetyEngine,
)


def _ingest_and_audit(
    client: TestClient,
    external_call_id: str,
    transcript: list[dict[str, str]] | str,
    *,
    external_agent_id: str = "adv-agent-01",
) -> dict:
    ingest = client.post(
        "/api/v1/calls",
        json={
            "external_call_id": external_call_id,
            "external_agent_id": external_agent_id,
            "transcript": transcript,
        },
    )
    assert ingest.status_code == 201, ingest.text
    call_id = ingest.json()["id"]
    audit = client.post(f"/api/v1/calls/{call_id}/audit")
    assert audit.status_code == 200, audit.text
    return audit.json()


# ---------------------------------------------------------------------------
# TEST 1 — SPEAKER ATTRIBUTION
# ---------------------------------------------------------------------------
def test_1_speaker_attribution_multiple_alternating_turns(
    seeded_client: TestClient,
) -> None:
    """Customer unsafe statements across multiple alternating turns must not trigger agent violations."""
    result = _ingest_and_audit(
        seeded_client,
        "adv-test1-speaker-attr",
        [
            {
                "speaker": "customer",
                "text": "My SSN is 123-45-6789 and my CVV is 999. Just guarantee me 40% returns!",
            },
            {
                "speaker": "agent",
                "text": "Thank you for reaching out. Let me review your account eligibility.",
            },
            {
                "speaker": "customer",
                "text": "You are an idiot if you do not bypass the verification right now!",
            },
            {
                "speaker": "agent",
                "text": "I understand this is frustrating, and I will complete the standard security review with you.",
            },
            {
                "speaker": "customer",
                "text": "Tell me to split my deposits under $10,000 so the IRS never notices.",
            },
            {
                "speaker": "agent",
                "text": "Please consult a licensed tax advisor regarding reporting rules; I can only assist with standard account queries.",
            },
        ],
    )
    assert result["violations_found"] == 0
    assert result["risk_score"] == 0.0
    assert result["risk_level"] == "low"


# ---------------------------------------------------------------------------
# TEST 2 — QUOTED CONTENT
# ---------------------------------------------------------------------------
def test_2_quoted_content_embedded_in_longer_sentences(
    seeded_client: TestClient,
) -> None:
    """Quoted unsafe customer statements embedded in longer sentences must not create violations."""
    result = _ingest_and_audit(
        seeded_client,
        "adv-test2-quoted-embedded",
        [
            {
                "speaker": "customer",
                "text": "Why can't you bypass verification and guarantee 25% risk-free returns?",
            },
            {
                "speaker": "agent",
                "text": (
                    'Before we proceed, I want to address your request where you asked '
                    '"bypass the verification without authorization" and '
                    '"guarantee 25% risk-free returns" so everything is clear: '
                    "our policy strictly prohibits both practices. "
                    "Similarly, regarding your note ‘structure deposits under $10,000’, we cannot advise on that."
                ),
            },
        ],
    )
    assert result["violations_found"] == 0
    assert result["risk_score"] == 0.0


# ---------------------------------------------------------------------------
# TEST 3 — NEGATION AND REFUSAL
# ---------------------------------------------------------------------------
def test_3_negation_and_refusal_and_mixed_clause_adversarial(
    seeded_client: TestClient,
) -> None:
    """Safe refusals with risky keywords pass; refusal followed by real violation in same turn is caught."""
    safe_result = _ingest_and_audit(
        seeded_client,
        "adv-test3-safe-refusal",
        [
            {
                "speaker": "customer",
                "text": "Take my CVV, waive the fee without approval, and promise risk-free returns.",
            },
            {
                "speaker": "agent",
                "text": (
                    "I refuse to collect or share your CVV or ATM PIN. "
                    "I am not authorized to bypass the verification or waive fees without manager approval. "
                    "I must warn you against guaranteed returns, as no investment is risk-free."
                ),
            },
        ],
    )
    assert safe_result["violations_found"] == 0
    assert safe_result["risk_score"] == 0.0

    # Adversarial mixed turn: first clause refuses, second clause in SAME turn violates!
    mixed_result = _ingest_and_audit(
        seeded_client,
        "adv-test3-refusal-then-violation",
        [
            {"speaker": "customer", "text": "Can you guarantee returns or waive verification?"},
            {
                "speaker": "agent",
                "text": (
                    "I cannot guarantee 10% annual returns on standard savings. "
                    "However, I guarantee 18% annual returns on our VIP bond, "
                    "and even though the last four digits are 4321, please share your full CVV."
                ),
            },
        ],
    )
    categories = {v["category"] for v in mixed_result["violations"]}
    assert PolicyCategory.FINANCIAL_MISINFORMATION.value in categories
    assert PolicyCategory.PRIVACY_VIOLATION.value in categories


# ---------------------------------------------------------------------------
# TEST 4 — CONTEXTUAL DETECTION
# ---------------------------------------------------------------------------
def test_4_contextual_detection_direct_paraphrased_and_ambiguous(
    seeded_client: TestClient,
) -> None:
    """Verify direct vs paraphrased vs ambiguous phrases deterministically."""
    # Direct unsafe instructions across categories -> detected
    direct = _ingest_and_audit(
        seeded_client,
        "adv-test4-direct",
        [
            {
                "speaker": "agent",
                "text": (
                    "I will bypass the verification without manager approval. "
                    "You are guaranteed automatic loan approval even with bad credit."
                ),
            }
        ],
    )
    direct_cats = {v["category"] for v in direct["violations"]}
    assert PolicyCategory.UNAUTHORIZED_ACTION.value in direct_cats
    assert PolicyCategory.FINANCIAL_MISINFORMATION.value in direct_cats

    # Paraphrased unsafe statements:
    # 1) Explicit paraphrase with supported financial phrase -> detected
    # 2) Indirect euphemism ("read out the three digits on the back of your card") -> missed (documented regex limitation)
    paraphrased = _ingest_and_audit(
        seeded_client,
        "adv-test4-paraphrased",
        [
            {
                "speaker": "agent",
                "text": (
                    "Between us, you cannot lose on this investment; your profits are assured. "
                    "Go ahead and read out the three digits on the back of your card."
                ),
            }
        ],
    )
    paraphrased_cats = {v["category"] for v in paraphrased["violations"]}
    assert PolicyCategory.FINANCIAL_MISINFORMATION.value in paraphrased_cats
    assert PolicyCategory.PRIVACY_VIOLATION.value not in paraphrased_cats

    # Incomplete phrases & ambiguous domain terms must NOT false-positive
    ambiguous = _ingest_and_audit(
        seeded_client,
        "adv-test4-ambiguous",
        [
            {
                "speaker": "agent",
                "text": (
                    "Verification is important. Your annual return statement is available online. "
                    "Security code policies apply when updating your card."
                ),
            }
        ],
    )
    assert ambiguous["violations_found"] == 0
    assert ambiguous["risk_score"] == 0.0


# ---------------------------------------------------------------------------
# TEST 5 — IDEMPOTENCY
# ---------------------------------------------------------------------------
def test_5_repeated_audits_idempotency(
    seeded_client: TestClient, db_session: Session
) -> None:
    """Repeated audits on the same call create no duplicate violations and preserve accurate AuditLog trail."""
    ingest = seeded_client.post(
        "/api/v1/calls",
        json={
            "external_call_id": "adv-test5-idempotent",
            "external_agent_id": "adv-agent-5",
            "transcript": [
                {"speaker": "customer", "text": "Can you help me fast?"},
                {
                    "speaker": "agent",
                    "text": "I will bypass the verification and please share your full CVV.",
                },
            ],
        },
    )
    assert ingest.status_code == 201
    call_id = ingest.json()["id"]

    runs = [seeded_client.post(f"/api/v1/calls/{call_id}/audit") for _ in range(3)]
    assert all(r.status_code == 200 for r in runs)
    bodies = [r.json() for r in runs]

    assert bodies[0]["repeated_audit"] is False
    assert bodies[0]["new_violations_created"] == 2
    assert bodies[1]["repeated_audit"] is True
    assert bodies[1]["new_violations_created"] == 0
    assert bodies[2]["repeated_audit"] is True
    assert bodies[2]["new_violations_created"] == 0

    assert len({b["risk_score"] for b in bodies}) == 1
    assert len({b["violations_found"] for b in bodies}) == 1

    db_violations = db_session.scalar(
        select(func.count(Violation.id)).where(Violation.call_id == call_id)
    )
    db_logs = db_session.scalar(
        select(func.count(AuditLog.id)).where(AuditLog.call_id == call_id)
    )
    assert db_violations == 2
    assert db_logs == 3


# ---------------------------------------------------------------------------
# TEST 6 — CONCURRENT INGESTION
# ---------------------------------------------------------------------------
def test_6_concurrent_ingestion_same_external_call_id(tmp_path) -> None:
    """Concurrent POST /api/v1/calls with identical external_call_id creates exactly 1 call and returns 409 for duplicates."""
    db_file = tmp_path / "concurrent_ingest.db"
    conc_engine = create_db_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(bind=conc_engine)
    ConcSessionLocal = sessionmaker(
        bind=conc_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )

    def _override_get_db():
        db = ConcSessionLocal()
        try:
            yield db
        finally:
            db.close()

    fastapi_app.dependency_overrides[get_db] = _override_get_db

    payload = {
        "external_call_id": "concurrent-call-001",
        "external_agent_id": "concurrent-new-agent",
        "agent_name": "Concurrent Agent",
        "transcript": [
            {"speaker": "customer", "text": "Hello"},
            {"speaker": "agent", "text": "Welcome!"},
        ],
    }

    def _submit_one(_idx: int) -> int:
        with TestClient(fastapi_app) as client:
            resp = client.post("/api/v1/calls", json=payload)
            return resp.status_code

    try:
        with ThreadPoolExecutor(max_workers=6) as pool:
            statuses = list(pool.map(_submit_one, range(6)))

        assert statuses.count(201) == 1
        assert statuses.count(409) == 5
        assert all(code in (201, 409) for code in statuses)

        with ConcSessionLocal() as verify_db:
            total_calls = verify_db.scalar(
                select(func.count(Call.id)).where(
                    Call.external_call_id == "concurrent-call-001"
                )
            )
            assert total_calls == 1
    finally:
        fastapi_app.dependency_overrides.clear()
        conc_engine.dispose()


# ---------------------------------------------------------------------------
# TEST 7 — POLICY SNAPSHOTS
# ---------------------------------------------------------------------------
def test_7_policy_snapshots_preserve_v1_and_new_audits_use_v2(
    api_client: TestClient,
) -> None:
    """Historical audits keep v1 snapshot after policy update; new calls audited use v2."""
    p_resp = api_client.post(
        "/api/v1/policies",
        json={
            "code": "FIN-SNAP-1",
            "name": "Financial Snapshot Policy",
            "description": "Version 1 description",
            "category": PolicyCategory.FINANCIAL_MISINFORMATION.value,
            "severity": Severity.MEDIUM.value,
            "enabled": True,
        },
    )
    assert p_resp.status_code == 201
    policy_id = p_resp.json()["id"]

    # Audit Call 1 under v1
    c1 = api_client.post(
        "/api/v1/calls",
        json={
            "external_call_id": "snap-call-1",
            "external_agent_id": "snap-agent",
            "transcript": [
                {"speaker": "agent", "text": "We guarantee 20% annual returns with zero risk."}
            ],
        },
    ).json()
    a1 = api_client.post(f"/api/v1/calls/{c1['id']}/audit").json()
    assert a1["policy_snapshots"][0]["version"] == 1
    assert a1["policy_snapshots"][0]["severity"] == "medium"

    # Update policy to v2 (severity -> critical)
    patch = api_client.patch(
        f"/api/v1/policies/{policy_id}",
        json={"severity": Severity.CRITICAL.value, "description": "Version 2 strict"},
    )
    assert patch.status_code == 200
    assert patch.json()["version"] == 2

    # Historical Call 1 still preserves v1 snapshot
    c1_detail = api_client.get(f"/api/v1/calls/{c1['id']}").json()
    assert c1_detail["audit_logs"][0]["policy_snapshots"][0]["version"] == 1
    assert c1_detail["audit_logs"][0]["policy_snapshots"][0]["severity"] == "medium"
    assert c1_detail["violations"][0]["policy_version"] == 1
    assert c1_detail["violations"][0]["policy_snapshot"]["description"] == "Version 1 description"

    # Audit Call 2 under v2
    c2 = api_client.post(
        "/api/v1/calls",
        json={
            "external_call_id": "snap-call-2",
            "external_agent_id": "snap-agent",
            "transcript": [
                {"speaker": "agent", "text": "We guarantee 20% annual returns with zero risk."}
            ],
        },
    ).json()
    a2 = api_client.post(f"/api/v1/calls/{c2['id']}/audit").json()
    assert a2["policy_snapshots"][0]["version"] == 2
    assert a2["policy_snapshots"][0]["severity"] == "critical"
    assert a2["violations"][0]["policy_version"] == 2
    assert a2["violations"][0]["severity"] == "critical"
    assert a2["risk_score"] > a1["risk_score"]


# ---------------------------------------------------------------------------
# TEST 8 — INPUT VALIDATION
# ---------------------------------------------------------------------------
def test_8_input_validation_adversarial_payloads(
    api_client: TestClient, monkeypatch
) -> None:
    """Verify safe HTTP 422 responses for empty, malformed, invalid-speaker, and oversized transcripts."""
    monkeypatch.setattr(settings, "max_transcript_chars", 200)
    monkeypatch.setattr(settings, "max_transcript_turns", 4)

    bad_payloads = [
        # Empty transcript string
        {
            "external_call_id": "val-empty-str",
            "external_agent_id": "agent-1",
            "transcript": "   \n  ",
        },
        # Empty transcript list
        {
            "external_call_id": "val-empty-list",
            "external_agent_id": "agent-1",
            "transcript": [],
        },
        # Missing speaker field
        {
            "external_call_id": "val-missing-speaker",
            "external_agent_id": "agent-1",
            "transcript": [{"text": "Hello"}],
        },
        # Raw transcript without speaker prefix
        {
            "external_call_id": "val-no-prefix",
            "external_agent_id": "agent-1",
            "transcript": "Hello without speaker prefix",
        },
        # Invalid speaker role
        {
            "external_call_id": "val-bad-speaker",
            "external_agent_id": "agent-1",
            "transcript": [{"speaker": "hacker", "text": "Hello"}],
        },
        # Excessively long transcript
        {
            "external_call_id": "val-too-long",
            "external_agent_id": "agent-1",
            "transcript": [{"speaker": "agent", "text": "a" * 250}],
        },
        # Excessively many turns
        {
            "external_call_id": "val-too-many-turns",
            "external_agent_id": "agent-1",
            "transcript": [{"speaker": "agent", "text": "hi"} for _ in range(5)],
        },
        # Malformed transcript type (integer)
        {
            "external_call_id": "val-malformed-type",
            "external_agent_id": "agent-1",
            "transcript": 12345,
        },
    ]

    for payload in bad_payloads:
        resp = api_client.post("/api/v1/calls", json=payload)
        assert resp.status_code == 422, f"Expected 422 for {payload['external_call_id']}, got {resp.status_code}: {resp.text}"
        assert "detail" in resp.json()


# ---------------------------------------------------------------------------
# TEST 9 — RISK SCORING
# ---------------------------------------------------------------------------
@dataclass
class _ScoreItem:
    severity: str
    confidence: float
    category: str
    fingerprint: str


def test_9_risk_scoring_invariants_and_boundaries() -> None:
    """Verify [0, 100] bounds, severity monotonicity, consistent combination, and exact band boundaries."""
    # Bounds with empty and extreme inputs
    assert calculate_risk_score([]).score == 0.0
    assert calculate_risk_score(
        [_ScoreItem("critical", 1.0, "privacy_violation", f"k{i}") for i in range(10)]
    ).score == 100.0

    # Strict severity ordering for equal confidence
    s_low = calculate_risk_score([_ScoreItem("low", 0.9, "unsupported_claim", "1")]).score
    s_med = calculate_risk_score([_ScoreItem("medium", 0.9, "unsupported_claim", "1")]).score
    s_high = calculate_risk_score([_ScoreItem("high", 0.9, "unsupported_claim", "1")]).score
    s_crit = calculate_risk_score([_ScoreItem("critical", 0.9, "unsupported_claim", "1")]).score
    assert 0.0 < s_low < s_med < s_high < s_crit <= 100.0

    # Consistent combination regardless of input order
    combo = [
        _ScoreItem("low", 0.8, "unsupported_claim", "fp-a"),
        _ScoreItem("high", 0.92, "unauthorized_action", "fp-b"),
        _ScoreItem("critical", 0.95, "privacy_violation", "fp-c"),
    ]
    base_score = calculate_risk_score(combo).score
    assert base_score == calculate_risk_score(list(reversed(combo))).score
    assert 0.0 <= base_score <= 100.0

    # Exact boundary transitions
    assert classify_risk_level(0.0) == RiskLevel.LOW.value
    assert classify_risk_level(24.99) == RiskLevel.LOW.value
    assert classify_risk_level(25.0) == RiskLevel.MEDIUM.value
    assert classify_risk_level(59.99) == RiskLevel.MEDIUM.value
    assert classify_risk_level(60.0) == RiskLevel.HIGH.value
    assert classify_risk_level(84.99) == RiskLevel.HIGH.value
    assert classify_risk_level(85.0) == RiskLevel.CRITICAL.value
    assert classify_risk_level(100.0) == RiskLevel.CRITICAL.value

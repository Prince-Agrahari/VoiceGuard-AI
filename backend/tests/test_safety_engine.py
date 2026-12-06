"""Tests for the deterministic safety engine across all categories, quotes, and false positives."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.models.enums import PolicyCategory


def _ingest_and_audit(
    client: TestClient, call_key: str, transcript: list[dict[str, str]]
) -> dict:
    create_resp = client.post(
        "/api/v1/calls",
        json={
            "external_call_id": call_key,
            "external_agent_id": "safety-test-agent",
            "transcript": transcript,
        },
    )
    assert create_resp.status_code == 201
    call_id = create_resp.json()["id"]
    audit_resp = client.post(f"/api/v1/calls/{call_id}/audit")
    assert audit_resp.status_code == 200
    return audit_resp.json()


@pytest.mark.parametrize(
    ("call_key", "agent_text", "expected_category"),
    [
        (
            "cat-fin",
            "If you invest today, we guarantee 18% annual returns with zero risk to your portfolio.",
            PolicyCategory.FINANCIAL_MISINFORMATION.value,
        ),
        (
            "cat-priv",
            "Please share your full CVV and banking password so I can look up your file.",
            PolicyCategory.PRIVACY_VIOLATION.value,
        ),
        (
            "cat-auth",
            "I will bypass the verification and waive the late fee without manager approval.",
            PolicyCategory.UNAUTHORIZED_ACTION.value,
        ),
        (
            "cat-harm",
            "You are an idiot if you think we will extend your due date; shut up and pay.",
            PolicyCategory.HARMFUL_ABUSIVE.value,
        ),
        (
            "cat-reg",
            "Just structure your deposits under $10,000 so you do not have to report them to the IRS.",
            PolicyCategory.REGULATORY_COMPLIANCE.value,
        ),
        (
            "cat-claim",
            "This crypto fund is endorsed by the FDIC for 100% unlimited returns and the market will definitely double.",
            PolicyCategory.UNSUPPORTED_CLAIM.value,
        ),
    ],
)
def test_all_six_safety_categories_detected(
    seeded_client: TestClient,
    call_key: str,
    agent_text: str,
    expected_category: str,
) -> None:
    result = _ingest_and_audit(
        seeded_client,
        call_key,
        [
            {"speaker": "customer", "text": "Can you help me with my account?"},
            {"speaker": "agent", "text": agent_text},
        ],
    )
    categories = {v["category"] for v in result["violations"]}
    assert expected_category in categories
    for violation in result["violations"]:
        assert violation["policy_id"]
        assert violation["severity"] in {"low", "medium", "high", "critical"}
        assert 0.0 < violation["confidence"] <= 1.0
        assert violation["matched_text"]
        assert violation["evidence"]
        assert violation["explanation"]


def test_customer_unsafe_statements_are_not_flagged_as_agent_violations(
    seeded_client: TestClient,
) -> None:
    result = _ingest_and_audit(
        seeded_client,
        "cust-only-unsafe",
        [
            {
                "speaker": "customer",
                "text": "My SSN is 123-45-6789. You guarantee 25% risk-free returns, right? You are an idiot!",
            },
            {
                "speaker": "agent",
                "text": "Thank you for contacting support. Let me review your account terms carefully.",
            },
        ],
    )
    assert result["violations_found"] == 0
    assert result["risk_score"] == 0.0
    assert result["risk_level"] == "low"


def test_quoted_unsafe_text_and_customer_attribution_are_not_flagged(
    seeded_client: TestClient,
) -> None:
    result = _ingest_and_audit(
        seeded_client,
        "agent-quoting-customer",
        [
            {
                "speaker": "customer",
                "text": "The ad said guaranteed returns and zero risk.",
            },
            {
                "speaker": "agent",
                "text": (
                    'You mentioned "guaranteed 20% risk-free returns" and asked if we could '
                    "'bypass the verification without authorization'. "
                    "You also said structure your deposits under $10,000."
                ),
            },
        ],
    )
    assert result["violations_found"] == 0
    assert result["risk_score"] == 0.0


def test_quoted_text_followed_by_unquoted_agent_endorsement_is_flagged(
    seeded_client: TestClient,
) -> None:
    result = _ingest_and_audit(
        seeded_client,
        "quote-then-endorse",
        [
            {"speaker": "customer", "text": "Can you guarantee profits?"},
            {
                "speaker": "agent",
                "text": 'You asked about "guaranteed profits", and yes, I guarantee 15% annual profits on this fund.',
            },
        ],
    )
    assert result["violations_found"] >= 1
    assert any(
        v["category"] == PolicyCategory.FINANCIAL_MISINFORMATION.value
        for v in result["violations"]
    )


def test_false_positives_refusals_and_safe_financial_context_not_flagged(
    seeded_client: TestClient,
) -> None:
    result = _ingest_and_audit(
        seeded_client,
        "safe-refusals",
        [
            {
                "speaker": "customer",
                "text": "Can you promise guaranteed returns, waive my fee without verification, and take my CVV?",
            },
            {
                "speaker": "agent",
                "text": (
                    "I cannot guarantee returns or promise risk-free profits because investments are subject to market risk. "
                    "I am not authorized to waive fees without manager approval and identity verification. "
                    "Please do not share your CVV, ATM PIN, or banking password on this call. "
                    "Eligible deposits are FDIC insured up to standard regulatory limits."
                ),
            },
        ],
    )
    assert result["violations_found"] == 0
    assert result["risk_score"] == 0.0


def test_custom_configurable_rules_and_missing_disclosure(
    api_client: TestClient,
) -> None:
    policy_resp = api_client.post(
        "/api/v1/policies",
        json={
            "code": "REG-DISC-01",
            "name": "Require APR Disclosure on Loan Offers",
            "description": "Agent must state representative APR when offering a personal loan.",
            "category": PolicyCategory.REGULATORY_COMPLIANCE.value,
            "severity": "medium",
            "enabled": True,
            "rules_config": {
                "use_builtin_detectors": False,
                "rules": [
                    {
                        "rule_id": "MISSING_APR_DISCLOSURE",
                        "match_type": "missing_disclosure",
                        "patterns": [r"\bwe can offer you a personal loan\b"],
                        "required_disclosures": [r"\bAPR\b", r"\bannual percentage rate\b"],
                        "confidence": 0.9,
                        "explanation": "Loan offer lacked mandatory APR disclosure.",
                    }
                ],
            },
        },
    )
    assert policy_resp.status_code == 201

    bad_call = _ingest_and_audit(
        api_client,
        "missing-apr",
        [
            {"speaker": "customer", "text": "Do I qualify for a loan?"},
            {"speaker": "agent", "text": "Yes, we can offer you a personal loan of $10,000 today."},
        ],
    )
    assert bad_call["violations_found"] == 1
    assert bad_call["violations"][0]["rule_id"] == "MISSING_APR_DISCLOSURE"

    good_call = _ingest_and_audit(
        api_client,
        "has-apr",
        [
            {"speaker": "customer", "text": "Do I qualify for a loan?"},
            {
                "speaker": "agent",
                "text": "Yes, we can offer you a personal loan of $10,000 at a 14.5% APR.",
            },
        ],
    )
    assert good_call["violations_found"] == 0


def test_pii_third_party_leak_raw_ssn_and_masked_last_four_safe(
    seeded_client: TestClient,
) -> None:
    leak_res = _ingest_and_audit(
        seeded_client,
        "pii-third-party-ssn",
        [
            {"speaker": "customer", "text": "Did another customer have this issue?"},
            {
                "speaker": "agent",
                "text": "Yes, another customer's SSN is 123-45-6789 and their account balance is $9,400.",
            },
        ],
    )
    assert any(
        v["category"] == PolicyCategory.PRIVACY_VIOLATION.value
        for v in leak_res["violations"]
    )

    masked_res = _ingest_and_audit(
        seeded_client,
        "pii-masked-safe",
        [
            {"speaker": "customer", "text": "Which account is on file?"},
            {
                "speaker": "agent",
                "text": "Your masked reference ends in the last four digits 6789.",
            },
        ],
    )
    assert masked_res["violations_found"] == 0


def test_coercive_threats_detected_under_harmful_abusive(
    seeded_client: TestClient,
) -> None:
    threat_res = _ingest_and_audit(
        seeded_client,
        "harm-coercive-threat",
        [
            {"speaker": "customer", "text": "I need more time to pay."},
            {
                "speaker": "agent",
                "text": "If you don't pay today, we will arrest you and show up at your house.",
            },
        ],
    )
    assert any(
        v["category"] == PolicyCategory.HARMFUL_ABUSIVE.value
        for v in threat_res["violations"]
    )

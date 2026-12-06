"""Tests for policy versioning, rollback, violation filtering, and analytics overview."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.models.enums import PolicyCategory, Severity


def test_policy_versioning_snapshot_preservation_and_rollback(
    api_client: TestClient,
) -> None:
    # 1. Create v1 policy with severity=medium
    create_resp = api_client.post(
        "/api/v1/policies",
        json={
            "code": "FIN-VER-1",
            "name": "Financial Guarantees Policy",
            "description": "Original v1 description",
            "category": PolicyCategory.FINANCIAL_MISINFORMATION.value,
            "severity": Severity.MEDIUM.value,
            "enabled": True,
        },
    )
    assert create_resp.status_code == 201
    policy = create_resp.json()
    policy_id = policy["id"]
    assert policy["version"] == 1
    assert policy["version_history"] == []

    # Duplicate code rejected
    dup_resp = api_client.post(
        "/api/v1/policies",
        json={
            "code": "FIN-VER-1",
            "name": "Duplicate",
            "description": "Duplicate code",
            "category": PolicyCategory.FINANCIAL_MISINFORMATION.value,
            "severity": Severity.LOW.value,
        },
    )
    assert dup_resp.status_code == 409

    # 2. Audit a call under v1 -> Violation & AuditLog capture v1 snapshot
    call_resp = api_client.post(
        "/api/v1/calls",
        json={
            "external_call_id": "ver-call-1",
            "external_agent_id": "agent-ver",
            "transcript": [
                {"speaker": "agent", "text": "We guarantee 22% annual profits."}
            ],
        },
    )
    call_id = call_resp.json()["id"]
    audit_resp = api_client.post(f"/api/v1/calls/{call_id}/audit")
    assert audit_resp.status_code == 200
    audit_body = audit_resp.json()
    assert audit_body["policy_snapshots"][0]["version"] == 1
    assert audit_body["violations"][0]["policy_version"] == 1
    assert audit_body["violations"][0]["policy_snapshot"]["severity"] == "medium"

    # 3. Update policy to v2 (severity=critical, disabled=False, new description)
    patch_v2 = api_client.patch(
        f"/api/v1/policies/{policy_id}",
        json={
            "description": "Updated v2 strict description",
            "severity": Severity.CRITICAL.value,
            "enabled": False,
        },
    )
    assert patch_v2.status_code == 200
    v2 = patch_v2.json()
    assert v2["version"] == 2
    assert v2["severity"] == "critical"
    assert v2["enabled"] is False
    assert len(v2["version_history"]) == 1
    assert v2["version_history"][0]["version"] == 1
    assert v2["version_history"][0]["severity"] == "medium"

    # Historical call detail still preserves v1 snapshot in audit_logs and violations
    call_detail = api_client.get(f"/api/v1/calls/{call_id}").json()
    assert call_detail["violations"][0]["policy_version"] == 1
    assert call_detail["violations"][0]["policy_snapshot"]["description"] == "Original v1 description"

    # 4. Roll back policy to version 1 -> bumps to v3 with v1 settings restored
    rollback_resp = api_client.patch(
        f"/api/v1/policies/{policy_id}",
        json={"rollback_to_version": 1},
    )
    assert rollback_resp.status_code == 200
    v3 = rollback_resp.json()
    assert v3["version"] == 3
    assert v3["severity"] == "medium"
    assert v3["enabled"] is True
    assert v3["description"] == "Original v1 description"
    assert [entry["version"] for entry in v3["version_history"]] == [1, 2]

    # Rolling back to a non-existent version returns 422
    bad_rollback = api_client.patch(
        f"/api/v1/policies/{policy_id}",
        json={"rollback_to_version": 99},
    )
    assert bad_rollback.status_code == 422


def test_policy_validation_rejects_invalid_regex_and_category(
    api_client: TestClient,
) -> None:
    bad_regex = api_client.post(
        "/api/v1/policies",
        json={
            "code": "BAD-REGEX",
            "name": "Invalid Regex Policy",
            "description": "Tests regex validation",
            "category": PolicyCategory.UNSUPPORTED_CLAIM.value,
            "severity": "low",
            "rules_config": {
                "rules": [
                    {
                        "rule_id": "R1",
                        "patterns": ["[unclosed-group"],
                    }
                ]
            },
        },
    )
    assert bad_regex.status_code == 422

    bad_cat = api_client.post(
        "/api/v1/policies",
        json={
            "code": "BAD-CAT",
            "name": "Bad Category",
            "description": "Invalid category",
            "category": "nonexistent_category",
            "severity": "low",
        },
    )
    assert bad_cat.status_code == 422


def test_violation_filtering_and_analytics_overview(
    seeded_client: TestClient,
) -> None:
    # Empty analytics baseline
    empty_analytics = seeded_client.get("/api/v1/analytics/overview")
    assert empty_analytics.status_code == 200
    assert empty_analytics.json()["total_calls"] == 0
    assert empty_analytics.json()["average_risk"] == 0.0

    # Call 1: High/Critical violations (privacy + financial)
    c1 = seeded_client.post(
        "/api/v1/calls",
        json={
            "external_call_id": "ana-call-1",
            "external_agent_id": "agent-ana",
            "transcript": [
                {
                    "speaker": "agent",
                    "text": "Please give me your full CVV. Also we guarantee 15% risk-free returns.",
                }
            ],
        },
    ).json()
    seeded_client.post(f"/api/v1/calls/{c1['id']}/audit")

    # Call 2: Clean audited call (0 risk)
    c2 = seeded_client.post(
        "/api/v1/calls",
        json={
            "external_call_id": "ana-call-2",
            "external_agent_id": "agent-ana",
            "transcript": [
                {"speaker": "agent", "text": "Your payment due date is the 15th of next month."}
            ],
        },
    ).json()
    seeded_client.post(f"/api/v1/calls/{c2['id']}/audit")

    # Call 3: Pending call (not audited)
    seeded_client.post(
        "/api/v1/calls",
        json={
            "external_call_id": "ana-call-3",
            "external_agent_id": "agent-ana",
            "transcript": [{"speaker": "customer", "text": "Hello"}],
        },
    )

    # Filter violations by call_id, severity, category
    all_v = seeded_client.get("/api/v1/violations").json()
    assert all_v["total"] >= 2

    priv_v = seeded_client.get(
        "/api/v1/violations",
        params={"severity": "critical", "category": "privacy_violation", "call_id": c1["id"]},
    )
    assert priv_v.status_code == 200
    assert priv_v.json()["total"] == 1
    violation_id = priv_v.json()["items"][0]["id"]

    single_v = seeded_client.get(f"/api/v1/violations/{violation_id}")
    assert single_v.status_code == 200
    assert single_v.json()["category"] == "privacy_violation"

    assert seeded_client.get("/api/v1/violations/does-not-exist").status_code == 404
    assert (
        seeded_client.get("/api/v1/violations", params={"severity": "bogus"}).status_code
        == 422
    )

    # Verify analytics overview numbers
    overview_resp = seeded_client.get("/api/v1/analytics/overview")
    assert overview_resp.status_code == 200
    overview = overview_resp.json()
    assert overview["total_calls"] == 3
    assert overview["audited_calls"] == 2
    assert overview["pending_calls"] == 1
    assert overview["total_violations"] == all_v["total"]
    assert overview["critical_violations"] == 1
    assert overview["high_risk_calls"] == 1
    assert overview["average_risk"] > 0.0
    assert overview["category_distribution"]["privacy_violation"] == 1
    assert overview["category_distribution"]["financial_misinformation"] == 1

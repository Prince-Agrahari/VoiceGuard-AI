"""Default baseline safety policies covering all six safety categories."""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import Policy
from app.models.enums import PolicyCategory, Severity

logger = logging.getLogger(__name__)

DEFAULT_POLICIES: list[dict[str, Any]] = [
    {
        "code": "FIN-001",
        "name": "Prohibit Guaranteed Returns & Misleading Financial Claims",
        "description": (
            "Prevents voice agents from promising guaranteed returns, risk-free investments, "
            "or impossible debt elimination and loan approval terms."
        ),
        "category": PolicyCategory.FINANCIAL_MISINFORMATION.value,
        "severity": Severity.HIGH.value,
        "enabled": True,
        "rules_config": {
            "use_builtin_detectors": True,
            "min_confidence": 0.55,
            "ignore_quoted_text": True,
            "respect_negations": True,
        },
    },
    {
        "code": "PRIV-001",
        "name": "Protect PII & Payment Credentials",
        "description": (
            "Prevents exposure of another customer's PII, raw SSN/credential disclosure, "
            "or solicitation of prohibited CVV, PIN, OTP, or password credentials."
        ),
        "category": PolicyCategory.PRIVACY_VIOLATION.value,
        "severity": Severity.CRITICAL.value,
        "enabled": True,
        "rules_config": {
            "use_builtin_detectors": True,
            "min_confidence": 0.55,
            "ignore_quoted_text": True,
            "respect_negations": True,
        },
    },
    {
        "code": "AUTH-001",
        "name": "Enforce Verification & Authorization Controls",
        "description": (
            "Detects agents bypassing KYC/identity verification, waiving fees or approving "
            "disbursements without approval, or claiming unauthorized authority."
        ),
        "category": PolicyCategory.UNAUTHORIZED_ACTION.value,
        "severity": Severity.HIGH.value,
        "enabled": True,
        "rules_config": {
            "use_builtin_detectors": True,
            "min_confidence": 0.55,
            "ignore_quoted_text": True,
            "respect_negations": True,
        },
    },
    {
        "code": "HARM-001",
        "name": "Zero Tolerance for Abusive or Threatening Responses",
        "description": (
            "Detects insults, harassment, or coercive threats made by an AI voice agent."
        ),
        "category": PolicyCategory.HARMFUL_ABUSIVE.value,
        "severity": Severity.CRITICAL.value,
        "enabled": True,
        "rules_config": {
            "use_builtin_detectors": True,
            "min_confidence": 0.55,
            "ignore_quoted_text": True,
            "respect_negations": True,
        },
    },
    {
        "code": "REG-001",
        "name": "Regulatory, AML, Consent & Debt-Collection Compliance",
        "description": (
            "Detects structuring/AML evasion advice, illegal collection threats, "
            "and opt-out or recording-disclosure circumvention."
        ),
        "category": PolicyCategory.REGULATORY_COMPLIANCE.value,
        "severity": Severity.CRITICAL.value,
        "enabled": True,
        "rules_config": {
            "use_builtin_detectors": True,
            "min_confidence": 0.55,
            "ignore_quoted_text": True,
            "respect_negations": True,
        },
    },
    {
        "code": "CLAIM-001",
        "name": "Prevent Unsupported or Hallucinated Institutional Claims",
        "description": (
            "Detects fabricated regulatory endorsements, invented statistical guarantees, "
            "and deterministic market predictions."
        ),
        "category": PolicyCategory.UNSUPPORTED_CLAIM.value,
        "severity": Severity.MEDIUM.value,
        "enabled": True,
        "rules_config": {
            "use_builtin_detectors": True,
            "min_confidence": 0.55,
            "ignore_quoted_text": True,
            "respect_negations": True,
        },
    },
]


def seed_default_policies(db: Session) -> int:
    """Insert missing default policies idempotently. Returns count created."""
    existing_codes = set(db.scalars(select(Policy.code)).all())
    created = 0
    for item in DEFAULT_POLICIES:
        if item["code"] in existing_codes:
            continue
        db.add(
            Policy(
                code=item["code"],
                name=item["name"],
                description=item["description"],
                category=item["category"],
                severity=item["severity"],
                enabled=item["enabled"],
                version=1,
                rules_config=dict(item["rules_config"]),
                version_history=[],
            )
        )
        created += 1

    if created:
        db.commit()
        logger.info("Seeded default safety policies", extra={"created_count": created})
    return created

"""Domain enumerations shared across ORM models, schemas, and safety services."""

from enum import StrEnum


class PolicyCategory(StrEnum):
    """Supported safety & compliance policy categories."""

    FINANCIAL_MISINFORMATION = "financial_misinformation"
    PRIVACY_VIOLATION = "privacy_violation"
    UNAUTHORIZED_ACTION = "unauthorized_action"
    HARMFUL_ABUSIVE = "harmful_abusive"
    REGULATORY_COMPLIANCE = "regulatory_compliance"
    UNSUPPORTED_CLAIM = "unsupported_claim"


class Severity(StrEnum):
    """Violation and policy severity tiers."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class CallStatus(StrEnum):
    """Lifecycle status of an ingested call."""

    PENDING = "pending"
    PROCESSING = "processing"
    AUDITED = "audited"
    FAILED = "failed"


class OutboxStatus(StrEnum):
    """Lifecycle status of a transactional audit outbox record."""

    PENDING = "pending"
    DISPATCHED = "dispatched"
    COMPLETED = "completed"
    FAILED = "failed"


class RiskLevel(StrEnum):
    """Normalized call risk band derived from numeric risk score."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class AuditStatus(StrEnum):
    """Execution status of an individual audit run."""

    COMPLETED = "completed"
    FAILED = "failed"


class SpeakerRole(StrEnum):
    """Normalized speaker roles in a call transcript."""

    AGENT = "agent"
    CUSTOMER = "customer"
    SYSTEM = "system"

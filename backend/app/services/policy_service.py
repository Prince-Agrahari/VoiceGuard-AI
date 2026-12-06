"""Policy management service with versioning and rollback support."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.entities import Policy
from app.services.exceptions import (
    DuplicateResourceError,
    ResourceNotFoundError,
    ValidationDomainError,
)

logger = logging.getLogger(__name__)


def create_policy(
    db: Session,
    *,
    code: str,
    name: str,
    description: str,
    category: str,
    severity: str,
    enabled: bool = True,
    rules_config: dict[str, Any] | None = None,
) -> Policy:
    """Create a new versioned safety policy."""
    existing = db.scalar(select(Policy).where(Policy.code == code))
    if existing is not None:
        raise DuplicateResourceError(f"Policy with code {code!r} already exists")

    policy = Policy(
        code=code,
        name=name,
        description=description,
        category=category,
        severity=severity,
        enabled=enabled,
        version=1,
        rules_config=dict(rules_config or {}),
        version_history=[],
    )
    db.add(policy)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise DuplicateResourceError(f"Policy with code {code!r} already exists") from exc

    db.refresh(policy)
    logger.info(
        "Created policy",
        extra={"policy_id": policy.id, "code": policy.code, "version": policy.version},
    )
    return policy


def update_policy(
    db: Session,
    policy_id: str,
    *,
    name: str | None = None,
    description: str | None = None,
    category: str | None = None,
    severity: str | None = None,
    enabled: bool | None = None,
    rules_config: dict[str, Any] | None = None,
    rollback_to_version: int | None = None,
) -> Policy:
    """Update a policy or roll it back to a prior version while preserving history."""
    policy = db.scalar(select(Policy).where(Policy.id == policy_id))
    if policy is None:
        raise ResourceNotFoundError(f"Policy {policy_id!r} not found")

    previous_snapshot = policy.to_snapshot()
    previous_snapshot["archived_at"] = datetime.now(timezone.utc).isoformat()

    history = list(policy.version_history or [])

    if rollback_to_version is not None:
        if rollback_to_version == policy.version:
            return policy
        target = next(
            (entry for entry in history if int(entry.get("version", -1)) == rollback_to_version),
            None,
        )
        if target is None:
            raise ValidationDomainError(
                f"Version {rollback_to_version} does not exist in history for policy {policy.id}"
            )

        history.append(previous_snapshot)
        policy.version_history = history
        policy.name = str(target["name"])
        policy.description = str(target["description"])
        policy.category = str(target["category"])
        policy.severity = str(target["severity"])
        policy.enabled = bool(target["enabled"])
        policy.rules_config = dict(target.get("rules_config") or {})
        policy.version = policy.version + 1
    else:
        changed = False
        if name is not None and name != policy.name:
            policy.name = name
            changed = True
        if description is not None and description != policy.description:
            policy.description = description
            changed = True
        if category is not None and category != policy.category:
            policy.category = category
            changed = True
        if severity is not None and severity != policy.severity:
            policy.severity = severity
            changed = True
        if enabled is not None and enabled != policy.enabled:
            policy.enabled = enabled
            changed = True
        if rules_config is not None and rules_config != policy.rules_config:
            policy.rules_config = dict(rules_config)
            changed = True

        if not changed:
            return policy

        history.append(previous_snapshot)
        policy.version_history = history
        policy.version = policy.version + 1

    try:
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(policy)
    logger.info(
        "Updated policy version",
        extra={
            "policy_id": policy.id,
            "code": policy.code,
            "version": policy.version,
            "rollback_to_version": rollback_to_version,
        },
    )
    return policy

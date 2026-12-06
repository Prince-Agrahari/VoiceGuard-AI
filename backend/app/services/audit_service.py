"""Transactional call auditing service with row-level locking and idempotency."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.entities import AuditLog, AuditOutbox, Call, Policy, Violation
from app.models.enums import AuditStatus, CallStatus, OutboxStatus
from app.services.exceptions import ResourceNotFoundError
from app.services.risk_scoring import calculate_risk_score
from app.services.safety_engine import (
    EvaluationPolicy,
    NormalizedTurn,
    SafetyEngine,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class AuditExecutionResult:
    """Result returned after committing an audit transaction."""

    call: Call
    audit_log: AuditLog
    violations: list[Violation]
    new_violations_created: int
    repeated_audit: bool


def _is_postgresql(db: Session) -> bool:
    bind = db.get_bind()
    return bind is not None and bind.dialect.name == "postgresql"


class AuditService:
    """Coordinates policy evaluation, risk scoring, and transactional persistence."""

    def __init__(self, engine: SafetyEngine | None = None) -> None:
        self._engine = engine or SafetyEngine()

    def audit_call(
        self,
        db: Session,
        call_id: str,
        *,
        outbox_id: str | None = None,
    ) -> AuditExecutionResult:
        """Audit a persisted call against all currently enabled policies.

        On PostgreSQL, acquires a row-level lock (SELECT ... FOR UPDATE) on the
        single target Call row and uses INSERT ... ON CONFLICT DO NOTHING for
        violations so concurrent audits of the same call serialize safely and
        never create duplicate violations. Concurrent audits of distinct calls
        run fully in parallel without table-level locks.
        """
        started_at = datetime.now(timezone.utc)
        is_pg = _is_postgresql(db)

        try:
            call_stmt = select(Call).where(Call.id == call_id)
            if is_pg:
                call_stmt = call_stmt.with_for_update()

            call = db.scalar(call_stmt)
            if call is None:
                raise ResourceNotFoundError(f"Call {call_id!r} not found")

            had_prior_audit = (
                db.scalar(
                    select(AuditLog.id)
                    .where(
                        AuditLog.call_id == call.id,
                        AuditLog.status == AuditStatus.COMPLETED.value,
                    )
                    .limit(1)
                )
                is not None
            )

            enabled_policies = list(
                db.scalars(
                    select(Policy)
                    .where(Policy.enabled.is_(True))
                    .order_by(Policy.code.asc(), Policy.id.asc())
                ).all()
            )

            eval_policies = [
                EvaluationPolicy(
                    id=p.id,
                    code=p.code,
                    name=p.name,
                    description=p.description,
                    category=p.category,
                    severity=p.severity,
                    enabled=p.enabled,
                    version=p.version,
                    rules_config=dict(p.rules_config or {}),
                )
                for p in enabled_policies
            ]
            policy_snapshots: list[dict[str, Any]] = [
                p.to_snapshot() for p in enabled_policies
            ]

            turns = [
                NormalizedTurn(
                    turn_index=int(item.get("turn_index", idx)),
                    speaker=str(item["speaker"]),
                    text=str(item["text"]),
                    timestamp=item.get("timestamp"),
                )
                for idx, item in enumerate(call.transcript)
            ]

            findings = self._engine.evaluate_call(call.id, turns, eval_policies)

            with db.begin_nested():
                audit_log = AuditLog(
                    call_id=call.id,
                    status=AuditStatus.COMPLETED.value,
                    risk_score=0.0,
                    risk_level="low",
                    violations_found=0,
                    policies_evaluated_count=len(enabled_policies),
                    policy_snapshots=policy_snapshots,
                    summary={},
                    started_at=started_at,
                )
                db.add(audit_log)
                db.flush()

                new_violations_count = 0
                if is_pg:
                    for finding in findings:
                        stmt = (
                            pg_insert(Violation)
                            .values(
                                id=str(uuid.uuid4()),
                                call_id=call.id,
                                policy_id=finding.policy_id,
                                audit_log_id=audit_log.id,
                                policy_code=finding.policy_code,
                                policy_version=finding.policy_version,
                                policy_snapshot=finding.policy_snapshot,
                                category=finding.category,
                                severity=finding.severity,
                                confidence=finding.confidence,
                                turn_index=finding.turn_index,
                                speaker=finding.speaker,
                                rule_id=finding.rule_id,
                                matched_text=finding.matched_text,
                                evidence=finding.evidence,
                                explanation=finding.explanation,
                                fingerprint=finding.fingerprint,
                            )
                            .on_conflict_do_nothing(
                                index_elements=["call_id", "fingerprint"]
                            )
                            .returning(Violation.id)
                        )
                        if db.scalar(stmt) is not None:
                            new_violations_count += 1

                    all_violations = list(
                        db.scalars(
                            select(Violation)
                            .where(Violation.call_id == call.id)
                            .order_by(Violation.created_at.asc(), Violation.id.asc())
                        ).all()
                    )
                else:
                    existing_violations = list(
                        db.scalars(
                            select(Violation)
                            .where(Violation.call_id == call.id)
                            .order_by(Violation.created_at.asc(), Violation.id.asc())
                        ).all()
                    )
                    existing_fingerprints = {v.fingerprint for v in existing_violations}
                    new_violations: list[Violation] = []
                    for finding in findings:
                        if finding.fingerprint in existing_fingerprints:
                            continue
                        existing_fingerprints.add(finding.fingerprint)
                        violation = Violation(
                            call_id=call.id,
                            policy_id=finding.policy_id,
                            audit_log_id=audit_log.id,
                            policy_code=finding.policy_code,
                            policy_version=finding.policy_version,
                            policy_snapshot=finding.policy_snapshot,
                            category=finding.category,
                            severity=finding.severity,
                            confidence=finding.confidence,
                            turn_index=finding.turn_index,
                            speaker=finding.speaker,
                            rule_id=finding.rule_id,
                            matched_text=finding.matched_text,
                            evidence=finding.evidence,
                            explanation=finding.explanation,
                            fingerprint=finding.fingerprint,
                        )
                        db.add(violation)
                        new_violations.append(violation)

                    new_violations_count = len(new_violations)
                    db.flush()
                    all_violations = existing_violations + new_violations

                risk = calculate_risk_score(all_violations)
                completed_at = datetime.now(timezone.utc)

                audit_log.risk_score = risk.score
                audit_log.risk_level = risk.level
                audit_log.violations_found = len(all_violations)
                audit_log.completed_at = completed_at
                audit_log.summary = {
                    "detected_in_run": len(findings),
                    "new_violations_created": new_violations_count,
                    "total_call_violations": len(all_violations),
                    "repeated_audit": had_prior_audit,
                    "risk_breakdown": risk.breakdown,
                }

                call.status = CallStatus.AUDITED.value
                call.risk_score = risk.score
                call.risk_level = risk.level
                call.audited_at = completed_at

                if outbox_id is not None:
                    outbox = db.scalar(
                        select(AuditOutbox).where(AuditOutbox.id == outbox_id)
                    )
                    if outbox is not None:
                        outbox.status = OutboxStatus.COMPLETED.value
                        outbox.completed_at = completed_at

                db.flush()

            db.commit()
            db.refresh(call)
            db.refresh(audit_log)

            logger.info(
                "Completed safety audit for call",
                extra={
                    "call_id": call.id,
                    "audit_log_id": audit_log.id,
                    "risk_score": risk.score,
                    "risk_level": risk.level,
                    "violations_found": len(all_violations),
                    "new_violations_created": new_violations_count,
                    "repeated_audit": had_prior_audit,
                },
            )
            return AuditExecutionResult(
                call=call,
                audit_log=audit_log,
                violations=all_violations,
                new_violations_created=new_violations_count,
                repeated_audit=had_prior_audit,
            )

        except Exception:
            db.rollback()
            logger.exception(
                "Audit failed and transaction was rolled back",
                extra={"call_id": call_id},
            )
            raise

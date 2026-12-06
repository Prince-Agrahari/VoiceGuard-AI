"""Deterministic risk scoring engine (0.0 to 100.0) for audited calls.

Scoring Model
-------------
1. Severity Base Weights:
   - ``low``: 15.0
   - ``medium``: 35.0
   - ``high``: 65.0
   - ``critical``: 90.0

2. Violation Contribution:
   Each unique violation ``i`` contributes:
   ``contribution_i = SEVERITY_WEIGHTS[severity_i] * clamp(confidence_i, 0.0, 1.0)``

3. Diminishing-Returns Aggregation:
   Contributions are sorted deterministically in descending order.
   The highest-severity violation sets the baseline, and each subsequent
   violation adds a decaying contribution (``0.5 ** k`` for ``k = 1, 2, ...``)
   so repeated minor findings cannot trivially inflate a call to critical,
   while multiple high/critical findings approach the cap cleanly:
   ``raw_score = c_0 + sum(c_k * (0.5 ** k) for k >= 1)``
   ``final_score = round(min(100.0, max(0.0, raw_score)), 2)``

4. Risk Level Bands:
   - ``low``:      ``0.0 <= score < 25.0``
   - ``medium``:   ``25.0 <= score < 60.0``
   - ``high``:     ``60.0 <= score < 85.0``
   - ``critical``: ``85.0 <= score <= 100.0``
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, Sequence

from app.models.enums import RiskLevel, Severity

SEVERITY_WEIGHTS: dict[str, float] = {
    Severity.LOW.value: 15.0,
    Severity.MEDIUM.value: 35.0,
    Severity.HIGH.value: 65.0,
    Severity.CRITICAL.value: 90.0,
}

SEVERITY_RANK: dict[str, int] = {
    Severity.LOW.value: 1,
    Severity.MEDIUM.value: 2,
    Severity.HIGH.value: 3,
    Severity.CRITICAL.value: 4,
}

HIGH_RISK_SCORE_THRESHOLD: float = 60.0
DECAY_FACTOR: float = 0.5


class ScorableViolation(Protocol):
    """Minimal violation attributes required for risk score computation."""

    severity: str
    confidence: float
    category: str
    fingerprint: str


@dataclass(frozen=True, slots=True)
class RiskAssessment:
    """Deterministic numeric risk score, risk band, and audit breakdown."""

    score: float
    level: str
    breakdown: dict[str, object]


def classify_risk_level(score: float) -> str:
    """Map a normalized [0, 100] risk score to a RiskLevel value."""
    if score >= 85.0:
        return RiskLevel.CRITICAL.value
    if score >= 60.0:
        return RiskLevel.HIGH.value
    if score >= 25.0:
        return RiskLevel.MEDIUM.value
    return RiskLevel.LOW.value


def calculate_risk_score(violations: Sequence[ScorableViolation]) -> RiskAssessment:
    """Compute a deterministic risk score between 0.0 and 100.0."""
    if not violations:
        return RiskAssessment(
            score=0.0,
            level=RiskLevel.LOW.value,
            breakdown={
                "total_violations": 0,
                "primary_contribution": 0.0,
                "secondary_contributions": [],
                "raw_score": 0.0,
                "final_score": 0.0,
            },
        )

    weighted_items: list[tuple[float, int, str, str]] = []
    for violation in violations:
        weight = SEVERITY_WEIGHTS.get(violation.severity, SEVERITY_WEIGHTS[Severity.MEDIUM.value])
        confidence = min(1.0, max(0.0, float(violation.confidence)))
        contribution = weight * confidence
        rank = SEVERITY_RANK.get(violation.severity, 0)
        weighted_items.append(
            (contribution, rank, str(violation.category), str(violation.fingerprint))
        )

    # Sort deterministically: highest contribution first, then severity rank, category, fingerprint.
    weighted_items.sort(key=lambda item: (-item[0], -item[1], item[2], item[3]))

    primary = weighted_items[0][0]
    secondary_contributions: list[float] = []
    raw_score = primary

    for idx, (contribution, _, _, _) in enumerate(weighted_items[1:], start=1):
        decayed = contribution * (DECAY_FACTOR**idx)
        secondary_contributions.append(round(decayed, 4))
        raw_score += decayed

    final_score = round(min(100.0, max(0.0, raw_score)), 2)
    level = classify_risk_level(final_score)

    return RiskAssessment(
        score=final_score,
        level=level,
        breakdown={
            "total_violations": len(violations),
            "primary_contribution": round(primary, 4),
            "secondary_contributions": secondary_contributions,
            "raw_score": round(raw_score, 4),
            "final_score": final_score,
        },
    )

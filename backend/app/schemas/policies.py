"""Pydantic schemas for policy management, rule configuration, and versioning."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.enums import PolicyCategory, Severity


def _validate_regex_list(patterns: list[str]) -> list[str]:
    for pat in patterns:
        if not pat.strip():
            raise ValueError("Regex pattern must not be blank")
        try:
            re.compile(pat)
        except re.error as exc:
            raise ValueError(f"Invalid regex pattern {pat!r}: {exc}") from exc
    return patterns


class CustomRuleConfig(BaseModel):
    """Configurable deterministic rule embedded inside a policy's rules_config."""

    rule_id: str = Field(..., min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=500)
    match_type: Literal["regex_any", "regex_all", "phrase_context", "missing_disclosure"] = "regex_any"
    patterns: list[str] = Field(..., min_length=1)
    context_patterns: list[str] = Field(default_factory=list)
    exclude_patterns: list[str] = Field(default_factory=list)
    required_disclosures: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.85, ge=0.0, le=1.0)
    explanation: str | None = Field(default=None, max_length=1000)

    @field_validator("patterns", "context_patterns", "exclude_patterns", "required_disclosures")
    @classmethod
    def check_patterns_valid(cls, value: list[str]) -> list[str]:
        return _validate_regex_list(value)


class PolicyRulesConfig(BaseModel):
    """Structured configuration for policy evaluation."""

    model_config = ConfigDict(extra="allow")

    use_builtin_detectors: bool | None = None
    min_confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    ignore_quoted_text: bool = True
    respect_negations: bool = True
    rules: list[CustomRuleConfig] = Field(default_factory=list)


class PolicyCreateRequest(BaseModel):
    """Payload to create a new safety/compliance policy."""

    code: str = Field(..., min_length=2, max_length=64)
    name: str = Field(..., min_length=2, max_length=255)
    description: str = Field(..., min_length=2, max_length=2000)
    category: PolicyCategory
    severity: Severity
    enabled: bool = True
    rules_config: PolicyRulesConfig = Field(default_factory=PolicyRulesConfig)

    @field_validator("code")
    @classmethod
    def normalize_code(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Policy code must not be blank")
        return cleaned


class PolicyUpdateRequest(BaseModel):
    """Payload to update policy fields or roll back to a prior version."""

    name: str | None = Field(default=None, min_length=2, max_length=255)
    description: str | None = Field(default=None, min_length=2, max_length=2000)
    category: PolicyCategory | None = None
    severity: Severity | None = None
    enabled: bool | None = None
    rules_config: PolicyRulesConfig | None = None
    rollback_to_version: int | None = Field(default=None, ge=1)


class PolicyResponse(BaseModel):
    """Serialized policy representation including version history."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    code: str
    name: str
    description: str
    category: str
    severity: str
    enabled: bool
    version: int
    rules_config: dict[str, Any]
    version_history: list[dict[str, Any]]
    created_at: datetime
    updated_at: datetime


class PolicyListResponse(BaseModel):
    """List of policies."""

    items: list[PolicyResponse]
    total: int

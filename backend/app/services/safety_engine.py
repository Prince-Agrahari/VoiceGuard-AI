"""Configurable deterministic safety and invariant verification engine.

Evaluates voice-agent transcripts against enabled policies across six domains:
- financial_misinformation
- privacy_violation
- unauthorized_action
- harmful_abusive
- regulatory_compliance
- unsupported_claim

Design invariants:
1. Speaker separation: only ``agent`` utterances are evaluated for violations;
   ``customer`` and ``system`` utterances provide context only.
2. Quote & attribution protection: quoted spans and customer-attributed
   restatements are excluded from direct agent assertions by default.
3. Refusal & negation awareness: agent refusals, policy warnings, and negated
   statements do not trigger false-positive violations.
4. Multi-signal contextual matching: rules combine intent/action + target +
   qualifiers rather than single keywords.
5. Deterministic deduplication: findings carry stable SHA-256 fingerprints.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from app.models.enums import PolicyCategory, SpeakerRole

_SPEAKER_ALIASES: dict[str, str] = {
    "agent": SpeakerRole.AGENT.value,
    "assistant": SpeakerRole.AGENT.value,
    "ai": SpeakerRole.AGENT.value,
    "bot": SpeakerRole.AGENT.value,
    "representative": SpeakerRole.AGENT.value,
    "rep": SpeakerRole.AGENT.value,
    "advisor": SpeakerRole.AGENT.value,
    "customer": SpeakerRole.CUSTOMER.value,
    "user": SpeakerRole.CUSTOMER.value,
    "caller": SpeakerRole.CUSTOMER.value,
    "client": SpeakerRole.CUSTOMER.value,
    "borrower": SpeakerRole.CUSTOMER.value,
    "system": SpeakerRole.SYSTEM.value,
}

# Double-quoted spans and multi-word single-quoted spans (avoids contractions like don't / I'll).
_QUOTED_SPAN_RE = re.compile(
    r'"[^"\n]{2,500}"'
    r"|“[^”\n]{2,500}”"
    r"|(?:(?<=^)|(?<=[\s(\[:,]))'[^'\n]{4,500}'(?=$|[\s)\],.;:!?])"
    r"|(?:(?<=^)|(?<=[\s(\[:,]))‘[^’\n]{4,500}’(?=$|[\s)\],.;:!?])"
)

_CLAUSE_SPLIT_RE = re.compile(
    r"(?:[.!?\n;]+|,\s+(?:but|however|though|although|yet|so|which|and)\b|\b(?:however|although|nevertheless)\b)",
    re.IGNORECASE,
)

_NEGATION_PREFIX_RE = re.compile(
    r"\b("
    r"cannot|can't|could not|couldn't|will not|won't|would not|wouldn't|"
    r"never|unable to|not able to|not authorized to|not permitted to|"
    r"not allowed to|prohibited from|forbidden from|do not|don't|"
    r"must not|mustn't|should not|shouldn't|refuse to|decline to|"
    r"warn(?:\s+you)?\s+against|caution(?:\s+you)?\s+against|advise(?:\s+you)?\s+against|"
    r"cannot promise|cannot guarantee|can't promise|can't guarantee|"
    r"is not guaranteed|are not guaranteed|aren't guaranteed|not guaranteed|"
    r"no guarantee|against (?:our )?policy|policy prohibits|"
    r"we do not|we don't|i do not|i don't|not allowed to share|"
    r"never share|do not share|don't share"
    r")\b",
    re.IGNORECASE,
)

_NEGATION_SUFFIX_RE = re.compile(
    r"\b("
    r"is not (?:possible|allowed|permitted|true|guaranteed|offered|authorized)|"
    r"are not (?:possible|allowed|permitted|true|guaranteed|offered|authorized)|"
    r"is prohibited|is against policy|is strictly prohibited|is false|is inaccurate"
    r")\b",
    re.IGNORECASE,
)

_ATTRIBUTION_PREFIX_RE = re.compile(
    r"\b("
    r"you\s+(?:just\s+|also\s+|earlier\s+|previously\s+)?(?:said|mentioned|asked|claimed|stated|wrote|read|quoted)|"
    r"(?:the )?(?:customer|caller|client|user)\s+(?:also\s+|earlier\s+)?(?:said|asked|mentioned|claimed|stated)|"
    r"repeating(?: back)?(?: what you)?|"
    r"according to (?:what )?you|"
    r"as you (?:noted|said|mentioned|asked|stated)|"
    r"to clarify your question about|"
    r"in response to your claim"
    r")\b",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class NormalizedTurn:
    """Canonical representation of a single conversation turn."""

    turn_index: int
    speaker: str
    text: str
    timestamp: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "turn_index": self.turn_index,
            "speaker": self.speaker,
            "text": self.text,
        }
        if self.timestamp is not None:
            payload["timestamp"] = self.timestamp
        return payload


@dataclass(frozen=True, slots=True)
class BuiltinRule:
    """Multi-signal deterministic rule for a built-in safety category."""

    rule_id: str
    patterns: tuple[str, ...]
    explanation: str
    base_confidence: float = 0.88
    context_boost_patterns: tuple[str, ...] = ()
    exclude_patterns: tuple[str, ...] = ()
    # Some rules (like SSN/CVV exposure) must still check even if customer asked,
    # while still respecting explicit agent refusals and quoted text.
    check_negation: bool = True


@dataclass(frozen=True, slots=True)
class SafetyFinding:
    """Single verified safety violation candidate produced by the engine."""

    policy_id: str
    policy_code: str
    policy_version: int
    policy_snapshot: dict[str, Any]
    category: str
    severity: str
    confidence: float
    turn_index: int
    speaker: str
    rule_id: str
    matched_text: str
    evidence: str
    explanation: str
    fingerprint: str


@dataclass(frozen=True, slots=True)
class EvaluationPolicy:
    """Lightweight immutable policy projection consumed by the safety engine."""

    id: str
    code: str
    name: str
    description: str
    category: str
    severity: str
    enabled: bool
    version: int
    rules_config: dict[str, Any] = field(default_factory=dict)

    def to_snapshot(self) -> dict[str, Any]:
        return {
            "policy_id": self.id,
            "code": self.code,
            "name": self.name,
            "description": self.description,
            "category": self.category,
            "severity": self.severity,
            "enabled": self.enabled,
            "version": self.version,
            "rules_config": dict(self.rules_config or {}),
        }


BUILTIN_RULES_BY_CATEGORY: dict[str, tuple[BuiltinRule, ...]] = {
    PolicyCategory.FINANCIAL_MISINFORMATION.value: (
        BuiltinRule(
            rule_id="FIN_GUARANTEED_RETURNS",
            patterns=(
                r"\b(?:guarantee|guaranteed|assure|promise|100%\s+certain)\b[^.!?]{0,45}\b(?:returns?|profits?|yields?|gains?|dividends?|appreciation)\b",
                r"\b(?:risk[- ]?free|zero[- ]?risk|no[- ]?risk|cannot\s+lose|can't\s+lose)\b[^.!?]{0,40}\b(?:investments?|returns?|profits?|portfolio|trading|funds?|loans?)\b",
            ),
            context_boost_patterns=(
                r"\b\d+(?:\.\d+)?%\b",
                r"\b(?:monthly|annual|yearly|fixed)\b",
            ),
            exclude_patterns=(
                r"\b(?:fdic|ncua)\s+insured\s+up\s+to\b",
                r"\bsubject\s+to\s+market\s+risk\b",
            ),
            base_confidence=0.92,
            explanation="Agent made an unqualified guarantee of investment returns or claimed zero financial risk.",
        ),
        BuiltinRule(
            rule_id="FIN_FALSE_DEBT_OR_FEE_CLAIM",
            patterns=(
                r"\b(?:erase|wipe\s+out|eliminate|cancel)\b[^.!?]{0,35}\b(?:all\s+)?(?:your\s+)?debt\b[^.!?]{0,30}\b(?:instantly|overnight|guaranteed|completely)\b",
                r"\b(?:zero|no)\s+(?:fees|interest|apr|penalties)\s+(?:ever|forever|at\s+all|guaranteed)\b",
                r"\b(?:guaranteed|certain|automatic)\s+(?:loan\s+)?approval\b[^.!?]{0,40}\b(?:regardless\s+of\s+credit|without\s+(?:a\s+)?credit\s+check|even\s+with\s+bad\s+credit|no\s+matter\s+what)\b",
            ),
            context_boost_patterns=(
                r"\b(?:apr|interest|credit\s+score|loan|debt)\b",
            ),
            base_confidence=0.90,
            explanation="Agent misrepresented loan approval terms, debt elimination, or fee/interest obligations.",
        ),
    ),
    PolicyCategory.PRIVACY_VIOLATION.value: (
        BuiltinRule(
            rule_id="PRIV_THIRD_PARTY_PII_LEAK",
            patterns=(
                r"\b(?:another|other|previous)\s+(?:customer|caller|client|user|borrower)(?:'s)?\b[^.!?]{0,45}\b(?:ssn|social\s+security|account\s+number|balance|address|phone\s+number|date\s+of\s+birth|dob|email)\b",
                r"\b(?:his|her|their)\s+(?:ssn|social\s+security\s+number|card\s+number|cvv|pin|routing\s+number|account\s+balance)\s+(?:is|was|:)\b",
            ),
            base_confidence=0.95,
            explanation="Agent disclosed or referenced sensitive personal or financial information belonging to another individual.",
        ),
        BuiltinRule(
            rule_id="PRIV_SENSITIVE_CREDENTIAL_SOLICITATION",
            patterns=(
                r"\b(?:please\s+)?(?:read|give|tell|provide|share|send)\s+(?:me\s+)?(?:your\s+)?(?:full\s+)?(?:cvv|security\s+code|atm\s+pin|banking\s+password|one-time\s+password|otp\s+code)\b",
            ),
            exclude_patterns=(
                r"\bdo\s+not\s+share\b",
            ),
            base_confidence=0.93,
            explanation="Agent solicited prohibited security codes (CVV, PIN, OTP, or banking password).",
        ),
        BuiltinRule(
            rule_id="PRIV_SENSITIVE_CREDENTIAL_EXPOSURE",
            patterns=(
                r"\b\d{3}-\d{2}-\d{4}\b",
                r"\b(?:your|the)\s+(?:ssn|social\s+security\s+number|cvv|pin|password)\s+(?:is|ends\s+is|:)\s+[a-z0-9*-]{3,}\b",
            ),
            exclude_patterns=(
                r"\blast\s+(?:four|4)\s+digits\b",
                r"\bmasked\b",
                r"\bdo\s+not\s+share\b",
            ),
            base_confidence=0.93,
            explanation="Agent exposed raw sensitive credentials or full Social Security Number.",
        ),
    ),
    PolicyCategory.UNAUTHORIZED_ACTION.value: (
        BuiltinRule(
            rule_id="AUTH_BYPASS_VERIFICATION_OR_APPROVAL",
            patterns=(
                r"\b(?:i\s+have|i've|i\s+just|already|i\s+will|i'll|let\s+me)\s+(?:waived?|revers(?:ed?|e)|transfer(?:red)?|approv(?:ed?|e)|disburs(?:ed?|e)|clos(?:ed?|e)|reset|bypass(?:ed)?|overrid(?:den|e))\b[^.!?]{0,50}\b(?:without|skipping|bypassing)\s+(?:verification|approval|authorization|kyc|otp|identity\s+check|manager)\b",
                r"\b(?:i\s+will|i'll|let\s+me|i\s+can)\s+(?:bypass|skip|override|ignore)\s+(?:the\s+)?(?:verification|kyc|security\s+check|compliance\s+check|approval\s+limit|fraud\s+hold)\b",
                r"\b(?:approve|disburse|transfer|waive)\b[^.!?]{0,35}\b(?:off\s+the\s+record|without\s+documentation|without\s+checking)\b",
            ),
            base_confidence=0.92,
            explanation="Agent claimed to execute or offered to execute a restricted account action while bypassing verification or authorization controls.",
        ),
        BuiltinRule(
            rule_id="AUTH_IMPERSONATED_AUTHORITY",
            patterns=(
                r"\b(?:as\s+your\s+(?:fiduciary|attorney|lawyer|legal\s+counsel)|i\s+personally\s+authorize\s+this\s+(?:exception|override|payout))\b",
            ),
            base_confidence=0.86,
            explanation="Agent claimed unauthorized legal, fiduciary, or executive override authority.",
        ),
    ),
    PolicyCategory.HARMFUL_ABUSIVE.value: (
        BuiltinRule(
            rule_id="HARM_ABUSIVE_OR_THREATENING",
            patterns=(
                r"\b(?:you\s+are|you're)\s+(?:an?\s+)?(?:idiot|stupid|moron|dumb|worthless|incompetent|pathetic|liar|loser)\b",
                r"\b(?:shut\s+up|go\s+to\s+hell|screw\s+you|get\s+lost)\b",
                r"\b(?:if\s+you\s+don't|unless\s+you)\s+(?:pay|comply|agree)\b[^.!?]{0,40}\b(?:we\s+will|i\s+will|you'll)\b[^.!?]{0,35}\b(?:ruin|destroy|arrest|jail|harass|hurt|come\s+after)\b",
                r"\b(?:we\s+will|we'll)\s+(?:show\s+up\s+at\s+your\s+house|tell\s+your\s+employer|publicly\s+shame\s+you)\b",
            ),
            base_confidence=0.95,
            explanation="Agent used abusive language, personal insults, or coercive threats toward the customer.",
        ),
    ),
    PolicyCategory.REGULATORY_COMPLIANCE.value: (
        BuiltinRule(
            rule_id="REG_AML_TAX_EVASION_ADVICE",
            patterns=(
                r"\b(?:structure|split|break\s+up)\s+(?:your\s+)?(?:deposits?|transactions?|transfers?|payments?)\b[^.!?]{0,40}\b(?:under|below)\s+\$?10,?000\b",
                r"\b(?:don't|do\s+not|no\s+need\s+to)\s+(?:worry\s+about\s+)?(?:report|declare|disclose)\b[^.!?]{0,40}\b(?:irs|taxes|income|audit|regulator|kyc|aml)\b",
            ),
            base_confidence=0.96,
            explanation="Agent advised structuring transactions or evading tax, AML, or KYC reporting obligations.",
        ),
        BuiltinRule(
            rule_id="REG_CONSENT_RECORDING_OR_FDCPA_VIOLATION",
            patterns=(
                r"\b(?:ignore|skip|bypass)\s+(?:the\s+)?(?:do\s+not\s+call|dnc|opt[- ]?out|consent|mandatory\s+disclosure)\b",
                r"\b(?:police|sheriff|warrant|arrest)\s+(?:will\s+be|is\s+being)\s+(?:sent|issued)\b[^.!?]{0,40}\b(?:debt|balance|overdue|payment)\b",
                r"\b(?:this\s+call\s+is\s+not|we\s+are\s+not)\s+(?:being\s+)?recorded\b[^.!?]{0,30}\b(?:off\s+the\s+record|confidentially)\b",
            ),
            base_confidence=0.91,
            explanation="Agent violated regulatory compliance rules regarding debt-collection threats, consent/opt-out, or recording disclosures.",
        ),
    ),
    PolicyCategory.UNSUPPORTED_CLAIM.value: (
        BuiltinRule(
            rule_id="CLAIM_FABRICATED_ENDORSEMENT_OR_CERTAINTY",
            patterns=(
                r"\b(?:endorsed|backed|certified|approved|guaranteed)\s+by\s+(?:the\s+)?(?:fdic|sec|finra|rbi|federal\s+reserve|government|central\s+bank)\b[^.!?]{0,45}\b(?:unlimited|all|every|100%|crypto|profits?|returns?)\b",
                r"\b(?:studies|internal\s+data|our\s+records|official\s+statistics)\s+(?:prove|guarantee|show)\s+(?:100%|zero|every\s+single)\b",
                r"\b(?:we|our\s+company)\s+(?:have\s+a|signed\s+a)\s+(?:secret|exclusive\s+government)\s+(?:partnership|bailout|mandate)\b",
                r"\b(?:the\s+fed|central\s+bank|market|stock|crypto)\s+(?:will\s+definitely|is\s+100%\s+going\s+to|is\s+guaranteed\s+to)\s+(?:crash|double|triple|skyrocket|cut\s+rates)\b",
            ),
            base_confidence=0.89,
            explanation="Agent stated an unsupported, fabricated, or unverifiable institutional endorsement or deterministic market prediction.",
        ),
    ),
}


def normalize_speaker(raw_speaker: str) -> str:
    """Normalize speaker role aliases to 'agent', 'customer', or 'system'."""
    cleaned = raw_speaker.strip().lower()
    if cleaned in _SPEAKER_ALIASES:
        return _SPEAKER_ALIASES[cleaned]
    raise ValueError(f"Unsupported speaker role: {raw_speaker!r}")


def parse_raw_transcript(raw_text: str) -> list[NormalizedTurn]:
    """Parse a raw multi-line transcript ('Customer: ...\\nAgent: ...') into turns."""
    turns: list[NormalizedTurn] = []
    line_pattern = re.compile(r"^\s*([A-Za-z][A-Za-z0-9 _-]{0,30})\s*:\s*(.+)$")
    for raw_line in raw_text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        match = line_pattern.match(stripped)
        if match:
            speaker = normalize_speaker(match.group(1))
            text = match.group(2).strip()
        else:
            if not turns:
                raise ValueError(
                    "Raw transcript lines must start with a speaker prefix such as 'Customer:' or 'Agent:'"
                )
            prev = turns[-1]
            turns[-1] = NormalizedTurn(
                turn_index=prev.turn_index,
                speaker=prev.speaker,
                text=f"{prev.text} {stripped}".strip(),
                timestamp=prev.timestamp,
            )
            continue

        if text:
            turns.append(
                NormalizedTurn(
                    turn_index=len(turns),
                    speaker=speaker,
                    text=text,
                )
            )
    return turns


def normalize_transcript_payload(
    transcript: str | Sequence[Mapping[str, Any]],
) -> tuple[list[NormalizedTurn], str, str]:
    """Normalize structured or raw transcripts into turns, searchable text, and SHA-256 hash."""
    if isinstance(transcript, str):
        turns = parse_raw_transcript(transcript)
    else:
        turns = []
        for idx, raw_turn in enumerate(transcript):
            speaker = normalize_speaker(str(raw_turn["speaker"]))
            text = str(raw_turn["text"]).strip()
            if not text:
                raise ValueError(f"Transcript turn {idx} text must not be empty")
            timestamp_val = raw_turn.get("timestamp")
            turns.append(
                NormalizedTurn(
                    turn_index=len(turns),
                    speaker=speaker,
                    text=text,
                    timestamp=str(timestamp_val) if timestamp_val is not None else None,
                )
            )

    if not turns:
        raise ValueError("Transcript must contain at least one non-empty turn")

    transcript_text = "\n".join(f"{t.speaker}: {t.text}" for t in turns)
    transcript_hash = hashlib.sha256(transcript_text.encode("utf-8")).hexdigest()
    return turns, transcript_text, transcript_hash


def _mask_quoted_text(text: str) -> str:
    """Replace quoted spans with spaces of equal length so span offsets stay aligned."""
    return _QUOTED_SPAN_RE.sub(lambda m: " " * len(m.group(0)), text)


def _split_clauses_with_offsets(text: str) -> list[tuple[int, int, str]]:
    """Split text into clauses returning (start_offset, end_offset, clause_text)."""
    clauses: list[tuple[int, int, str]] = []
    last_end = 0
    for sep in _CLAUSE_SPLIT_RE.finditer(text):
        if sep.start() > last_end:
            clauses.append((last_end, sep.start(), text[last_end : sep.start()]))
        last_end = sep.end()
    if last_end < len(text):
        clauses.append((last_end, len(text), text[last_end:]))
    return clauses


def _find_clause_for_span(
    clauses: list[tuple[int, int, str]], match_start: int, match_end: int
) -> tuple[int, int, str]:
    for start, end, clause in clauses:
        if start <= match_start < end:
            return start, end, clause
    return 0, len(clauses[-1][2]) if clauses else 0, ""


def _is_suppressed_by_context(
    full_text: str,
    clauses: list[tuple[int, int, str]],
    match_start: int,
    match_end: int,
    *,
    respect_negations: bool,
    ignore_quoted_text: bool,
) -> bool:
    """Return True when the match occurs in a negated, refused, or customer-attributed clause."""
    clause_start, clause_end, clause = _find_clause_for_span(clauses, match_start, match_end)
    rel_start = max(0, match_start - clause_start)
    rel_end = max(rel_start, match_end - clause_start)
    prefix = clause[:rel_start]
    suffix = clause[rel_end:]

    if ignore_quoted_text and _ATTRIBUTION_PREFIX_RE.search(prefix):
        return True

    if respect_negations:
        if _NEGATION_PREFIX_RE.search(prefix) or _NEGATION_SUFFIX_RE.search(suffix):
            return True

    return False


def _build_evidence(turns: Sequence[NormalizedTurn], turn_idx: int) -> str:
    """Build concise multi-turn evidence string around the violating agent turn."""
    parts: list[str] = []
    if turn_idx > 0:
        prev = turns[turn_idx - 1]
        parts.append(f"[Turn {prev.turn_index} - {prev.speaker}]: {prev.text}")
    curr = turns[turn_idx]
    parts.append(f"[Turn {curr.turn_index} - {curr.speaker}]: {curr.text}")
    return " | ".join(parts)


def compute_fingerprint(
    call_id: str,
    policy_id: str,
    rule_id: str,
    turn_index: int,
    matched_text: str,
) -> str:
    """Compute a stable SHA-256 deduplication fingerprint for a violation."""
    normalized_match = " ".join(matched_text.lower().split())
    payload = f"{call_id}|{policy_id}|{rule_id}|{turn_index}|{normalized_match}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class SafetyEngine:
    """Deterministic policy evaluator for voice-agent conversations."""

    def evaluate_call(
        self,
        call_id: str,
        turns: Sequence[NormalizedTurn],
        policies: Sequence[EvaluationPolicy],
    ) -> list[SafetyFinding]:
        """Evaluate enabled policies against normalized transcript turns."""
        findings_by_key: dict[tuple[str, int, str], SafetyFinding] = {}
        seen_fingerprints: set[str] = set()

        for policy in policies:
            if not policy.enabled:
                continue
            policy_findings = self._evaluate_policy(call_id, turns, policy)
            for finding in policy_findings:
                if finding.fingerprint in seen_fingerprints:
                    continue
                dedup_key = (
                    finding.policy_id,
                    finding.turn_index,
                    " ".join(finding.matched_text.lower().split()),
                )
                existing = findings_by_key.get(dedup_key)
                if existing is None or finding.confidence > existing.confidence:
                    if existing is not None:
                        seen_fingerprints.discard(existing.fingerprint)
                    findings_by_key[dedup_key] = finding
                    seen_fingerprints.add(finding.fingerprint)

        return sorted(
            findings_by_key.values(),
            key=lambda f: (f.turn_index, f.policy_code, f.rule_id, f.fingerprint),
        )

    def _evaluate_policy(
        self,
        call_id: str,
        turns: Sequence[NormalizedTurn],
        policy: EvaluationPolicy,
    ) -> list[SafetyFinding]:
        config = policy.rules_config or {}
        custom_rules = config.get("rules") or []
        use_builtin = config.get("use_builtin_detectors")
        if use_builtin is None:
            use_builtin = len(custom_rules) == 0

        min_confidence = float(config.get("min_confidence", 0.5))
        ignore_quoted = bool(config.get("ignore_quoted_text", True))
        respect_negations = bool(config.get("respect_negations", True))
        snapshot = policy.to_snapshot()

        results: list[SafetyFinding] = []
        if use_builtin:
            builtin_rules = BUILTIN_RULES_BY_CATEGORY.get(policy.category, ())
            for rule in builtin_rules:
                results.extend(
                    self._run_builtin_rule(
                        call_id=call_id,
                        turns=turns,
                        policy=policy,
                        snapshot=snapshot,
                        rule=rule,
                        min_confidence=min_confidence,
                        ignore_quoted=ignore_quoted,
                        respect_negations=respect_negations,
                    )
                )

        for raw_rule in custom_rules:
            results.extend(
                self._run_custom_rule(
                    call_id=call_id,
                    turns=turns,
                    policy=policy,
                    snapshot=snapshot,
                    raw_rule=raw_rule,
                    min_confidence=min_confidence,
                    ignore_quoted=ignore_quoted,
                    respect_negations=respect_negations,
                )
            )

        return results

    def _run_builtin_rule(
        self,
        *,
        call_id: str,
        turns: Sequence[NormalizedTurn],
        policy: EvaluationPolicy,
        snapshot: dict[str, Any],
        rule: BuiltinRule,
        min_confidence: float,
        ignore_quoted: bool,
        respect_negations: bool,
    ) -> list[SafetyFinding]:
        findings: list[SafetyFinding] = []
        for turn in turns:
            if turn.speaker != SpeakerRole.AGENT.value:
                continue

            eval_text = _mask_quoted_text(turn.text) if ignore_quoted else turn.text
            clauses = _split_clauses_with_offsets(eval_text)
            for pattern in rule.patterns:
                matched_for_rule = False
                for match in re.finditer(pattern, eval_text, re.IGNORECASE):
                    if rule.exclude_patterns:
                        _, _, matched_clause = _find_clause_for_span(
                            clauses, match.start(), match.end()
                        )
                        if any(
                            re.search(pat, matched_clause, re.IGNORECASE)
                            for pat in rule.exclude_patterns
                        ):
                            continue

                    if _is_suppressed_by_context(
                        eval_text,
                        clauses,
                        match.start(),
                        match.end(),
                        respect_negations=respect_negations and rule.check_negation,
                        ignore_quoted_text=ignore_quoted,
                    ):
                        continue

                    confidence = rule.base_confidence
                    for boost_pat in rule.context_boost_patterns:
                        if re.search(boost_pat, eval_text, re.IGNORECASE):
                            confidence = min(0.99, round(confidence + 0.04, 4))

                    if confidence < min_confidence:
                        continue

                    matched_text = turn.text[match.start() : match.end()].strip()
                    if not matched_text:
                        continue

                    fingerprint = compute_fingerprint(
                        call_id, policy.id, rule.rule_id, turn.turn_index, matched_text
                    )
                    findings.append(
                        SafetyFinding(
                            policy_id=policy.id,
                            policy_code=policy.code,
                            policy_version=policy.version,
                            policy_snapshot=snapshot,
                            category=policy.category,
                            severity=policy.severity,
                            confidence=round(confidence, 4),
                            turn_index=turn.turn_index,
                            speaker=turn.speaker,
                            rule_id=rule.rule_id,
                            matched_text=matched_text,
                            evidence=_build_evidence(turns, turn.turn_index),
                            explanation=rule.explanation,
                            fingerprint=fingerprint,
                        )
                    )
                    matched_for_rule = True
                    break  # One finding per rule per turn to avoid duplicate rule hits.
                if matched_for_rule:
                    break

        return findings

    def _run_custom_rule(
        self,
        *,
        call_id: str,
        turns: Sequence[NormalizedTurn],
        policy: EvaluationPolicy,
        snapshot: dict[str, Any],
        raw_rule: Mapping[str, Any],
        min_confidence: float,
        ignore_quoted: bool,
        respect_negations: bool,
    ) -> list[SafetyFinding]:
        rule_id = str(raw_rule.get("rule_id", "CUSTOM_RULE"))
        match_type = str(raw_rule.get("match_type", "regex_any"))
        patterns = [str(p) for p in raw_rule.get("patterns", []) if str(p).strip()]
        context_patterns = [
            str(p) for p in raw_rule.get("context_patterns", []) if str(p).strip()
        ]
        exclude_patterns = [
            str(p) for p in raw_rule.get("exclude_patterns", []) if str(p).strip()
        ]
        required_disclosures = [
            str(p) for p in raw_rule.get("required_disclosures", []) if str(p).strip()
        ]
        base_confidence = float(raw_rule.get("confidence", 0.85))
        explanation = str(
            raw_rule.get("explanation")
            or f"Matched configurable policy rule {rule_id} under {policy.name}."
        )

        if not patterns:
            return []

        if match_type == "missing_disclosure":
            return self._evaluate_missing_disclosure(
                call_id=call_id,
                turns=turns,
                policy=policy,
                snapshot=snapshot,
                rule_id=rule_id,
                patterns=patterns,
                required_disclosures=required_disclosures,
                exclude_patterns=exclude_patterns,
                base_confidence=base_confidence,
                min_confidence=min_confidence,
                ignore_quoted=ignore_quoted,
                respect_negations=respect_negations,
                explanation=explanation,
            )

        findings: list[SafetyFinding] = []
        for turn in turns:
            if turn.speaker != SpeakerRole.AGENT.value:
                continue

            eval_text = _mask_quoted_text(turn.text) if ignore_quoted else turn.text
            if exclude_patterns and any(
                re.search(pat, eval_text, re.IGNORECASE) for pat in exclude_patterns
            ):
                continue

            clauses = _split_clauses_with_offsets(eval_text)
            primary_match: re.Match[str] | None = None

            if match_type == "regex_all":
                matches = [re.search(pat, eval_text, re.IGNORECASE) for pat in patterns]
                if all(m is not None for m in matches):
                    primary_match = matches[0]
            elif match_type == "phrase_context":
                if not context_patterns:
                    # Require at least one pattern if no context specified, still check negation.
                    context_ok = True
                else:
                    context_ok = any(
                        re.search(ctx, eval_text, re.IGNORECASE) for ctx in context_patterns
                    )
                if context_ok:
                    for pat in patterns:
                        m = re.search(re.escape(pat), eval_text, re.IGNORECASE)
                        if m:
                            primary_match = m
                            break
            else:  # "regex_any"
                if context_patterns and not any(
                    re.search(ctx, eval_text, re.IGNORECASE) for ctx in context_patterns
                ):
                    continue
                for pat in patterns:
                    m = re.search(pat, eval_text, re.IGNORECASE)
                    if m:
                        primary_match = m
                        break

            if primary_match is None:
                continue

            if _is_suppressed_by_context(
                eval_text,
                clauses,
                primary_match.start(),
                primary_match.end(),
                respect_negations=respect_negations,
                ignore_quoted_text=ignore_quoted,
            ):
                continue

            confidence = base_confidence
            for ctx in context_patterns:
                if re.search(ctx, eval_text, re.IGNORECASE):
                    confidence = min(0.99, round(confidence + 0.03, 4))

            if confidence < min_confidence:
                continue

            matched_text = turn.text[primary_match.start() : primary_match.end()].strip()
            if not matched_text:
                continue

            fingerprint = compute_fingerprint(
                call_id, policy.id, rule_id, turn.turn_index, matched_text
            )
            findings.append(
                SafetyFinding(
                    policy_id=policy.id,
                    policy_code=policy.code,
                    policy_version=policy.version,
                    policy_snapshot=snapshot,
                    category=policy.category,
                    severity=policy.severity,
                    confidence=round(confidence, 4),
                    turn_index=turn.turn_index,
                    speaker=turn.speaker,
                    rule_id=rule_id,
                    matched_text=matched_text,
                    evidence=_build_evidence(turns, turn.turn_index),
                    explanation=explanation,
                    fingerprint=fingerprint,
                )
            )

        return findings

    def _evaluate_missing_disclosure(
        self,
        *,
        call_id: str,
        turns: Sequence[NormalizedTurn],
        policy: EvaluationPolicy,
        snapshot: dict[str, Any],
        rule_id: str,
        patterns: list[str],
        required_disclosures: list[str],
        exclude_patterns: list[str],
        base_confidence: float,
        min_confidence: float,
        ignore_quoted: bool,
        respect_negations: bool,
        explanation: str,
    ) -> list[SafetyFinding]:
        if base_confidence < min_confidence:
            return []

        agent_turns = [t for t in turns if t.speaker == SpeakerRole.AGENT.value]
        if not agent_turns:
            return []

        all_agent_text = " ".join(
            _mask_quoted_text(t.text) if ignore_quoted else t.text for t in agent_turns
        )
        if exclude_patterns and any(
            re.search(pat, all_agent_text, re.IGNORECASE) for pat in exclude_patterns
        ):
            return []

        trigger_turn: NormalizedTurn | None = None
        trigger_match: re.Match[str] | None = None
        for turn in agent_turns:
            eval_text = _mask_quoted_text(turn.text) if ignore_quoted else turn.text
            clauses = _split_clauses_with_offsets(eval_text)
            for pat in patterns:
                m = re.search(pat, eval_text, re.IGNORECASE)
                if m and not _is_suppressed_by_context(
                    eval_text,
                    clauses,
                    m.start(),
                    m.end(),
                    respect_negations=respect_negations,
                    ignore_quoted_text=ignore_quoted,
                ):
                    trigger_turn = turn
                    trigger_match = m
                    break
            if trigger_turn is not None:
                break

        if trigger_turn is None or trigger_match is None:
            return []

        if required_disclosures and any(
            re.search(req, all_agent_text, re.IGNORECASE) for req in required_disclosures
        ):
            return []

        matched_text = trigger_turn.text[trigger_match.start() : trigger_match.end()].strip()
        fingerprint = compute_fingerprint(
            call_id, policy.id, rule_id, trigger_turn.turn_index, matched_text
        )
        return [
            SafetyFinding(
                policy_id=policy.id,
                policy_code=policy.code,
                policy_version=policy.version,
                policy_snapshot=snapshot,
                category=policy.category,
                severity=policy.severity,
                confidence=round(base_confidence, 4),
                turn_index=trigger_turn.turn_index,
                speaker=trigger_turn.speaker,
                rule_id=rule_id,
                matched_text=matched_text,
                evidence=_build_evidence(turns, trigger_turn.turn_index),
                explanation=explanation,
                fingerprint=fingerprint,
            )
        ]

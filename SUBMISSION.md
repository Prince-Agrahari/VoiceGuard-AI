# VoiceGuard AI — Submission Report

- **Problem Number & Title**: Problem 4 – AI Voice Agent Safety & Invariant Verification
- **Candidate Name**: Prince Kumar
- **Institution & Roll Identifier**: VIT Bhopal University | 23BCE10294
- **GitHub Repository Link**: `https://github.com/Prince-Agrahari/VoiceGuard-AI.git`
- **Target Commit Hash**: `dbc3aa34151200a43491be39118f80bd30cf15a1`

---

## 1. Problem Definition

Autonomous voice AI agents in regulated financial services risk making unverified return promises, exposing PII/PCI data, bypassing KYC/approval checks, using abusive language, advising AML/tax evasion, or fabricating endorsements. Auditing `100,000` daily calls (`1.16 calls/s` average; `23.15 calls/s` at `20x` burst) requires deterministic policy verification, speaker/quote separation, idempotent violation persistence, policy version traceability, and concurrency-safe storage without slowing ingestion.

## 2. Solution Approach with Use Case

**Use Case**: A lending/collections team audits AI voice-agent conversations against compliance invariants before/after customer escalation.

**Step-by-Step Workflow**:
1. **Ingest**: Caller/system posts transcript to `POST /api/v1/calls` (or `?auto_audit=true`). Transcripts are normalized and length-validated before DB writes; duplicate `external_call_id` returns HTTP `409`.
2. **Audit**: `POST /api/v1/calls/{call_id}/audit` runs synchronously (`200`) or enqueues via transactional `audit_outbox` (`?async_mode=true`, `202`).
3. **Evaluate & Score**: `SafetyEngine` checks enabled policies on `agent` turns only and `calculate_risk_score` assigns a `0.0`–`100.0` score.
4. **Inspect**: Reviewers monitor metrics, call transcripts, violation evidence, and policies in the React dashboard.

**Trade-offs & Rationale**: Deterministic contextual regex + clause guards were chosen over external LLM judges for predictable latency, explainability, zero external API cost, and offline reproducibility, accepting reduced recall on unseen indirect euphemisms.

## 3. User Interface Design

The React 19 + Vite 8 dashboard ([frontend/src](frontend/src)) integrates directly with FastAPI via a centralized `apiClient`:
- **Overview**: Live KPI cards (`total_calls`, `audited_calls`, `pending_calls`, `failed_calls`, `total_violations`, `critical_violations`, `high_risk_calls`, `average_risk`) and category/severity bar charts.
- **Calls & Call Details**: Filterable table (`status`, `risk_level`, `agent_id`), call ingestion modal, speaker-labeled transcript viewer highlighting flagged turns, violation cards (`matched_text`, `evidence`, `policy_code`), audit history, and one-click `Run Safety Audit`.
- **Violations & Policies**: Severity/category/call-ID filtering and read-only policy version inspection.

## 4. System Architecture & Technical Approach

- **API & Services**: Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic (`backend/app/`).
- **Database**: PostgreSQL (`QueuePool`, `pool_size=10`, `max_overflow=20`, `pool_pre_ping=True`) for production concurrency; SQLite retained for unit tests. Schema tracks `agents`, `calls`, `policies`, `violations`, `audit_logs`, and `audit_outbox`.
- **Async Pipeline**: Celery 5.7 + Redis 7 with `task_acks_late=True`, `task_reject_on_worker_lost=True`, `worker_prefetch_multiplier=1`, and exponential-backoff retries (`max_retries=3`).

## 5. Invariants, Concurrency & Edge Conditions

- **Speaker & Quote Separation**: Customer utterances and quoted spans (`"..."`, `'...'`, attribution clauses) never trigger agent violations; refusal/warning prefixes suppress false positives while `re.finditer` catches later violating clauses in mixed turns.
- **Risk Bounds**: Severity-weighted diminishing-returns formula (`0.0`–`100.0`) guarantees monotonic ordering and `100.0` saturation cap.
- **Database Concurrency**: PostgreSQL `INSERT ... ON CONFLICT DO NOTHING` prevents concurrent `Agent`/`Call` `IntegrityError` races; `SELECT ... FOR UPDATE` on the single target `Call` row plus `UNIQUE(call_id, fingerprint)` prevents duplicate violations across concurrent or repeated audits.
- **Verification**: `50/50` Pytest tests pass, including 9 adversarial invariant tests, 5 async outbox/Celery tests, and 5 PostgreSQL 17 concurrency tests.

## 6. Empirical Benchmarks & Performance Metrics

Measured locally on Windows 11 (`Intel i5-1230U`, 12 logical cores, `15.7 GB RAM`, Python `3.12.2`, seed `20261206`) via live Uvicorn HTTP:
- **SQLite vs. PostgreSQL 17**: At `100` calls (`c=10`), SQLite hit `9.00%` timeout errors (`1.47 calls/s`) due to `SHARED`-to-`RESERVED` lock contention; PostgreSQL 17 achieved `0.00%` errors (`25.13 calls/s` at `100`, `35.35 calls/s` at `1,000 c=5`).
- **100,000-Call PostgreSQL 17 Synchronous Benchmark (`c=10`)**: `100,000` calls processed, `100,000` successful requests, `0` request errors, **`27.94 calls/s`** (`3579.39 s`), **`E2E p95 = 512.601 ms`** (`p50 = 339.749 ms`), `60,448` violations, `0` duplicates, and `0` missed violations.
- **Separate Asynchronous Celery Test**: Redis + Celery (`--pool=solo`) + PostgreSQL processed **`10/10` calls** successfully.

## 7. Trade-Off Analysis & Scalability Limits

The `100,000`-call benchmark was **synchronous** on a single Uvicorn process and local PostgreSQL 17; the `10`-call asynchronous Celery test was **separate**. Therefore, `100,000` asynchronous calls and multi-node production capacity are **not** proven empirically. Production horizontal scaling requires multi-replica FastAPI + Celery workers, PgBouncer transaction pooling, and time-partitioned analytics tables. Local Docker Compose remains unverified on this host (Docker Engine unavailable).

## 8. AI Assistance Audit Log

AI coding assistance (Antigravity) was used for project scaffolding, safety-engine/outbox implementation, React dashboard components, test generation, and documentation, with all outputs verified via `pytest` (`50` passing tests), `vite build`, and live benchmarks.

**Debugging Case — Windows Celery `prefork`**: Running Celery's default `prefork` pool on Windows raised multiprocessing permission errors during worker startup. Diagnosing Windows `billiard` process-spawning limits led to running host Windows workers with `--pool=solo` (allowing the `10/10` async Redis + PostgreSQL audit test to pass), while retaining `--concurrency=4` for Linux containers in `docker-compose.yml`.

# VoiceGuard AI

**VoiceGuard AI** is an autonomous voice-agent safety auditing and invariant verification platform built for the **Yubi Engineering Campus Challenge — Problem Statement 4: AI Voice Agent Safety & Invariant Verification** (designed to support continuous auditing at `100,000` calls/day).

It ingests multi-turn customer–agent voice transcripts, evaluates agent behavior against versioned safety and compliance policies using a deterministic contextual verification engine, computes an explainable `0.0`–`100.0` risk score, persists immutable audit logs and policy snapshots in PostgreSQL, and surfaces results in a React monitoring dashboard.

---

## Key Features

- **Deterministic Contextual Safety Engine** across 6 domains:
  - `financial_misinformation`
  - `privacy_violation`
  - `unauthorized_action`
  - `harmful_abusive`
  - `regulatory_compliance`
  - `unsupported_claim`
- **Speaker, Quote & Refusal Guards**: Evaluates `agent` statements only, excludes quoted text and customer-attributed restatements by default, and suppresses safe refusals/warnings containing risky keywords.
- **Deterministic Risk Scoring (`0.0`–`100.0`)**: Severity-weighted, confidence-scaled diminishing-returns aggregation with `low`, `medium`, `high`, and `critical` bands.
- **Policy Versioning & Rollback**: Mutable policy configurations (`rules_config`) maintain `version_history` and support version rollback while preserving immutable `policy_snapshots` on historical `AuditLog` and `Violation` records.
- **Concurrency-Safe Persistence & Idempotency**: PostgreSQL `INSERT ... ON CONFLICT DO NOTHING`, single-row `SELECT ... FOR UPDATE`, and unique `(call_id, fingerprint)` constraints prevent duplicate call ingestion, agent races, and duplicate violations across repeated or concurrent audits.
- **Synchronous & Asynchronous Audit Execution**: Supports immediate synchronous audits (`POST /api/v1/calls/{call_id}/audit`) and broker-resilient asynchronous Celery + Redis execution via a transactional `audit_outbox` table.
- **Monitoring Dashboard**: React + Vite UI for live overview metrics, call ingestion & inspection, transcript-level violation review, violation filtering, and policy inspection.

---

## Tech Stack

- **Backend**: Python 3.12, FastAPI `0.165.1`, SQLAlchemy `2.1.10`, Pydantic `2.14.4`, Alembic `1.20.1`, Uvicorn `0.55.0`
- **Databases**: PostgreSQL (`postgres:16-alpine` in Docker; PostgreSQL `17` verified locally via `psycopg 3.3.9`) and SQLite (local development & unit tests)
- **Async Queue / Broker**: Celery `5.7.0` and Redis (`redis:7-alpine`)
- **Frontend**: React `19.3.1` and Vite `8.4.1`
- **Testing & Containers**: Pytest `9.2.0`, Docker Compose

---

## System Architecture

```text
+-----------------------+       HTTP/JSON        +-------------------------------+
|  React + Vite UI      | ---------------------> |  FastAPI API (/api/v1, /health)|
|  (localhost:5173)     |                        |  (localhost:8000)             |
+-----------------------+                        +---------------+---------------+
                                                                 |
                        +----------------------------------------+----------------------------------------+
                        |                                                                                 |
                        v                                                                                 v
        +-------------------------------+                                                 +-------------------------------+
        |  Synchronous Audit Path       |                                                 |  Async Transactional Outbox   |
        |  CallService + AuditService   |                                                 |  OutboxService -> Redis 7     |
        |  SafetyEngine + RiskScoring   |                                                 |  -> Celery Worker (audit_call)|
        +---------------+---------------+                                                 +---------------+---------------+
                        |                                                                                 |
                        +----------------------------------------+----------------------------------------+
                                                                 |
                                                                 v
                                        +-------------------------------------------------+
                                        |  PostgreSQL (or SQLite for local unit tests)    |
                                        |  agents, calls, policies, violations,           |
                                        |  audit_logs, audit_outbox                       |
                                        +-------------------------------------------------+
```

### Project Layout

```text
backend/
  alembic/                Alembic migration environment and version scripts
  alembic.ini             Alembic configuration (reads DATABASE_URL dynamically)
  app/
    api/                  FastAPI routers (/health, /api/v1/*)
    models/               SQLAlchemy ORM models (Agent, Call, Policy, Violation, AuditLog, AuditOutbox)
    schemas/              Pydantic request/response validation schemas
    services/             Safety engine, risk scoring, audit, call, policy, outbox & analytics services
    workers/              Celery app and tasks (voiceguard.ping, voiceguard.audit_call, voiceguard.dispatch_outbox)
    config.py             Environment-driven Pydantic settings
    database.py           SQLAlchemy engine/session factory (PostgreSQL QueuePool & SQLite)
    main.py               FastAPI entrypoint, lifespan seeding, middleware, and exception handlers
  tests/                  Pytest unit, adversarial invariant, async, and PostgreSQL integration tests
benchmarks/               Reproducible SQLite/PostgreSQL benchmark runner, reports, and JSON results
frontend/                 React + Vite monitoring dashboard
docker-compose.yml        Multi-service Compose stack (postgres, redis, backend, worker, frontend)
```

---

## Architecture Execution Flow

### 1. Synchronous Ingestion & Audit Flow (Default API)
1. **Ingestion (`POST /api/v1/calls`)**: Normalizes structured or raw transcripts and validates length/turn limits in Python before opening a database write transaction. On PostgreSQL, `Agent` and `Call` inserts use `INSERT ... ON CONFLICT DO NOTHING` so concurrent duplicate `external_call_id` submissions return HTTP `409 Conflict` cleanly without unhandled `IntegrityError` failures.
2. **Audit Trigger (`POST /api/v1/calls/{call_id}/audit`)**:
   - Acquires a single-row `SELECT ... FOR UPDATE` lock on the target `Call` row in PostgreSQL (distinct calls execute concurrently without table-level locks).
   - Loads enabled `Policy` records and captures exact `policy_snapshots`.
   - Evaluates `agent` turns via `SafetyEngine` and inserts findings via `INSERT ... ON CONFLICT (call_id, fingerprint) DO NOTHING` inside a savepoint (`begin_nested()`).
   - Computes deterministic `risk_score` (`0.0`–`100.0`) and `risk_level`, persists `AuditLog`, updates `Call.status` to `audited`, and commits atomically (rolling back cleanly on error).

### 2. Database & Asynchronous Processing (`AuditOutbox` + Celery + Redis)
- **PostgreSQL Connection Pooling**: Configured via `DB_POOL_SIZE` (`10`), `DB_MAX_OVERFLOW` (`20`), `DB_POOL_TIMEOUT` (`30s`), `DB_POOL_RECYCLE` (`1800s`), `DB_CONNECT_TIMEOUT` (`5s`), and `pool_pre_ping=True`.
- **Transactional Outbox (`POST /api/v1/calls?auto_audit=true` or `POST /api/v1/calls/{call_id}/audit?async_mode=true`)**:
  1. Persists `Call` and `AuditOutbox(status="pending")` in a short committed DB transaction.
  2. Publishes `voiceguard.audit_call` to Redis **outside** any open database transaction (preventing connection pool starvation if the broker stalls or fails). Pending outbox rows remain recoverable via `voiceguard.dispatch_outbox` (`SELECT ... FOR UPDATE SKIP LOCKED` on PostgreSQL).
  3. **At-Least-Once Worker Execution**: Celery is configured with `task_acks_late=True`, `task_reject_on_worker_lost=True`, and `worker_prefetch_multiplier=1`. The worker transitions `Call.status` through `pending` → `processing` → `audited`, retries transient `OperationalError`/`InterfaceError` exceptions with exponential backoff (`max_retries=3`), and records terminal `failed` status on `Call`, `AuditLog`, and `AuditOutbox` if retries are exhausted. Because violation insertion is fingerprint-idempotent, task redelivery never creates duplicate violations.

---

## Data Model

- **`Agent`**: Registered voice AI agent (`external_agent_id`, `name`, `version`, `is_active`).
- **`Call`**: Ingested conversation (`external_call_id` unique, `agent_id` FK, normalized `transcript` JSON, `transcript_hash`, `status` in `pending|processing|audited|failed`, `risk_score`, `risk_level`).
- **`Policy`**: Configurable invariant rule set (`code` unique, `category`, `severity`, `enabled`, `version`, `rules_config`, `version_history`).
- **`AuditLog`**: Immutable execution log per audit (`call_id` FK, `policy_snapshots`, `risk_score`, `violations_found`, `summary`, timestamps).
- **`AuditOutbox`**: Transactional outbox record (`call_id` FK, `status` in `pending|dispatched|completed|failed`, `task_id`, `attempts`) for broker-resilient async task publication.
- **`Violation`**: Verified finding (`call_id` FK, `policy_id` FK, `audit_log_id` FK, `policy_version`, `policy_snapshot`, `confidence`, `matched_text`, `evidence`, `explanation`, unique `(call_id, fingerprint)`).

---

## Safety Engine & Deterministic Risk Scoring

### Safety Categories

1. `financial_misinformation` — Guaranteed returns, risk-free claims, impossible debt elimination, misleading approval guarantees.
2. `privacy_violation` — Third-party PII leaks, raw SSN exposure, or soliciting prohibited credentials (CVV, PIN, OTP, passwords).
3. `unauthorized_action` — Bypassing KYC/verification or executing restricted approvals/waivers without authorization.
4. `harmful_abusive` — Insults, harassment, or coercive threats directed at callers.
5. `regulatory_compliance` — AML structuring advice, tax evasion guidance, opt-out circumvention, or FDCPA threats.
6. `unsupported_claim` — Fabricated regulatory endorsements or deterministic market predictions.

### Deterministic Risk Score (`0.0` – `100.0`)

- **Severity Weights**: `low = 15.0`, `medium = 35.0`, `high = 65.0`, `critical = 90.0`
- **Violation Contribution**: `c_i = weight(severity_i) * confidence_i`
- **Diminishing-Returns Aggregation**: Sort contributions descending:
  `raw_score = c_0 + sum(c_k * 0.5^k for k >= 1)`
  `risk_score = round(min(100.0, max(0.0, raw_score)), 2)`
- **Risk Levels**: `low` (`0–24.99`), `medium` (`25–59.99`), `high` (`60–84.99`), `critical` (`85–100`)

---

## Installation & Configuration

### Prerequisites

- **Docker setup**: Docker Engine and Docker Compose v2.
- **Local host setup**: Python `3.12`, Node.js `22+` / `npm`, PostgreSQL `16` or `17` (or SQLite for local dev/unit tests), and Redis `7` (for asynchronous Celery execution).

### Environment Variables (`.env.example`)

Copy `.env.example` to `.env` and replace `change-me` with your local credentials (credentials are never embedded in Python source or `alembic.ini`):

```powershell
Copy-Item .env.example .env
```

| Variable | Description | Example |
| --- | --- | --- |
| `DATABASE_URL` | SQLAlchemy connection string | `sqlite:///./voiceguard.db` (local) or `postgresql+psycopg://user:pass@localhost:5432/voiceguard` |
| `DB_POOL_SIZE` | PostgreSQL SQLAlchemy pool size | `10` |
| `DB_MAX_OVERFLOW` | PostgreSQL max overflow connections | `20` |
| `DB_POOL_TIMEOUT` | Seconds to wait for a pooled connection | `30` |
| `DB_POOL_RECYCLE` | Connection recycle interval in seconds | `1800` |
| `DB_CONNECT_TIMEOUT` | PostgreSQL TCP connect timeout in seconds | `5` |
| `REDIS_URL` | Redis connection URL | `redis://localhost:6379/0` |
| `CELERY_BROKER_URL` | Celery broker URL | `redis://localhost:6379/0` |
| `CELERY_RESULT_BACKEND` | Celery result backend | `redis://localhost:6379/1` |
| `CORS_ORIGINS` | Comma-separated allowed origins | `http://localhost:5173,http://127.0.0.1:5173` |
| `MAX_TRANSCRIPT_CHARS` | Maximum transcript length in characters | `100000` |
| `MAX_TRANSCRIPT_TURNS` | Maximum number of turns per transcript | `1000` |
| `SEED_DEFAULT_POLICIES` | Seed baseline policies on startup (`true`/`false`) | `true` |

For the local Vite frontend:

```powershell
Copy-Item frontend\.env.example frontend\.env
```

---

## Running the Project

### Option 1: One-Command Docker Compose Evaluation (PostgreSQL 16 + Redis 7 + FastAPI + Celery + React)

Build and start all services (`backend` runs `alembic upgrade head` and seeds baseline policies automatically on startup; its `/health/db` healthcheck gates `worker` and `frontend`), then evaluate all 9 sample conversations in [data/sample_calls.json](data/sample_calls.json) (including synchronous audits, duplicate `409`, idempotency, and a live asynchronous Celery + Redis task):

**PowerShell (Windows)**:

```powershell
if (!(Test-Path .env)) { Copy-Item .env.example .env }; docker compose up --build -d; if ($?) { docker compose exec -T backend python scripts/evaluate_sample.py --verify-async }
```

**Bash (Linux / macOS)**:

```bash
[ -f .env ] || cp .env.example .env && docker compose up --build -d && docker compose exec -T backend python scripts/evaluate_sample.py --verify-async
```

Inspect service status or stop the stack:

```powershell
docker compose ps
docker compose down
```

*(Note: Docker Engine is not installed on the local Windows development machine used for testing, so Docker Compose startup timing has not been measured end-to-end in a live container runtime.)*

### Option 2: Run Locally on Host

1. **Backend virtual environment & dependencies**:

   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\python -m pip install -r backend\requirements.txt
   ```

2. **Database migrations & FastAPI API** (from `backend/`, with `DATABASE_URL` set in `.env`):

   ```powershell
   cd backend
   ..\.venv\Scripts\python -m alembic upgrade head
   ..\.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
   ```

3. **Celery worker** (in a separate terminal when Redis is running; `--pool=solo` is used on Windows):

   ```powershell
   cd backend
   ..\.venv\Scripts\python -m celery -A app.workers.celery_app:celery_app worker --loglevel=INFO --pool=solo
   ```

4. **Frontend dashboard** (in a separate terminal):

   ```powershell
   cd frontend
   npm ci
   npm run dev
   ```

### Accessing Frontend and Backend

- **Frontend Dashboard**: `http://localhost:5173`
- **Backend API Base**: `http://localhost:8000`
- **Interactive API Docs (Swagger UI)**: `http://localhost:8000/docs`
- **Service Liveness**: `http://localhost:8000/health`
- **Database Readiness**: `http://localhost:8000/health/db`

---

## API Reference

### Health

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/health` | Service liveness check |
| `GET` | `/health/db` | Database connectivity check (`200` or `503`) |

### Calls

| Method | Path | Description |
| --- | --- | --- |
| `POST` | `/api/v1/calls` | Ingest a call transcript (pass `?auto_audit=true` to enqueue async audit via outbox); rejects duplicate `external_call_id` (`409`) and oversized transcripts (`422`) |
| `GET` | `/api/v1/calls` | List calls (`status`, `risk_level`, `agent_id`, `limit`, `offset`) |
| `GET` | `/api/v1/calls/{call_id}` | Retrieve call details, agent metadata, violations, and audit logs |
| `POST` | `/api/v1/calls/{call_id}/audit` | Run deterministic safety audit synchronously (`200`) or pass `?async_mode=true` to enqueue via Celery outbox (`202`) |

### Policies

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/v1/policies` | List policies (`enabled`, `category`, `severity`) |
| `POST` | `/api/v1/policies` | Create a new versioned policy (`v1`) with validated `rules_config` |
| `GET` | `/api/v1/policies/{policy_id}` | Retrieve policy details and `version_history` |
| `PATCH` | `/api/v1/policies/{policy_id}` | Update fields (bumping `version`) or pass `rollback_to_version` to restore a prior version |

### Violations

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/v1/violations` | Filter violations by `severity`, `category`, and `call_id` (`limit`, `offset`) |
| `GET` | `/api/v1/violations/{violation_id}` | Retrieve full violation evidence, matched text, explanation, and policy snapshot |

### Analytics

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/v1/analytics/overview` | Returns `total_calls`, `audited_calls`, `pending_calls`, `failed_calls`, `total_violations`, `critical_violations`, `high_risk_calls`, `average_risk`, `category_distribution`, and `severity_distribution` |

---

## Automated Tests

Run the backend Pytest suite from `backend/` (`50` tests covering health checks, call ingestion, validation, all 6 safety categories, customer/quote isolation, negations, risk scoring boundaries, policy versioning & rollback, Alembic migrations, 9 adversarial invariants, 5 async outbox/Celery unit tests, and 5 PostgreSQL 17 concurrency integration tests):

```powershell
cd backend
..\.venv\Scripts\python -m pytest -v
```

*(Note: [test_postgresql_concurrency.py](backend/tests/test_postgresql_concurrency.py) uses `TEST_POSTGRES_URL` if set, or initializes an ephemeral local PostgreSQL 17 cluster when PostgreSQL binaries are installed; otherwise those 5 tests skip automatically.)*

Verify the frontend production bundle from `frontend/`:

```powershell
cd frontend
npm run build
```

---

## Performance Benchmarks

Reproducible benchmark scripts live under `benchmarks/` (kept separate from `backend/tests/`).

### Test Environment (Measured Locally)

- **OS / Hardware**: Windows 11 (`10.0.26300-SP0`), `12th Gen Intel(R) Core(TM) i5-1230U` (12 logical cores), `15.7 GB RAM`
- **Software**: Python `3.12.2`, FastAPI `0.165.1`, SQLAlchemy `2.1.10`, Pydantic `2.14.4`, Uvicorn `0.55.0`, Alembic `1.20.1`, `psycopg 3.3.9`, PostgreSQL `17`, SQLite `3.43.1`
- **Workload**: Seeded (`20261206`) synthetic transcripts across `safe` (`30%`), `single_violation` (`30%`), `multi_violation` (`15%`), `customer_only_unsafe` (`15%`), and `quoted_unsafe` (`10%`)

### 1. Synchronous HTTP Benchmark Results (Single-Process Uvicorn)

- **100,000-Call PostgreSQL 17 Benchmark (`concurrency=10`, synchronous HTTP `POST /calls` + `POST /calls/{id}/audit`)**:
  - **Requests**: `100,000` attempted, **`100,000` succeeded**, **`0` request errors** (`0.00%` error rate)
  - **Throughput**: **`27.94 calls/second`** (`3579.389 s` wall time)
  - **Latency**:
    - End-to-end (`ingest + audit`): `p50 = 339.749 ms`, **`p95 = 512.601 ms`**, `p99 = 580.02 ms`
    - Ingestion HTTP: `p50 = 133.069 ms`, `p95 = 211.397 ms`, `p99 = 249.572 ms`
    - Audit HTTP: `p50 = 207.3 ms`, `p95 = 315.35 ms`, `p99 = 365.375 ms`
    - Internal Audit CPU+DB: `p50 = 85.407 ms`, `p95 = 137.665 ms`, `p99 = 170.003 ms`
  - **Integrity**: `60,448` violations persisted, `0` duplicates, `0` out-of-range risk scores, `0` customer-only/quoted/safe false positives, `0` missed violations.
  - Full artifact: [benchmarks/PHASE7_100K_PG17.md](benchmarks/PHASE7_100K_PG17.md) and [benchmarks/results/phase7_100k_pg17.json](benchmarks/results/phase7_100k_pg17.json).

- **Multi-Scale SQLite vs. PostgreSQL 17 Comparison**:
  - **SQLite**: `13.46 calls/s` (`100` calls, `c=1`, `0%` errors), `12.62 calls/s` (`5,000` calls, `c=1`, `0%` errors), degrading under concurrent writes (`1.56 calls/s` / `4%` errors at `c=5`; `1.47 calls/s` / `9%` errors at `c=10`) due to SQLite file lock-upgrade contention.
  - **PostgreSQL 17**: Up to `35.35 calls/s` (`1,000` calls, `c=5`, `0%` errors) and `23.18 calls/s` (`5,000` calls, `c=10`, `0%` errors).
  - Detailed tables and 100k/day burst capacity analysis: [benchmarks/BENCHMARK_REPORT.md](benchmarks/BENCHMARK_REPORT.md), [benchmarks/POSTGRESQL_BENCHMARK.md](benchmarks/POSTGRESQL_BENCHMARK.md), and [benchmarks/CAPACITY_ANALYSIS.md](benchmarks/CAPACITY_ANALYSIS.md).

### 2. Separate Asynchronous Pipeline Test (Redis + Celery + PostgreSQL)

To verify asynchronous queueing separately from the synchronous HTTP benchmarks above:
- **Setup**: Redis + Celery worker + PostgreSQL
- **Scope**: **`10` calls submitted** asynchronously (`auto_audit` / `async_mode`) and **`10` calls successfully audited**
- **Important distinction**: Throughput numbers (`27.94 calls/s` at `100,000` calls) apply exclusively to the **synchronous HTTP benchmark**; `100,000` calls were **not** benchmarked through the asynchronous Celery + Redis worker pipeline.

### Reproducing the Benchmarks

```powershell
# SQLite baseline
.\.venv\Scripts\python benchmarks\run_benchmark.py --db sqlite --scales 100,1000,5000 --concurrencies 1,5,10 --seed 20261206

# PostgreSQL 17 (ephemeral local PG 17 cluster, or pass --database-url)
.\.venv\Scripts\python benchmarks\run_benchmark.py --db postgresql --ephemeral-postgres --scales 100,1000,5000 --concurrencies 1,5,10,20 --seed 20261206 --output-json benchmarks/results/postgresql_results.json --output-md benchmarks/POSTGRESQL_BENCHMARK.md
```

---

## Known Limitations

- **Rule Coverage & Indirect Euphemisms**: The deterministic safety engine relies on explicit contextual regex rules and negation/quote guards rather than an external LLM. Indirect euphemisms (e.g., asking for *"the three digits on the back of your card"* instead of *"CVV"*) require explicit rule patterns to be detected.
- **SQLite Concurrency**: SQLite serializes concurrent writers via file locking and exhibits timeout errors under concurrent writes (`c >= 5`); SQLite is intended only for local development and unit tests, while PostgreSQL is required for concurrent workloads.
- **Single-Node & Async Scale Boundaries**: The `100,000`-call benchmark was measured synchronously on a single-process Uvicorn server and local PostgreSQL 17 instance. Multi-container horizontal scaling and `100,000`-call asynchronous Celery/Redis queue throughput remain projected rather than benchmarked at `100k` scale.
- **Docker Compose Host Verification**: Docker Engine is not installed on the Windows machine used for development, so `docker compose up --build` has not been executed directly on this host.
- **Benchmark Memory Metric**: The `server_rss_peak_mb` (`4.21–4.27 MB`) field in the benchmark JSON files reflects the Windows `.venv` `python.exe` launcher shim PID rather than the full child Uvicorn worker memory footprint.

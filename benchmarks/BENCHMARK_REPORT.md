# VoiceGuard AI — Phase 5 Performance Benchmark Report

## 1. Test Environment

- **Timestamp (UTC)**: `2026-12-05T19:11:35.195518+00:00`
- **OS**: `Windows-11-10.0.26300-SP0`
- **CPU**: `12th Gen Intel(R) Core(TM) i5-1230U` (`12` logical cores)
- **Total RAM**: `15.7 GB`
- **Python**: `3.12.2`
- **Dependencies**: FastAPI `0.165.1`, SQLAlchemy `2.1.10`, Pydantic `2.14.4`, Uvicorn `0.55.0`, Alembic `1.20.1`, SQLite `3.43.1`
- **Database**: `sqlite` (`sqlite:///<local-benchmark-db>`)
- **Redis reachable**: `False` | **Celery worker active**: `False`
- **Execution mode**: `live_uvicorn_http_synchronous_audit` (real HTTP requests via Uvicorn)
- **Random seed**: `20261206`

> **Scope Note**: Results below were measured on local SQLite over loopback HTTP. They do **not** represent production PostgreSQL, Docker Compose, or multi-worker Celery throughput.

## 2. Scenario Results

| Scale | Concurrency | Succeeded | Error Rate | Wall Time (s) | Calls/sec | Ingest p50/p95/p99 (ms) | Audit p50/p95/p99 (ms) | E2E p50/p95/p99 (ms) | Violations |
| ---: | ---: | ---: | ---: | ---: | ---: | --- | --- | --- | ---: |
| 100 | 1 | 100 | 0.00% | 7.43 | 13.46 | 27.621 / 41.138 / 84.153 | 37.819 / 49.621 / 69.082 | 65.117 / 86.627 / 153.235 | 66 |
| 100 | 5 | 96 | 4.00% | 61.353 | 1.56 | 30.199 / 35.834 / 246.106 | 41.575 / 57.521 / 127.425 | 72.037 / 101.412 / 409.204 | 71 |
| 100 | 10 | 91 | 9.00% | 62.032 | 1.47 | 30.722 / 39.558 / 461.977 | 42.391 / 52.915 / 110.201 | 72.932 / 92.668 / 582.333 | 61 |
| 1000 | 1 | 1000 | 0.00% | 78.479 | 12.74 | 32.053 / 41.264 / 78.079 | 42.516 / 61.442 / 110.381 | 75.304 / 101.875 / 188.389 | 590 |
| 5000 | 1 | 5000 | 0.00% | 396.215 | 12.62 | 32.398 / 41.219 / 94.02 | 43.541 / 61.482 / 134.434 | 76.49 / 101.955 / 248.873 | 2965 |

## 3. Correctness & Database Integrity Verification

| Scale | Concurrency | DB Calls | DB Violations | DB AuditLogs | Duplicates | Out-of-Range Risk | Customer-Only FP | Quoted FP | Safe FP |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 100 | 1 | 100 | 66 | 100 | 0 | 0 | 0 | 0 | 0 |
| 100 | 5 | 100 | 71 | 96 | 0 | 0 | 0 | 0 | 0 |
| 100 | 10 | 100 | 61 | 91 | 0 | 0 | 0 | 0 | 0 |
| 1000 | 1 | 1000 | 590 | 1000 | 0 | 0 | 0 | 0 | 0 |
| 5000 | 1 | 5000 | 2965 | 5000 | 0 | 0 | 0 | 0 | 0 |

## 4. Limitations & Observed Bottlenecks

- **SQLite Write Serialization**: SQLite allows only one writer at a time (`DELETE` journal mode by default). Higher concurrency (`5`, `10`) serializes transactions behind SQLite file locks (`PRAGMA busy_timeout=30000`), limiting scaling compared to PostgreSQL MVCC.
- **Synchronous HTTP Audit Execution**: Each call performed two synchronous HTTP round-trips (`POST /calls` + `POST /calls/{id}/audit`) over loopback without Celery queue offloading.
- **Single-Process Uvicorn**: Benchmark ran against a single Uvicorn worker process on local Windows loopback.
- **PostgreSQL & Redis/Celery Unverified**: Production PostgreSQL connection pooling, row-level locking, and Celery worker throughput remain unverified in this local environment.

## 5. Reproducing the Benchmark

```powershell
.\.venv\Scripts\python benchmarks\run_benchmark.py --scales 100,1000,5000 --concurrencies 1,5,10 --seed 20261206
```

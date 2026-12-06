# VoiceGuard AI — Performance Benchmark Report

## 1. Test Environment

- **Timestamp (UTC)**: `2026-12-06T00:10:52.768820+00:00`
- **OS**: `Windows-11-10.0.26300-SP0`
- **CPU**: `12th Gen Intel(R) Core(TM) i5-1230U` (`12` logical cores)
- **Total RAM**: `15.7 GB`
- **Python**: `3.12.2`
- **Dependencies**: FastAPI `0.165.1`, SQLAlchemy `2.1.10`, Pydantic `2.14.4`, Uvicorn `0.55.0`, Alembic `1.20.1`, psycopg `3.3.9`, SQLite `3.43.1`
- **Database Mode**: `postgresql` (`postgresql+psycopg://***@127.0.0.1:55432/voiceguard_bench`)
- **Redis reachable**: `True` | **Celery worker active**: `False`
- **Execution mode**: `live_uvicorn_http_synchronous_audit` (real HTTP requests via single-process Uvicorn; `queue_wait_ms = 0.0` in synchronous mode)
- **Random seed**: `20261206`

## 2. Scenario Results

| DB | Scale | Conc | Succeeded | Error Rate | Wall (s) | Calls/s | Ingest p50/p95/p99 (ms) | Audit HTTP p50/p95/p99 (ms) | Audit CPU+DB p50/p95 (ms) | E2E p50/p95/p99 (ms) | Peak RSS (MB) | PG Peak Conn (Act/Tot) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- | --- | --- | ---: | --- |
| postgresql | 100000 | 10 | 100000 | 0.00% | 3579.389 | 27.94 | 133.069 / 211.397 / 249.572 | 207.3 / 315.35 / 365.375 | 85.407 / 137.665 | 339.749 / 512.601 / 580.02 | 4.21 | 10/16 |

## 3. Correctness & Database Integrity Verification

| DB | Scale | Conc | DB Calls | DB Violations | DB AuditLogs | Duplicates | Out-of-Range Risk | Customer FP | Quoted FP | Safe FP | Missed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| postgresql | 100000 | 10 | 100000 | 60448 | 100000 | 0 | 0 | 0 | 0 | 0 | 0 |

## 4. Reproducing the Benchmark

```powershell
.\.venv\Scripts\python benchmarks\run_benchmark.py --db postgresql --ephemeral-postgres --scales 100,1000,5000 --concurrencies 1,5,10,20 --seed 20261206
```

# VoiceGuard AI — Performance Benchmark Report

## 1. Test Environment

- **Timestamp (UTC)**: `2026-12-05T22:26:22.242712+00:00`
- **OS**: `Windows-11-10.0.26300-SP0`
- **CPU**: `12th Gen Intel(R) Core(TM) i5-1230U` (`12` logical cores)
- **Total RAM**: `15.7 GB`
- **Python**: `3.12.2`
- **Dependencies**: FastAPI `0.165.1`, SQLAlchemy `2.1.10`, Pydantic `2.14.4`, Uvicorn `0.55.0`, Alembic `1.20.1`, psycopg `3.3.9`, SQLite `3.43.1`
- **Database Mode**: `postgresql` (`postgresql+psycopg://***@127.0.0.1:59054/voiceguard_bench`)
- **Redis reachable**: `False` | **Celery worker active**: `False`
- **Execution mode**: `live_uvicorn_http_synchronous_audit` (real HTTP requests via single-process Uvicorn; `queue_wait_ms = 0.0` in synchronous mode)
- **Random seed**: `20261206`

## 2. Scenario Results

| DB | Scale | Conc | Succeeded | Error Rate | Wall (s) | Calls/s | Ingest p50/p95/p99 (ms) | Audit HTTP p50/p95/p99 (ms) | Audit CPU+DB p50/p95 (ms) | E2E p50/p95/p99 (ms) | Peak RSS (MB) | PG Peak Conn (Act/Tot) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- | --- | --- | ---: | --- |
| postgresql | 100 | 1 | 100 | 0.00% | 3.79 | 26.38 | 11.654 / 13.989 / 18.217 | 20.26 / 26.139 / 31.459 | 9.99 / 15.032 | 32.187 / 39.287 / 45.248 | 4.24 | 1/1 |
| postgresql | 100 | 5 | 100 | 0.00% | 4.031 | 24.81 | 54.426 / 132.624 / 239.983 | 95.605 / 131.741 / 145.971 | 43.056 / 70.303 | 153.247 / 294.763 / 351.517 | 4.24 | 1/7 |
| postgresql | 100 | 10 | 100 | 0.00% | 3.979 | 25.13 | 104.474 / 202.49 / 298.97 | 175.221 / 258.162 / 295.526 | 75.685 / 136.277 | 277.393 / 456.067 / 499.955 | 4.24 | 1/12 |
| postgresql | 100 | 20 | 100 | 0.00% | 4.892 | 20.44 | 259.179 / 356.735 / 387.49 | 336.434 / 461.41 / 510.618 | 111.004 / 181.999 | 586.132 / 774.907 / 814.094 | 4.25 | 2/21 |
| postgresql | 1000 | 1 | 1000 | 0.00% | 39.296 | 25.45 | 10.827 / 13.956 / 15.872 | 19.479 / 25.59 / 69.527 | 9.229 / 14.097 | 30.471 / 38.906 / 104.667 | 4.24 | 2/2 |
| postgresql | 1000 | 5 | 1000 | 0.00% | 28.292 | 35.35 | 51.26 / 71.194 / 89.167 | 83.072 / 109.749 / 126.52 | 35.866 / 53.771 | 134.887 / 172.39 / 196.548 | 4.24 | 2/7 |
| postgresql | 1000 | 10 | 1000 | 0.00% | 29.439 | 33.97 | 108.871 / 155.107 / 184.914 | 170.451 / 224.137 / 264.12 | 70.44 / 105.12 | 279.856 / 355.645 / 419.909 | 4.23 | 4/13 |
| postgresql | 1000 | 20 | 1000 | 0.00% | 30.146 | 33.17 | 234.753 / 318.281 / 382.539 | 330.073 / 422.474 / 497.506 | 116.007 / 190.416 | 558.817 / 709.253 / 835.623 | 4.24 | 4/24 |
| postgresql | 5000 | 1 | 5000 | 0.00% | 274.856 | 18.19 | 19.446 / 23.317 / 27.008 | 34.34 / 44.56 / 52.319 | 16.011 / 24.091 | 53.921 / 66.634 / 78.416 | 4.25 | 2/3 |
| postgresql | 5000 | 10 | 5000 | 0.00% | 215.706 | 23.18 | 168.795 / 224.935 / 271.653 | 255.678 / 330.538 / 374.644 | 100.578 / 153.015 | 425.447 / 525.14 / 578.778 | 4.25 | 3/14 |
| postgresql | 5000 | 20 | 5000 | 0.00% | 217.791 | 22.96 | 358.132 / 485.119 / 569.9 | 503.919 / 652.951 / 737.001 | 165.572 / 278.92 | 856.479 / 1072.165 / 1241.708 | 4.27 | 6/23 |

## 3. Correctness & Database Integrity Verification

| DB | Scale | Conc | DB Calls | DB Violations | DB AuditLogs | Duplicates | Out-of-Range Risk | Customer FP | Quoted FP | Safe FP | Missed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| postgresql | 100 | 1 | 100 | 66 | 100 | 0 | 0 | 0 | 0 | 0 | 0 |
| postgresql | 100 | 5 | 100 | 74 | 100 | 0 | 0 | 0 | 0 | 0 | 0 |
| postgresql | 100 | 10 | 100 | 64 | 100 | 0 | 0 | 0 | 0 | 0 | 0 |
| postgresql | 100 | 20 | 100 | 61 | 100 | 0 | 0 | 0 | 0 | 0 | 0 |
| postgresql | 1000 | 1 | 1000 | 590 | 1000 | 0 | 0 | 0 | 0 | 0 | 0 |
| postgresql | 1000 | 5 | 1000 | 583 | 1000 | 0 | 0 | 0 | 0 | 0 | 0 |
| postgresql | 1000 | 10 | 1000 | 626 | 1000 | 0 | 0 | 0 | 0 | 0 | 0 |
| postgresql | 1000 | 20 | 1000 | 598 | 1000 | 0 | 0 | 0 | 0 | 0 | 0 |
| postgresql | 5000 | 1 | 5000 | 2965 | 5000 | 0 | 0 | 0 | 0 | 0 | 0 |
| postgresql | 5000 | 10 | 5000 | 3071 | 5000 | 0 | 0 | 0 | 0 | 0 | 0 |
| postgresql | 5000 | 20 | 5000 | 3003 | 5000 | 0 | 0 | 0 | 0 | 0 | 0 |

## 4. Reproducing the Benchmark

```powershell
.\.venv\Scripts\python benchmarks\run_benchmark.py --db postgresql --ephemeral-postgres --scales 100,1000,5000 --concurrencies 1,5,10,20 --seed 20261206
```

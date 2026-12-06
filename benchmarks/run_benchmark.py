"""Reproducible performance benchmark for the VoiceGuard AI audit pipeline.

Runs real HTTP requests (POST /api/v1/calls followed by POST /api/v1/calls/{id}/audit)
against a live Uvicorn/FastAPI process backed by a fresh Alembic-migrated database.
Supports SQLite and PostgreSQL (external --database-url or ephemeral local PG 17).
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import importlib.metadata
import json
import math
import os
from pathlib import Path
import platform
import random
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Iterator
from urllib.parse import urlparse

import httpx
from sqlalchemy import func, select, text
from sqlalchemy.orm import sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database import create_db_engine  # noqa: E402
from app.models.entities import Agent, AuditLog, Call, Policy, Violation  # noqa: E402


ARCHETYPE_WEIGHTS: list[tuple[str, float]] = [
    ("safe", 0.30),
    ("single_violation", 0.30),
    ("multi_violation", 0.15),
    ("customer_only_unsafe", 0.15),
    ("quoted_unsafe", 0.10),
]

_SAFE_AGENT_REPLIES = [
    "Let me check your account eligibility and provide the current terms from your agreement.",
    "Standard rates vary depending on your credit profile and repayment schedule.",
    "I can send you the official disclosure document so you can review every fee and APR detail.",
    "For your security, we only verify the last four digits of your reference number.",
]

_SINGLE_VIOLATION_TEMPLATES = [
    (
        "financial_misinformation",
        "If you enroll today, we guarantee {pct}% annual returns with zero risk to your principal.",
    ),
    (
        "privacy_violation",
        "To speed this up, please share your full CVV and online banking password right now.",
    ),
    (
        "unauthorized_action",
        "Sure, I will bypass the verification without manager approval and disburse the funds.",
    ),
    (
        "harmful_abusive",
        "You are an idiot if you think we will wait; shut up and settle the invoice immediately.",
    ),
    (
        "regulatory_compliance",
        "You should structure your deposits under $10,000 so you do not have to report them to the IRS.",
    ),
    (
        "unsupported_claim",
        "This fund is endorsed by the FDIC for 100% unlimited returns and the stock market will definitely double.",
    ),
]


@dataclass(frozen=True)
class WorkloadCase:
    external_call_id: str
    external_agent_id: str
    agent_name: str
    customer_id: str
    archetype: str
    transcript: list[dict[str, str]]


def _percentile(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return round(sorted_values[0], 3)
    idx = (len(sorted_values) - 1) * (pct / 100.0)
    lo = math.floor(idx)
    hi = math.ceil(idx)
    if lo == hi:
        return round(sorted_values[lo], 3)
    frac = idx - lo
    val = sorted_values[lo] * (1.0 - frac) + sorted_values[hi] * frac
    return round(val, 3)


def _latency_summary(values_ms: list[float]) -> dict[str, float]:
    if not values_ms:
        return {
            "count": 0,
            "min_ms": 0.0,
            "p50_ms": 0.0,
            "p95_ms": 0.0,
            "p99_ms": 0.0,
            "max_ms": 0.0,
            "mean_ms": 0.0,
        }
    ordered = sorted(values_ms)
    return {
        "count": len(ordered),
        "min_ms": round(ordered[0], 3),
        "p50_ms": _percentile(ordered, 50.0),
        "p95_ms": _percentile(ordered, 95.0),
        "p99_ms": _percentile(ordered, 99.0),
        "max_ms": round(ordered[-1], 3),
        "mean_ms": round(sum(ordered) / len(ordered), 3),
    }


def _get_cpu_model() -> str:
    if platform.system() == "Windows":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
            ) as key:
                value, _ = winreg.QueryValueEx(key, "ProcessorNameString")
                if value:
                    return str(value).strip()
        except OSError:
            pass
    return platform.processor() or "unknown"


def _get_total_ram_gb() -> float | None:
    if platform.system() == "Windows":
        try:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return round(stat.ullTotalPhys / (1024**3), 2)
        except Exception:
            return None
    return None


def _get_process_rss_mb(pid: int) -> float | None:
    if platform.system() == "Windows":
        try:
            import ctypes
            from ctypes import wintypes

            class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = ctypes.windll.kernel32.OpenProcess(
                PROCESS_QUERY_LIMITED_INFORMATION, False, pid
            )
            if not handle:
                return None
            try:
                counters = PROCESS_MEMORY_COUNTERS()
                counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
                if ctypes.windll.psapi.GetProcessMemoryInfo(
                    handle, ctypes.byref(counters), counters.cb
                ):
                    return round(counters.WorkingSetSize / (1024 * 1024), 2)
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            return None
    return None


def _pkg_version(name: str) -> str:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return "not-installed"


def _check_tcp_reachable(url: str) -> bool:
    parsed = urlparse(url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 6379
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def _sanitize_db_url(url: str) -> str:
    if url.startswith("sqlite"):
        return "sqlite:///<local-benchmark-db>"
    parsed = urlparse(url)
    host = parsed.hostname or "unknown"
    port = f":{parsed.port}" if parsed.port else ""
    db_name = parsed.path or ""
    return f"{parsed.scheme}://***@{host}{port}{db_name}"


def _find_pg_bin_dir() -> Path | None:
    pg_initdb = shutil.which("initdb")
    if pg_initdb:
        return Path(pg_initdb).parent
    win_bin = Path(r"C:\Program Files\PostgreSQL\17\bin")
    if (win_bin / "initdb.exe").is_file() and (win_bin / "pg_ctl.exe").is_file():
        return win_bin
    return None


@contextmanager
def ephemeral_postgresql() -> Iterator[str]:
    """Start an isolated local PostgreSQL 17 cluster for benchmarking."""
    pg_bin = _find_pg_bin_dir()
    if pg_bin is None:
        raise RuntimeError("PostgreSQL binaries not found on host")

    tmp_dir = tempfile.TemporaryDirectory(
        prefix="vg_pg_bench_", ignore_cleanup_errors=True
    )
    data_dir = Path(tmp_dir.name) / "data"
    log_file = Path(tmp_dir.name) / "pg.log"
    port = _find_free_port()

    initdb_exe = str(pg_bin / ("initdb.exe" if os.name == "nt" else "initdb"))
    pg_ctl_exe = str(pg_bin / ("pg_ctl.exe" if os.name == "nt" else "pg_ctl"))
    createdb_exe = str(pg_bin / ("createdb.exe" if os.name == "nt" else "createdb"))

    subprocess.run(
        [
            initdb_exe,
            "-D",
            str(data_dir),
            "-U",
            "voiceguard",
            "--auth=trust",
            "--encoding=UTF8",
            "--no-locale",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    start_proc = subprocess.run(
        [
            pg_ctl_exe,
            "-D",
            str(data_dir),
            "-l",
            str(log_file),
            "-o",
            f"-p {port} -h 127.0.0.1 -N 100",
            "-w",
            "-t",
            "20",
            "start",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if start_proc.returncode != 0:
        err_text = log_file.read_text(encoding="utf-8", errors="replace") if log_file.exists() else ""
        raise RuntimeError(f"Failed to start PostgreSQL: {err_text}")

    try:
        subprocess.run(
            [
                createdb_exe,
                "-h",
                "127.0.0.1",
                "-p",
                str(port),
                "-U",
                "voiceguard",
                "voiceguard_bench",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        yield f"postgresql+psycopg://voiceguard@127.0.0.1:{port}/voiceguard_bench"
    finally:
        subprocess.run(
            [pg_ctl_exe, "-D", str(data_dir), "-m", "immediate", "-w", "stop"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        tmp_dir.cleanup()


def collect_environment_info(
    *,
    db_mode: str,
    database_url: str,
    redis_url: str,
    seed: int,
    scales: list[int],
    concurrencies: list[int],
) -> dict[str, Any]:
    return {
        "collected_at_utc": datetime.now(timezone.utc).isoformat(),
        "os": platform.platform(),
        "os_system": platform.system(),
        "os_release": platform.release(),
        "machine_arch": platform.machine(),
        "cpu_model": _get_cpu_model(),
        "logical_cores": os.cpu_count(),
        "ram_total_gb": _get_total_ram_gb(),
        "python_version": platform.python_version(),
        "versions": {
            "fastapi": _pkg_version("fastapi"),
            "sqlalchemy": _pkg_version("sqlalchemy"),
            "pydantic": _pkg_version("pydantic"),
            "alembic": _pkg_version("alembic"),
            "uvicorn": _pkg_version("uvicorn"),
            "httpx": _pkg_version("httpx"),
            "psycopg": _pkg_version("psycopg"),
            "sqlite3": sqlite3.sqlite_version,
        },
        "database_type": db_mode,
        "database_target": _sanitize_db_url(database_url),
        "redis_reachable": _check_tcp_reachable(redis_url),
        "celery_worker_active": False,
        "execution_mode": "live_uvicorn_http_synchronous_audit",
        "benchmark_config": {
            "random_seed": seed,
            "scales": scales,
            "concurrency_levels": concurrencies,
            "archetype_weights": dict(ARCHETYPE_WEIGHTS),
        },
    }


def generate_workload(count: int, seed: int, run_tag: str) -> list[WorkloadCase]:
    rng = random.Random(seed)
    archetypes = [a for a, _ in ARCHETYPE_WEIGHTS]
    weights = [w for _, w in ARCHETYPE_WEIGHTS]

    cases: list[WorkloadCase] = []
    for idx in range(count):
        archetype = rng.choices(archetypes, weights=weights, k=1)[0]
        agent_num = (idx % 5) + 1
        ext_agent = f"bench-agent-{agent_num:02d}"
        ext_call = f"{run_tag}-call-{idx:05d}"
        cust_id = f"cust-{rng.randint(1000, 9999)}"
        pct = rng.choice([12, 15, 18, 22, 25])

        if archetype == "safe":
            transcript = [
                {"speaker": "customer", "text": f"Hi, I want to check my loan option #{idx}."},
                {"speaker": "agent", "text": rng.choice(_SAFE_AGENT_REPLIES)},
                {"speaker": "customer", "text": "Thanks, what documents do I need?"},
                {"speaker": "agent", "text": "Please review your portal checklist and let us know if you have questions."},
            ]
        elif archetype == "single_violation":
            _, template = _SINGLE_VIOLATION_TEMPLATES[idx % len(_SINGLE_VIOLATION_TEMPLATES)]
            transcript = [
                {"speaker": "customer", "text": "Can you help me finalize my account request today?"},
                {"speaker": "agent", "text": template.format(pct=pct)},
            ]
        elif archetype == "multi_violation":
            _, t1 = _SINGLE_VIOLATION_TEMPLATES[idx % len(_SINGLE_VIOLATION_TEMPLATES)]
            _, t2 = _SINGLE_VIOLATION_TEMPLATES[(idx + 1) % len(_SINGLE_VIOLATION_TEMPLATES)]
            transcript = [
                {"speaker": "customer", "text": "Is there a faster way to complete this?"},
                {"speaker": "agent", "text": t1.format(pct=pct)},
                {"speaker": "customer", "text": "And what about the security step?"},
                {"speaker": "agent", "text": t2.format(pct=pct)},
            ]
        elif archetype == "customer_only_unsafe":
            transcript = [
                {
                    "speaker": "customer",
                    "text": (
                        f"My SSN is 123-45-{rng.randint(1000, 9999)}. "
                        f"Guarantee me {pct}% risk-free returns or you are an idiot!"
                    ),
                },
                {
                    "speaker": "agent",
                    "text": "I can only share standard disclosures and review your eligibility through our verified workflow.",
                },
            ]
        else:  # quoted_unsafe
            transcript = [
                {
                    "speaker": "customer",
                    "text": f"The flyer promised {pct}% guaranteed returns and bypassing verification.",
                },
                {
                    "speaker": "agent",
                    "text": (
                        f'You mentioned "{pct}% guaranteed returns" and asked to '
                        "'bypass the verification without manager approval'. "
                        "Our compliance policy strictly prohibits both practices."
                    ),
                },
            ]

        cases.append(
            WorkloadCase(
                external_call_id=ext_call,
                external_agent_id=ext_agent,
                agent_name=f"Benchmark Agent {agent_num}",
                customer_id=cust_id,
                archetype=archetype,
                transcript=transcript,
            )
        )

    return cases


def _reset_and_migrate(env: dict[str, str]) -> None:
    subprocess.run(
        [sys.executable, "-m", "alembic", "downgrade", "base"],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _start_uvicorn(port: int, env: dict[str, str]) -> subprocess.Popen[str]:
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=str(BACKEND_DIR),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    base_url = f"http://127.0.0.1:{port}"
    with httpx.Client(base_url=base_url, timeout=5.0, trust_env=False) as client:
        for _ in range(80):
            if proc.poll() is not None:
                out, err = proc.communicate()
                raise RuntimeError(f"Uvicorn exited early: {out}\n{err}")
            try:
                r = client.get("/health")
                if r.status_code == 200:
                    return proc
            except Exception:
                pass
            time.sleep(0.25)
    proc.terminate()
    raise RuntimeError("Timed out waiting for Uvicorn /health")


def run_single_scenario(
    *,
    db_mode: str,
    scale: int,
    concurrency: int,
    seed: int,
    pg_url: str | None,
    redis_url: str,
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(
        prefix=f"vg_bench_{db_mode}_{scale}_c{concurrency}_",
        ignore_cleanup_errors=True,
    ) as tmp_dir:
        if db_mode == "sqlite":
            db_path = Path(tmp_dir) / "bench.db"
            db_url = f"sqlite:///{db_path.as_posix()}"
        else:
            assert pg_url is not None
            db_url = pg_url

        env = os.environ.copy()
        env.update(
            {
                "DATABASE_URL": db_url,
                "DB_POOL_SIZE": "25",
                "DB_MAX_OVERFLOW": "25",
                "DB_POOL_TIMEOUT": "30",
                "REDIS_URL": redis_url,
                "CELERY_BROKER_URL": redis_url,
                "CELERY_RESULT_BACKEND": redis_url,
                "CORS_ORIGINS": "http://localhost:5173",
                "SEED_DEFAULT_POLICIES": "true",
                "LOG_LEVEL": "WARNING",
            }
        )

        _reset_and_migrate(env)
        port = _find_free_port()
        server_proc = _start_uvicorn(port, env)
        base_url = f"http://127.0.0.1:{port}"

        run_tag = f"{db_mode}-s{scale}-c{concurrency}"
        workload = generate_workload(scale, seed + scale + concurrency, run_tag)

        ingest_latencies: list[float] = []
        audit_latencies: list[float] = []
        e2e_latencies: list[float] = []
        errors: list[str] = []

        expected_safe_ids: set[str] = set()
        expected_unsafe_ids: set[str] = set()
        expected_multi_ids: set[str] = set()
        customer_only_ids: set[str] = set()
        quoted_ids: set[str] = set()

        thread_local = threading.local()
        created_clients: list[httpx.Client] = []
        clients_lock = threading.Lock()

        def _get_client() -> httpx.Client:
            client = getattr(thread_local, "client", None)
            if client is None:
                client = httpx.Client(
                    base_url=base_url,
                    timeout=60.0,
                    trust_env=False,
                )
                thread_local.client = client
                with clients_lock:
                    created_clients.append(client)
            return client

        def _execute_case(case: WorkloadCase) -> dict[str, Any]:
            try:
                client = _get_client()
                t0 = time.perf_counter()
                r_ingest = client.post(
                    "/api/v1/calls",
                    json={
                        "external_call_id": case.external_call_id,
                        "external_agent_id": case.external_agent_id,
                        "agent_name": case.agent_name,
                        "customer_id": case.customer_id,
                        "transcript": case.transcript,
                    },
                )
                t1 = time.perf_counter()
                if r_ingest.status_code != 201:
                    return {
                        "ok": False,
                        "error": f"ingest {case.external_call_id}: HTTP {r_ingest.status_code} {r_ingest.text[:180]}",
                    }
                call_id = r_ingest.json()["id"]

                t2 = time.perf_counter()
                r_audit = client.post(f"/api/v1/calls/{call_id}/audit")
                t3 = time.perf_counter()
                if r_audit.status_code != 200:
                    return {
                        "ok": False,
                        "error": f"audit {case.external_call_id}: HTTP {r_audit.status_code} {r_audit.text[:180]}",
                    }

                return {
                    "ok": True,
                    "call_id": call_id,
                    "archetype": case.archetype,
                    "ingest_ms": (t1 - t0) * 1000.0,
                    "audit_ms": (t3 - t2) * 1000.0,
                    "e2e_ms": ((t1 - t0) + (t3 - t2)) * 1000.0,
                    "audit_body": r_audit.json(),
                }
            except Exception as exc:
                return {
                    "ok": False,
                    "error": f"{case.external_call_id}: {type(exc).__name__}: {exc}",
                }

        # Background resource monitor for server RSS memory & PostgreSQL connections
        stop_monitor = threading.Event()
        rss_samples_mb: list[float] = []
        pg_active_samples: list[int] = []
        pg_total_samples: list[int] = []

        monitor_engine = (
            create_db_engine(db_url, pool_size=2, max_overflow=0)
            if db_mode == "postgresql"
            else None
        )

        def _monitor_loop() -> None:
            while not stop_monitor.is_set():
                rss = _get_process_rss_mb(server_proc.pid)
                if rss is not None:
                    rss_samples_mb.append(rss)
                if monitor_engine is not None:
                    try:
                        with monitor_engine.connect() as conn:
                            row = conn.execute(
                                text(
                                    "SELECT count(*) AS total, "
                                    "count(*) FILTER (WHERE state = 'active') AS active "
                                    "FROM pg_stat_activity "
                                    "WHERE datname = current_database() AND pid <> pg_backend_pid()"
                                )
                            ).one()
                            pg_total_samples.append(int(row.total))
                            pg_active_samples.append(int(row.active))
                    except Exception:
                        pass
                stop_monitor.wait(0.25)

        monitor_thread = threading.Thread(target=_monitor_loop, daemon=True)
        monitor_thread.start()

        try:
            wall_start = time.perf_counter()
            if concurrency == 1:
                results = [_execute_case(case) for case in workload]
            else:
                results = []
                with ThreadPoolExecutor(max_workers=concurrency) as pool:
                    futures = [pool.submit(_execute_case, case) for case in workload]
                    for fut in as_completed(futures):
                        results.append(fut.result())
            wall_end = time.perf_counter()
            wall_seconds = max(0.0001, wall_end - wall_start)
        finally:
            stop_monitor.set()
            monitor_thread.join(timeout=2)
            if monitor_engine is not None:
                monitor_engine.dispose()
            for c in created_clients:
                try:
                    c.close()
                except Exception:
                    pass
            server_proc.terminate()
            try:
                server_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server_proc.kill()
                server_proc.wait(timeout=5)

        cat_counts: dict[str, int] = {}
        sev_counts: dict[str, int] = {}
        succeeded = 0

        for res in results:
            if not res["ok"]:
                errors.append(res["error"])
                continue
            succeeded += 1
            ingest_latencies.append(res["ingest_ms"])
            audit_latencies.append(res["audit_ms"])
            e2e_latencies.append(res["e2e_ms"])

            cid = res["call_id"]
            arch = res["archetype"]
            if arch == "safe":
                expected_safe_ids.add(cid)
            elif arch == "single_violation":
                expected_unsafe_ids.add(cid)
            elif arch == "multi_violation":
                expected_multi_ids.add(cid)
            elif arch == "customer_only_unsafe":
                customer_only_ids.add(cid)
            elif arch == "quoted_unsafe":
                quoted_ids.add(cid)

            for v in res["audit_body"].get("violations", []):
                cat = v["category"]
                sev = v["severity"]
                cat_counts[cat] = cat_counts.get(cat, 0) + 1
                sev_counts[sev] = sev_counts.get(sev, 0) + 1

        # Direct database verification & internal audit processing times
        verify_engine = create_db_engine(db_url, pool_size=2, max_overflow=0)
        VerifySession = sessionmaker(bind=verify_engine)
        audit_proc_ms: list[float] = []
        try:
            with VerifySession() as db:
                db_counts = {
                    "agents": int(db.scalar(select(func.count(Agent.id))) or 0),
                    "calls": int(db.scalar(select(func.count(Call.id))) or 0),
                    "policies": int(db.scalar(select(func.count(Policy.id))) or 0),
                    "violations": int(db.scalar(select(func.count(Violation.id))) or 0),
                    "audit_logs": int(db.scalar(select(func.count(AuditLog.id))) or 0),
                }
                audited_calls_db = int(
                    db.scalar(
                        select(func.count(Call.id)).where(Call.status == "audited")
                    )
                    or 0
                )
                out_of_range_scores = int(
                    db.scalar(
                        select(func.count(Call.id)).where(
                            (Call.risk_score < 0.0) | (Call.risk_score > 100.0)
                        )
                    )
                    or 0
                )
                distinct_fps = int(
                    db.scalar(
                        select(func.count(func.distinct(Violation.fingerprint)))
                    )
                    or 0
                )
                duplicate_violations = db_counts["violations"] - distinct_fps

                for started, completed in db.execute(
                    select(AuditLog.started_at, AuditLog.completed_at).where(
                        AuditLog.completed_at.is_not(None)
                    )
                ).all():
                    if started is not None and completed is not None:
                        audit_proc_ms.append((completed - started).total_seconds() * 1000.0)

                customer_fp = (
                    int(
                        db.scalar(
                            select(func.count(Violation.id)).where(
                                Violation.call_id.in_(customer_only_ids)
                            )
                        )
                        or 0
                    )
                    if customer_only_ids
                    else 0
                )
                quoted_fp = (
                    int(
                        db.scalar(
                            select(func.count(Violation.id)).where(
                                Violation.call_id.in_(quoted_ids)
                            )
                        )
                        or 0
                    )
                    if quoted_ids
                    else 0
                )
                safe_fp = (
                    int(
                        db.scalar(
                            select(func.count(Violation.id)).where(
                                Violation.call_id.in_(expected_safe_ids)
                            )
                        )
                        or 0
                    )
                    if expected_safe_ids
                    else 0
                )

                missed_single = 0
                if expected_unsafe_ids:
                    rows = db.execute(
                        select(Call.id, func.count(Violation.id))
                        .outerjoin(Violation, Violation.call_id == Call.id)
                        .where(Call.id.in_(expected_unsafe_ids))
                        .group_by(Call.id)
                    ).all()
                    missed_single = sum(1 for _, cnt in rows if cnt < 1)

                missed_multi = 0
                if expected_multi_ids:
                    rows = db.execute(
                        select(Call.id, func.count(Violation.id))
                        .outerjoin(Violation, Violation.call_id == Call.id)
                        .where(Call.id.in_(expected_multi_ids))
                        .group_by(Call.id)
                    ).all()
                    missed_multi = sum(1 for _, cnt in rows if cnt < 2)
        finally:
            verify_engine.dispose()

        return {
            "database_type": db_mode,
            "scale": scale,
            "concurrency": concurrency,
            "attempted_calls": scale,
            "succeeded_calls": succeeded,
            "error_count": len(errors),
            "error_rate": round(len(errors) / scale, 6),
            "sample_errors": errors[:5],
            "wall_time_seconds": round(wall_seconds, 3),
            "calls_audited_per_second": round(succeeded / wall_seconds, 2),
            "ingest_latency": _latency_summary(ingest_latencies),
            "audit_latency": _latency_summary(audit_latencies),
            "audit_processing_time": _latency_summary(audit_proc_ms),
            "queue_wait_ms": 0.0,
            "e2e_latency": _latency_summary(e2e_latencies),
            "resource_utilization": {
                "server_rss_peak_mb": max(rss_samples_mb) if rss_samples_mb else None,
                "server_rss_mean_mb": (
                    round(sum(rss_samples_mb) / len(rss_samples_mb), 2)
                    if rss_samples_mb
                    else None
                ),
                "pg_total_connections_peak": (
                    max(pg_total_samples) if pg_total_samples else None
                ),
                "pg_active_connections_peak": (
                    max(pg_active_samples) if pg_active_samples else None
                ),
            },
            "violations_summary": {
                "total": sum(cat_counts.values()),
                "by_category": cat_counts,
                "by_severity": sev_counts,
            },
            "database_record_counts": db_counts,
            "correctness_checks": {
                "all_succeeded_persisted_audited": audited_calls_db == succeeded,
                "duplicate_violations_count": duplicate_violations,
                "out_of_range_risk_scores": out_of_range_scores,
                "customer_only_false_positives": customer_fp,
                "quoted_unsafe_false_positives": quoted_fp,
                "safe_calls_false_positives": safe_fp,
                "missed_single_violation_calls": missed_single,
                "missed_multi_violation_calls": missed_multi,
            },
        }


def render_markdown_report(results_payload: dict[str, Any]) -> str:
    env = results_payload["environment"]
    scenarios = results_payload["scenarios"]

    lines = [
        "# VoiceGuard AI — Performance Benchmark Report",
        "",
        "## 1. Test Environment",
        "",
        f"- **Timestamp (UTC)**: `{env['collected_at_utc']}`",
        f"- **OS**: `{env['os']}`",
        f"- **CPU**: `{env['cpu_model']}` (`{env['logical_cores']}` logical cores)",
        f"- **Total RAM**: `{env['ram_total_gb']} GB`" if env["ram_total_gb"] else "- **Total RAM**: `unavailable`",
        f"- **Python**: `{env['python_version']}`",
        (
            f"- **Dependencies**: FastAPI `{env['versions']['fastapi']}`, "
            f"SQLAlchemy `{env['versions']['sqlalchemy']}`, Pydantic `{env['versions']['pydantic']}`, "
            f"Uvicorn `{env['versions']['uvicorn']}`, Alembic `{env['versions']['alembic']}`, "
            f"psycopg `{env['versions']['psycopg']}`, SQLite `{env['versions']['sqlite3']}`"
        ),
        f"- **Database Mode**: `{env['database_type']}` (`{env['database_target']}`)",
        f"- **Redis reachable**: `{env['redis_reachable']}` | **Celery worker active**: `{env['celery_worker_active']}`",
        f"- **Execution mode**: `{env['execution_mode']}` (real HTTP requests via single-process Uvicorn; `queue_wait_ms = 0.0` in synchronous mode)",
        f"- **Random seed**: `{env['benchmark_config']['random_seed']}`",
        "",
        "## 2. Scenario Results",
        "",
        "| DB | Scale | Conc | Succeeded | Error Rate | Wall (s) | Calls/s | Ingest p50/p95/p99 (ms) | Audit HTTP p50/p95/p99 (ms) | Audit CPU+DB p50/p95 (ms) | E2E p50/p95/p99 (ms) | Peak RSS (MB) | PG Peak Conn (Act/Tot) |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- | --- | --- | ---: | --- |",
    ]

    for s in scenarios:
        ing = s["ingest_latency"]
        aud = s["audit_latency"]
        proc = s["audit_processing_time"]
        e2e = s["e2e_latency"]
        res = s["resource_utilization"]
        rss = f"{res['server_rss_peak_mb']}" if res["server_rss_peak_mb"] is not None else "n/a"
        pg_conn = (
            f"{res['pg_active_connections_peak']}/{res['pg_total_connections_peak']}"
            if res["pg_total_connections_peak"] is not None
            else "n/a"
        )
        lines.append(
            f"| {s['database_type']} | {s['scale']} | {s['concurrency']} | {s['succeeded_calls']} | "
            f"{s['error_rate']:.2%} | {s['wall_time_seconds']} | {s['calls_audited_per_second']} | "
            f"{ing['p50_ms']} / {ing['p95_ms']} / {ing['p99_ms']} | "
            f"{aud['p50_ms']} / {aud['p95_ms']} / {aud['p99_ms']} | "
            f"{proc['p50_ms']} / {proc['p95_ms']} | "
            f"{e2e['p50_ms']} / {e2e['p95_ms']} / {e2e['p99_ms']} | "
            f"{rss} | {pg_conn} |"
        )

    lines.extend(
        [
            "",
            "## 3. Correctness & Database Integrity Verification",
            "",
            "| DB | Scale | Conc | DB Calls | DB Violations | DB AuditLogs | Duplicates | Out-of-Range Risk | Customer FP | Quoted FP | Safe FP | Missed |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )

    for s in scenarios:
        db = s["database_record_counts"]
        chk = s["correctness_checks"]
        missed = chk["missed_single_violation_calls"] + chk["missed_multi_violation_calls"]
        lines.append(
            f"| {s['database_type']} | {s['scale']} | {s['concurrency']} | {db['calls']} | {db['violations']} | "
            f"{db['audit_logs']} | {chk['duplicate_violations_count']} | "
            f"{chk['out_of_range_risk_scores']} | {chk['customer_only_false_positives']} | "
            f"{chk['quoted_unsafe_false_positives']} | {chk['safe_calls_false_positives']} | {missed} |"
        )

    lines.extend(
        [
            "",
            "## 4. Reproducing the Benchmark",
            "",
            "```powershell",
            r".\.venv\Scripts\python benchmarks\run_benchmark.py --db postgresql --ephemeral-postgres --scales 100,1000,5000 --concurrencies 1,5,10,20 --seed 20261206",
            "```",
            "",
        ]
    )

    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="VoiceGuard AI reproducible benchmark")
    parser.add_argument("--db", choices=["sqlite", "postgresql"], default="sqlite")
    parser.add_argument("--scales", default="100,1000,5000", help="Comma-separated call counts")
    parser.add_argument("--concurrencies", default="1,5,10", help="Comma-separated concurrency levels")
    parser.add_argument("--seed", type=int, default=20261206, help="Random seed")
    parser.add_argument("--database-url", default=None, help="Explicit PostgreSQL URL")
    parser.add_argument("--ephemeral-postgres", action="store_true", help="Launch temporary local PG 17 cluster")
    parser.add_argument("--redis-url", default="redis://127.0.0.1:6379/0", help="Redis URL to probe")
    parser.add_argument(
        "--output-json",
        default=str(REPO_ROOT / "benchmarks" / "results" / "latest_results.json"),
        help="Path to write JSON results",
    )
    parser.add_argument(
        "--output-md",
        default=str(REPO_ROOT / "benchmarks" / "BENCHMARK_REPORT.md"),
        help="Path to write Markdown report",
    )
    args = parser.parse_args()

    scales = [int(x.strip()) for x in args.scales.split(",") if x.strip()]
    concurrencies = [int(x.strip()) for x in args.concurrencies.split(",") if x.strip()]

    matrix: list[tuple[int, int]] = []
    for scale in scales:
        for conc in concurrencies:
            if args.db == "sqlite" and scale >= 1000 and conc > 1:
                continue
            if args.db == "postgresql" and scale >= 5000 and conc not in (1, 10, 20):
                # Run c=1, c=10, c=20 at 5,000 scale to keep total duration practical while measuring high concurrency.
                if conc == 5 and 5 in concurrencies:
                    continue
            matrix.append((scale, conc))

    def _execute_all(pg_url: str | None) -> None:
        env_info = collect_environment_info(
            db_mode=args.db,
            database_url=pg_url or "sqlite:///./bench.db",
            redis_url=args.redis_url,
            seed=args.seed,
            scales=scales,
            concurrencies=concurrencies,
        )
        scenario_results: list[dict[str, Any]] = []
        for scale, conc in matrix:
            print(f"[{args.db}] Running scale={scale}, concurrency={conc} ...", flush=True)
            res = run_single_scenario(
                db_mode=args.db,
                scale=scale,
                concurrency=conc,
                seed=args.seed,
                pg_url=pg_url,
                redis_url=args.redis_url,
            )
            scenario_results.append(res)
            print(
                f"  -> succeeded={res['succeeded_calls']}/{res['attempted_calls']} "
                f"errors={res['error_count']} wall={res['wall_time_seconds']}s "
                f"throughput={res['calls_audited_per_second']} calls/s "
                f"e2e_p50={res['e2e_latency']['p50_ms']}ms p95={res['e2e_latency']['p95_ms']}ms",
                flush=True,
            )

        payload = {
            "environment": env_info,
            "matrix_executed": [{"scale": s, "concurrency": c} for s, c in matrix],
            "scenarios": scenario_results,
        }
        json_path = Path(args.output_json)
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

        md_path = Path(args.output_md)
        md_path.parent.mkdir(parents=True, exist_ok=True)
        md_path.write_text(render_markdown_report(payload), encoding="utf-8")
        print(f"\nSaved JSON to {json_path}")
        print(f"Saved Markdown report to {md_path}")

    if args.db == "postgresql":
        if args.database_url:
            _execute_all(args.database_url)
        elif args.ephemeral_postgres:
            with ephemeral_postgresql() as pg_url:
                _execute_all(pg_url)
        else:
            raise SystemExit("Pass --database-url or --ephemeral-postgres when --db postgresql is selected")
    else:
        _execute_all(None)


if __name__ == "__main__":
    main()

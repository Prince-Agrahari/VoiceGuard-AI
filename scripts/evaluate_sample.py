"""End-to-end sample evaluation script for VoiceGuard AI.

Uses Python standard library only so it runs both inside the backend Docker
container and directly on a host Python 3.12 environment.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import time
import urllib.error
import urllib.request
import uuid


def _request_json(
    base_url: str,
    method: str,
    path: str,
    payload: dict | None = None,
    timeout: float = 10.0,
) -> tuple[int, dict]:
    url = f"{base_url.rstrip('/')}{path}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    # Bypass system HTTP proxies for local container/loopback addresses.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            body = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            body = {"detail": raw}
        return exc.code, body


def _wait_for_health(base_url: str, timeout_seconds: float = 60.0) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        try:
            s1, b1 = _request_json(base_url, "GET", "/health", timeout=3.0)
            s2, b2 = _request_json(base_url, "GET", "/health/db", timeout=3.0)
            if s1 == 200 and b1.get("status") == "ok" and s2 == 200 and b2.get("database") == "connected":
                return
        except Exception:
            pass
        time.sleep(1.0)
    raise RuntimeError(f"Backend at {base_url} did not become healthy within {timeout_seconds}s")


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate VoiceGuard AI on sample calls")
    parser.add_argument(
        "--base-url",
        default=os.environ.get("VOICEGUARD_API_URL", "http://127.0.0.1:8000"),
        help="Running FastAPI base URL",
    )
    parser.add_argument(
        "--sample-file",
        default=str(Path(__file__).resolve().parents[1] / "data" / "sample_calls.json"),
        help="Path to sample calls JSON",
    )
    parser.add_argument(
        "--verify-async",
        action="store_true",
        help="Audit the final sample call via ?async_mode=true (requires live Celery worker + Redis)",
    )
    args = parser.parse_args()

    t_start = time.perf_counter()
    _wait_for_health(args.base_url)

    status_pol, pol_body = _request_json(args.base_url, "GET", "/api/v1/policies")
    assert status_pol == 200 and pol_body.get("total", 0) >= 6, (
        f"Expected >= 6 seeded policies, got HTTP {status_pol}: {pol_body}"
    )

    sample_cases = json.loads(Path(args.sample_file).read_text(encoding="utf-8"))
    run_id = uuid.uuid4().hex[:8]

    ingested_ids: list[tuple[dict, str, str]] = []
    for idx, item in enumerate(sample_cases):
        ext_call_id = f"eval-{run_id}-{item['key']}"
        payload = {
            "external_call_id": ext_call_id,
            "external_agent_id": item["external_agent_id"],
            "agent_name": item["agent_name"],
            "customer_id": item["customer_id"],
            "channel": item["channel"],
            "duration_seconds": item["duration_seconds"],
            "transcript": item["transcript"],
        }
        code, body = _request_json(args.base_url, "POST", "/api/v1/calls", payload)
        assert code == 201, f"Ingestion failed for {ext_call_id}: HTTP {code} {body}"
        ingested_ids.append((item, body["id"], ext_call_id))

        # Verify duplicate ingestion returns HTTP 409 on the first call
        if idx == 0:
            dup_code, _ = _request_json(args.base_url, "POST", "/api/v1/calls", payload)
            assert dup_code == 409, f"Expected HTTP 409 on duplicate call, got {dup_code}"

    # Audit calls and verify invariants
    for idx, (item, call_id, ext_call_id) in enumerate(ingested_ids):
        use_async = args.verify_async and (idx == len(ingested_ids) - 1)
        if use_async:
            q_code, q_body = _request_json(
                args.base_url, "POST", f"/api/v1/calls/{call_id}/audit?async_mode=true"
            )
            assert q_code == 202, f"Async enqueue failed: HTTP {q_code} {q_body}"
            deadline = time.monotonic() + 30.0
            audit_data = None
            while time.monotonic() < deadline:
                g_code, g_body = _request_json(args.base_url, "GET", f"/api/v1/calls/{call_id}")
                if g_code == 200 and g_body.get("status") == "audited":
                    audit_data = {
                        "risk_score": g_body["risk_score"],
                        "violations_found": len(g_body["violations"]),
                        "violations": g_body["violations"],
                    }
                    break
                time.sleep(0.5)
            assert audit_data is not None, f"Async Celery audit did not complete within 30s for {call_id}"
        else:
            a_code, audit_data = _request_json(
                args.base_url, "POST", f"/api/v1/calls/{call_id}/audit"
            )
            assert a_code == 200, f"Audit failed for {ext_call_id}: HTTP {a_code} {audit_data}"

        v_count = audit_data["violations_found"]
        cats = {v["category"] for v in audit_data["violations"]}
        if item["expected_violations"] == "none":
            assert v_count == 0, f"{item['key']} expected 0 violations, got {v_count}: {audit_data}"
        else:
            assert v_count >= 1, f"{item['key']} expected >=1 violation, got 0"
            for expected_cat in item.get("expected_categories", []):
                assert expected_cat in cats, f"{item['key']} missing {expected_cat}; got {cats}"

        print(
            f"[PASS] {item['key']:18s} | call_id={call_id} | "
            f"violations={v_count} | risk={audit_data['risk_score']}"
        )

    # Verify idempotency on an unsafe call
    _, unsafe_call_id, _ = ingested_ids[1]
    rep_code, rep_body = _request_json(
        args.base_url, "POST", f"/api/v1/calls/{unsafe_call_id}/audit"
    )
    assert rep_code == 200
    assert rep_body["repeated_audit"] is True
    assert rep_body["new_violations_created"] == 0

    ana_code, ana_body = _request_json(args.base_url, "GET", "/api/v1/analytics/overview")
    assert ana_code == 200

    elapsed = time.perf_counter() - t_start
    print("\n=== Sample Evaluation Summary ===")
    print(f"Elapsed seconds: {elapsed:.2f}s")
    print(f"Total calls in DB: {ana_body['total_calls']} (audited={ana_body['audited_calls']})")
    print(f"Total violations in DB: {ana_body['total_violations']} (critical={ana_body['critical_violations']})")
    print(f"Category distribution: {json.dumps(ana_body['category_distribution'])}")


if __name__ == "__main__":
    main()

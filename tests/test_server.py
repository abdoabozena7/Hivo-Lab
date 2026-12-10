"""Gate 4 verification tests for FastAPI server endpoints over real HTTP & SSE."""

from __future__ import annotations

import json
import socket
import threading
import time
from urllib import request as urlrequest

import pytest
import uvicorn

from server import app


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def live_server_url():
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            with urlrequest.urlopen(f"{base}/api/health", timeout=1.0) as resp:
                if resp.status == 200:
                    break
        except Exception:
            time.sleep(0.1)
    yield base
    server.should_exit = True
    thread.join(timeout=3.0)


def test_health_and_experiments_endpoints(live_server_url: str) -> None:
    with urlrequest.urlopen(f"{live_server_url}/api/health", timeout=5.0) as resp:
        assert resp.status == 200
        h_data = json.loads(resp.read().decode("utf-8"))
    assert h_data["ok"] is True
    assert h_data["ollama_reachable"] is True
    assert len(h_data["models"]) > 0
    assert set(h_data["tools"]) == {"list_files", "read_file", "edit_file", "run_tests"}

    with urlrequest.urlopen(f"{live_server_url}/api/experiments", timeout=5.0) as resp:
        assert resp.status == 200
        exps = json.loads(resp.read().decode("utf-8"))["experiments"]
    assert any(item["id"] == "tool_calling" for item in exps)


def test_real_single_case_run_and_sse_stream_via_api(live_server_url: str) -> None:
    payload = json.dumps(
        {
            "experiment": "tool_calling",
            "model": "qwen2.5-coder:1.5b",
            "strategies": ["simplified_protocol"],
            "case_ids": ["tc_01_list_root"],
            "max_retries": 0,
            "trials": 1,
        }
    ).encode("utf-8")
    req = urlrequest.Request(
        f"{live_server_url}/api/runs",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlrequest.urlopen(req, timeout=10.0) as resp:
        assert resp.status == 200
        run_id = json.loads(resp.read().decode("utf-8"))["run_id"]

    events = []
    with urlrequest.urlopen(f"{live_server_url}/api/runs/{run_id}/stream", timeout=60.0) as resp:
        for raw_line in resp:
            line = raw_line.decode("utf-8", errors="replace").strip()
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))

    assert any(e.get("type") == "run_complete" for e in events)
    assert any(e.get("event", {}).get("kind") == "tool_execution" for e in events)

    with urlrequest.urlopen(f"{live_server_url}/api/runs/{run_id}", timeout=5.0) as resp:
        assert resp.status == 200
        data = json.loads(resp.read().decode("utf-8"))
    assert data["status"] == "completed"
    assert len(data["cases"]) == 1
    assert data["cases"][0]["task_success"] is True

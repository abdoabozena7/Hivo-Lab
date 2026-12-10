"""Gate 1 verification tests for core/models.py against real local Ollama."""

from __future__ import annotations

from core.models import ModelConfig, call_model, list_ollama_models


def test_list_ollama_models_returns_real_models() -> None:
    models = list_ollama_models()
    names = [m["name"] for m in models]
    assert len(names) > 0
    assert "qwen2.5-coder:1.5b" in names


def test_real_ollama_chat_request_and_raw_inspection() -> None:
    cfg = ModelConfig(
        model="qwen2.5-coder:1.5b",
        provider="ollama",
        temperature=0.0,
        max_tokens=32,
        timeout_seconds=60.0,
    )
    resp = call_model(
        cfg,
        [{"role": "user", "content": "Reply with exactly the word: PONG"}],
    )
    assert resp.ok is True, f"Ollama call failed: {resp.error}"
    assert "PONG" in resp.content.upper()
    assert resp.latency_ms > 0
    assert isinstance(resp.input_tokens, int) and resp.input_tokens > 0
    assert isinstance(resp.output_tokens, int) and resp.output_tokens > 0
    assert resp.raw_request["model"] == "qwen2.5-coder:1.5b"
    assert isinstance(resp.raw_response, dict)
    assert resp.cost_usd == 0.0


def test_real_openai_compatible_endpoint_via_ollama() -> None:
    cfg = ModelConfig(
        model="qwen2.5-coder:1.5b",
        provider="openai_compatible",
        base_url="http://127.0.0.1:11434",
        temperature=0.0,
        max_tokens=32,
        timeout_seconds=60.0,
    )
    resp = call_model(
        cfg,
        [{"role": "user", "content": "Reply with exactly: OK"}],
    )
    assert resp.ok is True, f"OpenAI-compatible call failed: {resp.error}"
    assert "OK" in resp.content.upper()
    assert resp.latency_ms > 0
    assert isinstance(resp.raw_response, dict)
    assert "choices" in resp.raw_response


def test_error_handling_invalid_model() -> None:
    cfg = ModelConfig(model="nonexistent-model-xyz:999b", provider="ollama", timeout_seconds=10.0)
    resp = call_model(cfg, [{"role": "user", "content": "hi"}])
    assert resp.ok is False
    assert resp.error_type == "http_error"
    assert resp.http_status == 404
    assert resp.error is not None


def test_error_handling_unreachable_endpoint() -> None:
    cfg = ModelConfig(
        model="qwen2.5-coder:1.5b",
        provider="ollama",
        base_url="http://127.0.0.1:19999",
        timeout_seconds=2.0,
    )
    resp = call_model(cfg, [{"role": "user", "content": "hi"}])
    assert resp.ok is False
    assert resp.error_type in {"connection_error", "timeout"}
    assert resp.error is not None


def test_error_handling_unsupported_provider() -> None:
    cfg = ModelConfig(model="x", provider="bogus_provider")
    resp = call_model(cfg, [{"role": "user", "content": "hi"}])
    assert resp.ok is False
    assert resp.error_type == "config_error"

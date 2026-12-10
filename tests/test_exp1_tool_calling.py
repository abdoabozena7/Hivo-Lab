"""Gate 3 unit and real-model verification tests for Experiment 1 (Tool Calling)."""

from __future__ import annotations

from core.models import ModelResponse
from core.tools import get_tool_specs
from experiments.tool_calling.cases import CASES, get_cases
from experiments.tool_calling.experiment import run_experiment
from experiments.tool_calling.strategies import STRATEGIES, parse_model_output


def test_case_splits_and_counts() -> None:
    assert len(CASES) == 10
    assert len(get_cases(split="dev")) == 6
    assert len(get_cases(split="held_out")) == 4


def test_syntax_validity_separated_from_semantic_correctness() -> None:
    specs = get_tool_specs()
    # Syntactically valid tool call with trailing comma repaired
    resp = ModelResponse(
        ok=True,
        provider="ollama",
        model="test",
        content='CALL read_file {"path": "config.py",}',
    )
    parsed = parse_model_output("simplified_protocol", resp, specs)
    assert parsed.syntax_valid is True
    assert parsed.name == "read_file"
    assert parsed.arguments == {"path": "config.py"}
    assert "removed_trailing_comma" in (parsed.repairs or [])

    # Unknown tool is rejected at syntax validation stage
    bad_resp = ModelResponse(ok=True, provider="ollama", model="test", content='CALL rm_rf {"path": "."}')
    bad_parsed = parse_model_output("simplified_protocol", bad_resp, specs)
    assert bad_parsed.syntax_valid is False
    assert bad_parsed.failure_category == "unknown_tool"


def test_real_model_experiment1_smoke_all_three_strategies() -> None:
    """Verify all 3 strategies run end-to-end on real local Ollama on a 2-case slice."""
    record = run_experiment(
        model="qwen2.5-coder:1.5b",
        strategies=STRATEGIES,
        case_ids=["tc_01_list_root", "tc_03_read_config"],
        max_retries=1,
        trials=1,
        persist=False,
    )
    assert record["status"] == "completed"
    assert set(record["summaries"].keys()) == set(STRATEGIES)
    assert len(record["cases"]) == 6
    for c in record["cases"]:
        kinds = [e["kind"] for e in c["events"]]
        assert kinds[0] == "input"
        assert "model_request" in kinds
        assert "model_response" in kinds
        assert "tool_call" in kinds
        assert "tool_execution" in kinds
        assert "validation" in kinds
        assert kinds[-1] == "result"
        assert c["input_tokens"] is not None
        assert c["output_tokens"] is not None

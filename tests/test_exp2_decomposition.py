"""Gate 5a tests for Experiment 2 (Asymmetric Task Delegation)."""

from __future__ import annotations

from experiments.decomposition.cases import CASES, get_cases
from experiments.decomposition.experiment import STRATEGIES, _order_subtasks, run_experiment


def test_case_splits_and_dag_topological_ordering() -> None:
    assert len(CASES) == 6
    assert len(get_cases(split="dev")) == 4
    assert len(get_cases(split="held_out")) == 2

    raw = [
        {"id": "s2", "title": "Update checkout", "target_file": "checkout.py", "depends_on": ["s1"], "instructions": "..."},
        {"id": "s1", "title": "Update tax", "target_file": "tax.py", "depends_on": [], "instructions": "..."},
    ]
    ordered = _order_subtasks(raw, {"tax.py", "checkout.py"})
    assert [s["id"] for s in ordered] == ["s1", "s2"]


def test_real_model_experiment2_smoke_all_three_strategies() -> None:
    record = run_experiment(
        worker_model="qwen2.5-coder:1.5b",
        orchestrator_model="qwen2.5-coder:7b",
        strategies=STRATEGIES,
        case_ids=["dec_01_pricing_pipeline"],
        max_retries=1,
        trials=1,
        persist=False,
    )
    assert record["status"] == "completed"
    assert set(record["summaries"].keys()) == set(STRATEGIES)
    assert len(record["cases"]) == 3

    # Verify orchestrator metrics are strictly separated from worker metrics
    asym = record["summaries"]["asymmetric_delegation"]
    direct = record["summaries"]["direct_small"]
    assert asym["orchestrator_input_tokens"] is not None and asym["orchestrator_input_tokens"] > 0
    assert asym["orchestrator_output_tokens"] is not None and asym["orchestrator_output_tokens"] > 0
    assert direct["orchestrator_input_tokens"] is None
    for c in record["cases"]:
        assert isinstance(c["extra"].get("task_tree"), list)
        assert len(c["extra"]["task_tree"]) >= 1

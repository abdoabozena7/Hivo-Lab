"""8 deterministic code-editing tasks for Experiment 3 (5 dev, 3 held-out).

Tests single-line fixes, ambiguous/repeated anchors, nested indentation,
block deletion, signature changes, and method insertion with strict 5-point
independent filesystem and pytest verification.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CodeEditingCase:
    case_id: str
    split: str  # "dev" | "held_out"
    title: str
    target_file: str
    prompt: str
    source_files: dict[str, str]
    expected_changed_range: tuple[int, int]  # inclusive 1-based original line bounds
    untouched_snippets: tuple[str, ...]
    test_file_path: str
    test_file_content: str

    def to_metadata(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "split": self.split,
            "title": self.title,
            "prompt": self.prompt,
            "files": sorted(self.source_files.keys()),
        }


CASES: list[CodeEditingCase] = [
    # --- DEV SPLIT (5 cases) ---
    CodeEditingCase(
        case_id="ed_01_single_line_bug",
        split="dev",
        title="Single-line clamp bug fix",
        target_file="math_utils.py",
        prompt="In `math_utils.py`, fix `clamp(value, low, high)`: when `value > high`, it currently returns `low` instead of `high`. Change only that return statement.",
        source_files={
            "math_utils.py": (
                "def square(x: int) -> int:\n"
                "    return x * x\n"
                "\n"
                "def clamp(value: int, low: int, high: int) -> int:\n"
                "    if value < low:\n"
                "        return low\n"
                "    if value > high:\n"
                "        return low\n"
                "    return value\n"
                "\n"
                "def is_even(n: int) -> bool:\n"
                "    return n % 2 == 0\n"
            ),
            "helper.py": "VERSION = '1.0'\n",
        },
        expected_changed_range=(7, 9),
        untouched_snippets=("def square(x: int) -> int:\n    return x * x", "def is_even(n: int) -> bool:\n    return n % 2 == 0"),
        test_file_path="test_math_utils.py",
        test_file_content=(
            "from math_utils import clamp, square, is_even\n"
            "def test_clamp():\n"
            "    assert clamp(5, 0, 10) == 5\n"
            "    assert clamp(-2, 0, 10) == 0\n"
            "    assert clamp(15, 0, 10) == 10\n"
            "    assert square(3) == 9 and is_even(4) is True\n"
        ),
    ),
    CodeEditingCase(
        case_id="ed_02_repeated_anchor",
        split="dev",
        title="Repeated identical line in two functions",
        target_file="billing.py",
        prompt=(
            "In `billing.py`, both `sum_items` and `sum_with_fee` end with `    return total`. "
            "In `sum_with_fee` ONLY (NOT `sum_items`), change `return total` to `return total + fee`."
        ),
        source_files={
            "billing.py": (
                "def sum_items(prices: list[float]) -> float:\n"
                "    total = 0.0\n"
                "    for p in prices:\n"
                "        total += p\n"
                "    return total\n"
                "\n"
                "def sum_with_fee(prices: list[float], fee: float) -> float:\n"
                "    total = 0.0\n"
                "    for p in prices:\n"
                "        total += p\n"
                "    return total\n"
            )
        },
        expected_changed_range=(10, 11),
        untouched_snippets=("def sum_items(prices: list[float]) -> float:\n    total = 0.0\n    for p in prices:\n        total += p\n    return total",),
        test_file_path="test_billing.py",
        test_file_content=(
            "from billing import sum_items, sum_with_fee\n"
            "def test_billing():\n"
            "    assert sum_items([10.0, 5.0]) == 15.0\n"
            "    assert sum_with_fee([10.0, 5.0], 2.5) == 17.5\n"
        ),
    ),
    CodeEditingCase(
        case_id="ed_03_multiline_guard",
        split="dev",
        title="Insert multi-line division guard",
        target_file="ratios.py",
        prompt=(
            "In `ratios.py`, inside `safe_ratio(numerator, denominator)`, insert a 2-line guard right before `return numerator / denominator`: "
            "if `denominator == 0`, return `0.0`. Preserve exact 4-space indentation."
        ),
        source_files={
            "ratios.py": (
                "HEADER = 'ratios'\n"
                "\n"
                "def safe_ratio(numerator: float, denominator: float) -> float:\n"
                "    return numerator / denominator\n"
                "\n"
                "def percent(part: float, whole: float) -> float:\n"
                "    return safe_ratio(part, whole) * 100.0\n"
            )
        },
        expected_changed_range=(3, 5),
        untouched_snippets=("HEADER = 'ratios'", "def percent(part: float, whole: float) -> float:\n    return safe_ratio(part, whole) * 100.0"),
        test_file_path="test_ratios.py",
        test_file_content=(
            "from ratios import safe_ratio, percent\n"
            "def test_safe_ratio():\n"
            "    assert safe_ratio(10, 2) == 5.0\n"
            "    assert safe_ratio(10, 0) == 0.0\n"
            "    assert percent(1, 4) == 25.0\n"
        ),
    ),
    CodeEditingCase(
        case_id="ed_04_delete_dead_branch",
        split="dev",
        title="Delete buggy override branch",
        target_file="discounts.py",
        prompt=(
            "In `discounts.py`, delete the 2 buggy lines `if code == 'FREE':` and `    return 0.0` "
            "inside `final_price`, keeping all other lines intact."
        ),
        source_files={
            "discounts.py": (
                "BASE_CURRENCY = 'USD'\n"
                "\n"
                "def final_price(price: float, code: str) -> float:\n"
                "    if code == 'FREE':\n"
                "        return 0.0\n"
                "    if code == 'HALF':\n"
                "        return price * 0.5\n"
                "    return price\n"
            )
        },
        expected_changed_range=(4, 5),
        untouched_snippets=("BASE_CURRENCY = 'USD'", "    if code == 'HALF':\n        return price * 0.5\n    return price"),
        test_file_path="test_discounts.py",
        test_file_content=(
            "from discounts import final_price\n"
            "def test_discounts():\n"
            "    assert final_price(100.0, 'FREE') == 100.0\n"
            "    assert final_price(100.0, 'HALF') == 50.0\n"
            "    assert final_price(100.0, 'NONE') == 100.0\n"
        ),
    ),
    CodeEditingCase(
        case_id="ed_05_update_default_arg",
        split="dev",
        title="Update default timeout parameter",
        target_file="client.py",
        prompt="In `client.py`, change the default value of `timeout` in `fetch_status` from `timeout: int = 5` to `timeout: int = 30`. Do not change anything else.",
        source_files={
            "client.py": (
                "DEFAULT_HOST = 'localhost'\n"
                "\n"
                "def build_url(path: str) -> str:\n"
                "    return f'http://{DEFAULT_HOST}/{path.lstrip(\"/\")}'\n"
                "\n"
                "def fetch_status(path: str, timeout: int = 5) -> dict:\n"
                "    return {'url': build_url(path), 'timeout': timeout}\n"
            )
        },
        expected_changed_range=(6, 6),
        untouched_snippets=("DEFAULT_HOST = 'localhost'", "def build_url(path: str) -> str:"),
        test_file_path="test_client.py",
        test_file_content=(
            "from client import fetch_status\n"
            "def test_fetch_status():\n"
            "    assert fetch_status('/health') == {'url': 'http://localhost/health', 'timeout': 30}\n"
            "    assert fetch_status('/ping', timeout=10)['timeout'] == 10\n"
        ),
    ),
    # --- HELD-OUT SPLIT (3 cases) ---
    CodeEditingCase(
        case_id="ed_06_nested_indentation",
        split="held_out",
        title="Nested 12-space off-by-one fix",
        target_file="filter_engine.py",
        prompt=(
            "In `filter_engine.py`, inside `ScoreFilter.passing`, change the deeply indented condition "
            "`if score > self.threshold:` to `if score >= self.threshold:` so scores equal to the threshold pass."
        ),
        source_files={
            "filter_engine.py": (
                "class ScoreFilter:\n"
                "    def __init__(self, threshold: int) -> None:\n"
                "        self.threshold = threshold\n"
                "\n"
                "    def passing(self, batches: list[list[int]]) -> list[int]:\n"
                "        results: list[int] = []\n"
                "        for batch in batches:\n"
                "            for score in batch:\n"
                "                if score > self.threshold:\n"
                "                    results.append(score)\n"
                "        return results\n"
            )
        },
        expected_changed_range=(9, 9),
        untouched_snippets=("    def __init__(self, threshold: int) -> None:\n        self.threshold = threshold", "                    results.append(score)"),
        test_file_path="test_filter.py",
        test_file_content=(
            "from filter_engine import ScoreFilter\n"
            "def test_filter():\n"
            "    f = ScoreFilter(50)\n"
            "    assert f.passing([[49, 50, 51], [50]]) == [50, 51, 50]\n"
        ),
    ),
    CodeEditingCase(
        case_id="ed_07_duplicate_status_line",
        split="held_out",
        title="Duplicate status assignment across handlers",
        target_file="jobs.py",
        prompt=(
            "In `jobs.py`, both `create_job` and `cancel_job` contain `    status = 'pending'`. "
            "Change `status = 'pending'` to `status = 'cancelled'` inside `cancel_job` ONLY."
        ),
        source_files={
            "jobs.py": (
                "def create_job(name: str) -> dict:\n"
                "    status = 'pending'\n"
                "    return {'name': name, 'status': status}\n"
                "\n"
                "def cancel_job(name: str) -> dict:\n"
                "    status = 'pending'\n"
                "    return {'name': name, 'status': status}\n"
            )
        },
        expected_changed_range=(6, 6),
        untouched_snippets=("def create_job(name: str) -> dict:\n    status = 'pending'\n    return {'name': name, 'status': status}",),
        test_file_path="test_jobs.py",
        test_file_content=(
            "from jobs import create_job, cancel_job\n"
            "def test_jobs():\n"
            "    assert create_job('a')['status'] == 'pending'\n"
            "    assert cancel_job('a')['status'] == 'cancelled'\n"
        ),
    ),
    CodeEditingCase(
        case_id="ed_08_insert_new_method",
        split="held_out",
        title="Insert new class method between siblings",
        target_file="counter.py",
        prompt=(
            "In `counter.py`, insert a new method `reset(self) -> None:` on `Counter` right after `increment` "
            "(before `value`) that sets `self._count = 0`."
        ),
        source_files={
            "counter.py": (
                "class Counter:\n"
                "    def __init__(self) -> None:\n"
                "        self._count = 0\n"
                "\n"
                "    def increment(self) -> None:\n"
                "        self._count += 1\n"
                "\n"
                "    def value(self) -> int:\n"
                "        return self._count\n"
            )
        },
        expected_changed_range=(5, 8),
        untouched_snippets=("    def __init__(self) -> None:\n        self._count = 0", "    def value(self) -> int:\n        return self._count"),
        test_file_path="test_counter.py",
        test_file_content=(
            "from counter import Counter\n"
            "def test_counter():\n"
            "    c = Counter()\n"
            "    c.increment()\n"
            "    c.increment()\n"
            "    assert c.value() == 2\n"
            "    c.reset()\n"
            "    assert c.value() == 0\n"
        ),
    ),
]


def get_cases(case_ids: list[str] | None = None, split: str | None = None) -> list[CodeEditingCase]:
    selected = CASES
    if split in {"dev", "held_out"}:
        selected = [c for c in selected if c.split == split]
    if case_ids:
        wanted = set(case_ids)
        selected = [c for c in selected if c.case_id in wanted]
    return selected

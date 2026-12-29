"""Exp 8 decision step: a failing worker-written test is judged by a value worked out from the request (no model here)."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Iterator

import pytest

from experiments.local_adaptive.decider import (CODE_WRONG, TEST_WRONG, UNDECIDED, FailingCheck, decide_failures,
                                                decisions_text, failing_checks, verdict_for)
from experiments.local_adaptive import request_tests
from experiments.local_adaptive.types import SANDBOX_ROOT
from experiments.local_adaptive.workspace import materialize, remove_tree

# The money module and test of J72: one real bug (negative amounts) and one wrong expectation (1,000,000 cents).
MONEY = ('def format_money(cents, currency="GBP"):\n    whole, part = divmod(cents, 100)\n'
         '    return f"{currency} {whole:,}.{part:02d}"\n')
TESTS = '''import pytest
from money import format_money

UNIT = 100


def test_amounts():
    big = 10_000 * UNIT
    assert format_money(123456) == "GBP 1,234.56"
    assert format_money(big) == "GBP 1,000,000.00"
    assert format_money(-150) == "GBP -1.50"


def test_error():
    with pytest.raises(ValueError):
        format_money(1, "gbp")
'''


@pytest.fixture
def workspace() -> Iterator[Path]:
    root = SANDBOX_ROOT / "_pytest_decider" / uuid.uuid4().hex[:10]
    root.mkdir(parents=True)
    materialize({"money.py": MONEY, "tests/test_money.py": TESTS}, root)
    yield root
    remove_tree(root)


def _check(expected: str, actual: str) -> FailingCheck:
    return FailingCheck("test_x", "test_x.py", 1, "f()", expected, actual, "", "")


def test_all_mismatches_of_a_test_are_found_at_once_with_their_setup(workspace: Path) -> None:
    checks, incomplete = failing_checks(workspace, ["tests/test_money.py"], ["tests.test_money::test_amounts"])
    assert incomplete == set()

    assert [(c.expression, c.expected, c.actual) for c in checks] == [
        ("format_money(big)", "'GBP 1,000,000.00'", "'GBP 10,000.00'"),
        ("format_money(-150)", "'GBP -1.50'", "'GBP -2.50'")]
    assert "big = 10000 * UNIT" in checks[0].setup and "UNIT = 100" in checks[0].setup
    assert "assert" not in checks[1].setup and "1,000,000" not in checks[1].setup  # the decider sees no expectation
    assert "from money import format_money" in checks[0].imports
    assert (workspace / "tests/test_money.py").read_text(encoding="utf-8") == TESTS  # the workspace is untouched


@pytest.mark.parametrize(("answer", "verdict"), [
    ("'GBP 10,000.00'", TEST_WRONG), ("GBP 10,000.00", TEST_WRONG), ("'GBP 1,000,000.00'", CODE_WRONG),
    ("'GBP 9.99'", UNDECIDED), ("", UNDECIDED), (None, UNDECIDED)])
def test_the_host_compares_the_answer_with_both_values(answer: str | None, verdict: str) -> None:
    assert verdict_for(_check("'GBP 1,000,000.00'", "'GBP 10,000.00'"), answer) == verdict


def test_types_must_match_so_true_is_not_one() -> None:
    assert verdict_for(_check("1", "2"), "True") == UNDECIDED
    assert verdict_for(_check("6", "5"), "6") == CODE_WRONG


def test_a_test_leaves_the_gate_only_when_every_mismatch_is_the_tests_fault(workspace: Path) -> None:
    right = {"format_money(big)": "'GBP 10,000.00'", "format_money(-150)": "'GBP -1.50'"}
    failing = ["tests.test_money::test_amounts", "tests.test_money::test_error"]
    asked: list[Any] = []

    def ask(check: FailingCheck) -> tuple[str | None, dict[str, Any]]:
        asked.append(check)
        return right[check.expression], {"seconds": 1}

    decision = decide_failures(workspace, ["tests/test_money.py"], failing, ask)
    assert decision["tests"] == {failing[0]: CODE_WRONG, failing[1]: UNDECIDED}  # a real bug keeps the test in
    text = decisions_text(decision)
    assert "TEST wrong: test_amounts (tests/test_money.py, line 10): `format_money(big)` must be 'GBP 10,000.00'" in text
    assert "CODE wrong: test_amounts (tests/test_money.py, line 11)" in text and "Fix the code." in text
    assert "Open: tests.test_money::test_error fails in a way that was not judged." in text

    (workspace / "money.py").chmod(0o666)
    materialize({"money.py": MONEY.replace("divmod(cents, 100)", "divmod(abs(cents), 100)").replace(
        "{whole:,}", "{'-' if cents < 0 else ''}{whole:,}")}, workspace)
    fixed = decide_failures(workspace, ["tests/test_money.py"], failing[:1], ask)
    assert fixed["tests"] == {failing[0]: TEST_WRONG}  # only the wrong expectation is left


UNFAIR = """import pytest
from money import format_money
from stack import Stack


def test_expected_variable():
    cents = 250
    expected = "GBP 2.05"
    assert format_money(cents) == expected


def test_reversed():
    assert "GBP 7.77" == format_money(7)


def test_state():
    s = Stack()
    assert s.pop() == 3
    assert s.size() == 9


def test_loop():
    for cents in (1, 2):
        assert format_money(cents) == "x"


@pytest.mark.parametrize("cents", [5])
def test_param(cents):
    assert format_money(cents) == "x"


def test_both_sides_from_code():
    assert format_money(1) == format_money(2)


def test_also_raises():
    assert format_money(3) == "x"
    raise RuntimeError("other failure")
"""


def test_questions_are_blind_complete_and_never_mix_up_the_sides(workspace: Path) -> None:
    stack = "class Stack:\n    def __init__(self):\n        self.items = [1, 2, 3]\n\n    def pop(self):\n" \
            "        return self.items.pop()\n\n    def size(self):\n        return len(self.items)\n"
    materialize({"stack.py": stack, "tests/test_unfair.py": UNFAIR}, workspace)
    names = ["test_expected_variable", "test_reversed", "test_state", "test_loop", "test_param",
             "test_both_sides_from_code", "test_also_raises"]
    failing = [f"tests.test_unfair::{n}" for n in names]
    found, incomplete = failing_checks(workspace, ["tests/test_unfair.py"], failing)
    checks = {c.test: c for c in found}

    assert "cents = 250" in checks["test_expected_variable"].setup
    assert "2.05" not in checks["test_expected_variable"].setup  # the test's value would give the answer away
    assert (checks["test_reversed"].expression, checks["test_reversed"].expected, checks["test_reversed"].actual) == (
        "format_money(7)", "'GBP 7.77'", "'GBP 0.07'")
    assert checks["test_state"].setup == "s = Stack()\ns.pop()"  # the earlier assertion changed the state
    assert incomplete == {"test_loop", "test_param", "test_both_sides_from_code", "test_also_raises"}

    decision = decide_failures(workspace, ["tests/test_unfair.py"], failing, lambda check: (check.actual, {}))
    assert {n for n in names if decision["tests"][f"tests.test_unfair::{n}"] == TEST_WRONG} == {
        "test_expected_variable", "test_reversed", "test_state"}


WRITTEN = """Here is the file:
```python
import pytest
from money import format_money

def test_required_error():
    \"\"\"must be three letters\"\"\"
    with pytest.raises(ValueError):
        format_money(1, "gbp")

def test_error_base_class():
    with pytest.raises(LookupError):
        {}["missing"] or format_money(1)

def test_crash():
    assert format_money("x") == "GBP 0.00"

def test_expected_variable():
    expected = "GBP -1.50"
    assert format_money(-150) == expected

def test_truth():
    assert not format_money(5).startswith("GBP")

def test_fine():
    assert format_money(5) == "GBP 0.05"

def test_cut_off():
    assert format_money(
"""


def test_request_tests_compare_values_and_errors_alike(workspace: Path) -> None:
    source, names = request_tests.request_tests_source(WRITTEN)
    assert source is not None and names[-1] == "test_fine"  # the test cut off at the output limit is dropped
    checks = {c.test: c for c in request_tests.disagreements(workspace, source, names)}
    assert {name: (c.expected, c.actual) for name, c in checks.items()} == {
        "test_required_error": ("'ValueError'", "'gbp 0.01'"),
        "test_crash": ("'GBP 0.00'", "'TypeError'"),
        "test_expected_variable": ("'GBP -1.50'", "'GBP -2.50'"),
        "test_truth": ("False", "True")}  # a KeyError meets the required LookupError
    assert "GBP -1.50" not in checks["test_expected_variable"].setup
    assert "three letters" not in checks["test_required_error"].setup and "ValueError" not in checks["test_required_error"].setup

    said = request_tests.readable(checks["test_required_error"].to_dict())
    assert (said["expression"], said["required"], said["found"]) == ("format_money(1, 'gbp')", "raise ValueError",
                                                                     "gives 'gbp 0.01'")
    assert said["setup"] == "from money import format_money"
    assert request_tests.rules(source)["test_required_error"] == "must be three letters"
    assert not list(workspace.rglob("*hivo*"))
    assert request_tests.request_tests_source("I cannot do that.") == (None, [])


def test_interfaces_show_signatures_but_no_code() -> None:
    shown = request_tests.interfaces({
        "shop.py": "RATE = 3\n\n@dataclass\nclass Item(Base):\n    name: str = 'x'\n\n    def cost(self, n: int) -> int:\n"
                   "        return n * RATE\n\ndef total(items, *, tax=0):\n    return secret(items)\n",
        "tests/test_shop.py": "def test_x(): pass\n", "broken.py": "def (", "notes.md": "text"})
    assert shown == (
        "# shop.py\n@dataclass\nclass Item(Base):\n    name: str = 'x'\n    def cost(self, n: int) -> int: ...\n"
        "def total(items, *, tax=0): ...")


def test_a_crash_of_the_program_in_a_tests_setup_is_a_check(workspace: Path) -> None:
    """J81: the search index crashed while the tests were still adding documents, so no comparison was ever reached."""
    box = ("class Box:\n    def __init__(self):\n        self.items = {'a': 1}\n\n    def drop_all(self):\n"
           "        for key in self.items:\n            del self.items[key]\n\n    def take(self, key):\n"
           "        if key not in self.items:\n            raise KeyError(key)\n        return self.items.pop(key)\n")
    materialize({"box.py": box}, workspace)
    source, names = request_tests.request_tests_source(
        "from box import Box\n\ndef test_drop():\n    box = Box()\n    box.drop_all()\n    assert len(box.items) == 0\n\n"
        "def test_take():\n    box = Box()\n    box.take('b')\n    assert len(box.items) == 1\n\n"
        "def test_misuse():\n    box = Box(1, 2)\n    assert len(box.items) == 1\n")
    assert source is not None
    checks = request_tests.disagreements(workspace, source, names)
    # A deliberate `raise` and a wrong call by the test are not crashes of the program.
    assert [(c.test, c.expression, c.actual) for c in checks] == [
        ("test_drop", "value_or_exception_name(lambda: box.drop_all())", "'RuntimeError'")]
    assert (verdict_for(checks[0], "None"), verdict_for(checks[0], "'RuntimeError'"), verdict_for(checks[0], "")) == (
        CODE_WRONG, UNDECIDED, UNDECIDED)
    said = request_tests.readable(checks[0].to_dict())
    assert (said["expression"], said["required"], said["found"]) == (
        "box.drop_all()", "complete without an exception", "raises RuntimeError")


def test_the_parts_of_a_request_cover_all_of_it() -> None:
    long, short = "Rule one. " * 40, "Short closing remark."
    assert request_tests.request_parts(f"{short}\n\n{long}\n\n{long}\n\n{short}") == [
        f"{short}\n\n{long.strip()}", f"{long.strip()}\n\n{short}"]
    messages = request_tests.request_test_messages(f"{long}\n\n{long}B", {}, version="q2")
    assert len(messages) == 2 and "# The part to test" in messages[0][0]["content"]

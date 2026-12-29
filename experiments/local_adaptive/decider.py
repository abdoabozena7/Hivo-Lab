"""Local decision step: when a worker-written test fails, is the TEST wrong or the CODE?

Worker-written tests are often wrong (J59-J60, J72-J76), and a wrong test that gates a run traps workers or makes them
break correct code. Asked for a verdict between two conflicting values, small local models guess (J77-J78). So the
decider never sees which value came from where: it works out the value the request requires, and the host compares.

  1. `failing_checks` runs the failing tests in a temporary copy of the workspace in which every `assert a == b` records
     both sides and carries on, so all mismatches of a test are found at once, not only the first.
  2. The decider gets the request, the test's setup code and the expression, and answers with a value.
  3. `verdict_for` compares: the test's value -> the code is wrong; the code's value -> the test is wrong; anything else
     -> undecided. Undecided failures stay in the gate and go to the replanner as before.

Only public material is used: the request, worker-written tests and the workspace. Failures that are not a comparison of
plain values (exceptions, mocks, floats within a tolerance), or whose question would be incomplete (loops, parametrized
tests, both sides from the code), are undecided.
"""

from __future__ import annotations

import ast
import json
import sys
import tempfile
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Callable

from . import workspace as ws
from .types import RoleConfig

TEST_WRONG = "test_wrong"
CODE_WRONG = "code_wrong"
UNDECIDED = "undecided"
MAX_CHECKS_PER_TEST = 8  # a test with more open mismatches than asked is never judged wrong (J80)
MAX_CHECKS = 24
VALUE_CHARS = 400
_RECORD_FILE = "hivo_decision_record.jsonl"
NO_EXCEPTION = "'completes without an exception'"  # the expected side of a crash in a test's setup
MAX_SAME_CRASH = 2  # questions about crashes at the same line of the program
_CRASH_MODULE = "hivo_crash"
# Records a crash of the program under test: its innermost frame is a line of the program that is not a `raise`.
_CRASH_FILE = f"""import json, os, traceback


def record(test, line, error):
    frame = traceback.extract_tb(error.__traceback__)[-1]
    name = os.path.relpath(frame.filename) if os.path.splitdrive(frame.filename)[0] == os.path.splitdrive(os.getcwd())[0] else ".."
    if name.startswith(("..", "hivo_")) or os.path.basename(name).startswith("test") or (frame.line or "").startswith("raise"):
        return
    with open({_RECORD_FILE!r}, "a", encoding="utf-8") as handle:
        handle.write(json.dumps([test, line, f"{{name}}:{{frame.lineno}}", repr(type(error).__name__), None]) + "\\n")
"""
OUTCOME_MODULE = "hivo_outcome"  # host helper of request_tests.py; it is not the program under test


@dataclass(frozen=True)
class FailingCheck:
    """One `assert expression == expected` of a worker-written test that does not hold on the current code."""

    test: str  # function name
    file: str
    line: int
    expression: str
    expected: str  # repr of the value in the test
    actual: str  # repr of the value the code produced
    setup: str  # statements of the test before the assertion, without its other assertions
    imports: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_value(text: str) -> tuple[bool, Any]:
    try:
        return True, ast.literal_eval(text.strip())
    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
        return False, None


# The exact question measured on the blind bench (J78-J79); the answer schema makes the value machine-readable.
DECISION_PROMPT = ("Read the request. Work out which exact value the expression must have after the setup code, if the program "
                   "does exactly what the request says. Quote the rule you use, calculate step by step, then give the value as "
                   "a Python literal.\n\n# Request\n{request}\n\n# Setup code\n```python\n{setup}\n```\n\n"
                   "# Expression\n{expression}")
DECISION_SCHEMA = {"type": "object", "required": ["rule", "calculation", "value"],
                   "properties": {k: {"type": "string"} for k in ("rule", "calculation", "value")}}


# For asking again: a number or list may be given as such. Forced into a string, a right answer often ended as "" or "}" (J88).
DECISION_SCHEMA_AGAIN = {**DECISION_SCHEMA, "properties": {
    **DECISION_SCHEMA["properties"], "value": {"type": ["string", "number", "boolean", "array", "object"]}}}  # type: ignore[dict-item]


def decision_messages(request: str, check: FailingCheck) -> list[dict[str, Any]]:
    """The question for one check. It contains neither the value in the test nor the value the code produced."""
    content = (DECISION_PROMPT.replace("{setup}", (check.imports + "\n" + check.setup).strip())
               .replace("{expression}", check.expression).replace("{request}", request))
    return [{"role": "user", "content": content}]


def parse_answer(content: str) -> str | None:
    try:
        value = json.loads(content).get("value")
    except (ValueError, AttributeError):
        return None
    if value is not None and not isinstance(value, str):
        return repr(value)
    return value if isinstance(value, str) and value.strip() else None


def ask_again_config(cfg: RoleConfig) -> RoleConfig:
    """Same model and effort with sampling: at temperature 0 the same question would give the same useless answer."""
    return replace(cfg, sampling=replace(cfg.sampling, temperature=0.7, seed=(cfg.sampling.seed or 0) + 1))


def usable_answer(check: FailingCheck, answer: str | None) -> bool:
    """False for an empty, cut-off or garbled answer (`}`, `> 150`): it says nothing, so the question can be asked again."""
    text = (answer or "").strip()
    if not text:
        return False
    is_text = any(isinstance(parse_value(v)[1], str) for v in (check.expected, check.actual))
    return parse_value(text)[0] or (is_text and any(c.isalnum() for c in text))


def _is_equality(node: ast.AST) -> bool:
    test = getattr(node, "test", None)
    return (isinstance(node, ast.Assert) and isinstance(test, ast.Compare) and len(test.ops) == 1
            and isinstance(test.ops[0], ast.Eq))


def _recording_source(source: str, names: set[str], *, crashes: bool = False) -> str | None:
    """The test file with every equality assertion of the tests in `names` recording a mismatch instead of failing; with
    `crashes`, a call in their setup that crashes the program is recorded too (and still ends the test)."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None

    class Rewrite(ast.NodeTransformer):
        test = ""

        def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
            outer, self.test = self.test, self.test or (node.name if node.name in names else "")
            self.generic_visit(node)
            if crashes and self.test == node.name:
                node.body = [self.guarded(n) for n in node.body]
            self.test = outer
            return node

        def guarded(self, node: ast.stmt) -> ast.stmt:
            if not (isinstance(node, (ast.Expr, ast.Assign)) and any(isinstance(n, ast.Call) for n in ast.walk(node))
                    and not ast.unparse(node).startswith("__hivo")):
                return node
            guard = ast.parse(f"try:\n    pass\nexcept Exception as __hivo_e:\n"
                              f"    __import__({_CRASH_MODULE!r}).record({self.test!r}, {node.lineno}, __hivo_e)\n    raise").body[0]
            guard.body = [node]  # type: ignore[attr-defined]
            return guard

        def visit_Assert(self, node: ast.Assert) -> ast.AST | list[ast.stmt]:
            if not self.test or not _is_equality(node):
                return node
            left, right = ast.unparse(node.test.left), ast.unparse(node.test.comparators[0])  # type: ignore[attr-defined]
            return ast.parse(
                f"__hivo_l = {left}\n__hivo_r = {right}\n"
                "if not (__hivo_l == __hivo_r):\n"
                f"    with open({_RECORD_FILE!r}, 'a', encoding='utf-8') as __hivo_f:\n"
                f"        __hivo_f.write(__import__('json').dumps([{self.test!r}, {node.lineno}, {left!r}, "
                "repr(__hivo_l), repr(__hivo_r)]) + '\\n')\n").body

    return ast.unparse(ast.fix_missing_locations(Rewrite().visit(tree)))


def _loaded(node: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}


def _stored(node: ast.AST) -> set[str]:
    if isinstance(node, ast.FunctionDef):
        return {node.name}
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}


def _method_call(node: ast.AST) -> bool:
    return any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) for n in ast.walk(node))


def _without_expectation(node: ast.Assert) -> list[ast.stmt]:
    """An earlier assertion can change state (`assert stack.pop() == 1`): keep such calls, drop what they should give."""
    test = node.test.operand if isinstance(node.test, ast.UnaryOp) else node.test
    sides = [test.left, *test.comparators] if isinstance(test, ast.Compare) else [test]
    return [ast.Expr(side) for side in sides if _method_call(side)]


@dataclass(frozen=True)
class _Question:
    expression: str
    setup: str
    imports: str
    swapped: bool  # `assert expected == f(x)`: the code's value is on the right


def _question(source: str, name: str, line: int, *, crash: bool = False) -> _Question | None:
    """What to ask about the assertion at `line` of test `name`; None when a fair question cannot be built."""
    tree = ast.parse(source)
    test = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name), None)
    if test is None or any("parametrize" in ast.unparse(d) for d in test.decorator_list):
        return None
    target = next((n for n in test.body if n.lineno == line and (crash or _is_equality(n))), None)
    if target is None:  # inside a loop or a with block: the setup would miss variables
        return None
    left, right = ((target.value, ast.Constant(None)) if crash  # type: ignore[attr-defined]
                   else (target.test.left, target.test.comparators[0]))  # type: ignore[attr-defined]

    imported = [n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))]
    code_names = {a.arg for a in test.args.args}
    for node in imported:
        for alias in node.names:
            module = (getattr(node, "module", None) or alias.name).split(".")[0]
            if module not in ("pytest", OUTCOME_MODULE) and module not in sys.stdlib_module_names:
                code_names.add((alias.asname or alias.name).split(".")[0])

    context: list[ast.stmt] = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.Assign, ast.AnnAssign))
                               and not getattr(n, "name", "").startswith("test")]
    for node in test.body:
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue  # a docstring can state the value
        if (node.end_lineno or 0) < line and not isinstance(node, (ast.Import, ast.ImportFrom)):
            context += _without_expectation(node) if isinstance(node, ast.Assert) else [node]

    def from_code(side: ast.AST) -> bool:
        names, before = _loaded(side), set()
        while names != before:
            before = set(names)
            for node in context:
                if _stored(node) & names:
                    names |= _loaded(node)
        return bool(names & code_names)

    if from_code(left) == from_code(right):
        return None
    side = left if from_code(left) else right
    # Drop what only feeds the other side (`expected = 5`), so the test's value is not shown.
    needed, kept = _loaded(side), []
    for node in reversed(context):
        passive = isinstance(node, (ast.Assign, ast.AnnAssign)) and not _method_call(node) and not _loaded(node) & code_names
        helper = isinstance(node, ast.FunctionDef) and not node.decorator_list
        if (passive or helper) and not _stored(node) & needed:
            continue
        kept.append(ast.unparse(node))
        needed |= _loaded(node)
    return _Question(ast.unparse(side), "\n".join(reversed(kept)), "\n".join(ast.unparse(n) for n in imported),
                     swapped=side is right)


def test_name(test_id: str) -> str:
    return test_id.rsplit("::", 1)[-1].split("[", 1)[0]


test_name.__test__ = False  # type: ignore[attr-defined]  # not a pytest test


def failing_checks(workspace: Path, files: list[str], failing_tests: list[str], *,
                   timeout_s: float = ws.DEFAULT_TEST_TIMEOUT_S, max_checks: int = MAX_CHECKS,
                   extra: dict[str, str] | None = None, crashes: bool = False) -> tuple[list[FailingCheck], set[str]]:
    """(equality assertions of the failing tests that do not hold, names of tests that also fail in another way).

    Runs in a copy of the workspace, with the files of `extra` added. With `crashes`, a crash of the program in a test's
    setup is a check too: the call must complete. A test in the second set can still show a real bug but is never judged wrong."""
    names = {test_name(t) for t in failing_tests}
    tree = {**ws.read_tree(workspace), **(extra or {}), **({f"{_CRASH_MODULE}.py": _CRASH_FILE} if crashes else {})}
    places: dict[str, int] = {}
    found: list[FailingCheck] = []
    incomplete: set[str] = set()
    for rel in files:
        source = tree.get(rel)
        rewritten = _recording_source(source, names, crashes=crashes) if source is not None else None
        if source is None or rewritten is None:
            continue
        with tempfile.TemporaryDirectory(prefix="hivo_exp8_decide_", ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            ws.materialize({**tree, rel: rewritten}, root)
            result = ws.run_pytest(root, [rel], timeout_s=timeout_s)
            record = root / _RECORD_FILE
            rows = [json.loads(line) for line in record.read_text(encoding="utf-8").splitlines()] if record.exists() else []
        incomplete |= names if result.timed_out else {test_name(t) for t in result.failing_tests} & names
        per_test: dict[str, int] = {}
        for name, line, place, left, right in rows:
            question = _question(source, name, int(line), crash=right is None)
            if right is None:
                places[place] = places.get(place, 0) + 1
                incomplete.add(name)  # the rest of the test did not run
                if question is not None and places[place] <= MAX_SAME_CRASH and len(found) < max_checks:
                    found.append(FailingCheck(name, rel, int(line), question.expression, NO_EXCEPTION, left, question.setup,
                                              question.imports))
                continue
            if question is None or not all(parse_value(v)[0] and len(v) <= VALUE_CHARS for v in (left, right)) \
                    or per_test.get(name, 0) >= MAX_CHECKS_PER_TEST or len(found) >= max_checks:
                incomplete.add(name)
                continue
            per_test[name] = per_test.get(name, 0) + 1
            actual, expected = (right, left) if question.swapped else (left, right)
            found.append(FailingCheck(name, rel, int(line), question.expression, expected, actual, question.setup,
                                      question.imports))
    return found, incomplete


def verdict_for(check: FailingCheck, answer: str | None) -> str:
    """Compare the decider's value with the test's and the code's value (exact value and type)."""
    if not answer or not answer.strip():
        return UNDECIDED
    if check.expected == NO_EXCEPTION:
        name = answer.strip().strip("'\"`")
        return UNDECIDED if name.endswith(("Error", "Exception")) else CODE_WRONG
    ok, value = parse_value(answer)
    candidates = ([value] if ok else []) + [answer.strip().strip("'\"`")]  # a string is often given without quotes
    for candidate in candidates:
        for verdict, side in ((CODE_WRONG, check.expected), (TEST_WRONG, check.actual)):
            target = parse_value(side)[1]
            if type(candidate) is type(target) and candidate == target:
                return verdict
    return UNDECIDED


def decide_failures(workspace: Path, files: list[str], failing_tests: list[str],
                    ask: Callable[[FailingCheck], tuple[str | None, dict[str, Any]]], *,
                    timeout_s: float = ws.DEFAULT_TEST_TIMEOUT_S) -> dict[str, Any]:
    """Judge every failing worker-written test. `ask` returns (value, call record) for one check.

    A test is judged wrong only when all of its mismatches are: one real bug or one open question keeps it in the gate.
    """
    checks, incomplete = failing_checks(workspace, files, failing_tests, timeout_s=timeout_s)
    judged: list[dict[str, Any]] = []
    for check in checks:
        value, call = ask(check)
        judged.append({**check.to_dict(), "answer": value, "verdict": verdict_for(check, value), "call": call})
    tests: dict[str, str] = {}
    for test_id in failing_tests:
        verdicts = {j["verdict"] for j in judged if j["test"] == test_name(test_id)}
        tests[test_id] = (CODE_WRONG if CODE_WRONG in verdicts
                          else TEST_WRONG if verdicts == {TEST_WRONG} and test_name(test_id) not in incomplete
                          else UNDECIDED)
    return {"checks": judged, "tests": tests}


def decisions_text(decision: dict[str, Any]) -> str:
    """The decisions as facts for the replanner and the workers."""
    lines = ["Decisions about failing team tests (a local model worked out each value from the user request without seeing "
             "either value; the host compared):"]
    for item in decision.get("checks") or []:
        where = f"{item['test']} ({item['file']}, line {item['line']}): `{item['expression']}`"
        if item["verdict"] == CODE_WRONG:
            lines.append(f"- CODE wrong: {where} must be {item['expected']}, but the code gives {item['actual']}. Fix the code.")
        elif item["verdict"] == TEST_WRONG:
            lines.append(f"- TEST wrong: {where} must be {item['actual']} as the code gives, not {item['expected']}. "
                         "Correct the test; do not change the code for it.")
        else:
            lines.append(f"- Open: {where} is {item['actual']} in the code and {item['expected']} in the test.")
    for test_id, verdict in (decision.get("tests") or {}).items():
        if verdict == UNDECIDED and not any(c["test"] == test_name(test_id) and c["verdict"] == UNDECIDED
                                            for c in decision.get("checks") or []):
            lines.append(f"- Open: {test_id} fails in a way that was not judged.")
    return "\n".join(lines)

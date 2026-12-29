"""Tests written from the user request alone, to find rules the code misses although every test passes.

Runs often opened their gate with one to five rules of the request unmet: the rule was in the request, usually also in the
plan, but no test touched it (J62-J80). Tests written by a small model are often wrong themselves (J36-J37), so none is
trusted on its own:

  1. A local model reads the request and the signatures in the workspace (never the code) and writes a pytest file.
  2. The host runs it in a copy of the workspace. A test that agrees with the code proves nothing and is dropped.
  3. For every disagreement the decider (decider.py) works out the value again without seeing either value. Only when it
     arrives at the test's value is the difference a confirmed bug.

An expression that raises has the exception's name as its value, so required errors go through the same comparison. The
file never enters the workspace, and nothing here uses sealed material.
"""

from __future__ import annotations

import ast
import builtins
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

from . import workspace as ws
from .decider import NO_EXCEPTION, OUTCOME_MODULE, FailingCheck, failing_checks
from .worker import is_test_file

TESTS_FILE = "test_hivo_request.py"
MAX_CHECKS = 30
_OUTCOME = "value_or_exception_name"
# A raised exception equals the name of its class and of every base class, as in `pytest.raises`.
_OUTCOME_FILE = (f"{OUTCOME_MODULE}.py", f'''class _Raised(str):
    names = ()

    def __eq__(self, other):
        return other in self.names

    __hash__ = str.__hash__


def {_OUTCOME}(call):
    try:
        return call()
    except Exception as error:
        raised = _Raised(type(error).__name__)
        raised.names = tuple(c.__name__ for c in type(error).__mro__)
        return raised
''')
REQUEST_TEST_PROMPTS = {
    "q1": """You check whether a finished program does exactly what a request says. You see the request and the signatures of the program, not its code.

Write one pytest file that tests the program against the request. Go through the request sentence by sentence and cover every rule, most of all the ones a hurried programmer misses: values on a boundary, rounding, blank or all-space text, upper and lower case, zero and negative numbers, empty inputs, exact output formats, order, required errors, and rules that apply together.

- Write 15 to 25 short test functions, one rule each. The docstring quotes the part of the request that decides the test.
- Use small inputs that are easy to calculate. Put the calculation in a comment, then compare one result with the exact value the request requires: `assert expression == value`, with the value written as a plain literal.
- For a required error, put only the call that must fail inside `with pytest.raises(...)`.
- No loops, no parametrize, no mocks, no helper functions.
- Only test what the request states. Leave out anything it does not decide.

Answer with the file in one ```python block.

# Request
{request}

# Signatures
```python
{interfaces}
```
""",
}
# q2: q1 once per paragraph of the request, because one file of about 25 tests leaves rules of a long request out (J81).
REQUEST_TEST_PROMPTS["q2"] = (
    REQUEST_TEST_PROMPTS["q1"]
    .replace("Write one pytest file that tests the program against the request. Go through the request sentence by sentence and "
             "cover every rule,",
             "Write one pytest file that tests the program against one part of the request, given at the end. Go through that "
             "part sentence by sentence and cover every rule in it,")
    .replace("- Write 15 to 25 short test functions, one rule each.", "- Write 6 to 15 short test functions, one rule each.")
    .replace("# Signatures", "# The part to test\n{part}\n\n# Signatures"))
MIN_PART_CHARS = 250


def interfaces(files: dict[str, str]) -> str:
    """Module names with the signatures of their functions and classes, without any body."""
    parts: list[str] = []
    for rel in sorted(files):
        if not rel.endswith(".py") or is_test_file(rel):
            continue
        try:
            tree = ast.parse(files[rel])
        except (SyntaxError, ValueError):
            continue
        lines: list[str] = []
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                lines.append(_signature(node))
            elif isinstance(node, ast.ClassDef):
                body = [_signature(n) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) else ast.unparse(n)
                        for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.AnnAssign))]
                head = "".join(f"@{ast.unparse(d)}\n" for d in node.decorator_list)
                bases = ", ".join(ast.unparse(b) for b in node.bases)
                lines.append(f"{head}class {node.name}{f'({bases})' if bases else ''}:\n"
                             + "\n".join("    " + line for line in body or ["..."]))
        parts.append(f"# {rel}\n" + "\n".join(lines))
    return "\n\n".join(parts)


def _signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    returns = f" -> {ast.unparse(node.returns)}" if node.returns else ""
    return f"def {node.name}({ast.unparse(node.args)}){returns}: ..."


def request_parts(request: str) -> list[str]:
    """The paragraphs of the request; one shorter than MIN_PART_CHARS joins the next."""
    parts: list[str] = []
    for paragraph in (p.strip() for p in re.split(r"\n\s*\n", request)):
        if parts and len(parts[-1]) < MIN_PART_CHARS:
            parts[-1] += "\n\n" + paragraph
        elif paragraph:
            parts.append(paragraph)
    if len(parts) > 1 and len(parts[-1]) < MIN_PART_CHARS:
        last = parts.pop()
        parts[-1] += "\n\n" + last
    return parts or [request]


def request_test_messages(request: str, files: dict[str, str], *, version: str = "q1") -> list[list[dict[str, Any]]]:
    """One conversation per file to write: the whole request (q1) or each of its parts (q2)."""
    parts = request_parts(request) if version == "q2" else [request]
    template = REQUEST_TEST_PROMPTS[version].replace("{interfaces}", interfaces(files))
    return [[{"role": "user", "content": template.replace("{request}", request).replace("{part}", part)}] for part in parts]


def _outcome_of(node: ast.expr) -> ast.expr:
    return ast.Call(ast.Name(_OUTCOME, ast.Load()), [ast.Lambda(ast.arguments([], [], None, [], [], None, []), node)], [])


def _is_plain(node: ast.expr) -> bool:
    return not any(isinstance(n, (ast.Name, ast.Call, ast.Attribute)) for n in ast.walk(node))


class _AsComparisons(ast.NodeTransformer):
    """Every assertion and `pytest.raises` block becomes `assert value_or_exception_name(lambda: ...) == value`."""

    def visit_Assert(self, node: ast.Assert) -> ast.AST:
        test, wanted = node.test, True
        if isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], (ast.Eq, ast.Is)):
            left, right = test.left, test.comparators[0]
            if isinstance(test.ops[0], ast.Eq) or isinstance(right, ast.Constant):
                sides = [side if _is_plain(side) else _outcome_of(side) for side in (left, right)]
                return ast.Assert(ast.Compare(sides[0], [ast.Eq()], [sides[1]]), None)
        while isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
            test, wanted = test.operand, not wanted
        truth = ast.Call(ast.Name("bool", ast.Load()), [test], [])
        return ast.Assert(ast.Compare(_outcome_of(truth), [ast.Eq()], [ast.Constant(wanted)]), None)

    def visit_With(self, node: ast.With) -> ast.AST | list[ast.stmt]:
        call = node.items[0].context_expr
        last = node.body[-1]
        if not (len(node.items) == 1 and isinstance(call, ast.Call) and ast.unparse(call.func) in ("pytest.raises", "raises")
                and call.args and isinstance(call.args[0], (ast.Name, ast.Attribute))
                and isinstance(last, (ast.Expr, ast.Assign))):
            return self.generic_visit(node)
        name = ast.unparse(call.args[0]).rsplit(".", 1)[-1]
        return [*node.body[:-1], ast.Assert(ast.Compare(_outcome_of(last.value), [ast.Eq()], [ast.Constant(name)]), None)]


def request_tests_source(answer: str) -> tuple[str | None, list[str]]:
    """(the written file in comparable form, its test names) of a model answer; (None, []) when it holds no usable file."""
    blocks = re.findall(r"```(?:python|py)?[ \t]*\r?\n(.*?)(?:```|\Z)", answer or "", re.S)
    for block in sorted(blocks or [answer or ""], key=len, reverse=True):
        try:
            tree = ast.parse(block)
        except (SyntaxError, ValueError):
            tree = _complete_tests(block)
        names = [n.name for n in tree.body if isinstance(n, ast.FunctionDef) and n.name.startswith("test")] if tree else []
        if tree is None or not names:
            continue
        imports = [n for n in tree.body if isinstance(n, ast.ImportFrom) and n.module == "__future__"]
        rest = [n for n in tree.body if n not in imports]
        helper = ast.parse(f"from {OUTCOME_MODULE} import {_OUTCOME}").body
        tree = _AsComparisons().visit(ast.Module([*imports, *helper, *rest], []))
        return ast.unparse(ast.fix_missing_locations(tree)) + "\n", names
    return None, []


def _complete_tests(block: str) -> ast.Module | None:
    """The part of a file before its first broken test (an answer can stop at its output limit)."""
    starts = [m.start() for m in re.finditer(r"^def test", block, re.M)]
    for end in reversed(starts):
        try:
            return ast.parse(block[:end])
        except (SyntaxError, ValueError):
            continue
    return None


def disagreements(workspace: Path, source: str, names: list[str], *,
                  timeout_s: float = ws.DEFAULT_TEST_TIMEOUT_S) -> list[FailingCheck]:
    """Every comparison of the written tests that the workspace's code does not meet, as blind decider questions."""
    checks, _ = failing_checks(workspace, [TESTS_FILE], names, timeout_s=timeout_s, max_checks=MAX_CHECKS, crashes=True,
                               extra={TESTS_FILE: source, _OUTCOME_FILE[0]: _OUTCOME_FILE[1]})
    # A crash is asked like every other check, so the form of the question does not hint at it.
    return [replace(c, expression=ast.unparse(_outcome_of(ast.parse(c.expression, mode="eval").body)),
                    imports=c.imports) if c.expected == NO_EXCEPTION else c for c in checks]


def rules(source: str) -> dict[str, str]:
    """Test name -> the part of the request it quotes."""
    return {n.name: " ".join((ast.get_docstring(n) or "").split()) for n in ast.parse(source).body
            if isinstance(n, ast.FunctionDef)}


def _said(value: str, verbs: tuple[str, str]) -> str:
    if value == NO_EXCEPTION:
        return "complete without an exception"
    text = value.strip("'\"")
    known = getattr(builtins, text, None)
    is_error = text.endswith(("Error", "Exception")) or (isinstance(known, type) and issubclass(known, BaseException))
    return f"{verbs[1]} {text}" if is_error else f"{verbs[0]} {value}"


def readable(check: dict[str, Any]) -> dict[str, str]:
    """A confirmed difference in plain words, without the host's helper: {"expression", "required", "found", "setup"}."""
    node = ast.parse(check["expression"], mode="eval").body
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == _OUTCOME:
        node = node.args[0].body  # type: ignore[attr-defined]
    imports = [line for line in check["imports"].splitlines() if OUTCOME_MODULE not in line and line != "import pytest"]
    setup = re.sub(rf"{_OUTCOME}\(lambda: (.*)\)$", r"\1", check["setup"], flags=re.M)
    return {"expression": ast.unparse(node), "required": _said(check["expected"], ("be", "raise")),
            "found": _said(check["actual"], ("gives", "raises")), "setup": "\n".join([*imports, setup]).strip()}


def confirmed_text(bugs: list[dict[str, Any]]) -> str:
    """Confirmed differences as facts for the replanner and the workers."""
    lines = ["Rules of the user request that the code does not meet (a local model wrote tests from the request alone; a second "
             "answer, given without seeing the first, required the same value):"]
    for bug in bugs:
        said = readable(bug)
        lines.append(f"- {said['expression']!s} must {said['required']}, but the code {said['found']}."
                     + (f" Rule: {bug['rule']}" if bug.get("rule") else ""))
    return "\n".join(lines)


__all__ = ["REQUEST_TEST_PROMPTS", "TESTS_FILE", "confirmed_text", "disagreements", "interfaces", "readable",
           "request_parts", "request_test_messages", "request_tests_source", "rules"]

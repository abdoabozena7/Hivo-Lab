"""Local diagnosis step: which line of the program makes a given test fail, and which rule of the request does it break?

A stuck worker re-sends identical code even with the failing values in front of it (J84): it can write the fix but does not
find the fault. gpt-oss Low reads the failing given tests, the values at the failing line and the program, and names the
faulty line in words. It writes no code: a fix written by the planner's model could not count as the workers' result. The
host keeps only causes that name a line of code which can have run, and hands them to a worker as part of the fix brief.

Only public material is used: the request, the given tests' public result and the workspace.
"""

from __future__ import annotations

import ast
import json
import re
from typing import Any

from .attribution import is_test_file

MAX_CAUSES = 4
TEXT_CHARS = 600

DIAGNOSIS_PROMPT = """The program below does not do what the request says: tests that are known to be correct fail. Find the cause of each failure in the program.

Work backwards from the failure. For a wrong value, calculate by hand what each step of the function gives for the test's input and find the first step that differs from the request. For an exception, find the condition that led to it and check it piece by piece against the actual values; the lines after the point where the program stopped did not run, so they are not the cause. Several failures can have one cause; report each cause once.

For each cause give:
- file: the program file that contains the fault
- line: the number of the faulty line in that file
- rule: the sentence of the request that it breaks, copied from the request
- wrong: what this line does with the test's input and why that is wrong
- needed: what it has to do instead, described in words. Do not write code.

Describe patterns in words and never write a backslash.

# Request
{request}

# Failing tests
{failures}

# Program
{program}"""

DIAGNOSIS_SCHEMA = {
    "type": "object", "required": ["causes"], "properties": {"causes": {"type": "array", "items": {
        "type": "object", "required": ["file", "line", "rule", "wrong", "needed"],
        "properties": {"file": {"type": "string"}, "line": {"type": "integer"},
                       **{k: {"type": "string"} for k in ("rule", "wrong", "needed")}}}}}}


def program_files(files: dict[str, str]) -> dict[str, str]:
    return {rel: text for rel, text in sorted(files.items()) if rel.endswith(".py") and not is_test_file(rel)}


def diagnosis_messages(request: str, files: dict[str, str], failures: str) -> list[dict[str, Any]]:
    program = "\n\n".join(f"## {rel}\n```python\n{_numbered(text)}\n```" for rel, text in program_files(files).items())
    content = (DIAGNOSIS_PROMPT.replace("{failures}", failures).replace("{program}", program).replace("{request}", request))
    return [{"role": "user", "content": content}]


def _numbered(text: str) -> str:
    return "\n".join(f"{n:3}| {line}" for n, line in enumerate(text.rstrip().splitlines(), 1))


def _never_ran(source: str, line: int, stopped: list[int]) -> bool:
    """`line` comes after a point where the program stopped, in the same function and outside its loops."""
    try:
        functions = [n for n in ast.walk(ast.parse(source)) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    except (SyntaxError, ValueError):
        return False
    for function in functions:
        inside = [s for s in stopped if function.lineno <= s < line <= (function.end_lineno or 0)]
        loops = [n for n in ast.walk(function) if isinstance(n, (ast.For, ast.While, ast.AsyncFor))]
        if any(not any(n.lineno <= s <= (n.end_lineno or 0) for n in loops) for s in inside):
            return True
    return False


def _same_line(text: str) -> str:
    return " ".join(text.split())


CODE_REMOVED = "[code removed]"
_CODE = re.compile(r"""```.*?(?:```|$)                                   # a block
    | `[^`]*`                                                         # inline code
    | \b[rbf]'[^'\n]*' | \b[rbf]"[^"\n]*"                             # a prefixed literal
    | [A-Za-z_][\w.]*\((?:[^()\n]|\((?:[^()\n]|\([^()\n]*\))*\))*\)    # a call
    | [A-Za-z_][\w.\[\]]*\s*[-+*/]?=(?!=)\s*[^\n]*?(?=[,.;)](?:\s|$)|$)   # an assignment
    | \breturn\s+[^\n]*?(?=[,.;)](?:\s|$)|$)
    | \S*(?:\\|\{\d+(?:,\d*)?\})\S*                                   # a regular expression
    """, re.DOTALL | re.VERBOSE)


def words_only(text: str, known: str) -> str:
    """`text` with every piece of code replaced by a mark, unless it is a name, a plain value, a call with plain values or
    a quote from `known` (the request, the tests and the program). The fix has to be the worker's own."""
    known = _same_line(known)

    def allowed(piece: str) -> bool:
        piece = _same_line(piece)
        if not piece or piece in known or piece.replace(".", "").isidentifier() or piece.endswith("(s)"):
            return True
        if piece.startswith("return ") and not any(c in piece for c in "()[]=+*/%<>"):
            return True  # prose: "return the date that was counted"
        try:
            node = ast.parse(piece, mode="eval").body
        except (SyntaxError, ValueError, MemoryError, RecursionError):
            return not any(c.isalnum() for c in piece)  # a symbol such as `*`
        plain = lambda n: isinstance(n, ast.Constant) and len(str(n.value)) <= 12  # noqa: E731
        named = isinstance(node, ast.Call) and ast.unparse(node.func).replace(".", "").isidentifier()  # not a chain of calls
        return plain(node) or (named and not node.keywords and all(plain(a) for a in node.args))

    def check(match: re.Match[str]) -> str:
        piece = match.group(0)
        inner = piece[1:-1] if piece.startswith("`") and not piece.startswith("```") else piece
        return piece if not piece.startswith("```") and allowed(inner) else CODE_REMOVED

    return _CODE.sub(check, text).strip()


def parse_diagnosis(content: str, files: dict[str, str], known: str = "",
                    values: dict[str, dict[str, Any]] | None = None) -> tuple[list[dict[str, Any]], int]:
    """(usable causes, number of dropped ones). A cause must name a line of code of a program file; a line after the point
    where every failing test stopped in that function never ran and cannot be the cause. `known`: the request and the
    failures, which the descriptions may quote besides the program. `values`: where each failing test stopped."""
    try:
        found = json.loads(content)["causes"]
    except (ValueError, KeyError, TypeError):
        return [], 0
    program, kept, dropped = program_files(files), [], 0
    known = "\n".join([known, *program.values()])
    for item in found if isinstance(found, list) else []:
        if not isinstance(item, dict) or not all(isinstance(item.get(k), str) for k in ("file", "wrong", "needed")) \
                or type(item.get("line")) is not int:
            dropped += 1
            continue
        file = item["file"].strip().replace("\\", "/").removeprefix("./")
        number, lines = item["line"], program.get(file, "").splitlines()
        code = lines[number - 1].strip() if 1 <= number <= len(lines) else ""
        stopped = [v["line"] for v in (values or {}).values() if v["file"] == file]
        if not code or code.startswith("#") or len(kept) >= MAX_CAUSES or _never_ran(program[file], number, stopped):
            dropped += 1
            continue
        kept.append({"file": file, "line_number": number, "line": code,
                     "rule": str(item.get("rule") or "").strip()[:TEXT_CHARS],
                     **{k: words_only(item[k].strip(), known)[:TEXT_CHARS] for k in ("wrong", "needed")}})
    return kept, dropped


def diagnosis_text(causes: list[dict[str, Any]]) -> str:
    """The causes for the worker and the replanner, labelled as a judgement that can be wrong."""
    if not causes:
        return ""
    parts = ["Diagnosis (a second local model read the program; it is usually right, but check it against the request):"]
    for n, item in enumerate(causes, 1):
        parts.append(f"{n}. {item['file']}, line {item['line_number']}: `{item['line']}`"
                     + (f"\n   Wrong: {item['wrong']}" if item["wrong"] else "")
                     + (f"\n   Needed: {item['needed']}" if item["needed"] else "")
                     + (f"\n   Rule in the request: \"{item['rule']}\"" if item["rule"] else ""))
    return "\n".join(parts)


__all__ = ["DIAGNOSIS_SCHEMA", "diagnosis_messages", "diagnosis_text", "parse_diagnosis", "program_files"]

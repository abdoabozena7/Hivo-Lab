"""Host-side attribution of failing tests to the workspace files they use (no model involved).

For each failing test id, the files are the workspace modules that the test function (plus test-file helpers and
fixtures it calls) references through the test file's imports, together with workspace files that appear as frames
in that test's traceback. Test files are never returned. This answers "which files does this failing test use",
not "where is the bug"; workers use it to tell failures in their own files from failures in other owners' files.
"""

from __future__ import annotations

import ast
import re
import warnings
from pathlib import Path
from typing import Iterable

from . import workspace as ws

_SECTION_RE = re.compile(r"^_{3,} (?P<name>.+?) _{3,}$")
_FRAME_RE = re.compile(r"^(?P<path>[^\s:][^:]*?\.py):(?P<line>\d+): in ")
_HELPER_DEPTH = 3


def is_test_file(rel: str) -> bool:
    name = rel.rsplit("/", 1)[-1]
    return (name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py"
            or rel.split("/", 1)[0] == "tests")


def module_index(paths: Iterable[str]) -> dict[str, str]:
    """Dotted module name -> relative path for every Python file."""
    index: dict[str, str] = {}
    for rel in paths:
        if not rel.endswith(".py"):
            continue
        module = rel[:-3].replace("/", ".")
        if module.endswith(".__init__"):
            module = module[: -len(".__init__")]
        index[module] = rel
    return index


def _locate(test_id: str, index: dict[str, str]) -> tuple[str, str | None, str] | None:
    """(test file, class or None, function) for a junit-style `module.Class::name` or a pytest node id."""
    test_id = test_id.split(" (", 1)[0].strip()
    head, sep, name = test_id.rpartition("::")
    if not sep or not head:
        return None
    name = name.split("[", 1)[0]
    if ".py" in head:
        path_part, _, rest = head.partition(".py")
        rel = path_part.replace("\\", "/") + ".py"
        cls = rest.strip(".:").replace("::", ".") or None
        return rel, cls, name
    parts = head.replace("::", ".").split(".")
    for cut in range(len(parts), 0, -1):
        module = ".".join(parts[:cut])
        if module in index:
            return index[module], ".".join(parts[cut:]) or None, name
    return None


def _imports(tree: ast.Module) -> tuple[dict[str, str], dict[str, str]]:
    """(name imported with `from M import name` -> M, local module alias -> dotted module)."""
    names: dict[str, str] = {}
    modules: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            for alias in node.names:
                names[alias.asname or alias.name] = node.module
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    modules[alias.asname] = alias.name
                else:
                    top = alias.name.split(".", 1)[0]
                    modules[top] = top
    return names, modules


def _referenced(node: ast.AST) -> set[str]:
    found: set[str] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Name):
            found.add(child.id)
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        found.update(arg.arg for arg in node.args.args)  # fixtures defined in the same file
    return found


def _find_function(tree: ast.Module, cls: str | None, name: str) -> ast.AST | None:
    body = tree.body
    if cls:
        for part in cls.split("."):
            match = next((n for n in body if isinstance(n, ast.ClassDef) and n.name == part), None)
            if match is None:
                return None
            body = match.body
    return next((n for n in body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name), None)


def _names_used(tree: ast.Module, function: ast.AST) -> set[str]:
    """Names the test uses, following module-level helpers and fixtures of the same file a few levels deep."""
    helpers = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
    used = _referenced(function)
    frontier = [n for n in used if n in helpers]
    seen: set[str] = set()
    for _ in range(_HELPER_DEPTH):
        nxt: list[str] = []
        for name in frontier:
            if name in seen:
                continue
            seen.add(name)
            more = _referenced(helpers[name])
            used |= more
            nxt.extend(n for n in more if n in helpers and n not in seen)
        frontier = nxt
    return used


def _files_from_source(source: str, cls: str | None, name: str, index: dict[str, str]) -> set[str]:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return set()
    function = _find_function(tree, cls, name)
    if function is None:
        return set()
    names, modules = _imports(tree)
    files: set[str] = set()
    for used in _names_used(tree, function):
        if used in names:
            module = names[used]
            target = index.get(f"{module}.{used}") or index.get(module)  # `from pkg import mod` imports a module
        elif used in modules:
            target = index.get(modules[used])
        else:
            target = None
        if target:
            files.add(target)
    return files


def _sections(output: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in (output or "").replace("\r\n", "\n").split("\n"):
        header = _SECTION_RE.match(line)
        if header is not None:
            current = sections.setdefault(header.group("name").strip(), [])
        elif line.startswith(("=====", "!!!!!")):
            current = None
        elif current is not None:
            current.append(line)
    return sections


def _files_from_traceback(lines: list[str], known: set[str]) -> set[str]:
    files: set[str] = set()
    for line in lines:
        match = _FRAME_RE.match(line)
        if match:
            rel = match.group("path").replace("\\", "/")
            if rel in known:
                files.add(rel)
    return files


def attribute_failures(root: Path, failing_tests: Iterable[str], output: str = "") -> dict[str, list[str]]:
    """Failing test id -> sorted non-test workspace files the test uses (empty when nothing could be found)."""
    paths = sorted(ws.snapshot(root))
    known = set(paths)
    index = module_index(paths)
    sections = _sections(output)
    sources: dict[str, str] = {}
    result: dict[str, list[str]] = {}
    for test_id in failing_tests:
        located = _locate(str(test_id), index)
        files: set[str] = set()
        if located is not None:
            rel, cls, name = located
            if rel in known:
                if rel not in sources:
                    try:
                        sources[rel] = (Path(root) / rel).read_text(encoding="utf-8")
                    except (OSError, UnicodeDecodeError):
                        sources[rel] = ""
                files |= _files_from_source(sources[rel], cls, name, index)
            titles = {name, f"{cls}.{name}" if cls else name}
            for title, lines in sections.items():
                if title.split("[", 1)[0] in titles:
                    files |= _files_from_traceback(lines, known)
        result[str(test_id)] = sorted(f for f in files if not is_test_file(f))
        if located is None:  # e.g. a collection error ("ERROR collecting test_x.py"): use its traceback frames
            key = str(test_id).split(" (", 1)[0].strip()
            for title, lines in sections.items():
                if key and key in title:
                    files |= _files_from_traceback(lines, known)
            result[str(test_id)] = sorted(f for f in files if not is_test_file(f))
    return result

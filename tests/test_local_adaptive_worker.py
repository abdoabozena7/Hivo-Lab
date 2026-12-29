"""Tests for the Experiment 8 plain-text worker (scripted chat_fn, sandboxed workspaces, no model calls)."""

from __future__ import annotations

import json
import threading
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any, Iterator

import pytest

from experiments.local_adaptive import transport
from experiments.local_adaptive import workspace as ws
from experiments.local_adaptive.attribution import attribute_failures
from experiments.local_adaptive.types import (
    SANDBOX_ROOT,
    Assignment,
    RoleConfig,
    WorkerSessionResult,
    canonical_json,
    sha256_text,
)
from experiments.local_adaptive.types import TestRunSummary as RunSummary
from experiments.local_adaptive.worker import (
    NO_PROGRESS_NOTE,
    WORKER_SYSTEM_PROMPTS,
    WorkerSettings,
    build_initial_user_message,
    extract_failure_details,
    parse_actions,
    run_worker_session,
    system_prompt_key,
    system_prompt_text,
)

TEST_ROOT = SANDBOX_ROOT / "_pytest_worker"
MODEL = "qwen2.5-coder:7b"
REQUEST = "Implement calc.add(a, b) so that it returns the sum of a and b."
CALC_STUB = "def add(a, b):\n    raise NotImplementedError\n"
CALC_GOOD = "def add(a, b):\n    return a + b\n"
CALC_TEST = "from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n"
PROTECTED = ("tests/test_calc.py",)
ASSIGNMENT = Assignment(index=1, heading="Implement add", brief="Write calc.add and check it with the public tests.")
# Measured runs used these texts; w1 must stay byte-identical (prompt and initial message) for reproducibility.
W1_SHA256 = "ff9d3ad09e8391d6a69427e724490cdf7cff11fdf42e11760995892806f5b725"
W1_DELEGATE_SHA256 = "57a88defaab29fa515da9ce2566f715f328d6ada9c4469ff0ac9107e1e270fe8"
W1_MESSAGE_SHA256 = "6aa123373aba3abf74e0eac2225d47572e930f21e0c04253d7b6e5c93552e8f6"
W2_SHA256 = "e7c2c018c5f7b434d8f4af929bc2bcbfdfaf5b95979f9758aad9b93aec54c7f7"
W2_DELEGATE_SHA256 = "d4f7c1f64be0b1c07c5b84320173d1b5a5678354adf9cf0c0da19e4eadd49eff"
TESTING_RULES = (
    "Testing rules:\n"
    "- Protected files are correct and never change; if a test fails, look for the cause in the code you are "
    "allowed to change.\n"
    "- Before DONE, run the tests; if a failure is caused by code you own, fix it first."
)
DONE_CHECK_FAILING = (
    "The last test run still fails: tests.test_calc::test_add. If any failure comes from code you are allowed to "
    "change, fix it now. If every remaining failure belongs to another assignment, reply DONE again and name the "
    "responsible assignment in your note."
)
TEAM = [
    {"index": 1, "heading": "RepoScan", "state": "done", "status": "done", "changed_files": ["a.py"]},
    {"index": 2, "heading": "NDJSONParser", "state": "current", "status": None, "changed_files": []},
    {"index": 3, "heading": "KVParser", "state": "pending", "status": None, "changed_files": []},
]

# Real pytest 8.4 output captured through workspace.run_pytest (-q --tb=short -rf); the temp path is anonymized.
TB_SHORT_SAMPLE = r"""FFFF                                                                     [100%]
================================== FAILURES ===================================
_________________________________ test_resume _________________________________
tests\test_importer.py:7: in test_resume
    assert result == {"imported": 2, "skipped": 0, "resumed_from": 2}
E   AssertionError: assert {'imported': ... 'skipped': 2} == {'imported': ... 'skipped': 0}
E     
E     Omitting 2 identical items, use -vv to show
E     Differing items:
E     {'skipped': 2} != {'skipped': 0}
E     Use -v to get more diff
_________________________________ test_parse __________________________________
tests\test_importer.py:11: in test_parse
    assert parse('a=1') == {'a': '1'}
           ^^^^^^^^^^^^
importer.py:7: in parse
    raise NotImplementedError('parse is missing')
E   NotImplementedError: parse is missing
_______________________________ test_param[1-2] _______________________________
tests\test_importer.py:16: in test_param
    assert value + 2 == expected
E   assert (1 + 2) == 2
_____________________________ TestGroup.test_list _____________________________
tests\test_importer.py:29: in test_list
    assert [1, 2, 3] == [1, 2, 4], 'lists differ'
E   AssertionError: lists differ
E   assert [1, 2, 3] == [1, 2, 4]
E     
E     At index 2 diff: 3 != 4
E     Use -v to get more diff
- generated xml file: C:\Users\me\AppData\Local\Temp\hivo_exp8_junit_op8lil96\junit.xml -
=========================== short test summary info ===========================
FAILED tests/test_importer.py::test_resume - AssertionError: assert {'importe...
FAILED tests/test_importer.py::test_parse - NotImplementedError: parse is mis...
FAILED tests/test_importer.py::test_param[1-2] - assert (1 + 2) == 2
FAILED tests/test_importer.py::TestGroup::test_list - AssertionError: lists d...
4 failed in 0.24s"""

TB_SHORT_COLLECTION_SAMPLE = r"""
=================================== ERRORS ====================================
____________________ ERROR collecting tests/test_broken.py ____________________
ImportError while importing test module 'D:\work\sandbox\run1\workspace\tests\test_broken.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
C:\Python313\Lib\importlib\__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
tests\test_broken.py:1: in <module>
    from importer import missing_name
E   ImportError: cannot import name 'missing_name' from 'importer' (D:\work\sandbox\run1\workspace\importer.py)
- generated xml file: C:\Users\me\AppData\Local\Temp\hivo_exp8_junit_gvj_6804\junit.xml -
!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
1 error in 0.48s"""

# Real pytest 8.4 output with --tb=long (the format that marks the failing line with ">").
TB_LONG_SAMPLE = r"""F                                                                        [100%]
================================== FAILURES ===================================
_________________________________ test_resume _________________________________

    def test_resume():
        result = run([1, 2, 3, 4], 2)
>       assert result == {'imported': 2, 'skipped': 0}
E       AssertionError: assert {'imported': 2, 'skipped': 2} == {'imported': 2, 'skipped': 0}
E         
E         Omitting 1 identical items, use -vv to show
E         Differing items:
E         {'skipped': 2} != {'skipped': 0}
E         Use -v to get more diff

tests\test_importer.py:6: AssertionError
=========================== short test summary info ===========================
FAILED tests/test_importer.py::test_resume - AssertionError: assert {'importe...
1 failed in 0.16s"""


def worker_cfg(**overrides: Any) -> RoleConfig:
    return RoleConfig(role="worker", model=MODEL, **overrides)


def reply(content: str = "", stop_class: str = "stop", *, prompt: int = 100, out: int = 20) -> transport.StreamResult:
    answered = stop_class in ("stop", "length")
    return transport.StreamResult(
        ok=answered, role="worker", model=MODEL, stop_class=stop_class, content=content,
        done_reason=stop_class if answered else None,
        prompt_eval_count=prompt if answered else None, eval_count=out if answered else None,
        wall_ms=12.5, effective_request={"model": MODEL, "role": "worker"},
        error=None if answered else f"simulated {stop_class}",
    )


def write_reply(path: str, content: str, after: str = "") -> str:
    return f"WRITE {path}\n```python\n{content}```" + (f"\n{after}" if after else "")


class ScriptedChat:
    """Stands in for transport.stream_chat: returns scripted replies and records every request."""

    def __init__(self, *replies: str | transport.StreamResult) -> None:
        self.replies = list(replies)
        self.calls: list[dict[str, Any]] = []

    def __call__(self, cfg: RoleConfig, messages: list[dict[str, Any]], *, cancel_event: threading.Event | None = None,
                 **kwargs: Any) -> transport.StreamResult:
        assert not kwargs, kwargs
        self.calls.append({"cfg": cfg, "messages": [dict(m) for m in messages], "cancel_event": cancel_event})
        assert self.replies, "the worker requested more replies than were scripted"
        item = self.replies.pop(0)
        return item if isinstance(item, transport.StreamResult) else reply(item)

    def observation(self, call_index: int) -> str:
        """The latest host message the model saw in call `call_index`."""
        return self.calls[call_index]["messages"][-1]["content"]


@pytest.fixture
def repo() -> Iterator[Path]:
    root = ws.new_workspace(f"worker_{uuid.uuid4().hex[:12]}", root=TEST_ROOT)
    ws.materialize({"calc.py": CALC_STUB, "tests/test_calc.py": CALC_TEST}, root, protected=PROTECTED)
    yield root
    ws.remove_tree(root.parent)
    try:
        TEST_ROOT.rmdir()
    except OSError:
        pass


@pytest.fixture
def fake_pytest(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Replace the pytest subprocess with a quick check of calc.py; records the targets of each run."""
    targets_seen: list[Any] = []

    def fake(root: Path, targets: list[str] | None = None, *, timeout_s: float = 180.0) -> RunSummary:
        targets_seen.append(targets)
        if "return a + b" in (root / "calc.py").read_text(encoding="utf-8"):
            return RunSummary(passed=1, collected=1, exit_code=0, output_excerpt="1 passed in 0.01s")
        return RunSummary(failed=1, collected=1, exit_code=1, failing_tests=["tests.test_calc::test_add"],
                          output_excerpt="E   NotImplementedError\n- generated xml file: C:\\x\\junit.xml -\n1 failed")

    monkeypatch.setattr(ws, "run_pytest", fake)
    return targets_seen


def run(repo: Path, chat: Any, **overrides: Any) -> WorkerSessionResult:
    params: dict[str, Any] = dict(
        session_id="w-1", cfg=worker_cfg(), workspace=repo, request=REQUEST, assignment=ASSIGNMENT,
        handoffs=[], protected_paths=PROTECTED, chat_fn=chat,
    )
    params.update(overrides)
    return run_worker_session(**params)


def read_records(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_write_run_tests_done_end_to_end(repo: Path) -> None:
    cfg = worker_cfg()
    chat = ScriptedChat(
        "WRITE `calc.py`\n```python\n" + CALC_GOOD + "```",
        reply("RUN_TESTS", prompt=150, out=5),
        reply("DONE: implemented add; the public test passes", prompt=200, out=10),
    )
    result = run(repo, chat, cfg=cfg, model_digest="sha256:abc")

    assert result.status == "done" and result.turns_used == 3 and result.max_turns == 30
    assert all(call["cfg"] is cfg for call in chat.calls)
    assert (result.model, result.model_digest, result.assignment_index, result.heading) == (MODEL, "sha256:abc", 1, "Implement add")
    assert (repo / "calc.py").read_text(encoding="utf-8") == CALC_GOOD
    assert result.files_written == ["calc.py"] and result.changed_files == ["calc.py"]
    assert set(result.diffs) == {"calc.py"} and "+    return a + b" in result.diffs["calc.py"]
    assert result.tests_run == 1 and result.last_test_result is not None
    assert result.last_test_result["all_passed"] and result.last_test_result["passed"] == 1
    assert "RUN_TESTS: 1 passed, 0 failed, 0 errors. All tests passed." in chat.observation(2)
    assert result.handoff_note == "implemented add; the public test passes"
    assert (result.input_tokens, result.output_tokens) == (450, 35)
    assert [(a["turn"], a["kind"], a["ok"]) for a in result.actions] == [(1, "write", True), (2, "run_tests", True), (3, "done", True)]
    first = chat.calls[0]["messages"]
    assert len(first) == 2 and first[0] == {"role": "system", "content": WORKER_SYSTEM_PROMPTS["w1"]}
    assert REQUEST in first[1]["content"] and "## Implement add\nWrite calc.add" in first[1]["content"]
    assert result.errors == [] and result.system_prompt_version == "w1"


def test_unavailable_test_runner_pauses_the_session_as_a_tooling_error(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ws, "run_pytest", lambda root, targets=None, *, timeout_s=180.0: RunSummary(
        exit_code=97, runner_error="HIVO_TEST_RUNNER_UNAVAILABLE: No module named 'pytest'"))
    chat = ScriptedChat(write_reply("calc.py", CALC_GOOD, after="RUN_TESTS\nDONE: finished"))
    result = run(repo, chat)

    assert result.status == "tooling_error" and result.turns_used == 1 and len(chat.calls) == 1
    assert [(a["kind"], a["ok"]) for a in result.actions] == [("write", True), ("run_tests", False)]  # DONE not run
    assert result.tests_run == 0 and result.last_test_result is None and result.handoff_note is None
    assert any("test runner unavailable" in error for error in result.errors)


def test_multi_action_reply_executes_in_order(repo: Path) -> None:
    chat = ScriptedChat(
        "I will now update the file.\nWRITE calc.py\n```\n" + CALC_GOOD + "```\nRUN_TESTS",
        write_reply("calc.py", CALC_GOOD + "# checked\n", after="DONE: added a note"),
    )
    result = run(repo, chat)

    assert result.status == "done" and result.turns_used == 2
    assert [(a["turn"], a["kind"]) for a in result.actions] == [(1, "write"), (1, "run_tests"), (2, "write"), (2, "done")]
    observation = chat.observation(1)
    assert observation.index("WRITE calc.py: saved (2 lines)") < observation.index("RUN_TESTS: 1 passed")
    assert result.handoff_note == "added a note" and result.tests_run == 1


def test_syntax_error_write_is_rejected_and_same_reply_done_is_deferred(repo: Path) -> None:
    chat = ScriptedChat(write_reply("calc.py", "def add(a, b)\n    return a + b\n", after="DONE: fixed add"),
                        "DONE: nothing changed after all")
    result = run(repo, chat)

    observation = chat.observation(1)
    assert "Rejected: SyntaxError at line 1:" in observation and "The file was not changed." in observation
    assert "DONE was not accepted" in observation
    assert (repo / "calc.py").read_text(encoding="utf-8") == CALC_STUB
    assert result.status == "done" and result.turns_used == 2 and result.handoff_note == "nothing changed after all"
    assert [(a["kind"], a["ok"]) for a in result.actions] == [("write", False), ("done", False), ("done", True)]
    assert result.files_written == [] and result.changed_files == [] and result.diffs == {}


def test_protected_unsafe_cache_and_oversized_writes_are_rejected(repo: Path) -> None:
    paths = ("tests/test_calc.py", "TESTS/Test_Calc.py", "../escape.py", "__pycache__/calc.py", "C:/abs.py")
    oversized = write_reply("big.py", "X = 1\n" * 50_000)
    chat = ScriptedChat("\n".join([*(write_reply(path, "X = 1\n") for path in paths), oversized]), "DONE: nothing written")
    result = run(repo, chat)

    observation = chat.observation(1)
    assert "Rejected: tests/test_calc.py is protected and read-only." in observation
    assert observation.count("is protected and read-only.") == 2
    for reason in ("path escapes the workspace", "cache paths are not workspace files", "absolute paths are not allowed",
                   "Rejected: the content is larger than 256 KB."):
        assert reason in observation
    assert not (repo.parent / "escape.py").exists() and not (repo / "big.py").exists()
    assert (repo / "tests" / "test_calc.py").read_text(encoding="utf-8") == CALC_TEST
    assert [a["ok"] for a in result.actions if a["kind"] == "write"] == [False] * 6
    assert result.files_written == [] and result.changed_files == []


def test_new_files_are_allowed_and_reported(repo: Path) -> None:
    chat = ScriptedChat(
        write_reply("helpers/util.py", "def double(x):\n    return 2 * x\n"),
        "WRITE notes\n```\nhello\n```",
        write_reply("calc.py", "def subtract(a, b):\n    return a - b\n"),
        "DONE: added helpers",
    )
    result = run(repo, chat)

    assert "WRITE helpers/util.py: saved (2 lines, new file)." in chat.observation(1)
    assert "has no file extension" in chat.observation(2) and not (repo / "notes").exists()
    assert "these definitions existed before and are gone now: add" in chat.observation(3)
    assert result.files_written == ["helpers/util.py", "calc.py"]
    assert result.changed_files == ["calc.py", "helpers/util.py"]
    assert result.diffs["helpers/util.py"].startswith("--- /dev/null\n+++ b/helpers/util.py")


@pytest.mark.parametrize(
    ("reply_text", "expected"),
    [
        ("WRITE `inventory.py`\n```python\nX = 1\n```", [("write", "inventory.py", "X = 1\n")]),
        ("**READ** models.py", [("read", "models.py", None)]),
        ("Action: RUN_TESTS", [("run_tests", None, None)]),
        ("I will now update the file.\nWRITE inventory.py\n```\nX = 1\n```\nRUN_TESTS",
         [("write", "inventory.py", "X = 1\n"), ("run_tests", None, None)]),
        ("DONE: implemented X, tests pass", [("done", None, "implemented X, tests pass")]),
        ("### read `pkg/models.py`", [("read", "pkg/models.py", None)]),
        ("1. READ models.py", [("read", "models.py", None)]),
        ("Next action: __DONE__\nAll good.", [("done", None, "All good.")]),
        ("`RUN_TESTS tests/test_calc.py`", [("run_tests", "tests/test_calc.py", None)]),
        ("```\nRUN_TESTS\n```", [("run_tests", None, None)]),
        ("WRITE 'a.py'\n~~~py\nX = 1\n~~~", [("write", "a.py", "X = 1\n")]),
        ("WRITE <calc.py>\n````markdown\n```python\nx\n```\n````", [("write", "calc.py", "```python\nx\n```\n")]),
        ("- write pkg/__init__.py\n```python\n```", [("write", "pkg/__init__.py", "")]),
        ("Write the updated module:\nWRITE inventory.py\n```python\nX = 2\n```", [("write", "inventory.py", "X = 2\n")]),
        ("1. WRITE a.py\n   ```python\n   def f():\n       return 1\n   ```", [("write", "a.py", "def f():\n    return 1\n")]),
        ("Done.\nAdded f.", [("done", None, "Added f.")]),
        ("WRITE a.py\n```python\nX = 1\n```\nDONE: wrote a\nREAD b.py",
         [("write", "a.py", "X = 1\n"), ("done", None, "wrote a\nREAD b.py")]),
    ],
)
def test_parse_actions_tolerant_formats(reply_text: str, expected: list[tuple[Any, ...]]) -> None:
    got = [(a.kind, a.path, a.content if a.kind == "write" else a.note) for a in parse_actions(reply_text)]
    assert got == expected


@pytest.mark.parametrize(
    ("reply_text", "expected"),
    [
        ("I think the bug is in the parser.", []),
        ("Read the request carefully before changing anything.", []),
        ("Done with reading, next I will write the code.", []),
        ("Run tests to verify the change.", []),
        ("Here is the fix:\n```python\ndone = True\n```", []),
        ("WRITE a.py\n```python\nX = 1\n", [("invalid", "unterminated_block")]),
        ("WRITE a.py\nRUN_TESTS", [("invalid", "missing_block"), ("run_tests", None)]),
        ("READ", [("invalid", "missing_path")]),
        ("DELEGATE Parser\nBuild the parser.", [("invalid", "delegate_unavailable")]),
    ],
)
def test_parse_actions_rejects_prose_and_broken_actions(reply_text: str, expected: list[tuple[Any, ...]]) -> None:
    assert [(a.kind, a.reason if a.kind == "invalid" else a.path) for a in parse_actions(reply_text)] == expected


def test_parse_delegate_when_allowed() -> None:
    [action] = parse_actions("**DELEGATE** Build parser\nImplement parse() in parser.py.\nCheck with RUN_TESTS.",
                             allow_delegate=True)
    assert (action.kind, action.title, action.note) == ("delegate", "Build parser", "Implement parse() in parser.py.\nCheck with RUN_TESTS.")


def test_invalid_streak_ends_with_protocol_failure(repo: Path) -> None:
    chat = ScriptedChat(
        "I think we should look at the code first.",
        "Here is the fix:\n```python\n" + CALC_GOOD + "```",
        "READ calc.py",
        "Sure!",
        "Okay.",
        "Let me think.",
    )
    result = run(repo, chat)

    assert result.status == "protocol_failure" and result.turns_used == 6 and len(chat.calls) == 6
    nudge = chat.observation(1)
    assert nudge.startswith("Your reply did not contain an action.")
    for form in ("READ <path>", "WRITE <path>\n```python", "RUN_TESTS", "DONE\n<handoff note"):
        assert form in nudge
    assert "no WRITE line" in chat.observation(2)
    assert chat.observation(3).startswith("READ calc.py: 2 lines.")  # a valid action resets the streak
    assert [a["kind"] for a in result.actions].count("invalid") == 5
    assert any("consecutive" in error for error in result.errors)
    assert (repo / "calc.py").read_text(encoding="utf-8") == CALC_STUB


def test_cut_off_write_is_rejected_but_earlier_action_runs(repo: Path) -> None:
    chat = ScriptedChat(
        reply("READ calc.py\nWRITE calc.py\n```python\ndef add(a, b):\n    return", stop_class="length"),
        reply("WRITE calc.py\n```python\ndef add(a, b):\n    return a + b\n"),
        "DONE: stopping here",
    )
    result = run(repo, chat, settings=WorkerSettings(max_invalid_streak=2))

    first = chat.observation(1)
    assert first.startswith("READ calc.py: 2 lines.")
    assert "Your reply was cut off before the code block ended; write the complete file again, more concisely" in first
    assert "ended before the code block was closed" in chat.observation(2)
    assert [(a["kind"], a["ok"]) for a in result.actions] == [("read", True), ("invalid", False), ("invalid", False), ("done", True)]
    assert result.status == "done" and (repo / "calc.py").read_text(encoding="utf-8") == CALC_STUB


def test_connection_error_is_retried_once_then_model_error(repo: Path) -> None:
    chat = ScriptedChat(reply(stop_class="connection_error"), "DONE: ok")
    result = run(repo, chat)
    assert result.status == "done" and result.turns_used == 1 and len(chat.calls) == 2
    assert chat.calls[0]["messages"] == chat.calls[1]["messages"]

    failing = ScriptedChat(reply(stop_class="connection_error"), reply(stop_class="connection_error"))
    failed = run(repo, failing)
    assert failed.status == "model_error" and failed.turns_used == 0 and len(failing.calls) == 2
    assert failed.actions == [] and failed.handoff_note is None
    assert any("connection_error" in error for error in failed.errors)


@pytest.mark.parametrize(
    ("stop_class", "status"),
    [("stall", "stalled"), ("ceiling", "stalled"), ("cancelled", "cancelled"), ("http_error", "model_error")],
)
def test_transport_failures_end_the_session(repo: Path, stop_class: str, status: str) -> None:
    chat = ScriptedChat("READ calc.py", reply(stop_class=stop_class))
    result = run(repo, chat)
    assert result.status == status and result.turns_used == 1 and len(chat.calls) == 2
    assert [a["kind"] for a in result.actions] == ["read"]
    assert any(stop_class in error for error in result.errors)


def test_cancel_event_is_passed_through_and_stops_the_session(repo: Path) -> None:
    cancel = threading.Event()

    def chat_fn(cfg: RoleConfig, messages: list[dict[str, Any]], *, cancel_event: threading.Event | None = None) -> transport.StreamResult:
        assert cancel_event is cancel
        cancel.set()
        return reply("READ calc.py")

    result = run(repo, chat_fn, cancel_event=cancel)
    assert result.status == "cancelled" and result.turns_used == 0 and result.actions == []

    idle = ScriptedChat()
    assert run(repo, idle, cancel_event=cancel).status == "cancelled" and idle.calls == []


def test_turns_exhausted(repo: Path) -> None:
    chat = ScriptedChat("READ calc.py", "**READ** tests/test_calc.py")
    result = run(repo, chat, settings=WorkerSettings(max_turns=2))

    assert result.status == "turns_exhausted" and result.turns_used == 2 and result.max_turns == 2
    assert "READ calc.py: 2 lines.\n```python\n" + CALC_STUB + "```" in chat.observation(1)
    assert result.handoff_note is None and result.errors == []


def test_leaked_reasoning_block_is_never_kept(repo: Path) -> None:
    transcript = repo.parent / "think.jsonl"
    chat = ScriptedChat("<think>\nSECRET PLAN: READ tests/test_calc.py\n</think>\n\nREAD calc.py", "DONE: read calc")
    result = run(repo, chat, transcript_path=transcript)

    assert [(a["kind"], a["path"]) for a in result.actions[:1]] == [("read", "calc.py")]
    assert chat.calls[1]["messages"][-2] == {"role": "assistant", "content": "READ calc.py"}
    assert "SECRET PLAN" not in transcript.read_text(encoding="utf-8")
    assert read_records(transcript)[1]["response"]["leaked_reasoning_chars_removed"] > 0


def test_run_tests_targets_failure_feedback_and_deferred_done(repo: Path, fake_pytest: list[Any]) -> None:
    chat = ScriptedChat("RUN_TESTS tests/test_calc.py", "RUN_TESTS missing_test.py\nDONE: finished",
                        "DONE: add still fails, reported")
    result = run(repo, chat)

    assert fake_pytest == [["tests/test_calc.py"], None]
    first = chat.observation(1)
    assert first.startswith("RUN_TESTS tests/test_calc.py: 0 passed, 1 failed, 0 errors.")
    assert "Failing tests: tests.test_calc::test_add" in first and "NotImplementedError" in first
    assert "generated xml file" not in first
    second = chat.observation(2)
    assert second.startswith("Test target missing_test.py was not found, so all tests were run.")
    assert "DONE was not accepted: the tests in this reply did not all pass" in second
    assert result.status == "done" and result.handoff_note == "add still fails, reported"
    assert result.tests_run == 2 and result.last_test_result is not None and result.last_test_result["failed"] == 1


def test_compaction_keeps_head_and_recent_exchanges(repo: Path) -> None:
    data = "".join(f"VALUE_{i:03d} = {i}  # padding padding padding padding\n" for i in range(80))
    ws.materialize({"data.py": data}, repo)
    settings = WorkerSettings(keep_recent_exchanges=2, max_file_chars_in_context=200)
    initial = len(WORKER_SYSTEM_PROMPTS["w1"]) + len(build_initial_user_message(
        request=REQUEST, assignment=ASSIGNMENT, handoffs=[], repo_files=ws.read_tree(repo),
        protected_paths=set(PROTECTED), settings=settings))
    # Trigger once roughly two and a half READ observations of data.py have accumulated.
    cfg = worker_cfg(num_ctx=int((initial + 2.5 * len(data)) / 3.5 / settings.compaction_trigger_ratio))
    transcript = repo.parent / "compaction.jsonl"
    chat = ScriptedChat(write_reply("notes.py", "NOTE = 'kept'\n"), *["READ data.py"] * 5, "DONE: read everything")
    result = run(repo, chat, cfg=cfg, settings=settings, transcript_path=transcript)

    assert result.status == "done" and result.turns_used == 7
    records = read_records(transcript)
    observations = {r["turn"]: r["observation"] for r in records if r["kind"] == "turn"}
    compacted_turns = [r["turn"] for r in records if r.get("compacted")]
    assert compacted_turns and any(a["kind"] == "compaction" for a in result.actions)
    first, last = chat.calls[0]["messages"], chat.calls[-1]["messages"]
    assert last[:2] == first[:2]
    assert last[-4:] == [
        {"role": "assistant", "content": "READ data.py"}, {"role": "user", "content": observations[5]},
        {"role": "assistant", "content": "READ data.py"}, {"role": "user", "content": observations[6]},
    ]
    assert data in last[-1]["content"] and data in last[-3]["content"]
    assert last[2]["content"] == "WRITE notes.py\n[earlier file content omitted]"
    assert all(data not in m["content"] for m in last[2:-4])
    state = observations[compacted_turns[0]]
    assert "# Current state" in state and "NOTE = 'kept'" in state


def test_transcript_records_turns_and_resume_continues(repo: Path) -> None:
    transcript = repo.parent / "worker.jsonl"
    settings = WorkerSettings(max_turns=5)
    chat = ScriptedChat(write_reply("calc.py", CALC_GOOD), "READ calc.py", reply(stop_class="stall"))
    first = run(repo, chat, settings=settings, transcript_path=transcript)
    assert first.status == "stalled" and first.turns_used == 2

    records = read_records(transcript)
    assert [(r["turn"], r["kind"], r.get("completed")) for r in records] == [
        (0, "session_start", None), (1, "turn", True), (2, "turn", True), (3, "turn", False)]
    header, turn1 = records[0], records[1]
    assert header["system_prompt_version"] == "w1" and header["role_config"]["model"] == MODEL
    assert header["baseline_files"]["calc.py"] == CALC_STUB
    assert turn1["request"]["message_count"] == 2
    assert turn1["request"]["messages_sha256"] == sha256_text(canonical_json(chat.calls[0]["messages"]))
    assert turn1["request"]["effective_request"] == {"model": MODEL, "role": "worker"}
    assert turn1["response"] == {"content": write_reply("calc.py", CALC_GOOD), "stop_class": "stop",
                                 "prompt_eval_count": 100, "eval_count": 20, "wall_ms": 12.5}
    assert turn1["actions"][0]["kind"] == "write" and turn1["compacted"] is False
    assert turn1["observation"].startswith("WRITE calc.py: saved")

    resumed_chat = ScriptedChat("DONE: add implemented")
    resumed = run(repo, resumed_chat, settings=settings, transcript_path=transcript, resume_transcript=records)
    assert resumed.status == "done" and resumed.turns_used == 3
    assert resumed_chat.calls[0]["messages"] == chat.calls[2]["messages"]  # the stalled request, rebuilt exactly
    assert resumed.files_written == ["calc.py"] and resumed.changed_files == ["calc.py"]
    assert "+    return a + b" in resumed.diffs["calc.py"]
    assert (resumed.input_tokens, resumed.output_tokens) == (300, 60)
    assert [a["kind"] for a in resumed.actions] == ["write", "read", "done"]
    all_records = read_records(transcript)
    assert [r["turn"] for r in all_records] == [0, 1, 2, 3, 3]
    assert all_records[-1]["completed"] is True and all_records[-1]["handoff_note"] == "add implemented"

    untouched = ScriptedChat()
    finished = run(repo, untouched, settings=settings, resume_transcript=all_records)
    assert finished.status == "done" and untouched.calls == [] and finished.handoff_note == "add implemented"


def test_delegate_hook_reports_helper_outcome_and_respects_the_limit(repo: Path) -> None:
    briefs: list[tuple[str, str]] = []

    def delegate(title: str, brief: str) -> dict[str, Any]:
        briefs.append((title, brief))
        (repo / "calc.py").write_text(CALC_GOOD, encoding="utf-8")
        return {"session_id": "helper-1", "status": "done", "changed_files": ["calc.py"], "handoff_note": "add implemented"}

    chat = ScriptedChat(
        "DELEGATE Implement add\nMake calc.add return the sum and check it with RUN_TESTS.",
        "DELEGATE Double-check\nRun the tests again.",
        "DONE: the helper implemented add",
    )
    result = run(repo, chat, settings=WorkerSettings(allow_delegate=True, max_delegations=1), delegate_fn=delegate)

    assert briefs == [("Implement add", "Make calc.add return the sum and check it with RUN_TESTS.")]
    system, first_user = chat.calls[0]["messages"][:2]
    assert system["content"] == WORKER_SYSTEM_PROMPTS["w1_delegate"] and "DELEGATE <short title>" in system["content"]
    assert "(at most 1 time)" in first_user["content"]
    for fragment in ("helper session helper-1 finished with status done", "Changed files: calc.py",
                     "Handoff note: add implemented"):
        assert fragment in chat.observation(1)
    assert "delegation limit (1)" in chat.observation(2)
    assert result.status == "done" and result.files_written == [] and result.changed_files == ["calc.py"]
    assert [(a["kind"], a["ok"]) for a in result.actions] == [("delegate", True), ("delegate", False), ("done", True)]
    assert result.system_prompt_version == "w1_delegate"


def test_delegate_is_unavailable_without_a_delegate_fn(repo: Path) -> None:
    chat = ScriptedChat("DELEGATE Implement add\nDo it.", "DONE")
    result = run(repo, chat, settings=WorkerSettings(allow_delegate=True))

    assert chat.calls[0]["messages"][0]["content"] == WORKER_SYSTEM_PROMPTS["w1"]
    assert "DELEGATE" not in chat.calls[0]["messages"][1]["content"]
    assert "DELEGATE is not available" in chat.observation(1)
    assert result.actions[0] == {"turn": 1, "kind": "invalid", "path": None, "ok": False, "note": "delegate_unavailable"}


def test_rejects_non_worker_role_config(repo: Path) -> None:
    planner = RoleConfig(role="planner", model="gpt-oss:20b", think="high")
    with pytest.raises(ValueError, match="worker RoleConfig"):
        run(repo, ScriptedChat(), cfg=planner)


def test_initial_user_message_sections() -> None:
    big = "VALUE = 1\n" * 40
    message = build_initial_user_message(
        request="Add a parser.\nKeep the name parse().",
        assignment=Assignment(index=2, heading="## Build parser", brief="Write parser.py.\nRun the tests."),
        handoffs=[{"session_id": "w-1", "heading": "Models", "note": "Added Item.", "changed_files": ["models.py"],
                   "status": "done"}],
        repo_files={"models.py": "class Item:\n    pass\n", "big.py": big, "tests/test_parser.py": "def test_x():\n    pass\n",
                    "pkg/__init__.py": ""},
        protected_paths={"tests/test_parser.py"},
        settings=WorkerSettings(max_file_chars_in_context=200),
    )
    headers = ("# User request\n", "# Your assignment\n", "# Notes from earlier workers\n", "# Repository files\n", "# How to act\n")
    positions = [message.index(header) for header in headers]
    assert positions == sorted(positions)
    assert "# User request\nAdd a parser.\nKeep the name parse()." in message
    assert "# Your assignment\n## Build parser\nWrite parser.py.\nRun the tests." in message
    assert "## 1. Models\nStatus: done\nChanged files: models.py\nNote: Added Item." in message
    assert "- big.py (40 lines, not shown here; use READ big.py)" in message and big not in message
    assert "- tests/test_parser.py (2 lines, protected, read-only)" in message
    assert "## tests/test_parser.py (protected, read-only)\n```python\ndef test_x():" in message
    assert "## models.py\n```python\nclass Item:\n    pass\n```" in message
    assert "## pkg/__init__.py\n(empty file)" in message
    assert "must contain the complete file" in message
    assert sha256_text(message) == W1_MESSAGE_SHA256  # w1 initial messages stay byte-identical

    first_worker = build_initial_user_message(request="x", assignment=ASSIGNMENT, handoffs=[], repo_files={},
                                              protected_paths=set(), settings=WorkerSettings())
    assert "# Notes from earlier workers\nNone, you are the first worker." in first_worker


def test_w1_prompts_are_pinned_and_w2_adds_the_team_rules() -> None:
    assert sha256_text(WORKER_SYSTEM_PROMPTS["w1"]) == W1_SHA256
    assert sha256_text(WORKER_SYSTEM_PROMPTS["w1_delegate"]) == W1_DELEGATE_SHA256
    w1, w2 = WORKER_SYSTEM_PROMPTS["w1"], WORKER_SYSTEM_PROMPTS["w2"]
    assert w2.startswith(w1 + "\n\nTeam rules:\n")
    for phrase in ("You are one member of a team.", "different workers, who run one after another",
                   "Do your own assignment only.",
                   "Do not implement work that belongs to another assignment, even if it is missing; mention it in "
                   "your handoff note instead.",
                   "If your assignment is to check or test, report the problems you find and fix only what your "
                   "assignment asks you to fix."):
        assert phrase in w2 and phrase not in w1
    assert system_prompt_key(WorkerSettings(system_prompt_version="w2"), delegation_enabled=True) == "w2_delegate"
    assert "DELEGATE <short title>" in WORKER_SYSTEM_PROMPTS["w2_delegate"]
    assert WORKER_SYSTEM_PROMPTS["w2_delegate"].endswith(w2[len(w1):])
    for solo in (None, [], TEAM[1:2]):  # without a real team, w2 sends exactly the w1 text
        assert system_prompt_text("w2", team=solo) == w1
        assert system_prompt_text("w2_delegate", team=solo) == WORKER_SYSTEM_PROMPTS["w1_delegate"]
    assert system_prompt_text("w2", team=TEAM) == w2
    assert system_prompt_text("w2_delegate", team=TEAM) == WORKER_SYSTEM_PROMPTS["w2_delegate"]
    assert system_prompt_text("w1", team=TEAM) == w1


def test_team_section_rendering_and_omission() -> None:
    def message(version: str, team: list[dict[str, Any]] | None) -> str:
        return build_initial_user_message(
            request=REQUEST, assignment=ASSIGNMENT, handoffs=[], repo_files={"calc.py": CALC_STUB},
            protected_paths=set(), settings=WorkerSettings(system_prompt_version=version), team=team)

    text = message("w2", TEAM)
    assert (f"# User request\n{REQUEST}\n\n"
            "# Team\nThe lead planner split this request into 3 assignments, run in this order:\n"
            "1. RepoScan — done (changed: a.py)\n2. NDJSONParser — this is you\n3. KVParser — later\n\n"
            "# Your assignment\n## Implement add\n") in text
    stopped = message("w2", [
        {"index": 4, "heading": "## Scan", "state": "done", "status": "turns_exhausted", "changed_files": []},
        {"index": 5, "heading": "Fix", "state": "current", "status": None, "changed_files": []},
    ])
    assert "into 2 assignments" in stopped and "1. Scan — ended with status turns_exhausted (no files changed)\n2. Fix — this is you" in stopped

    plain = message("w2", None)
    assert "# Team" not in plain and message("w2", TEAM[1:2]) == plain and message("w2", []) == plain
    assert message("w1", TEAM) == message("w1", None)  # w1 never shows the team


def test_w2_session_sends_the_team_and_records_the_prompt_version(repo: Path) -> None:
    transcript = repo.parent / "w2.jsonl"
    settings = WorkerSettings(system_prompt_version="w2")
    chat = ScriptedChat("DONE: parsed NDJSON; KV parsing is left for the KVParser assignment")
    result = run(repo, chat, settings=settings, team=TEAM, transcript_path=transcript)

    assert result.status == "done" and result.system_prompt_version == "w2"
    system, first_user = chat.calls[0]["messages"]
    assert system["content"] == WORKER_SYSTEM_PROMPTS["w2"]
    assert "2. NDJSONParser — this is you" in first_user["content"]
    header = read_records(transcript)[0]
    assert header["system_prompt_version"] == "w2" and header["team"] == TEAM
    assert header["system_prompt_sha256"] == sha256_text(WORKER_SYSTEM_PROMPTS["w2"])

    resumed = run(repo, ScriptedChat(), settings=settings, team=TEAM, resume_transcript=read_records(transcript))
    assert resumed.status == "done" and resumed.system_prompt_version == "w2"
    failed = run(repo, ScriptedChat(reply(stop_class="stall")), settings=settings, team=TEAM)
    assert failed.status == "stalled" and failed.system_prompt_version == "w2"


def test_w2_without_a_real_team_sends_the_w1_text_but_records_w2(repo: Path) -> None:
    w1_chat = ScriptedChat("DONE: ok")
    run(repo, w1_chat)
    settings = WorkerSettings(system_prompt_version="w2")
    transcript = repo.parent / "solo.jsonl"
    chat = ScriptedChat("READ calc.py", reply(stop_class="stall"))
    stalled = run(repo, chat, settings=settings, team=TEAM[1:2], transcript_path=transcript)

    assert stalled.status == "stalled" and stalled.system_prompt_version == "w2"
    assert chat.calls[0]["messages"] == w1_chat.calls[0]["messages"]  # system and first user message as under w1
    header = read_records(transcript)[0]
    assert header["system_prompt_version"] == "w2" and header["system_prompt_sha256"] == W1_SHA256

    resumed_chat = ScriptedChat("DONE: read it")
    resumed = run(repo, resumed_chat, settings=settings, team=TEAM, resume_transcript=read_records(transcript))
    assert resumed.status == "done" and resumed.system_prompt_version == "w2"
    assert resumed_chat.calls[0]["messages"] == chat.calls[1]["messages"]  # the recorded session, not the new team

    delegating = ScriptedChat("DONE: nothing to delegate")
    result = run(repo, delegating, settings=WorkerSettings(system_prompt_version="w2", allow_delegate=True),
                 team=TEAM[1:2], delegate_fn=lambda title, brief: {})
    assert delegating.calls[0]["messages"][0]["content"] == WORKER_SYSTEM_PROMPTS["w1_delegate"]
    assert result.system_prompt_version == "w2_delegate"


def test_failure_details_from_real_tb_short_output() -> None:
    details = extract_failure_details(TB_SHORT_SAMPLE, failing_tests=["tests.test_importer::test_resume"])
    assert details == (
        "Failure details:\n"
        "1. tests/test_importer.py::test_resume\n"
        '   tests/test_importer.py:7: assert result == {"imported": 2, "skipped": 0, "resumed_from": 2}\n'
        "   E   AssertionError: assert {'imported': ... 'skipped': 2} == {'imported': ... 'skipped': 0}\n"
        "   E     Differing items:\n"
        "   E     {'skipped': 2} != {'skipped': 0}\n"
        "2. tests/test_importer.py::test_parse\n"
        "   tests/test_importer.py:11: assert parse('a=1') == {'a': '1'}\n"
        "   importer.py:7: raise NotImplementedError('parse is missing')\n"
        "   E   NotImplementedError: parse is missing\n"
        "3. tests/test_importer.py::test_param[1-2]\n"
        "   tests/test_importer.py:16: assert value + 2 == expected\n"
        "   E   assert (1 + 2) == 2\n"
        "(1 more failing test is not detailed here)"
    )
    assert "4. tests/test_importer.py::TestGroup::test_list\n" in extract_failure_details(TB_SHORT_SAMPLE, max_tests=4)
    bounded = extract_failure_details(TB_SHORT_SAMPLE, limit=200)
    assert len(bounded) <= 240 and bounded.endswith("[more failure details omitted]")


def test_failure_details_for_collection_errors_long_format_and_plain_output() -> None:
    collection = extract_failure_details(TB_SHORT_COLLECTION_SAMPLE, failing_tests=["tests.test_broken"],
                                         root=r"D:\work\sandbox\run1\workspace")
    assert collection == (
        "Failure details:\n1. tests/test_broken.py (collection error)\n"
        "   tests/test_broken.py:1: from importer import missing_name\n"
        "   E   ImportError: cannot import name 'missing_name' from 'importer' (importer.py)"
    )
    assert extract_failure_details(TB_LONG_SAMPLE) == (
        "Failure details:\n1. tests/test_importer.py::test_resume\n"
        "   tests/test_importer.py:6: assert result == {'imported': 2, 'skipped': 0}\n"
        "   E       AssertionError: assert {'imported': 2, 'skipped': 2} == {'imported': 2, 'skipped': 0}\n"
        "   E         Differing items:\n"
        "   E         {'skipped': 2} != {'skipped': 0}"
    )
    for output in ("", "1 passed in 0.01s", "[pytest timed out after 180s]\n", "no pytest markers here"):
        assert extract_failure_details(output) == ""


def test_f2_feedback_starts_with_failure_details(repo: Path) -> None:
    chat = ScriptedChat("RUN_TESTS", "DONE: reported the failure")
    run(repo, chat, settings=WorkerSettings(feedback_version="f2"))

    assert chat.observation(1).startswith(
        "Failure details:\n1. tests/test_calc.py::test_add\n"
        "   tests/test_calc.py:5: assert add(2, 3) == 5\n"
        "   calc.py:2: raise NotImplementedError\n"
        "   E   NotImplementedError\n\n"
        "RUN_TESTS: 0 passed, 1 failed, 0 errors.\nFailing tests: tests.test_calc::test_add"
    )
    with pytest.raises(ValueError, match="feedback version"):
        run(repo, ScriptedChat(), settings=WorkerSettings(feedback_version="f9"))


def test_identical_writes_and_repeated_failures_stagnate(repo: Path, fake_pytest: list[Any]) -> None:
    same = write_reply("calc.py", CALC_STUB)  # byte-identical to the file on disk
    chat = ScriptedChat("RUN_TESTS", same, same, "RUN_TESTS", same)
    result = run(repo, chat, settings=WorkerSettings(stagnation_limit=2))

    assert result.status == "stagnated" and result.turns_used == 5 and len(chat.calls) == 5
    assert chat.observation(3).endswith("\n\n" + NO_PROGRESS_NOTE)  # streak 2 == limit after turn 3
    assert NO_PROGRESS_NOTE not in chat.observation(2) and NO_PROGRESS_NOTE not in chat.observation(4)
    events = [(a["turn"], a["kind"]) for a in result.actions if a["kind"].startswith("stagnation")]
    assert events == [(3, "stagnation_nudge"), (5, "stagnation_stop")]
    assert result.handoff_note is not None
    assert result.handoff_note.startswith("[host note] This worker was stopped after 4 turns without progress")
    assert "Still failing at the last test run: tests.test_calc::test_add." in result.handoff_note
    assert result.errors == []


def test_repeated_identical_test_results_stagnate(repo: Path, fake_pytest: list[Any]) -> None:
    chat = ScriptedChat(*["RUN_TESTS"] * 5)
    result = run(repo, chat, settings=WorkerSettings(stagnation_limit=2))

    assert result.status == "stagnated" and result.turns_used == 5 and result.tests_run == 5
    assert chat.observation(3).endswith(NO_PROGRESS_NOTE)
    assert [a["turn"] for a in result.actions if a["kind"] == "stagnation_stop"] == [5]


def test_oscillating_rewrites_stagnate_only_with_revisit_detection(repo: Path, fake_pytest: list[Any]) -> None:
    a, b = write_reply("calc.py", "def add(a, b):\n    return a - b\n"), write_reply("calc.py", "def add(a, b):\n    return a * b\n")
    replies = [a, "RUN_TESTS", b, "RUN_TESTS", a, "RUN_TESTS", b, "RUN_TESTS", a]
    result = run(repo, ScriptedChat(*replies), settings=WorkerSettings(stagnation_limit=1, stagnation_revisits=True))

    assert result.status == "stagnated" and result.turns_used == 7  # revisits at turns 5 and 7
    events = [(a["turn"], a["kind"]) for a in result.actions if a["kind"].startswith("stagnation")]
    assert events == [(5, "stagnation_nudge"), (7, "stagnation_stop")]
    assert all("content_sha256" in a for a in result.actions if a["kind"] == "write")
    plain = run(repo, ScriptedChat(*replies), settings=WorkerSettings(stagnation_limit=1, max_turns=9))
    assert plain.status == "turns_exhausted"  # without revisit detection the oscillation is never noticed


def test_behavioral_oscillation_stagnates_with_outcome_revisits(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fake(root: Path, targets: list[str] | None = None, *, timeout_s: float = 180.0) -> RunSummary:
        code = (root / "calc.py").read_text(encoding="utf-8")
        failing = ["tests.test_calc::test_add"] if "a - b" in code else ["tests.test_calc::test_add_more"]
        return RunSummary(failed=1, collected=2, passed=1, exit_code=1, failing_tests=failing, output_excerpt="1 failed")

    monkeypatch.setattr(ws, "run_pytest", fake)
    versions = ["return a - b", "return a * b", "return a - b  # again", "return a * b  # again", "return (a - b)",
                "return (a * b)", "return a - b  # last"]
    replies = [write_reply("calc.py", f"def add(a, b):\n    {v}\n", after="RUN_TESTS") for v in versions]
    settings = WorkerSettings(stagnation_limit=2, stagnation_revisits=True, stagnation_outcome_revisits=True)
    result = run(repo, ScriptedChat(*replies), settings=settings)

    assert result.status == "stagnated" and result.turns_used == 6  # outcomes revisited at turns 3-6
    events = [(a["turn"], a["kind"]) for a in result.actions if a["kind"].startswith("stagnation")]
    assert events == [(4, "stagnation_nudge"), (6, "stagnation_stop")]
    texts_only = run(repo, ScriptedChat(*replies),
                     settings=WorkerSettings(stagnation_limit=2, stagnation_revisits=True, max_turns=len(replies)))
    assert texts_only.status == "turns_exhausted"  # every text differs, so content revisits alone never fire


def test_real_changes_reset_the_streak_reads_are_neutral_and_default_is_off(repo: Path, fake_pytest: list[Any]) -> None:
    same, fixed = write_reply("calc.py", CALC_STUB), write_reply("calc.py", CALC_GOOD)
    chat = ScriptedChat(same, "READ calc.py", same, fixed, fixed, fixed, "DONE: add works")
    result = run(repo, chat, settings=WorkerSettings(stagnation_limit=2))

    assert result.status == "done"
    assert [a["turn"] for a in result.actions if a["kind"] == "stagnation_nudge"] == [3, 6]
    assert not any(a["kind"] == "stagnation_stop" for a in result.actions)

    plain = ScriptedChat(*[fixed] * 4)
    off = run(repo, plain, settings=WorkerSettings(max_turns=4))
    assert off.status == "turns_exhausted"
    assert not any(NO_PROGRESS_NOTE in call["messages"][-1]["content"] for call in plain.calls)
    assert not any(a["kind"].startswith("stagnation") for a in off.actions)


def test_stagnation_state_survives_resume(repo: Path, fake_pytest: list[Any]) -> None:
    transcript = repo.parent / "stagnation.jsonl"
    settings = WorkerSettings(stagnation_limit=1)
    chat = ScriptedChat("RUN_TESTS", "RUN_TESTS", reply(stop_class="stall"))
    first = run(repo, chat, settings=settings, transcript_path=transcript)
    assert first.status == "stalled" and chat.observation(2).endswith(NO_PROGRESS_NOTE)
    records = read_records(transcript)
    assert [r.get("no_progress_streak") for r in records[1:3]] == [0, 1]

    resumed = run(repo, ScriptedChat("RUN_TESTS"), settings=settings, transcript_path=transcript,
                  resume_transcript=records)
    assert resumed.status == "stagnated" and resumed.turns_used == 3


def test_sampling_escalation_raises_the_temperature_only_while_the_session_makes_no_progress(
        repo: Path, fake_pytest: list[Any]) -> None:
    from dataclasses import replace

    settings = WorkerSettings(stagnation_limit=3, escalation_temperature=0.7, escalation_after=2, escalation_top_p=1.0)
    transcript = repo.parent / "escalation.jsonl"
    chat = ScriptedChat("RUN_TESTS", "RUN_TESTS", "RUN_TESTS", "RUN_TESTS",
                        write_reply("calc.py", CALC_GOOD, after="RUN_TESTS"), "DONE: fixed add")
    result = run(repo, chat, settings=settings, transcript_path=transcript)
    base = worker_cfg()
    assert result.status == "done"
    # Streak after each turn: 0 (new result), 1, 2, 3 (nudge), 0 (tests pass): calls 4-5 run while it is >= 2.
    sampled = [(c["cfg"].sampling.temperature, c["cfg"].sampling.top_p) for c in chat.calls]
    configured = (base.sampling.temperature, base.sampling.top_p)
    assert sampled == [configured] * 3 + [(0.7, 1.0)] * 2 + [configured]
    assert all(replace(c["cfg"], sampling=base.sampling) == base for c in chat.calls)  # nothing else changes
    turns = [r for r in read_records(transcript) if r.get("kind") == "turn"]
    assert [(t["request"].get("escalated_temperature"), t["request"].get("escalated_top_p")) for t in turns] == [
        (None, None)] * 3 + [(0.7, 1.0)] * 2 + [(None, None)]

    with pytest.raises(ValueError, match="escalation"):
        run(repo, ScriptedChat("DONE: x"), settings=WorkerSettings(escalation_temperature=0.7))
    with pytest.raises(ValueError, match="escalation_top_p"):
        run(repo, ScriptedChat("DONE: x"), settings=WorkerSettings(stagnation_limit=3, escalation_top_p=1.0))


def test_w3_adds_testing_rules_and_keeps_team_rules_conditional() -> None:
    w1, w2, w3 = (WORKER_SYSTEM_PROMPTS[key] for key in ("w1", "w2", "w3"))
    assert sha256_text(w2) == W2_SHA256 and sha256_text(WORKER_SYSTEM_PROMPTS["w2_delegate"]) == W2_DELEGATE_SHA256
    assert w3 == w2 + "\n\n" + TESTING_RULES
    assert system_prompt_text("w3", team=TEAM) == w3
    delegate = system_prompt_text("w3_delegate", team=TEAM)
    assert delegate == WORKER_SYSTEM_PROMPTS["w3_delegate"] and "DELEGATE <short title>" in delegate
    assert "Team rules:" in delegate and delegate.endswith(TESTING_RULES)
    for solo in (None, [], TEAM[1:2]):
        assert system_prompt_text("w3", team=solo) == w1 + "\n\n" + TESTING_RULES
        solo_delegate = system_prompt_text("w3_delegate", team=solo)
        assert "Team rules:" not in solo_delegate and "DELEGATE <short title>" in solo_delegate
        assert solo_delegate.endswith(TESTING_RULES)


def test_w4_adds_the_checking_rule_to_w3_which_stays_pinned() -> None:
    w3, w4 = WORKER_SYSTEM_PROMPTS["w3"], WORKER_SYSTEM_PROMPTS["w4"]
    assert sha256_text(w3) == "a22f76ee97c8eeee25d92188dd6f57721a48872de95ec510ac3310b2cd76c0a5"  # as recorded in runs
    assert w4.startswith(w3 + "\n\nChecking rule:\n") and "_checks.py" in w4 and "source of truth" in w4
    assert system_prompt_text("w4", team=TEAM) == w4
    solo = system_prompt_text("w4", team=None)
    assert "Team rules:" not in solo and solo.endswith(w4[len(w3):]) and solo.startswith(WORKER_SYSTEM_PROMPTS["w1"])
    assert "Files you may change: calc.py" in build_initial_user_message(
        request=REQUEST, assignment=ASSIGNMENT, handoffs=[], repo_files={"calc.py": CALC_STUB},
        protected_paths={"tests/test_calc.py"}, settings=WorkerSettings(system_prompt_version="w4"),
        write_scope=["calc.py"])


def test_w3_initial_message_states_the_write_scope() -> None:
    def message(version: str, scope: list[str] | None) -> str:
        return build_initial_user_message(
            request=REQUEST, assignment=ASSIGNMENT, handoffs=[], repo_files={"calc.py": CALC_STUB},
            protected_paths={"tests/test_calc.py"}, settings=WorkerSettings(system_prompt_version=version),
            write_scope=scope)

    scoped = message("w3", ["calc.py", "./calc.py", "tests/test_calc.py", "helpers/util.py"])
    assert ("## Implement add\nWrite calc.add and check it with the public tests.\n\n"
            "Files you may change: calc.py, helpers/util.py (and new files you create)\n\n"
            "# Notes from earlier workers") in scoped
    assert "Files you may change: any file except protected ones\n\n# Notes from earlier workers" in message("w3", None)
    assert "Files you may change: no existing files (only new files you create)" in message("w3", [])
    assert "Files you may change" not in message("w2", ["calc.py"])
    assert message("w1", ["calc.py"]) == message("w1", None)


def test_write_scope_rejects_other_assignments_files_but_allows_new_ones(repo: Path) -> None:
    ws.materialize({"kv.py": "X = 1\n", "misc.py": "Y = 2\n"}, repo)
    chat = ScriptedChat(
        "\n".join([write_reply("kv.py", "X = 2\n"), write_reply("misc.py", "Y = 3\n"),
                   write_reply("tests/test_calc.py", "Z = 1\n"), write_reply("helpers.py", "H = 1\n"),
                   write_reply("helpers.py", "H = 2\n"), write_reply("calc.py", CALC_GOOD)]),
        "DONE: wrote calc.add and a helper; kv.py needs a change by KVParser",
    )
    result = run(repo, chat, settings=WorkerSettings(system_prompt_version="w3"), write_scope=["calc.py"],
                 owner_map={"kv.py": "## KVParser"})

    observation = chat.observation(1)
    assert ("WRITE kv.py: Rejected: kv.py belongs to another assignment (KVParser). Do not change it; describe the "
            "needed change in your handoff note.") in observation
    assert ("Rejected: misc.py belongs to another assignment. Do not change it; describe the needed change in your "
            "handoff note.") in observation
    assert "Rejected: tests/test_calc.py is protected and read-only." in observation
    writes = [(a["path"], a["ok"], a["note"]) for a in result.actions if a["kind"] == "write"]
    assert writes[:3] == [("kv.py", False, "outside_write_scope"), ("misc.py", False, "outside_write_scope"),
                          ("tests/test_calc.py", False, "protected")]
    assert [ok for _, ok, _ in writes[3:]] == [True, True, True]  # a new file stays writable after it exists
    assert (repo / "kv.py").read_text(encoding="utf-8") == "X = 1\n"
    assert (repo / "helpers.py").read_text(encoding="utf-8") == "H = 2\n"
    assert result.status == "done" and result.changed_files == ["calc.py", "helpers.py"]
    assert "Files you may change: calc.py (and new files you create)" in chat.calls[0]["messages"][1]["content"]

    unscoped = ScriptedChat(write_reply("kv.py", "X = 3\n"), "DONE: changed kv.py")
    assert run(repo, unscoped).actions[0]["ok"] is True  # without write_scope nothing changes
    odd = run(repo, ScriptedChat("DONE: nothing"), write_scope=["calc.py", "../outside.py"])
    assert odd.errors == ["write_scope: ignored invalid paths ['../outside.py']"]


def test_done_check_refuses_the_first_done_once(repo: Path, fake_pytest: list[Any]) -> None:
    settings = WorkerSettings(done_check=True)
    chat = ScriptedChat("RUN_TESTS", "DONE: add is not mine", "DONE: the Calculator assignment owns add")
    result = run(repo, chat, settings=settings)
    assert chat.observation(2) == DONE_CHECK_FAILING
    assert result.status == "done" and result.turns_used == 3
    assert result.handoff_note == "the Calculator assignment owns add"
    assert [(a["turn"], a["kind"], a["ok"]) for a in result.actions] == [
        (1, "run_tests", True), (2, "done_check", False), (3, "done", True)]

    same_reply = ScriptedChat("RUN_TESTS\nDONE: finished", "DONE: still failing, owned by Calculator")
    assert run(repo, same_reply, settings=settings).turns_used == 2  # the check, not the deferral, refuses once
    assert same_reply.observation(1).endswith(DONE_CHECK_FAILING)

    stale = ScriptedChat(write_reply("calc.py", CALC_GOOD), "DONE: fixed add", "RUN_TESTS", "DONE: fixed, tests pass")
    fixed = run(repo, stale, settings=settings)
    assert stale.observation(2).startswith("You changed files after the last test run, so its result is out of date")
    assert fixed.status == "done" and [a["kind"] for a in fixed.actions] == ["write", "done_check", "run_tests", "done"]

    for replies in (("RUN_TESTS", "DONE: all green"), ("READ calc.py", "DONE: discovery only")):
        clean = run(repo, ScriptedChat(*replies), settings=settings)
        assert clean.turns_used == 2 and not any(a["kind"] == "done_check" for a in clean.actions)
    assert run(repo, ScriptedChat(write_reply("calc.py", CALC_STUB), "DONE: off by default")).turns_used == 2


def test_attribute_failures_follows_imports_helpers_and_tracebacks(tmp_path: Path) -> None:
    ws.materialize({
        "models.py": "class Item:\n    pass\n",
        "pricing.py": "def price(x):\n    return x\n",
        "pkg/__init__.py": "",
        "pkg/fmt.py": "def show(x):\n    return str(x)\n",
        "tests/test_shop.py": (
            "import pkg.fmt as fmt\nfrom models import Item\nfrom pricing import price\n\n\n"
            "def _make():\n    return Item()\n\n\n"
            "def test_price():\n    assert price(1) == 2\n\n\n"
            "class TestShow:\n    def test_show(self):\n        assert fmt.show(_make()) == 'x'\n"),
    }, tmp_path)
    output = "____ test_mystery ____\npricing.py:2: in price\n    return x\nE   AssertionError\n"
    got = attribute_failures(tmp_path, ["tests.test_shop::test_price", "tests.test_shop.TestShow::test_show",
                                        "tests.test_shop::test_mystery", "unknown"], output)
    assert got == {"tests.test_shop::test_price": ["pricing.py"],
                   "tests.test_shop.TestShow::test_show": ["models.py", "pkg/fmt.py"],
                   "tests.test_shop::test_mystery": ["pricing.py"],  # not in the file: traceback frames only
                   "unknown": []}


def test_f3_names_the_owner_of_each_failing_test_and_scoped_done_check_refuses_only_own_failures(repo: Path) -> None:
    ws.materialize({"kv.py": "def parse(text):\n    raise NotImplementedError\n",
                    "tests/test_kv.py": "from kv import parse\n\n\ndef test_parse():\n    assert parse('a') == 'a'\n"},
                   repo, protected=("tests/test_kv.py",))
    settings = WorkerSettings(system_prompt_version="w3", feedback_version="f3", done_check=True,
                              done_check_mode="scoped")
    chat = ScriptedChat("RUN_TESTS", "DONE: add belongs to KVParser",
                        write_reply("calc.py", CALC_GOOD, after="RUN_TESTS"), "DONE: add works; parse is KVParser's")
    result = run(repo, chat, settings=settings, write_scope=["calc.py"], owner_map={"kv.py": "## KVParser"},
                 protected_paths=(*PROTECTED, "tests/test_kv.py"))

    first = chat.observation(1)
    assert "- tests.test_calc::test_add: calc.py (yours)" in first
    assert '- tests.test_kv::test_parse: kv.py (assignment "KVParser")' in first
    assert "Failing tests that use files you may change: tests.test_calc::test_add. Start with these." in first
    assert chat.observation(2) == ("DONE was not accepted: these failing tests use files you may change: "
                                   "tests.test_calc::test_add. Fix them before DONE; the failure details are in the "
                                   "last test result.")
    assert "None of the failing tests use files you may change." in chat.observation(3)
    assert result.status == "done" and result.handoff_note == "add works; parse is KVParser's"  # others' failure only
    assert [a["kind"] for a in result.actions] == ["run_tests", "done_check", "write", "run_tests", "done"]

    ws.materialize({"calc.py": CALC_STUB}, repo)  # own failure again
    stubborn = ScriptedChat("RUN_TESTS", "DONE: a", "DONE: b", "DONE: c")
    capped = run(repo, stubborn, settings=settings, write_scope=["calc.py"],
                 protected_paths=(*PROTECTED, "tests/test_kv.py"))
    assert capped.status == "done" and capped.turns_used == 4  # at most two refusals per session
    assert [a["kind"] for a in capped.actions] == ["run_tests", "done_check", "done_check", "done"]


def test_public_done_check_lets_a_worker_finish_when_only_worker_written_tests_fail(repo: Path) -> None:
    """J72: a worker changed a correct tax rate because its own wrong test blocked DONE."""
    wrong = "from calc import add\n\n\ndef test_wrong():\n    assert add(1, 1) == 3\n"
    settings = WorkerSettings(system_prompt_version="w3", feedback_version="f4", done_check=True,
                              done_check_mode="public")
    chat = ScriptedChat("RUN_TESTS", "DONE: early", write_reply("calc.py", CALC_GOOD),
                        write_reply("tests/test_mine.py", wrong, after="RUN_TESTS"), "DONE: add works")
    result = run(repo, chat, settings=settings, write_scope=["calc.py"])

    assert chat.observation(2).startswith("DONE was not accepted: these failing tests use files you may change: "
                                          "tests.test_calc::test_add.")  # a given test still blocks
    feedback = chat.observation(4)
    assert "written during this run" in feedback and "tests.test_mine::test_wrong" in feedback
    assert "never change code that follows the request to satisfy it" in feedback
    assert "(fix these)" not in feedback
    assert result.status == "done" and result.handoff_note == "add works"
    assert (repo / "calc.py").read_text(encoding="utf-8") == CALC_GOOD


CODE_CHECK = "import re\n\n\ndef clean(text):\n    code = text.replace(' ', '').upper()\n    pattern = r'{pattern}'\n" \
             "    if not re.match(pattern, code):\n        raise ValueError('bad format')\n    return code\n"
CODE_BAD, CODE_OK = CODE_CHECK.replace("{pattern}", "^[A-Z]{2}[0-9]{2}$"), CODE_CHECK.replace("{pattern}", "^[A-Z]{2}[0-9]{3}$")
OWN_TEST = "from codes import clean\n\n\ndef test_own():\n    assert clean('ab12') == 'AB12'\n"


def _codes_repo(repo: Path) -> dict[str, Any]:
    ws.materialize({"codes.py": "def clean(text):\n    raise NotImplementedError\n", "calc.py": CALC_GOOD,
                    "tests/test_codes.py": "from codes import clean\n\n\ndef test_clean():\n"
                                           "    assert clean(' ab 123') == 'AB123'\n"},
                   repo, protected=("tests/test_codes.py",))
    return {"write_scope": ["codes.py"], "protected_paths": (*PROTECTED, "tests/test_codes.py"),
            "settings": WorkerSettings(system_prompt_version="w3", feedback_version="f5", done_check=True,
                                       done_check_mode="given")}


def test_given_done_check_runs_the_tests_a_worker_left_out_and_shows_the_values(repo: Path) -> None:
    """J83: a worker ran only its own test file and finished while a given test on its file failed."""
    extra = _codes_repo(repo)
    chat = ScriptedChat(write_reply("codes.py", CODE_BAD),
                        write_reply("tests/test_mine.py", OWN_TEST, after="RUN_TESTS tests/test_mine.py"), "DONE: early",
                        write_reply("codes.py", CODE_OK), "DONE: clean works, my own test expects a wrong code",
                        "DONE: clean works")
    result = run(repo, chat, **extra)

    assert "1 passed, 0 failed" in chat.observation(2)
    refusal = chat.observation(3)
    assert refusal.startswith("DONE was not accepted: the host ran all tests, and these failing tests use files you may "
                              "change: tests.test_codes::test_clean.")
    assert "- codes.py:8 in clean: text = ' ab 123', code = 'AB123', pattern = '^[A-Z]{2}[0-9]{2}$'" in refusal
    unseen = chat.observation(5)  # no RUN_TESTS after the fix: the host ran them, and its own wrong test is shown once
    assert unseen.startswith("DONE was not accepted yet") and "tests.test_mine::test_own" in unseen
    assert result.status == "done" and result.unfinished_tests == [] and result.handoff_note == "clean works"


def test_given_done_check_names_the_given_tests_a_finished_worker_leaves_failing(repo: Path) -> None:
    extra = _codes_repo(repo)
    result = run(repo, ScriptedChat(write_reply("codes.py", CODE_BAD, after="RUN_TESTS"), "DONE: a", "DONE: b", "DONE: c"), **extra)
    assert (result.status, result.turns_used) == ("done", 4)  # still at most two refusals
    assert result.unfinished_tests == ["tests.test_codes::test_clean"]

    idle = ScriptedChat("DONE: nothing to do", write_reply("codes.py", CODE_OK), "DONE: fixed")  # no change, no test run
    result = run(repo, idle, **extra)
    assert idle.observation(1).startswith("DONE was not accepted: the host ran all tests")
    assert (result.status, result.unfinished_tests, result.turns_used) == ("done", [], 3)

    ws.materialize({"calc.py": CALC_STUB}, repo)  # someone else's failing test is not this worker's unfinished work
    result = run(repo, ScriptedChat(write_reply("codes.py", CODE_OK), "DONE: ok"), **extra)
    assert (result.status, result.unfinished_tests, result.turns_used) == ("done", [], 2)


def test_a_session_that_only_repeats_its_own_code_is_stopped_at_once(repo: Path) -> None:
    """J84: 146 recorded sessions repeated themselves; 6 passed more tests afterwards, for 78 more hours."""
    extra = _codes_repo(repo)
    extra["settings"] = replace(extra["settings"], stop_on_repeat=True, stagnation_limit=3, stagnation_revisits=True)
    bad = write_reply("codes.py", CODE_BAD, after="RUN_TESTS")
    chat = ScriptedChat(bad, bad, "DONE: never asked")
    result = run(repo, chat, **extra)
    assert (result.status, result.turns_used) == ("stagnated", 2)
    assert "stopped because it sent only code that it had already sent" in str(result.handoff_note)

    other = write_reply("codes.py", CODE_BAD.replace("bad format", "wrong format"), after="RUN_TESTS")
    result = run(repo, ScriptedChat(other, bad, other, "DONE: never asked"), **extra)  # back to an earlier version
    assert (result.status, result.turns_used) == ("stagnated", 3)

    good = write_reply("codes.py", CODE_OK, after="RUN_TESTS")
    result = run(repo, ScriptedChat(good, good, "DONE: works"), **extra)  # nothing fails, so there is nothing to stop
    assert (result.status, result.handoff_note) == ("done", "works")


def test_a_fix_session_ends_when_the_given_tests_pass_even_if_a_written_test_fails(repo: Path) -> None:
    extra = _codes_repo(repo)
    extra["settings"] = replace(extra["settings"], finish_on_given=True)
    ws.materialize({"tests/test_mine.py": OWN_TEST}, repo)  # wrong: it expects a code the given test forbids
    chat = ScriptedChat("RUN_TESTS", write_reply("codes.py", CODE_OK, after="RUN_TESTS"), "WRITE never asked")
    result = run(repo, chat, **extra)
    assert (result.status, result.turns_used, result.unfinished_tests) == ("done", 2, [])
    assert result.last_test_result["failing_tests"] == ["tests.test_mine::test_own"]


def test_f4_details_only_the_failing_tests_that_use_the_workers_files(repo: Path) -> None:
    ws.materialize({"kv.py": "def parse(text):\n    return None\n",
                    "tests/test_kv.py": "from kv import parse\n\n\ndef test_parse():\n    assert parse('a') == 'a'\n"},
                   repo, protected=("tests/test_kv.py",))
    settings = WorkerSettings(feedback_version="f4")
    protected = (*PROTECTED, "tests/test_kv.py")
    chat = ScriptedChat("RUN_TESTS", "DONE: x")
    run(repo, chat, settings=settings, write_scope=["calc.py"], owner_map={"kv.py": "## KVParser"},
        protected_paths=protected)

    focused = chat.observation(1)
    assert focused.startswith("RUN_TESTS: 0 passed, 2 failed, 0 errors.\n"
                              "Failing tests that use files you may change (fix these): tests.test_calc::test_add\n"
                              "Failure details:\n1. tests/test_calc.py::test_add")
    assert "NotImplementedError" in focused and "assert None == 'a'" not in focused and "Output (last part)" not in focused
    assert focused.endswith("not yours to fix:\n- tests.test_kv::test_parse: kv.py (assignment \"KVParser\")")
    unscoped = ScriptedChat("RUN_TESTS", "DONE: x")
    run(repo, unscoped, settings=settings, protected_paths=protected)
    assert "assert None == 'a'" in unscoped.observation(1)  # without a scope f4 is f2


def test_shared_files_stay_writable_and_are_labelled_unowned_in_f4_feedback(repo: Path) -> None:
    ws.materialize({"kv.py": "def parse(text):\n    return None\n", "helpers.py": "def norm(text):\n    return None\n",
                    "tests/test_kv.py": "from kv import parse\n\n\ndef test_parse():\n    assert parse('a') == 'a'\n",
                    "tests/test_helpers.py": "from helpers import norm\n\n\ndef test_norm():\n    assert norm('a') == 'a'\n"},
                   repo, protected=("tests/test_kv.py", "tests/test_helpers.py"))
    fixed_norm = "def norm(text):\n    return text\n"
    chat = ScriptedChat("RUN_TESTS", "\n".join([write_reply("helpers.py", fixed_norm), write_reply("kv.py", "X = 1\n")]),
                        "DONE: fixed norm; parse is KVParser's")
    result = run(repo, chat, settings=WorkerSettings(system_prompt_version="w3", feedback_version="f4"),
                 write_scope=["calc.py"], owner_map={"kv.py": "## KVParser"}, shared_files=["helpers.py"],
                 protected_paths=(*PROTECTED, "tests/test_kv.py", "tests/test_helpers.py"))

    assert ("Files you may change: calc.py (and new files you create)\nFiles no assignment owns (you may also change "
            "them when the cause of a failure is there): helpers.py") in chat.calls[0]["messages"][1]["content"]
    focused = chat.observation(1)
    assert "Failing tests that use files you may change (fix these): tests.test_calc::test_add\n" in focused
    assert ("Failing tests that use only files no assignment owns (you may change those files when the cause is "
            "there):\n- tests.test_helpers::test_norm: helpers.py (no assignment owns it; you may change it)") in focused
    assert focused.endswith("Other failing tests use files of other assignments; they are not yours to fix:\n"
                            "- tests.test_kv::test_parse: kv.py (assignment \"KVParser\")")
    assert [(a["path"], a["ok"]) for a in result.actions if a["kind"] == "write"] == [("helpers.py", True),
                                                                                       ("kv.py", False)]
    assert (repo / "helpers.py").read_text(encoding="utf-8") == fixed_norm
    assert (repo / "kv.py").read_text(encoding="utf-8") == "def parse(text):\n    return None\n"


def test_spec_review_quotes_the_request_paragraphs_about_the_workers_code_once(repo: Path,
                                                                              fake_pytest: list[Any]) -> None:
    request = ("Implement calc.add(a, b) so that it returns the sum of a and b.\n\n"
               "Also, `add` must reject booleans with TypeError.\n\n"
               "The report module is out of scope.")
    settings = WorkerSettings(spec_review=True)
    chat = ScriptedChat(write_reply("calc.py", CALC_GOOD, after="RUN_TESTS"), "DONE: add implemented",
                        "DONE: checked every requirement")
    result = run(repo, chat, settings=settings, request=request)

    review = chat.observation(2)
    assert review.startswith("Before DONE, check your code against the parts of the user request that mention it:")
    assert "Implement calc.add(a, b)" in review and "reject booleans" in review and "report module" not in review
    assert result.status == "done" and result.handoff_note == "checked every requirement"
    assert [a["kind"] for a in result.actions] == ["write", "run_tests", "spec_review", "done"]
    reader = run(repo, ScriptedChat("READ calc.py", "DONE: looked"), settings=settings, request=request)
    assert reader.status == "done" and reader.turns_used == 2  # no code written, no review

    ws.materialize({"calc.py": CALC_STUB}, repo)
    s2 = ScriptedChat(write_reply("calc.py", CALC_GOOD, after="RUN_TESTS"), "DONE: add implemented", "DONE: checked")
    run(repo, s2, settings=WorkerSettings(spec_review="s2"), request=request)
    review = s2.observation(2)
    assert review.startswith("Before DONE, check calc.py against the parts of the user request that define it:")
    assert "Implement calc.add(a, b)" in review and "reject booleans" not in review  # only the qualified mention
    assert "Change only calc.py" in review


def test_test_review_t1_asks_a_code_writer_without_tests_for_a_checks_file_once(repo: Path,
                                                                                fake_pytest: list[Any]) -> None:
    request = ("Implement calc.add(a, b) so that it returns the sum of a and b.\n\n"
               "Also, `add` must reject booleans with TypeError.\n\n"
               "The report module is out of scope.")
    settings = WorkerSettings(spec_review="t1")
    tests = "from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n"
    chat = ScriptedChat(write_reply("calc.py", CALC_GOOD, after="RUN_TESTS"), "DONE: add implemented",
                        write_reply("tests/test_calc_checks.py", tests, after="RUN_TESTS"), "DONE: checks pass")
    result = run(repo, chat, settings=settings, request=request)

    review = chat.observation(2)
    assert review.startswith("Before DONE, write a new test file tests/test_calc_checks.py with pytest assertions for "
                             "calc.py")
    assert "Implement calc.add(a, b)" in review and "report module" not in review
    assert "where your brief disagrees with it, follow the request" in review
    assert result.status == "done" and result.handoff_note == "checks pass"
    assert [a["kind"] for a in result.actions] == ["write", "run_tests", "spec_review", "write", "run_tests", "done"]
    assert (repo / "tests" / "test_calc_checks.py").read_text(encoding="utf-8") == tests

    ws.materialize({"calc.py": CALC_STUB}, repo)
    tested = ScriptedChat(write_reply("calc.py", CALC_GOOD, after=""), write_reply("tests/test_calc2_checks.py", tests,
                                                                                  after="RUN_TESTS"), "DONE: done")
    assert run(repo, tested, settings=settings, request=request).status == "done"  # already wrote tests: no review
    reader = run(repo, ScriptedChat("READ calc.py", "DONE: looked"), settings=settings, request=request)
    assert reader.status == "done" and reader.turns_used == 2  # no code written, no review

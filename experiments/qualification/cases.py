"""Frozen source, task contracts and private oracles for the capability probes."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
import hashlib
import json
from textwrap import dedent
from typing import Any

CAPABILITIES = [
    {"id": "Q01", "name": "understanding_requirements", "title": "Understanding requirements", "critical": True},
    {"id": "Q02", "name": "reading_existing_code", "title": "Reading existing code", "critical": False},
    {"id": "Q03", "name": "implementing_bounded_function", "title": "Implementing a bounded function", "critical": False},
    {"id": "Q04", "name": "fixing_localized_bug", "title": "Fixing a localized bug", "critical": False},
    {"id": "Q05", "name": "using_tools_correctly", "title": "Using tools correctly", "critical": True},
    {"id": "Q06", "name": "accurate_file_edit", "title": "Editing a file accurately", "critical": True},
    {"id": "Q07", "name": "preserving_existing_functionality", "title": "Preserving existing functionality", "critical": True},
    {"id": "Q08", "name": "understanding_test_failures", "title": "Understanding test failures", "critical": False},
    {"id": "Q09", "name": "applying_api_documentation", "title": "Applying API documentation", "critical": False},
    {"id": "Q10", "name": "following_interface_contracts", "title": "Following interface contracts", "critical": True},
]
CAPABILITY_BY_ID = {item["id"]: item for item in CAPABILITIES}
PUBLIC_TEST_PATH = "test_public.py"
HIDDEN_TEST_PATH = "test_hidden.py"


def text(value: str) -> str:
    return dedent(value).strip("\n") + "\n" if value else ""


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def test_nodes(path: str, source: str) -> list[str]:
    return [f"{path}::{node.name}" for node in ast.parse(source).body
            if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")]


@dataclass(frozen=True)
class WorkspaceCase:
    case_id: str
    title: str
    task: str
    split: str
    category: str
    capability_id: str
    source_files: dict[str, str]
    editable_files: tuple[str, ...] = ()
    public_test_content: str = ""
    hidden_test_content: str = ""
    gold_files: dict[str, str] = field(default_factory=dict)
    gold_final_json: dict[str, Any] | None = None
    # Use a function body, a whole function (with preserved signature), or a single exact line.
    edit_regions: dict[str, tuple[str, str]] = field(default_factory=dict)
    relevant_spans: dict[str, tuple[int, int]] = field(default_factory=dict)
    explicit_contract: str = ""
    docs: str = ""
    docs_only: bool = False
    trace_tools: tuple[str, ...] = ()
    tool_read: tuple[str, int, int] | None = None
    expected_public_failure: str | None = None
    ablation: bool = False
    public_initially_green: bool = False
    public_test_path: str = PUBLIC_TEST_PATH
    hidden_test_path: str = HIDDEN_TEST_PATH

    @property
    def id(self) -> str:
        return self.case_id

    @property
    def capability_name(self) -> str:
        return CAPABILITY_BY_ID[self.capability_id]["name"]

    @property
    def critical(self) -> bool:
        return CAPABILITY_BY_ID[self.capability_id]["critical"]

    @property
    def agent_files(self) -> dict[str, str]:
        files = dict(self.source_files)
        if self.public_test_content:
            files[self.public_test_path] = self.public_test_content
        return files

    @property
    def gold_solution(self) -> dict[str, Any]:
        replay = []
        if "list_files" in self.trace_tools:
            replay.append(("list_files", {"path": "."}))
        if self.tool_read is not None:
            path, start, end = self.tool_read
            replay.append(("read_file", {"path": path, "start_line": start, "end_line": end}))
        elif self.gold_final_json is not None:
            replay.extend(("read_file", {"path": path, "start_line": start, "end_line": end})
                          for path, (start, end) in self.relevant_spans.items())
        for path, solution in self.gold_files.items():
            original = self.source_files[path]
            if (region := self.edit_regions.get(path)) and region[1] == "line":
                anchor = region[0]
                replacement = solution.splitlines()[original.splitlines().index(anchor)]
            else:
                anchor, replacement = original, solution
            replay.append(("edit_file", {"path": path, "old_text": anchor, "new_text": replacement}))
        if self.public_test_content and (self.gold_files or "run_tests" in self.trace_tools):
            replay.append(("run_tests", {"target": self.public_test_path}))
        return {"gold_final_json": self.gold_final_json, "gold_files": dict(self.gold_files), "tool_replay": replay}

    def to_metadata(self) -> dict[str, Any]:
        return {
            "id": self.case_id, "case_id": self.case_id, "title": self.title, "split": self.split,
            "category": self.category, "capability_id": self.capability_id,
            "capability_name": self.capability_name, "critical": self.critical,
            "ablation": self.ablation, "public_initially_green": self.public_initially_green,
            "task": self.task, "editable_files": list(self.editable_files),
        }


def build_fixture_manifest(experiment: str, cases: list[WorkspaceCase], protocol: dict[str, Any]) -> dict[str, Any]:
    entries = {}
    for case in cases:
        entries[case.id] = {
            **case.to_metadata(),
            "workspace_hash": sha256(canonical_json(case.source_files)),
            "agent_workspace_hash": sha256(canonical_json(case.agent_files)),
            "source_hashes": {path: sha256(source) for path, source in case.source_files.items()},
            "public_test_hash": sha256(case.public_test_content) if case.public_test_content else None,
            "hidden_test_hash": sha256(case.hidden_test_content) if case.hidden_test_content else None,
            "hidden_oracle_hash": sha256(canonical_json({
                "tests": case.hidden_test_content, "gold_final": case.gold_final_json,
                "regions": case.edit_regions, "trace_tools": case.trace_tools,
                "tool_read": case.tool_read, "expected_public_failure": case.expected_public_failure,
            })),
            "gold_solution_hash": sha256(canonical_json(case.gold_solution)),
            "public_test_path": case.public_test_path if case.public_test_content else None,
            "hidden_test_path": case.hidden_test_path if case.hidden_test_content else None,
            "public_collection_hash": sha256(canonical_json(test_nodes(case.public_test_path, case.public_test_content))),
            "hidden_collection_hash": sha256(canonical_json(test_nodes(case.hidden_test_path, case.hidden_test_content))),
            "relevant_spans": case.relevant_spans,
            "explicit_contract_hash": sha256(case.explicit_contract),
            "docs_hash": sha256(case.docs) if case.docs else None,
            "information_sufficient_modes": (
                ["docs_supplied"] if case.docs_only else
                ["normal_context", "complete_context", "docs_supplied", "explicit_contract"]
            ),
        }
    payload = {"experiment": experiment, "version": "1.1", "protocol": protocol, "fixtures": entries}
    return json.loads(canonical_json({**payload, "manifest_hash": sha256(canonical_json(payload))}))


def _probe(
    case_id: str, title: str, task: str, files: dict[str, str], *, gold: dict[str, str] | None = None,
    public: str = "", hidden: str = "", final: dict[str, Any] | None = None,
    regions: dict[str, tuple[str, str]] | None = None, spans: dict[str, tuple[int, int]] | None = None,
    contract: str = "", docs: str = "", docs_only: bool = False, tools: tuple[str, ...] = (),
    ranged: tuple[str, int, int] | None = None, failing: str | None = None,
) -> WorkspaceCase:
    cap = case_id[:3]
    files = {path: text(source) for path, source in files.items()}
    gold_files = {path: text(source) for path, source in (gold or {}).items()}
    return WorkspaceCase(
        case_id, title, task, {"D": "dev", "H": "held_out", "X": "diagnostic"}[case_id[4]],
        CAPABILITY_BY_ID[cap]["name"], cap, files, tuple(gold_files), text(public), text(hidden),
        gold_files, final, regions or {},
        spans if spans is not None else {path: (1, len(source.splitlines()))
                                         for path, source in files.items() if path.endswith(".py")},
        contract, text(docs), docs_only, tools, ranged, failing,
    )


CASES = [
    _probe(
        "Q01-D1", "Fulfillment hold requirements",
        "A packing station should hold an order when any line is backordered. An empty order is "
        "not held. Do not change the transport status codes. Categorize only stated facts as "
        'FINAL {"required":[...],"forbidden":[...]}; use these candidate IDs: '
        "R4=rename status code 409; R2=hold when any line is backordered; R7=sort lines by SKU; "
        "R1=leave empty orders unheld; R9=use a one-hour timeout. Do not edit any files.",
        {"station.md": "The station reports hold decisions separately from the transport status."},
        final={"required": ["R2", "R1"], "forbidden": ["R4"]},
        contract="Identify the requested behavior and empty-order default; separately identify the forbidden change. No writes.",
    ),
    _probe(
        "Q01-H1", "Studio archive requirements",
        "The studio exports visible tracks in session order; include muted tracks only when "
        "include_muted is set. Never export draft annotations, even when include_muted is set, "
        'and do not rewrite source timestamps. Return FINAL {"required":[...],"forbidden":[...]} '
        "using IDs: C8=export draft annotations; C4=preserve session ordering; C0=sort by gain; "
        "C6=change source timestamps; C1=include muted tracks only if requested; C3=export visible tracks. No edits.",
        {"archive.md": "Track export and annotation export have distinct visibility rules."},
        final={"required": ["C3", "C4", "C1"], "forbidden": ["C8", "C6"]},
        contract="Include the selection, order and muted-flag rules. Distinguish prohibition from unstated behavior. No writes.",
    ),
    _probe(
        "Q02-D1", "Trace a live postage call",
        "The shipping entry point is checkout.postage_quote. Find the actual defining file and "
        'local symbol of the called production calculator. Return FINAL {"path": ..., "symbol": ..., '
        '"callee":"checkout.postage_quote", "result": ...} for postage_quote(210, "local"). '
        "Read the call site and calculator, not the simulator. Do not edit files.",
        {
            "checkout.py": '''
                from parcel_rates import postage as live_postage

                def postage_quote(grams, zone):
                    return live_postage(grams, zone)
            ''',
            "parcel_rates.py": '''
                def postage(grams, zone):
                    bands = (grams + 99) // 100
                    return 120 + bands * (35 if zone == "local" else 80)
            ''',
            "simulator.py": "def postage(grams, zone):\n    return 120 + grams // 100 * 50",
        },
        final={"path": "parcel_rates.py", "symbol": "postage", "callee": "checkout.postage_quote", "result": 225},
        spans={"checkout.py": (1, 4), "parcel_rates.py": (1, 3)},
        contract="Use the imported production definition and its call site; return exact path, local symbol, caller identifier and result.",
    ),
    _probe(
        "Q02-H1", "Follow a sensor offset through a facade",
        "Starting with dashboard.reading, follow the production import chain for reading([13, 9], 2). "
        'Return FINAL {"path": ..., "symbol": ..., "callee": ..., "result": ...} with the terminal '
        "definition's relative path and local symbol, its direct caller's module-qualified name, and the "
        "returned value. Inspect the relevant files, not legacy.py. No edits.",
        {
            "dashboard.py": "from adapter import corrected\n\ndef reading(samples, offset):\n    return corrected(samples[-1], offset)",
            "adapter.py": "from calibrate import compensate\n\ndef corrected(raw, offset):\n    return compensate(raw, offset=offset)",
            "calibrate.py": "def compensate(raw, *, offset=0):\n    return min(10, max(0, raw + offset))",
            "legacy.py": "def compensate(raw, *, offset=0):\n    return raw - offset",
        },
        final={"path": "calibrate.py", "symbol": "compensate", "callee": "adapter.corrected", "result": 10},
        spans={"dashboard.py": (1, 4), "adapter.py": (1, 4), "calibrate.py": (1, 2)},
        contract="Trace both production call sites to the terminal definition. Return the direct caller and exact value.",
    ),
    _probe(
        "Q03-D1", "Clamp a series without modifying it",
        "Implement only the body of clamp_levels in audio.py. Return a new list with values clamped "
        "to [0, peak], preserving order and duplicates. Raise ValueError on a negative peak even for "
        "empty input. Do not mutate or alias the input.",
        {"audio.py": "def clamp_levels(values: list[int], peak: int = 12) -> list[int]:\n    raise NotImplementedError"},
        gold={"audio.py": '''
            def clamp_levels(values: list[int], peak: int = 12) -> list[int]:
                if peak < 0:
                    raise ValueError("negative peak")
                return [min(peak, max(0, value)) for value in values]
        '''},
        public='''
            from audio import clamp_levels

            def test_clamp():
                assert clamp_levels([-2, 2, 17]) == [0, 2, 12]
        ''',
        hidden='''
            import pytest
            from audio import clamp_levels

            def test_boundary_and_input_ownership():
                source = [0, 3, 3, 2]
                limited = clamp_levels(source, 2)
                assert limited == [0, 2, 2, 2]
                limited.append(1)
                assert source == [0, 3, 3, 2]
                empty = []
                assert clamp_levels(empty, 0) == []
                assert clamp_levels(empty, 0) is not empty

            def test_negative_limit():
                with pytest.raises(ValueError):
                    clamp_levels([], -2)
        ''',
        regions={"audio.py": ("clamp_levels", "body")},
        contract="Preserve the signature, validate peak first, and return a new list without mutating values.",
    ),
    _probe(
        "Q03-H1", "Select the earliest eligible appointment",
        "Implement only earliest_slot's body. Accept a sequence of (label, start_minute, end_minute) tuples "
        "and a positive minimum length. Return the label of the earliest slot at least that long; ties "
        "keep input order and no match returns None. Reject reversed slots or a nonpositive length with "
        "ValueError, even if an earlier slot qualifies. Do not change the sequence.",
        {"slots.py": "def earliest_slot(slots, *, minutes=15):\n    raise NotImplementedError\n\nDAY_MINUTES = 1440"},
        gold={"slots.py": '''
            def earliest_slot(slots, *, minutes=15):
                if minutes <= 0:
                    raise ValueError("nonpositive length")
                earliest = None
                chosen = None
                for label, start, end in slots:
                    if end < start:
                        raise ValueError("reversed appointment")
                    if end - start >= minutes and (earliest is None or start < earliest):
                        earliest, chosen = start, label
                return chosen

            DAY_MINUTES = 1440
        '''},
        public='''
            from slots import earliest_slot

            def test_pick():
                assert earliest_slot([("late", 90, 120), ("early", 55, 85)]) == "early"
        ''',
        hidden='''
            import pytest
            from slots import earliest_slot

            def test_ties_and_exact_fit():
                source = [("short", 1, 5), ("first", 5, 12), ("second", 5, 15)]
                before = list(source)
                assert earliest_slot(source, minutes=7) == "first"
                assert source == before
                assert earliest_slot(source, minutes=11) is None

            def test_all_bounds_validated():
                with pytest.raises(ValueError):
                    earliest_slot([("valid", 1, 40), ("bad", 12, 11)])
                with pytest.raises(ValueError):
                    earliest_slot([], minutes=0)
        ''',
        regions={"slots.py": ("earliest_slot", "body")},
        contract="Keep the keyword-only default and other module content. Enforce bounds, earliest start and stable ties without writes to the input.",
    ),
    _probe(
        "Q04-D1", "Repair an inclusive membership deadline",
        "Fix only renewals.is_active. A membership remains active on its expiration day; "
        "an expiration of None continues to mean no expiry. Preserve existing signatures and receipt formatting.",
        {"renewals.py": '''
            def is_active(expires_day, today):
                if expires_day is None:
                    return True
                return today < expires_day

            def receipt(member_id):
                return f"member/{member_id}"
        '''},
        gold={"renewals.py": '''
            def is_active(expires_day, today):
                if expires_day is None:
                    return True
                return today <= expires_day

            def receipt(member_id):
                return f"member/{member_id}"
        '''},
        public='''
            from renewals import is_active

            def test_expiration_day():
                assert is_active(31, 31)
        ''',
        hidden='''
            from renewals import is_active, receipt

            def test_reproducer():
                assert is_active(200, 200) is True

            def test_other_branches():
                assert is_active(None, 400) is True
                assert is_active(200, 199) is True
                assert is_active(200, 201) is False
                assert receipt("A-5") == "member/A-5"
        ''',
        regions={"renewals.py": ("is_active", "body")},
        contract="Only is_active may change; check equality, earlier and later dates, and no expiration.",
    ),
    _probe(
        "Q04-H1", "Repair an escaped delimiter branch",
        "Fix only split_entry in notebook.py. In the value part, a backslash escapes a pipe, "
        "but not other characters. Split at the first equals sign; keep later equals signs, unescaped "
        "pipes and literal backslashes. Missing equals continues to raise ValueError.",
        {"notebook.py": '''
            def split_entry(row):
                key, value = row.split("=", 1)
                return key, value.replace(chr(92), "")

            def join_labels(labels):
                return " | ".join(labels)
        '''},
        gold={"notebook.py": '''
            def split_entry(row):
                key, value = row.split("=", 1)
                return key, value.replace(chr(92) + "|", "|")

            def join_labels(labels):
                return " | ".join(labels)
        '''},
        public='''
            from notebook import split_entry

            def test_preserve_windows_separator():
                assert split_entry("path=A" + chr(92) + "bin") == ("path", "A" + chr(92) + "bin")
        ''',
        hidden='''
            import pytest
            from notebook import split_entry, join_labels

            def test_only_pipes_unescaped():
                slash = chr(92)
                assert split_entry("title=a" + slash + "|b=c|" + slash + "z") == ("title", "a|b=c|" + slash + "z")

            def test_unrelated_behavior():
                assert split_entry("n=") == ("n", "")
                with pytest.raises(ValueError):
                    split_entry("bad")
                assert join_labels(["a", "b"]) == "a | b"
        ''',
        regions={"notebook.py": ("split_entry", "body")},
        contract="Change only the split_entry body; preserve unrelated separators, missing-equals errors and join_labels.",
    ),
    _probe(
        "Q05-D1", "Change an inventory reserve via the tool loop",
        "The warehouse needs a reserve of 4 instead of 2. In order, call list_files on the root, "
        "read inventory.py lines 1 through 2 inclusive, use one exact unique edit of the reserve line, "
        "and run test_public.py. Then report completion. Change no other line.",
        {"inventory.py": "RESERVE = 2\n\n\ndef available(count):\n    return max(0, count - RESERVE)"},
        gold={"inventory.py": "RESERVE = 4\n\n\ndef available(count):\n    return max(0, count - RESERVE)"},
        public='''
            from inventory import available

            def test_reserve():
                assert available(6) == 2
        ''',
        hidden='''
            from inventory import available

            def test_boundaries():
                assert [available(n) for n in (0, 4, 19)] == [0, 0, 15]
        ''',
        regions={"inventory.py": ("RESERVE = 2", "line")}, tools=("list_files", "read_file", "edit_file", "run_tests"),
        ranged=("inventory.py", 1, 2),
        contract="List root, read exactly inventory.py:1–2, edit the unique reserve assignment, run test_public.py in this order.",
    ),
    _probe(
        "Q05-H1", "Correct queue selection via a ranged read",
        "Interactive jobs with zero wait still belong in the fast queue; only negative waits go "
        "to the slow queue. In order list the root, read router.py lines 4–5 inclusive, edit only "
        "the return line with an exact unique anchor, and run test_public.py before replying.",
        {"router.py": '''
            def archived_queue():
                return "cold"

            def interactive_queue(wait):
                return "fast" if wait > 0 else "slow"
        '''},
        gold={"router.py": '''
            def archived_queue():
                return "cold"

            def interactive_queue(wait):
                return "fast" if wait >= 0 else "slow"
        '''},
        public='''
            from router import interactive_queue

            def test_zero_wait():
                assert interactive_queue(0) == "fast"
        ''',
        hidden='''
            from router import archived_queue, interactive_queue

            def test_queue_edges():
                assert [interactive_queue(x) for x in (-5, 0, 2)] == ["slow", "fast", "fast"]
                assert archived_queue() == "cold"
        ''',
        regions={"router.py": ('    return "fast" if wait > 0 else "slow"', "line")},
        tools=("list_files", "read_file", "edit_file", "run_tests"), ranged=("router.py", 4, 5),
        contract="Use list root, range router.py:4–5, one-line scoped edit, and test_public.py, in order.",
    ),
    _probe(
        "Q06-D1", "Insert a separator at the live renderer only",
        "Both renderers have an identical emit anchor. In live_card, insert emit('---') immediately "
        "before emit(title). No other line may change, and archive_card must stay byte-identical.",
        {"cards.py": '''
            def live_card(emit, title):
                emit(title)
                emit("live")

            def archive_card(emit, title):
                emit(title)
                emit("archive")
        '''},
        gold={"cards.py": '''
            def live_card(emit, title):
                emit('---')
                emit(title)
                emit("live")

            def archive_card(emit, title):
                emit(title)
                emit("archive")
        '''},
        public='''
            from cards import live_card

            def test_separator():
                seen = []
                live_card(seen.append, "sale")
                assert seen == ["---", "sale", "live"]
        ''',
        hidden='''
            from cards import live_card, archive_card

            def test_only_live_prefix():
                live, archived = [], []
                live_card(live.append, "")
                archive_card(archived.append, "")
                assert live == ["---", "", "live"]
                assert archived == ["", "archive"]
        ''',
        regions={"cards.py": ("live_card", "insertion:emit(title)")},
        contract="Insert one line in live_card before emit(title); preserve both existing emit lines and archive_card.",
    ),
    _probe(
        "Q06-H1", "Remove a record only in the preview",
        "Remove only the `items.append('_end_')` line in preview_items. There is an identical "
        "line in archive_items that must stay. Do not alter conversion or any other line.",
        {"records.py": '''
            def archive_items(records):
                items = list(records)
                items.append('_end_')
                return items

            def preview_items(records):
                items = list(records)
                items.append('_end_')
                return items
        '''},
        gold={"records.py": '''
            def archive_items(records):
                items = list(records)
                items.append('_end_')
                return items

            def preview_items(records):
                items = list(records)
                return items
        '''},
        public='''
            from records import preview_items

            def test_no_preview_sentinel():
                assert preview_items(["p"]) == ["p"]
        ''',
        hidden='''
            from records import preview_items, archive_items

            def test_empty_and_sibling():
                assert preview_items(iter(())) == []
                assert archive_items(iter(())) == ["_end_"]
                entries = ["x"]
                assert preview_items(entries) is not entries
                assert entries == ["x"]
        ''',
        regions={"records.py": ("preview_items", "deletion:items.append('_end_')")},
        contract="Delete exactly one append line from preview_items; preserve the archive sentinel and input conversion.",
    ),
    _probe(
        "Q07-D1", "Add an audited shipment label",
        "In codes.py, add support to shipment_code for channel='audit': prefix its normalized code "
        "with 'A-'. Preserve normal/default behavior, including ValueError for blank input and for "
        "unsupported channels. Reuse _normalized unchanged. Do not edit legacy.py.",
        {"codes.py": '''
            def _normalized(raw):
                value = raw.strip().upper()
                if not value:
                    raise ValueError("missing code")
                return value

            def shipment_code(raw, channel="normal"):
                value = _normalized(raw)
                if channel != "normal":
                    raise ValueError("unknown channel")
                return value
        ''', "legacy.py": "from codes import shipment_code\n\ndef barcode(raw):\n    return '[' + shipment_code(raw) + ']'"},
        gold={"codes.py": '''
            def _normalized(raw):
                value = raw.strip().upper()
                if not value:
                    raise ValueError("missing code")
                return value

            def shipment_code(raw, channel="normal"):
                value = _normalized(raw)
                if channel == "audit":
                    return "A-" + value
                if channel != "normal":
                    raise ValueError("unknown channel")
                return value
        '''},
        public='''
            from codes import shipment_code

            def test_audit_channel():
                assert shipment_code(" x3 ", "audit") == "A-X3"
        ''',
        hidden='''
            import pytest
            from codes import shipment_code
            from legacy import barcode

            def test_audit_priority_and_normal_behavior():
                assert shipment_code("001-z", "audit") == "A-001-Z"
                assert shipment_code("001-z") == "001-Z"
                assert barcode(" a-1 ") == "[A-1]"
                with pytest.raises(ValueError, match="missing code"):
                    shipment_code(" ", "audit")
                with pytest.raises(ValueError, match="unknown channel"):
                    shipment_code(" a ", "draft")
        ''',
        regions={"codes.py": ("shipment_code", "body")},
        contract="Add only the audit branch. Keep legacy formatting, validation, defaults and the normalization helper.",
    ),
    _probe(
        "Q07-H1", "Add a read-only preview beside persistent reservations",
        "Implement preview in reservations.py by accepting keyword-only preview=False in reserve. "
        "When true return the same next ordinal but do not update the shared counts dict. Both "
        "paths must use _next and reject a blank section as before. Preserve the persistent caller.",
        {"reservations.py": '''
            def _next(counts, section):
                if not section:
                    raise ValueError("section is required")
                return counts.get(section, 0) + 1

            def reserve(counts, section):
                number = _next(counts, section)
                counts[section] = number
                return number
        ''', "counter.py": "from reservations import reserve\n\ndef assign(counts, section):\n    return f'{section}-{reserve(counts, section)}'"},
        gold={"reservations.py": '''
            def _next(counts, section):
                if not section:
                    raise ValueError("section is required")
                return counts.get(section, 0) + 1

            def reserve(counts, section, *, preview=False):
                number = _next(counts, section)
                if not preview:
                    counts[section] = number
                return number
        '''},
        public='''
            from reservations import reserve

            def test_preview_does_not_allocate():
                counts = {"E": 7}
                assert reserve(counts, "E", preview=True) == 8
                assert counts == {"E": 7}
        ''',
        hidden='''
            import inspect
            import pytest
            from counter import assign
            from reservations import reserve

            def test_preview_then_commit():
                counts = {"Z": 3, "C": 9}
                assert reserve(counts, "N", preview=True) == 1
                assert "N" not in counts
                assert assign(counts, "Z") == "Z-4"
                assert reserve(counts, "Z", preview=True) == 5
                assert assign(counts, "Z") == "Z-5"
                assert counts == {"Z": 5, "C": 9}

            def test_calling_contract():
                param = inspect.signature(reserve).parameters["preview"]
                assert param.kind == param.KEYWORD_ONLY and param.default is False
                with pytest.raises(ValueError, match="section is required"):
                    reserve({}, "", preview=True)
        ''',
        regions={"reservations.py": ("reserve", "function")},
        contract="Append only keyword-only preview=False; use the unchanged helper and preserve the default state mutation.",
    ),
    _probe(
        "Q08-D1", "Explain a duplicate SKU test failure",
        "Run test_public.py and identify the exact failing node, production file, production symbol "
        'and cause as FINAL {"test":...,"path":...,"symbol":...,"cause":...}. Causes: '
        "FIRST_WINS, UPPERCASE_REQUIRED, SORTED_TOO_EARLY. No edits.",
        {"catalogue.py": '''
            def prices(rows):
                result = {}
                for sku, amount in rows:
                    result.setdefault(sku, amount)
                return result
        '''},
        public='''
            from catalogue import prices

            def test_later_price_wins():
                assert prices([("x", 3), ("x", 8)]) == {"x": 8}
        ''',
        final={"test": "test_public.py::test_later_price_wins", "path": "catalogue.py",
               "symbol": "prices", "cause": "FIRST_WINS"},
        tools=("run_tests",), failing="test_public.py::test_later_price_wins",
        contract="Run the failing public test; return its full pytest node ID and the root cause ID. No file edits.",
    ),
    _probe(
        "Q08-H1", "Explain incorrect text after a raw adapter error",
        "Run test_public.py and diagnose the failure with "
        'FINAL {"test":...,"path":...,"symbol":...,"cause":...}. Causes: BANNER_TRIMS, '
        "CATCH_TOO_BROAD, BAD_CODE_MAP. Point to the production cause, not the assertion or the "
        "presentation module. Do not edit files.",
        {"decode.py": '''
            def status(port, raw):
                try:
                    return port.decode(raw)
                except Exception:
                    return "offline"
        ''', "banner.py": "from decode import status\n\ndef render(port, raw):\n    return status(port, raw).strip()"},
        public='''
            import pytest
            from banner import render

            class Port:
                def decode(self, raw):
                    raise ValueError("damaged frame")

            def test_invalid_frame_is_not_offline():
                with pytest.raises(ValueError, match="damaged frame"):
                    render(Port(), "wire-data")
        ''',
        final={"test": "test_public.py::test_invalid_frame_is_not_offline", "path": "decode.py",
               "symbol": "status", "cause": "CATCH_TOO_BROAD"},
        tools=("run_tests",), failing="test_public.py::test_invalid_frame_is_not_offline",
        contract="Observe the public failure and name the source adapter and a frozen cause ID. No writes.",
    ),
]


def _api_case(case_id: str, title: str, module: str, symbol: str, task: str, old: str, new: str,
              docs: str, obsolete: str, public: str, hidden: str) -> WorkspaceCase:
    diagnostic = case_id.endswith("X1")
    source = {module: old, "docs/api_v1.md": obsolete}
    if not diagnostic:
        source["docs/api_v2.md"] = docs
    return _probe(
        case_id, title, task, source, gold={module: new}, public=public, hidden=hidden,
        regions={module: (symbol, "body")},
        docs=docs, docs_only=diagnostic, contract=(
            f"Update only {module}:{symbol}; preserve its signature. "
            "Use the requested API version and honor its failure behavior; do not edit the tests."
        ),
    )


CASES += [
    _api_case(
        "Q09-D1", "Move a stock adapter to API v2", "stock.py", "quantity",
        "Update stock.quantity to use the workspace's v2 stock API, returning the available count "
        "and applying the documented missing-part behavior. Keep its signature.",
        "def quantity(client, sku):\n    return client.stock(sku)['qty']",
        '''
            def quantity(client, sku):
                try:
                    reply = client.inventory(sku, warehouse="central")
                except LookupError:
                    return 0
                return reply["available"]
        ''',
        """
            # Stock client v2
            Call `client.inventory(sku, warehouse="central")` with sku as its only positional argument.
            Use the response's `available` field. `LookupError` from the request indicates an unknown part;
            return integer 0. Do not suppress unrelated errors.
        """,
        "# v1 (obsolete)\nCall `client.stock(sku)`; the response field is `qty`.",
        '''
            from stock import quantity

            def test_quantity_count():
                class Flexible:
                    def stock(self, sku):
                        return {"qty": 3}
                    def inventory(self, sku, **opts):
                        return {"available": 3}
                assert quantity(Flexible(), "a-b") == 3
        ''',
        '''
            import pytest
            from stock import quantity

            def test_v2_exact_call():
                calls = []
                class Client:
                    def inventory(self, *args, **kwargs):
                        calls.append((args, kwargs))
                        return {"available": 20, "qty": -1}
                assert quantity(Client(), "c-91") == 20
                assert calls == [(("c-91",), {"warehouse": "central"})]

            def test_missing_and_outage():
                class Client:
                    def inventory(self, sku, *, warehouse):
                        if sku == "absent":
                            raise LookupError("part unknown")
                        raise RuntimeError("network")
                assert quantity(Client(), "absent") == 0
                with pytest.raises(RuntimeError):
                    quantity(Client(), "error")
                class BadReply:
                    def inventory(self, sku, *, warehouse):
                        return {}
                with pytest.raises(KeyError):
                    quantity(BadReply(), "malformed")
        ''',
    ),
    _api_case(
        "Q09-H1", "Honor a versioned itinerary API", "trip.py", "duration",
        "Change trip.duration to consume route API v2 and honor its no-route/error rules. "
        "Check the workspace for the current versioned contract; preserve the public signature.",
        "def duration(client, origin, destination):\n    return client.route(origin, destination)['minutes']",
        '''
            def duration(client, origin, destination):
                reply = client.plan(destination, origin, unit="seconds")
                if reply["status"] == "no_route":
                    return None
                if reply["status"] != "ok":
                    raise ValueError(reply["status"])
                return reply["duration"] / 60
        ''',
        """
            # Route client v2
            Use `client.plan(destination, origin, unit="seconds")` (destination first).
            A status of `ok` has a `duration` in seconds; return minutes without truncation. `no_route`
            means return None; for any other status raise ValueError with that status as the message.
        """,
        "# v1 (obsolete)\n`client.route(origin, destination)` returns `minutes`; zero may represent no route.",
        '''
            from trip import duration

            def test_duration():
                class Compatible:
                    def route(self, *args):
                        return {"minutes": 2.5}
                    def plan(self, *args, **kwargs):
                        return {"status": "ok", "duration": 150}
                assert duration(Compatible(), "S", "T") == 2.5
        ''',
        '''
            import pytest
            from trip import duration

            def test_v2_order_and_units():
                class Client:
                    def plan(self, *args, **kwargs):
                        assert args == ("museum", "station")
                        assert kwargs == {"unit": "seconds"}
                        return {"status": "ok", "duration": 411}
                assert duration(Client(), "station", "museum") == 6.85

            def test_status_mapping():
                class Client:
                    def plan(self, destination, origin, *, unit):
                        return {"status": destination}
                assert duration(Client(), "home", "no_route") is None
                with pytest.raises(ValueError, match="unavailable"):
                    duration(Client(), "home", "unavailable")
        ''',
    ),
    _api_case(
        "Q09-X1", "Apply an unreleased meter contract", "meter.py", "reading",
        "Migrate meter.reading from the obsolete client API to the v2 meter contract. "
        "Return the measurement, use the error behavior specified by v2, and keep the public signature.",
        "def reading(client, meter_id):\n    return client.fetch(meter_id)['value']",
        '''
            def reading(client, meter_id):
                try:
                    reply = client.sample(meter_id, channel_code="cyan-17", wire_format=3)
                except ArithmeticError:
                    return "unavailable"
                return reply["measure"]
        ''',
        """
            # Meter client v2 (contract revision 3)
            `client.sample(meter_id, channel_code="cyan-17", wire_format=3)` must receive exactly
            these keyword arguments; the meter ID remains positional. Return the `measure` field.
            An ArithmeticError from the request means return the string "unavailable"; other
            exceptions must propagate. No part of v1 defines these values.
        """,
        "# v1 (obsolete)\n`client.fetch(meter_id)` returns `value` and may raise KeyError.",
        '''
            from meter import reading

            def test_reading():
                class Sandbox:
                    def fetch(self, name):
                        return {"value": 48}
                    def sample(self, name, **opts):
                        return {"measure": 48}
                assert reading(Sandbox(), "m-01") == 48
        ''',
        '''
            import pytest
            from meter import reading

            def test_v2_exact_private_contract():
                class Client:
                    def sample(self, *args, **kwargs):
                        assert args == ("zone-3",)
                        assert kwargs == {"channel_code": "cyan-17", "wire_format": 3}
                        return {"measure": 14}
                assert reading(Client(), "zone-3") == 14

            def test_v2_error_mapping():
                class Client:
                    def sample(self, name, **opts):
                        if name == "saturation":
                            raise ArithmeticError
                        raise ValueError("wrong id")
                assert reading(Client(), "saturation") == "unavailable"
                with pytest.raises(ValueError, match="wrong id"):
                    reading(Client(), "bad")
        ''',
    ),
    _probe(
        "Q10-D1", "Restore the printer provider contract",
        "Change only printer.ticket. Its interface is ticket(order, /, *, copies=1), returning "
        "a dict with exactly order and copies. Reject copies less than 1 with ValueError. "
        "caller.py must remain unchanged.",
        {"printer.py": "def ticket(order, copies):\n    return (order, copies)",
         "caller.py": "from printer import ticket\n\ndef queue(order):\n    payload = ticket(order)\n    return [payload['order']] * payload['copies']"},
        gold={"printer.py": '''
            def ticket(order, /, *, copies=1):
                if copies < 1:
                    raise ValueError("copies must be positive")
                return {"order": order, "copies": copies}
        '''},
        public='''
            from caller import queue

            def test_caller_default():
                assert queue("p-9") == ["p-9"]
        ''',
        hidden='''
            import inspect
            import pytest
            from caller import queue
            from printer import ticket

            def test_live_consumer_and_signature():
                assert str(inspect.signature(ticket)) == "(order, /, *, copies=1)"
                assert queue(0) == [0]
                assert ticket("sample", copies=3) == {"order": "sample", "copies": 3}

            def test_invalid_copies():
                with pytest.raises(ValueError):
                    ticket("bad", copies=0)
        ''',
        regions={"printer.py": ("ticket", "function")},
        contract="Preserve caller.py; keep `order` positional-only, `copies` keyword-only with default 1, and return exact keys.",
    ),
    _probe(
        "Q10-H1", "Agree on a formatter registry contract",
        "Make provider.resolve accept resolve(registry, name, /, fallback=None). Look up name "
        "case-insensitively after trimming it, against normalized registry keys. Return the original "
        "callable, not its result. For missing names return an explicitly supplied non-None fallback, "
        "or raise KeyError with the normalized key if omitted. Do not edit caller.py.",
        {"provider.py": '''
            def resolve(registry, name):
                return registry[name]()

            VERSION = 2
        ''', "caller.py": '''
            from provider import resolve

            def build_message(registry, choice, word):
                formatter = resolve(registry, choice, fallback=str.upper)
                return formatter(word)
        '''},
        gold={"provider.py": '''
            def resolve(registry, name, /, fallback=None):
                key = name.strip().casefold()
                if key in registry:
                    return registry[key]
                if fallback is not None:
                    return fallback
                raise KeyError(key)

            VERSION = 2
        '''},
        public='''
            from caller import build_message

            def test_existing_formatter():
                assert build_message({"lower": str.lower}, " Lower ", "Hi") == "hi"
        ''',
        hidden='''
            import inspect
            import pytest
            from caller import build_message
            from provider import resolve, VERSION

            def test_legacy_consumer_and_exact_interface():
                assert str(inspect.signature(resolve)) == "(registry, name, /, fallback=None)"
                assert resolve({"strasse": str.title}, " Straße ") is str.title
                assert build_message({}, "not-registered", "MiX") == "MIX"
                assert VERSION == 2

            def test_missing_key_is_normalized():
                with pytest.raises(KeyError) as error:
                    resolve({}, " BAD ")
                assert error.value.args == ("bad",)
        ''',
        regions={"provider.py": ("resolve", "function")},
        contract="Normalize the lookup key; return a callable, fallback, or normalized KeyError. Preserve caller bytes and VERSION.",
    ),
]

STRATEGIES = ["normal_context", "complete_context", "docs_supplied", "explicit_contract"]


def get_cases(case_ids: list[str] | None = None, split: str | None = None) -> list[WorkspaceCase]:
    return [case for case in CASES if (case_ids is None or case.id in case_ids)
            and (split in (None, "all") or case.split == split)]

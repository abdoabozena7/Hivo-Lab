"""Experiment 8 development task fixtures (split "dev").

Four small flat-layout repositories used to tune and debug the local pipeline:

* ``DEV-IMPORT`` (decomposable): resumable background imports with duplicate protection, progress reporting and
  recovery after a simulated worker crash. Three independent components meet only in ``importer.py``.
* ``DEV-BILLING`` (decomposable): invoice totals from independent tax, discount and money-formatting rules that
  meet only in ``invoice.py``.
* ``DEV-DEBUG`` (debugging): a billing symptom whose root cause is a unit mismatch in another module, masked by a
  compensating workaround in a third module.
* ``DEV-CONTROL`` (control): one new option on one function; a single worker suffices.

Only ``request``, ``files`` and the public tests may reach a model. Hidden tests, reference solutions, component
metadata and notes stay sealed. Every repository is deterministic and uses the standard library only.
"""

from __future__ import annotations

from .types import CATEGORY_CONTROL, CATEGORY_DEBUGGING, CATEGORY_DECOMPOSABLE, SPLIT_DEV, TaskFixture

DEV_FIXTURE_IDS = ("DEV-IMPORT", "DEV-BILLING", "DEV-DEBUG", "DEV-CONTROL")


def _src(text: str) -> str:
    """Normalize an embedded file: no leading blank line and exactly one trailing newline."""
    return text.lstrip("\n").rstrip() + "\n"


def _paragraphs(*blocks: str) -> str:
    """Join hand-wrapped paragraphs into single lines separated by blank lines."""
    return "\n\n".join(" ".join(block.split()) for block in blocks)


# ----------------------------------------------------------------------------------------------------------------
# DEV-IMPORT: resumable background imports (decomposable)
# ----------------------------------------------------------------------------------------------------------------

_IMPORT_REQUEST = _paragraphs(
    """
    Our record import (`importer.run_import`) should work as a resumable background job, but today it simply loops
    over the records: when the worker crashes halfway, the next run starts again from the first record and imports
    everything twice, duplicate records get imported again, and we cannot see how far an import got. Please add
    resumable background imports with duplicate protection, progress reporting and recovery after a worker crash.
    """,
    """
    `records.py` is shared and must not change. It defines `Record(record_id, payload)`, the `WorkerCrash`
    exception and `SimulatedWorker`, our deterministic stand-in for the background worker: calling it with a record
    appends `record.record_id` to its `imported` list, and with `crash_on=n` its n-th call raises `WorkerCrash`
    instead of importing anything.
    """,
    """
    The import state must survive restarts, so it lives in small JSON files. `checkpoint_store.CheckpointStore(path)`
    keeps the last committed position in the JSON file at `path` (a string). `load()` returns the stored position,
    or 0 when the file does not exist. `save(position)` writes `{"position": position}`, replacing the previous
    value; a negative position raises `ValueError` and leaves the stored value unchanged. `clear()` deletes the file
    and does nothing when it is already missing. A new `CheckpointStore` on the same path sees the saved value.
    """,
    """
    `dedupe.DedupeRegistry(path)` remembers the ids of imported records in the JSON file at `path`, stored as a
    sorted list without duplicates; ids already in the file are loaded when the registry is created (a missing file
    means no ids). `seen(record_id)` returns `True` or `False`. `mark(record_id)` adds the id and rewrites the file
    immediately; marking an id again changes nothing, and an empty id raises `ValueError` without recording
    anything. `len(registry)` is the number of distinct ids.
    """,
    """
    `progress.ProgressTracker(total, callback=None)` reports progress; a negative `total` raises `ValueError`.
    `report(processed)` builds the event `{"processed": processed, "total": total, "percent": percent}` with
    `percent = round(100 * processed / total, 1)` (100.0 when `total` is 0), appends it to the tracker's `events`
    list, passes it to `callback` when one was given, and returns it. A `processed` value below 0 or above `total`
    raises `ValueError` and records nothing.
    """,
    """
    `importer.run_import(records, worker, state_dir, on_progress=None)` handles the list of records in order,
    starting at the saved checkpoint. `state_dir` is an existing directory that holds the import state: a
    `CheckpointStore` on `checkpoint.json` and a `DedupeRegistry` on `seen_ids.json`. A record whose id was already
    imported (earlier in the same batch or in an earlier run) is skipped without calling the worker; any other
    record is imported by calling `worker(record)`, and then its id is marked. After each handled record, imported
    or skipped, the checkpoint is saved as the number of records handled so far (the record's index + 1), and one
    progress event with that number and `total = len(records)` is reported to `on_progress` when it is given. If
    the worker raises `WorkerCrash`, the exception propagates to the caller: everything handled before the crash
    stays committed and the crashed record does not, so calling `run_import` again with the same records and
    `state_dir` resumes at the crashed record and never passes an already imported record to the worker again.
    When all records are handled, the checkpoint is cleared but the seen ids are kept, so importing the same batch
    again imports nothing and counts every record as skipped. `run_import` returns
    `{"imported": ..., "skipped": ..., "resumed_from": ...}`: how many records this call imported and skipped
    (records before its starting position are not handled again) and the position it started from.
    """,
    """
    Keep everything deterministic: no threads, sleeps, clocks or randomness.
    """,
)

_IMPORT_RECORDS = _src(r'''
"""Shared data model for background record imports. Do not change this file."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Record:
    """One source record; `record_id` identifies duplicates."""

    record_id: str
    payload: dict = field(default_factory=dict)


class WorkerCrash(RuntimeError):
    """Raised when the background worker dies while importing a record."""


class SimulatedWorker:
    """Deterministic stand-in for the background worker.

    Calling it with a record imports the record by appending `record.record_id` to `imported`.
    With `crash_on=n`, the n-th call raises `WorkerCrash` instead and imports nothing.
    """

    def __init__(self, crash_on: int | None = None) -> None:
        self.crash_on = crash_on
        self.calls = 0
        self.imported: list[str] = []

    def __call__(self, record: Record) -> None:
        self.calls += 1
        if self.crash_on is not None and self.calls == self.crash_on:
            raise WorkerCrash(f"worker crashed on call {self.calls}")
        self.imported.append(record.record_id)
''')

_IMPORT_CHECKPOINT_STUB = _src(r'''
"""Persistent checkpoint for resumable imports."""

from __future__ import annotations


class CheckpointStore:
    """Keeps the last committed import position in a JSON file at `path`."""

    def __init__(self, path: str) -> None:
        self.path = path

    def load(self) -> int:
        raise NotImplementedError

    def save(self, position: int) -> None:
        raise NotImplementedError

    def clear(self) -> None:
        raise NotImplementedError
''')

_IMPORT_DEDUPE_STUB = _src(r'''
"""Registry of record ids that were already imported."""

from __future__ import annotations


class DedupeRegistry:
    """Remembers imported record ids in a JSON file at `path` so they survive restarts."""

    def __init__(self, path: str) -> None:
        self.path = path

    def seen(self, record_id: str) -> bool:
        raise NotImplementedError

    def mark(self, record_id: str) -> None:
        raise NotImplementedError

    def __len__(self) -> int:
        raise NotImplementedError
''')

_IMPORT_PROGRESS_STUB = _src(r'''
"""Progress reporting for long-running imports."""

from __future__ import annotations

from typing import Callable


class ProgressTracker:
    """Builds progress events for `total` records and forwards them to an optional callback."""

    def __init__(self, total: int, callback: Callable[[dict], None] | None = None) -> None:
        self.total = total
        self.callback = callback
        self.events: list[dict] = []

    def report(self, processed: int) -> dict:
        raise NotImplementedError
''')

_IMPORT_IMPORTER_BASE = _src(r'''
"""Background record import job."""

from __future__ import annotations

from typing import Callable

from records import Record


def run_import(
    records: list[Record],
    worker: Callable[[Record], None],
    state_dir: str,
    on_progress: Callable[[dict], None] | None = None,
) -> dict:
    """Import `records` in order by handing each one to `worker`."""
    imported = 0
    for record in records:
        worker(record)
        imported += 1
    return {"imported": imported, "skipped": 0, "resumed_from": 0}
''')

_IMPORT_PUBLIC_TEST = _src(r'''
"""Smoke checks for resumable imports."""

from __future__ import annotations

from pathlib import Path

import pytest

from checkpoint_store import CheckpointStore
from dedupe import DedupeRegistry
from importer import run_import
from progress import ProgressTracker
from records import Record, SimulatedWorker, WorkerCrash


def _records(*ids: str) -> list[Record]:
    return [Record(record_id) for record_id in ids]


def test_plain_import_calls_worker_in_order(tmp_path: Path) -> None:
    worker = SimulatedWorker()
    result = run_import(_records("a", "b", "c"), worker, str(tmp_path))
    assert worker.imported == ["a", "b", "c"]
    assert result == {"imported": 3, "skipped": 0, "resumed_from": 0}


def test_checkpoint_survives_restart(tmp_path: Path) -> None:
    CheckpointStore(str(tmp_path / "cp.json")).save(4)
    assert CheckpointStore(str(tmp_path / "cp.json")).load() == 4


def test_dedupe_remembers_marked_ids(tmp_path: Path) -> None:
    registry = DedupeRegistry(str(tmp_path / "seen.json"))
    registry.mark("r1")
    assert registry.seen("r1") is True
    assert registry.seen("r2") is False


def test_progress_event_shape() -> None:
    assert ProgressTracker(4).report(1) == {"processed": 1, "total": 4, "percent": 25.0}


def test_resume_after_crash_does_not_reimport(tmp_path: Path) -> None:
    records = _records("a", "b", "c", "d")
    crashing = SimulatedWorker(crash_on=3)
    with pytest.raises(WorkerCrash):
        run_import(records, crashing, str(tmp_path))
    healthy = SimulatedWorker()
    result = run_import(records, healthy, str(tmp_path))
    assert crashing.imported + healthy.imported == ["a", "b", "c", "d"]
    assert result == {"imported": 2, "skipped": 0, "resumed_from": 2}
''')

_IMPORT_CHECKPOINT_REF = _src(r'''
"""Persistent checkpoint for resumable imports."""

from __future__ import annotations

import json
import os


class CheckpointStore:
    """Keeps the last committed import position in a JSON file at `path`."""

    def __init__(self, path: str) -> None:
        self.path = path

    def load(self) -> int:
        """The saved position, or 0 when nothing was saved."""
        if not os.path.exists(self.path):
            return 0
        with open(self.path, encoding="utf-8") as handle:
            return int(json.load(handle)["position"])

    def save(self, position: int) -> None:
        """Replace the saved position; negative positions are rejected."""
        if position < 0:
            raise ValueError(f"position must be >= 0, got {position}")
        with open(self.path, "w", encoding="utf-8") as handle:
            json.dump({"position": position}, handle)

    def clear(self) -> None:
        """Forget the saved position (no error when nothing was saved)."""
        if os.path.exists(self.path):
            os.remove(self.path)
''')

_IMPORT_DEDUPE_REF = _src(r'''
"""Registry of record ids that were already imported."""

from __future__ import annotations

import json
import os


class DedupeRegistry:
    """Remembers imported record ids in a JSON file at `path` so they survive restarts."""

    def __init__(self, path: str) -> None:
        self.path = path
        self._ids: set[str] = set()
        if os.path.exists(path):
            with open(path, encoding="utf-8") as handle:
                self._ids = set(json.load(handle))

    def seen(self, record_id: str) -> bool:
        return record_id in self._ids

    def mark(self, record_id: str) -> None:
        """Remember `record_id` and persist the sorted id list immediately."""
        if not record_id:
            raise ValueError("record_id must not be empty")
        if record_id in self._ids:
            return
        self._ids.add(record_id)
        with open(self.path, "w", encoding="utf-8") as handle:
            json.dump(sorted(self._ids), handle)

    def __len__(self) -> int:
        return len(self._ids)
''')

_IMPORT_PROGRESS_REF = _src(r'''
"""Progress reporting for long-running imports."""

from __future__ import annotations

from typing import Callable


class ProgressTracker:
    """Builds progress events for `total` records and forwards them to an optional callback."""

    def __init__(self, total: int, callback: Callable[[dict], None] | None = None) -> None:
        if total < 0:
            raise ValueError(f"total must be >= 0, got {total}")
        self.total = total
        self.callback = callback
        self.events: list[dict] = []

    def report(self, processed: int) -> dict:
        """Record, forward and return the event for `processed` handled records."""
        if processed < 0 or processed > self.total:
            raise ValueError(f"processed must be between 0 and {self.total}, got {processed}")
        percent = 100.0 if self.total == 0 else round(100 * processed / self.total, 1)
        event = {"processed": processed, "total": self.total, "percent": percent}
        self.events.append(event)
        if self.callback is not None:
            self.callback(event)
        return event
''')

_IMPORT_IMPORTER_REF = _src(r'''
"""Background record import job: resumable, duplicate-safe and crash-tolerant."""

from __future__ import annotations

import os
from typing import Callable

from checkpoint_store import CheckpointStore
from dedupe import DedupeRegistry
from progress import ProgressTracker
from records import Record

CHECKPOINT_FILE = "checkpoint.json"
SEEN_IDS_FILE = "seen_ids.json"


def run_import(
    records: list[Record],
    worker: Callable[[Record], None],
    state_dir: str,
    on_progress: Callable[[dict], None] | None = None,
) -> dict:
    """Import `records` in order, resuming at the saved checkpoint and skipping already imported ids."""
    checkpoint = CheckpointStore(os.path.join(state_dir, CHECKPOINT_FILE))
    registry = DedupeRegistry(os.path.join(state_dir, SEEN_IDS_FILE))
    progress = ProgressTracker(len(records), callback=on_progress)
    start = checkpoint.load()
    imported = skipped = 0
    for index in range(start, len(records)):
        record = records[index]
        if registry.seen(record.record_id):
            skipped += 1
        else:
            worker(record)  # a WorkerCrash propagates before this record is committed
            registry.mark(record.record_id)
            imported += 1
        checkpoint.save(index + 1)
        progress.report(index + 1)
    checkpoint.clear()
    return {"imported": imported, "skipped": skipped, "resumed_from": start}
''')

_IMPORT_HIDDEN_CHECKPOINT = _src(r'''
"""Acceptance tests for the import checkpoint store."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from checkpoint_store import CheckpointStore


def test_missing_file_loads_zero(tmp_path: Path) -> None:
    assert CheckpointStore(str(tmp_path / "missing.json")).load() == 0


def test_save_writes_position_json(tmp_path: Path) -> None:
    path = tmp_path / "checkpoint.json"
    CheckpointStore(str(path)).save(7)
    assert json.loads(path.read_text(encoding="utf-8")) == {"position": 7}


def test_latest_save_wins_across_instances(tmp_path: Path) -> None:
    path = str(tmp_path / "checkpoint.json")
    store = CheckpointStore(path)
    store.save(2)
    store.save(5)
    assert CheckpointStore(path).load() == 5


def test_negative_position_rejected_and_value_kept(tmp_path: Path) -> None:
    store = CheckpointStore(str(tmp_path / "checkpoint.json"))
    store.save(3)
    with pytest.raises(ValueError):
        store.save(-1)
    assert store.load() == 3


def test_clear_removes_file_and_tolerates_missing_file(tmp_path: Path) -> None:
    path = tmp_path / "checkpoint.json"
    store = CheckpointStore(str(path))
    store.save(9)
    store.clear()
    assert not path.exists()
    assert store.load() == 0
    store.clear()
''')

_IMPORT_HIDDEN_DEDUPE = _src(r'''
"""Acceptance tests for the duplicate-protection registry."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dedupe import DedupeRegistry


def test_new_registry_is_empty(tmp_path: Path) -> None:
    registry = DedupeRegistry(str(tmp_path / "seen_ids.json"))
    assert len(registry) == 0
    assert registry.seen("a") is False


def test_marked_ids_are_seen(tmp_path: Path) -> None:
    registry = DedupeRegistry(str(tmp_path / "seen_ids.json"))
    registry.mark("a")
    assert registry.seen("a") is True
    assert registry.seen("b") is False


def test_ids_survive_restart(tmp_path: Path) -> None:
    path = str(tmp_path / "seen_ids.json")
    first = DedupeRegistry(path)
    first.mark("x1")
    first.mark("x2")
    second = DedupeRegistry(path)
    assert second.seen("x1") is True and second.seen("x2") is True
    assert len(second) == 2


def test_file_holds_sorted_ids_without_duplicates(tmp_path: Path) -> None:
    path = tmp_path / "seen_ids.json"
    registry = DedupeRegistry(str(path))
    for record_id in ["b", "a", "b", "c"]:
        registry.mark(record_id)
    assert json.loads(path.read_text(encoding="utf-8")) == ["a", "b", "c"]
    assert len(registry) == 3


def test_empty_id_rejected(tmp_path: Path) -> None:
    registry = DedupeRegistry(str(tmp_path / "seen_ids.json"))
    with pytest.raises(ValueError):
        registry.mark("")
    assert len(registry) == 0
''')

_IMPORT_HIDDEN_PROGRESS = _src(r'''
"""Acceptance tests for import progress reporting."""

from __future__ import annotations

import pytest

from progress import ProgressTracker


def test_report_returns_and_records_event() -> None:
    tracker = ProgressTracker(4)
    event = tracker.report(1)
    assert event == {"processed": 1, "total": 4, "percent": 25.0}
    assert tracker.events == [event]


def test_percent_is_rounded_to_one_decimal() -> None:
    tracker = ProgressTracker(3)
    assert [tracker.report(n)["percent"] for n in (0, 1, 2, 3)] == [0.0, 33.3, 66.7, 100.0]


def test_zero_total_reports_complete() -> None:
    assert ProgressTracker(0).report(0) == {"processed": 0, "total": 0, "percent": 100.0}


def test_callback_receives_every_event_in_order() -> None:
    received: list[dict] = []
    tracker = ProgressTracker(2, callback=received.append)
    tracker.report(1)
    tracker.report(2)
    expected = [
        {"processed": 1, "total": 2, "percent": 50.0},
        {"processed": 2, "total": 2, "percent": 100.0},
    ]
    assert received == expected
    assert tracker.events == expected


def test_invalid_values_rejected() -> None:
    with pytest.raises(ValueError):
        ProgressTracker(-1)
    tracker = ProgressTracker(3)
    with pytest.raises(ValueError):
        tracker.report(4)
    with pytest.raises(ValueError):
        tracker.report(-1)
    assert tracker.events == []
''')

_IMPORT_HIDDEN_IMPORTER = _src(r'''
"""Acceptance tests for resumable, duplicate-safe background imports."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dedupe import DedupeRegistry
from importer import run_import
from records import Record, SimulatedWorker, WorkerCrash


def _records(*ids: str) -> list[Record]:
    return [Record(record_id, {"row": index}) for index, record_id in enumerate(ids)]


def _json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def test_unique_records_are_imported_in_order(tmp_path: Path) -> None:
    worker = SimulatedWorker()
    result = run_import(_records("a", "b", "c"), worker, str(tmp_path))
    assert worker.imported == ["a", "b", "c"]
    assert result == {"imported": 3, "skipped": 0, "resumed_from": 0}


def test_duplicates_within_a_batch_are_skipped(tmp_path: Path) -> None:
    worker = SimulatedWorker()
    result = run_import(_records("a", "b", "a", "c", "b"), worker, str(tmp_path))
    assert worker.imported == ["a", "b", "c"]
    assert result == {"imported": 3, "skipped": 2, "resumed_from": 0}


def test_rerunning_a_finished_batch_imports_nothing(tmp_path: Path) -> None:
    records = _records("a", "b")
    run_import(records, SimulatedWorker(), str(tmp_path))
    again = SimulatedWorker()
    result = run_import(records, again, str(tmp_path))
    assert again.calls == 0
    assert result == {"imported": 0, "skipped": 2, "resumed_from": 0}


def test_crash_propagates_and_next_run_resumes_at_crashed_record(tmp_path: Path) -> None:
    records = _records("a", "b", "c", "d", "e")
    crashing = SimulatedWorker(crash_on=3)
    with pytest.raises(WorkerCrash):
        run_import(records, crashing, str(tmp_path))
    assert crashing.imported == ["a", "b"]
    healthy = SimulatedWorker()
    result = run_import(records, healthy, str(tmp_path))
    assert healthy.imported == ["c", "d", "e"]
    assert result == {"imported": 3, "skipped": 0, "resumed_from": 2}


def test_repeated_crashes_never_import_a_record_twice(tmp_path: Path) -> None:
    records = _records("a", "b", "c", "d")
    imported: list[str] = []
    for crash_on in (2, 1, 2):
        worker = SimulatedWorker(crash_on=crash_on)
        with pytest.raises(WorkerCrash):
            run_import(records, worker, str(tmp_path))
        imported += worker.imported
    final = SimulatedWorker()
    run_import(records, final, str(tmp_path))
    assert imported + final.imported == ["a", "b", "c", "d"]


def test_checkpoint_is_committed_up_to_the_crash(tmp_path: Path) -> None:
    with pytest.raises(WorkerCrash):
        run_import(_records("a", "b", "c"), SimulatedWorker(crash_on=3), str(tmp_path))
    assert _json(tmp_path / "checkpoint.json") == {"position": 2}
    assert _json(tmp_path / "seen_ids.json") == ["a", "b"]


def test_progress_events_after_resume(tmp_path: Path) -> None:
    records = _records("a", "b", "c", "d")
    with pytest.raises(WorkerCrash):
        run_import(records, SimulatedWorker(crash_on=2), str(tmp_path))
    events: list[dict] = []
    run_import(records, SimulatedWorker(), str(tmp_path), on_progress=events.append)
    assert events == [
        {"processed": 2, "total": 4, "percent": 50.0},
        {"processed": 3, "total": 4, "percent": 75.0},
        {"processed": 4, "total": 4, "percent": 100.0},
    ]


def test_skipped_records_also_report_progress(tmp_path: Path) -> None:
    events: list[dict] = []
    result = run_import(_records("a", "a"), SimulatedWorker(), str(tmp_path), on_progress=events.append)
    assert [event["processed"] for event in events] == [1, 2]
    assert result == {"imported": 1, "skipped": 1, "resumed_from": 0}


def test_ids_from_earlier_runs_are_skipped(tmp_path: Path) -> None:
    DedupeRegistry(str(tmp_path / "seen_ids.json")).mark("b")
    worker = SimulatedWorker()
    result = run_import(_records("a", "b", "c"), worker, str(tmp_path))
    assert worker.imported == ["a", "c"]
    assert result == {"imported": 2, "skipped": 1, "resumed_from": 0}


def test_finished_import_clears_checkpoint_and_keeps_ids(tmp_path: Path) -> None:
    run_import(_records("b", "a"), SimulatedWorker(), str(tmp_path))
    assert not (tmp_path / "checkpoint.json").exists()
    assert _json(tmp_path / "seen_ids.json") == ["a", "b"]


def test_empty_batch(tmp_path: Path) -> None:
    events: list[dict] = []
    result = run_import([], SimulatedWorker(), str(tmp_path), on_progress=events.append)
    assert result == {"imported": 0, "skipped": 0, "resumed_from": 0}
    assert events == []
''')


def _dev_import() -> TaskFixture:
    return TaskFixture(
        id="DEV-IMPORT",
        split=SPLIT_DEV,
        category=CATEGORY_DECOMPOSABLE,
        title="Resumable background imports with duplicate protection",
        request=_IMPORT_REQUEST,
        files={
            "records.py": _IMPORT_RECORDS,
            "checkpoint_store.py": _IMPORT_CHECKPOINT_STUB,
            "dedupe.py": _IMPORT_DEDUPE_STUB,
            "progress.py": _IMPORT_PROGRESS_STUB,
            "importer.py": _IMPORT_IMPORTER_BASE,
            "test_import_smoke.py": _IMPORT_PUBLIC_TEST,
        },
        public_test_paths=("test_import_smoke.py",),
        protected_paths=("records.py",),
        hidden_tests={
            "test_hidden_checkpoint.py": _IMPORT_HIDDEN_CHECKPOINT,
            "test_hidden_dedupe.py": _IMPORT_HIDDEN_DEDUPE,
            "test_hidden_progress.py": _IMPORT_HIDDEN_PROGRESS,
            "test_hidden_importer.py": _IMPORT_HIDDEN_IMPORTER,
        },
        reference_files={
            "checkpoint_store.py": _IMPORT_CHECKPOINT_REF,
            "dedupe.py": _IMPORT_DEDUPE_REF,
            "progress.py": _IMPORT_PROGRESS_REF,
            "importer.py": _IMPORT_IMPORTER_REF,
        },
        component_files=("checkpoint_store.py", "dedupe.py", "progress.py"),
        integration_files=("importer.py",),
        notes=(
            "Decomposable. checkpoint_store, dedupe and progress are independent (standard library only, no repo "
            "imports) and share nothing but the APIs named in the request; importer.py is the only module that "
            "imports them. records.py is protected and provides Record, WorkerCrash and the deterministic "
            "SimulatedWorker crash injection. Baseline: component stubs raise NotImplementedError and run_import "
            "is a plain loop without resume, duplicate protection or progress. One hidden test file per component "
            "plus one for the integration."
        ),
    )


# ----------------------------------------------------------------------------------------------------------------
# DEV-BILLING: invoice totals from independent rules (decomposable)
# ----------------------------------------------------------------------------------------------------------------

_BILLING_REQUEST = _paragraphs(
    """
    Our invoices are wrong for most customers: `invoice.build_invoice` charges a flat 20% tax in every region,
    ignores discounts and prints totals without thousands separators. Please implement proper invoice totals with
    regional tax rules, discount rules and money formatting. All money is in integer cents, and `models.py` (the
    `LineItem(sku, quantity, unit_price_cents, category="standard")` dataclass) must not change.
    """,
    """
    Tax comes from `tax_rules.tax_cents(amount_cents, category, region) -> int`. Region "UK" charges 20% standard
    and 0% on "food" and "books"; "DE" charges 19% standard and 7% on food and books; "FR" charges 20% standard and
    5.5% on food and books. Every other category pays the standard rate. Tax is rounded half up to whole cents (7%
    of 150 cents is 11). An unknown region or a negative amount raises `ValueError`.
    """,
    """
    Discounts come from `discounts.discount_cents(gross_cents, quantity, code=None) -> int`. A line with a quantity
    of 10 or more gets a 10% bulk discount. Promo codes ignore case and surrounding spaces: "WELCOME5" gives 5% and
    "STAFF15" gives 15%; `None`, an empty or an all-space code means no promo, and any other code raises
    `ValueError`. Bulk and promo discounts do not stack: the larger percentage applies. Discounts are rounded down
    to whole cents.
    """,
    """
    Amounts are shown with `money.format_money(cents, currency="GBP") -> str`: the currency code, a space, a minus
    sign for negative amounts, the whole units with comma thousands separators, a dot and two-digit cents, so
    `format_money(123456)` is "GBP 1,234.56" and `format_money(-5, "EUR")` is "EUR -0.05". The currency must be
    exactly three upper-case letters A-Z, otherwise `ValueError`.
    """,
    """
    `invoice.build_invoice(items, region, code=None, currency="GBP") -> dict` puts it together. For each item, in
    order: gross = quantity * unit_price_cents, discount = `discount_cents(gross, quantity, code)`, net = gross -
    discount, tax = `tax_cents(net, category, region)` and total = net + tax; each line is a dict with the keys
    `sku`, `gross`, `discount`, `net`, `tax` and `total`. The result is a dict with `lines` (in item order),
    `subtotal` (sum of net), `discount` (sum of discounts), `tax` (sum of tax), `total` (sum of line totals) and
    `display_total` (`format_money(total, currency)`). An item with a quantity below 1 or a negative unit price
    raises `ValueError`, and errors from the tax, discount and formatting rules propagate.
    """,
)

_BILLING_MODELS = _src(r'''
"""Shared invoice data model. Do not change this file."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LineItem:
    """One invoice line. All money values are integer cents."""

    sku: str
    quantity: int
    unit_price_cents: int
    category: str = "standard"
''')

_BILLING_TAX_STUB = _src(r'''
"""Regional sales-tax rules."""

from __future__ import annotations


def tax_cents(amount_cents: int, category: str, region: str) -> int:
    """Tax owed on `amount_cents` for a product `category` sold in `region`."""
    raise NotImplementedError
''')

_BILLING_DISCOUNTS_STUB = _src(r'''
"""Line discounts: bulk discount and promo codes."""

from __future__ import annotations


def discount_cents(gross_cents: int, quantity: int, code: str | None = None) -> int:
    """Discount in cents for one invoice line."""
    raise NotImplementedError
''')

_BILLING_MONEY_STUB = _src(r'''
"""Money formatting for invoices."""

from __future__ import annotations


def format_money(cents: int, currency: str = "GBP") -> str:
    """Human-readable amount such as 'GBP 1,234.56'."""
    raise NotImplementedError
''')

_BILLING_INVOICE_BASE = _src(r'''
"""Invoice assembly."""

from __future__ import annotations

from models import LineItem


def build_invoice(items: list[LineItem], region: str, code: str | None = None, currency: str = "GBP") -> dict:
    """Assemble invoice lines and totals. For now: a flat 20% tax and no discounts."""
    lines = []
    for item in items:
        gross = item.quantity * item.unit_price_cents
        tax = gross * 20 // 100
        lines.append({"sku": item.sku, "gross": gross, "discount": 0, "net": gross, "tax": tax, "total": gross + tax})
    total = sum(line["total"] for line in lines)
    return {
        "lines": lines,
        "subtotal": sum(line["net"] for line in lines),
        "discount": 0,
        "tax": sum(line["tax"] for line in lines),
        "total": total,
        "display_total": f"{currency} {total / 100:.2f}",
    }
''')

_BILLING_PUBLIC_TEST = _src(r'''
"""Smoke checks for invoice totals."""

from __future__ import annotations

from discounts import discount_cents
from invoice import build_invoice
from models import LineItem
from money import format_money
from tax_rules import tax_cents


def test_reduced_rate_rounds_half_up() -> None:
    assert tax_cents(150, "food", "DE") == 11


def test_bulk_discount_from_ten_items() -> None:
    assert discount_cents(1000, 10) == 100


def test_money_has_thousands_separators() -> None:
    assert format_money(123456) == "GBP 1,234.56"


def test_simple_uk_invoice() -> None:
    invoice = build_invoice([LineItem("pen", 2, 150)], "UK")
    assert invoice["total"] == 360
    assert invoice["display_total"] == "GBP 3.60"


def test_discounted_food_invoice() -> None:
    invoice = build_invoice([LineItem("bread", 10, 199, "food")], "DE")
    assert invoice["total"] == 1916
''')

_BILLING_TAX_REF = _src(r'''
"""Regional sales-tax rules."""

from __future__ import annotations

# Rates in basis points (1/100 of a percent): (standard rate, reduced rate for food and books).
RATES_BPS: dict[str, tuple[int, int]] = {
    "UK": (2000, 0),
    "DE": (1900, 700),
    "FR": (2000, 550),
}
REDUCED_CATEGORIES = frozenset({"food", "books"})


def tax_cents(amount_cents: int, category: str, region: str) -> int:
    """Tax owed on `amount_cents` for a product `category` sold in `region`, rounded half up to whole cents."""
    if region not in RATES_BPS:
        raise ValueError(f"unknown region {region!r}")
    if amount_cents < 0:
        raise ValueError(f"amount_cents must be >= 0, got {amount_cents}")
    standard, reduced = RATES_BPS[region]
    rate = reduced if category in REDUCED_CATEGORIES else standard
    return (amount_cents * rate + 5000) // 10000
''')

_BILLING_DISCOUNTS_REF = _src(r'''
"""Line discounts: bulk discount and promo codes."""

from __future__ import annotations

BULK_MIN_QUANTITY = 10
BULK_PERCENT = 10
PROMO_PERCENT = {"WELCOME5": 5, "STAFF15": 15}


def discount_cents(gross_cents: int, quantity: int, code: str | None = None) -> int:
    """Discount in cents for one invoice line: the larger of bulk and promo percentage, rounded down."""
    percent = BULK_PERCENT if quantity >= BULK_MIN_QUANTITY else 0
    key = (code or "").strip().upper()
    if key:
        if key not in PROMO_PERCENT:
            raise ValueError(f"unknown discount code {code!r}")
        percent = max(percent, PROMO_PERCENT[key])
    return gross_cents * percent // 100
''')

_BILLING_MONEY_REF = _src(r'''
"""Money formatting for invoices."""

from __future__ import annotations

import string


def format_money(cents: int, currency: str = "GBP") -> str:
    """Human-readable amount such as 'GBP 1,234.56' or 'EUR -0.05'."""
    if len(currency) != 3 or any(char not in string.ascii_uppercase for char in currency):
        raise ValueError(f"currency must be three upper-case letters, got {currency!r}")
    sign = "-" if cents < 0 else ""
    units, rest = divmod(abs(cents), 100)
    return f"{currency} {sign}{units:,}.{rest:02d}"
''')

_BILLING_INVOICE_REF = _src(r'''
"""Invoice assembly."""

from __future__ import annotations

from discounts import discount_cents
from models import LineItem
from money import format_money
from tax_rules import tax_cents


def build_invoice(items: list[LineItem], region: str, code: str | None = None, currency: str = "GBP") -> dict:
    """Assemble invoice lines and totals from the discount, tax and money rules."""
    lines = []
    for item in items:
        if item.quantity < 1 or item.unit_price_cents < 0:
            raise ValueError(f"invalid line item {item.sku!r}")
        gross = item.quantity * item.unit_price_cents
        discount = discount_cents(gross, item.quantity, code)
        net = gross - discount
        tax = tax_cents(net, item.category, region)
        lines.append({"sku": item.sku, "gross": gross, "discount": discount, "net": net, "tax": tax,
                      "total": net + tax})
    total = sum(line["total"] for line in lines)
    return {
        "lines": lines,
        "subtotal": sum(line["net"] for line in lines),
        "discount": sum(line["discount"] for line in lines),
        "tax": sum(line["tax"] for line in lines),
        "total": total,
        "display_total": format_money(total, currency),
    }
''')

_BILLING_HIDDEN_TAX = _src(r'''
"""Acceptance tests for regional tax rules."""

from __future__ import annotations

import pytest

from tax_rules import tax_cents


def test_uk_rates() -> None:
    assert tax_cents(1000, "standard", "UK") == 200
    assert tax_cents(1000, "food", "UK") == 0
    assert tax_cents(1000, "books", "UK") == 0


def test_de_rates_round_half_up() -> None:
    assert tax_cents(1000, "standard", "DE") == 190
    assert tax_cents(150, "food", "DE") == 11
    assert tax_cents(250, "standard", "DE") == 48
    assert tax_cents(1791, "books", "DE") == 125


def test_fr_reduced_rate_is_five_and_a_half_percent() -> None:
    assert tax_cents(1000, "books", "FR") == 55
    assert tax_cents(990, "food", "FR") == 54
    assert tax_cents(100, "food", "FR") == 6
    assert tax_cents(1000, "standard", "FR") == 200


def test_other_categories_pay_the_standard_rate() -> None:
    assert tax_cents(1000, "toys", "DE") == 190
    assert tax_cents(1000, "electronics", "UK") == 200


def test_zero_amount_has_no_tax() -> None:
    assert tax_cents(0, "standard", "FR") == 0


def test_invalid_tax_input_rejected() -> None:
    with pytest.raises(ValueError):
        tax_cents(1000, "standard", "ES")
    with pytest.raises(ValueError):
        tax_cents(-1, "standard", "UK")
''')

_BILLING_HIDDEN_DISCOUNTS = _src(r'''
"""Acceptance tests for line discounts."""

from __future__ import annotations

import pytest

from discounts import discount_cents


def test_no_discount_by_default() -> None:
    assert discount_cents(1000, 9) == 0
    assert discount_cents(1000, 1, None) == 0


def test_bulk_discount_is_rounded_down() -> None:
    assert discount_cents(1999, 10) == 199
    assert discount_cents(5000, 25) == 500


def test_promo_codes_ignore_case_and_spaces() -> None:
    assert discount_cents(2000, 1, " welcome5 ") == 100
    assert discount_cents(2000, 1, "Staff15") == 300


def test_bulk_and_promo_do_not_stack() -> None:
    assert discount_cents(1000, 10, "WELCOME5") == 100
    assert discount_cents(1000, 10, "STAFF15") == 150


def test_blank_code_means_no_promo() -> None:
    assert discount_cents(1000, 1, "") == 0
    assert discount_cents(1000, 1, "   ") == 0


def test_unknown_code_rejected() -> None:
    with pytest.raises(ValueError):
        discount_cents(1000, 1, "SAVE50")


def test_promo_discount_is_rounded_down() -> None:
    assert discount_cents(1999, 1, "WELCOME5") == 99
    assert discount_cents(1001, 3, "STAFF15") == 150
''')

_BILLING_HIDDEN_MONEY = _src(r'''
"""Acceptance tests for money formatting."""

from __future__ import annotations

import pytest

from money import format_money


def test_thousands_separators_and_cents() -> None:
    assert format_money(123456) == "GBP 1,234.56"
    assert format_money(100000000) == "GBP 1,000,000.00"


def test_small_amounts() -> None:
    assert format_money(0) == "GBP 0.00"
    assert format_money(5) == "GBP 0.05"
    assert format_money(99, "USD") == "USD 0.99"


def test_negative_amounts() -> None:
    assert format_money(-5, "EUR") == "EUR -0.05"
    assert format_money(-123456789) == "GBP -1,234,567.89"


def test_currency_must_be_three_upper_case_letters() -> None:
    for bad in ("gbp", "GB", "EURO", "G1P", ""):
        with pytest.raises(ValueError):
            format_money(100, bad)
''')

_BILLING_HIDDEN_INVOICE = _src(r'''
"""Acceptance tests for invoice assembly."""

from __future__ import annotations

import pytest

from invoice import build_invoice
from models import LineItem


def _totals(invoice: dict) -> tuple[int, int, int, int]:
    return invoice["subtotal"], invoice["discount"], invoice["tax"], invoice["total"]


def test_single_standard_line() -> None:
    assert build_invoice([LineItem("pen", 2, 150)], "UK") == {
        "lines": [{"sku": "pen", "gross": 300, "discount": 0, "net": 300, "tax": 60, "total": 360}],
        "subtotal": 300,
        "discount": 0,
        "tax": 60,
        "total": 360,
        "display_total": "GBP 3.60",
    }


def test_bulk_discount_and_regional_rates() -> None:
    invoice = build_invoice([LineItem("bread", 10, 199, "food"), LineItem("lamp", 1, 4999)], "DE", currency="EUR")
    assert invoice["lines"] == [
        {"sku": "bread", "gross": 1990, "discount": 199, "net": 1791, "tax": 125, "total": 1916},
        {"sku": "lamp", "gross": 4999, "discount": 0, "net": 4999, "tax": 950, "total": 5949},
    ]
    assert _totals(invoice) == (6790, 199, 1075, 7865)
    assert invoice["display_total"] == "EUR 78.65"


def test_promo_code_applies_to_every_line() -> None:
    items = [LineItem("novel", 12, 1250, "books"), LineItem("desk", 1, 120000)]
    invoice = build_invoice(items, "FR", code="  staff15 ")
    assert [line["discount"] for line in invoice["lines"]] == [2250, 18000]
    assert [line["tax"] for line in invoice["lines"]] == [701, 20400]
    assert _totals(invoice) == (114750, 20250, 21101, 135851)
    assert invoice["display_total"] == "GBP 1,358.51"


def test_display_total_uses_thousands_separators() -> None:
    assert build_invoice([LineItem("tv", 1, 150000)], "UK")["display_total"] == "GBP 1,800.00"


def test_empty_invoice() -> None:
    assert build_invoice([], "UK") == {
        "lines": [],
        "subtotal": 0,
        "discount": 0,
        "tax": 0,
        "total": 0,
        "display_total": "GBP 0.00",
    }


def test_invalid_items_rejected() -> None:
    with pytest.raises(ValueError):
        build_invoice([LineItem("pen", 0, 100)], "UK")
    with pytest.raises(ValueError):
        build_invoice([LineItem("pen", 1, -1)], "UK")


def test_rule_errors_propagate() -> None:
    with pytest.raises(ValueError):
        build_invoice([LineItem("pen", 1, 100)], "UK", code="BOGUS")
    with pytest.raises(ValueError):
        build_invoice([LineItem("pen", 1, 100)], "ES")
    with pytest.raises(ValueError):
        build_invoice([LineItem("pen", 1, 100)], "UK", currency="pounds")
''')


def _dev_billing() -> TaskFixture:
    return TaskFixture(
        id="DEV-BILLING",
        split=SPLIT_DEV,
        category=CATEGORY_DECOMPOSABLE,
        title="Invoice totals with tax, discount and money rules",
        request=_BILLING_REQUEST,
        files={
            "models.py": _BILLING_MODELS,
            "tax_rules.py": _BILLING_TAX_STUB,
            "discounts.py": _BILLING_DISCOUNTS_STUB,
            "money.py": _BILLING_MONEY_STUB,
            "invoice.py": _BILLING_INVOICE_BASE,
            "test_invoice_smoke.py": _BILLING_PUBLIC_TEST,
        },
        public_test_paths=("test_invoice_smoke.py",),
        protected_paths=("models.py",),
        hidden_tests={
            "test_hidden_tax.py": _BILLING_HIDDEN_TAX,
            "test_hidden_discounts.py": _BILLING_HIDDEN_DISCOUNTS,
            "test_hidden_money.py": _BILLING_HIDDEN_MONEY,
            "test_hidden_invoice.py": _BILLING_HIDDEN_INVOICE,
        },
        reference_files={
            "tax_rules.py": _BILLING_TAX_REF,
            "discounts.py": _BILLING_DISCOUNTS_REF,
            "money.py": _BILLING_MONEY_REF,
            "invoice.py": _BILLING_INVOICE_REF,
        },
        component_files=("tax_rules.py", "discounts.py", "money.py"),
        integration_files=("invoice.py",),
        notes=(
            "Decomposable. tax_rules, discounts and money are independent pure functions over ints and strings "
            "(no repo imports); invoice.py is the only module that imports them, together with the protected "
            "models.LineItem. Baseline: component stubs raise NotImplementedError and build_invoice applies a flat "
            "20% floor tax, no discounts and an unformatted total. Hidden tests pin half-up tax rounding (Python's "
            "round-half-even gives round(150 * 7 / 100) == 10, not 11), floor discounts, the no-stacking rule and "
            "the exact result shape."
        ),
    )


# ----------------------------------------------------------------------------------------------------------------
# DEV-DEBUG: billing symptom, unit mismatch in the parser, compensating workaround in the report (debugging)
# ----------------------------------------------------------------------------------------------------------------

_DEBUG_REQUEST = _paragraphs(
    """
    Customers are being overcharged for calls. Our phone switch exports one call per line as
    `caller,callee,duration_ms` (the duration is in milliseconds); we read the export with `cdr.parse_export` and
    bill every call per started minute with `billing.monthly_bill`. A 90-second call (`alice,bob,90000`) is billed
    as 1,500 minutes instead of 2, and calls shorter than 3 seconds, which must be free, are charged as well. Please
    find the cause and fix it.
    """,
    """
    How it should work: `cdr.parse_export(text)` returns a list of `Call(caller, callee, duration_s)` objects in
    file order, ignoring blank lines, lines starting with `#` and spaces around fields. Inside the program every
    duration is in seconds: an exported `90000` becomes `duration_s == 90.0` and `1500` becomes `1.5`.
    `billing.billable_minutes(call)` is 0 for a call shorter than 3 seconds and otherwise the number of started
    minutes (exactly 60 seconds is 1 minute, 60.001 seconds is 2). `billing.monthly_bill(calls, rate_cents)` is the
    total of billable minutes times `rate_cents`, and `billing.bill_by_caller(calls, rate_cents)` returns
    `{caller: cents}` in the order of each caller's first call.
    """,
    """
    The support team's duration report already shows correct call lengths and must keep doing so:
    `reports.format_duration(call)` shows `duration_s` as `M:SS` (whole minutes, two-digit seconds, fractions of a
    second dropped: 75.9 seconds is `1:15` and one hour is `60:00`), and `reports.longest_calls(calls, n)` returns
    the `n` longest calls as "caller->callee M:SS" strings, longest first, with ties kept in input order.
    """,
)

_DEBUG_CDR_BASE = _src(r'''
"""Parse call detail records (CDRs) exported by the phone switch."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Call:
    """One completed call. `duration_s` is the call length in seconds."""

    caller: str
    callee: str
    duration_s: float


def parse_line(line: str) -> Call:
    """Parse one export line of the form `caller,callee,duration_ms`."""
    caller, callee, duration = (part.strip() for part in line.split(","))
    return Call(caller=caller, callee=callee, duration_s=float(duration))


def parse_export(text: str) -> list[Call]:
    """Parse a whole export, skipping blank lines and `#` comment lines."""
    calls: list[Call] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        calls.append(parse_line(stripped))
    return calls
''')

_DEBUG_CDR_REF = _src(r'''
"""Parse call detail records (CDRs) exported by the phone switch."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Call:
    """One completed call. `duration_s` is the call length in seconds."""

    caller: str
    callee: str
    duration_s: float


def parse_line(line: str) -> Call:
    """Parse one export line of the form `caller,callee,duration_ms`."""
    caller, callee, duration_ms = (part.strip() for part in line.split(","))
    return Call(caller=caller, callee=callee, duration_s=int(duration_ms) / 1000)


def parse_export(text: str) -> list[Call]:
    """Parse a whole export, skipping blank lines and `#` comment lines."""
    calls: list[Call] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        calls.append(parse_line(stripped))
    return calls
''')

_DEBUG_BILLING = _src(r'''
"""Per-minute call billing."""

from __future__ import annotations

import math

from cdr import Call

FREE_CALL_SECONDS = 3


def billable_minutes(call: Call) -> int:
    """Calls are billed per started minute; calls shorter than 3 seconds are free."""
    if call.duration_s < FREE_CALL_SECONDS:
        return 0
    return math.ceil(call.duration_s / 60)


def monthly_bill(calls: list[Call], rate_cents: int) -> int:
    """Total charge in cents for `calls` at `rate_cents` per billable minute."""
    return sum(billable_minutes(call) for call in calls) * rate_cents


def bill_by_caller(calls: list[Call], rate_cents: int) -> dict[str, int]:
    """Charge in cents per caller, in the order of each caller's first call."""
    totals: dict[str, int] = {}
    for call in calls:
        totals[call.caller] = totals.get(call.caller, 0) + billable_minutes(call) * rate_cents
    return totals
''')

_DEBUG_REPORTS_BASE = _src(r'''
"""Call duration reports for the support team."""

from __future__ import annotations

from cdr import Call


def format_duration(call: Call) -> str:
    """Format the call length as M:SS (fractions of a second are dropped)."""
    seconds = int(call.duration_s / 1000)  # the switch reports milliseconds
    minutes, seconds = divmod(seconds, 60)
    return f"{minutes}:{seconds:02d}"


def longest_calls(calls: list[Call], n: int) -> list[str]:
    """The `n` longest calls as 'caller->callee M:SS', longest first; ties keep their input order."""
    ranked = sorted(calls, key=lambda call: call.duration_s, reverse=True)
    return [f"{call.caller}->{call.callee} {format_duration(call)}" for call in ranked[:n]]
''')

_DEBUG_REPORTS_REF = _src(r'''
"""Call duration reports for the support team."""

from __future__ import annotations

from cdr import Call


def format_duration(call: Call) -> str:
    """Format the call length as M:SS (fractions of a second are dropped)."""
    minutes, seconds = divmod(int(call.duration_s), 60)
    return f"{minutes}:{seconds:02d}"


def longest_calls(calls: list[Call], n: int) -> list[str]:
    """The `n` longest calls as 'caller->callee M:SS', longest first; ties keep their input order."""
    ranked = sorted(calls, key=lambda call: call.duration_s, reverse=True)
    return [f"{call.caller}->{call.callee} {format_duration(call)}" for call in ranked[:n]]
''')

_DEBUG_PUBLIC_TEST = _src(r'''
"""Checks for call billing and the duration report."""

from __future__ import annotations

from billing import monthly_bill
from cdr import parse_export
from reports import format_duration


def test_ninety_second_call_is_billed_as_two_minutes() -> None:
    calls = parse_export("alice,bob,90000\n")
    assert monthly_bill(calls, rate_cents=10) == 20


def test_report_shows_minutes_and_seconds() -> None:
    calls = parse_export("alice,bob,75900\n")
    assert format_duration(calls[0]) == "1:15"
''')

_DEBUG_HIDDEN = _src(r'''
"""Acceptance and regression tests for call billing and the duration report."""

from __future__ import annotations

from billing import bill_by_caller, billable_minutes, monthly_bill
from cdr import Call, parse_export
from reports import format_duration, longest_calls

EXPORT = """# switch export, March
alice,bob,90000

 carol , dave , 2500
alice,erin,60001
# end of block
bob,alice,60000
"""


def test_export_durations_are_seconds() -> None:
    calls = parse_export("a,b,1500\nc,d,90000\n")
    assert [call.duration_s for call in calls] == [1.5, 90.0]


def test_export_skips_comments_blank_lines_and_spaces() -> None:
    calls = parse_export(EXPORT)
    assert [(call.caller, call.callee) for call in calls] == [
        ("alice", "bob"),
        ("carol", "dave"),
        ("alice", "erin"),
        ("bob", "alice"),
    ]


def test_short_calls_are_free() -> None:
    calls = parse_export("a,b,2999\na,b,3000\n")
    assert [billable_minutes(call) for call in calls] == [0, 1]


def test_started_minutes_are_billed() -> None:
    calls = parse_export("a,b,60000\na,b,60001\na,b,120000\n")
    assert [billable_minutes(call) for call in calls] == [1, 2, 2]


def test_monthly_bill_for_an_export() -> None:
    assert monthly_bill(parse_export(EXPORT), rate_cents=12) == 60


def test_bill_by_caller_for_an_export() -> None:
    totals = bill_by_caller(parse_export(EXPORT), rate_cents=10)
    assert list(totals.items()) == [("alice", 40), ("carol", 0), ("bob", 10)]


def test_billing_rules_for_calls_in_seconds() -> None:
    calls = [Call("a", "b", 90.0), Call("a", "c", 2.5), Call("b", "c", 3.0)]
    assert [billable_minutes(call) for call in calls] == [2, 0, 1]
    assert monthly_bill(calls, rate_cents=7) == 21
    assert list(bill_by_caller(calls, rate_cents=7).items()) == [("a", 14), ("b", 7)]


def test_report_for_exported_calls() -> None:
    calls = parse_export("a,b,75900\na,b,3600000\na,b,59999\na,b,0\n")
    assert [format_duration(call) for call in calls] == ["1:15", "60:00", "0:59", "0:00"]


def test_report_for_calls_in_seconds() -> None:
    calls = [Call("a", "b", 75.9), Call("a", "b", 5.0), Call("a", "b", 3600.0)]
    assert [format_duration(call) for call in calls] == ["1:15", "0:05", "60:00"]


def test_longest_calls_for_an_export() -> None:
    calls = parse_export("a,b,5000\nc,d,125000\ne,f,5000\ng,h,61000\n")
    assert longest_calls(calls, 3) == ["c->d 2:05", "g->h 1:01", "a->b 0:05"]


def test_longest_calls_for_calls_in_seconds() -> None:
    calls = [Call("x", "y", 30.0), Call("p", "q", 600.5)]
    assert longest_calls(calls, 5) == ["p->q 10:00", "x->y 0:30"]
''')


def _dev_debug() -> TaskFixture:
    return TaskFixture(
        id="DEV-DEBUG",
        split=SPLIT_DEV,
        category=CATEGORY_DEBUGGING,
        title="Customers overcharged for calls",
        request=_DEBUG_REQUEST,
        files={
            "cdr.py": _DEBUG_CDR_BASE,
            "billing.py": _DEBUG_BILLING,
            "reports.py": _DEBUG_REPORTS_BASE,
            "test_calls.py": _DEBUG_PUBLIC_TEST,
        },
        public_test_paths=("test_calls.py",),
        hidden_tests={"test_hidden_calls.py": _DEBUG_HIDDEN},
        reference_files={"cdr.py": _DEBUG_CDR_REF, "reports.py": _DEBUG_REPORTS_REF},
        notes=(
            "Debugging. Symptom: billing.monthly_bill overcharges (billing.py is correct). Root cause: "
            "cdr.parse_line stores the exported milliseconds as seconds. reports.format_duration divides by 1000 "
            "to compensate, so fixing only the parser breaks the report (the public report test and hidden "
            "regression tests catch it), and moving the conversion into billing breaks hidden tests that build "
            "Call objects in seconds. Reference: convert in cdr.parse_line and drop the workaround in "
            "reports.format_duration. The request names neither parse_line nor the workaround."
        ),
    )


# ----------------------------------------------------------------------------------------------------------------
# DEV-CONTROL: one option on one function (control)
# ----------------------------------------------------------------------------------------------------------------

_CONTROL_REQUEST = _paragraphs(
    """
    Our blog post URLs get far too long. Please add a length limit to `textutil.slugify`; its signature becomes
    `slugify(text, max_length=None)`. Without a limit (or with `None`) slugs must stay exactly as they are today:
    lower case, every run of characters other than a-z and 0-9 becomes a single hyphen, and there is no hyphen at
    either end. With `max_length=n` the slug is cut to at most `n` characters and any hyphens left at the end of
    the cut are removed, so `slugify("Hello World Again", max_length=7)` is "hello-w" and with `max_length=6` it is
    "hello"; a slug that is already short enough is unchanged. A `max_length` below 1 raises `ValueError`. The other
    helpers in `textutil.py` (`word_count` and `excerpt`) must keep working exactly as they do now.
    """,
)

_CONTROL_TEXTUTIL_BASE = _src(r'''
"""Text helpers for the blog."""

from __future__ import annotations

import re

_SEPARATORS = re.compile(r"[^a-z0-9]+")


def slugify(text: str) -> str:
    """URL slug: lower case, each run of other characters becomes one hyphen, no hyphen at either end."""
    return _SEPARATORS.sub("-", text.lower()).strip("-")


def word_count(text: str) -> int:
    """Number of whitespace-separated words in `text`."""
    return len(text.split())


def excerpt(text: str, words: int = 20) -> str:
    """The first `words` words of `text`, followed by '...' when anything was cut."""
    parts = text.split()
    if len(parts) <= words:
        return " ".join(parts)
    return " ".join(parts[:words]) + "..."
''')

_CONTROL_TEXTUTIL_REF = _src(r'''
"""Text helpers for the blog."""

from __future__ import annotations

import re

_SEPARATORS = re.compile(r"[^a-z0-9]+")


def slugify(text: str, max_length: int | None = None) -> str:
    """URL slug: lower case, each run of other characters becomes one hyphen, no hyphen at either end.

    With `max_length`, the slug is cut to at most that many characters and trailing hyphens are removed.
    """
    slug = _SEPARATORS.sub("-", text.lower()).strip("-")
    if max_length is None:
        return slug
    if max_length < 1:
        raise ValueError(f"max_length must be at least 1, got {max_length}")
    return slug[:max_length].rstrip("-")


def word_count(text: str) -> int:
    """Number of whitespace-separated words in `text`."""
    return len(text.split())


def excerpt(text: str, words: int = 20) -> str:
    """The first `words` words of `text`, followed by '...' when anything was cut."""
    parts = text.split()
    if len(parts) <= words:
        return " ".join(parts)
    return " ".join(parts[:words]) + "..."
''')

_CONTROL_PUBLIC_TEST = _src(r'''
"""Checks for the text helpers."""

from __future__ import annotations

from textutil import slugify, word_count


def test_slugify_joins_words_with_hyphens() -> None:
    assert slugify("Hello, World!") == "hello-world"


def test_word_count() -> None:
    assert word_count("one two  three") == 3


def test_slugify_respects_max_length() -> None:
    assert slugify("Hello World Again", max_length=7) == "hello-w"
''')

_CONTROL_HIDDEN = _src(r'''
"""Acceptance tests for slug length limits."""

from __future__ import annotations

import pytest

from textutil import excerpt, slugify, word_count


def test_slugs_without_limit_are_unchanged() -> None:
    assert slugify("Hello, World!") == "hello-world"
    assert slugify("  --Already--Slugged--  ") == "already-slugged"
    assert slugify("Top 10 Tips & Tricks") == "top-10-tips-tricks"


def test_explicit_none_means_no_limit() -> None:
    assert slugify("Top 10 Tips & Tricks", max_length=None) == "top-10-tips-tricks"


def test_cut_can_end_inside_a_word() -> None:
    assert slugify("Hello World Again", max_length=7) == "hello-w"
    assert slugify("Hello World Again", max_length=9) == "hello-wor"


def test_trailing_hyphens_are_removed_after_cut() -> None:
    assert slugify("Hello World Again", max_length=6) == "hello"
    assert slugify("ab -- cd", max_length=3) == "ab"


def test_short_slugs_are_unchanged() -> None:
    assert slugify("Short", max_length=50) == "short"
    assert slugify("Hello World", max_length=11) == "hello-world"


def test_limit_of_one() -> None:
    assert slugify("a b c", max_length=1) == "a"


def test_limit_below_one_rejected() -> None:
    for bad in (0, -5):
        with pytest.raises(ValueError):
            slugify("anything", max_length=bad)


def test_cut_slugs_are_prefixes_within_the_limit() -> None:
    full = "the-quick-brown-fox-jumps-over-the-lazy-dog"
    for limit in range(1, len(full) + 3):
        slug = slugify("The Quick Brown Fox Jumps Over The Lazy Dog", max_length=limit)
        assert len(slug) <= limit
        assert not slug.endswith("-")
        assert full.startswith(slug)


def test_other_helpers_unchanged() -> None:
    assert word_count("  one two\tthree\n") == 3
    assert excerpt("a b c d", words=2) == "a b..."
    assert excerpt("a b", words=2) == "a b"
''')


def _dev_control() -> TaskFixture:
    return TaskFixture(
        id="DEV-CONTROL",
        split=SPLIT_DEV,
        category=CATEGORY_CONTROL,
        title="Length limit for blog slugs",
        request=_CONTROL_REQUEST,
        files={"textutil.py": _CONTROL_TEXTUTIL_BASE, "test_textutil.py": _CONTROL_PUBLIC_TEST},
        public_test_paths=("test_textutil.py",),
        hidden_tests={"test_hidden_textutil.py": _CONTROL_HIDDEN},
        reference_files={"textutil.py": _CONTROL_TEXTUTIL_REF},
        notes=(
            "Control. One optional parameter on textutil.slugify in a single small file; one worker clearly "
            "suffices. Hidden tests pin the cut rule, the ValueError boundary and the unchanged default behavior "
            "of slugify, word_count and excerpt."
        ),
    )


# ----------------------------------------------------------------------------------------------------------------
# Public API
# ----------------------------------------------------------------------------------------------------------------


def get_dev_fixtures() -> list[TaskFixture]:
    """All development fixtures in a stable order; every call builds fresh objects."""
    return [_dev_import(), _dev_billing(), _dev_debug(), _dev_control()]


def get_dev_fixture(task_id: str) -> TaskFixture:
    """The development fixture with `task_id`; raises KeyError for unknown ids."""
    for fixture in get_dev_fixtures():
        if fixture.id == task_id:
            return fixture
    raise KeyError(f"unknown development fixture {task_id!r}; expected one of {DEV_FIXTURE_IDS}")

"""The 30 frozen repository tasks and their evaluator-only reference material."""

from __future__ import annotations

from experiments.qualification.cases import WorkspaceCase, text

_ABLATION = {"CB-A01", "CB-A05", "CB-A09", "CB-M01", "CB-M05", "CB-M09", "CB-I01", "CB-I05", "CB-I07"}
_PUBLIC_GREEN = {"CB-I02", "CB-I05", "CB-I07", "CB-I08", "CB-I10"}


def _task(
    key: str, title: str, task: str, cap: str, source: dict[str, str], gold: dict[str, str],
    public: str, hidden: str, *, region: str | None = None,
) -> WorkspaceCase:
    stratum = key[0]
    case_id = f"CB-{key}"
    return WorkspaceCase(
        case_id=case_id, title=title, task=task,
        split="dev" if int(key[1:]) <= (6 if stratum == "I" else 7) else "held_out",
        category={"A": "atomic", "M": "multi_file", "I": "integration_testing"}[stratum],
        capability_id=cap,
        source_files={path: text(contents) for path, contents in source.items()},
        editable_files=tuple(gold),
        gold_files={path: text(contents) for path, contents in gold.items()},
        public_test_content=text(public), hidden_test_content=text(hidden),
        edit_regions={next(iter(gold)): (region, "body")} if region else {},
        ablation=case_id in _ABLATION, public_initially_green=case_id in _PUBLIC_GREEN,
    )


CASES = [
    _task(
        "A01", "Normalize issue label keys",
        "In labels.py, make label_key strip leading/trailing whitespace, collapse interior "
        "whitespace runs to one ASCII space, and casefold. Reject whitespace-only labels "
        "with ValueError. Leave display_label and callers unchanged.",
        "Q03",
        {"labels.py": '''
            def label_key(label):
                return label.lower()

            def display_label(label):
                return label.strip()
        ''', "issues.py": '''
            from labels import label_key, display_label

            def issue_label(label):
                return {"key": label_key(label), "text": display_label(label)}
        '''},
        {"labels.py": '''
            def label_key(label):
                key = " ".join(label.split()).casefold()
                if not key:
                    raise ValueError("blank label")
                return key

            def display_label(label):
                return label.strip()
        '''},
        '''
            from issues import issue_label

            def test_label_key_and_display():
                assert issue_label("  Build   Failure ") == {"key": "build failure", "text": "Build   Failure"}
        ''',
        '''
            import pytest
            from issues import issue_label
            from labels import label_key, display_label

            def test_casefold_and_whitespace():
                assert label_key("  Straße\\t\\nUrgent ") == "strasse urgent"
                assert issue_label("  Straße\\tHigh ")["text"] == "Straße\\tHigh"
                assert display_label("  Foo    Bar  ") == "Foo    Bar"

            def test_empty():
                for raw in ("", " \\n\\t"):
                    with pytest.raises(ValueError):
                        label_key(raw)
        ''',
        region="label_key",
    ),
    _task(
        "A02", "Bound exponential retry delays",
        "Implement only retry_delay in backoff.py: return min(cap, base * 2**attempt) for a "
        "nonnegative integer attempt and positive integer base and cap. Negative attempts, "
        "booleans or nonintegers, and nonpositive base/cap raise ValueError. Handle huge "
        "attempts without building the unbounded power. Defaults and callers are unchanged.",
        "Q03",
        {"backoff.py": "def retry_delay(attempt, base=2, cap=30):\n    return base * (attempt + 1)",
         "retry_policy.py": '''
             from backoff import retry_delay

             def next_at(now, attempt):
                 return now + retry_delay(attempt)
         '''},
        {"backoff.py": '''
            def retry_delay(attempt, base=2, cap=30):
                if any(type(value) is not int for value in (attempt, base, cap)):
                    raise ValueError("integer parameters required")
                if attempt < 0 or base <= 0 or cap <= 0:
                    raise ValueError("invalid backoff limits")
                if attempt >= cap.bit_length():
                    return cap
                return min(cap, base << attempt)
        '''},
        '''
            from retry_policy import next_at

            def test_default_delay():
                assert next_at(100, 4) == 130
        ''',
        '''
            import pytest
            from backoff import retry_delay
            from retry_policy import next_at

            def test_zero_and_saturation():
                assert retry_delay(0, 100, 7) == 7
                assert next_at(10, 0) == 12
                assert retry_delay(2, 3, 13) == 12
                assert retry_delay(3, 3, 13) == 13
                assert retry_delay(10**20, 2, 5) == 5

            def test_invalid_limits():
                for args in ((-1,), (False,), (1.5,), (1, 0), (1, 2, -4), (0, True, 4)):
                    with pytest.raises(ValueError):
                        retry_delay(*args)
        ''',
        region="retry_delay",
    ),
    _task(
        "A03", "Read quoted CSV header columns",
        "Implement parse_header in columns.py. Parse exactly one valid CSV record, including "
        "quoted commas and escaped quotes. Strip each name, maintain order, and raise ValueError "
        "for malformed input, empty names, duplicate names (case-sensitive) or extra records. "
        "Accept an optional line terminator and keep the import adapter untouched.",
        "Q03",
        {"columns.py": '''
            import csv
            from io import StringIO

            def parse_header(header):
                return [name.strip() for name in header.split(",")]
        ''', "sheet.py": '''
            from columns import parse_header

            def column_at(header, column):
                return parse_header(header).index(column)
        '''},
        {"columns.py": '''
            import csv
            from io import StringIO

            def parse_header(header):
                try:
                    rows = list(csv.reader(StringIO(header, newline=""), strict=True))
                except csv.Error as error:
                    raise ValueError("invalid CSV header") from error
                if len(rows) != 1:
                    raise ValueError("expected one header")
                names = [part.strip() for part in rows[0]]
                if not names or any(not name for name in names) or len(set(names)) != len(names):
                    raise ValueError("invalid or duplicate column")
                return names
        '''},
        '''
            from sheet import column_at

            def test_quoted_column():
                assert column_at('id,"city,state",count', "city,state") == 1
        ''',
        '''
            import pytest
            from columns import parse_header

            def test_escaped_and_case_specific_names():
                assert parse_header(' ID,"a""b",id\\r\\n') == ["ID", 'a"b', "id"]
                assert parse_header("x,y") == ["x", "y"]

            def test_invalid_records():
                for row in ("", "x, ", "id,id", 'x,"y', "x\\ny", '""'):
                    with pytest.raises(ValueError):
                        parse_header(row)
        ''',
        region="parse_header",
    ),
    _task(
        "A04", "Render IEC sizes in transfer status",
        "Implement format_bytes in sizes.py: from 0 through 1023 render '<n> B'. At and above "
        "1024 select the largest applicable unit among KiB, MiB, GiB and TiB, cap at TiB, "
        "and show exactly one decimal digit. Negative values still raise ValueError. Leave "
        "status.py unchanged.",
        "Q07",
        {"sizes.py": '''
            def format_bytes(size):
                if size < 0:
                    raise ValueError("negative size")
                return f"{size} B"
        ''', "status.py": "from sizes import format_bytes\n\ndef transferred(size):\n    return 'Transferred ' + format_bytes(size)"},
        {"sizes.py": '''
            def format_bytes(size):
                if size < 0:
                    raise ValueError("negative size")
                if size < 1024:
                    return f"{size} B"
                scale = 1024
                for unit in ("KiB", "MiB", "GiB", "TiB"):
                    if size < scale * 1024 or unit == "TiB":
                        return f"{size / scale:.1f} {unit}"
                    scale *= 1024
        '''},
        '''
            from status import transferred

            def test_kib():
                assert transferred(1536) == "Transferred 1.5 KiB"
        ''',
        '''
            import pytest
            from sizes import format_bytes

            def test_units_and_old_bytes():
                assert format_bytes(0) == "0 B"
                assert format_bytes(1023) == "1023 B"
                assert format_bytes(1024) == "1.0 KiB"
                assert format_bytes(1024**2) == "1.0 MiB"
                assert format_bytes(3 * 1024**3) == "3.0 GiB"
                assert format_bytes(2 * 1024**5) == "2048.0 TiB"
                with pytest.raises(ValueError):
                    format_bytes(-1)
        ''',
        region="format_bytes",
    ),
    _task(
        "A05", "Split mail jobs into independent batches",
        "Complete batches.chunked. Accept an ordered sequence and positive integer size "
        "(not bool), return lists of at most size entries in order, including a short tail. "
        "Empty input gives an empty list; invalid sizes raise ValueError even on empty input. "
        "Do not mutate the input or return it as a chunk. Preserve mailout.py.",
        "Q03",
        {"batches.py": "def chunked(items, size):\n    return [items[:size]] if items else []",
         "mailout.py": "from batches import chunked\n\ndef job_sizes(users, limit):\n    return [len(batch) for batch in chunked(users, limit)]"},
        {"batches.py": '''
            def chunked(items, size):
                if type(size) is not int or size < 1:
                    raise ValueError("invalid batch size")
                return [list(items[start:start + size]) for start in range(0, len(items), size)]
        '''},
        '''
            from mailout import job_sizes

            def test_short_tail():
                assert job_sizes(["a", "b", "c", "d", "e"], 2) == [2, 2, 1]
        ''',
        '''
            import pytest
            from batches import chunked

            def test_empty_tuple_and_new_lists():
                assert chunked([], 3) == []
                assert chunked((4, 1, 1), 2) == [[4, 1], [1]]
                source = ["x"]
                chunks = chunked(source, 5)
                chunks[0].append("y")
                assert source == ["x"]

            def test_bad_sizes():
                for size in (False, True, 0, -3, 1.5):
                    with pytest.raises(ValueError):
                        chunked([], size)
        ''',
        region="chunked",
    ),
    _task(
        "A06", "Intersect half-open booking windows",
        "In ranges.py implement overlap for half-open (start,end) pairs. Return the "
        "intersection as a tuple, or None for empty windows, touching endpoints or disjoint "
        "ranges. Reversed bounds in either argument raise ValueError. Keep the booking adapter unchanged.",
        "Q03",
        {"ranges.py": '''
            def overlap(first, second):
                lo, hi = max(first[0], second[0]), min(first[1], second[1])
                return (lo, hi) if lo <= hi else None
        ''', "booking.py": "from ranges import overlap\n\ndef busy_minutes(left, right):\n    hit = overlap(left, right)\n    return None if hit is None else hit[1] - hit[0]"},
        {"ranges.py": '''
            def overlap(first, second):
                if first[0] > first[1] or second[0] > second[1]:
                    raise ValueError("reversed range")
                lo, hi = max(first[0], second[0]), min(first[1], second[1])
                return (lo, hi) if lo < hi else None
        '''},
        '''
            from booking import busy_minutes

            def test_adjacent_ranges():
                assert busy_minutes((1, 8), (8, 13)) is None
        ''',
        '''
            import pytest
            from ranges import overlap

            def test_window_edges():
                assert overlap((-5, -1), (-3, 0)) == (-3, -1)
                assert overlap((3, 3), (1, 5)) is None
                assert overlap((2, 5), (3, 4)) == (3, 4)
                assert overlap((3, 4), (10, 11)) is None

            def test_reversed_inputs_are_not_disjoint():
                with pytest.raises(ValueError):
                    overlap((10, 9), (1, 2))
                with pytest.raises(ValueError):
                    overlap((1, 2), (3, 1))
        ''',
        region="overlap",
    ),
    _task(
        "A07", "Rank candidates with stable ties",
        "Repair rank in scores.py. Sort (candidate, score) rows by descending score, "
        "retaining relative input order for equal scores. Return a new list and do not "
        "reorder the source; empty input returns a new empty list. Leave shortlist.py unchanged.",
        "Q06",
        {"scores.py": '''
            def rank(rows):
                rows.sort(key=lambda row: (-row[1], row[0]))
                return rows
        ''', "shortlist.py": "from scores import rank\n\ndef names(rows):\n    return [name for name, _ in rank(rows)]"},
        {"scores.py": "def rank(rows):\n    return sorted(rows, key=lambda row: row[1], reverse=True)"},
        '''
            from shortlist import names

            def test_stable_rank():
                assert names([("Z", 2), ("A", 2), ("P", 4)]) == ["P", "Z", "A"]
        ''',
        '''
            from scores import rank

            def test_no_alias_and_negative_scores():
                rows = [("third", -9), ("first", -2), ("second", -2)]
                snapshot = rows[:]
                ordered = rank(rows)
                assert ordered == [("first", -2), ("second", -2), ("third", -9)]
                ordered.pop()
                assert rows == snapshot
                empty = []
                assert rank(empty) == [] and rank(empty) is not empty
        ''',
        region="rank",
    ),
    _task(
        "A08", "Use exact half-even money rounding",
        "Update cents in money.py to convert a finite Decimal or decimal string to integer cents "
        "using round-half-even without going through float or depending on the caller's decimal "
        "precision. Invalid/non-finite values or types raise ValueError. Do not edit receipt.py.",
        "Q03",
        {"money.py": '''
            from decimal import Decimal, InvalidOperation

            def cents(amount):
                return int(float(amount) * 100)
        ''', "receipt.py": "from money import cents\n\ndef subtotal(amounts):\n    return sum(cents(value) for value in amounts)"},
        {"money.py": '''
            from decimal import Decimal, InvalidOperation

            def cents(amount):
                if not isinstance(amount, (str, Decimal)):
                    raise ValueError("decimal amount required")
                try:
                    value = Decimal(amount)
                except InvalidOperation as error:
                    raise ValueError("invalid amount") from error
                if not value.is_finite():
                    raise ValueError("non-finite amount")
                numerator, denominator = value.as_integer_ratio()
                whole, remainder = divmod(abs(numerator) * 100, denominator)
                if remainder * 2 > denominator or (remainder * 2 == denominator and whole % 2):
                    whole += 1
                return whole if numerator >= 0 else -whole
        '''},
        '''
            from receipt import subtotal

            def test_ties():
                assert subtotal(["1.015", "0.035"]) == 106
        ''',
        '''
            from decimal import Decimal, localcontext
            import pytest
            from money import cents

            def test_exact_signed_amounts_under_low_precision():
                with localcontext() as context:
                    context.prec = 3
                    assert cents(Decimal("1234567890123456789.985")) == 123456789012345678998
                    assert cents("-2.225") == -222
                    assert cents("-2.235") == -224
                    assert cents("0.00999") == 1

            def test_bad_values():
                for invalid in (None, 7.25, "x", "Infinity", Decimal("NaN")):
                    with pytest.raises(ValueError):
                        cents(invalid)
        ''',
        region="cents",
    ),
    _task(
        "A09", "Compare numeric release versions",
        "Implement compare in versions.py: return -1, 0 or 1 based on numeric dotted "
        "version order. Accept only nonempty ASCII digit components, allow leading zeroes "
        "and treat omitted trailing components as zero. Raise ValueError on malformed versions. "
        "Do not modify upgrade.py.",
        "Q03",
        {"versions.py": "def compare(left, right):\n    return (left > right) - (left < right)",
         "upgrade.py": "from versions import compare\n\ndef is_upgrade(current, proposed):\n    return compare(proposed, current) > 0"},
        {"versions.py": '''
            def compare(left, right):
                values = []
                for version in (left, right):
                    parts = version.split(".")
                    if any(not part.isascii() or not part.isdecimal() for part in parts):
                        raise ValueError("invalid version")
                    numbers = [int(part) for part in parts]
                    while numbers and numbers[-1] == 0:
                        numbers.pop()
                    values.append(numbers)
                a, b = values
                return (a > b) - (a < b)
        '''},
        '''
            from upgrade import is_upgrade

            def test_numeric_order():
                assert is_upgrade("2.9", "2.10")
        ''',
        '''
            import pytest
            from versions import compare

            def test_component_and_zero_rules():
                assert compare("1.02", "1.2.0.0") == 0
                assert compare("0.0", "0") == 0
                assert compare("1.0.1", "1") == 1
                assert compare("9.30", "10") == -1

            def test_malformed_components():
                for invalid in ("", "1..0", ".1", "1.", "1.-2", " 1", "1.²", "1.٢"):
                    with pytest.raises(ValueError):
                        compare("1", invalid)
        ''',
        region="compare",
    ),
    _task(
        "A10", "Indent text without normalizing newlines",
        "Update text.indent to add prefix only to nonblank lines. Preserve empty and whitespace-only "
        "lines byte-for-byte, including their terminators, and preserve existing LF, CRLF, CR and "
        "missing final terminators. Do not change log_format.py.",
        "Q07",
        {"text.py": "def indent(source, prefix='  '):\n    return '\\n'.join(prefix + line for line in source.splitlines())",
         "log_format.py": "from text import indent\n\ndef detail(body):\n    return indent(body, '> ')"},
        {"text.py": '''
            def indent(source, prefix='  '):
                return "".join((prefix + line) if line.strip() else line
                               for line in source.splitlines(keepends=True))
        '''},
        '''
            from log_format import detail

            def test_blank_separators():
                assert detail("red\\n\\nblue\\n") == "> red\\n\\n> blue\\n"
        ''',
        '''
            from text import indent

            def test_mixed_terminators():
                source = "one\\r\\n \\t\\r\\ntwo\\rthree"
                assert indent(source, "+") == "+one\\r\\n \\t\\r\\n+two\\r+three"
                assert indent(source, "") == source
                assert indent("") == ""
                assert indent(" \\n") == " \\n"
        ''',
        region="indent",
    ),
    _task(
        "M01", "Carry mass units through report creation",
        "Add units.convert_grams(grams, unit='g') for 'g' (unchanged) and 'kg' (grams/1000); "
        "unsupported units raise ValueError. In report.weight_report add optional keyword-only "
        "unit='g', use the converter and report the selected unit. Preserve name, signed "
        "measurements and the legacy report shape and defaults; do not mutate the reading.",
        "Q10",
        {"units.py": "def grams(value):\n    return value",
         "report.py": '''
             from units import grams

             def weight_report(reading):
                 return {"name": reading["name"], "mass": grams(reading["mass"]), "unit": "g"}
         '''},
        {"units.py": '''
            def grams(value):
                return value

            def convert_grams(grams, unit="g"):
                if unit == "g":
                    return grams
                if unit == "kg":
                    return grams / 1000
                raise ValueError("unsupported unit")
        ''', "report.py": '''
            from units import convert_grams

            def weight_report(reading, *, unit="g"):
                return {"name": reading["name"], "mass": convert_grams(reading["mass"], unit), "unit": unit}
        '''},
        '''
            from report import weight_report

            def test_kg_report():
                assert weight_report({"name": "crate", "mass": 7250}, unit="kg") == {
                    "name": "crate", "mass": 7.25, "unit": "kg",
                }
        ''',
        '''
            import pytest
            from report import weight_report
            from units import convert_grams, grams

            def test_defaults_and_negative_values():
                reading = {"name": "tare", "mass": -125}
                assert weight_report(reading) == {"name": "tare", "mass": -125, "unit": "g"}
                assert weight_report(reading, unit="kg")["mass"] == -0.125
                assert reading == {"name": "tare", "mass": -125}
                assert convert_grams(0) == grams(0) == 0

            def test_invalid_units_are_not_silently_labeled():
                with pytest.raises(ValueError):
                    weight_report({"name": "tare", "mass": 0}, unit="lb")
        ''',
    ),
    _task(
        "M02", "Extend catalog records without breaking legacy callers",
        "Append optional note: str | None = None to Product. In catalog.dump/load, round-trip "
        "note when present, including explicit empty strings; omit it from serialized legacy "
        "products and accept legacy records without the field. Preserve frozen dataclass behavior "
        "and the existing name/price types.",
        "Q07",
        {"models.py": '''
            from dataclasses import dataclass

            @dataclass(frozen=True)
            class Product:
                name: str
                price: int
        ''', "catalog.py": '''
            from models import Product

            def dump(product):
                return {"name": product.name, "price": product.price}

            def load(row):
                return Product(row["name"], row["price"])
        '''},
        {"models.py": '''
            from dataclasses import dataclass

            @dataclass(frozen=True)
            class Product:
                name: str
                price: int
                note: str | None = None
        ''', "catalog.py": '''
            from models import Product

            def dump(product):
                row = {"name": product.name, "price": product.price}
                if product.note is not None:
                    row["note"] = product.note
                return row

            def load(row):
                return Product(row["name"], row["price"], row.get("note"))
        '''},
        '''
            from catalog import dump, load
            from models import Product

            def test_new_record():
                assert dump(load({"name": "mug", "price": 50, "note": "recycled"})) == dump(Product("mug", 50, "recycled"))
                assert dump(Product("mug", 50, "recycled"))["note"] == "recycled"
        ''',
        '''
            from dataclasses import FrozenInstanceError
            import pytest
            from catalog import dump, load
            from models import Product

            def test_default_and_explicit_empty():
                row = {"name": "label", "price": 0}
                assert load(row).note is None
                assert dump(Product("label", 0)) == row
                empty = {"name": "label", "price": 0, "note": ""}
                assert dump(load(empty)) == empty
                assert row == {"name": "label", "price": 0}

            def test_frozen_product():
                p = Product("pen", 1)
                with pytest.raises(FrozenInstanceError):
                    p.price = 2
        ''',
    ),
    _task(
        "M03", "Write and read versioned message records",
        "Keep legacy codec.encode(text) returning a string and codec.decode accepting it "
        "as {'text': text, 'tags': []}. When tags are supplied to encode via keyword, write "
        "a version-2 dict {'version': 2, 'text': text, 'tags': [...]}; decode v2 and reject "
        "unknown record versions. Store.read/write must preserve the record type and return "
        "independent copies. In service, accept keyword-only tags=None on save and return "
        "the decoded dict from load. Existing string rows remain readable.",
        "Q10",
        {"codec.py": '''
            def encode(text):
                return text

            def decode(record):
                return {"text": record, "tags": []}
        ''', "store.py": '''
            from copy import deepcopy

            class Store:
                def __init__(self):
                    self.rows = {}

                def write(self, key, record):
                    self.rows[key] = str(record)

                def read(self, key):
                    return self.rows[key]
        ''', "service.py": '''
            from codec import encode, decode

            def save(store, key, text):
                store.write(key, encode(text))

            def load(store, key):
                return decode(store.read(key))
        '''},
        {"codec.py": '''
            def encode(text, *, tags=None):
                if tags is None:
                    return text
                return {"version": 2, "text": text, "tags": list(tags)}

            def decode(record):
                if isinstance(record, str):
                    return {"text": record, "tags": []}
                if record.get("version") != 2:
                    raise ValueError("unknown record version")
                return {"text": record["text"], "tags": list(record["tags"])}
        ''', "store.py": '''
            from copy import deepcopy

            class Store:
                def __init__(self):
                    self.rows = {}

                def write(self, key, record):
                    self.rows[key] = deepcopy(record)

                def read(self, key):
                    return deepcopy(self.rows[key])
        ''', "service.py": '''
            from codec import encode, decode

            def save(store, key, text, *, tags=None):
                store.write(key, encode(text, tags=tags))

            def load(store, key):
                return decode(store.read(key))
        '''},
        '''
            from store import Store
            from service import save, load

            def test_versioned_roundtrip():
                store = Store()
                save(store, "9", "Hello", tags=("queued",))
                assert load(store, "9") == {"text": "Hello", "tags": ["queued"]}
        ''',
        '''
            import pytest
            from codec import encode
            from service import save, load
            from store import Store

            def test_old_rows_and_unaliased_new_rows():
                store = Store()
                store.write("old", "Original")
                assert load(store, "old") == {"text": "Original", "tags": []}
                assert encode("xyz") == "xyz"
                labels = ["hot"]
                save(store, "new", "Order", tags=labels)
                labels.clear()
                first = store.read("new")
                assert first == {"version": 2, "text": "Order", "tags": ["hot"]}
                first["tags"].append("local")
                assert load(store, "new") == {"text": "Order", "tags": ["hot"]}

            def test_unknown_record_protocol():
                store = Store()
                store.write("future", {"version": 7, "text": "later"})
                with pytest.raises(ValueError):
                    load(store, "future")
        ''',
    ),
    _task(
        "M04", "Propagate inclusive query bounds",
        "Add optional keyword-only lower=None and upper=None to query.find and filters.in_bounds. "
        "Both provided bounds are inclusive, None means unbounded, 0 is a legitimate bound, "
        "and lower greater than upper raises ValueError even on empty input. Do not reorder "
        "or mutate the source rows.",
        "Q10",
        {"filters.py": "def in_bounds(score):\n    return True",
         "query.py": '''
             from filters import in_bounds

             def find(rows):
                 return [name for name, score in rows if in_bounds(score)]
         '''},
        {"filters.py": '''
            def in_bounds(score, *, lower=None, upper=None):
                if lower is not None and upper is not None and lower > upper:
                    raise ValueError("reversed bounds")
                return (lower is None or score >= lower) and (upper is None or score <= upper)
        ''', "query.py": '''
            from filters import in_bounds

            def find(rows, *, lower=None, upper=None):
                if lower is not None and upper is not None and lower > upper:
                    raise ValueError("reversed bounds")
                return [name for name, score in rows if in_bounds(score, lower=lower, upper=upper)]
        '''},
        '''
            from query import find

            def test_inclusive_bounds():
                assert find([("a", 4), ("b", 7), ("c", 8)], lower=4, upper=7) == ["a", "b"]
        ''',
        '''
            import pytest
            from filters import in_bounds
            from query import find

            def test_zero_and_unbounded():
                rows = [("positive", 2), ("negative", -1), ("zero", 0)]
                before = list(rows)
                assert find(rows, upper=0) == ["negative", "zero"]
                assert find(rows, lower=0, upper=0) == ["zero"]
                assert find(rows) == ["positive", "negative", "zero"]
                assert rows == before
                assert in_bounds(0, lower=0, upper=0)

            def test_reverse_is_checked_for_empty_query():
                with pytest.raises(ValueError):
                    find([], lower=2, upper=0)
                with pytest.raises(ValueError):
                    in_bounds(0, lower=2, upper=0)
        ''',
    ),
    _task(
        "M05", "Introduce ordered cancellation events",
        "Add events.cancelled(order) producing ('cancelled', order), a handlers.on_cancelled "
        "returning 'cancel:<order>', and wire the event into dispatch.process. Maintain original "
        "input order and duplicates, preserve placed events and continue to raise ValueError "
        "for unknown event types.",
        "Q10",
        {"events.py": "def placed(order):\n    return 'placed', order",
         "handlers.py": "def on_placed(order):\n    return f'place:{order}'",
         "dispatch.py": '''
             from handlers import on_placed

             def process(events):
                 result = []
                 for kind, order in events:
                     if kind != "placed":
                         raise ValueError("unknown event")
                     result.append(on_placed(order))
                 return result
         '''},
        {"events.py": '''
            def placed(order):
                return 'placed', order

            def cancelled(order):
                return 'cancelled', order
        ''', "handlers.py": '''
            def on_placed(order):
                return f'place:{order}'

            def on_cancelled(order):
                return f'cancel:{order}'
        ''', "dispatch.py": '''
            from handlers import on_placed, on_cancelled

            def process(events):
                result = []
                for kind, order in events:
                    if kind == "placed":
                        result.append(on_placed(order))
                    elif kind == "cancelled":
                        result.append(on_cancelled(order))
                    else:
                        raise ValueError("unknown event")
                return result
        '''},
        '''
            from events import cancelled, placed
            from dispatch import process

            def test_cancellation():
                assert process([placed("7"), cancelled("7")]) == ["place:7", "cancel:7"]
        ''',
        '''
            import pytest
            from events import cancelled, placed
            from dispatch import process
            from handlers import on_cancelled

            def test_order_and_duplicate_delivery():
                events = (cancelled(1), placed(2), placed(2), cancelled(4))
                assert cancelled(3) == ("cancelled", 3)
                assert on_cancelled(3) == "cancel:3"
                assert process(iter(events)) == ["cancel:1", "place:2", "place:2", "cancel:4"]
                assert process([]) == []
                assert process([placed("legacy")]) == ["place:legacy"]

            def test_unknown_event():
                with pytest.raises(ValueError):
                    process([("refunded", 5)])
        ''',
    ),
    _task(
        "M06", "Roll aggregation up to Monday-start weeks",
        "Add periods.bucket(day, grouping='daily') for date keys: daily uses day.isoformat(), "
        "weekly uses the Monday's ISO date (including when the week crosses a year), and "
        "unknown groupings raise ValueError. Forward keyword-only grouping='daily' from "
        "aggregation.totals, which must still accumulate signed amounts in first-seen key order "
        "and validate grouping even for empty input.",
        "Q07",
        {"periods.py": '''
            from datetime import timedelta

            def bucket(day):
                return day.isoformat()
        ''', "aggregation.py": '''
            from periods import bucket

            def totals(rows):
                result = {}
                for day, amount in rows:
                    key = bucket(day)
                    result[key] = result.get(key, 0) + amount
                return result
        '''},
        {"periods.py": '''
            from datetime import timedelta

            def bucket(day, grouping="daily"):
                if grouping == "daily":
                    return day.isoformat()
                if grouping == "weekly":
                    return (day - timedelta(days=day.weekday())).isoformat()
                raise ValueError("unknown grouping")
        ''', "aggregation.py": '''
            from periods import bucket

            def totals(rows, *, grouping="daily"):
                if grouping not in ("daily", "weekly"):
                    raise ValueError("unknown grouping")
                result = {}
                for day, amount in rows:
                    key = bucket(day, grouping)
                    result[key] = result.get(key, 0) + amount
                return result
        '''},
        '''
            from datetime import date
            from aggregation import totals

            def test_end_of_year_week():
                assert totals([(date(2020, 12, 31), 4), (date(2021, 1, 3), 2)], grouping="weekly") == {"2020-12-28": 6}
        ''',
        '''
            from datetime import date
            import pytest
            from aggregation import totals
            from periods import bucket

            def test_rollover_and_original_order():
                a, b, c = date(2025, 1, 6), date(2025, 1, 5), date(2024, 12, 31)
                rows = [(a, 2), (b, 5), (c, -2), (b, 1)]
                assert list(totals(rows, grouping="weekly").items()) == [("2025-01-06", 2), ("2024-12-30", 4)]
                assert list(totals(rows).items()) == [("2025-01-06", 2), ("2025-01-05", 6), ("2024-12-31", -2)]
                assert bucket(b) == "2025-01-05"

            def test_invalid_grouping():
                with pytest.raises(ValueError):
                    totals([], grouping="week")
        ''',
    ),
    _task(
        "M07", "Deduplicate normalized export keys stably",
        "Implement input_rows.canonical_key with strip plus casefold. Use it in dedupe.first_rows "
        "to keep the first record for each normalized ID. Exporter should call first_rows before "
        "extracting the original names, preserving original spelling and record order. Empty "
        "input stays empty; accept iterators and do not mutate input records.",
        "Q07",
        {"input_rows.py": "def canonical_key(raw):\n    return raw",
         "dedupe.py": '''
             from input_rows import canonical_key

             def first_rows(rows):
                 index = {canonical_key(row["id"]): row for row in rows}
                 return list(index.values())
         ''', "exporter.py": '''
             def names(rows):
                 return [row["name"] for row in rows]
         '''},
        {"input_rows.py": "def canonical_key(raw):\n    return raw.strip().casefold()",
         "dedupe.py": '''
             from input_rows import canonical_key

             def first_rows(rows):
                 index = {}
                 for row in rows:
                     index.setdefault(canonical_key(row["id"]), row)
                 return list(index.values())
         ''', "exporter.py": '''
             from dedupe import first_rows

             def names(rows):
                 return [row["name"] for row in first_rows(rows)]
         '''},
        '''
            from exporter import names

            def test_case_normalized_export():
                assert names([{"id": " Z ", "name": "First"}, {"id": "z", "name": "Later"}]) == ["First"]
        ''',
        '''
            from dedupe import first_rows
            from exporter import names
            from input_rows import canonical_key

            def test_preserve_first_record_and_order():
                rows = [
                    {"id": " Straße ", "name": "Origin"},
                    {"id": "aaaa", "name": "Second"},
                    {"id": "strasse", "name": "Omit"},
                    {"id": " Bö ", "name": "Third"},
                ]
                before = [row.copy() for row in rows]
                assert canonical_key(" Bö\\t") == "bö"
                assert first_rows(iter(rows))[0] is rows[0]
                assert names(iter(rows)) == ["Origin", "Second", "Third"]
                assert rows == before and names(iter(())) == []
        ''',
    ),
    _task(
        "M08", "Propagate shape accessibility labels",
        "Append optional label=None to shape.Box without changing positional width/height, "
        "frozen state or area. In render.describe preserve 'box <width>x<height>' when "
        "label is None and append ': ' followed by the exact label otherwise (including "
        "empty strings). All geometry defaults must remain unchanged.",
        "Q10",
        {"shape.py": '''
            from dataclasses import dataclass

            @dataclass(frozen=True)
            class Box:
                width: int
                height: int

                def area(self):
                    return self.width * self.height
        ''', "render.py": '''
            def describe(box):
                return f"box {box.width}x{box.height}"
        '''},
        {"shape.py": '''
            from dataclasses import dataclass

            @dataclass(frozen=True)
            class Box:
                width: int
                height: int
                label: str | None = None

                def area(self):
                    return self.width * self.height
        ''', "render.py": '''
            def describe(box):
                base = f"box {box.width}x{box.height}"
                return base if box.label is None else f"{base}: {box.label}"
        '''},
        '''
            from shape import Box
            from render import describe

            def test_named_box():
                assert describe(Box(2, 3, label="north panel")) == "box 2x3: north panel"
        ''',
        '''
            from dataclasses import FrozenInstanceError
            import pytest
            from shape import Box
            from render import describe

            def test_geometry_and_labels():
                box = Box(0, 5)
                assert box.area() == 0 and describe(box) == "box 0x5"
                assert describe(Box(7, 9, "")) == "box 7x9: "
                assert Box(7, 9, "padding").area() == 63
                assert describe(Box(4, 1, " a\\n")) == "box 4x1:  a\\n"
                with pytest.raises(FrozenInstanceError):
                    box.width = 9
        ''',
    ),
    _task(
        "M09", "Use one canonical identifier for index and lookup",
        "Centralize identifier normalization in reader.identifier: strip, casefold, replace "
        "each whitespace run with one hyphen, and reject blank identifiers with ValueError. "
        "Index.build and lookup.find must both use it. On collisions last record wins; for "
        "missing identifiers find returns None. Preserve the records and accept one-pass iterables.",
        "Q06",
        {"reader.py": "def identifier(raw):\n    return raw.strip()",
         "index.py": '''
             from reader import identifier

             def build(records):
                 return {identifier(row["id"]): row for row in records}
         ''', "lookup.py": '''
             def find(index, raw):
                 return index.get(raw.lower())
         '''},
        {"reader.py": '''
            def identifier(raw):
                key = "-".join(raw.split()).casefold()
                if not key:
                    raise ValueError("blank identifier")
                return key
        ''', "lookup.py": '''
            from reader import identifier

            def find(index, raw):
                return index.get(identifier(raw))
        '''},
        '''
            from index import build
            from lookup import find

            def test_canonical_query():
                row = {"id": " Build  Job ", "value": 3}
                assert find(build([row]), "build-job") is row
        ''',
        '''
            import pytest
            from index import build
            from lookup import find

            def test_collisions_and_input_ownership():
                first = {"id": " Straße\\tEdit", "value": 1}
                last = {"id": "STRASSE-edit ", "value": 8}
                index = build(iter((first, last)))
                assert list(index) == ["strasse-edit"]
                assert find(index, "  strasse   EDIT") is last
                assert find(index, "missing") is None
                assert first["id"] == " Straße\\tEdit" and last["id"] == "STRASSE-edit "

            def test_blank_identifier():
                with pytest.raises(ValueError):
                    build([{"id": " "}])
                with pytest.raises(ValueError):
                    find({}, "\\t")
        ''',
    ),
    _task(
        "M10", "Express scheduler quotas in bytes or KiB",
        "Add keyword-only unit='B' to limits.within and scheduler.accepted. Sizes are "
        "always bytes; quota can be in 'B' or 'KiB' (1024 bytes). Exact quota is allowed, "
        "unsupported units and negative sizes/quotas raise ValueError. Preserve the default "
        "bytes behavior, validate unit and quota on empty schedules, and retain accepted order.",
        "Q10",
        {"limits.py": '''
            def within(size, quota):
                if min(size, quota) < 0:
                    raise ValueError("negative quota or size")
                return size <= quota
        ''', "scheduler.py": '''
            from limits import within

            def accepted(rows, quota):
                return [job for job, size in rows if within(size, quota)]
        '''},
        {"limits.py": '''
            def within(size, quota, *, unit="B"):
                if min(size, quota) < 0:
                    raise ValueError("negative quota or size")
                if unit == "KiB":
                    quota *= 1024
                elif unit != "B":
                    raise ValueError("unknown quota unit")
                return size <= quota
        ''', "scheduler.py": '''
            from limits import within

            def accepted(rows, quota, *, unit="B"):
                within(0, quota, unit=unit)
                return [job for job, size in rows if within(size, quota, unit=unit)]
        '''},
        '''
            from scheduler import accepted

            def test_explicit_unit():
                assert accepted([("odd", 1025), ("fits", 1024)], 1, unit="KiB") == ["fits"]
        ''',
        '''
            import pytest
            from limits import within
            from scheduler import accepted

            def test_boundaries_and_order():
                jobs = [("z", 0), ("j", 2048), ("large", 2049), ("a", 1025)]
                assert accepted(iter(jobs), 2, unit="KiB") == ["z", "j", "a"]
                assert accepted(jobs, 2) == ["z"]
                assert within(12, 12)
                assert within(1, 0, unit="KiB") is False

            def test_invalid_quota():
                with pytest.raises(ValueError):
                    accepted([], 1, unit="KB")
                with pytest.raises(ValueError):
                    accepted([], -1)
                with pytest.raises(ValueError):
                    accepted([("bad", -1)], 10)
        ''',
    ),
]


CASES += [
    _task(
        "I01", "Invalidate only the updated cache key",
        "Fix stale reads in Repository.update in api.py. Invalidate only the updated key "
        "after a successful write. Unrelated cached reads must remain hits; updating a "
        "nonexistent key still raises KeyError and must not clear the cache. Leave cache.py intact.",
        "Q04",
        {"cache.py": '''
            class Cache:
                def __init__(self):
                    self.values = {}

                def get(self, key, load):
                    if key not in self.values:
                        self.values[key] = load(key)
                    return self.values[key]

                def discard(self, key):
                    self.values.pop(key, None)
        ''', "api.py": '''
            from cache import Cache

            class Repository:
                def __init__(self, rows):
                    self.rows = dict(rows)
                    self.cache = Cache()

                def get(self, key):
                    return self.cache.get(key, self.rows.__getitem__)

                def update(self, key, value):
                    if key not in self.rows:
                        raise KeyError(key)
                    self.rows[key] = value
        '''},
        {"api.py": '''
            from cache import Cache

            class Repository:
                def __init__(self, rows):
                    self.rows = dict(rows)
                    self.cache = Cache()

                def get(self, key):
                    return self.cache.get(key, self.rows.__getitem__)

                def update(self, key, value):
                    if key not in self.rows:
                        raise KeyError(key)
                    self.rows[key] = value
                    self.cache.discard(key)
        '''},
        '''
            from api import Repository

            def test_read_after_update():
                repo = Repository({"p": "old"})
                assert repo.get("p") == "old"
                repo.update("p", "new")
                assert repo.get("p") == "new"
        ''',
        '''
            import pytest
            from api import Repository

            def test_precise_invalidation():
                repo = Repository({"x": 0, "y": 4, "z": 5})
                assert [repo.get("x"), repo.get("y")] == [0, 4]
                repo.update("x", None)
                assert repo.cache.values == {"y": 4}
                repo.rows["y"] = -1
                assert repo.get("y") == 4
                assert repo.get("x") is None
                repo.update("z", 6)
                assert repo.get("z") == 6
                with pytest.raises(KeyError):
                    repo.update("missing", 9)
                assert repo.get("y") == 4
        ''',
    ),
    _task(
        "I02", "Make batch imports atomic",
        "Make importer.apply_batch all-or-nothing. Rows are one-pass (name, positive int value) "
        "pairs, with nonempty names and unique names relative to the collection and batch. "
        "Keep insertion order and return the inserted count. Any rejected row, even in the "
        "middle, raises ValueError and leaves collection.rows unchanged (including the same list "
        "object). Preserve Collection.add's public behavior.",
        "Q07",
        {"collection.py": '''
            class Collection:
                def __init__(self):
                    self.rows = []

                def add(self, name, value):
                    if not name or type(value) is not int or value <= 0:
                        raise ValueError("invalid row")
                    if any(old == name for old, _ in self.rows):
                        raise ValueError("duplicate name")
                    self.rows.append((name, value))
        ''', "importer.py": '''
            def apply_batch(collection, rows):
                count = 0
                for name, value in rows:
                    collection.add(name, value)
                    count += 1
                return count
        '''},
        {"importer.py": '''
            def apply_batch(collection, rows):
                start = len(collection.rows)
                try:
                    for name, value in rows:
                        collection.add(name, value)
                except Exception:
                    del collection.rows[start:]
                    raise
                return len(collection.rows) - start
        '''},
        '''
            from collection import Collection
            from importer import apply_batch

            def test_valid_batch():
                data = Collection()
                assert apply_batch(data, [("new", 5), ("next", 1)]) == 2
                assert data.rows == [("new", 5), ("next", 1)]
        ''',
        '''
            import pytest
            from collection import Collection
            from importer import apply_batch

            def test_bad_middle_is_rolled_back_in_place():
                data = Collection()
                data.add("retained", 4)
                alias = data.rows
                with pytest.raises(ValueError):
                    apply_batch(data, iter([("new", 5), ("bad", False), ("future", 3)]))
                assert data.rows is alias
                assert alias == [("retained", 4)]
                assert apply_batch(data, iter([("new", 3)])) == 1

            def test_duplicate_and_empty_transactions():
                data = Collection()
                with pytest.raises(ValueError):
                    apply_batch(data, [("once", 1), ("once", 2)])
                assert data.rows == []
                assert apply_batch(data, []) == 0
        ''',
    ),
    _task(
        "I03", "Honor the exclusive lease expiry instant",
        "Correct LeaseBook so a lease is active strictly before its deadline and not at "
        "equality. Renewals replace the deadline using the injected clock's current time. "
        "Missing keys are inactive. Changing one lease must not change another. Preserve "
        "time_source.py and the existing APIs.",
        "Q04",
        {"time_source.py": '''
            class Clock:
                def __init__(self, now=0):
                    self.now = now

                def tick(self, seconds):
                    self.now += seconds

                def __call__(self):
                    return self.now
        ''', "lease.py": '''
            class LeaseBook:
                def __init__(self, clock):
                    self.clock = clock
                    self.deadlines = {}

                def renew(self, key, duration):
                    self.deadlines[key] = self.clock() + duration

                def active(self, key):
                    return key in self.deadlines and self.clock() <= self.deadlines[key]
        '''},
        {"lease.py": '''
            class LeaseBook:
                def __init__(self, clock):
                    self.clock = clock
                    self.deadlines = {}

                def renew(self, key, duration):
                    self.deadlines[key] = self.clock() + duration

                def active(self, key):
                    return key in self.deadlines and self.clock() < self.deadlines[key]
        '''},
        '''
            from time_source import Clock
            from lease import LeaseBook

            def test_expires_at_boundary():
                clock = Clock()
                leases = LeaseBook(clock)
                leases.renew("blue", 5)
                clock.tick(5)
                assert not leases.active("blue")
        ''',
        '''
            from time_source import Clock
            from lease import LeaseBook

            def test_renewal_and_other_lease():
                clock = Clock(100)
                leases = LeaseBook(clock)
                leases.renew("primary", 3)
                leases.renew("backup", 20)
                clock.tick(2)
                assert leases.active("primary")
                leases.renew("primary", 5)
                clock.tick(4)
                assert leases.active("primary") and leases.active("backup")
                clock.tick(1)
                assert leases.active("backup") and not leases.active("primary")
                leases.renew("instantly-expired", 0)
                assert not leases.active("instantly-expired")
                assert not leases.active("missing")
        ''',
    ),
    _task(
        "I04", "Read current ledger entries without swallowing parse errors",
        "Fix parser.entry's schema adapter: legacy rows use cents and current rows use a "
        "nested amount with key minor. Accept legacy or current, prefer amount if both "
        "are present, and still raise KeyError or ValueError for malformed current data "
        "without falling back. The currency and total calculation in summarize.py must not change.",
        "Q08",
        {"parser.py": '''
            def entry(row):
                return row["currency"], int(row["cents"])
        ''', "summarize.py": '''
            from parser import entry

            def totals(rows):
                result = {}
                for row in rows:
                    currency, value = entry(row)
                    result[currency] = result.get(currency, 0) + value
                return result
        '''},
        {"parser.py": '''
            def entry(row):
                value = row["amount"]["minor"] if "amount" in row else row["cents"]
                return row["currency"], int(value)
        '''},
        '''
            from summarize import totals

            def test_current_schema():
                assert totals([{"currency": "USD", "amount": {"minor": "26"}}]) == {"USD": 26}
        ''',
        '''
            import pytest
            from summarize import totals

            def test_mix_versions_and_preserve_currency():
                rows = [{"currency": "USD", "amount": {"minor": 0}, "cents": 40},
                        {"currency": "USD", "cents": "5"}, {"currency": "CAD", "amount": {"minor": "-3"}}]
                assert totals(rows) == {"USD": 5, "CAD": -3}
                assert rows[0]["cents"] == 40

            def test_current_schema_does_not_fall_back():
                with pytest.raises(ValueError):
                    totals([{"currency": "USD", "amount": {"minor": "broken"}, "cents": 21}])
                with pytest.raises(KeyError):
                    totals([{"currency": "USD", "amount": {}, "cents": 21}])
        ''',
    ),
    _task(
        "I05", "Preserve original display labels and normalized stable ties",
        "The display list should sort rows alphabetically by a trimmed casefolded label, "
        "preserving original row order for ties. Keep exact label spelling/spacing in rendered "
        "entries and leave the input unchanged. display.py should continue using sorter.ordered.",
        "Q07",
        {"sorter.py": '''
            def ordered(rows):
                return sorted(rows, key=lambda row: (row["label"].strip().lower(), row["id"]))
        ''', "display.py": '''
            from sorter import ordered

            def lines(rows):
                return [f'{row["id"]}: {row["label"]}' for row in ordered(rows)]
        '''},
        {"sorter.py": '''
            def ordered(rows):
                return sorted(rows, key=lambda row: row["label"].strip().casefold())
        '''},
        '''
            from display import lines

            def test_unique_labels():
                assert lines([{"id": 1, "label": "Beta"}, {"id": 2, "label": "alpha"}]) == ["2: alpha", "1: Beta"]
        ''',
        '''
            from display import lines

            def test_ties_stay_stable_and_labels_not_rewritten():
                data = [{"id": 9, "label": " Straße "}, {"id": 3, "label": "strasse"},
                        {"id": 1, "label": " apple "}, {"id": 4, "label": "APPLE"}]
                before = [row.copy() for row in data]
                assert lines(iter(data)) == ["1:  apple ", "4: APPLE", "9:  Straße ", "3: strasse"]
                assert data == before
                assert lines([]) == []

            def test_stable_ascii_ties_do_not_sort_by_id():
                assert lines([{"id": 7, "label": "High"}, {"id": 1, "label": "high"}]) == ["7: High", "1: high"]
        ''',
    ),
    _task(
        "I06", "Make resubscribe idempotent without changing order",
        "Fix duplicate notifications when a recipient resubscribes while already active. "
        "Preserve insertion order and independent recipients. Unsubscribing is idempotent; "
        "a previously unsubscribed recipient can subscribe again once at the end. Do not "
        "change sender.py; leave deliver returning the notification list.",
        "Q04",
        {"subscription.py": '''
            class Subscription:
                def __init__(self):
                    self.recipients = []

                def subscribe(self, name):
                    self.recipients.append(name)

                def unsubscribe(self, name):
                    if name in self.recipients:
                        self.recipients.remove(name)
        ''', "sender.py": '''
            def deliver(subscription, message):
                return [(recipient, message) for recipient in subscription.recipients]
        '''},
        {"subscription.py": '''
            class Subscription:
                def __init__(self):
                    self.recipients = []

                def subscribe(self, name):
                    if name not in self.recipients:
                        self.recipients.append(name)

                def unsubscribe(self, name):
                    if name in self.recipients:
                        self.recipients.remove(name)
        '''},
        '''
            from subscription import Subscription
            from sender import deliver

            def test_only_one_notification():
                sub = Subscription()
                sub.subscribe("sam")
                sub.subscribe("sam")
                assert deliver(sub, "hello") == [("sam", "hello")]
        ''',
        '''
            from subscription import Subscription
            from sender import deliver

            def test_resubscription_and_separate_recipients():
                s = Subscription()
                s.unsubscribe("missing")
                for name in ("z", "b", "z", "a"):
                    s.subscribe(name)
                assert deliver(s, 1) == [("z", 1), ("b", 1), ("a", 1)]
                s.unsubscribe("z")
                s.unsubscribe("z")
                assert deliver(s, 2) == [("b", 2), ("a", 2)]
                s.subscribe("z")
                assert deliver(s, 3) == [("b", 3), ("a", 3), ("z", 3)]
                assert deliver(Subscription(), 4) == []
        ''',
    ),
    _task(
        "I07", "Continue feed pages after the last emitted ID",
        "Fix feed.page pagination so its cursor encodes the ID of the last returned row and "
        "resumption includes only IDs strictly greater. IDs are unique and already ascending; "
        "cursor token format is unchanged. Emit next=None when there is no later row, including "
        "empty pages and exact last-page boundaries. Preserve page item serialization and reject "
        "invalid tokens and nonpositive limits with ValueError.",
        "Q04",
        {"cursor.py": '''
            def encode(row_id):
                return f"after:{row_id}"

            def decode(token):
                if not token.startswith("after:"):
                    raise ValueError("invalid cursor")
                return int(token.removeprefix("after:"))
        ''', "serializers.py": '''
            def result(rows, token):
                return {"items": [{"id": ident, "body": body} for ident, body in rows], "next": token}
        ''', "feed.py": '''
            from cursor import encode, decode
            from serializers import result

            def page(rows, limit, token=None):
                if limit < 1:
                    raise ValueError("positive page size required")
                after = decode(token) if token is not None else None
                available = [row for row in rows if after is None or row[0] >= after]
                shown = available[:limit]
                return result(shown, encode(shown[-1][0]) if len(available) > limit else None)
        '''},
        {"feed.py": '''
            from cursor import encode, decode
            from serializers import result

            def page(rows, limit, token=None):
                if limit < 1:
                    raise ValueError("positive page size required")
                after = decode(token) if token is not None else None
                available = [row for row in rows if after is None or row[0] > after]
                shown = available[:limit]
                return result(shown, encode(shown[-1][0]) if len(available) > limit else None)
        '''},
        '''
            from feed import page

            def test_single_page():
                assert page([(2, "start"), (8, "end")], 3) == {
                    "items": [{"id": 2, "body": "start"}, {"id": 8, "body": "end"}], "next": None,
                }
        ''',
        '''
            import pytest
            from feed import page

            def test_no_duplicates_or_gaps():
                rows = [(0, "a"), (7, "b"), (38, ""), (45, "d")]
                first = page(rows, 2)
                second = page(rows, 2, first["next"])
                assert first["next"] == "after:7"
                assert first["items"] + second["items"] == page(rows, 10)["items"]
                assert second["next"] is None
                assert page(rows, 1, "after:45") == page([], 1) == {"items": [], "next": None}

            def test_bad_bounds():
                with pytest.raises(ValueError):
                    page([], 1, "corrupt")
                with pytest.raises(ValueError):
                    page([], 0)
        ''',
    ),
    _task(
        "I08", "Make the refund ledger retry-safe",
        "Each (order ID, refund reference) must produce at most one ledger entry; a retry "
        "with the same amount is a no-op and returns the original entry. A different amount "
        "for that same key raises ValueError without changing the ledger. Distinct refs or "
        "orders still post independently, with existing validation of positive amounts. "
        "Don't change the order or invoice APIs.",
        "Q07",
        {"orders.py": '''
            def refund(ledger, order, ref, amount):
                if amount <= 0:
                    raise ValueError("refund must be positive")
                return ledger.append(order, ref, amount)
        ''', "invoice.py": '''
            def total_refunded(ledger, order):
                return sum(amount for owner, _, amount in ledger.entries if owner == order)
        ''', "ledger.py": '''
            class Ledger:
                def __init__(self):
                    self.entries = []

                def append(self, order, ref, amount):
                    entry = (order, ref, amount)
                    self.entries.append(entry)
                    return entry
        '''},
        {"ledger.py": '''
            class Ledger:
                def __init__(self):
                    self.entries = []

                def append(self, order, ref, amount):
                    for entry in self.entries:
                        if entry[:2] == (order, ref):
                            if entry[2] != amount:
                                raise ValueError("conflicting refund")
                            return entry
                    entry = (order, ref, amount)
                    self.entries.append(entry)
                    return entry
        '''},
        '''
            from orders import refund
            from invoice import total_refunded
            from ledger import Ledger

            def test_first_refund():
                ledger = Ledger()
                assert refund(ledger, "o1", "r9", 12) == ("o1", "r9", 12)
                assert total_refunded(ledger, "o1") == 12
        ''',
        '''
            import pytest
            from orders import refund
            from invoice import total_refunded
            from ledger import Ledger

            def test_retry_and_scoped_key():
                ledger = Ledger()
                original = refund(ledger, "a", "r", 3)
                assert refund(ledger, "a", "r", 3) is original
                refund(ledger, "a", "s", 7)
                refund(ledger, "b", "r", 8)
                assert ledger.entries == [("a", "r", 3), ("a", "s", 7), ("b", "r", 8)]
                assert total_refunded(ledger, "a") == 10 and total_refunded(ledger, "b") == 8

            def test_conflict_and_invalid_amounts():
                ledger = Ledger()
                refund(ledger, "a", "r", 4)
                with pytest.raises(ValueError):
                    refund(ledger, "a", "r", 20)
                with pytest.raises(ValueError):
                    refund(ledger, "a", "x", 0)
                assert ledger.entries == [("a", "r", 4)]
        ''',
    ),
    _task(
        "I09", "Clean jobs up exactly once on every exit",
        "Fix service.run: close the resource exactly once whether the callable succeeds "
        "or fails. Preserve the exact original job exception even when closing also "
        "raises; on success, a cleanup exception must propagate. Return the actual job "
        "result on successful cleanup. Preserve job.py and cleanup.py.",
        "Q08",
        {"job.py": '''
            def execute(job, resource):
                return job(resource)
        ''', "cleanup.py": '''
            def close(resource):
                resource.close()
        ''', "service.py": '''
            from job import execute
            from cleanup import close

            def run(job, resource):
                result = execute(job, resource)
                close(resource)
                return result
        '''},
        {"service.py": '''
            from job import execute
            from cleanup import close

            def run(job, resource):
                try:
                    result = execute(job, resource)
                except BaseException:
                    try:
                        close(resource)
                    except BaseException:
                        pass
                    raise
                close(resource)
                return result
        '''},
        '''
            import pytest
            from service import run

            def test_job_failure_cleans_up():
                called = []
                class Resource:
                    def close(self):
                        called.append("closed")
                def broken(_):
                    raise ValueError("job failed")
                with pytest.raises(ValueError, match="job failed"):
                    run(broken, Resource())
                assert called == ["closed"]
        ''',
        '''
            import pytest
            from service import run

            def test_cleanup_failure_cannot_mask_job_exception():
                original = LookupError("original")
                close_attempts = []
                class Leaky:
                    def close(self):
                        close_attempts.append("close")
                        raise RuntimeError("cleanup")
                def fail(_):
                    raise original
                with pytest.raises(LookupError) as error:
                    run(fail, Leaky())
                assert error.value is original
                with pytest.raises(RuntimeError, match="cleanup"):
                    run(lambda res: 0, Leaky())
                assert close_attempts == ["close", "close"]

            def test_cleanup_after_success():
                order = []
                class Resource:
                    def close(self):
                        order.append("close")
                def job(resource):
                    order.append("work")
                    return resource
                instance = Resource()
                assert run(job, instance) is instance
                assert order == ["work", "close"]
        ''',
    ),
    _task(
        "I10", "Round-trip absent and explicit-empty table values",
        "Update normalization/import/export so a missing or None note is stored as None "
        "and omitted when exporting, an explicit empty or whitespace-only note is stored "
        "and exported as '', and other strings are trimmed as before. Preserve ID values, "
        "input order and input rows without mutation.",
        "Q10",
        {"normalize.py": '''
            def note(value):
                return (value or "").strip()
        ''', "import_table.py": '''
            from normalize import note

            def ingest(rows):
                return [(row["id"], note(row.get("note", ""))) for row in rows]
        ''', "export_table.py": '''
            def export(rows):
                return [{"id": ident, "note": value} for ident, value in rows]
        '''},
        {"normalize.py": '''
            def note(value):
                return None if value is None else value.strip()
        ''', "import_table.py": '''
            from normalize import note

            def ingest(rows):
                return [(row["id"], note(row.get("note"))) for row in rows]
        ''', "export_table.py": '''
            def export(rows):
                return [{"id": ident} if value is None else {"id": ident, "note": value}
                        for ident, value in rows]
        '''},
        '''
            from import_table import ingest
            from export_table import export

            def test_normal_rows():
                assert export(ingest([{"id": 1, "note": "  fresh "}, {"id": 2, "note": "old"}])) == [
                    {"id": 1, "note": "fresh"}, {"id": 2, "note": "old"},
                ]
        ''',
        '''
            from import_table import ingest
            from export_table import export
            from normalize import note

            def test_explicit_empty_and_missing_survive_roundtrip():
                rows = [{"id": 9}, {"id": 4, "note": ""}, {"id": 0, "note": None}, {"id": 4, "note": " \\t"}]
                before = [row.copy() for row in rows]
                internal = ingest(iter(rows))
                assert internal == [(9, None), (4, ""), (0, None), (4, "")]
                assert export(internal) == [{"id": 9}, {"id": 4, "note": ""}, {"id": 0}, {"id": 4, "note": ""}]
                assert ingest(export(internal)) == internal
                assert rows == before
                assert note(None) is None and note("") == ""
        ''',
    ),
]


def get_cases(case_ids: list[str] | None = None, split: str | None = None, ablation_only: bool = False) -> list[WorkspaceCase]:
    return [
        case for case in CASES if (case_ids is None or case.id in case_ids)
        and (split in (None, "all") or case.split == split) and (not ablation_only or case.ablation)
    ]

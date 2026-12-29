"""Experiment 8 sealed held-out task fixtures, set 4 (split "heldout"). SEALED: not for tuning.

* ``HO4-A`` (decomposable): report cards from independent late-work, averaging and letter-grade rules that meet only
  in ``report_card.py``.
* ``HO4-B`` (decomposable): printed song sheets; a parsing, ordering, transposing and layout pipeline that meets
  only in ``songbook.py``.
* ``HO4-C`` (debugging): refunds counted as spending; the direction of the money is lost in the import and two other
  modules depend on that loss.
* ``HO4-CONTROL`` (control): one new option on one function; a single worker suffices.

Only ``request``, ``files`` and the public tests may reach a model. Hidden tests, reference solutions, component
metadata and notes stay sealed. Every repository is deterministic and uses the standard library only.
"""

from __future__ import annotations

from .types import CATEGORY_CONTROL, CATEGORY_DEBUGGING, CATEGORY_DECOMPOSABLE, SPLIT_HELDOUT, TaskFixture

HELDOUT4_FIXTURE_IDS = ("HO4-A", "HO4-B", "HO4-C", "HO4-CONTROL")


def _src(text: str) -> str:
    """Normalize an embedded file: no leading blank line and exactly one trailing newline."""
    return text.lstrip("\n").rstrip() + "\n"


def _paragraphs(*blocks: str) -> str:
    """Join hand-wrapped paragraphs into single lines separated by blank lines."""
    return "\n\n".join(" ".join(block.split()) for block in blocks)


# ----------------------------------------------------------------------------------------------------------------
# HO4-A: report cards (decomposable)
# ----------------------------------------------------------------------------------------------------------------

_GRADES_REQUEST = _paragraphs(
    """
    Our report cards are unfair: `report_card.build_report_card` adds up all the points a student earned and divides
    them by the points that were possible, so one long exam outweighs a whole term of homework, late work counts in
    full and one bad quiz can never be forgiven. Please add weighted categories, a late-work rule, dropped lowest
    results and letter grades. Every percentage inside the program is a whole number of tenths of a percent (875
    means 87.5%), and `models.py` (the `Result(title, category, points, max_points, days_late=0)` dataclass) must
    not change.
    """,
    """
    Late work is handled by `late_policy.counted_points(points, days_late) -> int`. Work that is 0 days late keeps
    all its points. Every day late costs 10% of the earned points, but never more than 50% in total, and work that
    is more than 7 days late counts 0 points. The result is rounded down to whole points: 45 points count as 40 when
    the work is 1 day late and as 31 when it is 3 days late. Negative points or a negative number of days raise
    `ValueError`.
    """,
    """
    Averages come from `averages.category_percent(scores, drop_lowest=0) -> int`, where `scores` is a list of
    `(points, max_points)` pairs. The `drop_lowest` scores with the lowest ratio of points to maximum are left out
    first (of equal ratios, the one that comes earlier in the list goes first), but at least one score is always
    kept, however large `drop_lowest` is. The result is the sum of the remaining points divided by the sum of the
    remaining maximums, in tenths of a percent and rounded half up: `[(7, 10), (18, 20)]` gives 833, and 900 with
    `drop_lowest=1`; `[(1, 16)]` gives 63. Points above the maximum are allowed (bonus work), so a result can be
    more than 1000. An empty list, a maximum below 1, negative points or a negative `drop_lowest` raises
    `ValueError`. The list that is passed in must not be changed.
    """,
    """
    Letters come from `letters.letter_grade(tenths) -> str`: A from 900, B from 800, C from 700, D from 600 and F
    below 600. In the bands B, C and D the lowest 30 tenths get a minus and the highest 30 a plus, so 800 to 829 is
    "B-", 830 to 869 is "B" and 870 to 899 is "B+". For A, 900 to 929 is "A-" and everything from 930 up is "A";
    there is no "A+", and F never has a sign. A negative value raises `ValueError`.
    """,
    """
    `report_card.build_report_card(student, results, weights, drop_lowest=None) -> dict` puts it together.
    `weights` maps each category to its whole-number weight, and `drop_lowest` maps a category to the number of its
    lowest results to drop (a category that is not listed, or `None` for the whole argument, drops nothing). The
    late rule is applied first: a category's percentage is `category_percent` of its
    `(counted_points(points, days_late), max_points)` pairs, in the order of `results`. The overall percentage is
    the mean of the category percentages weighted by `weights`, in tenths of a percent and rounded half up. A
    category without any results is left out, and its weight does not count.
    """,
    """
    The returned dict has the keys `student`, `categories` (one dict with `category`, `percent` and `letter` per
    category, in the order of `weights`, with `percent` in tenths), `overall` (in tenths), `letter` (the letter for
    the overall percentage) and `summary`, a text such as "Ada: 87.5% (B+)" with the student, the overall percentage
    with exactly one decimal and the letter. When there are no results at all, `categories` is empty, `overall` and
    `letter` are `None` and the summary is "Ada: no results yet". A result whose category is not in `weights` and a
    weight below 1 raise `ValueError`, and errors from the late, average and letter rules propagate.
    """,
)

_GRADES_MODELS = _src(r'''
"""Shared gradebook data model. Do not change this file."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Result:
    """One marked piece of work; `days_late` is 0 for work handed in on time."""

    title: str
    category: str
    points: int
    max_points: int
    days_late: int = 0
''')

_GRADES_LATE_STUB = _src(r'''
"""Rule for work that is handed in late."""

from __future__ import annotations


def counted_points(points: int, days_late: int) -> int:
    """Points that count for work handed in `days_late` days late."""
    raise NotImplementedError
''')

_GRADES_AVERAGES_STUB = _src(r'''
"""Category averages with dropped lowest scores."""

from __future__ import annotations


def category_percent(scores: list[tuple[int, int]], drop_lowest: int = 0) -> int:
    """Average of `(points, max_points)` pairs in tenths of a percent."""
    raise NotImplementedError
''')

_GRADES_LETTERS_STUB = _src(r'''
"""Letter grades."""

from __future__ import annotations


def letter_grade(tenths: int) -> str:
    """Letter for a percentage given in tenths of a percent, such as 'B+' for 875."""
    raise NotImplementedError
''')

_GRADES_REPORT_BASE = _src(r'''
"""Report cards."""

from __future__ import annotations

from models import Result


def build_report_card(
    student: str,
    results: list[Result],
    weights: dict[str, int],
    drop_lowest: dict[str, int] | None = None,
) -> dict:
    """Report card for one student. For now: all points earned divided by all points possible."""
    earned = sum(result.points for result in results)
    possible = sum(result.max_points for result in results)
    overall = 1000 * earned // possible if possible else 0
    return {"student": student, "overall": overall, "summary": f"{student}: {overall / 10}%"}
''')

_GRADES_PUBLIC_TEST = _src(r'''
"""Smoke checks for report cards."""

from __future__ import annotations

from averages import category_percent
from late_policy import counted_points
from letters import letter_grade
from models import Result
from report_card import build_report_card


def test_late_work_loses_points() -> None:
    assert counted_points(45, 1) == 40


def test_lowest_score_is_dropped() -> None:
    assert category_percent([(7, 10), (18, 20)], drop_lowest=1) == 900


def test_letters_have_signs() -> None:
    assert letter_grade(875) == "B+"


def test_single_result_report() -> None:
    card = build_report_card("Ada", [Result("Midterm", "exams", 35, 40)], {"exams": 1})
    assert card["overall"] == 875
    assert card["summary"] == "Ada: 87.5% (B+)"


def test_exams_and_homework_are_weighted() -> None:
    results = [Result("Midterm", "exams", 80, 100), Result("Essay", "homework", 10, 10)]
    card = build_report_card("Ada", results, {"exams": 3, "homework": 1})
    assert card["overall"] == 850
    assert card["letter"] == "B"
''')

_GRADES_LATE_REF = _src(r'''
"""Rule for work that is handed in late."""

from __future__ import annotations

PERCENT_PER_DAY = 10
MAX_PENALTY_PERCENT = 50
LAST_ACCEPTED_DAY = 7


def counted_points(points: int, days_late: int) -> int:
    """Points that count for work handed in `days_late` days late, rounded down to whole points."""
    if points < 0 or days_late < 0:
        raise ValueError(f"points and days_late must be >= 0, got {points} and {days_late}")
    if days_late > LAST_ACCEPTED_DAY:
        return 0
    penalty = min(PERCENT_PER_DAY * days_late, MAX_PENALTY_PERCENT)
    return points * (100 - penalty) // 100
''')

_GRADES_AVERAGES_REF = _src(r'''
"""Category averages with dropped lowest scores."""

from __future__ import annotations

from fractions import Fraction


def category_percent(scores: list[tuple[int, int]], drop_lowest: int = 0) -> int:
    """Average of `(points, max_points)` pairs in tenths of a percent, rounded half up.

    The `drop_lowest` scores with the lowest ratio are left out (earlier ones first), but one score always stays.
    """
    if not scores or drop_lowest < 0:
        raise ValueError("scores must not be empty and drop_lowest must be >= 0")
    if any(points < 0 or maximum < 1 for points, maximum in scores):
        raise ValueError("points must be >= 0 and max_points at least 1")
    ranked = sorted(scores, key=lambda score: Fraction(score[0], score[1]))
    kept = ranked[min(drop_lowest, len(scores) - 1):]
    earned = sum(points for points, _ in kept)
    possible = sum(maximum for _, maximum in kept)
    return (2000 * earned + possible) // (2 * possible)
''')

_GRADES_LETTERS_REF = _src(r'''
"""Letter grades."""

from __future__ import annotations

BANDS = ((800, "B"), (700, "C"), (600, "D"))


def letter_grade(tenths: int) -> str:
    """Letter for a percentage given in tenths of a percent, such as 'B+' for 875."""
    if tenths < 0:
        raise ValueError(f"tenths must be >= 0, got {tenths}")
    if tenths >= 900:
        return "A" if tenths >= 930 else "A-"
    for start, letter in BANDS:
        if tenths >= start:
            offset = tenths - start
            sign = "-" if offset < 30 else "+" if offset >= 70 else ""
            return letter + sign
    return "F"
''')

_GRADES_REPORT_REF = _src(r'''
"""Report cards."""

from __future__ import annotations

from averages import category_percent
from late_policy import counted_points
from letters import letter_grade
from models import Result


def build_report_card(
    student: str,
    results: list[Result],
    weights: dict[str, int],
    drop_lowest: dict[str, int] | None = None,
) -> dict:
    """Report card for one student from the late, average and letter rules; percentages are in tenths."""
    if any(weight < 1 for weight in weights.values()):
        raise ValueError("weights must be at least 1")
    scores: dict[str, list[tuple[int, int]]] = {category: [] for category in weights}
    for result in results:
        if result.category not in scores:
            raise ValueError(f"category {result.category!r} has no weight")
        scores[result.category].append((counted_points(result.points, result.days_late), result.max_points))
    drops = drop_lowest or {}
    categories = []
    weighted = total_weight = 0
    for category, weight in weights.items():
        if not scores[category]:
            continue
        percent = category_percent(scores[category], drops.get(category, 0))
        categories.append({"category": category, "percent": percent, "letter": letter_grade(percent)})
        weighted += weight * percent
        total_weight += weight
    if not categories:
        return {"student": student, "categories": [], "overall": None, "letter": None,
                "summary": f"{student}: no results yet"}
    overall = (2 * weighted + total_weight) // (2 * total_weight)
    letter = letter_grade(overall)
    return {
        "student": student,
        "categories": categories,
        "overall": overall,
        "letter": letter,
        "summary": f"{student}: {overall // 10}.{overall % 10}% ({letter})",
    }
''')

_GRADES_HIDDEN_LATE = _src(r'''
"""Acceptance tests for the late-work rule."""

from __future__ import annotations

import pytest

from late_policy import counted_points


def test_work_on_time_keeps_all_points() -> None:
    assert counted_points(45, 0) == 45
    assert counted_points(0, 0) == 0


def test_every_day_costs_ten_percent() -> None:
    assert [counted_points(100, days) for days in (1, 2, 3, 4, 5)] == [90, 80, 70, 60, 50]


def test_counted_points_are_rounded_down() -> None:
    assert counted_points(45, 1) == 40
    assert counted_points(45, 3) == 31
    assert counted_points(9, 1) == 8


def test_penalty_stops_at_half() -> None:
    assert counted_points(100, 6) == 50
    assert counted_points(100, 7) == 50
    assert counted_points(45, 7) == 22


def test_more_than_a_week_late_counts_nothing() -> None:
    assert counted_points(100, 8) == 0
    assert counted_points(100, 30) == 0


def test_negative_late_input_rejected() -> None:
    with pytest.raises(ValueError):
        counted_points(-1, 0)
    with pytest.raises(ValueError):
        counted_points(10, -1)
''')

_GRADES_HIDDEN_AVERAGES = _src(r'''
"""Acceptance tests for category averages."""

from __future__ import annotations

import pytest

from averages import category_percent


def test_average_divides_summed_points_by_summed_maximums() -> None:
    assert category_percent([(7, 10), (18, 20)]) == 833
    assert category_percent([(35, 40)]) == 875
    assert category_percent([(0, 10)]) == 0


def test_average_is_rounded_half_up() -> None:
    assert category_percent([(1, 16)]) == 63
    assert category_percent([(3, 16)]) == 188
    assert category_percent([(2, 3)]) == 667


def test_lowest_ratios_are_dropped_first() -> None:
    assert category_percent([(7, 10), (18, 20)], drop_lowest=1) == 900
    assert category_percent([(9, 10), (30, 100), (2, 5), (8, 10)], drop_lowest=2) == 850


def test_earlier_of_equal_ratios_is_dropped() -> None:
    assert category_percent([(5, 10), (10, 20), (30, 30)], drop_lowest=1) == 800
    assert category_percent([(10, 20), (5, 10), (30, 30)], drop_lowest=1) == 875


def test_one_score_is_always_kept() -> None:
    assert category_percent([(5, 10), (9, 10)], drop_lowest=2) == 900
    assert category_percent([(5, 10), (9, 10)], drop_lowest=10) == 900
    assert category_percent([(5, 10)], drop_lowest=1) == 500


def test_bonus_points_can_exceed_the_maximum() -> None:
    assert category_percent([(12, 10)]) == 1200


def test_scores_list_is_not_changed() -> None:
    scores = [(9, 10), (2, 10), (5, 10)]
    assert category_percent(scores, drop_lowest=1) == 700
    assert scores == [(9, 10), (2, 10), (5, 10)]


def test_invalid_average_input_rejected() -> None:
    for scores, drop in (([], 0), ([(1, 0)], 0), ([(-1, 10)], 0), ([(1, 10)], -1)):
        with pytest.raises(ValueError):
            category_percent(scores, drop_lowest=drop)
''')

_GRADES_HIDDEN_LETTERS = _src(r'''
"""Acceptance tests for letter grades."""

from __future__ import annotations

import pytest

from letters import letter_grade


def test_plain_letters() -> None:
    assert [letter_grade(tenths) for tenths in (950, 850, 750, 650, 300)] == ["A", "B", "C", "D", "F"]


def test_signs_at_the_band_edges() -> None:
    assert [letter_grade(tenths) for tenths in (800, 829, 830, 869, 870, 899)] == ["B-", "B-", "B", "B", "B+", "B+"]
    assert [letter_grade(tenths) for tenths in (700, 799, 600, 629, 670)] == ["C-", "C+", "D-", "D-", "D+"]


def test_top_band_has_no_plus() -> None:
    assert [letter_grade(tenths) for tenths in (900, 929, 930, 999, 1000, 1200)] == ["A-", "A-", "A", "A", "A", "A"]


def test_failing_grade_has_no_sign() -> None:
    assert [letter_grade(tenths) for tenths in (0, 510, 599)] == ["F", "F", "F"]


def test_negative_percentage_rejected() -> None:
    with pytest.raises(ValueError):
        letter_grade(-1)
''')

_GRADES_HIDDEN_REPORT = _src(r'''
"""Acceptance tests for report cards."""

from __future__ import annotations

import pytest

from models import Result
from report_card import build_report_card


def test_weighted_report_card() -> None:
    results = [
        Result("Essay", "homework", 18, 20),
        Result("Midterm", "exams", 60, 80),
        Result("Worksheet", "homework", 7, 10),
    ]
    assert build_report_card("Ada", results, {"exams": 60, "homework": 40}) == {
        "student": "Ada",
        "categories": [
            {"category": "exams", "percent": 750, "letter": "C"},
            {"category": "homework", "percent": 833, "letter": "B"},
        ],
        "overall": 783,
        "letter": "C+",
        "summary": "Ada: 78.3% (C+)",
    }


def test_category_without_results_is_left_out() -> None:
    weights = {"exams": 50, "projects": 30, "homework": 20}
    results = [Result("Essay", "homework", 6, 10), Result("Midterm", "exams", 95, 100)]
    card = build_report_card("Ben", results, weights)
    assert [entry["category"] for entry in card["categories"]] == ["exams", "homework"]
    assert card["overall"] == 850
    assert card["summary"] == "Ben: 85.0% (B)"


def test_late_work_counts_less() -> None:
    results = [Result("Essay", "homework", 45, 50, days_late=3), Result("Worksheet", "homework", 50, 50, days_late=8)]
    card = build_report_card("Ada", results, {"homework": 1})
    assert card["overall"] == 310
    assert card["letter"] == "F"


def test_lowest_results_are_dropped_after_the_late_rule() -> None:
    results = [
        Result("Quiz 1", "quizzes", 6, 10),
        Result("Quiz 2", "quizzes", 10, 10, days_late=5),
        Result("Quiz 3", "quizzes", 9, 10),
    ]
    card = build_report_card("Ada", results, {"quizzes": 1}, drop_lowest={"quizzes": 1})
    assert card["overall"] == 750


def test_dropping_applies_only_to_the_listed_category() -> None:
    results = [
        Result("Quiz 1", "quizzes", 2, 10),
        Result("Quiz 2", "quizzes", 8, 10),
        Result("Exam 1", "exams", 40, 100),
        Result("Exam 2", "exams", 80, 100),
    ]
    card = build_report_card("Ada", results, {"quizzes": 1, "exams": 1}, drop_lowest={"quizzes": 1})
    assert [entry["percent"] for entry in card["categories"]] == [800, 600]
    assert card["overall"] == 700


def test_overall_is_rounded_half_up() -> None:
    results = [Result("Exam", "exams", 800, 1000), Result("Essay", "homework", 801, 1000)]
    card = build_report_card("Ada", results, {"exams": 1, "homework": 1})
    assert card["overall"] == 801
    assert card["summary"] == "Ada: 80.1% (B-)"


def test_report_without_results() -> None:
    assert build_report_card("Ada", [], {"exams": 1}) == {
        "student": "Ada",
        "categories": [],
        "overall": None,
        "letter": None,
        "summary": "Ada: no results yet",
    }


def test_unknown_category_and_bad_weight_rejected() -> None:
    with pytest.raises(ValueError):
        build_report_card("Ada", [Result("Song", "music", 5, 10)], {"exams": 1})
    with pytest.raises(ValueError):
        build_report_card("Ada", [Result("Exam", "exams", 5, 10)], {"exams": 0})


def test_errors_from_the_rules_propagate() -> None:
    with pytest.raises(ValueError):
        build_report_card("Ada", [Result("Exam", "exams", 5, 10, days_late=-1)], {"exams": 1})
    with pytest.raises(ValueError):
        build_report_card("Ada", [Result("Exam", "exams", 5, 0)], {"exams": 1})
    with pytest.raises(ValueError):
        build_report_card("Ada", [Result("Exam", "exams", 5, 10)], {"exams": 1}, drop_lowest={"exams": -1})
''')


def _ho4_a() -> TaskFixture:
    return TaskFixture(
        id="HO4-A",
        split=SPLIT_HELDOUT,
        category=CATEGORY_DECOMPOSABLE,
        title="Fair report cards with weights, late rule and letter grades",
        request=_GRADES_REQUEST,
        files={
            "models.py": _GRADES_MODELS,
            "late_policy.py": _GRADES_LATE_STUB,
            "averages.py": _GRADES_AVERAGES_STUB,
            "letters.py": _GRADES_LETTERS_STUB,
            "report_card.py": _GRADES_REPORT_BASE,
            "test_report_smoke.py": _GRADES_PUBLIC_TEST,
        },
        public_test_paths=("test_report_smoke.py",),
        protected_paths=("models.py",),
        hidden_tests={
            "test_hidden_late_policy.py": _GRADES_HIDDEN_LATE,
            "test_hidden_averages.py": _GRADES_HIDDEN_AVERAGES,
            "test_hidden_letters.py": _GRADES_HIDDEN_LETTERS,
            "test_hidden_report_card.py": _GRADES_HIDDEN_REPORT,
        },
        reference_files={
            "late_policy.py": _GRADES_LATE_REF,
            "averages.py": _GRADES_AVERAGES_REF,
            "letters.py": _GRADES_LETTERS_REF,
            "report_card.py": _GRADES_REPORT_REF,
        },
        component_files=("late_policy.py", "averages.py", "letters.py"),
        integration_files=("report_card.py",),
        notes=(
            "Decomposable. late_policy, averages and letters are independent pure functions over ints and pairs (no "
            "repo imports); report_card.py is the only module that imports them, together with the protected "
            "models.Result. Baseline: component stubs raise NotImplementedError and build_report_card divides all "
            "points by all maximums. Hidden tests pin half-up rounding (round() is half-even), the drop order for "
            "equal ratios, late rule before dropping, and the renormalized weights."
        ),
    )


# ----------------------------------------------------------------------------------------------------------------
# HO4-B: printed song sheets (decomposable)
# ----------------------------------------------------------------------------------------------------------------

_SONGS_EXAMPLE_INPUT = """\
title: River Road
order: V1 C*2
# V1
[G]Down by the [D]river
# C
Oh [Em]roll on
"""

_SONGS_EXAMPLE_OUTPUT = """\
River Road (+2)

V1
A           E
Down by the river

C
   F#m
Oh roll on

C (repeat)

Chords: A, E, F#m
"""

_SONGS_REQUEST = "\n\n".join((
    _paragraphs(
        """
        Our songbook prints song files exactly as they were typed, with the chords in brackets between the words and
        always in the original key, so the band rewrites every sheet by hand. Please make `songbook.print_song`
        produce a real song sheet: chords above the words, another key when asked, the sections in the order they
        are played and a list of the chords at the end. For this song file:
        """,
    ),
    f"```\n{_SONGS_EXAMPLE_INPUT}```",
    "`print_song(text, semitones=2)` must return this sheet:",
    f"```\n{_SONGS_EXAMPLE_OUTPUT}```",
    _paragraphs(
        """
        `song_parser.parse_song(text) -> dict` reads the file and returns the keys `title`, `order` and `sections`.
        Blank lines and spaces at both ends of a line are ignored. A line starting with `title:` or `order:` sets
        that value to the rest of the line without surrounding spaces; without such a line the title is "Untitled"
        and the order is "". A line starting with `#` opens a section named by the rest of the line, again without
        surrounding spaces (`# V1` opens `V1`), and every other line is a song line of the section opened last.
        `sections` maps each section name, in file order, to the list of its song lines. A song line is a list of
        `(chord, words)` tuples: each `[chord]` starts a new piece that holds the chord without its brackets and the
        words up to the next chord (possibly ""), with all spaces inside the line kept, and words before the first
        chord form a piece with the chord "". So `Oh [Em]roll on` becomes `[("", "Oh "), ("Em", "roll on")]`, and a
        line that begins with a chord has no piece in front of it. A song line before the first section, a section
        name that is used twice and a `[` that is not closed by a `]` before the next `[` or the end of the line
        raise `ValueError`.
        """,
        """
        `play_order.expand_order(order, names) -> list[str]` turns the order text into the list of section names to
        play. The order is a list of names separated by spaces, and `C*2` means that `C` is played twice in a row:
        `expand_order("V1 C*2", ["V1", "C"])` is `["V1", "C", "C"]`. An empty or all-space order plays every section
        in `names` once, in that order. Names are case-sensitive; a name that is not in `names`, and a count after
        the `*` that is missing or is not a whole number of at least 1, raise `ValueError`.
        """,
        """
        `chords.transpose_chord(chord, semitones) -> str` moves one chord up, or down for a negative number, by any
        number of semitones. A chord is a root note (a capital letter A to G, optionally followed by `#` or `b`), an
        optional quality such as `m7` or `sus4` that is kept unchanged, and optionally a slash with a bass note
        written like a root, which is moved as well: `D/F#` up 2 is `E/G#`. Moved notes are always written with
        sharps (C, C#, D, D#, E, F, F#, G, G#, A, A#, B and then C again), so `Bbm` up 1 is `Bm` and `Eb` up 3 is
        `F#`. With 0 semitones the chord is returned exactly as written. Anything that does not start with a root
        note, or has a slash without a valid note after it, raises `ValueError`, also for 0 semitones.
        """,
        """
        `layout.render_line(pieces) -> list[str]` prints one song line, given as `(chord, words)` pieces, as a chord
        line with the words below it. The pieces are placed side by side, and each chord starts in the same column as
        its own words. A piece is as wide as its words, but a piece with a chord is at least one column wider than
        the chord, with spaces filling up short words, so that two chords never touch:
        `[("C", "A"), ("Am7", "maz"), ("F", "ing")]` gives `["C Am7 F", "A maz ing"]`. Spaces at the end of both
        lines are removed, and a line that is then empty is left out of the list.
        """,
        """
        `songbook.print_song(text, semitones=0) -> str` puts it together. The sheet consists of blocks separated by
        one empty line, without a newline at the end. The first block is the title, followed by the shift in
        brackets with its sign when it is not 0, like `River Road (+2)` or `River Road (-3)`. Then comes one block
        for every section in playing order: the section name and below it the rendered song lines with every chord
        transposed; when a section was already printed earlier in the sheet, the block is only its name and
        ` (repeat)`. The last block is `Chords: ` and the different chords of the played sections, after
        transposing, in the order they first appear, separated by a comma and a space, or `Chords: none` for a song
        without chords. Sections that are never played are not printed. Errors from reading the file, the order and
        the chords propagate.
        """,
    ),
))

_SONGS_PARSER_STUB = _src(r'''
"""Reads song files."""

from __future__ import annotations


def parse_song(text: str) -> dict:
    """Title, playing order and sections of a song file."""
    raise NotImplementedError
''')

_SONGS_ORDER_STUB = _src(r'''
"""Playing order of the sections of a song."""

from __future__ import annotations


def expand_order(order: str, names: list[str]) -> list[str]:
    """Section names in the order they are played, such as ['V1', 'C', 'C'] for 'V1 C*2'."""
    raise NotImplementedError
''')

_SONGS_CHORDS_STUB = _src(r'''
"""Chord names."""

from __future__ import annotations


def transpose_chord(chord: str, semitones: int) -> str:
    """The chord moved by `semitones`, such as 'E/G#' for 'D/F#' and 2."""
    raise NotImplementedError
''')

_SONGS_LAYOUT_STUB = _src(r'''
"""Printed layout of song lines."""

from __future__ import annotations


def render_line(pieces: list[tuple[str, str]]) -> list[str]:
    """Chord line and word line for the `(chord, words)` pieces of one song line."""
    raise NotImplementedError
''')

_SONGS_BOOK_BASE = _src(r'''
"""Printed song sheets."""

from __future__ import annotations


def print_song(text: str, semitones: int = 0) -> str:
    """Song sheet for a song file. For now: the file as it was typed, always in the original key."""
    return text.strip()
''')

_SONGS_PUBLIC_TEST = _src(r'''
"""Smoke checks for printed song sheets."""

from __future__ import annotations

from chords import transpose_chord
from layout import render_line
from play_order import expand_order
from song_parser import parse_song
from songbook import print_song


def test_song_file_is_split_into_pieces() -> None:
    song = parse_song("title: Hey\n# V1\nOh [Em]roll on\n")
    assert song == {"title": "Hey", "order": "", "sections": {"V1": [[("", "Oh "), ("Em", "roll on")]]}}


def test_order_with_a_repeat() -> None:
    assert expand_order("V1 C*2", ["V1", "C"]) == ["V1", "C", "C"]


def test_chord_moves_with_its_bass_note() -> None:
    assert transpose_chord("D/F#", 2) == "E/G#"


def test_chords_stand_above_their_words() -> None:
    assert render_line([("C", "A"), ("Am7", "maz"), ("F", "ing")]) == ["C Am7 F", "A maz ing"]


def test_small_song_sheet() -> None:
    text = "title: Hey\n# V1\n[C]Hey [G]you\n"
    assert print_song(text) == "Hey\n\nV1\nC   G\nHey you\n\nChords: C, G"
''')

_SONGS_PARSER_REF = _src(r'''
"""Reads song files."""

from __future__ import annotations


def _split_line(line: str) -> list[tuple[str, str]]:
    """`(chord, words)` pieces of one song line."""
    before, *rest = line.split("[")
    pieces = [("", before)] if before else []
    for part in rest:
        chord, bracket, words = part.partition("]")
        if not bracket:
            raise ValueError(f"missing ] in {line!r}")
        pieces.append((chord, words))
    return pieces


def parse_song(text: str) -> dict:
    """Title, playing order and sections of a song file."""
    header = {"title": "Untitled", "order": ""}
    sections: dict[str, list[list[tuple[str, str]]]] = {}
    current: list[list[tuple[str, str]]] | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        key, colon, value = line.partition(":")
        if colon and key in header:
            header[key] = value.strip()
        elif line.startswith("#"):
            name = line[1:].strip()
            if name in sections:
                raise ValueError(f"section {name!r} is used twice")
            current = sections[name] = []
        elif current is None:
            raise ValueError(f"song line before the first section: {line!r}")
        else:
            current.append(_split_line(line))
    return {**header, "sections": sections}
''')

_SONGS_ORDER_REF = _src(r'''
"""Playing order of the sections of a song."""

from __future__ import annotations


def expand_order(order: str, names: list[str]) -> list[str]:
    """Section names in the order they are played, such as ['V1', 'C', 'C'] for 'V1 C*2'."""
    if not order.strip():
        return list(names)
    played: list[str] = []
    for entry in order.split():
        name, star, count_text = entry.partition("*")
        if name not in names:
            raise ValueError(f"unknown section {name!r}")
        count = int(count_text) if star else 1  # int() raises ValueError for anything but a whole number
        if count < 1:
            raise ValueError(f"count must be at least 1 in {entry!r}")
        played += [name] * count
    return played
''')

_SONGS_CHORDS_REF = _src(r'''
"""Chord names."""

from __future__ import annotations

import re

SCALE = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
_CHORD = re.compile(r"([A-G][#b]?)([^/]*)(?:/([A-G][#b]?))?")


def _move(note: str, semitones: int) -> str:
    accidental = {"#": 1, "b": -1}.get(note[1:], 0)
    return SCALE[(SCALE.index(note[0]) + accidental + semitones) % len(SCALE)]


def transpose_chord(chord: str, semitones: int) -> str:
    """The chord moved by `semitones`, such as 'E/G#' for 'D/F#' and 2; moved notes are written with sharps."""
    match = _CHORD.fullmatch(chord)
    if match is None:
        raise ValueError(f"not a chord: {chord!r}")
    if semitones == 0:
        return chord
    root, quality, bass = match.groups()
    moved = _move(root, semitones) + quality
    return f"{moved}/{_move(bass, semitones)}" if bass else moved
''')

_SONGS_LAYOUT_REF = _src(r'''
"""Printed layout of song lines."""

from __future__ import annotations


def render_line(pieces: list[tuple[str, str]]) -> list[str]:
    """Chord line and word line for the `(chord, words)` pieces of one song line; empty lines are left out."""
    chord_line = word_line = ""
    for chord, words in pieces:
        width = max(len(words), len(chord) + 1) if chord else len(words)
        chord_line += chord.ljust(width)
        word_line += words.ljust(width)
    return [line for line in (chord_line.rstrip(), word_line.rstrip()) if line]
''')

_SONGS_BOOK_REF = _src(r'''
"""Printed song sheets."""

from __future__ import annotations

from chords import transpose_chord
from layout import render_line
from play_order import expand_order
from song_parser import parse_song


def print_song(text: str, semitones: int = 0) -> str:
    """Song sheet for a song file: title, played sections with chords above the words, and the chord list."""
    song = parse_song(text)
    sections = song["sections"]
    blocks = [f"{song['title']} ({semitones:+d})" if semitones else song["title"]]
    used: dict[str, None] = {}  # insertion-ordered set of the printed chords
    printed: set[str] = set()
    for name in expand_order(song["order"], list(sections)):
        if name in printed:
            blocks.append(f"{name} (repeat)")
            continue
        printed.add(name)
        lines = [name]
        for pieces in sections[name]:
            moved = [(transpose_chord(chord, semitones) if chord else "", words) for chord, words in pieces]
            used.update((chord, None) for chord, _ in moved if chord)
            lines += render_line(moved)
        blocks.append("\n".join(lines))
    blocks.append("Chords: " + (", ".join(used) or "none"))
    return "\n\n".join(blocks)
''')

_SONGS_HIDDEN_PARSER = _src(r'''
"""Acceptance tests for reading song files."""

from __future__ import annotations

import pytest

from song_parser import parse_song


def test_title_order_and_sections() -> None:
    song = parse_song("title: River Road\norder: V1 C V1\n# V1\n[G]Down\n[D]Up\n# C\nRoll\n")
    assert song["title"] == "River Road"
    assert song["order"] == "V1 C V1"
    assert list(song["sections"].items()) == [
        ("V1", [[("G", "Down")], [("D", "Up")]]),
        ("C", [[("", "Roll")]]),
    ]


def test_title_and_order_are_optional() -> None:
    assert parse_song("# V1\nLa la\n") == {
        "title": "Untitled",
        "order": "",
        "sections": {"V1": [[("", "La la")]]},
    }


def test_spaces_inside_a_line_are_kept() -> None:
    song = parse_song("# V1\n[G]Down by the [D]river  bend [Em]\n")
    assert song["sections"]["V1"] == [[("G", "Down by the "), ("D", "river  bend "), ("Em", "")]]


def test_words_before_the_first_chord() -> None:
    song = parse_song("# V1\nAnd [C]then [G]home\n")
    assert song["sections"]["V1"] == [[("", "And "), ("C", "then "), ("G", "home")]]


def test_blank_lines_and_outer_spaces_are_ignored() -> None:
    song = parse_song("\n  title:   Quiet Night  \n\n  #  V1 \n   [Am]Sleep  \n\n   now\n")
    assert song == {
        "title": "Quiet Night",
        "order": "",
        "sections": {"V1": [[("Am", "Sleep")], [("", "now")]]},
    }


def test_song_line_needs_a_section() -> None:
    with pytest.raises(ValueError):
        parse_song("title: Lost\n[G]Down\n# V1\nUp\n")


def test_repeated_section_name_and_open_bracket_rejected() -> None:
    with pytest.raises(ValueError):
        parse_song("# V1\nDown\n# V1\nUp\n")
    with pytest.raises(ValueError):
        parse_song("# V1\n[G]Down by the [D river\n")
''')

_SONGS_HIDDEN_ORDER = _src(r'''
"""Acceptance tests for the playing order."""

from __future__ import annotations

import pytest

from play_order import expand_order


def test_names_are_played_as_written() -> None:
    assert expand_order("V1 C V2 C", ["V1", "V2", "C"]) == ["V1", "C", "V2", "C"]


def test_counts_repeat_a_section_in_a_row() -> None:
    assert expand_order("C*3 V1*1", ["V1", "C"]) == ["C", "C", "C", "V1"]


def test_blank_order_plays_everything_once() -> None:
    assert expand_order("", ["V1", "C", "V2"]) == ["V1", "C", "V2"]
    assert expand_order("   ", ["V1", "C"]) == ["V1", "C"]


def test_unknown_section_names_rejected() -> None:
    for order in ("V1 V3", "v1", "V3*2"):
        with pytest.raises(ValueError):
            expand_order(order, ["V1", "V2"])


def test_bad_counts_rejected() -> None:
    for order in ("C*0", "C*-1", "C*two", "C*"):
        with pytest.raises(ValueError):
            expand_order(order, ["C"])
''')

_SONGS_HIDDEN_CHORDS = _src(r'''
"""Acceptance tests for moving chords."""

from __future__ import annotations

import pytest

from chords import transpose_chord


def test_moving_up_wraps_after_b() -> None:
    assert [transpose_chord(chord, 1) for chord in ("C", "E", "B", "G#")] == ["C#", "F", "C", "A"]
    assert transpose_chord("G", 5) == "C"


def test_moving_down_and_by_more_than_an_octave() -> None:
    assert transpose_chord("C", -1) == "B"
    assert transpose_chord("D", -14) == "C"
    assert transpose_chord("A", 14) == "B"


def test_quality_is_kept() -> None:
    assert transpose_chord("Em7", 2) == "F#m7"
    assert transpose_chord("Dsus4", 5) == "Gsus4"
    assert transpose_chord("Cmaj7", -3) == "Amaj7"


def test_flats_are_read_and_written_as_sharps() -> None:
    assert transpose_chord("Bb", 1) == "B"
    assert transpose_chord("Ab", 2) == "A#"
    assert transpose_chord("Bbm", 3) == "C#m"
    assert transpose_chord("Eb", 3) == "F#"


def test_bass_note_moves_too() -> None:
    assert transpose_chord("D/F#", 2) == "E/G#"
    assert transpose_chord("C/Bb", -2) == "A#/G#"
    assert transpose_chord("Am7/G", 3) == "Cm7/A#"


def test_zero_semitones_keep_the_spelling() -> None:
    assert transpose_chord("Bb", 0) == "Bb"
    assert transpose_chord("Ebm7/Db", 0) == "Ebm7/Db"


def test_invalid_chords_rejected() -> None:
    for bad in ("H7", "", "am", "D/x", "D/"):
        for semitones in (0, 2):
            with pytest.raises(ValueError):
                transpose_chord(bad, semitones)
''')

_SONGS_HIDDEN_LAYOUT = _src(r'''
"""Acceptance tests for the printed layout of song lines."""

from __future__ import annotations

from layout import render_line


def test_chords_start_above_their_words() -> None:
    pieces = [("G", "Down by the "), ("D", "river")]
    assert render_line(pieces) == ["G" + " " * 11 + "D", "Down by the river"]


def test_words_before_the_first_chord_shift_it() -> None:
    assert render_line([("", "Oh "), ("Em", "roll on")]) == ["   Em", "Oh roll on"]


def test_short_words_are_filled_up() -> None:
    assert render_line([("C", "A"), ("Am7", "maz"), ("F", "ing")]) == ["C Am7 F", "A maz ing"]
    assert render_line([("Gsus4", ""), ("G", "Go")]) == ["Gsus4 G", "      Go"]


def test_line_without_chords() -> None:
    assert render_line([("", "Just words")]) == ["Just words"]


def test_line_without_words() -> None:
    assert render_line([("G", " "), ("D", " "), ("Em", "")]) == ["G D Em"]


def test_trailing_spaces_are_removed() -> None:
    assert render_line([("G", "Hold on "), ("D7", "")]) == ["G       D7", "Hold on"]
''')

_SONGS_HIDDEN_BOOK = _src(r'''
"""Acceptance tests for printed song sheets."""

from __future__ import annotations

import pytest

from songbook import print_song

SONG = """title: Harbour Lights
order: V1 C V2 C

# V1
[C]Lights on the [F]harbour
Far [G]away
# V2
[Am]Boats in the [F]night
# C
[C]Shine [G/B]on
# X
[E7]Never played
"""


def test_sheet_in_the_original_key() -> None:
    assert print_song(SONG) == "\n".join([
        "Harbour Lights",
        "",
        "V1",
        "C             F",
        "Lights on the harbour",
        "    G",
        "Far away",
        "",
        "C",
        "C     G/B",
        "Shine on",
        "",
        "V2",
        "Am           F",
        "Boats in the night",
        "",
        "C (repeat)",
        "",
        "Chords: C, F, G, G/B, Am",
    ])


def test_transposed_sheet() -> None:
    lines = print_song(SONG, semitones=-3).split("\n")
    assert lines[0] == "Harbour Lights (-3)"
    assert lines[3] == "A             D"
    assert lines[9] == "A     E/G#"
    assert lines[-1] == "Chords: A, D, E, E/G#, F#m"


def test_longer_chords_after_transposing_do_not_touch() -> None:
    sheet = print_song("title: Up\n# V1\n[C]a[F]b[G]c\n", semitones=1)
    assert sheet == "Up (+1)\n\nV1\nC# F# G#\na  b  c\n\nChords: C#, F#, G#"


def test_song_without_order_or_chords() -> None:
    assert print_song("# V1\nLa la\n# V2\nLo lo\n") == "Untitled\n\nV1\nLa la\n\nV2\nLo lo\n\nChords: none"


def test_errors_from_the_song_file_propagate() -> None:
    for text in ("La la\n", "order: V2\n# V1\nLa\n", "# V1\n[H]La\n"):
        with pytest.raises(ValueError):
            print_song(text)
''')


def _ho4_b() -> TaskFixture:
    return TaskFixture(
        id="HO4-B",
        split=SPLIT_HELDOUT,
        category=CATEGORY_DECOMPOSABLE,
        title="Printed song sheets with chords above the words",
        request=_SONGS_REQUEST,
        files={
            "song_parser.py": _SONGS_PARSER_STUB,
            "play_order.py": _SONGS_ORDER_STUB,
            "chords.py": _SONGS_CHORDS_STUB,
            "layout.py": _SONGS_LAYOUT_STUB,
            "songbook.py": _SONGS_BOOK_BASE,
            "test_songbook_smoke.py": _SONGS_PUBLIC_TEST,
        },
        public_test_paths=("test_songbook_smoke.py",),
        hidden_tests={
            "test_hidden_song_parser.py": _SONGS_HIDDEN_PARSER,
            "test_hidden_play_order.py": _SONGS_HIDDEN_ORDER,
            "test_hidden_chords.py": _SONGS_HIDDEN_CHORDS,
            "test_hidden_layout.py": _SONGS_HIDDEN_LAYOUT,
            "test_hidden_songbook.py": _SONGS_HIDDEN_BOOK,
        },
        reference_files={
            "song_parser.py": _SONGS_PARSER_REF,
            "play_order.py": _SONGS_ORDER_REF,
            "chords.py": _SONGS_CHORDS_REF,
            "layout.py": _SONGS_LAYOUT_REF,
            "songbook.py": _SONGS_BOOK_REF,
        },
        component_files=("song_parser.py", "play_order.py", "chords.py", "layout.py"),
        integration_files=("songbook.py",),
        notes=(
            "Decomposable, pipeline shape: parse -> expand order -> transpose -> render. The four components are "
            "independent (no repo imports) and share only the `(chord, words)` tuple format named in the request; "
            "songbook.py is the only module that imports them. Baseline: component stubs raise NotImplementedError "
            "and print_song returns the raw file. Traps: transposing must happen before layout because chord widths "
            "change, pieces without a chord must not be transposed, and chords of unplayed sections are not listed."
        ),
    )


# ----------------------------------------------------------------------------------------------------------------
# HO4-C: refunds counted as spending (debugging)
# ----------------------------------------------------------------------------------------------------------------

_REFUNDS_REQUEST = _paragraphs(
    """
    Refunds are ruining our household budget. We read the bank's export with `bank_export.parse_transactions`, look
    at what we spent with `budget.spent_by_category` and check the account with `account.closing_balance`. When the
    shoe shop paid back 59.90 (`2024-03-05;Shoe Barn;clothes;59.90`), our clothes spending went up by 59.90 instead
    of down, and the balance dropped by 59.90 although the money had arrived. Money from relatives in the category
    `gifts` goes wrong in the same way, while ordinary purchases and the salary are right. Please find the cause and
    fix it.
    """,
    """
    How it should work: the export starts with the header line `date;payee;category;amount`, followed by one
    transaction per line in the same format. The amount has a dot and two decimals; it is negative when money left
    the account and positive when money came in. `bank_export.parse_transactions(text)` returns a list of
    `Transaction(date, payee, category, amount_cents)` objects in file order, ignoring the header, blank lines and
    spaces around fields. Inside the program `amount_cents` has the same direction as in the export: `-59.90` becomes
    `-5990` and `59.90` becomes `5990`.
    """,
    """
    `budget.spent_by_category(transactions)` returns `{category: cents}` in the order of each category's first
    transaction. The number is the money that went out minus the money that came in, so it is positive for ordinary
    spending, 0 when everything was refunded and negative when more came in than went out. The category `income` is
    not spending and is left out. `budget.over_budget(transactions, limits)` returns the list of categories, in the
    same order, whose spending is higher than their limit in `limits` (`{category: cents}`); spending exactly the
    limit is fine, and categories without a limit never appear.
    """,
    """
    `account.closing_balance(opening_cents, transactions)` is the opening balance plus everything that came in minus
    everything that went out, whatever the category; a salary correction with category `income` and a negative
    amount lowers it. `account.statement(opening_cents, transactions)` returns one text per transaction, such as
    `2024-03-02 Shoe Barn -59.90, balance 940.10` or `2024-03-01 Acme Ltd +2100.00, balance 2200.00`: the date, the
    payee, the amount with `+` for money that came in or `-` for money that went out, and the balance after the
    transaction, which has a minus sign when it is below zero and no sign otherwise. Purchases and salary already
    look right in the statement and must keep doing so.
    """,
)

_REFUNDS_EXPORT_BASE = _src(r'''
"""Reads the transaction export of the bank."""

from __future__ import annotations

from dataclasses import dataclass

HEADER = "date;payee;category;amount"


@dataclass(frozen=True)
class Transaction:
    """One booking on the household account."""

    date: str
    payee: str
    category: str
    amount_cents: int


def _cents(amount: str) -> int:
    """Whole cents of an exported amount such as '-59.90'."""
    return round(abs(float(amount)) * 100)


def parse_transactions(text: str) -> list[Transaction]:
    """All transactions of an export in file order, skipping the header and blank lines."""
    transactions: list[Transaction] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped == HEADER:
            continue
        date, payee, category, amount = (field.strip() for field in stripped.split(";"))
        transactions.append(Transaction(date, payee, category, _cents(amount)))
    return transactions
''')

_REFUNDS_EXPORT_REF = _src(r'''
"""Reads the transaction export of the bank."""

from __future__ import annotations

from dataclasses import dataclass

HEADER = "date;payee;category;amount"


@dataclass(frozen=True)
class Transaction:
    """One booking on the household account; `amount_cents` is negative when money went out."""

    date: str
    payee: str
    category: str
    amount_cents: int


def _cents(amount: str) -> int:
    """Whole cents of an exported amount such as '-59.90', with its sign."""
    return round(float(amount) * 100)


def parse_transactions(text: str) -> list[Transaction]:
    """All transactions of an export in file order, skipping the header and blank lines."""
    transactions: list[Transaction] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped == HEADER:
            continue
        date, payee, category, amount = (field.strip() for field in stripped.split(";"))
        transactions.append(Transaction(date, payee, category, _cents(amount)))
    return transactions
''')

_REFUNDS_BUDGET_BASE = _src(r'''
"""Household budget: spending per category."""

from __future__ import annotations

from bank_export import Transaction

INCOME = "income"


def spent_by_category(transactions: list[Transaction]) -> dict[str, int]:
    """Cents spent per category, in the order of each category's first transaction; income is left out."""
    spent: dict[str, int] = {}
    for transaction in transactions:
        if transaction.category == INCOME:
            continue
        spent[transaction.category] = spent.get(transaction.category, 0) + transaction.amount_cents
    return spent


def over_budget(transactions: list[Transaction], limits: dict[str, int]) -> list[str]:
    """Categories whose spending is higher than their limit."""
    spent = spent_by_category(transactions)
    return [category for category, cents in spent.items() if category in limits and cents > limits[category]]
''')

_REFUNDS_BUDGET_REF = _src(r'''
"""Household budget: spending per category."""

from __future__ import annotations

from bank_export import Transaction

INCOME = "income"


def spent_by_category(transactions: list[Transaction]) -> dict[str, int]:
    """Cents spent minus refunds per category, in the order of the first transactions; income is left out."""
    spent: dict[str, int] = {}
    for transaction in transactions:
        if transaction.category == INCOME:
            continue
        spent[transaction.category] = spent.get(transaction.category, 0) - transaction.amount_cents
    return spent


def over_budget(transactions: list[Transaction], limits: dict[str, int]) -> list[str]:
    """Categories whose spending is higher than their limit."""
    spent = spent_by_category(transactions)
    return [category for category, cents in spent.items() if category in limits and cents > limits[category]]
''')

_REFUNDS_ACCOUNT_BASE = _src(r'''
"""Balance and statement of the household account."""

from __future__ import annotations

from bank_export import Transaction


def _change(transaction: Transaction) -> int:
    """Cents by which a transaction changes the balance: income comes in, everything else goes out."""
    if transaction.category == "income":
        return transaction.amount_cents
    return -transaction.amount_cents


def _money(cents: int) -> str:
    """Amount such as '940.10' or '-5.00'."""
    sign = "-" if cents < 0 else ""
    return f"{sign}{abs(cents) // 100}.{abs(cents) % 100:02d}"


def closing_balance(opening_cents: int, transactions: list[Transaction]) -> int:
    """Balance in cents after all transactions."""
    return opening_cents + sum(_change(transaction) for transaction in transactions)


def statement(opening_cents: int, transactions: list[Transaction]) -> list[str]:
    """One line per transaction with its amount and the balance after it."""
    lines: list[str] = []
    balance = opening_cents
    for transaction in transactions:
        change = _change(transaction)
        balance += change
        plus = "+" if change > 0 else ""
        lines.append(f"{transaction.date} {transaction.payee} {plus}{_money(change)}, balance {_money(balance)}")
    return lines
''')

_REFUNDS_ACCOUNT_REF = _src(r'''
"""Balance and statement of the household account."""

from __future__ import annotations

from bank_export import Transaction


def _money(cents: int) -> str:
    """Amount such as '940.10' or '-5.00'."""
    sign = "-" if cents < 0 else ""
    return f"{sign}{abs(cents) // 100}.{abs(cents) % 100:02d}"


def closing_balance(opening_cents: int, transactions: list[Transaction]) -> int:
    """Balance in cents after all transactions."""
    return opening_cents + sum(transaction.amount_cents for transaction in transactions)


def statement(opening_cents: int, transactions: list[Transaction]) -> list[str]:
    """One line per transaction with its amount and the balance after it."""
    lines: list[str] = []
    balance = opening_cents
    for transaction in transactions:
        change = transaction.amount_cents
        balance += change
        plus = "+" if change > 0 else ""
        lines.append(f"{transaction.date} {transaction.payee} {plus}{_money(change)}, balance {_money(balance)}")
    return lines
''')

_REFUNDS_PUBLIC_TEST = _src(r'''
"""Checks for the household budget."""

from __future__ import annotations

from account import closing_balance, statement
from bank_export import parse_transactions
from budget import spent_by_category

HEADER = "date;payee;category;amount\n"
PURCHASES = HEADER + "2024-03-02;Shoe Barn;clothes;-59.90\n2024-03-03;Shoe Barn;clothes;-20.00\n"


def test_refund_lowers_spending() -> None:
    transactions = parse_transactions(PURCHASES + "2024-03-05;Shoe Barn;clothes;59.90\n")
    assert spent_by_category(transactions) == {"clothes": 2000}


def test_refund_raises_the_balance() -> None:
    transactions = parse_transactions(PURCHASES + "2024-03-05;Shoe Barn;clothes;59.90\n")
    assert closing_balance(100000, transactions) == 98000


def test_purchases_in_the_statement() -> None:
    assert statement(100000, parse_transactions(PURCHASES)) == [
        "2024-03-02 Shoe Barn -59.90, balance 940.10",
        "2024-03-03 Shoe Barn -20.00, balance 920.10",
    ]
''')

_REFUNDS_HIDDEN = _src(r'''
"""Acceptance and regression tests for the household budget."""

from __future__ import annotations

from account import closing_balance, statement
from bank_export import Transaction, parse_transactions
from budget import over_budget, spent_by_category

EXPORT = """date;payee;category;amount
2024-03-01;Acme Ltd;income;2100.00
2024-03-02;Shoe Barn;clothes;-59.90

 2024-03-03 ; Green Grocer ; food ; -42.35
2024-03-05;Shoe Barn;clothes;59.90
2024-03-09;Cloth & Co;clothes;-20.00
2024-03-10;Aunt May;gifts;50.00
"""


def _transactions(*entries: tuple[str, int]) -> list[Transaction]:
    return [Transaction("2024-04-01", "Shop", category, cents) for category, cents in entries]


def test_export_keeps_the_direction_of_the_money() -> None:
    amounts = [transaction.amount_cents for transaction in parse_transactions(EXPORT)]
    assert amounts == [210000, -5990, -4235, 5990, -2000, 5000]


def test_export_skips_header_blank_lines_and_spaces() -> None:
    transactions = parse_transactions(EXPORT)
    assert len(transactions) == 6
    grocer = transactions[2]
    assert (grocer.date, grocer.payee, grocer.category) == ("2024-03-03", "Green Grocer", "food")


def test_spending_for_an_export() -> None:
    spent = spent_by_category(parse_transactions(EXPORT))
    assert list(spent.items()) == [("clothes", 2000), ("food", 4235), ("gifts", -5000)]


def test_fully_refunded_category_is_zero() -> None:
    text = "date;payee;category;amount\n2024-03-02;Toy Box;toys;-15.00\n2024-03-04;Toy Box;toys;15.00\n"
    assert spent_by_category(parse_transactions(text)) == {"toys": 0}


def test_spending_for_transactions_in_cents() -> None:
    transactions = _transactions(
        ("food", -1250), ("income", 90000), ("toys", -500), ("food", 250), ("income", -1000)
    )
    assert list(spent_by_category(transactions).items()) == [("food", 1000), ("toys", 500)]


def test_ordinary_month_without_refunds() -> None:
    text = "date;payee;category;amount\n2024-03-01;Acme Ltd;income;300.00\n2024-03-02;Green Grocer;food;-12.05\n"
    transactions = parse_transactions(text)
    assert spent_by_category(transactions) == {"food": 1205}
    assert closing_balance(500, transactions) == 29295


def test_refunds_count_for_the_limits() -> None:
    limits = {"clothes": 5000, "food": 4000, "gifts": 0}
    assert over_budget(parse_transactions(EXPORT), limits) == ["food"]


def test_limits_are_inclusive_and_optional() -> None:
    transactions = _transactions(("toys", -501), ("food", -1000), ("clothes", -9900), ("books", -300))
    assert over_budget(transactions, {"books": 299, "food": 1000, "toys": 500}) == ["toys", "books"]


def test_closing_balance_for_an_export() -> None:
    assert closing_balance(10000, parse_transactions(EXPORT)) == 218765


def test_salary_correction_lowers_the_balance() -> None:
    text = "date;payee;category;amount\n2024-03-01;Acme Ltd;income;2100.00\n2024-03-08;Acme Ltd;income;-150.00\n"
    assert closing_balance(0, parse_transactions(text)) == 195000


def test_closing_balance_for_transactions_in_cents() -> None:
    assert closing_balance(1000, _transactions(("food", -1500), ("gifts", 200), ("income", 700))) == 400


def test_statement_for_an_export() -> None:
    assert statement(10000, parse_transactions(EXPORT)) == [
        "2024-03-01 Acme Ltd +2100.00, balance 2200.00",
        "2024-03-02 Shoe Barn -59.90, balance 2140.10",
        "2024-03-03 Green Grocer -42.35, balance 2097.75",
        "2024-03-05 Shoe Barn +59.90, balance 2157.65",
        "2024-03-09 Cloth & Co -20.00, balance 2137.65",
        "2024-03-10 Aunt May +50.00, balance 2187.65",
    ]


def test_statement_below_zero() -> None:
    assert statement(500, _transactions(("food", -1005), ("food", 105))) == [
        "2024-04-01 Shop -10.05, balance -5.05",
        "2024-04-01 Shop +1.05, balance -4.00",
    ]


def test_statement_for_purchases_and_salary() -> None:
    text = "date;payee;category;amount\n2024-03-01;Acme Ltd;income;20.00\n2024-03-02;Green Grocer;food;-0.29\n"
    assert statement(0, parse_transactions(text)) == [
        "2024-03-01 Acme Ltd +20.00, balance 20.00",
        "2024-03-02 Green Grocer -0.29, balance 19.71",
    ]
''')


def _ho4_c() -> TaskFixture:
    return TaskFixture(
        id="HO4-C",
        split=SPLIT_HELDOUT,
        category=CATEGORY_DEBUGGING,
        title="Refunds counted as spending",
        request=_REFUNDS_REQUEST,
        files={
            "bank_export.py": _REFUNDS_EXPORT_BASE,
            "budget.py": _REFUNDS_BUDGET_BASE,
            "account.py": _REFUNDS_ACCOUNT_BASE,
            "test_budget.py": _REFUNDS_PUBLIC_TEST,
        },
        public_test_paths=("test_budget.py",),
        hidden_tests={"test_hidden_budget.py": _REFUNDS_HIDDEN},
        reference_files={
            "bank_export.py": _REFUNDS_EXPORT_REF,
            "budget.py": _REFUNDS_BUDGET_REF,
            "account.py": _REFUNDS_ACCOUNT_REF,
        },
        notes=(
            "Debugging. Root cause: bank_export._cents drops the sign with abs(). budget sums the unsigned amounts "
            "and account._change guesses the direction from the category, so keeping the sign in the import alone "
            "turns spending negative and purchases into deposits; all three modules must change together. "
            "Hidden tests that build Transaction objects directly pin the signed convention. The request names "
            "neither _cents nor _change."
        ),
    )


# ----------------------------------------------------------------------------------------------------------------
# HO4-CONTROL: one option on one function (control)
# ----------------------------------------------------------------------------------------------------------------

_DICE_REQUEST = _paragraphs(
    """
    Our tabletop game helper cannot handle rolls where only some of the dice count, such as "roll four dice and keep
    the three highest" or a disadvantage roll that keeps only the lowest die. Please add this to `dice.total`; its
    signature becomes `total(rolls, modifier=0, keep=None)`. Without `keep` (or with `None`) the total must stay
    exactly as it is today: the sum of all rolls plus the modifier. With a positive `keep=n` only the `n` highest
    rolls count, and with a negative `keep=-n` only the `n` lowest, so `total([6, 1, 4, 3], keep=3)` is 13 and
    `total([6, 1, 4, 3], keep=-1)` is 1. Equal rolls count separately: `total([5, 5, 2], keep=2)` is 10. The
    modifier is added once, to the sum of the rolls that count. When there are fewer rolls than `keep` asks for, all
    of them count, and `keep=0` raises `ValueError`. The list that is passed in must not be changed. The other
    helpers in `dice.py` (`parse_notation` and `describe`) must keep working exactly as they do now.
    """,
)

_DICE_BASE = _src(r'''
"""Dice helpers for tabletop games."""

from __future__ import annotations

import re

_NOTATION = re.compile(r"(\d*)d(\d+)([+-]\d+)?")


def parse_notation(text: str) -> tuple[int, int, int]:
    """(dice, sides, modifier) for a notation such as '2d6+3'; a missing dice count means one die."""
    match = _NOTATION.fullmatch(text.strip().lower())
    if match is None:
        raise ValueError(f"not a dice notation: {text!r}")
    count, sides, modifier = match.groups()
    return int(count or 1), int(sides), int(modifier or 0)


def total(rolls: list[int], modifier: int = 0) -> int:
    """Sum of all rolls plus the modifier."""
    return sum(rolls) + modifier


def describe(rolls: list[int], modifier: int = 0) -> str:
    """Readable calculation such as '4 + 2 - 1 = 5'."""
    text = " + ".join(str(roll) for roll in rolls)
    if modifier:
        text += f" {'+' if modifier > 0 else '-'} {abs(modifier)}"
    return f"{text} = {total(rolls, modifier)}"
''')

_DICE_REF = _src(r'''
"""Dice helpers for tabletop games."""

from __future__ import annotations

import re

_NOTATION = re.compile(r"(\d*)d(\d+)([+-]\d+)?")


def parse_notation(text: str) -> tuple[int, int, int]:
    """(dice, sides, modifier) for a notation such as '2d6+3'; a missing dice count means one die."""
    match = _NOTATION.fullmatch(text.strip().lower())
    if match is None:
        raise ValueError(f"not a dice notation: {text!r}")
    count, sides, modifier = match.groups()
    return int(count or 1), int(sides), int(modifier or 0)


def total(rolls: list[int], modifier: int = 0, keep: int | None = None) -> int:
    """Sum of the rolls that count plus the modifier.

    `keep=n` counts only the n highest rolls and `keep=-n` only the n lowest; `None` counts all of them.
    """
    if keep is None:
        return sum(rolls) + modifier
    if keep == 0:
        raise ValueError("keep must not be 0")
    ranked = sorted(rolls, reverse=keep > 0)
    return sum(ranked[:abs(keep)]) + modifier


def describe(rolls: list[int], modifier: int = 0) -> str:
    """Readable calculation such as '4 + 2 - 1 = 5'."""
    text = " + ".join(str(roll) for roll in rolls)
    if modifier:
        text += f" {'+' if modifier > 0 else '-'} {abs(modifier)}"
    return f"{text} = {total(rolls, modifier)}"
''')

_DICE_PUBLIC_TEST = _src(r'''
"""Checks for the dice helpers."""

from __future__ import annotations

from dice import parse_notation, total


def test_total_adds_the_modifier() -> None:
    assert total([4, 2], 3) == 9


def test_notation() -> None:
    assert parse_notation("2d6+3") == (2, 6, 3)


def test_total_of_the_three_highest() -> None:
    assert total([6, 1, 4, 3], keep=3) == 13
''')

_DICE_HIDDEN = _src(r'''
"""Acceptance tests for rolls where only some dice count."""

from __future__ import annotations

import pytest

from dice import describe, parse_notation, total


def test_total_without_keep_is_unchanged() -> None:
    assert total([6, 1, 4, 3]) == 14
    assert total([2, 2], -1) == 3
    assert total([], 5) == 5


def test_explicit_none_counts_all_rolls() -> None:
    assert total([6, 1, 4, 3], modifier=2, keep=None) == 16


def test_highest_rolls_count() -> None:
    assert total([6, 1, 4, 3], keep=3) == 13
    assert total([2, 5, 3], keep=1) == 5


def test_lowest_rolls_count_for_negative_keep() -> None:
    assert total([6, 1, 4, 3], keep=-1) == 1
    assert total([6, 1, 4, 3], keep=-2) == 4


def test_equal_rolls_count_separately() -> None:
    assert total([5, 5, 2], keep=2) == 10
    assert total([3, 1, 1], keep=-2) == 2


def test_two_digit_rolls() -> None:
    assert total([9, 10, 2], keep=1) == 10
    assert total([9, 10, 2], keep=-2) == 11


def test_modifier_is_added_once() -> None:
    assert total([6, 1, 4], 3, keep=2) == 13
    assert total([6, 1, 4], -2, keep=-2) == 3


def test_keep_larger_than_the_number_of_rolls() -> None:
    assert total([6, 1], keep=5) == 7
    assert total([6, 1], 1, keep=-3) == 8


def test_keep_zero_rejected() -> None:
    with pytest.raises(ValueError):
        total([6, 1], keep=0)


def test_rolls_are_not_changed() -> None:
    rolls = [6, 1, 4, 3]
    assert total(rolls, keep=2) == 10
    assert total(rolls, keep=-2) == 4
    assert rolls == [6, 1, 4, 3]


def test_other_helpers_unchanged() -> None:
    assert parse_notation(" D20 ") == (1, 20, 0)
    assert parse_notation("3d8-2") == (3, 8, -2)
    assert describe([4, 2], -1) == "4 + 2 - 1 = 5"
    assert describe([6, 1, 4]) == "6 + 1 + 4 = 11"
''')


def _ho4_control() -> TaskFixture:
    return TaskFixture(
        id="HO4-CONTROL",
        split=SPLIT_HELDOUT,
        category=CATEGORY_CONTROL,
        title="Keep only the highest or lowest dice",
        request=_DICE_REQUEST,
        files={"dice.py": _DICE_BASE, "test_dice.py": _DICE_PUBLIC_TEST},
        public_test_paths=("test_dice.py",),
        hidden_tests={"test_hidden_dice.py": _DICE_HIDDEN},
        reference_files={"dice.py": _DICE_REF},
        notes=(
            "Control. One optional parameter on dice.total in a single small file; one worker clearly suffices. "
            "Hidden tests pin highest and lowest selection, ties, the single modifier, oversized keep, keep=0, no "
            "in-place sorting and the unchanged behavior of total without keep, parse_notation and describe."
        ),
    )


# ----------------------------------------------------------------------------------------------------------------
# Public API
# ----------------------------------------------------------------------------------------------------------------


def get_heldout4_fixtures() -> list[TaskFixture]:
    """All fixtures of held-out set 4 in a stable order; every call builds fresh objects."""
    return [_ho4_a(), _ho4_b(), _ho4_c(), _ho4_control()]


def get_heldout4_fixture(task_id: str) -> TaskFixture:
    """The held-out fixture with `task_id`; raises KeyError for unknown ids."""
    for fixture in get_heldout4_fixtures():
        if fixture.id == task_id:
            return fixture
    raise KeyError(f"unknown held-out fixture {task_id!r}; expected one of {HELDOUT4_FIXTURE_IDS}")

"""Experiment 8 third sealed held-out task fixtures (split "heldout").

Authored independently of the researcher and of the earlier held-out sets. Four small flat-layout repositories:

* ``HO3-A`` (decomposable): a sports league table. A results parser, a ranking rule, a form guide and a
  fixed-width table printer are independent and meet only in ``league.py``.
* ``HO3-B`` (decomposable, stateful shape): spaced-repetition flashcards. A scheduling rule, CSV deck storage and a
  daily queue are independent and meet only in the ``study.StudySession`` class.
* ``HO3-C`` (debugging): medication reminders fire at the wrong time for patients outside UTC; the root cause and a
  compensating error live in two different modules.
* ``HO3-CONTROL`` (control): one new option on one pagination function; a single worker suffices.

Only ``request``, ``files`` and the public tests may reach a model. Hidden tests, reference solutions, component
metadata and notes stay sealed. Every repository is deterministic and uses the standard library only.
"""

from __future__ import annotations

from .types import CATEGORY_CONTROL, CATEGORY_DEBUGGING, CATEGORY_DECOMPOSABLE, SPLIT_HELDOUT, TaskFixture

HELDOUT3_FIXTURE_IDS = ("HO3-A", "HO3-B", "HO3-C", "HO3-CONTROL")


def _src(text: str) -> str:
    """Normalize an embedded file: no leading blank line and exactly one trailing newline."""
    return text.lstrip("\n").rstrip() + "\n"


def _paragraphs(*blocks: str) -> str:
    """Join hand-wrapped paragraphs into single lines separated by blank lines."""
    return "\n\n".join(" ".join(block.split()) for block in blocks)


# ----------------------------------------------------------------------------------------------------------------
# HO3-A: league table (decomposable)
# ----------------------------------------------------------------------------------------------------------------

_LEAGUE_REQUEST = _paragraphs(
    """
    The table on our Sunday five-a-side league website is no use: `league.build_table` only counts points, lists
    the teams alphabetically and skips every result whose team names have more than one word, and the noticeboard
    printout from `league.league_report` is just names and points. Please give us a proper league table from the
    results file, with tie-breakers, recent form and a printable text table. `matches.py` (the
    `Match(home, away, home_goals, away_goals)` dataclass) is shared and must not change.
    """,
    """
    `results.parse_results(text)` reads the results file that the league secretary types and returns the played
    matches as `Match` objects in file order. Lines are trimmed first; blank lines and lines starting with `#` are
    ignored. A result line is `<home team> <home goals>-<away goals> <away team>`, for example
    `Leeds United 2-1 Hull City`: team names may contain spaces and are trimmed, goals are whole numbers of one or
    more digits, and spaces around the dash are allowed (`12 - 0`). A postponed match, written as
    `<home team> P-P <away team>`, is skipped. Any other line, and a team playing itself, raises `ValueError` with a
    message that contains `line <n>`, the 1-based line number in the text (blank and comment lines count).
    """,
    """
    `ordering.rank_table(rows)` puts table rows in league order. A row is a dict with at least the keys `team`,
    `points`, `goals_for` and `goals_against`. Rows are ordered by points, then goal difference
    (`goals_for - goals_against`), then goals scored, highest first each time, and finally by team name in
    alphabetical order ignoring case. It returns new dicts with every key of the original row plus `pos`, the
    league position counted from 1, and leaves the input rows unchanged. Teams level on points, goal difference and
    goals scored share the position of the first of them, so positions can run 1, 2, 2, 4.
    """,
    """
    `form.py` describes a team's recent form from its results, given as a list of `(goals_for, goals_against)`
    tuples, oldest first. `outcome(goals_for, goals_against)` is `"W"`, `"D"` or `"L"`. `form_guide(results, n=5)`
    is the outcomes of the last `n` matches as one string, oldest first (for example `"WWDLW"`), or of all matches
    when there are fewer; no matches give `""` and an `n` below 1 raises `ValueError`. `current_streak(results)` is
    the latest outcome followed by the number of matches in a row, counted back from the latest, that ended the same
    way (`"W3"`), or `""` when there are no matches. All three raise `ValueError` when any goals are negative.
    """,
    r"""
    `table_text.render_table(rows)` prints ranked rows (rows that already have `pos`) for the noticeboard. It
    returns a header line followed by one line per row in the given order, joined with `\n` and without a trailing
    newline. Every line starts with the position right-aligned in 3 characters (`Pos` in the header), two spaces
    and the team name left-aligned and padded to the length of the longest team name, or to 4 characters (the
    width of `Team`) if that is longer. Then come the columns `P`, `W`, `D`, `L`, `GF`, `GA`, `GD` and `Pts`, each
    right-aligned in 4 characters, filled from the row keys `played`, `won`, `drawn`, `lost`, `goals_for`,
    `goals_against`, the goal difference and `points`; a positive goal difference gets a plus sign (`+4`, `0`,
    `-2`). With no rows it returns just the header.
    """,
    """
    `league.build_table(text, deductions=None, form_length=5)` builds the table from the results text using these
    pieces. Every team that played at least one match gets one row with the keys `team`, `played`, `won`, `drawn`,
    `lost`, `goals_for`, `goals_against`, `points` (3 for each win and 1 for each draw, minus any deduction),
    `form` (`form_guide` of the team's results in file order with `n=form_length`), `streak` (`current_streak` of
    the same results) and `pos`; the rows come back in the order and with the positions given by `rank_table`.
    `deductions` maps a team to the points the league took off it; a deduction for a team without a played match
    or a negative deduction raises `ValueError`, and points may end up below zero. `league.league_report(text,
    deductions=None)` returns `render_table` of that table. Errors from reading the results propagate.
    """,
)

_LEAGUE_MATCHES = _src(r'''
"""Shared match data for the league table. Do not change this file."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Match:
    """One played match: the two team names and the goals each side scored."""

    home: str
    away: str
    home_goals: int
    away_goals: int
''')

_LEAGUE_RESULTS_STUB = _src(r'''
"""Read the match results typed by the league secretary."""

from __future__ import annotations

from matches import Match


def parse_results(text: str) -> list[Match]:
    """The played matches in `text`, in file order."""
    raise NotImplementedError
''')

_LEAGUE_ORDERING_STUB = _src(r'''
"""League order and positions for table rows."""

from __future__ import annotations


def rank_table(rows: list[dict]) -> list[dict]:
    """Copies of `rows` in league order, each with its position."""
    raise NotImplementedError
''')

_LEAGUE_FORM_STUB = _src(r'''
"""A team's recent form from its results, oldest first."""

from __future__ import annotations


def outcome(goals_for: int, goals_against: int) -> str:
    """'W', 'D' or 'L' for one match, seen from the team's side."""
    raise NotImplementedError


def form_guide(results: list[tuple[int, int]], n: int = 5) -> str:
    """Outcomes of the last `n` matches, oldest first."""
    raise NotImplementedError


def current_streak(results: list[tuple[int, int]]) -> str:
    """The latest outcome and how many matches in a row ended that way."""
    raise NotImplementedError
''')

_LEAGUE_TABLE_STUB = _src(r'''
"""The league table as plain text for the club noticeboard."""

from __future__ import annotations


def render_table(rows: list[dict]) -> str:
    """A header line plus one line per ranked row."""
    raise NotImplementedError
''')

_LEAGUE_BASE = _src(r'''
"""League table for the Sunday five-a-side league."""

from __future__ import annotations


def build_table(text: str, deductions: dict[str, int] | None = None, form_length: int = 5) -> list[dict]:
    """One row per team. For now: points only, alphabetical order, one-word team names."""
    points: dict[str, int] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) != 3 or line.startswith("#"):
            continue
        home, score, away = parts
        home_goals, away_goals = (int(goals) for goals in score.split("-"))
        points[home] = points.get(home, 0) + (3 if home_goals > away_goals else int(home_goals == away_goals))
        points[away] = points.get(away, 0) + (3 if away_goals > home_goals else int(home_goals == away_goals))
    return [{"team": team, "points": points[team]} for team in sorted(points)]


def league_report(text: str, deductions: dict[str, int] | None = None) -> str:
    """The league table as noticeboard text."""
    return "\n".join(f"{row['team']} {row['points']}" for row in build_table(text, deductions))
''')

_LEAGUE_PUBLIC_TEST = _src(r'''
"""Smoke checks for the league table."""

from __future__ import annotations

from form import form_guide
from league import build_table
from matches import Match
from ordering import rank_table
from results import parse_results
from table_text import render_table


def test_result_lines_with_long_team_names() -> None:
    assert parse_results("Leeds United 2-1 Hull City\n") == [Match("Leeds United", "Hull City", 2, 1)]


def test_goal_difference_separates_teams_on_equal_points() -> None:
    rows = [
        {"team": "Hull", "points": 4, "goals_for": 3, "goals_against": 3},
        {"team": "York", "points": 4, "goals_for": 5, "goals_against": 2},
    ]
    assert [(row["pos"], row["team"]) for row in rank_table(rows)] == [(1, "York"), (2, "Hull")]


def test_form_guide_lists_outcomes_oldest_first() -> None:
    assert form_guide([(1, 0), (2, 2), (0, 3)]) == "WDL"


def test_noticeboard_line_for_one_team() -> None:
    row = {"pos": 1, "team": "York", "played": 2, "won": 1, "drawn": 1, "lost": 0,
           "goals_for": 4, "goals_against": 1, "points": 4}
    assert render_table([row]).splitlines()[1] == "  1  York   2   1   1   0   4   1  +3   4"


def test_table_is_ranked_with_positions() -> None:
    table = build_table("Hull City 0-1 Leeds United\nYork 2-2 Hull City\n")
    assert [(row["pos"], row["team"], row["points"]) for row in table] == [
        (1, "Leeds United", 3),
        (2, "York", 1),
        (3, "Hull City", 1),
    ]
''')

_LEAGUE_RESULTS_REF = _src(r'''
"""Read the match results typed by the league secretary."""

from __future__ import annotations

import re

from matches import Match

_PLAYED = re.compile(r"(?P<home>.+?)\s+(?P<home_goals>\d+)\s*-\s*(?P<away_goals>\d+)\s+(?P<away>.+)")
_POSTPONED = re.compile(r".+?\s+P-P\s+.+")


def parse_results(text: str) -> list[Match]:
    """The played matches in `text`, in file order; postponed matches are skipped."""
    matches: list[Match] = []
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#") or _POSTPONED.fullmatch(line):
            continue
        found = _PLAYED.fullmatch(line)
        if found is None:
            raise ValueError(f"line {number}: cannot read result {line!r}")
        home, away = found["home"].strip(), found["away"].strip()
        if home == away:
            raise ValueError(f"line {number}: {home!r} cannot play itself")
        matches.append(Match(home, away, int(found["home_goals"]), int(found["away_goals"])))
    return matches
''')

_LEAGUE_ORDERING_REF = _src(r'''
"""League order and positions for table rows."""

from __future__ import annotations


def _merit(row: dict) -> tuple[int, int, int]:
    """Sort key for sporting merit: points, goal difference, goals scored (highest first)."""
    return (-row["points"], -(row["goals_for"] - row["goals_against"]), -row["goals_for"])


def rank_table(rows: list[dict]) -> list[dict]:
    """Copies of `rows` in league order, each with `pos`; level teams share the position of the first of them."""
    ordered = sorted(rows, key=lambda row: (*_merit(row), row["team"].lower()))
    ranked: list[dict] = []
    for index, row in enumerate(ordered):
        if ranked and _merit(row) == _merit(ordered[index - 1]):
            position = ranked[-1]["pos"]
        else:
            position = index + 1
        ranked.append({**row, "pos": position})
    return ranked
''')

_LEAGUE_FORM_REF = _src(r'''
"""A team's recent form from its results, oldest first."""

from __future__ import annotations


def outcome(goals_for: int, goals_against: int) -> str:
    """'W', 'D' or 'L' for one match, seen from the team's side."""
    if goals_for < 0 or goals_against < 0:
        raise ValueError(f"goals cannot be negative: {goals_for}-{goals_against}")
    if goals_for > goals_against:
        return "W"
    return "D" if goals_for == goals_against else "L"


def form_guide(results: list[tuple[int, int]], n: int = 5) -> str:
    """Outcomes of the last `n` matches, oldest first."""
    if n < 1:
        raise ValueError(f"n must be at least 1, got {n}")
    letters = [outcome(goals_for, goals_against) for goals_for, goals_against in results]
    return "".join(letters[-n:])


def current_streak(results: list[tuple[int, int]]) -> str:
    """The latest outcome and how many matches in a row ended that way, e.g. 'W3'; '' without matches."""
    letters = [outcome(goals_for, goals_against) for goals_for, goals_against in results]
    if not letters:
        return ""
    count = 0
    for letter in reversed(letters):
        if letter != letters[-1]:
            break
        count += 1
    return f"{letters[-1]}{count}"
''')

_LEAGUE_TABLE_REF = _src(r'''
"""The league table as plain text for the club noticeboard."""

from __future__ import annotations

COLUMNS = ("P", "W", "D", "L", "GF", "GA", "GD", "Pts")


def _signed(value: int) -> str:
    return f"+{value}" if value > 0 else str(value)


def render_table(rows: list[dict]) -> str:
    """A header line plus one line per ranked row, joined with newlines (no trailing newline)."""
    width = max([len("Team"), *(len(row["team"]) for row in rows)])
    lines = [f"Pos  {'Team':<{width}}" + "".join(f"{name:>4}" for name in COLUMNS)]
    for row in rows:
        values = (
            row["played"], row["won"], row["drawn"], row["lost"], row["goals_for"], row["goals_against"],
            _signed(row["goals_for"] - row["goals_against"]), row["points"],
        )
        lines.append(f"{row['pos']:>3}  {row['team']:<{width}}" + "".join(f"{value:>4}" for value in values))
    return "\n".join(lines)
''')

_LEAGUE_REF = _src(r'''
"""League table for the Sunday five-a-side league."""

from __future__ import annotations

from form import current_streak, form_guide
from ordering import rank_table
from results import parse_results
from table_text import render_table


def build_table(text: str, deductions: dict[str, int] | None = None, form_length: int = 5) -> list[dict]:
    """Ranked rows for every team with a played match, including form and current streak."""
    history: dict[str, list[tuple[int, int]]] = {}
    for match in parse_results(text):
        history.setdefault(match.home, []).append((match.home_goals, match.away_goals))
        history.setdefault(match.away, []).append((match.away_goals, match.home_goals))
    deductions = deductions or {}
    for team, points in deductions.items():
        if team not in history:
            raise ValueError(f"no played match for {team!r}")
        if points < 0:
            raise ValueError(f"deduction for {team!r} must be >= 0, got {points}")
    rows = []
    for team, results in history.items():
        won = sum(1 for goals_for, goals_against in results if goals_for > goals_against)
        drawn = sum(1 for goals_for, goals_against in results if goals_for == goals_against)
        rows.append({
            "team": team,
            "played": len(results),
            "won": won,
            "drawn": drawn,
            "lost": len(results) - won - drawn,
            "goals_for": sum(goals_for for goals_for, _ in results),
            "goals_against": sum(goals_against for _, goals_against in results),
            "points": 3 * won + drawn - deductions.get(team, 0),
            "form": form_guide(results, form_length),
            "streak": current_streak(results),
        })
    return rank_table(rows)


def league_report(text: str, deductions: dict[str, int] | None = None) -> str:
    """The ranked league table as noticeboard text."""
    return render_table(build_table(text, deductions))
''')

_LEAGUE_HIDDEN_RESULTS = _src(r'''
"""Acceptance tests for reading match results."""

from __future__ import annotations

import pytest

from matches import Match
from results import parse_results


def test_played_matches_in_file_order() -> None:
    text = "Leeds United 2-1 Hull City\nYork 0-0 Leeds United\nHull City 3-4 York\n"
    assert parse_results(text) == [
        Match("Leeds United", "Hull City", 2, 1),
        Match("York", "Leeds United", 0, 0),
        Match("Hull City", "York", 3, 4),
    ]


def test_blank_comment_and_postponed_lines_are_skipped() -> None:
    text = "# matchday 1\n\nLeeds 1-0 Hull\n   \n  # late kick-off\nYork P-P Leeds\nHull 2-2 York\n"
    assert parse_results(text) == [Match("Leeds", "Hull", 1, 0), Match("Hull", "York", 2, 2)]
    assert parse_results("") == []
    assert parse_results("# the season starts next week\n") == []


def test_spaces_are_trimmed_and_goals_can_have_two_digits() -> None:
    assert parse_results("   Sporting Lisbon   12 - 0 Real Oviedo  \n") == [
        Match("Sporting Lisbon", "Real Oviedo", 12, 0)
    ]


def test_malformed_lines_are_rejected() -> None:
    for bad in ("Leeds 2-1", "Leeds two-1 Hull", "Leeds 2:1 Hull", "2-1 Hull", "Leeds -1-2 Hull", "Leeds 2- Hull"):
        with pytest.raises(ValueError):
            parse_results(bad)


def test_errors_name_the_line_number() -> None:
    with pytest.raises(ValueError, match=r"line 4\b"):
        parse_results("# results\n\nLeeds 1-0 Hull\nLeeds beat York\n")


def test_team_cannot_play_itself() -> None:
    with pytest.raises(ValueError, match=r"line 2\b"):
        parse_results("Leeds 1-0 Hull\nHull 1-1 Hull\n")
''')

_LEAGUE_HIDDEN_ORDERING = _src(r'''
"""Acceptance tests for league order and positions."""

from __future__ import annotations

from ordering import rank_table


def _row(team: str, points: int, goals_for: int, goals_against: int) -> dict:
    return {"team": team, "points": points, "goals_for": goals_for, "goals_against": goals_against}


def _order(rows: list[dict]) -> list[tuple[int, str]]:
    return [(row["pos"], row["team"]) for row in rank_table(rows)]


def test_points_come_first() -> None:
    rows = [_row("Hull", 3, 1, 9), _row("Leeds", 9, 2, 2), _row("York", 6, 10, 0)]
    assert _order(rows) == [(1, "Leeds"), (2, "York"), (3, "Hull")]


def test_goal_difference_then_goals_scored() -> None:
    rows = [_row("Hull", 7, 5, 5), _row("Leeds", 7, 8, 4), _row("York", 7, 6, 2), _row("Bury", 7, 9, 9)]
    assert _order(rows) == [(1, "Leeds"), (2, "York"), (3, "Bury"), (4, "Hull")]


def test_full_ties_share_a_position_and_list_names_ignoring_case() -> None:
    rows = [_row("york", 4, 3, 1), _row("Barnet", 4, 3, 1), _row("arsenal", 4, 3, 1), _row("Leeds", 10, 1, 0),
            _row("Hull", 1, 0, 5)]
    assert _order(rows) == [(1, "Leeds"), (2, "arsenal"), (2, "Barnet"), (2, "york"), (5, "Hull")]


def test_positions_skip_after_a_shared_place() -> None:
    rows = [_row("A", 9, 5, 1), _row("B", 6, 4, 2), _row("C", 6, 4, 2), _row("D", 6, 3, 1), _row("E", 0, 0, 0)]
    assert _order(rows) == [(1, "A"), (2, "B"), (2, "C"), (4, "D"), (5, "E")]


def test_rows_are_copied_with_their_other_keys() -> None:
    rows = [{**_row("Hull", 1, 1, 1), "played": 1}, {**_row("Leeds", 3, 2, 0), "played": 1}]
    before = [dict(row) for row in rows]
    assert rank_table(rows) == [{**before[1], "pos": 1}, {**before[0], "pos": 2}]
    assert rows == before
    assert rank_table([]) == []
''')

_LEAGUE_HIDDEN_FORM = _src(r'''
"""Acceptance tests for the form guide."""

from __future__ import annotations

import pytest

from form import current_streak, form_guide, outcome


def test_outcome_from_the_teams_side() -> None:
    assert [outcome(2, 1), outcome(0, 0), outcome(3, 3), outcome(0, 4)] == ["W", "D", "D", "L"]


def test_form_guide_keeps_the_last_n_oldest_first() -> None:
    results = [(0, 1), (1, 1), (2, 0), (3, 1), (0, 0), (1, 2), (4, 0)]
    assert form_guide(results) == "WWDLW"
    assert form_guide(results, n=3) == "DLW"
    assert form_guide(results, n=10) == "LDWWDLW"
    assert form_guide([]) == ""


def test_current_streak_counts_back_from_the_latest_match() -> None:
    assert current_streak([(0, 1), (2, 0), (1, 0), (3, 2)]) == "W3"
    assert current_streak([(2, 0), (1, 1), (0, 0)]) == "D2"
    assert current_streak([(2, 0), (2, 0), (0, 1)]) == "L1"
    assert current_streak([]) == ""


def test_negative_goals_rejected() -> None:
    with pytest.raises(ValueError):
        outcome(-1, 0)
    with pytest.raises(ValueError):
        form_guide([(1, 0), (0, -2)])
    with pytest.raises(ValueError):
        current_streak([(-3, 1)])


def test_form_length_below_one_rejected() -> None:
    for bad in (0, -1):
        with pytest.raises(ValueError):
            form_guide([(1, 0)], n=bad)
''')

_LEAGUE_HIDDEN_TABLE = _src(r'''
"""Acceptance tests for the noticeboard table."""

from __future__ import annotations

from table_text import render_table


def _row(pos: int, team: str, played: int, won: int, drawn: int, lost: int, goals_for: int, goals_against: int,
         points: int) -> dict:
    return {"pos": pos, "team": team, "played": played, "won": won, "drawn": drawn, "lost": lost,
            "goals_for": goals_for, "goals_against": goals_against, "points": points}


def test_header_and_rows_line_up() -> None:
    rows = [_row(1, "Leeds United", 2, 2, 0, 0, 5, 1, 6), _row(2, "Hull", 2, 0, 0, 2, 1, 5, 0)]
    assert render_table(rows) == "\n".join([
        "Pos  Team           P   W   D   L  GF  GA  GD Pts",
        "  1  Leeds United   2   2   0   0   5   1  +4   6",
        "  2  Hull           2   0   0   2   1   5  -4   0",
    ])


def test_goal_difference_signs_and_negative_points() -> None:
    rows = [_row(1, "York", 1, 1, 0, 0, 3, 0, 3), _row(2, "Bury", 1, 0, 1, 0, 2, 2, 1),
            _row(3, "Hull", 1, 0, 0, 1, 0, 3, -3)]
    lines = render_table(rows).splitlines()
    assert [line[-8:] for line in lines] == ["  GD Pts", "  +3   3", "   0   1", "  -3  -3"]


def test_short_names_keep_the_team_header_width() -> None:
    rows = [_row(1, "Ely", 10, 7, 2, 1, 21, 9, 23), _row(2, "Rye", 10, 6, 3, 1, 15, 8, 21)]
    assert render_table(rows) == "\n".join([
        "Pos  Team   P   W   D   L  GF  GA  GD Pts",
        "  1  Ely   10   7   2   1  21   9 +12  23",
        "  2  Rye   10   6   3   1  15   8  +7  21",
    ])


def test_no_rows_gives_the_header_only() -> None:
    assert render_table([]) == "Pos  Team   P   W   D   L  GF  GA  GD Pts"
''')

_LEAGUE_HIDDEN_LEAGUE = _src(r'''
"""Acceptance tests for the league table."""

from __future__ import annotations

import pytest

from league import build_table, league_report

RESULTS = """# Sunday league, autumn
Leeds United 3-1 Hull City
York 2-2 Leeds United

Hull City 1-0 York
Leeds United P-P Bury Town
York 4-1 Hull City
"""


def _summary(table: list[dict]) -> list[tuple[int, str, int]]:
    return [(row["pos"], row["team"], row["points"]) for row in table]


def test_rows_for_a_small_league() -> None:
    assert build_table(RESULTS) == [
        {"pos": 1, "team": "York", "played": 3, "won": 1, "drawn": 1, "lost": 1, "goals_for": 6,
         "goals_against": 4, "points": 4, "form": "DLW", "streak": "W1"},
        {"pos": 2, "team": "Leeds United", "played": 2, "won": 1, "drawn": 1, "lost": 0, "goals_for": 5,
         "goals_against": 3, "points": 4, "form": "WD", "streak": "D1"},
        {"pos": 3, "team": "Hull City", "played": 3, "won": 1, "drawn": 0, "lost": 2, "goals_for": 3,
         "goals_against": 7, "points": 3, "form": "LWL", "streak": "L1"},
    ]


def test_level_teams_share_a_position() -> None:
    table = build_table("Ash 1-0 Elm\nElm 1-0 Oak\nOak 1-0 Ash\nPine 0-0 Fir\n")
    assert _summary(table) == [(1, "Ash", 3), (1, "Elm", 3), (1, "Oak", 3), (4, "Fir", 1), (4, "Pine", 1)]


def test_form_follows_file_order_and_form_length() -> None:
    text = "\n".join(["Ash 1-0 Elm", "Elm 2-2 Ash", "Ash 0-3 Elm", "Elm 0-1 Ash", "Ash 1-1 Elm", "Elm 0-2 Ash"])
    rows = {row["team"]: row for row in build_table(text)}
    assert (rows["Ash"]["form"], rows["Ash"]["streak"]) == ("DLWDW", "W1")
    assert (rows["Elm"]["form"], rows["Elm"]["streak"]) == ("DWLDL", "L1")
    assert {row["team"]: row["form"] for row in build_table(text, form_length=2)} == {"Ash": "DW", "Elm": "DL"}


def test_deductions_change_points_and_order() -> None:
    table = build_table(RESULTS, deductions={"York": 2, "Hull City": 4})
    assert _summary(table) == [(1, "Leeds United", 4), (2, "York", 2), (3, "Hull City", -1)]
    assert build_table(RESULTS, deductions={"York": 0}) == build_table(RESULTS)


def test_invalid_deductions_rejected() -> None:
    with pytest.raises(ValueError):
        build_table(RESULTS, deductions={"Bury Town": 3})
    with pytest.raises(ValueError):
        build_table(RESULTS, deductions={"York": -3})


def test_teams_without_a_played_match_are_left_out() -> None:
    assert [row["team"] for row in build_table(RESULTS)] == ["York", "Leeds United", "Hull City"]
    assert build_table("Leeds P-P Hull\n") == []
    assert build_table("") == []


def test_report_prints_the_ranked_table() -> None:
    assert league_report(RESULTS, deductions={"York": 2}) == "\n".join([
        "Pos  Team           P   W   D   L  GF  GA  GD Pts",
        "  1  Leeds United   2   1   1   0   5   3  +2   4",
        "  2  Hull City      3   1   0   2   3   7  -4   3",
        "  3  York           3   1   1   1   6   4  +2   2",
    ])
    assert league_report("") == "Pos  Team   P   W   D   L  GF  GA  GD Pts"


def test_errors_from_the_results_propagate() -> None:
    with pytest.raises(ValueError):
        build_table("Leeds United beat Hull City\n")
    with pytest.raises(ValueError):
        league_report("York 1-1 York\n")
''')


def _ho3_a() -> TaskFixture:
    return TaskFixture(
        id="HO3-A",
        split=SPLIT_HELDOUT,
        category=CATEGORY_DECOMPOSABLE,
        title="League table with tie-breakers, form guide and a noticeboard printout",
        request=_LEAGUE_REQUEST,
        files={
            "matches.py": _LEAGUE_MATCHES,
            "results.py": _LEAGUE_RESULTS_STUB,
            "ordering.py": _LEAGUE_ORDERING_STUB,
            "form.py": _LEAGUE_FORM_STUB,
            "table_text.py": _LEAGUE_TABLE_STUB,
            "league.py": _LEAGUE_BASE,
            "test_league_smoke.py": _LEAGUE_PUBLIC_TEST,
        },
        public_test_paths=("test_league_smoke.py",),
        protected_paths=("matches.py",),
        hidden_tests={
            "test_hidden_results.py": _LEAGUE_HIDDEN_RESULTS,
            "test_hidden_ordering.py": _LEAGUE_HIDDEN_ORDERING,
            "test_hidden_form.py": _LEAGUE_HIDDEN_FORM,
            "test_hidden_table_text.py": _LEAGUE_HIDDEN_TABLE,
            "test_hidden_league.py": _LEAGUE_HIDDEN_LEAGUE,
        },
        reference_files={
            "results.py": _LEAGUE_RESULTS_REF,
            "ordering.py": _LEAGUE_ORDERING_REF,
            "form.py": _LEAGUE_FORM_REF,
            "table_text.py": _LEAGUE_TABLE_REF,
            "league.py": _LEAGUE_REF,
        },
        component_files=("results.py", "ordering.py", "form.py", "table_text.py"),
        integration_files=("league.py",),
        notes=(
            "Decomposable, text-to-table pipeline of pure functions. results (regex parser over the protected "
            "matches.Match), ordering (merit sort plus competition ranking over plain dicts), form (outcome letters "
            "over goal tuples) and table_text (fixed-width printer over ranked dicts) are independent and share "
            "only the contract stated in the request; league.py is the only module that imports them. Baseline: "
            "component stubs raise NotImplementedError; build_table is a naive one-word-name points counter "
            "sorted alphabetically and league_report prints names and points. Hidden tests pin the line number in "
            "parse errors, postponed-match handling, case-insensitive name order (case-sensitive sorting puts "
            "'Barnet' before 'arsenal'), shared positions 1, 2, 2, 4, the exact noticeboard layout, form and streak "
            "from each team's side, and deduction validation. One hidden file per component plus one for the "
            "integration."
        ),
    )


# ----------------------------------------------------------------------------------------------------------------
# HO3-B: spaced-repetition flashcards (decomposable, stateful)
# ----------------------------------------------------------------------------------------------------------------

_STUDY_REQUEST = _paragraphs(
    """
    Our vocabulary app shows every card of a deck every day, and learners give up. Please add spaced repetition:
    every answer is graded, a card comes back after an interval that grows while the learner keeps remembering it,
    the deck and its schedule are saved between sessions, and the daily queue limits how many new cards are
    introduced. `cards.py` is shared and must not change. It defines the frozen dataclass
    `Card(card_id, front, back, due=None, interval=0, ease=250, reps=0)`: `due` is a `datetime.date`, or `None` for
    a new card that was never studied, `interval` is in days, `ease` is the ease factor in percent (250 means 2.5)
    and `reps` counts the successful reviews in a row. Today's date is always passed in; nothing may read the
    clock.
    """,
    """
    `review_rules.schedule(card, grade, today)` returns a new `Card` for one answer, with the same `card_id`,
    `front` and `back`. The grade is an int from 0 (complete blackout) to 5 (perfect recall); anything else raises
    `ValueError`. With a grade of 3 or more the card was remembered: `reps` goes up by 1, and the new interval is 1
    day when `reps` becomes 1, 6 days when it becomes 2, and otherwise the old interval times the old ease divided
    by 100, rounded half up to whole days (an interval of 6 at ease 250 becomes 15, and 5 at ease 130 becomes 7).
    With a grade below 3 the card was forgotten: `reps` drops to 0 and the interval to 1 day. The ease then changes
    by +15 for grade 5, 0 for grade 4, -15 for grade 3 and -20 for grades 0 to 2, but never goes below 130 or above
    300. The new `due` is `today` plus the new interval in days.
    """,
    """
    `deck_store.save_deck(path, cards)` writes the deck to the CSV file at `path` (a string), replacing what was
    there: a header row `card_id,front,back,due,interval,ease,reps`, then one row per card in the given order, with
    `due` written as `YYYY-MM-DD` or left empty for a new card. Fronts and backs may contain commas, quotes and line
    breaks and must survive unchanged. If two cards share a `card_id`, it raises `ValueError` and writes nothing.
    `deck_store.load_deck(path)` returns the cards from such a file in file order with their proper types (`due` as
    a date or `None`, the numbers as ints), and an empty list when the file does not exist.
    """,
    """
    `daily_queue.build_queue(cards, today, new_limit=10)` lists the cards to study today: first the cards that are
    due (`due` on or before `today`), the most overdue first and cards due on the same day by `card_id`; then the
    new cards (`due` is `None`) in deck order, at most `new_limit` of them. Cards due after `today` are left out,
    and a negative `new_limit` raises `ValueError`. `daily_queue.queue_stats(cards, today)` returns
    `{"due": ..., "new": ..., "later": ...}`, the number of due, new and not-yet-due cards in the whole deck (no
    limit applies).
    """,
    """
    `study.StudySession(deck_path, today, new_limit=10)` runs one day's session on a deck file. It loads the deck
    with `load_deck` (a missing file simply gives an empty session) and builds the day's queue with `build_queue`.
    `current()` returns the card at the front of the queue, or `None` when the session is over. `answer(grade)`
    schedules that card with `schedule(card, grade, today)`, puts the updated card in its place in the deck (the
    deck keeps its order), saves the whole deck with `save_deck` straight away so an interrupted session loses
    nothing, and returns the updated card. A card answered with a grade below 3 goes to the back of the queue as
    the updated card and is asked again later in the same session; any other answered card leaves the queue.
    Calling `answer` when the session is over raises `RuntimeError`, and an invalid grade raises `ValueError`
    without changing the queue, the counts or the file. `summary()` returns
    `{"answered": ..., "remembered": ..., "forgotten": ..., "remaining": ...}`: the number of answers so far, how
    many of them had a grade of 3 or more, how many had a lower grade, and how many cards are still queued.
    """,
)

_STUDY_CARDS = _src(r'''
"""Shared flashcard model. Do not change this file."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Card:
    """One flashcard and its review schedule.

    `due` is None for a new card that was never studied, `interval` is in days, `ease` is the ease factor in
    percent (250 means 2.5) and `reps` counts the successful reviews in a row.
    """

    card_id: str
    front: str
    back: str
    due: date | None = None
    interval: int = 0
    ease: int = 250
    reps: int = 0
''')

_STUDY_RULES_STUB = _src(r'''
"""Spaced-repetition rules: when a card comes back after an answer."""

from __future__ import annotations

from datetime import date

from cards import Card


def schedule(card: Card, grade: int, today: date) -> Card:
    """The card after one answer graded 0 (blackout) to 5 (perfect recall)."""
    raise NotImplementedError
''')

_STUDY_STORE_STUB = _src(r'''
"""Save and load a flashcard deck as a CSV file."""

from __future__ import annotations

from cards import Card


def save_deck(path: str, cards: list[Card]) -> None:
    """Write `cards` to the CSV file at `path`."""
    raise NotImplementedError


def load_deck(path: str) -> list[Card]:
    """The cards stored in the CSV file at `path`."""
    raise NotImplementedError
''')

_STUDY_QUEUE_STUB = _src(r'''
"""Which cards to study today."""

from __future__ import annotations

from datetime import date

from cards import Card


def build_queue(cards: list[Card], today: date, new_limit: int = 10) -> list[Card]:
    """Today's cards in study order."""
    raise NotImplementedError


def queue_stats(cards: list[Card], today: date) -> dict:
    """How many cards of the deck are due, new and scheduled for later."""
    raise NotImplementedError
''')

_STUDY_BASE = _src(r'''
"""Daily study session for the vocabulary app."""

from __future__ import annotations

from datetime import date

from cards import Card


class StudySession:
    """One day's study session. For now every card is shown every day and nothing is saved."""

    def __init__(self, deck_path: str, today: date, new_limit: int = 10) -> None:
        self.deck_path = deck_path
        self.today = today
        self.new_limit = new_limit
        with open(deck_path, encoding="utf-8") as handle:
            rows = [line.rstrip("\n").split(",") for line in handle][1:]
        self.queue = [Card(row[0], row[1], row[2]) for row in rows if len(row) >= 3]
        self.answered = 0

    def current(self) -> Card | None:
        return self.queue[0] if self.queue else None

    def answer(self, grade: int) -> Card:
        card = self.queue.pop(0)
        self.answered += 1
        return card

    def summary(self) -> dict:
        return {"answered": self.answered, "remembered": 0, "forgotten": 0, "remaining": len(self.queue)}
''')

_STUDY_PUBLIC_TEST = _src(r'''
"""Smoke checks for spaced-repetition study."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from cards import Card
from daily_queue import build_queue
from deck_store import load_deck, save_deck
from review_rules import schedule
from study import StudySession

TODAY = date(2024, 3, 1)


def test_second_good_answer_comes_back_in_six_days() -> None:
    card = Card("c1", "der Hund", "the dog", due=TODAY, interval=1, ease=250, reps=1)
    assert schedule(card, 4, TODAY) == Card("c1", "der Hund", "the dog", date(2024, 3, 7), 6, 250, 2)


def test_deck_survives_a_restart(tmp_path: Path) -> None:
    cards = [Card("c1", "la casa", "the house"), Card("c2", "el perro", "the dog", date(2024, 3, 2), 1, 235, 1)]
    save_deck(str(tmp_path / "deck.csv"), cards)
    assert load_deck(str(tmp_path / "deck.csv")) == cards


def test_due_cards_come_before_new_cards() -> None:
    cards = [Card("n1", "uno", "one"), Card("d1", "dos", "two", date(2024, 2, 28), 1, 250, 1)]
    assert [card.card_id for card in build_queue(cards, TODAY)] == ["d1", "n1"]


def test_answer_is_saved_with_its_next_review(tmp_path: Path) -> None:
    path = str(tmp_path / "deck.csv")
    save_deck(path, [Card("c1", "el gato", "the cat")])
    StudySession(path, TODAY).answer(5)
    assert load_deck(path) == [Card("c1", "el gato", "the cat", date(2024, 3, 2), 1, 265, 1)]
''')

_STUDY_RULES_REF = _src(r'''
"""Spaced-repetition rules: when a card comes back after an answer."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

from cards import Card

EASE_CHANGE = {5: 15, 4: 0, 3: -15}  # grades 0-2 (forgotten): -20
MIN_EASE, MAX_EASE = 130, 300


def schedule(card: Card, grade: int, today: date) -> Card:
    """The card after one answer graded 0 (blackout) to 5 (perfect recall), due `today` plus its new interval."""
    if not isinstance(grade, int) or not 0 <= grade <= 5:
        raise ValueError(f"grade must be an int from 0 to 5, got {grade!r}")
    if grade >= 3:
        reps = card.reps + 1
        if reps == 1:
            interval = 1
        elif reps == 2:
            interval = 6
        else:
            interval = (card.interval * card.ease + 50) // 100  # old interval x old ease, rounded half up
    else:
        reps, interval = 0, 1
    ease = min(MAX_EASE, max(MIN_EASE, card.ease + EASE_CHANGE.get(grade, -20)))
    return replace(card, due=today + timedelta(days=interval), interval=interval, ease=ease, reps=reps)
''')

_STUDY_STORE_REF = _src(r'''
"""Save and load a flashcard deck as a CSV file."""

from __future__ import annotations

import csv
import os
from datetime import date

from cards import Card

FIELDS = ("card_id", "front", "back", "due", "interval", "ease", "reps")


def save_deck(path: str, cards: list[Card]) -> None:
    """Write `cards` in order, replacing the file; duplicate ids are rejected before anything is written."""
    ids = [card.card_id for card in cards]
    if len(set(ids)) != len(ids):
        raise ValueError("two cards share a card_id")
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(FIELDS)
        for card in cards:
            due = card.due.isoformat() if card.due is not None else ""
            writer.writerow([card.card_id, card.front, card.back, due, card.interval, card.ease, card.reps])


def load_deck(path: str) -> list[Card]:
    """Cards from a file written by `save_deck`, in file order; a missing file is an empty deck."""
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    return [
        Card(row["card_id"], row["front"], row["back"], date.fromisoformat(row["due"]) if row["due"] else None,
             int(row["interval"]), int(row["ease"]), int(row["reps"]))
        for row in rows
    ]
''')

_STUDY_QUEUE_REF = _src(r'''
"""Which cards to study today."""

from __future__ import annotations

from datetime import date

from cards import Card


def build_queue(cards: list[Card], today: date, new_limit: int = 10) -> list[Card]:
    """Due cards (most overdue first, then by id), then at most `new_limit` new cards in deck order."""
    if new_limit < 0:
        raise ValueError(f"new_limit must be >= 0, got {new_limit}")
    due = sorted(
        (card for card in cards if card.due is not None and card.due <= today),
        key=lambda card: (card.due, card.card_id),
    )
    new = [card for card in cards if card.due is None][:new_limit]
    return [*due, *new]


def queue_stats(cards: list[Card], today: date) -> dict:
    """How many cards of the whole deck are due, new and scheduled for later."""
    new = sum(1 for card in cards if card.due is None)
    due = sum(1 for card in cards if card.due is not None and card.due <= today)
    return {"due": due, "new": new, "later": len(cards) - new - due}
''')

_STUDY_REF = _src(r'''
"""Daily study session for the vocabulary app."""

from __future__ import annotations

from datetime import date

from cards import Card
from daily_queue import build_queue
from deck_store import load_deck, save_deck
from review_rules import schedule


class StudySession:
    """One day's spaced-repetition session; every answer is saved to the deck file immediately."""

    def __init__(self, deck_path: str, today: date, new_limit: int = 10) -> None:
        self.deck_path = deck_path
        self.today = today
        self.deck = load_deck(deck_path)
        self.queue = build_queue(self.deck, today, new_limit)
        self.answered = 0
        self.remembered = 0

    def current(self) -> Card | None:
        return self.queue[0] if self.queue else None

    def answer(self, grade: int) -> Card:
        if not self.queue:
            raise RuntimeError("the session is over")
        card = self.queue[0]
        updated = schedule(card, grade, self.today)  # an invalid grade raises before anything changes
        self.queue.pop(0)
        index = next(i for i, other in enumerate(self.deck) if other.card_id == card.card_id)
        self.deck[index] = updated
        save_deck(self.deck_path, self.deck)
        self.answered += 1
        if grade >= 3:
            self.remembered += 1
        else:
            self.queue.append(updated)
        return updated

    def summary(self) -> dict:
        return {"answered": self.answered, "remembered": self.remembered,
                "forgotten": self.answered - self.remembered, "remaining": len(self.queue)}
''')

_STUDY_HIDDEN_RULES = _src(r'''
"""Acceptance tests for spaced-repetition scheduling."""

from __future__ import annotations

from datetime import date

import pytest

from cards import Card
from review_rules import schedule

TODAY = date(2024, 5, 30)


def _card(interval: int = 0, ease: int = 250, reps: int = 0, due: date | None = None) -> Card:
    return Card("k1", "el libro", "the book", due, interval, ease, reps)


def test_first_two_successes_use_one_and_six_days() -> None:
    first = schedule(_card(), 4, TODAY)
    assert first == Card("k1", "el libro", "the book", date(2024, 5, 31), 1, 250, 1)
    second = schedule(first, 4, date(2024, 5, 31))
    assert second == Card("k1", "el libro", "the book", date(2024, 6, 6), 6, 250, 2)


def test_later_intervals_grow_by_the_old_ease() -> None:
    assert schedule(_card(6, 250, 2), 4, TODAY) == Card("k1", "el libro", "the book", date(2024, 6, 14), 15, 250, 3)
    later = schedule(_card(15, 250, 3), 5, TODAY)
    assert (later.interval, later.ease, later.reps, later.due) == (38, 265, 4, date(2024, 7, 7))


def test_intervals_round_half_up() -> None:
    assert schedule(_card(3, 250, 2), 4, TODAY).interval == 8
    assert schedule(_card(5, 130, 3), 4, TODAY).interval == 7
    assert schedule(_card(7, 150, 5), 3, TODAY).interval == 11
    assert schedule(_card(10, 233, 4), 4, TODAY).interval == 23


def test_forgotten_cards_start_again() -> None:
    assert schedule(_card(15, 250, 3), 2, TODAY) == Card("k1", "el libro", "the book", date(2024, 5, 31), 1, 230, 0)
    assert schedule(_card(40, 180, 6), 0, TODAY) == Card("k1", "el libro", "the book", date(2024, 5, 31), 1, 160, 0)


def test_ease_follows_the_grade() -> None:
    assert [schedule(_card(6, 200, 2), grade, TODAY).ease for grade in range(6)] == [180, 180, 180, 185, 200, 215]
    assert schedule(_card(6, 200, 2), 3, TODAY).reps == 3


def test_ease_stays_within_its_limits() -> None:
    assert schedule(_card(6, 140, 2), 3, TODAY).ease == 130
    assert schedule(_card(6, 130, 2), 1, TODAY).ease == 130
    assert schedule(_card(6, 295, 2), 5, TODAY).ease == 300
    assert schedule(_card(6, 300, 2), 5, TODAY).ease == 300


def test_invalid_grades_rejected() -> None:
    for bad in (-1, 6, 2.5):
        with pytest.raises(ValueError):
            schedule(_card(), bad, TODAY)
''')

_STUDY_HIDDEN_STORE = _src(r'''
"""Acceptance tests for saving and loading decks."""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

import pytest

from cards import Card
from deck_store import load_deck, save_deck

DECK = [
    Card("w2", "la ventana", "the window", date(2024, 4, 9), 6, 235, 2),
    Card("w1", "la puerta", "the door"),
    Card("w3", "el techo", "the roof", date(2024, 4, 2), 1, 250, 1),
]


def test_missing_file_is_an_empty_deck(tmp_path: Path) -> None:
    assert load_deck(str(tmp_path / "nothing.csv")) == []


def test_round_trip_keeps_order_and_types(tmp_path: Path) -> None:
    path = str(tmp_path / "deck.csv")
    save_deck(path, DECK)
    loaded = load_deck(path)
    assert loaded == DECK
    assert loaded[1].due is None and isinstance(loaded[0].due, date)
    assert all(type(value) is int for card in loaded for value in (card.interval, card.ease, card.reps))


def test_file_has_a_header_and_iso_dates(tmp_path: Path) -> None:
    path = tmp_path / "deck.csv"
    save_deck(str(path), DECK)
    with open(path, encoding="utf-8", newline="") as handle:
        rows = [row for row in csv.reader(handle) if row]
    assert rows == [
        ["card_id", "front", "back", "due", "interval", "ease", "reps"],
        ["w2", "la ventana", "the window", "2024-04-09", "6", "235", "2"],
        ["w1", "la puerta", "the door", "", "0", "250", "0"],
        ["w3", "el techo", "the roof", "2024-04-02", "1", "250", "1"],
    ]


def test_commas_quotes_and_line_breaks_survive(tmp_path: Path) -> None:
    path = str(tmp_path / "deck.csv")
    tricky = [Card("q1", 'say "hello", please', "line one\nline two"), Card("q2", "a,b,,c", '""')]
    save_deck(path, tricky)
    assert load_deck(path) == tricky


def test_duplicate_ids_rejected_without_writing(tmp_path: Path) -> None:
    path = tmp_path / "deck.csv"
    save_deck(str(path), DECK)
    before = path.read_bytes()
    with pytest.raises(ValueError):
        save_deck(str(path), [Card("x", "a", "b"), Card("x", "c", "d")])
    assert path.read_bytes() == before
    fresh = tmp_path / "fresh.csv"
    with pytest.raises(ValueError):
        save_deck(str(fresh), [Card("x", "a", "b"), Card("x", "c", "d")])
    assert not fresh.exists()


def test_saving_replaces_the_previous_deck(tmp_path: Path) -> None:
    path = str(tmp_path / "deck.csv")
    save_deck(path, DECK)
    save_deck(path, DECK[1:2])
    assert load_deck(path) == DECK[1:2]
''')

_STUDY_HIDDEN_QUEUE = _src(r'''
"""Acceptance tests for the daily study queue."""

from __future__ import annotations

from datetime import date

import pytest

from cards import Card
from daily_queue import build_queue, queue_stats

TODAY = date(2024, 3, 10)


def _due(card_id: str, day: int) -> Card:
    return Card(card_id, f"front {card_id}", f"back {card_id}", date(2024, 3, day), 3, 250, 2)


def _new(card_id: str) -> Card:
    return Card(card_id, f"front {card_id}", f"back {card_id}")


def _ids(cards: list[Card]) -> list[str]:
    return [card.card_id for card in cards]


def test_most_overdue_cards_first_then_by_id() -> None:
    cards = [_due("b", 9), _due("c", 2), _due("a", 9), _due("d", 10)]
    assert _ids(build_queue(cards, TODAY)) == ["c", "a", "b", "d"]


def test_new_cards_follow_in_deck_order_up_to_the_limit() -> None:
    cards = [_new("n3"), _due("d1", 5), _new("n1"), _new("n2")]
    assert _ids(build_queue(cards, TODAY, new_limit=2)) == ["d1", "n3", "n1"]
    assert _ids(build_queue(cards, TODAY)) == ["d1", "n3", "n1", "n2"]
    many = [_new(f"n{index:02d}") for index in range(12)]
    assert _ids(build_queue(many, TODAY)) == [f"n{index:02d}" for index in range(10)]


def test_cards_due_later_are_left_out() -> None:
    cards = [_due("later", 11), _due("today", 10), _new("n1")]
    assert _ids(build_queue(cards, TODAY)) == ["today", "n1"]


def test_zero_and_negative_new_limits() -> None:
    cards = [_new("n1"), _due("d1", 1)]
    assert _ids(build_queue(cards, TODAY, new_limit=0)) == ["d1"]
    with pytest.raises(ValueError):
        build_queue(cards, TODAY, new_limit=-1)


def test_stats_count_the_whole_deck() -> None:
    cards = [_new(f"n{index}") for index in range(12)] + [_due("d1", 1), _due("d2", 10), _due("l1", 20)]
    assert queue_stats(cards, TODAY) == {"due": 2, "new": 12, "later": 1}
    assert queue_stats([], TODAY) == {"due": 0, "new": 0, "later": 0}
''')

_STUDY_HIDDEN_SESSION = _src(r'''
"""Acceptance tests for daily study sessions."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from cards import Card
from deck_store import load_deck, save_deck
from study import StudySession

DAY1 = date(2024, 3, 1)


def _deck(tmp_path: Path, cards: list[Card]) -> str:
    path = str(tmp_path / "deck.csv")
    save_deck(path, cards)
    return path


def test_session_follows_the_daily_queue(tmp_path: Path) -> None:
    cards = [
        Card("n1", "uno", "one"),
        Card("d2", "dos", "two", date(2024, 3, 1), 1, 250, 1),
        Card("l1", "tres", "three", date(2024, 3, 5), 6, 250, 2),
        Card("n2", "cuatro", "four"),
        Card("d1", "cinco", "five", date(2024, 2, 20), 6, 250, 2),
    ]
    session = StudySession(_deck(tmp_path, cards), DAY1, new_limit=1)
    seen = []
    for _ in range(10):
        if session.current() is None:
            break
        seen.append(session.current().card_id)
        session.answer(4)
    assert seen == ["d1", "d2", "n1"]


def test_answers_are_saved_in_deck_order_after_each_answer(tmp_path: Path) -> None:
    cards = [Card("a", "rojo", "red"), Card("b", "azul", "blue", date(2024, 2, 29), 6, 250, 2)]
    path = _deck(tmp_path, cards)
    session = StudySession(path, DAY1)
    updated = session.answer(5)
    assert updated == Card("b", "azul", "blue", date(2024, 3, 16), 15, 265, 3)
    assert load_deck(path) == [cards[0], updated]
    session.answer(3)
    assert load_deck(path) == [Card("a", "rojo", "red", date(2024, 3, 2), 1, 235, 1), updated]


def test_forgotten_cards_return_later_in_the_session(tmp_path: Path) -> None:
    session = StudySession(_deck(tmp_path, [Card("a", "verde", "green"), Card("b", "negro", "black")]), DAY1)
    first = session.answer(1)
    assert first == Card("a", "verde", "green", date(2024, 3, 2), 1, 230, 0)
    assert session.current().card_id == "b"
    session.answer(4)
    assert session.current() == first
    assert session.answer(4) == Card("a", "verde", "green", date(2024, 3, 2), 1, 230, 1)
    assert session.current() is None


def test_summary_counts_answers(tmp_path: Path) -> None:
    cards = [Card("a", "sol", "sun"), Card("b", "luna", "moon"), Card("c", "mar", "sea")]
    session = StudySession(_deck(tmp_path, cards), DAY1)
    assert session.summary() == {"answered": 0, "remembered": 0, "forgotten": 0, "remaining": 3}
    session.answer(0)
    session.answer(5)
    assert session.summary() == {"answered": 2, "remembered": 1, "forgotten": 1, "remaining": 2}


def test_finished_session_rejects_more_answers(tmp_path: Path) -> None:
    session = StudySession(_deck(tmp_path, [Card("a", "pan", "bread")]), DAY1)
    session.answer(3)
    assert session.current() is None
    with pytest.raises(RuntimeError):
        session.answer(4)


def test_invalid_grade_changes_nothing(tmp_path: Path) -> None:
    cards = [Card("a", "agua", "water"), Card("b", "leche", "milk")]
    path = _deck(tmp_path, cards)
    before = Path(path).read_bytes()
    session = StudySession(path, DAY1)
    with pytest.raises(ValueError):
        session.answer(7)
    assert session.current() == cards[0]
    assert session.summary() == {"answered": 0, "remembered": 0, "forgotten": 0, "remaining": 2}
    assert Path(path).read_bytes() == before


def test_missing_deck_gives_an_empty_session(tmp_path: Path) -> None:
    session = StudySession(str(tmp_path / "none.csv"), DAY1)
    assert session.current() is None
    assert session.summary() == {"answered": 0, "remembered": 0, "forgotten": 0, "remaining": 0}
    with pytest.raises(RuntimeError):
        session.answer(5)


def test_next_session_uses_the_saved_schedule(tmp_path: Path) -> None:
    path = _deck(tmp_path, [Card("a", "casa", "house"), Card("b", "perro", "dog"), Card("c", "gato", "cat")])
    first = StudySession(path, DAY1, new_limit=2)
    for grade in (4, 2, 5):
        first.answer(grade)
    assert first.current() is None
    second = StudySession(path, date(2024, 3, 2), new_limit=2)
    assert second.current() == Card("a", "casa", "house", date(2024, 3, 2), 1, 250, 1)
    assert second.summary()["remaining"] == 3
''')


def _ho3_b() -> TaskFixture:
    return TaskFixture(
        id="HO3-B",
        split=SPLIT_HELDOUT,
        category=CATEGORY_DECOMPOSABLE,
        title="Spaced-repetition reviews for vocabulary flashcards",
        request=_STUDY_REQUEST,
        files={
            "cards.py": _STUDY_CARDS,
            "review_rules.py": _STUDY_RULES_STUB,
            "deck_store.py": _STUDY_STORE_STUB,
            "daily_queue.py": _STUDY_QUEUE_STUB,
            "study.py": _STUDY_BASE,
            "test_study_smoke.py": _STUDY_PUBLIC_TEST,
        },
        public_test_paths=("test_study_smoke.py",),
        protected_paths=("cards.py",),
        hidden_tests={
            "test_hidden_review_rules.py": _STUDY_HIDDEN_RULES,
            "test_hidden_deck_store.py": _STUDY_HIDDEN_STORE,
            "test_hidden_daily_queue.py": _STUDY_HIDDEN_QUEUE,
            "test_hidden_study.py": _STUDY_HIDDEN_SESSION,
        },
        reference_files={
            "review_rules.py": _STUDY_RULES_REF,
            "deck_store.py": _STUDY_STORE_REF,
            "daily_queue.py": _STUDY_QUEUE_REF,
            "study.py": _STUDY_REF,
        },
        component_files=("review_rules.py", "deck_store.py", "daily_queue.py"),
        integration_files=("study.py",),
        notes=(
            "Decomposable, stateful shape (unlike HO3-A's pure text pipeline): a class-based integration with "
            "file persistence and date arithmetic. review_rules (pure scheduling over the protected cards.Card with "
            "integer ease percent), deck_store (csv persistence; duplicate ids rejected before the file is opened) "
            "and daily_queue (queue order and counts) are independent and import only cards.py; study.StudySession "
            "is the only module that imports them. Baseline: component stubs raise NotImplementedError and "
            "StudySession shows every card with a naive comma split and never saves. Hidden tests pin half-up "
            "interval rounding (Python's round() gives 6 for 6.5 and 10 for 10.5), the interval using the old ease, "
            "the ease limits, csv round trips with commas, quotes and line breaks, overdue ordering, the new-card "
            "limit, re-queueing of forgotten cards as their updated version and saving after every answer. Hidden "
            "study tests use save_deck/load_deck for setup and checks."
        ),
    )


# ----------------------------------------------------------------------------------------------------------------
# HO3-C: medication reminders at the wrong time (debugging)
# ----------------------------------------------------------------------------------------------------------------

_DOSES_REQUEST = _paragraphs(
    """
    Patients outside the UTC time zone get their medication reminders at the wrong time. A patient in Cairo (UTC+2)
    who takes a tablet at 08:00 is reminded at 12:00 local time, four hours late, and a patient in New York (UTC-5)
    gets the 08:00 reminder at 22:00 the evening before. Patients on UTC time are reminded correctly, and the
    "My schedule" screen shows every patient the right local times. Please find the cause and fix it.
    """,
    """
    How it should work: a patient's time zone is stored as `offset_minutes`, the offset in minutes east of UTC (120
    for UTC+2, -300 for UTC-5, 330 for UTC+5:30); valid offsets run from -720 to 840 and any other offset raises
    `ValueError`. Times of day are minutes after midnight (0 to 1439). `dose_times.parse_times(text)` reads the dose
    times a patient typed: comma-separated 24-hour times written `H:MM` or `HH:MM`, with optional spaces around each
    entry. It returns local minutes after midnight, sorted and without duplicates, and anything else (including an
    empty entry) raises `ValueError`. The reminder server works in UTC: `dose_times.plan_doses(text,
    offset_minutes)` returns the same doses as sorted UTC minutes after midnight. 08:00 in Cairo is 06:00 UTC
    (360), 08:00 in New York is 13:00 UTC (780), and times wrap around midnight, so 01:00 in Cairo is 23:00 UTC
    (1380) on the day before.
    """,
    """
    `reminders.minutes_until_next(utc_doses, now_utc)` is the number of minutes from `now_utc` until the next dose
    (0 when a dose is due right now), wrapping past midnight to the first dose of the next day; an empty dose list
    raises `ValueError`. `reminders.due_between(utc_doses, last_run_utc, now_utc)` returns the doses after
    `last_run_utc` and up to and including `now_utc`, in the order they fall; the window may span midnight, and
    equal start and end times give an empty window. Both raise `ValueError` for a time of day outside 0 to 1439.
    """,
    """
    The "My schedule" screen must keep showing local times. `schedule_view.local_label(utc_minute, offset_minutes)`
    is the patient's local clock time as `HH:MM` for a dose stored in UTC (360 in Cairo is `08:00`, 1380 in Cairo
    is `01:00` and 780 in New York is `08:00`), and `schedule_view.schedule_lines(utc_doses, offset_minutes)` lists
    those labels, earliest local time first. Both raise `ValueError` for an invalid offset or a UTC time outside 0
    to 1439.
    """,
)

_DOSES_TIMES_BASE = _src(r'''
"""Dose times typed by the patient, converted to UTC for the reminder server."""

from __future__ import annotations

import re

MINUTES_PER_DAY = 24 * 60
MIN_OFFSET, MAX_OFFSET = -12 * 60, 14 * 60
_TIME = re.compile(r"(\d{1,2}):(\d{2})")


def check_offset(offset_minutes: int) -> int:
    """UTC offsets are minutes east of UTC, from UTC-12:00 to UTC+14:00."""
    if not MIN_OFFSET <= offset_minutes <= MAX_OFFSET:
        raise ValueError(f"UTC offset out of range: {offset_minutes}")
    return offset_minutes


def parse_times(text: str) -> list[int]:
    """Comma-separated local times 'H:MM' or 'HH:MM' -> sorted minutes after midnight, without duplicates."""
    minutes: set[int] = set()
    for entry in text.split(","):
        found = _TIME.fullmatch(entry.strip())
        if found is None or int(found[1]) > 23 or int(found[2]) > 59:
            raise ValueError(f"not a dose time: {entry.strip()!r}")
        minutes.add(int(found[1]) * 60 + int(found[2]))
    return sorted(minutes)


def _to_utc(local_minute: int, offset_minutes: int) -> int:
    return (local_minute + offset_minutes) % MINUTES_PER_DAY


def plan_doses(text: str, offset_minutes: int) -> list[int]:
    """The patient's dose times as sorted UTC minutes after midnight, for the reminder server."""
    check_offset(offset_minutes)
    return sorted(_to_utc(minute, offset_minutes) for minute in parse_times(text))
''')

_DOSES_TIMES_REF = _DOSES_TIMES_BASE.replace(
    "return (local_minute + offset_minutes) % MINUTES_PER_DAY",
    "return (local_minute - offset_minutes) % MINUTES_PER_DAY",
)

_DOSES_REMINDERS = _src(r'''
"""Reminder server: decides when to send dose reminders. Every time here is UTC minutes after midnight."""

from __future__ import annotations

MINUTES_PER_DAY = 24 * 60


def _check_minute(minute: int) -> int:
    if not 0 <= minute < MINUTES_PER_DAY:
        raise ValueError(f"time of day out of range: {minute}")
    return minute


def minutes_until_next(utc_doses: list[int], now_utc: int) -> int:
    """Minutes from `now_utc` until the next dose (0 when one is due now), wrapping past midnight."""
    _check_minute(now_utc)
    if not utc_doses:
        raise ValueError("no doses planned")
    return min((dose - now_utc) % MINUTES_PER_DAY for dose in utc_doses)


def due_between(utc_doses: list[int], last_run_utc: int, now_utc: int) -> list[int]:
    """Doses after `last_run_utc` up to and including `now_utc`, in the order they fall (may span midnight)."""
    _check_minute(last_run_utc)
    _check_minute(now_utc)
    span = (now_utc - last_run_utc) % MINUTES_PER_DAY
    due = [dose for dose in utc_doses if 0 < (dose - last_run_utc) % MINUTES_PER_DAY <= span]
    return sorted(due, key=lambda dose: (dose - last_run_utc) % MINUTES_PER_DAY)
''')

_DOSES_VIEW_BASE = _src(r'''
"""The patient's "My schedule" screen: dose times shown in the patient's local time."""

from __future__ import annotations

from dose_times import MINUTES_PER_DAY, check_offset


def local_label(utc_minute: int, offset_minutes: int) -> str:
    """The local clock time 'HH:MM' of a dose stored as UTC minutes after midnight."""
    check_offset(offset_minutes)
    if not 0 <= utc_minute < MINUTES_PER_DAY:
        raise ValueError(f"time of day out of range: {utc_minute}")
    local = (utc_minute - offset_minutes) % MINUTES_PER_DAY
    return f"{local // 60:02d}:{local % 60:02d}"


def schedule_lines(utc_doses: list[int], offset_minutes: int) -> list[str]:
    """The day's doses as local 'HH:MM' labels, earliest local time first."""
    check_offset(offset_minutes)
    return sorted(local_label(minute, offset_minutes) for minute in utc_doses)
''')

_DOSES_VIEW_REF = _DOSES_VIEW_BASE.replace(
    "local = (utc_minute - offset_minutes) % MINUTES_PER_DAY",
    "local = (utc_minute + offset_minutes) % MINUTES_PER_DAY",
)

_DOSES_PUBLIC_TEST = _src(r'''
"""Checks for dose reminders and the schedule screen."""

from __future__ import annotations

from dose_times import plan_doses
from reminders import minutes_until_next
from schedule_view import schedule_lines


def test_cairo_patient_is_reminded_at_eight_local_time() -> None:
    doses = plan_doses("08:00", 120)
    assert minutes_until_next(doses, now_utc=5 * 60) == 60


def test_schedule_screen_shows_local_times() -> None:
    assert schedule_lines(plan_doses("20:30, 8:00", 120), 120) == ["08:00", "20:30"]
''')

_DOSES_HIDDEN = _src(r'''
"""Acceptance and regression tests for dose reminders across time zones."""

from __future__ import annotations

import pytest

from dose_times import parse_times, plan_doses
from reminders import due_between, minutes_until_next
from schedule_view import local_label, schedule_lines


def test_typed_times_are_sorted_without_duplicates() -> None:
    assert parse_times("20:30, 8:00,08:00 , 13:05") == [480, 785, 1230]
    assert parse_times("0:00") == [0]
    assert parse_times(" 23:59 ") == [1439]


def test_badly_typed_times_are_rejected() -> None:
    for bad in ("24:00", "7:60", "8", "8:5", "ab:cd", "", "8:00,", "-1:00", "8:00;9:00"):
        with pytest.raises(ValueError):
            parse_times(bad)


def test_doses_east_of_utc_are_earlier_in_utc() -> None:
    assert plan_doses("08:00, 20:30", 120) == [360, 1110]
    assert plan_doses("08:00", 330) == [150]
    assert plan_doses("08:00", 840) == [1080]


def test_doses_west_of_utc_are_later_in_utc() -> None:
    assert plan_doses("08:00", -300) == [780]
    assert plan_doses("22:00", -300) == [180]
    assert plan_doses("06:15", -720) == [1095]


def test_doses_wrap_around_midnight() -> None:
    assert plan_doses("01:00", 120) == [1380]
    assert plan_doses("23:30, 00:15", 60) == [1350, 1395]
    assert plan_doses("23:30, 0:15", -60) == [30, 75]


def test_utc_patients_keep_their_times() -> None:
    assert plan_doses("08:00, 20:30", 0) == [480, 1230]


def test_out_of_range_offsets_and_minutes_rejected() -> None:
    with pytest.raises(ValueError):
        plan_doses("08:00", 841)
    with pytest.raises(ValueError):
        plan_doses("08:00", -721)
    with pytest.raises(ValueError):
        local_label(0, 900)
    with pytest.raises(ValueError):
        schedule_lines([0], -800)
    for minute in (1440, -1):
        with pytest.raises(ValueError):
            local_label(minute, 0)


def test_new_york_patient_hears_about_the_next_dose_in_time() -> None:
    doses = plan_doses("08:00, 21:00", -300)
    assert doses == [120, 780]
    assert minutes_until_next(doses, 12 * 60) == 60
    assert minutes_until_next(doses, 781) == 779


def test_minutes_until_next_in_utc() -> None:
    assert minutes_until_next([60, 600], 1400) == 100
    assert minutes_until_next([60, 600], 600) == 0
    assert minutes_until_next([60, 600], 601) == 899
    with pytest.raises(ValueError):
        minutes_until_next([], 0)
    for now in (1440, -1):
        with pytest.raises(ValueError):
            minutes_until_next([60], now)


def test_due_between_windows_in_utc() -> None:
    assert due_between([60, 600, 1430], 1400, 70) == [1430, 60]
    assert due_between([600], 600, 610) == []
    assert due_between([600], 590, 600) == [600]
    assert due_between([600], 300, 300) == []
    assert due_between([0, 1439], 1439, 0) == [0]
    with pytest.raises(ValueError):
        due_between([1], 0, 1440)
    with pytest.raises(ValueError):
        due_between([1], -5, 3)


def test_reminder_job_sends_cairo_doses_at_local_dose_times() -> None:
    doses = plan_doses("08:00, 20:30", 120)
    assert due_between(doses, 350, 365) == [360]
    assert due_between(doses, 1100, 1110) == [1110]
    assert due_between(doses, 590, 610) == []


def test_local_labels_for_stored_utc_times() -> None:
    assert local_label(360, 120) == "08:00"
    assert local_label(1380, 120) == "01:00"
    assert local_label(780, -300) == "08:00"
    assert local_label(150, 330) == "08:00"
    assert local_label(1080, 840) == "08:00"
    assert local_label(0, 0) == "00:00"
    assert local_label(1439, 0) == "23:59"


def test_schedule_lines_are_in_local_order() -> None:
    assert schedule_lines([1380, 360], 120) == ["01:00", "08:00"]
    assert schedule_lines([120, 780], -300) == ["08:00", "21:00"]
    assert schedule_lines([], 60) == []


def test_schedule_screen_round_trip_for_many_time_zones() -> None:
    for offset in (-720, -300, 0, 120, 330, 840):
        assert schedule_lines(plan_doses("06:45, 23:10, 0:05", offset), offset) == ["00:05", "06:45", "23:10"]
''')


def _ho3_c() -> TaskFixture:
    return TaskFixture(
        id="HO3-C",
        split=SPLIT_HELDOUT,
        category=CATEGORY_DEBUGGING,
        title="Medication reminders arrive at the wrong time",
        request=_DOSES_REQUEST,
        files={
            "dose_times.py": _DOSES_TIMES_BASE,
            "reminders.py": _DOSES_REMINDERS,
            "schedule_view.py": _DOSES_VIEW_BASE,
            "test_reminders.py": _DOSES_PUBLIC_TEST,
        },
        public_test_paths=("test_reminders.py",),
        hidden_tests={"test_hidden_dose_reminders.py": _DOSES_HIDDEN},
        reference_files={"dose_times.py": _DOSES_TIMES_REF, "schedule_view.py": _DOSES_VIEW_REF},
        notes=(
            "Debugging. Symptom: reminders fire at the wrong time for patients outside UTC (reminders.py is correct "
            "and stays unchanged). Root cause: dose_times._to_utc adds the UTC offset instead of subtracting it. "
            "schedule_view.local_label subtracts the offset instead of adding it, which cancels the first error on "
            "the 'My schedule' screen, so fixing only dose_times breaks the public schedule test and fixing only "
            "schedule_view breaks both public tests. Hidden tests construct UTC values directly for the reminder "
            "and label functions, and check wrap-around midnight, half-hour and extreme offsets and the unchanged "
            "parser. Reference: subtract in dose_times._to_utc and add in schedule_view.local_label. The request "
            "names neither _to_utc nor the sign of either conversion."
        ),
    )


# ----------------------------------------------------------------------------------------------------------------
# HO3-CONTROL: compact page links (control)
# ----------------------------------------------------------------------------------------------------------------

_PAGER_REQUEST = _paragraphs(
    """
    Long threads on our forum have hundreds of pages, and the navigation bar under each page overflows because
    `pager.page_links(current, total_pages)` lists every page. Please add a window option; the signature becomes
    `page_links(current, total_pages, window=None)`. Without a window (or with `None`) it must keep returning every
    page from 1 to `total_pages`, exactly as today. With `window=n` it returns the first page, the last page and
    the pages from `current - n` to `current + n` that exist, in ascending order without repeats, and puts `None`
    wherever pages are left out (the navigation bar shows `...` there); when only a single page would be left out,
    that page is shown instead of `None`. For example `page_links(10, 20, window=2)` is
    `[1, None, 8, 9, 10, 11, 12, None, 20]` and `page_links(4, 20, window=1)` is `[1, 2, 3, 4, 5, None, 20]`. A
    negative window raises `ValueError`, and a `current` page that does not exist keeps raising `ValueError` as it
    does now. The other helpers in `pager.py` (`page_count` and `page_items`) must keep working exactly as they do
    now.
    """,
)

_PAGER_BASE = _src(r'''
"""Page navigation for long forum threads."""

from __future__ import annotations


def page_count(total_items: int, per_page: int = 20) -> int:
    """Number of pages for `total_items` posts; an empty thread still has one page."""
    if total_items < 0 or per_page < 1:
        raise ValueError("total_items must be >= 0 and per_page >= 1")
    return max(1, -(-total_items // per_page))


def page_items(items: list, page: int, per_page: int = 20) -> list:
    """The items shown on the 1-based `page`."""
    if not 1 <= page <= page_count(len(items), per_page):
        raise ValueError(f"page {page} does not exist")
    start = (page - 1) * per_page
    return items[start:start + per_page]


def page_links(current: int, total_pages: int) -> list[int]:
    """Page numbers for the navigation bar: every page from 1 to `total_pages`."""
    if total_pages < 1 or not 1 <= current <= total_pages:
        raise ValueError(f"page {current} of {total_pages} does not exist")
    return list(range(1, total_pages + 1))
''')

_PAGER_REF = _src(r'''
"""Page navigation for long forum threads."""

from __future__ import annotations


def page_count(total_items: int, per_page: int = 20) -> int:
    """Number of pages for `total_items` posts; an empty thread still has one page."""
    if total_items < 0 or per_page < 1:
        raise ValueError("total_items must be >= 0 and per_page >= 1")
    return max(1, -(-total_items // per_page))


def page_items(items: list, page: int, per_page: int = 20) -> list:
    """The items shown on the 1-based `page`."""
    if not 1 <= page <= page_count(len(items), per_page):
        raise ValueError(f"page {page} does not exist")
    start = (page - 1) * per_page
    return items[start:start + per_page]


def page_links(current: int, total_pages: int, window: int | None = None) -> list[int | None]:
    """Page numbers for the navigation bar.

    With `window`, only the first and last pages and the pages within `window` of `current` are listed; `None`
    marks left-out pages, and a single left-out page is listed instead.
    """
    if total_pages < 1 or not 1 <= current <= total_pages:
        raise ValueError(f"page {current} of {total_pages} does not exist")
    if window is None:
        return list(range(1, total_pages + 1))
    if window < 0:
        raise ValueError(f"window must be >= 0, got {window}")
    near = range(max(1, current - window), min(total_pages, current + window) + 1)
    links: list[int | None] = []
    previous = 0
    for page in sorted({1, total_pages, *near}):
        if page - previous == 2:
            links.append(page - 1)
        elif page - previous > 2:
            links.append(None)
        links.append(page)
        previous = page
    return links
''')

_PAGER_PUBLIC_TEST = _src(r'''
"""Checks for forum page navigation."""

from __future__ import annotations

from pager import page_count, page_links


def test_page_count_rounds_up() -> None:
    assert page_count(41, per_page=20) == 3


def test_links_list_every_page_by_default() -> None:
    assert page_links(2, 4) == [1, 2, 3, 4]


def test_window_collapses_distant_pages() -> None:
    assert page_links(10, 20, window=2) == [1, None, 8, 9, 10, 11, 12, None, 20]
''')

_PAGER_HIDDEN = _src(r'''
"""Acceptance tests for windowed page links."""

from __future__ import annotations

import pytest

from pager import page_count, page_items, page_links


def test_links_without_a_window_are_unchanged() -> None:
    assert page_links(1, 1) == [1]
    assert page_links(3, 5) == [1, 2, 3, 4, 5]
    assert page_links(7, 7) == list(range(1, 8))


def test_explicit_none_lists_every_page() -> None:
    assert page_links(3, 5, window=None) == [1, 2, 3, 4, 5]
    assert page_links(1, 30, None) == list(range(1, 31))


def test_window_around_a_middle_page() -> None:
    assert page_links(10, 20, window=2) == [1, None, 8, 9, 10, 11, 12, None, 20]
    assert page_links(50, 100, window=1) == [1, None, 49, 50, 51, None, 100]


def test_window_at_the_first_and_last_pages() -> None:
    assert page_links(1, 20, window=2) == [1, 2, 3, None, 20]
    assert page_links(20, 20, window=2) == [1, None, 18, 19, 20]
    assert page_links(2, 20, window=1) == [1, 2, 3, None, 20]
    assert page_links(19, 20, window=1) == [1, None, 18, 19, 20]


def test_a_single_left_out_page_is_shown() -> None:
    assert page_links(4, 20, window=1) == [1, 2, 3, 4, 5, None, 20]
    assert page_links(17, 20, window=1) == [1, None, 16, 17, 18, 19, 20]
    assert page_links(5, 9, window=2) == [1, 2, 3, 4, 5, 6, 7, 8, 9]
    assert page_links(5, 9, window=1) == [1, None, 4, 5, 6, None, 9]


def test_window_of_zero() -> None:
    assert page_links(5, 9, window=0) == [1, None, 5, None, 9]
    assert page_links(1, 9, window=0) == [1, None, 9]
    assert page_links(9, 9, window=0) == [1, None, 9]
    assert page_links(3, 9, window=0) == [1, 2, 3, None, 9]
    assert page_links(2, 3, window=0) == [1, 2, 3]


def test_wide_windows_list_every_page() -> None:
    assert page_links(3, 5, window=10) == [1, 2, 3, 4, 5]
    assert page_links(1, 1, window=3) == [1]
    assert page_links(1, 2, window=0) == [1, 2]


def test_negative_window_rejected() -> None:
    with pytest.raises(ValueError):
        page_links(3, 9, window=-1)


def test_pages_that_do_not_exist_are_still_rejected() -> None:
    for current, total in ((0, 5), (6, 5), (1, 0)):
        with pytest.raises(ValueError):
            page_links(current, total)


def test_windowed_links_are_well_formed() -> None:
    for total in range(1, 16):
        for current in range(1, total + 1):
            for window in range(0, 5):
                links = page_links(current, total, window=window)
                numbers = [page for page in links if page is not None]
                near = set(range(max(1, current - window), min(total, current + window) + 1))
                assert links[0] == 1 and links[-1] == total
                assert numbers == sorted(set(numbers))
                assert near | {1, total} <= set(numbers)
                for page in set(numbers) - near - {1, total}:
                    assert page - 1 in numbers and page + 1 in numbers
                for before, item, after in zip(links, links[1:], links[2:]):
                    if item is None:
                        assert before is not None and after is not None and after - before >= 3
                for before, after in zip(links, links[1:]):
                    if before is not None and after is not None:
                        assert after - before == 1


def test_other_helpers_are_unchanged() -> None:
    assert [page_count(0), page_count(40), page_count(41), page_count(5, per_page=2)] == [1, 2, 3, 3]
    for args in ((-1,), (10, 0)):
        with pytest.raises(ValueError):
            page_count(*args)
    posts = list(range(45))
    assert page_items(posts, 3) == [40, 41, 42, 43, 44]
    assert page_items(posts, 1, per_page=10) == list(range(10))
    assert page_items([], 1) == []
    for page in (0, 4):
        with pytest.raises(ValueError):
            page_items(posts, page)
''')


def _ho3_control() -> TaskFixture:
    return TaskFixture(
        id="HO3-CONTROL",
        split=SPLIT_HELDOUT,
        category=CATEGORY_CONTROL,
        title="Compact page links for long forum threads",
        request=_PAGER_REQUEST,
        files={"pager.py": _PAGER_BASE, "test_pager.py": _PAGER_PUBLIC_TEST},
        public_test_paths=("test_pager.py",),
        hidden_tests={"test_hidden_pager.py": _PAGER_HIDDEN},
        reference_files={"pager.py": _PAGER_REF},
        notes=(
            "Control. One optional parameter on pager.page_links in a single small file; one worker clearly "
            "suffices. Hidden tests pin the window rule with None for left-out runs, the single-page gap that is "
            "shown instead of None, window 0, the first and last pages, the ValueError cases and the unchanged "
            "default behaviour of page_links, page_count and page_items."
        ),
    )


# ----------------------------------------------------------------------------------------------------------------
# Public API
# ----------------------------------------------------------------------------------------------------------------


def get_heldout3_fixtures() -> list[TaskFixture]:
    """All third held-out fixtures in a stable order; every call builds fresh objects."""
    return [_ho3_a(), _ho3_b(), _ho3_c(), _ho3_control()]


def get_heldout3_fixture(task_id: str) -> TaskFixture:
    """The third held-out fixture with `task_id`; raises KeyError for unknown ids."""
    for fixture in get_heldout3_fixtures():
        if fixture.id == task_id:
            return fixture
    raise KeyError(f"unknown held-out fixture {task_id!r}; expected one of {HELDOUT3_FIXTURE_IDS}")

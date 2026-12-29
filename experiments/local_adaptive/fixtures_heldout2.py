"""Experiment 8 second held-out task fixtures (split "heldout").

SEALED. Authored independently of the researcher who tunes the pipeline and without reading the first held-out set.
Four small flat-layout repositories:

* ``HO2-A`` (decomposable): four independent components that meet only in one integration function.
* ``HO2-B`` (decomposable, different shape): four independent components behind one stateful integration class.
* ``HO2-C`` (debugging): a user-visible symptom whose correct fix needs coordinated changes in two modules.
* ``HO2-CONTROL`` (control): one new option on one function; a single worker suffices.

Only ``request``, ``files`` and the public tests may reach a model. Hidden tests, reference solutions, component
metadata and notes stay sealed. Every repository is deterministic and uses the standard library only.
"""

from __future__ import annotations

from .types import CATEGORY_CONTROL, CATEGORY_DEBUGGING, CATEGORY_DECOMPOSABLE, SPLIT_HELDOUT, TaskFixture

HELDOUT2_FIXTURE_IDS = ("HO2-A", "HO2-B", "HO2-C", "HO2-CONTROL")


def _src(text: str) -> str:
    """Normalize an embedded file: no leading blank line and exactly one trailing newline."""
    return text.lstrip("\n").rstrip() + "\n"


def _paragraphs(*blocks: str) -> str:
    """Join hand-wrapped paragraphs into single lines separated by blank lines."""
    return "\n\n".join(" ".join(block.split()) for block in blocks)


# ----------------------------------------------------------------------------------------------------------------
# HO2-A (decomposable)
# ----------------------------------------------------------------------------------------------------------------

_SHOP_REQUEST = _paragraphs(
    """
    The shopping list of our meal planner is not usable yet. `shopping.shopping_list` just copies every ingredient
    line of every planned recipe: the same ingredient shows up once per recipe in whatever unit that recipe happened
    to use, amounts are never scaled to the number of people we actually cook for, and things we already have at
    home are still on the list. Please build a proper shopping list with unit conversion, serving scaling, pantry
    stock and readable amounts. `recipes.py` is shared and must not change: it defines
    `Ingredient(name, quantity, unit)` and `Recipe(title, servings, ingredients)`, where `servings` is the number of
    people the recipe is written for and `ingredients` is a tuple of `Ingredient`.
    """,
    """
    `units.to_base(quantity, unit)` converts a recipe quantity into base units and returns `(amount, base)`.
    Volumes become millilitres, base `"ml"`: 1 ml, 1 l = 1000 ml, 1 tsp = 5 ml, 1 tbsp = 15 ml and 1 cup = 240 ml.
    Weights become grams, base `"g"`: 1 g and 1 kg = 1000 g. Counted things use the unit `"pc"` and stay pieces,
    base `"pc"`. Unit names ignore case and surrounding spaces. The amount is the quantity times the factor and is
    not rounded here: half a teaspoon is `(2.5, "ml")`. An unknown unit, or a quantity of 0 or less, raises
    `ValueError`.
    """,
    """
    `scaling.scale_amount(amount, from_servings, to_servings)` turns an amount written for `from_servings` people
    into the amount for `to_servings` people: `amount * to_servings / from_servings`, rounded half up to a whole
    number (an `int`; 2.5 becomes 3 and 4.5 becomes 5) and never less than 1, so a pinch never disappears. A number
    of servings below 1, or an amount of 0 or less, raises `ValueError`.
    """,
    """
    `pantry.Pantry()` is the stock we already have at home, kept in base units and empty at first.
    `add(name, amount, base)` adds stock, `available(name, base)` returns how much is in stock (0 for anything never
    added) and `take(name, amount, base)` removes up to `amount` from the stock and returns how much it actually
    removed, which is less than `amount` when the stock runs out. Names ignore case and surrounding spaces, and the
    same name in another base unit is a different item (milk in `"ml"` is not milk in `"g"`). An amount of 0 or less
    raises `ValueError` in `add` and `take` and changes nothing.
    """,
    """
    `display.format_amount(amount, base)` shows a whole number of base units. Millilitres and grams below 1000 are
    shown as they are (`"250 ml"`, `"999 g"`). From 1000 on they are shown in litres (`"l"`) or kilograms (`"kg"`)
    with at most two decimals, rounded half up, and without trailing zeros: 1000 ml is `"1 l"`, 1500 ml is
    `"1.5 l"`, 1250 g is `"1.25 kg"`, 1335 ml is `"1.34 l"` and 1995 g is `"2 kg"`. Pieces are never converted
    (`"3 pc"`, `"1500 pc"`). An amount below 1, or a base other than `"ml"`, `"g"` and `"pc"`, raises `ValueError`.
    """,
    """
    `shopping.shopping_list(plan, pantry=None)` builds the list for `plan`, a list of `(recipe, servings)` pairs
    meaning "cook this recipe for this many people". Every ingredient is converted with `to_base` and then scaled on
    its own with `scale_amount(amount, recipe.servings, servings)`. The scaled amounts of ingredients with the same
    name (ignoring case and surrounding spaces) and the same base unit are added up over the whole plan; the same
    name in different base units gives separate entries. When a pantry is given, each entry calls `take` once for
    its total, only the rest is bought, entries the pantry covers completely are left out, and the pantry keeps its
    reduced stock. The result is a list of strings `"name: amount"` with the name in lower case and without
    surrounding spaces and the amount from `format_amount`, sorted by name and then by base unit (`"g"` before
    `"ml"` before `"pc"`), for example
    `["egg: 3 pc", "flour: 1.2 kg", "milk: 750 ml"]`. An empty plan gives an empty list, and errors from the unit,
    scaling and display rules propagate.
    """,
)

_SHOP_RECIPES = _src(r'''
"""Shared recipe data model. Do not change this file."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Ingredient:
    """One ingredient line as written in a recipe, e.g. Ingredient("flour", 250, "g")."""

    name: str
    quantity: float
    unit: str


@dataclass(frozen=True)
class Recipe:
    """A recipe written for `servings` people."""

    title: str
    servings: int
    ingredients: tuple[Ingredient, ...] = ()
''')

_SHOP_UNITS_STUB = _src(r'''
"""Unit conversion for recipe quantities."""

from __future__ import annotations


def to_base(quantity: float, unit: str) -> tuple[float, str]:
    """Convert a recipe quantity into base units; returns (amount, base) with base "ml", "g" or "pc"."""
    raise NotImplementedError
''')

_SHOP_SCALING_STUB = _src(r'''
"""Scaling recipe amounts to the number of people we cook for."""

from __future__ import annotations


def scale_amount(amount: float, from_servings: int, to_servings: int) -> int:
    """The amount for `to_servings` people, given the amount written for `from_servings` people."""
    raise NotImplementedError
''')

_SHOP_PANTRY_STUB = _src(r'''
"""What we already have at home."""

from __future__ import annotations


class Pantry:
    """Stock at home in base units ("ml", "g" or "pc")."""

    def add(self, name: str, amount: int, base: str) -> None:
        raise NotImplementedError

    def available(self, name: str, base: str) -> int:
        raise NotImplementedError

    def take(self, name: str, amount: int, base: str) -> int:
        raise NotImplementedError
''')

_SHOP_DISPLAY_STUB = _src(r'''
"""Readable amounts for the shopping list."""

from __future__ import annotations


def format_amount(amount: int, base: str) -> str:
    """Show a whole number of base units, e.g. '250 ml', '1.5 l' or '3 pc'."""
    raise NotImplementedError
''')

_SHOP_SHOPPING_BASE = _src(r'''
"""Shopping list for the weekly meal plan."""

from __future__ import annotations

from pantry import Pantry
from recipes import Recipe


def shopping_list(plan: list[tuple[Recipe, int]], pantry: Pantry | None = None) -> list[str]:
    """Shopping list lines for `plan`, a list of (recipe, servings) pairs. For now: every line as written."""
    lines = []
    for recipe, _servings in plan:
        for ingredient in recipe.ingredients:
            lines.append(f"{ingredient.name}: {ingredient.quantity} {ingredient.unit}")
    return lines
''')

_SHOP_PUBLIC_TEST = _src(r'''
"""Smoke checks for the shopping list."""

from __future__ import annotations

from display import format_amount
from pantry import Pantry
from recipes import Ingredient, Recipe
from scaling import scale_amount
from shopping import shopping_list
from units import to_base


def test_cups_are_converted_to_millilitres() -> None:
    assert to_base(2, "cup") == (480, "ml")


def test_recipe_for_four_halved() -> None:
    assert scale_amount(200, 4, 2) == 100


def test_pantry_gives_out_its_stock() -> None:
    pantry = Pantry()
    pantry.add("flour", 500, "g")
    assert pantry.take("flour", 200, "g") == 200
    assert pantry.available("flour", "g") == 300


def test_large_volumes_are_shown_in_litres() -> None:
    assert format_amount(1500, "ml") == "1.5 l"


def test_shopping_list_for_a_single_recipe() -> None:
    soup = Recipe("Tomato soup", 2, (
        Ingredient("Tomatoes", 800, "g"),
        Ingredient("stock", 0.5, "l"),
        Ingredient("onion", 1, "pc"),
    ))
    assert shopping_list([(soup, 2)]) == ["onion: 1 pc", "stock: 500 ml", "tomatoes: 800 g"]
''')

_SHOP_UNITS_REF = _src(r'''
"""Unit conversion for recipe quantities."""

from __future__ import annotations

# unit -> (factor, base unit)
UNITS: dict[str, tuple[int, str]] = {
    "ml": (1, "ml"),
    "l": (1000, "ml"),
    "tsp": (5, "ml"),
    "tbsp": (15, "ml"),
    "cup": (240, "ml"),
    "g": (1, "g"),
    "kg": (1000, "g"),
    "pc": (1, "pc"),
}


def to_base(quantity: float, unit: str) -> tuple[float, str]:
    """Convert a recipe quantity into base units; returns (amount, base) with base "ml", "g" or "pc"."""
    key = unit.strip().lower()
    if key not in UNITS:
        raise ValueError(f"unknown unit {unit!r}")
    if quantity <= 0:
        raise ValueError(f"quantity must be positive, got {quantity}")
    factor, base = UNITS[key]
    return quantity * factor, base
''')

_SHOP_SCALING_REF = _src(r'''
"""Scaling recipe amounts to the number of people we cook for."""

from __future__ import annotations

import math


def scale_amount(amount: float, from_servings: int, to_servings: int) -> int:
    """The amount for `to_servings` people, rounded half up to a whole number and never below 1."""
    if from_servings < 1 or to_servings < 1:
        raise ValueError(f"servings must be at least 1, got {from_servings} and {to_servings}")
    if amount <= 0:
        raise ValueError(f"amount must be positive, got {amount}")
    return max(1, math.floor(amount * to_servings / from_servings + 0.5))
''')

_SHOP_PANTRY_REF = _src(r'''
"""What we already have at home."""

from __future__ import annotations


class Pantry:
    """Stock at home in base units ("ml", "g" or "pc")."""

    def __init__(self) -> None:
        self._stock: dict[tuple[str, str], int] = {}

    @staticmethod
    def _key(name: str, base: str) -> tuple[str, str]:
        return name.strip().lower(), base

    def add(self, name: str, amount: int, base: str) -> None:
        """Add `amount` to the stock of `name` in `base` units."""
        if amount <= 0:
            raise ValueError(f"amount must be positive, got {amount}")
        key = self._key(name, base)
        self._stock[key] = self._stock.get(key, 0) + amount

    def available(self, name: str, base: str) -> int:
        """How much of `name` is in stock (0 when there is none)."""
        return self._stock.get(self._key(name, base), 0)

    def take(self, name: str, amount: int, base: str) -> int:
        """Remove up to `amount` from the stock and return how much was actually removed."""
        if amount <= 0:
            raise ValueError(f"amount must be positive, got {amount}")
        key = self._key(name, base)
        taken = min(amount, self._stock.get(key, 0))
        if taken:
            self._stock[key] -= taken
        return taken
''')

_SHOP_DISPLAY_REF = _src(r'''
"""Readable amounts for the shopping list."""

from __future__ import annotations

LARGE_UNITS = {"ml": "l", "g": "kg"}


def format_amount(amount: int, base: str) -> str:
    """Show a whole number of base units, e.g. '250 ml', '1.5 l' or '3 pc'."""
    if base not in ("ml", "g", "pc"):
        raise ValueError(f"unknown base unit {base!r}")
    if amount < 1:
        raise ValueError(f"amount must be at least 1, got {amount}")
    if base == "pc" or amount < 1000:
        return f"{amount} {base}"
    hundredths = (amount + 5) // 10  # litres or kilograms in hundredths, rounded half up
    whole, rest = divmod(hundredths, 100)
    number = f"{whole}.{rest:02d}".rstrip("0").rstrip(".")
    return f"{number} {LARGE_UNITS[base]}"
''')

_SHOP_SHOPPING_REF = _src(r'''
"""Shopping list for the weekly meal plan."""

from __future__ import annotations

from display import format_amount
from pantry import Pantry
from recipes import Recipe
from scaling import scale_amount
from units import to_base


def shopping_list(plan: list[tuple[Recipe, int]], pantry: Pantry | None = None) -> list[str]:
    """Lines 'name: amount' for everything `plan` needs that the pantry does not already cover."""
    needed: dict[tuple[str, str], int] = {}
    for recipe, servings in plan:
        for ingredient in recipe.ingredients:
            amount, base = to_base(ingredient.quantity, ingredient.unit)
            key = (ingredient.name.strip().lower(), base)
            needed[key] = needed.get(key, 0) + scale_amount(amount, recipe.servings, servings)
    lines = []
    for (name, base), amount in sorted(needed.items()):
        if pantry is not None:
            amount -= pantry.take(name, amount, base)
        if amount > 0:
            lines.append(f"{name}: {format_amount(amount, base)}")
    return lines
''')

_SHOP_HIDDEN_UNITS = _src(r'''
"""Acceptance tests for unit conversion."""

from __future__ import annotations

import pytest

from units import to_base


def test_volumes_become_millilitres() -> None:
    assert to_base(250, "ml") == (250, "ml")
    assert to_base(2, "l") == (2000, "ml")
    assert to_base(1, "tsp") == (5, "ml")
    assert to_base(3, "tbsp") == (45, "ml")
    assert to_base(2, "cup") == (480, "ml")


def test_weights_and_pieces() -> None:
    assert to_base(200, "g") == (200, "g")
    assert to_base(1.5, "kg") == (1500, "g")
    assert to_base(3, "pc") == (3, "pc")


def test_unit_names_ignore_case_and_spaces() -> None:
    assert to_base(1, " TBSP ") == (15, "ml")
    assert to_base(2, "Kg") == (2000, "g")
    assert to_base(4, "PC ") == (4, "pc")


def test_fractional_quantities_are_not_rounded() -> None:
    assert to_base(0.5, "tsp") == (2.5, "ml")
    assert to_base(0.25, "cup") == (60, "ml")
    assert to_base(0.5, "pc") == (0.5, "pc")


def test_unknown_units_and_non_positive_quantities_rejected() -> None:
    for quantity, unit in ((1, "pinch"), (1, ""), (0, "g"), (-2, "ml")):
        with pytest.raises(ValueError):
            to_base(quantity, unit)
''')

_SHOP_HIDDEN_SCALING = _src(r'''
"""Acceptance tests for serving scaling."""

from __future__ import annotations

import pytest

from scaling import scale_amount


def test_scaling_up_and_down() -> None:
    assert scale_amount(200, 4, 2) == 100
    assert scale_amount(150, 2, 6) == 450
    assert scale_amount(240, 4, 4) == 240


def test_halves_round_up() -> None:
    assert scale_amount(9, 2, 1) == 5
    assert scale_amount(5, 4, 2) == 3
    assert scale_amount(2.5, 4, 4) == 3


def test_other_fractions_round_to_the_nearest_whole_number() -> None:
    assert scale_amount(100, 3, 1) == 33
    assert scale_amount(100, 3, 2) == 67
    assert scale_amount(7, 4, 1) == 2


def test_result_is_never_below_one() -> None:
    assert scale_amount(1, 8, 1) == 1
    assert scale_amount(2.5, 6, 1) == 1


def test_invalid_servings_and_amounts_rejected() -> None:
    for amount, from_servings, to_servings in ((100, 0, 2), (100, 2, 0), (100, -1, 2), (0, 2, 2), (-5, 2, 2)):
        with pytest.raises(ValueError):
            scale_amount(amount, from_servings, to_servings)
''')

_SHOP_HIDDEN_PANTRY = _src(r'''
"""Acceptance tests for the pantry stock."""

from __future__ import annotations

import pytest

from pantry import Pantry


def test_new_pantry_is_empty() -> None:
    pantry = Pantry()
    assert pantry.available("flour", "g") == 0
    assert pantry.take("flour", 100, "g") == 0


def test_stock_accumulates_and_names_ignore_case_and_spaces() -> None:
    pantry = Pantry()
    pantry.add(" Rice ", 500, "g")
    pantry.add("rice", 250, "g")
    assert pantry.available("RICE", "g") == 750
    assert pantry.take("rice ", 200, "g") == 200
    assert pantry.available("Rice", "g") == 550


def test_take_removes_at_most_the_stock() -> None:
    pantry = Pantry()
    pantry.add("milk", 1000, "ml")
    assert pantry.take("milk", 300, "ml") == 300
    assert pantry.available("milk", "ml") == 700
    assert pantry.take("milk", 1000, "ml") == 700
    assert pantry.available("milk", "ml") == 0
    assert pantry.take("milk", 50, "ml") == 0


def test_base_units_are_kept_apart() -> None:
    pantry = Pantry()
    pantry.add("sugar", 200, "g")
    assert pantry.available("sugar", "ml") == 0
    assert pantry.take("sugar", 50, "ml") == 0
    assert pantry.available("sugar", "g") == 200


def test_non_positive_amounts_rejected_without_change() -> None:
    pantry = Pantry()
    pantry.add("oil", 100, "ml")
    for bad in (0, -10):
        with pytest.raises(ValueError):
            pantry.add("oil", bad, "ml")
        with pytest.raises(ValueError):
            pantry.take("oil", bad, "ml")
    assert pantry.available("oil", "ml") == 100
''')

_SHOP_HIDDEN_DISPLAY = _src(r'''
"""Acceptance tests for readable amounts."""

from __future__ import annotations

import pytest

from display import format_amount


def test_small_amounts_in_base_units() -> None:
    assert format_amount(250, "ml") == "250 ml"
    assert format_amount(999, "g") == "999 g"
    assert format_amount(1, "ml") == "1 ml"


def test_large_amounts_in_litres_and_kilograms() -> None:
    assert format_amount(1000, "ml") == "1 l"
    assert format_amount(1500, "ml") == "1.5 l"
    assert format_amount(1250, "g") == "1.25 kg"
    assert format_amount(12000, "g") == "12 kg"


def test_two_decimals_rounded_half_up() -> None:
    assert format_amount(1335, "ml") == "1.34 l"
    assert format_amount(1334, "g") == "1.33 kg"
    assert format_amount(1995, "g") == "2 kg"
    assert format_amount(2005, "ml") == "2.01 l"


def test_pieces_are_never_converted() -> None:
    assert format_amount(3, "pc") == "3 pc"
    assert format_amount(1500, "pc") == "1500 pc"


def test_invalid_amounts_and_bases_rejected() -> None:
    for amount, base in ((0, "g"), (-5, "ml"), (5, "cup"), (5, "kg"), (5, "")):
        with pytest.raises(ValueError):
            format_amount(amount, base)
''')

_SHOP_HIDDEN_SHOPPING = _src(r'''
"""Acceptance tests for the shopping list."""

from __future__ import annotations

import pytest

from pantry import Pantry
from recipes import Ingredient, Recipe
from shopping import shopping_list

PANCAKES = Recipe("Pancakes", 4, (
    Ingredient("Flour", 250, "g"),
    Ingredient("milk", 0.5, "l"),
    Ingredient("Egg", 2, "pc"),
    Ingredient("salt", 0.5, "tsp"),
))
PORRIDGE = Recipe("Porridge", 2, (
    Ingredient("oats", 1, "cup"),
    Ingredient(" Milk ", 2, "cup"),
    Ingredient("sugar", 1, "tbsp"),
))
SPONGE = Recipe("Sponge cake", 8, (
    Ingredient("Sugar", 200, "g"),
    Ingredient("flour", 0.25, "kg"),
    Ingredient("egg", 4, "pc"),
))


def test_scaling_to_more_people() -> None:
    assert shopping_list([(PANCAKES, 6)]) == ["egg: 3 pc", "flour: 375 g", "milk: 750 ml", "salt: 4 ml"]


def test_scaling_down_rounds_half_up_and_keeps_at_least_one() -> None:
    assert shopping_list([(PANCAKES, 1)]) == ["egg: 1 pc", "flour: 63 g", "milk: 125 ml", "salt: 1 ml"]


def test_same_ingredient_is_added_up_across_recipes() -> None:
    assert shopping_list([(PANCAKES, 4), (PORRIDGE, 3)]) == [
        "egg: 2 pc", "flour: 250 g", "milk: 1.22 l", "oats: 360 ml", "salt: 3 ml", "sugar: 23 ml",
    ]


def test_each_ingredient_is_rounded_before_adding() -> None:
    assert shopping_list([(PANCAKES, 4), (PANCAKES, 4)]) == ["egg: 4 pc", "flour: 500 g", "milk: 1 l", "salt: 6 ml"]


def test_same_name_in_other_base_units_stays_separate() -> None:
    assert shopping_list([(PORRIDGE, 2), (SPONGE, 8)]) == [
        "egg: 4 pc", "flour: 250 g", "milk: 480 ml", "oats: 240 ml", "sugar: 200 g", "sugar: 15 ml",
    ]


def test_pantry_stock_is_used_and_reduced() -> None:
    pantry = Pantry()
    pantry.add("flour", 1000, "g")
    pantry.add("MILK", 200, "ml")
    pantry.add("egg", 12, "pc")
    assert shopping_list([(PANCAKES, 6)], pantry) == ["milk: 550 ml", "salt: 4 ml"]
    assert pantry.available("flour", "g") == 625
    assert pantry.available("milk", "ml") == 0
    assert pantry.available("egg", "pc") == 9


def test_pantry_only_covers_matching_base_units() -> None:
    pantry = Pantry()
    pantry.add("sugar", 500, "g")
    pantry.add("oats", 100, "ml")
    assert shopping_list([(PORRIDGE, 2)], pantry=pantry) == ["milk: 480 ml", "oats: 140 ml", "sugar: 15 ml"]
    assert pantry.available("sugar", "g") == 500
    assert pantry.available("oats", "ml") == 0


def test_empty_plans_and_rule_errors() -> None:
    assert shopping_list([]) == []
    assert shopping_list([(Recipe("Water", 1), 4)], Pantry()) == []
    with pytest.raises(ValueError):
        shopping_list([(PANCAKES, 0)])
    with pytest.raises(ValueError):
        shopping_list([(Recipe("Paella", 4, (Ingredient("saffron", 1, "pinch"),)), 4)])
''')


def _ho2_a() -> TaskFixture:
    return TaskFixture(
        id="HO2-A",
        split=SPLIT_HELDOUT,
        category=CATEGORY_DECOMPOSABLE,
        title="Shopping list with unit conversion, serving scaling and pantry stock",
        request=_SHOP_REQUEST,
        files={
            "recipes.py": _SHOP_RECIPES,
            "units.py": _SHOP_UNITS_STUB,
            "scaling.py": _SHOP_SCALING_STUB,
            "pantry.py": _SHOP_PANTRY_STUB,
            "display.py": _SHOP_DISPLAY_STUB,
            "shopping.py": _SHOP_SHOPPING_BASE,
            "test_shopping_smoke.py": _SHOP_PUBLIC_TEST,
        },
        public_test_paths=("test_shopping_smoke.py",),
        protected_paths=("recipes.py",),
        hidden_tests={
            "test_hidden_units.py": _SHOP_HIDDEN_UNITS,
            "test_hidden_scaling.py": _SHOP_HIDDEN_SCALING,
            "test_hidden_pantry.py": _SHOP_HIDDEN_PANTRY,
            "test_hidden_display.py": _SHOP_HIDDEN_DISPLAY,
            "test_hidden_shopping.py": _SHOP_HIDDEN_SHOPPING,
        },
        reference_files={
            "units.py": _SHOP_UNITS_REF,
            "scaling.py": _SHOP_SCALING_REF,
            "pantry.py": _SHOP_PANTRY_REF,
            "display.py": _SHOP_DISPLAY_REF,
            "shopping.py": _SHOP_SHOPPING_REF,
        },
        component_files=("units.py", "scaling.py", "pantry.py", "display.py"),
        integration_files=("shopping.py",),
        notes=(
            "Decomposable. units, scaling, pantry and display are independent (standard library only, no repo "
            "imports) and share nothing but the APIs named in the request; shopping.py is the only module that "
            "imports them, together with the protected recipes model. Baseline: component stubs raise "
            "NotImplementedError and shopping_list copies every ingredient line verbatim. Hidden tests pin half-up "
            "rounding in scaling and display (round(62.5) == 62 and f'{1.335:.2f}' == '1.33' would be wrong), "
            "per-ingredient rounding before amounts are added up, the never-below-one rule, base-unit separation, "
            "sorting and pantry consumption. One hidden test file per component plus one for the integration."
        ),
    )


# ----------------------------------------------------------------------------------------------------------------
# HO2-B (decomposable, stateful integration class)
# ----------------------------------------------------------------------------------------------------------------

_PARCEL_REQUEST = _paragraphs(
    """
    Customers keep phoning us because our parcel tracking is useless: `tracker.ParcelTracker` accepts any tracking
    number, lets parcels jump from registered straight to delivered, shows no expected delivery date and never tells
    the customer anything. Please build proper parcel tracking with validated tracking numbers, a status flow,
    delivery date estimates and customer notices.
    """,
    """
    `tracking_ids.parse_tracking_id(text)` validates a tracking number and returns its canonical form. A tracking
    number is two letters, eight serial digits, one check digit and two letters, such as `RR123456785GB`; spaces
    anywhere and lower-case letters are accepted, so `" rr 1234 5678 5 gb "` gives `"RR123456785GB"`. The check digit
    comes from the eight serial digits: multiply them by the weights 8, 6, 4, 2, 3, 5, 9 and 7, add the products and
    subtract the remainder of the sum divided by 11 from 11; a result of 10 becomes 0 and a result of 11 becomes 5.
    Anything else, such as the wrong length, letters or digits in the wrong place or a wrong check digit, raises
    `ValueError`.
    """,
    """
    `status_flow.next_status(status, event)` returns the status after a scan. A parcel starts as `"registered"`;
    `"pickup"` takes it from registered to `"in_transit"`, `"hub_scan"` keeps it in_transit, `"load_van"` takes it
    from in_transit to `"out_for_delivery"`, `"deliver"` takes it from out_for_delivery to `"delivered"`, `"missed"`
    (nobody was home) takes it from out_for_delivery back to in_transit, and `"return"` takes it from in_transit to
    `"returned"`. Every other combination, including unknown statuses and events and anything after delivered or
    returned, raises `status_flow.InvalidScan`, a subclass of `ValueError`.
    """,
    """
    `delivery_dates.estimate_delivery(ship_date, service, holidays=())` returns the expected delivery date. Dates are
    ISO strings such as `"2026-03-13"`, and `holidays` is a collection of them. The parcel arrives on the n-th working
    day after the ship date, where n is 1 for `"express"`, 3 for `"standard"` and 5 for `"economy"`, working days are
    Monday to Friday except holidays, and the ship date itself never counts, so a standard parcel shipped on Friday
    2026-03-13 arrives on Wednesday 2026-03-18. An unknown service or a date that is not a valid ISO date raises
    `ValueError`.
    """,
    """
    `notices.notice_text(tracking_id, status, eta=None)` is the message the customer gets for a status:
    `"Parcel RR123456785GB has been registered."`, `"Parcel RR123456785GB is on its way, expected 2026-03-18."` for
    in_transit (just `"Parcel RR123456785GB is on its way."` when `eta` is `None`),
    `"Parcel RR123456785GB is out for delivery today."`, `"Parcel RR123456785GB has been delivered."` and
    `"Parcel RR123456785GB is being returned to the sender."`, always with the given tracking number. Only the
    in_transit text uses `eta`; any other status raises `ValueError`.
    """,
    """
    `tracker.ParcelTracker(holidays=())` puts it all together and keeps the parcels in memory.
    `register(tracking_id, ship_date, service)` checks the number with `parse_tracking_id`, works out the expected
    date with `estimate_delivery` and the tracker's holidays, stores the parcel as registered, appends the registered
    notice to the tracker's `notices` list and returns the canonical number. Registering a number that is already
    registered, in any spelling, raises `ValueError`; whenever registration fails, nothing is stored and no notice is
    added. `scan(tracking_id, event)` accepts any spelling of a registered number (an unknown number raises
    `KeyError`, a malformed one `ValueError`) and applies `next_status`. An accepted scan is added to the parcel's
    history; when it changes the status, the notice for the new status is appended to `notices` and returned
    (in_transit notices carry the expected date), otherwise `scan` returns `None`. A scan the status flow refuses is
    not an error: the parcel stays exactly as it was, the pair `(canonical number, event)` is appended to the
    tracker's `rejected` list and `scan` returns `None`. `status(tracking_id)`, `expected(tracking_id)` and
    `history(tracking_id)` return the current status, the expected delivery date and the list of accepted events in
    order; they accept any spelling and raise the same errors as `scan`.
    """,
)

_PARCEL_IDS_STUB = _src(r'''
"""Tracking number validation."""

from __future__ import annotations


def parse_tracking_id(text: str) -> str:
    """Validate a tracking number such as 'RR123456785GB' and return its canonical form."""
    raise NotImplementedError
''')

_PARCEL_FLOW_STUB = _src(r'''
"""Parcel status flow."""

from __future__ import annotations


class InvalidScan(ValueError):
    """A scan event that is not allowed for the parcel's current status."""


def next_status(status: str, event: str) -> str:
    """The status of a parcel after `event` is scanned."""
    raise NotImplementedError
''')

_PARCEL_DATES_STUB = _src(r'''
"""Expected delivery dates."""

from __future__ import annotations

from collections.abc import Iterable


def estimate_delivery(ship_date: str, service: str, holidays: Iterable[str] = ()) -> str:
    """Expected delivery date (ISO string) for a parcel shipped on `ship_date`."""
    raise NotImplementedError
''')

_PARCEL_NOTICES_STUB = _src(r'''
"""Customer notices for parcel status changes."""

from __future__ import annotations


def notice_text(tracking_id: str, status: str, eta: str | None = None) -> str:
    """The message the customer gets when a parcel reaches `status`."""
    raise NotImplementedError
''')

_PARCEL_TRACKER_BASE = _src(r'''
"""Parcel tracking for the customer tracking page."""

from __future__ import annotations

from collections.abc import Iterable


class ParcelTracker:
    """Keeps parcels in memory. For now: no validation, no status rules, no delivery estimates and no notices."""

    def __init__(self, holidays: Iterable[str] = ()) -> None:
        self.holidays = tuple(holidays)
        self.parcels: dict[str, dict] = {}
        self.notices: list[str] = []
        self.rejected: list[tuple[str, str]] = []

    def register(self, tracking_id: str, ship_date: str, service: str) -> str:
        self.parcels[tracking_id] = {"status": "registered", "expected": None, "history": []}
        return tracking_id

    def scan(self, tracking_id: str, event: str) -> str | None:
        parcel = self.parcels[tracking_id]
        parcel["history"].append(event)
        parcel["status"] = {"pickup": "in_transit", "deliver": "delivered"}.get(event, parcel["status"])
        return None

    def status(self, tracking_id: str) -> str:
        return self.parcels[tracking_id]["status"]

    def expected(self, tracking_id: str) -> str | None:
        return self.parcels[tracking_id]["expected"]

    def history(self, tracking_id: str) -> list[str]:
        return list(self.parcels[tracking_id]["history"])
''')

_PARCEL_PUBLIC_TEST = _src(r'''
"""Smoke checks for parcel tracking."""

from __future__ import annotations

from delivery_dates import estimate_delivery
from notices import notice_text
from status_flow import next_status
from tracker import ParcelTracker
from tracking_ids import parse_tracking_id


def test_tracking_number_is_made_canonical() -> None:
    assert parse_tracking_id(" rr 1234 5678 5 gb ") == "RR123456785GB"


def test_pickup_puts_the_parcel_in_transit() -> None:
    assert next_status("registered", "pickup") == "in_transit"


def test_standard_delivery_skips_the_weekend() -> None:
    assert estimate_delivery("2026-03-13", "standard") == "2026-03-18"


def test_delivered_notice() -> None:
    assert notice_text("RR123456785GB", "delivered") == "Parcel RR123456785GB has been delivered."


def test_pickup_scan_notifies_the_customer() -> None:
    tracker = ParcelTracker()
    assert tracker.register("rr123456785gb", "2026-03-13", "standard") == "RR123456785GB"
    assert tracker.scan("RR123456785GB", "pickup") == "Parcel RR123456785GB is on its way, expected 2026-03-18."
    assert tracker.status("RR123456785GB") == "in_transit"
''')

_PARCEL_IDS_REF = _src(r'''
"""Tracking number validation."""

from __future__ import annotations

import re

PATTERN = re.compile(r"[A-Z]{2}[0-9]{9}[A-Z]{2}")
WEIGHTS = (8, 6, 4, 2, 3, 5, 9, 7)


def check_digit(serial: str) -> int:
    """Check digit for the eight serial digits."""
    result = 11 - sum(int(digit) * weight for digit, weight in zip(serial, WEIGHTS)) % 11
    return {10: 0, 11: 5}.get(result, result)


def parse_tracking_id(text: str) -> str:
    """Validate a tracking number such as 'RR123456785GB' and return its canonical form."""
    number = "".join(text.split()).upper()
    if not PATTERN.fullmatch(number):
        raise ValueError(f"malformed tracking number {text!r}")
    if check_digit(number[2:10]) != int(number[10]):
        raise ValueError(f"wrong check digit in tracking number {text!r}")
    return number
''')

_PARCEL_FLOW_REF = _src(r'''
"""Parcel status flow."""

from __future__ import annotations


class InvalidScan(ValueError):
    """A scan event that is not allowed for the parcel's current status."""


TRANSITIONS: dict[tuple[str, str], str] = {
    ("registered", "pickup"): "in_transit",
    ("in_transit", "hub_scan"): "in_transit",
    ("in_transit", "load_van"): "out_for_delivery",
    ("in_transit", "return"): "returned",
    ("out_for_delivery", "deliver"): "delivered",
    ("out_for_delivery", "missed"): "in_transit",
}


def next_status(status: str, event: str) -> str:
    """The status of a parcel after `event` is scanned."""
    try:
        return TRANSITIONS[(status, event)]
    except KeyError:
        raise InvalidScan(f"{event!r} is not allowed for a parcel that is {status!r}") from None
''')

_PARCEL_DATES_REF = _src(r'''
"""Expected delivery dates."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta

SERVICE_DAYS = {"express": 1, "standard": 3, "economy": 5}


def estimate_delivery(ship_date: str, service: str, holidays: Iterable[str] = ()) -> str:
    """Expected delivery date (ISO string): the n-th working day after `ship_date`, n depending on the service."""
    if service not in SERVICE_DAYS:
        raise ValueError(f"unknown service {service!r}")
    day = date.fromisoformat(ship_date)
    closed = {date.fromisoformat(holiday) for holiday in holidays}
    remaining = SERVICE_DAYS[service]
    while remaining:
        day += timedelta(days=1)
        if day.weekday() < 5 and day not in closed:
            remaining -= 1
    return day.isoformat()
''')

_PARCEL_NOTICES_REF = _src(r'''
"""Customer notices for parcel status changes."""

from __future__ import annotations

TEMPLATES = {
    "registered": "Parcel {number} has been registered.",
    "out_for_delivery": "Parcel {number} is out for delivery today.",
    "delivered": "Parcel {number} has been delivered.",
    "returned": "Parcel {number} is being returned to the sender.",
}


def notice_text(tracking_id: str, status: str, eta: str | None = None) -> str:
    """The message the customer gets when a parcel reaches `status`."""
    if status == "in_transit":
        if eta is None:
            return f"Parcel {tracking_id} is on its way."
        return f"Parcel {tracking_id} is on its way, expected {eta}."
    if status not in TEMPLATES:
        raise ValueError(f"no notice for status {status!r}")
    return TEMPLATES[status].format(number=tracking_id)
''')

_PARCEL_TRACKER_REF = _src(r'''
"""Parcel tracking for the customer tracking page."""

from __future__ import annotations

from collections.abc import Iterable

from delivery_dates import estimate_delivery
from notices import notice_text
from status_flow import InvalidScan, next_status
from tracking_ids import parse_tracking_id


class ParcelTracker:
    """Keeps parcels in memory: validated numbers, status flow, expected dates and customer notices."""

    def __init__(self, holidays: Iterable[str] = ()) -> None:
        self.holidays = tuple(holidays)
        self.parcels: dict[str, dict] = {}
        self.notices: list[str] = []
        self.rejected: list[tuple[str, str]] = []

    def register(self, tracking_id: str, ship_date: str, service: str) -> str:
        """Store a new parcel as registered and return its canonical tracking number."""
        number = parse_tracking_id(tracking_id)
        if number in self.parcels:
            raise ValueError(f"parcel {number} is already registered")
        expected = estimate_delivery(ship_date, service, self.holidays)
        self.parcels[number] = {"status": "registered", "expected": expected, "history": []}
        self.notices.append(notice_text(number, "registered"))
        return number

    def _parcel(self, tracking_id: str) -> tuple[str, dict]:
        number = parse_tracking_id(tracking_id)
        if number not in self.parcels:
            raise KeyError(number)
        return number, self.parcels[number]

    def scan(self, tracking_id: str, event: str) -> str | None:
        """Apply one scan; returns the notice when the status changes, otherwise None."""
        number, parcel = self._parcel(tracking_id)
        try:
            status = next_status(parcel["status"], event)
        except InvalidScan:
            self.rejected.append((number, event))
            return None
        parcel["history"].append(event)
        if status == parcel["status"]:
            return None
        parcel["status"] = status
        notice = notice_text(number, status, parcel["expected"])
        self.notices.append(notice)
        return notice

    def status(self, tracking_id: str) -> str:
        return self._parcel(tracking_id)[1]["status"]

    def expected(self, tracking_id: str) -> str:
        return self._parcel(tracking_id)[1]["expected"]

    def history(self, tracking_id: str) -> list[str]:
        return list(self._parcel(tracking_id)[1]["history"])
''')

_PARCEL_HIDDEN_IDS = _src(r'''
"""Acceptance tests for tracking number validation."""

from __future__ import annotations

import pytest

from tracking_ids import parse_tracking_id


def test_canonical_numbers_are_accepted() -> None:
    assert parse_tracking_id("RR123456785GB") == "RR123456785GB"
    assert parse_tracking_id("LX987654326US") == "LX987654326US"
    assert parse_tracking_id("CP473953454DE") == "CP473953454DE"


def test_spaces_and_lower_case_are_normalized() -> None:
    assert parse_tracking_id(" rr 1234 5678 5 gb ") == "RR123456785GB"
    assert parse_tracking_id("Lx98765432 6us") == "LX987654326US"


def test_check_digit_special_cases() -> None:
    assert parse_tracking_id("EE100000140NL") == "EE100000140NL"  # 11 - remainder is 10 -> 0
    assert parse_tracking_id("EE100000025NL") == "EE100000025NL"  # 11 - remainder is 11 -> 5
    assert parse_tracking_id("EE555555555NL") == "EE555555555NL"


def test_wrong_check_digit_rejected() -> None:
    for number in ("RR123456784GB", "RR123456786GB", "EE100000141NL", "EE100000020NL"):
        with pytest.raises(ValueError):
            parse_tracking_id(number)


def test_malformed_numbers_rejected() -> None:
    for text in ("", "RR12345678GB", "RR1234567855GB", "R1123456785GB", "RR123456785G1", "12123456785GB",
                 "RR12345678XGB"):
        with pytest.raises(ValueError):
            parse_tracking_id(text)
''')

_PARCEL_HIDDEN_FLOW = _src(r'''
"""Acceptance tests for the parcel status flow."""

from __future__ import annotations

import pytest

from status_flow import InvalidScan, next_status


def test_delivery_journey() -> None:
    status = "registered"
    seen = []
    for event in ("pickup", "hub_scan", "load_van", "deliver"):
        status = next_status(status, event)
        seen.append(status)
    assert seen == ["in_transit", "in_transit", "out_for_delivery", "delivered"]


def test_missed_delivery_goes_back_in_transit() -> None:
    assert next_status("out_for_delivery", "missed") == "in_transit"
    assert next_status("in_transit", "load_van") == "out_for_delivery"


def test_parcels_in_transit_can_be_returned() -> None:
    assert next_status("in_transit", "return") == "returned"


def test_refused_scans_raise_invalid_scan() -> None:
    for status, event in (
        ("registered", "deliver"), ("registered", "hub_scan"), ("in_transit", "pickup"), ("in_transit", "deliver"),
        ("out_for_delivery", "return"), ("out_for_delivery", "hub_scan"), ("delivered", "pickup"),
        ("delivered", "missed"), ("returned", "pickup"), ("returned", "return"),
    ):
        with pytest.raises(InvalidScan):
            next_status(status, event)


def test_unknown_statuses_and_events_are_refused() -> None:
    assert issubclass(InvalidScan, ValueError)
    for status, event in (("lost", "pickup"), ("registered", "teleport"), ("", "")):
        with pytest.raises(InvalidScan):
            next_status(status, event)
''')

_PARCEL_HIDDEN_DATES = _src(r'''
"""Acceptance tests for delivery date estimates."""

from __future__ import annotations

import pytest

from delivery_dates import estimate_delivery


def test_standard_delivery_within_one_week() -> None:
    assert estimate_delivery("2026-03-09", "standard") == "2026-03-12"


def test_weekends_are_skipped() -> None:
    assert estimate_delivery("2026-03-12", "standard") == "2026-03-17"
    assert estimate_delivery("2026-03-13", "express") == "2026-03-16"


def test_economy_takes_five_working_days() -> None:
    assert estimate_delivery("2026-03-11", "economy") == "2026-03-18"
    assert estimate_delivery("2026-03-13", "economy") == "2026-03-20"


def test_weekend_ship_dates() -> None:
    assert estimate_delivery("2026-03-14", "express") == "2026-03-16"
    assert estimate_delivery("2026-03-15", "standard") == "2026-03-18"


def test_holidays_are_not_working_days() -> None:
    assert estimate_delivery("2026-04-03", "standard", holidays=("2026-04-06",)) == "2026-04-09"
    assert estimate_delivery("2026-12-23", "express", holidays=["2026-12-24", "2026-12-25"]) == "2026-12-28"
    assert estimate_delivery("2026-03-13", "express", holidays={"2026-03-14"}) == "2026-03-16"


def test_unknown_services_and_invalid_dates_rejected() -> None:
    for ship_date, service in (("2026-03-13", "overnight"), ("2026-02-30", "standard"), ("13/03/2026", "express")):
        with pytest.raises(ValueError):
            estimate_delivery(ship_date, service)
''')

_PARCEL_HIDDEN_NOTICES = _src(r'''
"""Acceptance tests for customer notices."""

from __future__ import annotations

import pytest

from notices import notice_text


def test_notice_for_each_status() -> None:
    assert notice_text("LX987654326US", "registered") == "Parcel LX987654326US has been registered."
    assert notice_text("LX987654326US", "out_for_delivery") == "Parcel LX987654326US is out for delivery today."
    assert notice_text("LX987654326US", "delivered") == "Parcel LX987654326US has been delivered."
    assert notice_text("LX987654326US", "returned") == "Parcel LX987654326US is being returned to the sender."


def test_in_transit_notice_mentions_the_expected_date() -> None:
    assert notice_text("RR123456785GB", "in_transit", "2026-03-18") == (
        "Parcel RR123456785GB is on its way, expected 2026-03-18."
    )
    assert notice_text("RR123456785GB", "in_transit") == "Parcel RR123456785GB is on its way."


def test_other_notices_ignore_the_date() -> None:
    assert notice_text("RR123456785GB", "delivered", "2026-03-18") == "Parcel RR123456785GB has been delivered."
    assert notice_text("RR123456785GB", "registered", eta="2026-03-18") == "Parcel RR123456785GB has been registered."


def test_unknown_status_has_no_notice() -> None:
    for status in ("lost", "", "transit"):
        with pytest.raises(ValueError):
            notice_text("RR123456785GB", status)
''')

_PARCEL_HIDDEN_TRACKER = _src(r'''
"""Acceptance tests for parcel tracking."""

from __future__ import annotations

import pytest

from tracker import ParcelTracker

NUMBER = "RR123456785GB"


def test_registration_stores_a_registered_parcel() -> None:
    tracker = ParcelTracker()
    assert tracker.register(" rr 1234 5678 5 gb ", "2026-03-12", "standard") == NUMBER
    assert tracker.status(NUMBER) == "registered"
    assert tracker.expected(NUMBER) == "2026-03-17"
    assert tracker.history(NUMBER) == []
    assert tracker.notices == ["Parcel RR123456785GB has been registered."]


def test_delivery_journey_sends_a_notice_per_status_change() -> None:
    tracker = ParcelTracker()
    tracker.register(NUMBER, "2026-03-13", "standard")
    returned = [tracker.scan(NUMBER, event) for event in ("pickup", "hub_scan", "load_van", "deliver")]
    assert returned == [
        "Parcel RR123456785GB is on its way, expected 2026-03-18.",
        None,
        "Parcel RR123456785GB is out for delivery today.",
        "Parcel RR123456785GB has been delivered.",
    ]
    assert tracker.notices == ["Parcel RR123456785GB has been registered.", *[text for text in returned if text]]
    assert tracker.history(NUMBER) == ["pickup", "hub_scan", "load_van", "deliver"]
    assert tracker.status(NUMBER) == "delivered"


def test_refused_scans_are_recorded_not_raised() -> None:
    tracker = ParcelTracker()
    tracker.register(NUMBER, "2026-03-13", "express")
    assert tracker.scan(NUMBER, "deliver") is None
    tracker.scan(NUMBER, "pickup")
    assert tracker.scan("rr123456785gb", "teleport") is None
    assert tracker.status(NUMBER) == "in_transit"
    assert tracker.history(NUMBER) == ["pickup"]
    assert tracker.rejected == [(NUMBER, "deliver"), (NUMBER, "teleport")]
    assert len(tracker.notices) == 2


def test_missed_delivery_and_return_to_sender() -> None:
    tracker = ParcelTracker()
    tracker.register("LX987654326US", "2026-03-13", "express")
    for event in ("pickup", "load_van"):
        tracker.scan("LX987654326US", event)
    assert tracker.scan("lx 987654326 us", "missed") == "Parcel LX987654326US is on its way, expected 2026-03-16."
    assert tracker.scan("LX987654326US", "return") == "Parcel LX987654326US is being returned to the sender."
    assert tracker.status("LX987654326US") == "returned"
    assert tracker.scan("LX987654326US", "deliver") is None
    assert tracker.rejected == [("LX987654326US", "deliver")]


def test_tracker_holidays_move_the_expected_date() -> None:
    tracker = ParcelTracker(holidays=["2026-03-16"])
    tracker.register(NUMBER, "2026-03-13", "express")
    assert tracker.expected(NUMBER) == "2026-03-17"
    assert tracker.scan(NUMBER, "pickup") == "Parcel RR123456785GB is on its way, expected 2026-03-17."


def test_failed_registrations_store_nothing() -> None:
    tracker = ParcelTracker()
    tracker.register(NUMBER, "2026-03-13", "standard")
    for number, ship_date, service in (
        ("rr 123456785 gb", "2026-03-13", "express"),
        ("RR123456784GB", "2026-03-13", "standard"),
        ("LX987654326US", "2026-03-13", "overnight"),
    ):
        with pytest.raises(ValueError):
            tracker.register(number, ship_date, service)
    assert tracker.notices == ["Parcel RR123456785GB has been registered."]
    assert tracker.expected(NUMBER) == "2026-03-18"
    with pytest.raises(KeyError):
        tracker.status("LX987654326US")


def test_unknown_and_malformed_numbers_in_scans() -> None:
    tracker = ParcelTracker()
    tracker.register(NUMBER, "2026-03-13", "standard")
    with pytest.raises(KeyError):
        tracker.scan("LX987654326US", "pickup")
    with pytest.raises(ValueError):
        tracker.scan("RR12345678GB", "pickup")
    assert tracker.rejected == []
    assert tracker.history(NUMBER) == []
''')


def _ho2_b() -> TaskFixture:
    return TaskFixture(
        id="HO2-B",
        split=SPLIT_HELDOUT,
        category=CATEGORY_DECOMPOSABLE,
        title="Parcel tracking with validated numbers, status flow, delivery estimates and notices",
        request=_PARCEL_REQUEST,
        files={
            "tracking_ids.py": _PARCEL_IDS_STUB,
            "status_flow.py": _PARCEL_FLOW_STUB,
            "delivery_dates.py": _PARCEL_DATES_STUB,
            "notices.py": _PARCEL_NOTICES_STUB,
            "tracker.py": _PARCEL_TRACKER_BASE,
            "test_tracking_smoke.py": _PARCEL_PUBLIC_TEST,
        },
        public_test_paths=("test_tracking_smoke.py",),
        hidden_tests={
            "test_hidden_tracking_ids.py": _PARCEL_HIDDEN_IDS,
            "test_hidden_status_flow.py": _PARCEL_HIDDEN_FLOW,
            "test_hidden_delivery_dates.py": _PARCEL_HIDDEN_DATES,
            "test_hidden_notices.py": _PARCEL_HIDDEN_NOTICES,
            "test_hidden_tracker.py": _PARCEL_HIDDEN_TRACKER,
        },
        reference_files={
            "tracking_ids.py": _PARCEL_IDS_REF,
            "status_flow.py": _PARCEL_FLOW_REF,
            "delivery_dates.py": _PARCEL_DATES_REF,
            "notices.py": _PARCEL_NOTICES_REF,
            "tracker.py": _PARCEL_TRACKER_REF,
        },
        component_files=("tracking_ids.py", "status_flow.py", "delivery_dates.py", "notices.py"),
        integration_files=("tracker.py",),
        notes=(
            "Decomposable, shaped differently from HO2-A: the integration is a stateful, event-driven class that "
            "turns component errors into recorded rejections. tracking_ids (mod-11 check digit with weights "
            "8,6,4,2,3,5,9,7), status_flow (transition table plus InvalidScan), delivery_dates (working days and "
            "holidays on ISO strings, datetime.date arithmetic only, no clock reads) and notices (message "
            "templates) are independent with no repo imports; tracker.py is the only module that imports them. "
            "Baseline: stubs raise NotImplementedError (InvalidScan is already defined) and ParcelTracker stores "
            "raw numbers with a naive status map, no expected date and no notices. Hidden tests pin the 10 -> 0 "
            "and 11 -> 5 check-digit cases, weekend ship dates and holidays, refused scans recorded instead of "
            "raised, canonical numbers everywhere and all-or-nothing registration."
        ),
    )


# ----------------------------------------------------------------------------------------------------------------
# HO2-C (debugging)
# ----------------------------------------------------------------------------------------------------------------

_WAYPOINT_REQUEST = _paragraphs(
    """
    Waypoints from my hiking GPS end up in the wrong place. I copy the device's waypoint file into the app and load
    it with `waypoint_reader.read_waypoints`: the points show up thousands of kilometres away from where they belong,
    and some files cannot be loaded at all because of a "latitude out of range" error (a file containing the line
    `Trailhead,47.2,-121.5` is one of them). Files the app saves for the device with
    `waypoint_writer.write_waypoints` show the points in the wrong place on the device as well. Strangely, a file
    that the app saves and then loads again looks fine. Please find the cause and fix it.
    """,
    """
    This is the device's file format: one waypoint per line, written as `name,latitude,longitude` in decimal
    degrees with south and west negative, for example `Summit,46.55812,9.81437`. When reading, spaces around the
    fields are ignored, blank lines and lines starting with `#` are skipped, and a line that does not have exactly
    three fields, or whose coordinates are not numbers, raises `ValueError`; `read_waypoints(text)` returns
    `geo.Waypoint` objects in file order. When writing, `write_waypoints(waypoints)` produces one line per waypoint
    in the same order, with both coordinates rounded to five decimals and always shown with five decimals
    (`Pier,-33.85680,151.21530`), and every line ends with a newline; an empty list gives an empty string.
    """,
    """
    `geo.py` is correct and must keep working as it does: `geo.Waypoint(name, lat, lon)` refuses a latitude outside
    -90..90 or a longitude outside -180..180 with `ValueError`, so a file with such a coordinate cannot be read, and
    `geo.bounding_box(waypoints)` returns `(south, west, north, east)`, the smallest and largest latitude and
    longitude, which we use to centre the map. A file the app writes must still load back unchanged.
    """,
)

_WAYPOINT_GEO = _src(r'''
"""Waypoints and map helpers."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Waypoint:
    """A named point in decimal degrees; south and west are negative."""

    name: str
    lat: float
    lon: float

    def __post_init__(self) -> None:
        if not -90 <= self.lat <= 90:
            raise ValueError(f"latitude out of range: {self.lat}")
        if not -180 <= self.lon <= 180:
            raise ValueError(f"longitude out of range: {self.lon}")


def bounding_box(waypoints: list[Waypoint]) -> tuple[float, float, float, float]:
    """(south, west, north, east) of `waypoints`, used to centre the map."""
    if not waypoints:
        raise ValueError("no waypoints")
    lats = [point.lat for point in waypoints]
    lons = [point.lon for point in waypoints]
    return min(lats), min(lons), max(lats), max(lons)
''')

_WAYPOINT_READER_BASE = _src(r'''
"""Read waypoint files exported by the GPS device."""

from __future__ import annotations

from geo import Waypoint


def parse_waypoint(line: str) -> Waypoint:
    """Parse one `name,lon,lat` line (GeoJSON order: longitude first)."""
    fields = [field.strip() for field in line.split(",")]
    if len(fields) != 3:
        raise ValueError(f"expected 3 fields, got {len(fields)}: {line!r}")
    name, lon, lat = fields
    return Waypoint(name, float(lat), float(lon))


def read_waypoints(text: str) -> list[Waypoint]:
    """All waypoints of a device file in file order; blank lines and `#` comments are skipped."""
    points: list[Waypoint] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        points.append(parse_waypoint(stripped))
    return points
''')

_WAYPOINT_READER_REF = _src(r'''
"""Read waypoint files exported by the GPS device."""

from __future__ import annotations

from geo import Waypoint


def parse_waypoint(line: str) -> Waypoint:
    """Parse one `name,lat,lon` line (the device writes the latitude first)."""
    fields = [field.strip() for field in line.split(",")]
    if len(fields) != 3:
        raise ValueError(f"expected 3 fields, got {len(fields)}: {line!r}")
    name, lat, lon = fields
    return Waypoint(name, float(lat), float(lon))


def read_waypoints(text: str) -> list[Waypoint]:
    """All waypoints of a device file in file order; blank lines and `#` comments are skipped."""
    points: list[Waypoint] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        points.append(parse_waypoint(stripped))
    return points
''')

_WAYPOINT_WRITER_BASE = _src(r'''
"""Write waypoint files for the GPS device."""

from __future__ import annotations

from geo import Waypoint


def format_waypoint(point: Waypoint) -> str:
    """One `name,lon,lat` line with five decimals (GeoJSON order: longitude first)."""
    return f"{point.name},{point.lon:.5f},{point.lat:.5f}"


def write_waypoints(waypoints: list[Waypoint]) -> str:
    """The device file for `waypoints`: one line per waypoint, each ending with a newline."""
    return "".join(format_waypoint(point) + "\n" for point in waypoints)
''')

_WAYPOINT_WRITER_REF = _src(r'''
"""Write waypoint files for the GPS device."""

from __future__ import annotations

from geo import Waypoint


def format_waypoint(point: Waypoint) -> str:
    """One `name,lat,lon` line with five decimals (the device reads the latitude first)."""
    return f"{point.name},{point.lat:.5f},{point.lon:.5f}"


def write_waypoints(waypoints: list[Waypoint]) -> str:
    """The device file for `waypoints`: one line per waypoint, each ending with a newline."""
    return "".join(format_waypoint(point) + "\n" for point in waypoints)
''')

_WAYPOINT_PUBLIC_TEST = _src(r'''
"""Checks for device waypoint files."""

from __future__ import annotations

from geo import Waypoint
from waypoint_reader import read_waypoints
from waypoint_writer import write_waypoints


def test_device_waypoint_loads_where_it_belongs() -> None:
    assert read_waypoints("Summit,46.55812,9.81437\n") == [Waypoint("Summit", 46.55812, 9.81437)]


def test_saved_waypoints_load_back_unchanged() -> None:
    points = [Waypoint("Hut", 46.5, 9.75), Waypoint("Lake", 46.25, 10.125)]
    assert read_waypoints(write_waypoints(points)) == points
''')

_WAYPOINT_HIDDEN = _src(r'''
"""Acceptance and regression tests for device waypoint files."""

from __future__ import annotations

import pytest

from geo import Waypoint, bounding_box
from waypoint_reader import read_waypoints
from waypoint_writer import write_waypoints

DEVICE_FILE = """# waypoints exported by the device
Summit,46.55812,9.81437

  Lake Bianco , 46.41023 , 10.02588
Trailhead,47.2,-121.5
# southern hemisphere
Pier,-33.8568,151.2153
"""


def test_device_lines_are_latitude_first() -> None:
    assert read_waypoints("Summit,46.55812,9.81437\nHut,46.5,9.75\n") == [
        Waypoint("Summit", 46.55812, 9.81437),
        Waypoint("Hut", 46.5, 9.75),
    ]


def test_western_and_southern_coordinates_load() -> None:
    assert read_waypoints("Trailhead,47.2,-121.5\n") == [Waypoint("Trailhead", 47.2, -121.5)]
    assert read_waypoints("Pier,-33.8568,151.2153") == [Waypoint("Pier", -33.8568, 151.2153)]


def test_comments_blank_lines_and_spaces_are_ignored() -> None:
    points = read_waypoints(DEVICE_FILE)
    assert [point.name for point in points] == ["Summit", "Lake Bianco", "Trailhead", "Pier"]
    assert [(point.lat, point.lon) for point in points] == [
        (46.55812, 9.81437), (46.41023, 10.02588), (47.2, -121.5), (-33.8568, 151.2153),
    ]


def test_out_of_range_coordinates_are_refused() -> None:
    for text in ("North,95.0,10.0\n", "East,10.0,190.0\n", "South,-90.5,0\n"):
        with pytest.raises(ValueError):
            read_waypoints(text)


def test_malformed_lines_are_refused() -> None:
    for text in ("Summit,46.5\n", "Summit,46.5,9.8,2100\n", "Summit,north,9.8\n"):
        with pytest.raises(ValueError):
            read_waypoints(text)


def test_written_lines_are_latitude_first_with_five_decimals() -> None:
    assert write_waypoints([Waypoint("Summit", 46.55812, 9.81437)]) == "Summit,46.55812,9.81437\n"
    assert write_waypoints([Waypoint("Pier", -33.8568, 151.2153)]) == "Pier,-33.85680,151.21530\n"


def test_written_coordinates_are_rounded_to_five_decimals() -> None:
    assert write_waypoints([Waypoint("Cairn", 46.123456, 9.987654)]) == "Cairn,46.12346,9.98765\n"
    assert write_waypoints([Waypoint("Hut", 46.5, -9.0)]) == "Hut,46.50000,-9.00000\n"


def test_written_file_keeps_order_and_ends_every_line() -> None:
    points = [Waypoint("A", 1.5, 2.25), Waypoint("B", -3.0, 4.0), Waypoint("C", 0.0, -170.125)]
    assert write_waypoints(points) == "A,1.50000,2.25000\nB,-3.00000,4.00000\nC,0.00000,-170.12500\n"
    assert write_waypoints([]) == ""


def test_device_file_survives_a_trip_through_the_app() -> None:
    assert write_waypoints(read_waypoints(DEVICE_FILE)) == (
        "Summit,46.55812,9.81437\n"
        "Lake Bianco,46.41023,10.02588\n"
        "Trailhead,47.20000,-121.50000\n"
        "Pier,-33.85680,151.21530\n"
    )


def test_app_files_load_back_unchanged() -> None:
    points = [Waypoint("Pole", -89.5, 179.25), Waypoint("Dateline", 0.125, -180.0), Waypoint("Hut", 46.5, 9.75)]
    assert read_waypoints(write_waypoints(points)) == points


def test_map_bounds_for_a_device_file() -> None:
    assert bounding_box(read_waypoints(DEVICE_FILE)) == (-33.8568, -121.5, 47.2, 151.2153)


def test_waypoint_rules_are_unchanged() -> None:
    assert Waypoint("Corner", 90, 180).lat == 90
    assert Waypoint("Corner", -90, -180).lon == -180
    for lat, lon in ((90.5, 0), (-91, 0), (0, 180.5), (0, -181)):
        with pytest.raises(ValueError):
            Waypoint("Bad", lat, lon)
    assert bounding_box([Waypoint("A", 46.5, 9.75), Waypoint("B", 46.25, 10.5)]) == (46.25, 9.75, 46.5, 10.5)
''')


def _ho2_c() -> TaskFixture:
    return TaskFixture(
        id="HO2-C",
        split=SPLIT_HELDOUT,
        category=CATEGORY_DEBUGGING,
        title="GPS waypoints end up in the wrong place",
        request=_WAYPOINT_REQUEST,
        files={
            "geo.py": _WAYPOINT_GEO,
            "waypoint_reader.py": _WAYPOINT_READER_BASE,
            "waypoint_writer.py": _WAYPOINT_WRITER_BASE,
            "test_waypoints.py": _WAYPOINT_PUBLIC_TEST,
        },
        public_test_paths=("test_waypoints.py",),
        hidden_tests={"test_hidden_waypoints.py": _WAYPOINT_HIDDEN},
        reference_files={"waypoint_reader.py": _WAYPOINT_READER_REF, "waypoint_writer.py": _WAYPOINT_WRITER_REF},
        notes=(
            "Debugging, with a different structure from the development task: two complementary mistakes instead "
            "of a root cause plus a workaround. waypoint_reader.parse_waypoint and waypoint_writer.format_waypoint "
            "both use GeoJSON order (longitude first) while the device format is name,lat,lon; the two mistakes "
            "cancel out in the app's own save-and-load round trip, so the public round-trip test passes at "
            "baseline and fails as soon as only one side is fixed. geo.py is correct and unchanged; Waypoint's "
            "range check turns some swapped device lines into the reported 'latitude out of range' error. "
            "Reference: latitude first in both helpers. The request names neither helper."
        ),
    )


# ----------------------------------------------------------------------------------------------------------------
# HO2-CONTROL (control)
# ----------------------------------------------------------------------------------------------------------------

_RETRY_REQUEST = _paragraphs(
    """
    Our HTTP client retries failed requests with exponential backoff, and after a few failures the waits get absurd:
    the eighth retry already waits 12.8 seconds and every further retry doubles that. Please add a cap to
    `retry_policy.backoff_delays`; its signature becomes `backoff_delays(attempts, base_ms=100, factor=2,
    max_delay_ms=None)`. Without a cap (or with `None`) the delays must stay exactly as they are today: one delay in
    milliseconds per attempt, `base_ms`, then `base_ms * factor`, `base_ms * factor ** 2` and so on, so
    `backoff_delays(4)` is `[100, 200, 400, 800]`, zero attempts give an empty list and a negative number of
    attempts raises `ValueError`. With `max_delay_ms=n` every delay larger than `n` becomes `n`, so
    `backoff_delays(6, max_delay_ms=1000)` is `[100, 200, 400, 800, 1000, 1000]`, and a cap smaller than `base_ms`
    raises `ValueError`. `should_retry` in `retry_policy.py` must keep working exactly as it does now.
    """,
)

_RETRY_BASE = _src(r'''
"""Retry policy for the HTTP client."""

from __future__ import annotations

RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})


def backoff_delays(attempts: int, base_ms: int = 100, factor: int = 2) -> list[int]:
    """Delays in milliseconds before each retry: base_ms, base_ms * factor, base_ms * factor ** 2, ..."""
    if attempts < 0:
        raise ValueError(f"attempts must be >= 0, got {attempts}")
    return [base_ms * factor**n for n in range(attempts)]


def should_retry(status: int, attempt: int, max_attempts: int = 5) -> bool:
    """Retry rate limits and server errors while attempts remain."""
    return status in RETRYABLE_STATUSES and attempt < max_attempts
''')

_RETRY_REF = _src(r'''
"""Retry policy for the HTTP client."""

from __future__ import annotations

RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})


def backoff_delays(attempts: int, base_ms: int = 100, factor: int = 2, max_delay_ms: int | None = None) -> list[int]:
    """Delays in milliseconds before each retry: base_ms, base_ms * factor, base_ms * factor ** 2, ...

    With `max_delay_ms`, every delay above the cap is replaced by the cap.
    """
    if attempts < 0:
        raise ValueError(f"attempts must be >= 0, got {attempts}")
    if max_delay_ms is not None and max_delay_ms < base_ms:
        raise ValueError(f"max_delay_ms must be at least base_ms ({base_ms}), got {max_delay_ms}")
    delays = [base_ms * factor**n for n in range(attempts)]
    if max_delay_ms is None:
        return delays
    return [min(delay, max_delay_ms) for delay in delays]


def should_retry(status: int, attempt: int, max_attempts: int = 5) -> bool:
    """Retry rate limits and server errors while attempts remain."""
    return status in RETRYABLE_STATUSES and attempt < max_attempts
''')

_RETRY_PUBLIC_TEST = _src(r'''
"""Checks for the retry policy."""

from __future__ import annotations

from retry_policy import backoff_delays, should_retry


def test_delays_double_from_the_base() -> None:
    assert backoff_delays(4) == [100, 200, 400, 800]


def test_server_errors_are_retried() -> None:
    assert should_retry(503, 1) is True


def test_delays_respect_the_cap() -> None:
    assert backoff_delays(6, max_delay_ms=1000) == [100, 200, 400, 800, 1000, 1000]
''')

_RETRY_HIDDEN = _src(r'''
"""Acceptance tests for capped retry backoff."""

from __future__ import annotations

import pytest

from retry_policy import backoff_delays, should_retry


def test_default_delays_are_unchanged() -> None:
    assert backoff_delays(4) == [100, 200, 400, 800]
    assert backoff_delays(1) == [100]
    assert backoff_delays(0) == []


def test_custom_base_and_factor_are_unchanged() -> None:
    assert backoff_delays(3, base_ms=250, factor=3) == [250, 750, 2250]
    assert backoff_delays(2, 50, 10) == [50, 500]


def test_explicit_none_means_no_cap() -> None:
    assert backoff_delays(5, max_delay_ms=None) == [100, 200, 400, 800, 1600]


def test_cap_replaces_larger_delays() -> None:
    assert backoff_delays(6, max_delay_ms=1000) == [100, 200, 400, 800, 1000, 1000]
    assert backoff_delays(4, max_delay_ms=300) == [100, 200, 300, 300]


def test_cap_that_is_never_reached() -> None:
    assert backoff_delays(3, max_delay_ms=5000) == [100, 200, 400]
    assert backoff_delays(3, max_delay_ms=400) == [100, 200, 400]


def test_cap_equal_to_the_base() -> None:
    assert backoff_delays(3, base_ms=500, max_delay_ms=500) == [500, 500, 500]


def test_cap_with_custom_base_and_factor() -> None:
    assert backoff_delays(4, base_ms=250, factor=3, max_delay_ms=2000) == [250, 750, 2000, 2000]
    assert backoff_delays(0, max_delay_ms=1000) == []


def test_cap_below_the_base_rejected() -> None:
    for kwargs in ({"max_delay_ms": 99}, {"base_ms": 200, "max_delay_ms": 150}, {"max_delay_ms": 0},
                   {"max_delay_ms": -100}):
        with pytest.raises(ValueError):
            backoff_delays(3, **kwargs)


def test_negative_attempts_still_rejected() -> None:
    with pytest.raises(ValueError):
        backoff_delays(-1)
    with pytest.raises(ValueError):
        backoff_delays(-2, max_delay_ms=1000)


def test_should_retry_is_unchanged() -> None:
    assert should_retry(503, 1) is True
    assert should_retry(429, 4) is True
    assert should_retry(500, 5) is False
    assert should_retry(404, 1) is False
    assert should_retry(502, 2, max_attempts=2) is False
    assert should_retry(504, 2, max_attempts=3) is True
''')


def _ho2_control() -> TaskFixture:
    return TaskFixture(
        id="HO2-CONTROL",
        split=SPLIT_HELDOUT,
        category=CATEGORY_CONTROL,
        title="Cap for retry backoff delays",
        request=_RETRY_REQUEST,
        files={"retry_policy.py": _RETRY_BASE, "test_retry_policy.py": _RETRY_PUBLIC_TEST},
        public_test_paths=("test_retry_policy.py",),
        hidden_tests={"test_hidden_retry_policy.py": _RETRY_HIDDEN},
        reference_files={"retry_policy.py": _RETRY_REF},
        notes=(
            "Control. One optional parameter on retry_policy.backoff_delays in a single small file; one worker "
            "clearly suffices. Hidden tests pin the cap rule, the ValueError boundary for caps below the base and "
            "the unchanged default behaviour of backoff_delays and should_retry."
        ),
    )


# ----------------------------------------------------------------------------------------------------------------
# Public API
# ----------------------------------------------------------------------------------------------------------------


def get_heldout2_fixtures() -> list[TaskFixture]:
    """All second held-out fixtures in a stable order; every call builds fresh objects."""
    return [_ho2_a(), _ho2_b(), _ho2_c(), _ho2_control()]


def get_heldout2_fixture(task_id: str) -> TaskFixture:
    """The second held-out fixture with `task_id`; raises KeyError for unknown ids."""
    for fixture in get_heldout2_fixtures():
        if fixture.id == task_id:
            return fixture
    raise KeyError(f"unknown held-out fixture {task_id!r}; expected one of {HELDOUT2_FIXTURE_IDS}")

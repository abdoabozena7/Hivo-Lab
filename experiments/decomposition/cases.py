"""6 controlled multi-file coding tasks for Experiment 2 (4 dev, 2 held-out).

Every task consists of 2-3 cooperating Python modules plus an independent
pytest verification suite that is NEVER shown to the model during editing.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class DecompositionCase:
    case_id: str
    split: str  # "dev" | "held_out"
    title: str
    prompt: str
    source_files: dict[str, str]
    test_file_path: str
    test_file_content: str

    def to_metadata(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "split": self.split,
            "title": self.title,
            "prompt": self.prompt,
            "files": sorted(self.source_files.keys()),
        }


CASES: list[DecompositionCase] = [
    # --- DEV SPLIT (4 cases) ---
    DecompositionCase(
        case_id="dec_01_pricing_pipeline",
        split="dev",
        title="Pricing tier discount + checkout total",
        prompt=(
            "Update this two-file pricing module:\n"
            "1. In `tax.py`, add a function `apply_discount(amount: float, tier: str) -> float` that "
            "applies a 20% discount for tier `'vip'`, a 10% discount for tier `'member'`, and 0% otherwise.\n"
            "2. In `checkout.py`, update `calculate_total(subtotal: float, tax_rate: float, tier: str = 'standard') -> float` "
            "to import and call `apply_discount(subtotal, tier)` first, then apply `add_tax(discounted, tax_rate)`, "
            "and return the result rounded to 2 decimal places."
        ),
        source_files={
            "tax.py": (
                "def add_tax(amount: float, rate: float) -> float:\n"
                "    return amount * (1.0 + rate)\n"
            ),
            "checkout.py": (
                "from tax import add_tax\n"
                "\n"
                "def calculate_total(subtotal: float, tax_rate: float) -> float:\n"
                "    return round(add_tax(subtotal, tax_rate), 2)\n"
            ),
        },
        test_file_path="test_pricing.py",
        test_file_content=(
            "from tax import apply_discount, add_tax\n"
            "from checkout import calculate_total\n"
            "\n"
            "def test_apply_discount():\n"
            "    assert apply_discount(100.0, 'vip') == 80.0\n"
            "    assert apply_discount(100.0, 'member') == 90.0\n"
            "    assert apply_discount(100.0, 'standard') == 100.0\n"
            "\n"
            "def test_calculate_total():\n"
            "    assert calculate_total(100.0, 0.1) == 110.0\n"
            "    assert calculate_total(100.0, 0.1, tier='vip') == 88.0\n"
            "    assert calculate_total(100.0, 0.1, tier='member') == 99.0\n"
        ),
    ),
    DecompositionCase(
        case_id="dec_02_user_validation",
        split="dev",
        title="Username validator + registration guard",
        prompt=(
            "Update this two-file user registration package:\n"
            "1. In `validators.py`, add `is_valid_username(username: str) -> bool` returning True iff "
            "`username` is a string of length 3 to 16 (inclusive) containing only ASCII letters, digits, or underscores.\n"
            "2. In `service.py`, import `is_valid_username` from `validators` and update `register_user(store, username, email)` "
            "to raise `ValueError('invalid username')` if `is_valid_username(username)` is False, before checking email."
        ),
        source_files={
            "validators.py": (
                "def is_valid_email(email: str) -> bool:\n"
                "    return isinstance(email, str) and '@' in email and '.' in email.split('@')[-1]\n"
            ),
            "service.py": (
                "from validators import is_valid_email\n"
                "\n"
                "def register_user(store: dict, username: str, email: str) -> dict:\n"
                "    if not is_valid_email(email):\n"
                "        raise ValueError('invalid email')\n"
                "    record = {'username': username, 'email': email}\n"
                "    store[username] = record\n"
                "    return record\n"
            ),
        },
        test_file_path="test_users.py",
        test_file_content=(
            "import pytest\n"
            "from validators import is_valid_username\n"
            "from service import register_user\n"
            "\n"
            "def test_username_rules():\n"
            "    assert is_valid_username('alice_01') is True\n"
            "    assert is_valid_username('ab') is False\n"
            "    assert is_valid_username('a' * 17) is False\n"
            "    assert is_valid_username('bad-name!') is False\n"
            "\n"
            "def test_register_enforces_username():\n"
            "    store = {}\n"
            "    with pytest.raises(ValueError):\n"
            "        register_user(store, 'no!', 'a@b.com')\n"
            "    assert store == {}\n"
            "    rec = register_user(store, 'bob_99', 'bob@example.com')\n"
            "    assert rec['username'] == 'bob_99' and 'bob_99' in store\n"
        ),
    ),
    DecompositionCase(
        case_id="dec_03_metrics_summary",
        split="dev",
        title="Median statistic + summary report",
        prompt=(
            "Update this two-file metrics package:\n"
            "1. In `stats.py`, add `median(values: list[float]) -> float` that raises `ValueError` on an empty list, "
            "returns the middle element for odd-length lists, and returns the average of the two middle elements for even-length lists (do not mutate input).\n"
            "2. In `report.py`, import `median` from `stats` and update `build_summary(values)` so the returned dict also includes `'median': median(values)`."
        ),
        source_files={
            "stats.py": (
                "def mean(values: list[float]) -> float:\n"
                "    if not values:\n"
                "        raise ValueError('empty values')\n"
                "    return sum(values) / len(values)\n"
            ),
            "report.py": (
                "from stats import mean\n"
                "\n"
                "def build_summary(values: list[float]) -> dict:\n"
                "    return {'count': len(values), 'mean': mean(values)}\n"
            ),
        },
        test_file_path="test_metrics.py",
        test_file_content=(
            "import pytest\n"
            "from stats import median\n"
            "from report import build_summary\n"
            "\n"
            "def test_median():\n"
            "    raw = [10, 2, 6]\n"
            "    assert median(raw) == 6\n"
            "    assert raw == [10, 2, 6]\n"
            "    assert median([1, 2, 3, 4]) == 2.5\n"
            "    with pytest.raises(ValueError):\n"
            "        median([])\n"
            "\n"
            "def test_summary():\n"
            "    s = build_summary([4, 1, 9, 2])\n"
            "    assert s == {'count': 4, 'mean': 4.0, 'median': 3.0}\n"
        ),
    ),
    DecompositionCase(
        case_id="dec_04_inventory_order",
        split="dev",
        title="3-file inventory reservation & order flow",
        prompt=(
            "Update this three-file inventory system:\n"
            "1. In `models.py`, ensure `Order` dataclass has fields `sku: str`, `qty: int`, and `remaining: int = 0`.\n"
            "2. In `stock.py`, add `reserve(inventory: dict[str, int], sku: str, qty: int) -> int` that raises `ValueError` "
            "if `qty <= 0` or `inventory.get(sku, 0) < qty`, otherwise decrements `inventory[sku]` by `qty` and returns the remaining count.\n"
            "3. In `orders.py`, update `place_order(inventory, sku, qty) -> Order` to call `reserve(inventory, sku, qty)` "
            "and return `Order(sku=sku, qty=qty, remaining=rem)`."
        ),
        source_files={
            "models.py": (
                "from dataclasses import dataclass\n"
                "\n"
                "@dataclass\n"
                "class Order:\n"
                "    sku: str\n"
                "    qty: int\n"
            ),
            "stock.py": (
                "def get_available(inventory: dict[str, int], sku: str) -> int:\n"
                "    return inventory.get(sku, 0)\n"
            ),
            "orders.py": (
                "from models import Order\n"
                "\n"
                "def place_order(inventory: dict[str, int], sku: str, qty: int) -> Order:\n"
                "    return Order(sku=sku, qty=qty)\n"
            ),
        },
        test_file_path="test_orders.py",
        test_file_content=(
            "import pytest\n"
            "from stock import reserve\n"
            "from orders import place_order\n"
            "\n"
            "def test_reserve_and_place_order():\n"
            "    inv = {'book': 5}\n"
            "    order = place_order(inv, 'book', 2)\n"
            "    assert order.sku == 'book' and order.qty == 2 and order.remaining == 3\n"
            "    assert inv['book'] == 3\n"
            "\n"
            "def test_insufficient_or_invalid_qty():\n"
            "    inv = {'book': 1}\n"
            "    with pytest.raises(ValueError):\n"
            "        reserve(inv, 'book', 2)\n"
            "    with pytest.raises(ValueError):\n"
            "        place_order(inv, 'book', 0)\n"
            "    assert inv['book'] == 1\n"
        ),
    ),
    # --- HELD-OUT SPLIT (2 cases) ---
    DecompositionCase(
        case_id="dec_05_config_loader",
        split="held_out",
        title="Boolean config parser + flag accessor",
        prompt=(
            "Update this two-file config loader:\n"
            "1. In `parser.py`, update `parse_value(raw: str)` so `'true'` (case-insensitive) returns `True`, "
            "`'false'` (case-insensitive) returns `False`, integer strings still return `int`, and anything else returns the stripped string.\n"
            "2. In `loader.py`, add `get_flag(config: dict, key: str, default: bool = False) -> bool` that returns the boolean value "
            "from `config.get(key, default)` (if it is a string, parse it via `parse_value`; if still not a bool, return `bool(val)`)."
        ),
        source_files={
            "parser.py": (
                "def parse_value(raw: str):\n"
                "    text = raw.strip()\n"
                "    if text.isdigit():\n"
                "        return int(text)\n"
                "    return text\n"
            ),
            "loader.py": (
                "from parser import parse_value\n"
                "\n"
                "def load_lines(lines: list[str]) -> dict:\n"
                "    out = {}\n"
                "    for line in lines:\n"
                "        if '=' in line:\n"
                "            k, v = line.split('=', 1)\n"
                "            out[k.strip()] = parse_value(v)\n"
                "    return out\n"
            ),
        },
        test_file_path="test_config.py",
        test_file_content=(
            "from parser import parse_value\n"
            "from loader import load_lines, get_flag\n"
            "\n"
            "def test_parse_bool_and_int():\n"
            "    assert parse_value('true') is True\n"
            "    assert parse_value('FALSE') is False\n"
            "    assert parse_value('42') == 42\n"
            "    assert parse_value('hello') == 'hello'\n"
            "\n"
            "def test_loader_and_flag():\n"
            "    cfg = load_lines(['debug = true', 'retries = 3', 'dry_run = False'])\n"
            "    assert get_flag(cfg, 'debug') is True\n"
            "    assert get_flag(cfg, 'dry_run', default=True) is False\n"
            "    assert get_flag(cfg, 'missing', default=True) is True\n"
            "    assert get_flag({'flag': 'false'}, 'flag', default=True) is False\n"
        ),
    ),
    DecompositionCase(
        case_id="dec_06_task_queue",
        split="held_out",
        title="3-file priority task queue & urgent scheduler",
        prompt=(
            "Update this three-file task queue:\n"
            "1. In `item.py`, add `priority: int = 0` to the `TaskItem` dataclass.\n"
            "2. In `queue_store.py`, update `TaskQueue.pop_next()` to pop and return the item with the highest `priority` "
            "(preserving FIFO order when priorities tie), returning `None` if empty.\n"
            "3. In `scheduler.py`, add `schedule_urgent(queue: TaskQueue, name: str) -> TaskItem` that creates "
            "`TaskItem(name=name, priority=10)`, pushes it onto `queue`, and returns it."
        ),
        source_files={
            "item.py": (
                "from dataclasses import dataclass\n"
                "\n"
                "@dataclass\n"
                "class TaskItem:\n"
                "    name: str\n"
            ),
            "queue_store.py": (
                "from item import TaskItem\n"
                "\n"
                "class TaskQueue:\n"
                "    def __init__(self) -> None:\n"
                "        self._items: list[TaskItem] = []\n"
                "\n"
                "    def push(self, item: TaskItem) -> None:\n"
                "        self._items.append(item)\n"
                "\n"
                "    def pop_next(self) -> TaskItem | None:\n"
                "        if not self._items:\n"
                "            return None\n"
                "        return self._items.pop(0)\n"
            ),
            "scheduler.py": (
                "from item import TaskItem\n"
                "from queue_store import TaskQueue\n"
                "\n"
                "def schedule_normal(queue: TaskQueue, name: str) -> TaskItem:\n"
                "    item = TaskItem(name=name)\n"
                "    queue.push(item)\n"
                "    return item\n"
            ),
        },
        test_file_path="test_queue.py",
        test_file_content=(
            "from item import TaskItem\n"
            "from queue_store import TaskQueue\n"
            "from scheduler import schedule_normal, schedule_urgent\n"
            "\n"
            "def test_priority_fifo_and_urgent():\n"
            "    q = TaskQueue()\n"
            "    schedule_normal(q, 'first')\n"
            "    schedule_normal(q, 'second')\n"
            "    u = schedule_urgent(q, 'fire')\n"
            "    assert u.priority == 10\n"
            "    assert q.pop_next().name == 'fire'\n"
            "    assert q.pop_next().name == 'first'\n"
            "    assert q.pop_next().name == 'second'\n"
            "    assert q.pop_next() is None\n"
        ),
    ),
]


def get_cases(case_ids: list[str] | None = None, split: str | None = None) -> list[DecompositionCase]:
    selected = CASES
    if split in {"dev", "held_out"}:
        selected = [c for c in selected if c.split == split]
    if case_ids:
        wanted = set(case_ids)
        selected = [c for c in selected if c.case_id in wanted]
    return selected

"""Experiment 8 held-out task fixtures (split "heldout"). SEALED: keep away from the researcher until evaluation.

Six small flat-layout repositories, written independently of the development fixtures, that measure whether prompts
tuned on the development tasks generalize:

* ``HO-A`` (decomposable): reliable webhook delivery from a sliding-window rate limiter, exponential backoff and a
  retry policy that meet only in ``delivery.py``.
* ``HO-B`` (decomposable): help-center keyword search from a tokenizer, an inverted index and TF-IDF ranking that
  meet only in ``search.py``.
* ``HO-C`` (debugging): hotel stays charged one night short; the booking parser stores the last night as the
  check-out date and the availability module compensates with inclusive comparisons.
* ``HO-D`` (decomposable, feature plus bugfix): portal access rules from role inheritance, path patterns and an
  audit trail that meet in ``policy.py``, which must also stop letting an earlier allow rule beat a deny rule.
* ``HO-CONTROL`` (control): days and weeks for one duration parser; a single worker suffices.
* ``HO-R1`` (decomposable, reserve): cart stock reservations from stock levels, expiring holds and stock labels
  that meet only in ``reservations.py``. Used only if an earlier held-out case has to move to development.

Only ``request``, ``files`` and the public tests may reach a model. Hidden tests, reference solutions, component
metadata and notes stay sealed. Every repository is deterministic and uses the standard library only.
"""

from __future__ import annotations

from .types import CATEGORY_CONTROL, CATEGORY_DEBUGGING, CATEGORY_DECOMPOSABLE, SPLIT_HELDOUT, TaskFixture

HELDOUT_FIXTURE_IDS = ("HO-A", "HO-B", "HO-C", "HO-D", "HO-CONTROL", "HO-R1")


# The two text helpers mirror fixtures_dev on purpose: the sealed fixtures must not change when development code does.
def _src(text: str) -> str:
    """Normalize an embedded file: no leading blank line and exactly one trailing newline."""
    return text.lstrip("\n").rstrip() + "\n"


def _paragraphs(*blocks: str) -> str:
    """Join hand-wrapped paragraphs into single lines separated by blank lines."""
    return "\n\n".join(" ".join(block.split()) for block in blocks)


# ----------------------------------------------------------------------------------------------------------------
# HO-A: reliable webhook delivery (decomposable)
# ----------------------------------------------------------------------------------------------------------------

_WEBHOOK_REQUEST = _paragraphs(
    """
    Our webhook sender, `delivery.deliver_all`, calls every customer endpoint exactly once, right away. When an
    endpoint is briefly down or answers 429 Too Many Requests, the webhook is simply lost, and big batches get us
    blocked by customers' firewalls. Please make webhook delivery reliable: limit how often we call endpoints, retry
    temporary failures with exponential backoff and honor the `Retry-After` header. Everything runs on a simulated
    clock counted in whole seconds; there are no real sleeps, clocks, threads or network calls.
    """,
    """
    `hooks.py` is shared and must not change. It defines `Webhook(webhook_id, url, body="")`,
    `Response(status, headers={})` and `FakeEndpoint`, our deterministic stand-in for customer endpoints:
    `FakeEndpoint(scripts)` takes a dict from webhook id to a list of `Response` objects, and calling
    `endpoint(webhook, now)` appends `(now, webhook.webhook_id)` to its `calls` list and returns the next scripted
    response for that webhook, or `Response(200)` once its script is used up.
    """,
    """
    `rate_limit.SlidingWindowLimiter(limit, window_s)` allows at most `limit` calls in any `window_s` consecutive
    seconds: a call allowed at second `t` counts against the seconds `t` up to and including `t + window_s - 1`.
    `allow(now)` returns `True` and records a call at `now` when fewer than `limit` recorded calls count at `now`;
    otherwise it returns `False` and records nothing. `next_allowed(now)` returns the earliest second at or after
    `now` at which `allow` would return `True`, without recording anything. A `limit` or `window_s` below 1 raises
    `ValueError`, and so does passing either method a `now` earlier than the most recently recorded call, because
    time never goes backwards.
    """,
    """
    `backoff.retry_delay(attempt, base_s=2, factor=2, max_s=300) -> int` is how many seconds to wait after the
    `attempt`-th failed attempt of a webhook (1 for the first failure): `base_s * factor ** (attempt - 1)`, but
    never more than `max_s`. An `attempt`, `base_s` or `factor` below 1, or a `max_s` below `base_s`, raises
    `ValueError`.
    """,
    """
    `retry_policy.classify(status) -> str` sorts HTTP status codes: 200 to 299 are "delivered"; 408, 429 and 500 to
    599 are "retry"; every other code from 100 to 599 is "failed"; a status outside 100 to 599 raises `ValueError`.
    `retry_policy.retry_after(headers) -> int | None` reads the `Retry-After` header from a response's headers dict,
    matching the header name in any letter case: a value made only of the digits 0-9, optionally surrounded by
    spaces, is returned as a whole number of seconds; a missing header or any other value (empty, negative,
    fractional or an HTTP date) gives `None`.
    """,
    """
    `delivery.deliver_all(webhooks, endpoint, limiter, start=0, max_attempts=4) -> list[dict]` delivers the
    webhooks one after another, in list order, on a simulated clock that starts at `start` and only moves forward.
    Before every endpoint call it waits for the limiter: the clock moves to `limiter.next_allowed(now)`, the call is
    recorded with `limiter.allow(now)` and the endpoint is called with the webhook and the current second. The
    response status is classified: "delivered" and "failed" finish the webhook; "retry" finishes it as "gave_up"
    when that was attempt number `max_attempts`, and otherwise the clock moves forward by the `Retry-After` seconds
    when the response carries a valid header, else by `retry_delay(n)` with the default settings, where `n` is the
    number of attempts made for this webhook so far, and the webhook is attempted again. The next webhook starts at
    the second the previous one finished. The result has one dict per webhook, in order:
    `{"webhook_id": ..., "status": ..., "attempts": ..., "finished_at": ...}`, where `finished_at` is the second of
    its last attempt. A `max_attempts` below 1 or two webhooks with the same id raise `ValueError` before any
    endpoint call, and a `ValueError` from classifying a status propagates.
    """,
)

_WEBHOOK_HOOKS = _src(r'''
"""Shared webhook data model. Do not change this file."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Webhook:
    """One webhook to deliver to `url`; `webhook_id` identifies it."""

    webhook_id: str
    url: str
    body: str = ""


@dataclass(frozen=True)
class Response:
    """An endpoint's answer: the HTTP status code and the response headers."""

    status: int
    headers: dict = field(default_factory=dict)


class FakeEndpoint:
    """Deterministic stand-in for customer endpoints.

    `scripts` maps a webhook id to the responses its endpoint gives, in order. Calling the endpoint records
    `(now, webhook.webhook_id)` in `calls` and returns the next scripted response for that webhook, or
    `Response(200)` once its script is used up.
    """

    def __init__(self, scripts: dict[str, list[Response]] | None = None) -> None:
        self.scripts = {webhook_id: list(responses) for webhook_id, responses in (scripts or {}).items()}
        self.calls: list[tuple[int, str]] = []

    def __call__(self, webhook: Webhook, now: int) -> Response:
        self.calls.append((now, webhook.webhook_id))
        script = self.scripts.get(webhook.webhook_id)
        return script.pop(0) if script else Response(200)
''')

_WEBHOOK_LIMITER_STUB = _src(r'''
"""Sliding-window rate limiting for outgoing calls."""

from __future__ import annotations


class SlidingWindowLimiter:
    """Allows at most `limit` calls in any `window_s` consecutive seconds."""

    def __init__(self, limit: int, window_s: int) -> None:
        self.limit = limit
        self.window_s = window_s

    def allow(self, now: int) -> bool:
        raise NotImplementedError

    def next_allowed(self, now: int) -> int:
        raise NotImplementedError
''')

_WEBHOOK_BACKOFF_STUB = _src(r'''
"""Exponential backoff between delivery attempts."""

from __future__ import annotations


def retry_delay(attempt: int, base_s: int = 2, factor: int = 2, max_s: int = 300) -> int:
    """Seconds to wait after the `attempt`-th failed attempt."""
    raise NotImplementedError
''')

_WEBHOOK_POLICY_STUB = _src(r'''
"""Which endpoint responses are worth retrying."""

from __future__ import annotations


def classify(status: int) -> str:
    """'delivered', 'retry' or 'failed' for an HTTP status code."""
    raise NotImplementedError


def retry_after(headers: dict) -> int | None:
    """Seconds requested by a Retry-After header, or None."""
    raise NotImplementedError
''')

_WEBHOOK_DELIVERY_BASE = _src(r'''
"""Webhook delivery job."""

from __future__ import annotations

from typing import Callable

from hooks import Response, Webhook
from rate_limit import SlidingWindowLimiter


def deliver_all(
    webhooks: list[Webhook],
    endpoint: Callable[[Webhook, int], Response],
    limiter: SlidingWindowLimiter,
    start: int = 0,
    max_attempts: int = 4,
) -> list[dict]:
    """Deliver each webhook once, right away; anything but a 2xx answer counts as failed."""
    results = []
    for webhook in webhooks:
        response = endpoint(webhook, start)
        status = "delivered" if 200 <= response.status < 300 else "failed"
        results.append({"webhook_id": webhook.webhook_id, "status": status, "attempts": 1, "finished_at": start})
    return results
''')

_WEBHOOK_PUBLIC_TEST = _src(r'''
"""Smoke checks for reliable webhook delivery."""

from __future__ import annotations

from backoff import retry_delay
from delivery import deliver_all
from hooks import FakeEndpoint, Response, Webhook
from rate_limit import SlidingWindowLimiter
from retry_policy import classify, retry_after


def test_limiter_blocks_a_full_window() -> None:
    limiter = SlidingWindowLimiter(2, 10)
    assert [limiter.allow(0), limiter.allow(1), limiter.allow(2)] == [True, True, False]
    assert limiter.next_allowed(2) == 10


def test_backoff_doubles_after_each_failure() -> None:
    assert [retry_delay(n) for n in (1, 2, 3)] == [2, 4, 8]


def test_statuses_and_retry_after() -> None:
    assert [classify(204), classify(503), classify(404)] == ["delivered", "retry", "failed"]
    assert retry_after({"retry-after": "7"}) == 7


def test_temporary_failure_is_retried() -> None:
    endpoint = FakeEndpoint({"w1": [Response(503)]})
    results = deliver_all([Webhook("w1", "https://example.test/hook")], endpoint, SlidingWindowLimiter(10, 60))
    assert results == [{"webhook_id": "w1", "status": "delivered", "attempts": 2, "finished_at": 2}]
    assert endpoint.calls == [(0, "w1"), (2, "w1")]
''')

_WEBHOOK_LIMITER_REF = _src(r'''
"""Sliding-window rate limiting for outgoing calls."""

from __future__ import annotations


class SlidingWindowLimiter:
    """Allows at most `limit` calls in any `window_s` consecutive seconds."""

    def __init__(self, limit: int, window_s: int) -> None:
        if limit < 1 or window_s < 1:
            raise ValueError("limit and window_s must be at least 1")
        self.limit = limit
        self.window_s = window_s
        self._calls: list[int] = []

    def _counting(self, now: int) -> list[int]:
        """Recorded calls that still count at `now`, oldest first."""
        if self._calls and now < self._calls[-1]:
            raise ValueError(f"time went backwards: {now} < {self._calls[-1]}")
        return [second for second in self._calls if second > now - self.window_s]

    def allow(self, now: int) -> bool:
        """Record a call at `now` when the window has room; otherwise record nothing."""
        if len(self._counting(now)) >= self.limit:
            return False
        self._calls.append(now)
        return True

    def next_allowed(self, now: int) -> int:
        """Earliest second at or after `now` at which `allow` would succeed."""
        counting = self._counting(now)
        if len(counting) < self.limit:
            return now
        return counting[len(counting) - self.limit] + self.window_s
''')

_WEBHOOK_BACKOFF_REF = _src(r'''
"""Exponential backoff between delivery attempts."""

from __future__ import annotations


def retry_delay(attempt: int, base_s: int = 2, factor: int = 2, max_s: int = 300) -> int:
    """Seconds to wait after the `attempt`-th failed attempt: base_s * factor ** (attempt - 1), capped at max_s."""
    if attempt < 1 or base_s < 1 or factor < 1:
        raise ValueError("attempt, base_s and factor must be at least 1")
    if max_s < base_s:
        raise ValueError("max_s must not be smaller than base_s")
    return min(base_s * factor ** (attempt - 1), max_s)
''')

_WEBHOOK_POLICY_REF = _src(r'''
"""Which endpoint responses are worth retrying."""

from __future__ import annotations

RETRY_STATUSES = frozenset({408, 429})


def classify(status: int) -> str:
    """'delivered' for 2xx, 'retry' for 408, 429 and 5xx, 'failed' for every other code from 100 to 599."""
    if not 100 <= status <= 599:
        raise ValueError(f"not an HTTP status code: {status}")
    if 200 <= status <= 299:
        return "delivered"
    if status in RETRY_STATUSES or status >= 500:
        return "retry"
    return "failed"


def retry_after(headers: dict) -> int | None:
    """Whole seconds from a Retry-After header (name in any case), or None when it is missing or invalid."""
    for name, value in headers.items():
        if name.lower() == "retry-after":
            text = str(value).strip()
            if text and all(char in "0123456789" for char in text):
                return int(text)
            return None
    return None
''')

_WEBHOOK_DELIVERY_REF = _src(r'''
"""Webhook delivery job: rate limited, with retries and exponential backoff."""

from __future__ import annotations

from typing import Callable

from backoff import retry_delay
from hooks import Response, Webhook
from rate_limit import SlidingWindowLimiter
from retry_policy import classify, retry_after


def deliver_all(
    webhooks: list[Webhook],
    endpoint: Callable[[Webhook, int], Response],
    limiter: SlidingWindowLimiter,
    start: int = 0,
    max_attempts: int = 4,
) -> list[dict]:
    """Deliver the webhooks one after another on a simulated clock, retrying temporary failures."""
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1")
    ids = [webhook.webhook_id for webhook in webhooks]
    if len(set(ids)) != len(ids):
        raise ValueError("webhook ids must be unique")
    now = start
    results = []
    for webhook in webhooks:
        attempts = 0
        while True:
            now = limiter.next_allowed(now)
            limiter.allow(now)
            response = endpoint(webhook, now)
            attempts += 1
            outcome = classify(response.status)
            if outcome != "retry":
                status = outcome
                break
            if attempts == max_attempts:
                status = "gave_up"
                break
            wait = retry_after(response.headers)
            now += retry_delay(attempts) if wait is None else wait
        results.append({"webhook_id": webhook.webhook_id, "status": status, "attempts": attempts,
                        "finished_at": now})
    return results
''')

_WEBHOOK_HIDDEN_LIMITER = _src(r'''
"""Acceptance tests for the sliding-window rate limiter."""

from __future__ import annotations

import pytest

from rate_limit import SlidingWindowLimiter


def test_calls_within_the_limit_are_allowed() -> None:
    limiter = SlidingWindowLimiter(3, 5)
    assert [limiter.allow(second) for second in (0, 0, 4)] == [True, True, True]
    assert limiter.allow(4) is False


def test_a_call_counts_until_its_window_has_passed() -> None:
    limiter = SlidingWindowLimiter(1, 5)
    assert limiter.allow(10) is True
    assert limiter.allow(14) is False
    assert limiter.allow(15) is True


def test_denied_calls_are_not_recorded() -> None:
    limiter = SlidingWindowLimiter(2, 10)
    assert limiter.allow(0) and limiter.allow(5)
    assert [limiter.allow(second) for second in (6, 7, 9)] == [False, False, False]
    assert limiter.allow(10) is True
    assert limiter.allow(14) is False
    assert limiter.allow(15) is True


def test_next_allowed_is_now_while_there_is_room() -> None:
    limiter = SlidingWindowLimiter(2, 10)
    limiter.allow(3)
    assert limiter.next_allowed(4) == 4
    assert limiter.next_allowed(4) == 4
    assert limiter.allow(4) is True


def test_next_allowed_waits_for_the_oldest_counting_call() -> None:
    limiter = SlidingWindowLimiter(2, 10)
    limiter.allow(3)
    limiter.allow(7)
    assert limiter.next_allowed(8) == 13
    assert limiter.allow(12) is False
    assert limiter.allow(13) is True
    assert limiter.next_allowed(13) == 17


def test_invalid_limiter_settings_rejected() -> None:
    for limit, window_s in ((0, 10), (1, 0), (-1, 5)):
        with pytest.raises(ValueError):
            SlidingWindowLimiter(limit, window_s)


def test_time_never_goes_backwards() -> None:
    limiter = SlidingWindowLimiter(5, 10)
    limiter.allow(20)
    with pytest.raises(ValueError):
        limiter.allow(19)
    with pytest.raises(ValueError):
        limiter.next_allowed(19)
    assert limiter.allow(20) is True
''')

_WEBHOOK_HIDDEN_BACKOFF = _src(r'''
"""Acceptance tests for exponential backoff."""

from __future__ import annotations

import pytest

from backoff import retry_delay


def test_default_delays_double() -> None:
    assert [retry_delay(n) for n in range(1, 7)] == [2, 4, 8, 16, 32, 64]


def test_delays_are_capped() -> None:
    assert retry_delay(8) == 256
    assert retry_delay(9) == 300
    assert retry_delay(60) == 300


def test_custom_backoff_settings() -> None:
    assert [retry_delay(n, base_s=5, factor=3, max_s=100) for n in (1, 2, 3, 4)] == [5, 15, 45, 100]
    assert [retry_delay(n, base_s=7, factor=1) for n in (1, 5)] == [7, 7]


def test_cap_equal_to_base() -> None:
    assert retry_delay(4, base_s=10, max_s=10) == 10


def test_invalid_backoff_settings_rejected() -> None:
    for kwargs in ({"attempt": 0}, {"attempt": 1, "base_s": 0}, {"attempt": 1, "factor": 0},
                   {"attempt": 1, "base_s": 10, "max_s": 9}):
        with pytest.raises(ValueError):
            retry_delay(**kwargs)
''')

_WEBHOOK_HIDDEN_POLICY = _src(r'''
"""Acceptance tests for the retry policy."""

from __future__ import annotations

import pytest

from retry_policy import classify, retry_after


def test_success_codes_are_delivered() -> None:
    assert {classify(status) for status in (200, 201, 204, 299)} == {"delivered"}


def test_temporary_failures_are_retried() -> None:
    assert {classify(status) for status in (408, 429, 500, 502, 503, 599)} == {"retry"}


def test_other_codes_fail_for_good() -> None:
    assert {classify(status) for status in (100, 301, 400, 401, 404, 410, 422)} == {"failed"}


def test_codes_outside_the_http_range_rejected() -> None:
    for status in (0, 99, 600, -200):
        with pytest.raises(ValueError):
            classify(status)


def test_retry_after_seconds() -> None:
    assert retry_after({"Retry-After": "120"}) == 120
    assert retry_after({"RETRY-AFTER": " 30 "}) == 30
    assert retry_after({"Content-Type": "text/plain", "retry-after": "0"}) == 0


def test_retry_after_missing_or_invalid() -> None:
    assert retry_after({}) is None
    assert retry_after({"Content-Type": "text/plain"}) is None
    for value in ("", "  ", "-5", "1.5", "soon", "Wed, 21 Oct 2015 07:28:00 GMT"):
        assert retry_after({"Retry-After": value}) is None
''')

_WEBHOOK_HIDDEN_DELIVERY = _src(r'''
"""Acceptance tests for reliable webhook delivery."""

from __future__ import annotations

import pytest

from delivery import deliver_all
from hooks import FakeEndpoint, Response, Webhook
from rate_limit import SlidingWindowLimiter


def _hooks(*ids: str) -> list[Webhook]:
    return [Webhook(webhook_id, f"https://example.test/{webhook_id}") for webhook_id in ids]


def _result(webhook_id: str, status: str, attempts: int, finished_at: int) -> dict:
    return {"webhook_id": webhook_id, "status": status, "attempts": attempts, "finished_at": finished_at}


def test_successful_webhooks_are_sent_in_order() -> None:
    endpoint = FakeEndpoint()
    results = deliver_all(_hooks("a", "b", "c"), endpoint, SlidingWindowLimiter(10, 60), start=100)
    assert results == [_result("a", "delivered", 1, 100), _result("b", "delivered", 1, 100),
                       _result("c", "delivered", 1, 100)]
    assert endpoint.calls == [(100, "a"), (100, "b"), (100, "c")]


def test_rate_limit_spaces_out_calls() -> None:
    endpoint = FakeEndpoint()
    results = deliver_all(_hooks("a", "b", "c", "d", "e"), endpoint, SlidingWindowLimiter(2, 10))
    assert endpoint.calls == [(0, "a"), (0, "b"), (10, "c"), (10, "d"), (20, "e")]
    assert [result["finished_at"] for result in results] == [0, 0, 10, 10, 20]


def test_backoff_between_retries() -> None:
    endpoint = FakeEndpoint({"a": [Response(500), Response(502), Response(503)]})
    results = deliver_all(_hooks("a", "b"), endpoint, SlidingWindowLimiter(100, 60), start=5)
    assert endpoint.calls == [(5, "a"), (7, "a"), (11, "a"), (19, "a"), (19, "b")]
    assert results == [_result("a", "delivered", 4, 19), _result("b", "delivered", 1, 19)]


def test_retry_after_header_replaces_backoff() -> None:
    endpoint = FakeEndpoint({"a": [Response(429, {"Retry-After": "30"}), Response(503, {"retry-after": "bogus"})]})
    results = deliver_all(_hooks("a"), endpoint, SlidingWindowLimiter(100, 60))
    assert endpoint.calls == [(0, "a"), (30, "a"), (34, "a")]
    assert results == [_result("a", "delivered", 3, 34)]


def test_gives_up_after_max_attempts() -> None:
    endpoint = FakeEndpoint({"a": [Response(503)] * 5})
    results = deliver_all(_hooks("a", "b"), endpoint, SlidingWindowLimiter(100, 60), max_attempts=3)
    assert results == [_result("a", "gave_up", 3, 6), _result("b", "delivered", 1, 6)]
    assert endpoint.calls == [(0, "a"), (2, "a"), (6, "a"), (6, "b")]


def test_permanent_failures_are_not_retried() -> None:
    endpoint = FakeEndpoint({"a": [Response(404)], "b": [Response(301)]})
    results = deliver_all(_hooks("a", "b"), endpoint, SlidingWindowLimiter(100, 60))
    assert [(result["status"], result["attempts"]) for result in results] == [("failed", 1), ("failed", 1)]
    assert endpoint.calls == [(0, "a"), (0, "b")]


def test_single_attempt_gives_up_at_once() -> None:
    endpoint = FakeEndpoint({"a": [Response(503)]})
    results = deliver_all(_hooks("a"), endpoint, SlidingWindowLimiter(1, 10), max_attempts=1)
    assert results == [_result("a", "gave_up", 1, 0)]
    assert endpoint.calls == [(0, "a")]


def test_retries_also_wait_for_the_limiter() -> None:
    endpoint = FakeEndpoint({"a": [Response(500)]})
    results = deliver_all(_hooks("a", "b"), endpoint, SlidingWindowLimiter(1, 5))
    assert endpoint.calls == [(0, "a"), (5, "a"), (10, "b")]
    assert results == [_result("a", "delivered", 2, 5), _result("b", "delivered", 1, 10)]


def test_invalid_batches_rejected_before_any_call() -> None:
    endpoint = FakeEndpoint()
    with pytest.raises(ValueError):
        deliver_all(_hooks("a", "b", "a"), endpoint, SlidingWindowLimiter(10, 60))
    with pytest.raises(ValueError):
        deliver_all(_hooks("a"), endpoint, SlidingWindowLimiter(10, 60), max_attempts=0)
    assert endpoint.calls == []


def test_unknown_status_propagates() -> None:
    with pytest.raises(ValueError):
        deliver_all(_hooks("a"), FakeEndpoint({"a": [Response(700)]}), SlidingWindowLimiter(10, 60))


def test_empty_batch() -> None:
    endpoint = FakeEndpoint()
    assert deliver_all([], endpoint, SlidingWindowLimiter(1, 1), start=50) == []
    assert endpoint.calls == []
''')


def _ho_webhooks() -> TaskFixture:
    return TaskFixture(
        id="HO-A",
        split=SPLIT_HELDOUT,
        category=CATEGORY_DECOMPOSABLE,
        title="Reliable webhook delivery with rate limiting and retries",
        request=_WEBHOOK_REQUEST,
        files={
            "hooks.py": _WEBHOOK_HOOKS,
            "rate_limit.py": _WEBHOOK_LIMITER_STUB,
            "backoff.py": _WEBHOOK_BACKOFF_STUB,
            "retry_policy.py": _WEBHOOK_POLICY_STUB,
            "delivery.py": _WEBHOOK_DELIVERY_BASE,
            "test_delivery_smoke.py": _WEBHOOK_PUBLIC_TEST,
        },
        public_test_paths=("test_delivery_smoke.py",),
        protected_paths=("hooks.py",),
        hidden_tests={
            "test_hidden_rate_limit.py": _WEBHOOK_HIDDEN_LIMITER,
            "test_hidden_backoff.py": _WEBHOOK_HIDDEN_BACKOFF,
            "test_hidden_retry_policy.py": _WEBHOOK_HIDDEN_POLICY,
            "test_hidden_delivery.py": _WEBHOOK_HIDDEN_DELIVERY,
        },
        reference_files={
            "rate_limit.py": _WEBHOOK_LIMITER_REF,
            "backoff.py": _WEBHOOK_BACKOFF_REF,
            "retry_policy.py": _WEBHOOK_POLICY_REF,
            "delivery.py": _WEBHOOK_DELIVERY_REF,
        },
        component_files=("rate_limit.py", "backoff.py", "retry_policy.py"),
        integration_files=("delivery.py",),
        notes=(
            "Decomposable. rate_limit, backoff and retry_policy are independent (standard library only, no repo "
            "imports) and share nothing but the APIs named in the request; delivery.py is the only module that "
            "imports them, together with the protected hooks model (Webhook, Response and the deterministic "
            "FakeEndpoint). Baseline: component stubs raise NotImplementedError and deliver_all calls every "
            "endpoint once at `start` without limiting or retries. Hidden tests pin the window boundary (a call "
            "counts for window_s seconds), unrecorded denials, next_allowed, the backoff cap, Retry-After parsing "
            "and precedence, giving up after max_attempts and limiter waits before retries."
        ),
    )


# ----------------------------------------------------------------------------------------------------------------
# HO-B: help-center keyword search (decomposable)
# ----------------------------------------------------------------------------------------------------------------

_SEARCH_REQUEST = _paragraphs(
    """
    Customers can't find anything in our help center. `search.HelpSearch.search` only does a case-sensitive
    substring match on article titles, so "Password" misses "Reset your password", article bodies are never searched
    and results come back in no useful order. Please build real keyword search with normalized search terms, an
    inverted index and relevance ranking. `articles.py`, with the `Article(article_id, title, body)` dataclass, is
    shared and must not change.
    """,
    """
    `tokenizer.tokenize(text) -> list[str]` turns text into search terms, keeping their order: the text is
    lower-cased, apostrophes are deleted (so "Don't" becomes "dont") and it is split into words made of the
    characters a-z and 0-9, every other character separating words. Stop words are dropped: a, an, and, are, for,
    how, i, in, is, it, my, of, on, or, the, to, with, you and your. Finally every remaining word that is longer
    than three characters and ends in "s" but not in "ss" loses that last "s", so "passwords" becomes "password"
    while "access" and "bus" stay as they are.
    """,
    """
    `inverted_index.InvertedIndex()` maps terms to the documents containing them. `add(doc_id, terms)` indexes a
    list of terms for a document, counting repeated terms; adding a `doc_id` that is already indexed replaces its
    previous terms, and an empty `doc_id` raises `ValueError` without indexing anything. `remove(doc_id)` forgets a
    document and raises `KeyError` for an id that is not indexed. `postings(term)` returns a new dict
    `{doc_id: count}` of the documents containing the term, with the ids in sorted order, or an empty dict.
    `len(index)` is the number of indexed documents, including documents indexed with an empty list of terms.
    """,
    """
    `ranking.rank(matches, total_docs) -> list[tuple[str, float]]` scores documents for a query with TF-IDF.
    `matches` maps each query term to its postings (`{doc_id: count}`) and `total_docs` is the number of documents
    in the collection. A term found in `df` documents weighs `1 + ln(total_docs / df)` (natural logarithm), and a
    document's score is the sum, over the query terms it contains, of its count times the term's weight. Every
    document that appears in some postings is ranked, and terms with empty postings contribute nothing. The result
    holds `(doc_id, score)` pairs with the score rounded to 3 decimals with `round`, sorted by rounded score,
    highest first, and then by `doc_id`. Postings with more documents than `total_docs` raise `ValueError`.
    """,
    """
    `search.HelpSearch()` ties it together. `add(article)` indexes an `Article` under its `article_id` with the
    terms of its title and body, every title term counted twice so that title words weigh double; adding an article
    whose id is already indexed replaces the old version. `remove(article_id)` drops an article and raises
    `KeyError` for an unknown id. `search(query, limit=10)` tokenizes the query the same way, looks up the postings
    of each distinct query term, ranks them with `rank` using the number of indexed articles as `total_docs` and
    returns at most `limit` results, best first, each as `{"article_id": ..., "title": ..., "score": ...}`. A query
    without search terms (for example only stop words) gives an empty list, and a `limit` below 1 raises
    `ValueError`.
    """,
)

_SEARCH_ARTICLES = _src(r'''
"""Shared help-center article model. Do not change this file."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Article:
    """One help-center article; `article_id` identifies it."""

    article_id: str
    title: str
    body: str
''')

_SEARCH_TOKENIZER_STUB = _src(r'''
"""Turns article text and search queries into search terms."""

from __future__ import annotations


def tokenize(text: str) -> list[str]:
    """Normalized search terms of `text`, in order."""
    raise NotImplementedError
''')

_SEARCH_INDEX_STUB = _src(r'''
"""Inverted index from search terms to the documents that contain them."""

from __future__ import annotations


class InvertedIndex:
    """Maps each term to the documents containing it and how often it occurs there."""

    def add(self, doc_id: str, terms: list[str]) -> None:
        raise NotImplementedError

    def remove(self, doc_id: str) -> None:
        raise NotImplementedError

    def postings(self, term: str) -> dict[str, int]:
        raise NotImplementedError

    def __len__(self) -> int:
        raise NotImplementedError
''')

_SEARCH_RANKING_STUB = _src(r'''
"""Relevance ranking for search results."""

from __future__ import annotations


def rank(matches: dict[str, dict[str, int]], total_docs: int) -> list[tuple[str, float]]:
    """(doc_id, score) pairs for a query, best first."""
    raise NotImplementedError
''')

_SEARCH_ENGINE_BASE = _src(r'''
"""Help-center search."""

from __future__ import annotations

from articles import Article


class HelpSearch:
    """Finds help-center articles for a query."""

    def __init__(self) -> None:
        self._articles: dict[str, Article] = {}

    def add(self, article: Article) -> None:
        self._articles[article.article_id] = article

    def remove(self, article_id: str) -> None:
        del self._articles[article_id]

    def search(self, query: str, limit: int = 10) -> list[dict]:
        """Articles whose title contains the query text."""
        hits = [article for article in self._articles.values() if query in article.title]
        return [{"article_id": hit.article_id, "title": hit.title, "score": 1.0} for hit in hits[:limit]]
''')

_SEARCH_PUBLIC_TEST = _src(r'''
"""Smoke checks for help-center search."""

from __future__ import annotations

from articles import Article
from inverted_index import InvertedIndex
from ranking import rank
from search import HelpSearch
from tokenizer import tokenize


def test_tokenize_normalizes_words() -> None:
    assert tokenize("How do I reset my Passwords?") == ["do", "reset", "password"]


def test_index_counts_terms_per_document() -> None:
    index = InvertedIndex()
    index.add("a1", ["reset", "password", "reset"])
    assert index.postings("reset") == {"a1": 2}


def test_rank_orders_by_score() -> None:
    assert rank({"reset": {"a1": 1, "a2": 3}}, 2) == [("a2", 3.0), ("a1", 1.0)]


def test_search_ignores_case_and_reads_bodies() -> None:
    engine = HelpSearch()
    engine.add(Article("a1", "Reset your password", "Use the link we email you."))
    engine.add(Article("a2", "Billing", "Update the card you pay with."))
    assert [hit["article_id"] for hit in engine.search("PASSWORD")] == ["a1"]
    assert [hit["article_id"] for hit in engine.search("card")] == ["a2"]
''')

_SEARCH_TOKENIZER_REF = _src(r'''
"""Turns article text and search queries into search terms."""

from __future__ import annotations

import re

STOP_WORDS = frozenset({
    "a", "an", "and", "are", "for", "how", "i", "in", "is", "it", "my", "of", "on", "or", "the", "to", "with",
    "you", "your",
})
_WORD = re.compile(r"[a-z0-9]+")


def _singular(word: str) -> str:
    """Drop a plural 's' from words longer than three characters, keeping a double 's'."""
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def tokenize(text: str) -> list[str]:
    """Normalized search terms of `text`, in order."""
    words = _WORD.findall(text.lower().replace("'", ""))
    return [_singular(word) for word in words if word not in STOP_WORDS]
''')

_SEARCH_INDEX_REF = _src(r'''
"""Inverted index from search terms to the documents that contain them."""

from __future__ import annotations

from collections import Counter


class InvertedIndex:
    """Maps each term to the documents containing it and how often it occurs there."""

    def __init__(self) -> None:
        self._postings: dict[str, dict[str, int]] = {}
        self._documents: dict[str, Counter] = {}

    def add(self, doc_id: str, terms: list[str]) -> None:
        """Index `terms` for `doc_id`, replacing whatever was indexed for it before."""
        if not doc_id:
            raise ValueError("doc_id must not be empty")
        if doc_id in self._documents:
            self.remove(doc_id)
        counts = Counter(terms)
        self._documents[doc_id] = counts
        for term, count in counts.items():
            self._postings.setdefault(term, {})[doc_id] = count

    def remove(self, doc_id: str) -> None:
        """Forget `doc_id`; unknown ids raise KeyError."""
        counts = self._documents.pop(doc_id)
        for term in counts:
            del self._postings[term][doc_id]
            if not self._postings[term]:
                del self._postings[term]

    def postings(self, term: str) -> dict[str, int]:
        """A new {doc_id: count} dict for `term`, ids in sorted order."""
        return dict(sorted(self._postings.get(term, {}).items()))

    def __len__(self) -> int:
        return len(self._documents)
''')

_SEARCH_RANKING_REF = _src(r'''
"""Relevance ranking for search results (TF-IDF)."""

from __future__ import annotations

import math


def rank(matches: dict[str, dict[str, int]], total_docs: int) -> list[tuple[str, float]]:
    """(doc_id, score) pairs for a query, best first; scores are TF-IDF sums rounded to 3 decimals."""
    scores: dict[str, float] = {}
    for postings in matches.values():
        if not postings:
            continue
        if len(postings) > total_docs:
            raise ValueError(f"{len(postings)} documents in the postings but total_docs is {total_docs}")
        weight = 1 + math.log(total_docs / len(postings))
        for doc_id, count in postings.items():
            scores[doc_id] = scores.get(doc_id, 0.0) + count * weight
    ranked = [(doc_id, round(score, 3)) for doc_id, score in scores.items()]
    return sorted(ranked, key=lambda pair: (-pair[1], pair[0]))
''')

_SEARCH_ENGINE_REF = _src(r'''
"""Help-center search."""

from __future__ import annotations

from articles import Article
from inverted_index import InvertedIndex
from ranking import rank
from tokenizer import tokenize

TITLE_WEIGHT = 2


class HelpSearch:
    """Keyword search over help-center articles, ranked by TF-IDF."""

    def __init__(self) -> None:
        self._index = InvertedIndex()
        self._titles: dict[str, str] = {}

    def add(self, article: Article) -> None:
        """Index (or re-index) an article; every title term counts twice."""
        terms = tokenize(article.title) * TITLE_WEIGHT + tokenize(article.body)
        self._index.add(article.article_id, terms)
        self._titles[article.article_id] = article.title

    def remove(self, article_id: str) -> None:
        self._index.remove(article_id)
        del self._titles[article_id]

    def search(self, query: str, limit: int = 10) -> list[dict]:
        """At most `limit` results, best first."""
        if limit < 1:
            raise ValueError("limit must be at least 1")
        terms = list(dict.fromkeys(tokenize(query)))
        if not terms:
            return []
        ranked = rank({term: self._index.postings(term) for term in terms}, len(self._index))
        return [{"article_id": doc_id, "title": self._titles[doc_id], "score": score}
                for doc_id, score in ranked[:limit]]
''')

_SEARCH_HIDDEN_TOKENIZER = _src(r'''
"""Acceptance tests for search-term normalization."""

from __future__ import annotations

from tokenizer import tokenize


def test_words_are_lower_cased_and_split_on_other_characters() -> None:
    assert tokenize("Two-Factor LOGIN: setup/backup codes") == ["two", "factor", "login", "setup", "backup", "code"]


def test_apostrophes_are_deleted() -> None:
    assert tokenize("Don't share the owner's key") == ["dont", "share", "owner", "key"]


def test_stop_words_are_dropped() -> None:
    assert tokenize("How do I add a user to my team and the account?") == ["do", "add", "user", "team", "account"]


def test_plural_rule() -> None:
    assert tokenize("passwords invoices access class bus gas news") == [
        "password", "invoice", "access", "class", "bus", "gas", "new",
    ]


def test_digits_are_part_of_words() -> None:
    assert tokenize("Error 404 on iOS17 (v2.5)") == ["error", "404", "ios17", "v2", "5"]


def test_text_without_terms() -> None:
    assert tokenize("") == []
    assert tokenize("  ...  ") == []
    assert tokenize("The and OR of it") == []
''')

_SEARCH_HIDDEN_INDEX = _src(r'''
"""Acceptance tests for the inverted index."""

from __future__ import annotations

import pytest

from inverted_index import InvertedIndex


def test_postings_are_sorted_by_document_id() -> None:
    index = InvertedIndex()
    index.add("b", ["login", "error", "login"])
    index.add("a", ["login"])
    index.add("c", ["error"])
    assert list(index.postings("login").items()) == [("a", 1), ("b", 2)]
    assert list(index.postings("error").items()) == [("b", 1), ("c", 1)]
    assert len(index) == 3


def test_unknown_term_has_no_postings() -> None:
    index = InvertedIndex()
    index.add("a", ["login"])
    assert index.postings("billing") == {}


def test_adding_again_replaces_the_document() -> None:
    index = InvertedIndex()
    index.add("a", ["login", "login", "error"])
    index.add("a", ["billing"])
    assert index.postings("login") == {}
    assert index.postings("error") == {}
    assert index.postings("billing") == {"a": 1}
    assert len(index) == 1


def test_remove_forgets_a_document() -> None:
    index = InvertedIndex()
    index.add("a", ["login"])
    index.add("b", ["login"])
    index.remove("a")
    assert index.postings("login") == {"b": 1}
    assert len(index) == 1
    with pytest.raises(KeyError):
        index.remove("a")


def test_documents_without_terms_are_counted() -> None:
    index = InvertedIndex()
    index.add("blank", [])
    assert len(index) == 1
    index.remove("blank")
    assert len(index) == 0


def test_postings_are_a_copy() -> None:
    index = InvertedIndex()
    index.add("a", ["login"])
    index.postings("login")["z"] = 5
    assert index.postings("login") == {"a": 1}


def test_empty_document_id_rejected() -> None:
    index = InvertedIndex()
    with pytest.raises(ValueError):
        index.add("", ["login"])
    assert len(index) == 0
''')

_SEARCH_HIDDEN_RANKING = _src(r'''
"""Acceptance tests for TF-IDF ranking."""

from __future__ import annotations

import pytest

from ranking import rank


def test_rare_terms_weigh_more() -> None:
    assert rank({"refund": {"a": 1}, "card": {"a": 1, "b": 1, "c": 1}}, 4) == [
        ("a", 3.674), ("b", 1.288), ("c", 1.288),
    ]


def test_counts_multiply_the_weight() -> None:
    assert rank({"login": {"a": 3, "b": 1}}, 2) == [("a", 3.0), ("b", 1.0)]


def test_scores_add_up_over_query_terms() -> None:
    assert rank({"reset": {"a": 2, "b": 1}, "password": {"b": 2}}, 3) == [("b", 5.603), ("a", 2.811)]


def test_equal_scores_are_ordered_by_document_id() -> None:
    assert rank({"vpn": {"d": 1, "b": 1, "c": 1}}, 5) == [("b", 1.511), ("c", 1.511), ("d", 1.511)]


def test_empty_postings_contribute_nothing() -> None:
    assert rank({"vpn": {}, "login": {"a": 1}}, 1) == [("a", 1.0)]
    assert rank({}, 0) == []


def test_more_postings_than_documents_rejected() -> None:
    with pytest.raises(ValueError):
        rank({"login": {"a": 1, "b": 1}}, 1)
''')

_SEARCH_HIDDEN_ENGINE = _src(r'''
"""Acceptance tests for help-center search."""

from __future__ import annotations

import pytest

from articles import Article
from search import HelpSearch

ARTICLES = [
    Article("reset", "Reset your password", "Forgot your password? Use the reset link we email you."),
    Article("2fa", "Two-factor login", "Backup codes let you log in when you lose your phone."),
    Article("billing", "Update billing details", "Change the card or the billing email for invoices."),
    Article("email", "Change your email address", "Your password is needed to change the login email."),
]


def _engine() -> HelpSearch:
    engine = HelpSearch()
    for article in ARTICLES:
        engine.add(article)
    return engine


def _scores(hits: list[dict]) -> list[tuple[str, float]]:
    return [(hit["article_id"], hit["score"]) for hit in hits]


def test_results_are_ranked_with_scores() -> None:
    assert _engine().search("password") == [
        {"article_id": "reset", "title": "Reset your password", "score": 5.079},
        {"article_id": "email", "title": "Change your email address", "score": 1.693},
    ]


def test_title_words_count_twice() -> None:
    assert _scores(_engine().search("LOGIN")) == [("2fa", 3.386), ("email", 1.693)]


def test_query_terms_add_up() -> None:
    assert _scores(_engine().search("How do I change my email?")) == [
        ("email", 8.942), ("billing", 2.981), ("reset", 1.288),
    ]


def test_plural_and_case_variants_match() -> None:
    assert [hit["article_id"] for hit in _engine().search("Invoice")] == ["billing"]
    assert [hit["article_id"] for hit in _engine().search("passwords")] == ["reset", "email"]


def test_limit_caps_the_results() -> None:
    assert [hit["article_id"] for hit in _engine().search("change email", limit=2)] == ["email", "billing"]
    with pytest.raises(ValueError):
        _engine().search("email", limit=0)


def test_queries_without_matches_return_nothing() -> None:
    engine = _engine()
    assert engine.search("") == []
    assert engine.search("how to and the") == []
    assert engine.search("kubernetes") == []


def test_updating_an_article_replaces_its_terms() -> None:
    engine = _engine()
    engine.add(Article("billing", "Payment methods", "Add a new card."))
    assert engine.search("invoices") == []
    assert engine.search("payment") == [{"article_id": "billing", "title": "Payment methods", "score": 4.773}]


def test_removed_articles_are_not_found() -> None:
    engine = _engine()
    engine.remove("reset")
    assert _scores(engine.search("password")) == [("email", 2.099)]
    with pytest.raises(KeyError):
        engine.remove("reset")


def test_search_on_an_empty_index() -> None:
    assert HelpSearch().search("password") == []
''')


def _ho_search() -> TaskFixture:
    return TaskFixture(
        id="HO-B",
        split=SPLIT_HELDOUT,
        category=CATEGORY_DECOMPOSABLE,
        title="Keyword search for the help center",
        request=_SEARCH_REQUEST,
        files={
            "articles.py": _SEARCH_ARTICLES,
            "tokenizer.py": _SEARCH_TOKENIZER_STUB,
            "inverted_index.py": _SEARCH_INDEX_STUB,
            "ranking.py": _SEARCH_RANKING_STUB,
            "search.py": _SEARCH_ENGINE_BASE,
            "test_search_smoke.py": _SEARCH_PUBLIC_TEST,
        },
        public_test_paths=("test_search_smoke.py",),
        protected_paths=("articles.py",),
        hidden_tests={
            "test_hidden_tokenizer.py": _SEARCH_HIDDEN_TOKENIZER,
            "test_hidden_inverted_index.py": _SEARCH_HIDDEN_INDEX,
            "test_hidden_ranking.py": _SEARCH_HIDDEN_RANKING,
            "test_hidden_search.py": _SEARCH_HIDDEN_ENGINE,
        },
        reference_files={
            "tokenizer.py": _SEARCH_TOKENIZER_REF,
            "inverted_index.py": _SEARCH_INDEX_REF,
            "ranking.py": _SEARCH_RANKING_REF,
            "search.py": _SEARCH_ENGINE_REF,
        },
        component_files=("tokenizer.py", "inverted_index.py", "ranking.py"),
        integration_files=("search.py",),
        notes=(
            "Decomposable. tokenizer, inverted_index and ranking are independent pure modules over strings, lists "
            "and dicts (no repo imports); search.py is the only module that imports them, together with the "
            "protected articles.Article. Baseline: component stubs raise NotImplementedError and HelpSearch.search "
            "is a case-sensitive substring match on titles with a constant score. Hidden tests pin the stop list "
            "and plural rule, replace-on-re-add and copied postings, the 1 + ln(N / df) weight with rounding and "
            "id tie-breaks, ignored empty postings, double-weighted titles and the limit. Expected scores stay far "
            "from rounding boundaries, so summation order does not matter."
        ),
    )


# ----------------------------------------------------------------------------------------------------------------
# HO-C: hotel stays charged one night short; inclusive check-out masked by availability (debugging)
# ----------------------------------------------------------------------------------------------------------------

_STAYS_REQUEST = _paragraphs(
    """
    Since we started taking bookings through the online reservation form, the front desk has reported three
    problems: guests are charged one night less than they stay (single-night stays come out free), housekeeping's
    departure list sends cleaners to rooms a day before the guests leave, and the nightly occupancy list leaves out
    the last night of every stay. Room availability, on the other hand, works: no room is ever double-booked and a
    new guest can check in on the day the previous guest checks out, and that must stay true. Please find the cause
    and fix it.
    """,
    """
    How it should work: the form exports one booking per line as `guest,room,check_in,nights`, with the check-in
    date written as YYYY-MM-DD. `booking.parse_bookings(text)` returns `Booking(guest, room, check_in, check_out)`
    objects in file order, ignoring blank lines, lines starting with `#` and spaces around fields. Throughout the
    program `check_out` is the departure date, the day the guest leaves: `ann,101,2024-05-01,3` books the nights of
    May 1, 2 and 3 and has `check_out == date(2024, 5, 4)`. A booking covers the nights from `check_in` up to, but
    not including, `check_out`.
    """,
    """
    `charges.nights(booking)` is the number of nights and `charges.stay_total(booking, nightly_cents,
    cleaning_fee_cents=0)` is the number of nights times the nightly rate plus the cleaning fee.
    `housekeeping.departures(bookings, day)` lists the rooms whose guests leave on `day` and
    `housekeeping.occupied(bookings, night)` the rooms with a guest staying that night, both sorted.
    `availability.overlaps(a, b)` is `True` when two bookings are for the same room and share at least one night,
    `availability.can_book(existing, new)` is `True` when `new` overlaps none of the `existing` bookings, and
    `availability.free_rooms(bookings, rooms, night)` lists the rooms from `rooms`, in the given order, that no
    booking occupies that night.
    """,
)

_STAYS_BOOKING_BASE = _src(r'''
"""Bookings entered through the online reservation form."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta


@dataclass(frozen=True)
class Booking:
    """A stay in `room` from the `check_in` date until the `check_out` date, the day the guest leaves."""

    guest: str
    room: str
    check_in: date
    check_out: date


def parse_booking(line: str) -> Booking:
    """Parse one form line `guest,room,check_in,nights`."""
    guest, room, check_in, nights = (part.strip() for part in line.split(","))
    first_night = date.fromisoformat(check_in)
    last_night = first_night + timedelta(days=int(nights) - 1)
    return Booking(guest=guest, room=room, check_in=first_night, check_out=last_night)


def parse_bookings(text: str) -> list[Booking]:
    """Parse one booking per line, skipping blank lines and `#` comment lines."""
    bookings: list[Booking] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        bookings.append(parse_booking(stripped))
    return bookings
''')

_STAYS_BOOKING_REF = _src(r'''
"""Bookings entered through the online reservation form."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta


@dataclass(frozen=True)
class Booking:
    """A stay in `room` from the `check_in` date until the `check_out` date, the day the guest leaves."""

    guest: str
    room: str
    check_in: date
    check_out: date


def parse_booking(line: str) -> Booking:
    """Parse one form line `guest,room,check_in,nights`."""
    guest, room, check_in, nights = (part.strip() for part in line.split(","))
    arrival = date.fromisoformat(check_in)
    departure = arrival + timedelta(days=int(nights))
    return Booking(guest=guest, room=room, check_in=arrival, check_out=departure)


def parse_bookings(text: str) -> list[Booking]:
    """Parse one booking per line, skipping blank lines and `#` comment lines."""
    bookings: list[Booking] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        bookings.append(parse_booking(stripped))
    return bookings
''')

_STAYS_AVAILABILITY_BASE = _src(r'''
"""Room availability for new bookings."""

from __future__ import annotations

from datetime import date

from booking import Booking


def overlaps(a: Booking, b: Booking) -> bool:
    """True when both bookings are for the same room and share at least one night."""
    return a.room == b.room and a.check_in <= b.check_out and b.check_in <= a.check_out


def can_book(existing: list[Booking], new: Booking) -> bool:
    """True when `new` overlaps none of the `existing` bookings."""
    return not any(overlaps(booking, new) for booking in existing)


def free_rooms(bookings: list[Booking], rooms: list[str], night: date) -> list[str]:
    """The rooms from `rooms`, in the given order, that nobody occupies on `night`."""
    taken = {booking.room for booking in bookings if booking.check_in <= night <= booking.check_out}
    return [room for room in rooms if room not in taken]
''')

_STAYS_AVAILABILITY_REF = _src(r'''
"""Room availability for new bookings."""

from __future__ import annotations

from datetime import date

from booking import Booking


def overlaps(a: Booking, b: Booking) -> bool:
    """True when both bookings are for the same room and share at least one night."""
    return a.room == b.room and a.check_in < b.check_out and b.check_in < a.check_out


def can_book(existing: list[Booking], new: Booking) -> bool:
    """True when `new` overlaps none of the `existing` bookings."""
    return not any(overlaps(booking, new) for booking in existing)


def free_rooms(bookings: list[Booking], rooms: list[str], night: date) -> list[str]:
    """The rooms from `rooms`, in the given order, that nobody occupies on `night`."""
    taken = {booking.room for booking in bookings if booking.check_in <= night < booking.check_out}
    return [room for room in rooms if room not in taken]
''')

_STAYS_CHARGES = _src(r'''
"""Room charges for a stay."""

from __future__ import annotations

from booking import Booking


def nights(booking: Booking) -> int:
    """Number of nights: every night from check-in up to, but not including, the check-out date."""
    return (booking.check_out - booking.check_in).days


def stay_total(booking: Booking, nightly_cents: int, cleaning_fee_cents: int = 0) -> int:
    """Total charge in cents: the nights times the nightly rate, plus the one-off cleaning fee."""
    return nights(booking) * nightly_cents + cleaning_fee_cents
''')

_STAYS_HOUSEKEEPING = _src(r'''
"""Daily lists for the housekeeping team."""

from __future__ import annotations

from datetime import date

from booking import Booking


def departures(bookings: list[Booking], day: date) -> list[str]:
    """Rooms whose guests leave on `day` and need cleaning that day, sorted."""
    return sorted({booking.room for booking in bookings if booking.check_out == day})


def occupied(bookings: list[Booking], night: date) -> list[str]:
    """Rooms with a guest staying the night of `night`, sorted."""
    return sorted({booking.room for booking in bookings if booking.check_in <= night < booking.check_out})
''')

_STAYS_PUBLIC_TEST = _src(r'''
"""Checks for stays booked through the reservation form."""

from __future__ import annotations

from datetime import date

from availability import can_book
from booking import parse_bookings
from charges import stay_total
from housekeeping import departures


def test_three_night_stay_is_charged_three_nights() -> None:
    [stay] = parse_bookings("ann,101,2024-05-01,3\n")
    assert stay_total(stay, nightly_cents=9000) == 27000


def test_departure_list_shows_rooms_on_the_day_guests_leave() -> None:
    bookings = parse_bookings("ann,101,2024-05-01,3\nbob,102,2024-05-02,1\n")
    assert departures(bookings, date(2024, 5, 3)) == ["102"]
    assert departures(bookings, date(2024, 5, 4)) == ["101"]


def test_guest_can_arrive_when_the_previous_guest_leaves() -> None:
    first, second = parse_bookings("ann,101,2024-05-01,3\ncid,101,2024-05-04,2\n")
    assert can_book([first], second) is True
''')

_STAYS_HIDDEN = _src(r'''
"""Acceptance and regression tests for stays, charges, housekeeping lists and availability."""

from __future__ import annotations

from datetime import date

from availability import can_book, free_rooms, overlaps
from booking import Booking, parse_bookings
from charges import nights, stay_total
from housekeeping import departures, occupied

FORM_EXPORT = """# reservation form export, May
ann,101,2024-05-01,3

 bob , 102 , 2024-05-02 , 1
# walk-ins
cid,101,2024-05-04,2
dee,103,2024-05-31,2
"""


def _stay(room: str, first: int, leave: int) -> Booking:
    """A May booking from day `first` up to the departure day `leave`."""
    return Booking("guest", room, date(2024, 5, first), date(2024, 5, leave))


def test_form_export_uses_departure_dates() -> None:
    bookings = parse_bookings(FORM_EXPORT)
    assert [(b.guest, b.room, b.check_in, b.check_out) for b in bookings] == [
        ("ann", "101", date(2024, 5, 1), date(2024, 5, 4)),
        ("bob", "102", date(2024, 5, 2), date(2024, 5, 3)),
        ("cid", "101", date(2024, 5, 4), date(2024, 5, 6)),
        ("dee", "103", date(2024, 5, 31), date(2024, 6, 2)),
    ]


def test_nights_and_totals_for_the_form_export() -> None:
    bookings = parse_bookings(FORM_EXPORT)
    assert [nights(b) for b in bookings] == [3, 1, 2, 2]
    assert [stay_total(b, 10000, cleaning_fee_cents=2500) for b in bookings] == [32500, 12500, 22500, 22500]


def test_single_night_stay_is_not_free() -> None:
    [stay] = parse_bookings("eve,104,2024-05-10,1")
    assert nights(stay) == 1
    assert stay_total(stay, 8000) == 8000


def test_charges_for_bookings_with_departure_dates() -> None:
    stays = [_stay("101", 1, 4), _stay("102", 2, 3)]
    assert [nights(s) for s in stays] == [3, 1]
    assert [stay_total(s, 9000, cleaning_fee_cents=1500) for s in stays] == [28500, 10500]


def test_departures_for_the_form_export() -> None:
    bookings = parse_bookings(FORM_EXPORT)
    assert departures(bookings, date(2024, 5, 3)) == ["102"]
    assert departures(bookings, date(2024, 5, 4)) == ["101"]
    assert departures(bookings, date(2024, 5, 6)) == ["101"]
    assert departures(bookings, date(2024, 6, 2)) == ["103"]
    assert departures(bookings, date(2024, 5, 2)) == []


def test_occupancy_for_the_form_export() -> None:
    bookings = parse_bookings(FORM_EXPORT)
    assert occupied(bookings, date(2024, 5, 2)) == ["101", "102"]
    assert occupied(bookings, date(2024, 5, 3)) == ["101"]
    assert occupied(bookings, date(2024, 5, 4)) == ["101"]
    assert occupied(bookings, date(2024, 6, 1)) == ["103"]
    assert occupied(bookings, date(2024, 6, 2)) == []


def test_single_night_stay_is_occupied_that_night() -> None:
    bookings = parse_bookings("eve,104,2024-05-10,1\n")
    assert occupied(bookings, date(2024, 5, 10)) == ["104"]
    assert occupied(bookings, date(2024, 5, 11)) == []


def test_stay_over_a_leap_day() -> None:
    [stay] = parse_bookings("kim,105,2024-02-27,4\n")
    assert stay.check_out == date(2024, 3, 2)
    assert nights(stay) == 4
    assert occupied([stay], date(2024, 2, 29)) == ["105"]
    assert departures([stay], date(2024, 3, 2)) == ["105"]


def test_housekeeping_lists_for_bookings_with_departure_dates() -> None:
    stays = [_stay("201", 1, 3), _stay("202", 2, 3), _stay("203", 3, 5)]
    assert departures(stays, date(2024, 5, 3)) == ["201", "202"]
    assert occupied(stays, date(2024, 5, 3)) == ["203"]
    assert occupied(stays, date(2024, 5, 2)) == ["201", "202"]


def test_back_to_back_stays_do_not_overlap() -> None:
    assert overlaps(_stay("101", 1, 4), _stay("101", 4, 6)) is False
    assert overlaps(_stay("101", 4, 6), _stay("101", 1, 4)) is False


def test_shared_nights_overlap() -> None:
    assert overlaps(_stay("101", 1, 4), _stay("101", 3, 5)) is True
    assert overlaps(_stay("101", 2, 3), _stay("101", 1, 6)) is True
    assert overlaps(_stay("101", 1, 4), _stay("102", 1, 4)) is False


def test_can_book_for_bookings_with_departure_dates() -> None:
    existing = [_stay("101", 1, 4), _stay("102", 2, 3)]
    assert can_book(existing, _stay("101", 4, 7)) is True
    assert can_book(existing, _stay("102", 3, 4)) is True
    assert can_book(existing, _stay("101", 3, 4)) is False


def test_can_book_for_the_form_export() -> None:
    existing = parse_bookings("ann,101,2024-05-01,3\nbob,102,2024-05-02,1\n")
    candidates = parse_bookings("cid,101,2024-05-04,2\neve,101,2024-05-03,1\nfay,102,2024-05-03,4\n")
    assert [can_book(existing, candidate) for candidate in candidates] == [True, False, True]


def test_free_rooms_for_bookings_with_departure_dates() -> None:
    stays = [_stay("101", 1, 4), _stay("103", 4, 5)]
    rooms = ["103", "101", "102"]
    assert free_rooms(stays, rooms, date(2024, 5, 3)) == ["103", "102"]
    assert free_rooms(stays, rooms, date(2024, 5, 4)) == ["101", "102"]


def test_free_rooms_for_the_form_export() -> None:
    bookings = parse_bookings(FORM_EXPORT)
    assert free_rooms(bookings, ["101", "102", "103"], date(2024, 5, 3)) == ["102", "103"]
''')


def _ho_stays() -> TaskFixture:
    return TaskFixture(
        id="HO-C",
        split=SPLIT_HELDOUT,
        category=CATEGORY_DEBUGGING,
        title="Hotel guests charged one night short",
        request=_STAYS_REQUEST,
        files={
            "booking.py": _STAYS_BOOKING_BASE,
            "availability.py": _STAYS_AVAILABILITY_BASE,
            "charges.py": _STAYS_CHARGES,
            "housekeeping.py": _STAYS_HOUSEKEEPING,
            "test_stays.py": _STAYS_PUBLIC_TEST,
        },
        public_test_paths=("test_stays.py",),
        hidden_tests={"test_hidden_stays.py": _STAYS_HIDDEN},
        reference_files={"booking.py": _STAYS_BOOKING_REF, "availability.py": _STAYS_AVAILABILITY_REF},
        notes=(
            "Debugging. Symptoms show in charges (one night short, single nights free) and in "
            "housekeeping.departures/occupied (a day early, last night missing); charges.py and housekeeping.py "
            "are correct for the documented contract (check_out is the departure date, stays are half-open). Root "
            "cause: booking.parse_booking stores the last night as check_out. availability.overlaps and "
            "free_rooms compare inclusively, which compensates for the parser, so fixing only the parser breaks "
            "back-to-back bookings (public test and hidden regression tests catch it), and +1 workarounds in "
            "charges or housekeeping break hidden tests that build Booking objects with departure dates. "
            "Reference: compute the departure date in booking.parse_booking and make availability half-open. "
            "The request names neither parse_booking nor the inclusive comparisons."
        ),
    )


# ----------------------------------------------------------------------------------------------------------------
# HO-D: portal access rules with inheritance, patterns, audit and deny-overrides (decomposable, feature + bugfix)
# ----------------------------------------------------------------------------------------------------------------

_ACCESS_REQUEST = _paragraphs(
    """
    Access to our document portal is decided by `policy.Policy.is_allowed`, and it no longer copes. Rules only
    match exact role names and exact paths, so we keep adding rules for single files, and the rule that should keep
    contractors out of `/finance` has no effect because the first matching rule wins and a general allow rule comes
    earlier in the list. Please add role inheritance, path patterns, deny rules that always win and an audit trail
    of every decision. `rules.py` is shared and must not change: it defines `Rule(effect, role, action, pattern)`
    and the effect constants `ALLOW` ("allow") and `DENY` ("deny").
    """,
    """
    `roles.effective_roles(roles, inherits) -> list[str]` returns every role a user effectively has, sorted and
    without duplicates: the user's own `roles` plus all roles they inherit. `inherits` maps a role to the list of
    roles it inherits from; inheritance is transitive (an admin who inherits from editor, which inherits from
    viewer, is also a viewer) and a role missing from `inherits` inherits nothing. If the roles reachable from the
    user's roles contain a cycle, that is a role that directly or indirectly inherits from itself, it raises
    `ValueError`; cycles among unrelated roles do not matter.
    """,
    """
    `patterns.matches(pattern, path) -> bool` compares slash-separated paths segment by segment. Pattern and path
    are split at every `/` and empty segments are ignored, so leading, trailing and doubled slashes make no
    difference. A pattern segment that is exactly `**` matches any number of path segments, including none. In
    every other pattern segment `*` matches any run of characters inside a single path segment, including an empty
    run, and all other characters must match exactly, including letter case. So `/docs/*.pdf` matches
    `/docs/q1.pdf` but not `/docs/old/q1.pdf`, `/docs/**` matches `/docs` and everything below it, and
    `/docs/**/draft.txt` matches both `/docs/draft.txt` and `/docs/a/b/draft.txt`.
    """,
    """
    `audit.AuditLog(max_entries=100)` keeps the most recent access decisions in memory; a `max_entries` below 1
    raises `ValueError`. `record(user, action, path, allowed, reason)` adds a decision, and once more than
    `max_entries` decisions are kept the oldest ones are dropped. `lines(user=None)` returns the kept decisions,
    oldest first, as text lines `ALLOW <user> <action> <path>: <reason>`, or `DENY ...` when access was refused
    (for example `ALLOW ann read /docs/q1.pdf: allow viewer read /docs/**`), only for `user` when one is given.
    `len(log)` is the number of kept decisions.
    """,
    """
    `policy.Policy(rules, inherits=None, audit=None)` evaluates a list of `Rule` objects; a rule whose effect is
    neither `ALLOW` nor `DENY` raises `ValueError` when the policy is created. `is_allowed(user, user_roles, action,
    path)` considers the rules that apply to the request: the rule's role is one of the user's effective roles
    (`effective_roles(user_roles, inherits)`, where a missing `inherits` means no inheritance), its action equals
    `action` or is `*` (any action), and its pattern matches `path`. If any applicable rule is a deny rule the
    answer is `False`, wherever that rule is in the list; otherwise the answer is `True` when an allow rule applies
    and `False` when no rule applies. A `ValueError` from `effective_roles` propagates. When the policy has an
    `AuditLog`, every decision is recorded in it with the user, action, path, the answer and a reason: the deciding
    rule as `<effect> <role> <action> <pattern>`, where the deciding rule is the first applicable deny rule in list
    order or, if there is none, the first applicable allow rule, or `no matching rule` when nothing applies.
    """,
)

_ACCESS_RULES = _src(r'''
"""Shared access-rule model. Do not change this file."""

from __future__ import annotations

from dataclasses import dataclass

ALLOW = "allow"
DENY = "deny"


@dataclass(frozen=True)
class Rule:
    """Allows (`effect=ALLOW`) or refuses (`effect=DENY`) `action` on paths matching `pattern` to users with `role`."""

    effect: str
    role: str
    action: str
    pattern: str
''')

_ACCESS_ROLES_STUB = _src(r'''
"""Role inheritance."""

from __future__ import annotations


def effective_roles(roles: list[str], inherits: dict[str, list[str]]) -> list[str]:
    """The user's roles plus every role they inherit, sorted."""
    raise NotImplementedError
''')

_ACCESS_PATTERNS_STUB = _src(r'''
"""Path patterns for access rules."""

from __future__ import annotations


def matches(pattern: str, path: str) -> bool:
    """True when `path` matches `pattern`."""
    raise NotImplementedError
''')

_ACCESS_AUDIT_STUB = _src(r'''
"""Audit trail of access decisions."""

from __future__ import annotations


class AuditLog:
    """Keeps the most recent access decisions."""

    def __init__(self, max_entries: int = 100) -> None:
        self.max_entries = max_entries

    def record(self, user: str, action: str, path: str, allowed: bool, reason: str) -> None:
        raise NotImplementedError

    def lines(self, user: str | None = None) -> list[str]:
        raise NotImplementedError

    def __len__(self) -> int:
        raise NotImplementedError
''')

_ACCESS_POLICY_BASE = _src(r'''
"""Access decisions for the document portal."""

from __future__ import annotations

from audit import AuditLog
from rules import ALLOW, Rule


class Policy:
    """Evaluates the access rules in order; the first rule that matches decides."""

    def __init__(self, rules: list[Rule], inherits: dict[str, list[str]] | None = None,
                 audit: AuditLog | None = None) -> None:
        self.rules = list(rules)
        self.inherits = inherits or {}
        self.audit = audit

    def is_allowed(self, user: str, user_roles: list[str], action: str, path: str) -> bool:
        """Whether `user`, who has `user_roles`, may perform `action` on `path`."""
        for rule in self.rules:
            if rule.role in user_roles and rule.action == action and rule.pattern == path:
                return rule.effect == ALLOW
        return False
''')

_ACCESS_PUBLIC_TEST = _src(r'''
"""Smoke checks for portal access rules."""

from __future__ import annotations

from audit import AuditLog
from patterns import matches
from policy import Policy
from roles import effective_roles
from rules import Rule


def test_roles_are_inherited() -> None:
    assert effective_roles(["admin"], {"admin": ["editor"], "editor": ["viewer"]}) == ["admin", "editor", "viewer"]


def test_patterns_match_segments() -> None:
    assert matches("/docs/*.pdf", "/docs/q1.pdf") is True
    assert matches("/docs/**", "/docs/a/b/c.txt") is True


def test_audit_lines() -> None:
    log = AuditLog()
    log.record("ann", "read", "/docs/a.pdf", True, "allow viewer read /docs/**")
    assert log.lines() == ["ALLOW ann read /docs/a.pdf: allow viewer read /docs/**"]


def test_deny_wins_over_an_earlier_allow() -> None:
    policy = Policy([Rule("allow", "staff", "read", "/**"), Rule("deny", "contractor", "read", "/finance/**")])
    assert policy.is_allowed("cy", ["staff", "contractor"], "read", "/finance/q1.xlsx") is False
    assert policy.is_allowed("cy", ["staff", "contractor"], "read", "/wiki/home") is True
''')

_ACCESS_ROLES_REF = _src(r'''
"""Role inheritance."""

from __future__ import annotations


def effective_roles(roles: list[str], inherits: dict[str, list[str]]) -> list[str]:
    """The user's roles plus every role they inherit, directly or indirectly; sorted, without duplicates."""
    found: set[str] = set()

    def visit(role: str, path: tuple[str, ...]) -> None:
        if role in path:
            raise ValueError(f"role inheritance cycle: {' -> '.join((*path, role))}")
        if role in found:
            return
        found.add(role)
        for parent in inherits.get(role, []):
            visit(parent, (*path, role))

    for role in roles:
        visit(role, ())
    return sorted(found)
''')

_ACCESS_PATTERNS_REF = _src(r'''
"""Path patterns for access rules: `*` inside one segment, `**` across segments."""

from __future__ import annotations

import re


def _segments(text: str) -> list[str]:
    return [part for part in text.split("/") if part]


def _segment_matches(pattern: str, segment: str) -> bool:
    regex = ".*".join(re.escape(piece) for piece in pattern.split("*"))
    return re.fullmatch(regex, segment) is not None


def _match(pattern: list[str], path: list[str]) -> bool:
    if not pattern:
        return not path
    head, rest = pattern[0], pattern[1:]
    if head == "**":
        return any(_match(rest, path[skip:]) for skip in range(len(path) + 1))
    return bool(path) and _segment_matches(head, path[0]) and _match(rest, path[1:])


def matches(pattern: str, path: str) -> bool:
    """True when `path` matches `pattern` segment by segment."""
    return _match(_segments(pattern), _segments(path))
''')

_ACCESS_AUDIT_REF = _src(r'''
"""Audit trail of access decisions."""

from __future__ import annotations


class AuditLog:
    """Keeps the most recent `max_entries` access decisions."""

    def __init__(self, max_entries: int = 100) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be at least 1")
        self.max_entries = max_entries
        self._entries: list[tuple[str, str, str, bool, str]] = []

    def record(self, user: str, action: str, path: str, allowed: bool, reason: str) -> None:
        """Add a decision, dropping the oldest ones beyond `max_entries`."""
        self._entries.append((user, action, path, allowed, reason))
        del self._entries[:-self.max_entries]

    def lines(self, user: str | None = None) -> list[str]:
        """Kept decisions, oldest first, optionally only those of `user`."""
        return [
            f"{'ALLOW' if allowed else 'DENY'} {who} {action} {path}: {reason}"
            for who, action, path, allowed, reason in self._entries
            if user is None or who == user
        ]

    def __len__(self) -> int:
        return len(self._entries)
''')

_ACCESS_POLICY_REF = _src(r'''
"""Access decisions for the document portal."""

from __future__ import annotations

from audit import AuditLog
from patterns import matches
from roles import effective_roles
from rules import ALLOW, DENY, Rule


class Policy:
    """Evaluates access rules: an applicable deny rule always wins, otherwise an applicable allow rule grants."""

    def __init__(self, rules: list[Rule], inherits: dict[str, list[str]] | None = None,
                 audit: AuditLog | None = None) -> None:
        for rule in rules:
            if rule.effect not in (ALLOW, DENY):
                raise ValueError(f"unknown rule effect {rule.effect!r}")
        self.rules = list(rules)
        self.inherits = inherits or {}
        self.audit = audit

    def is_allowed(self, user: str, user_roles: list[str], action: str, path: str) -> bool:
        """Whether `user`, who has `user_roles`, may perform `action` on `path`."""
        roles = set(effective_roles(user_roles, self.inherits))
        applicable = [
            rule for rule in self.rules
            if rule.role in roles and rule.action in (action, "*") and matches(rule.pattern, path)
        ]
        denies = [rule for rule in applicable if rule.effect == DENY]
        deciding = denies[0] if denies else (applicable[0] if applicable else None)
        allowed = deciding is not None and deciding.effect == ALLOW
        if self.audit is not None:
            reason = "no matching rule" if deciding is None else (
                f"{deciding.effect} {deciding.role} {deciding.action} {deciding.pattern}")
            self.audit.record(user, action, path, allowed, reason)
        return allowed
''')

_ACCESS_HIDDEN_ROLES = _src(r'''
"""Acceptance tests for role inheritance."""

from __future__ import annotations

import pytest

from roles import effective_roles

TREE = {"admin": ["editor", "auditor"], "editor": ["viewer"], "auditor": ["viewer"], "viewer": []}


def test_inheritance_is_transitive() -> None:
    assert effective_roles(["admin"], TREE) == ["admin", "auditor", "editor", "viewer"]


def test_roles_without_parents() -> None:
    assert effective_roles(["guest"], TREE) == ["guest"]
    assert effective_roles(["viewer"], TREE) == ["viewer"]


def test_result_is_sorted_without_duplicates() -> None:
    assert effective_roles(["viewer", "editor", "editor"], TREE) == ["editor", "viewer"]


def test_no_roles() -> None:
    assert effective_roles([], TREE) == []


def test_reachable_cycles_rejected() -> None:
    with pytest.raises(ValueError):
        effective_roles(["a"], {"a": ["b"], "b": ["c"], "c": ["a"]})
    with pytest.raises(ValueError):
        effective_roles(["self"], {"self": ["self"]})


def test_unrelated_cycles_are_ignored() -> None:
    assert effective_roles(["viewer"], {"viewer": [], "x": ["y"], "y": ["x"]}) == ["viewer"]


def test_shared_ancestors_are_not_cycles() -> None:
    tree = {"lead": ["dev", "qa"], "dev": ["staff"], "qa": ["staff"], "staff": []}
    assert effective_roles(["lead", "qa"], tree) == ["dev", "lead", "qa", "staff"]
''')

_ACCESS_HIDDEN_PATTERNS = _src(r'''
"""Acceptance tests for path patterns."""

from __future__ import annotations

from patterns import matches


def test_exact_paths() -> None:
    assert matches("/docs/readme.txt", "/docs/readme.txt") is True
    assert matches("/docs/readme.txt", "/docs/README.txt") is False
    assert matches("/docs", "/docs/readme.txt") is False


def test_slashes_are_normalized() -> None:
    assert matches("docs//readme.txt/", "/docs/readme.txt") is True
    assert matches("/", "") is True


def test_star_stays_inside_one_segment() -> None:
    assert matches("/docs/*", "/docs/a.pdf") is True
    assert matches("/docs/*", "/docs/old/a.pdf") is False
    assert matches("/docs/*", "/docs") is False
    assert matches("/docs/*.pdf", "/docs/q1.pdf") is True
    assert matches("/docs/*.pdf", "/docs/q1.pdf.bak") is False
    assert matches("/docs/report-*-final.pdf", "/docs/report--final.pdf") is True


def test_double_star_spans_any_depth() -> None:
    assert matches("/docs/**", "/docs") is True
    assert matches("/docs/**", "/docs/a/b/c.txt") is True
    assert matches("/docs/**", "/finance/a.txt") is False
    assert matches("/**", "/anything/at/all") is True


def test_double_star_in_the_middle() -> None:
    assert matches("/docs/**/draft.txt", "/docs/draft.txt") is True
    assert matches("/docs/**/draft.txt", "/docs/a/b/draft.txt") is True
    assert matches("/docs/**/draft.txt", "/docs/a/b/final.txt") is False
    assert matches("/**/*.pdf", "/x/y/z.pdf") is True


def test_other_characters_are_literal() -> None:
    assert matches("/data/v1.0/file+1.txt", "/data/v1.0/file+1.txt") is True
    assert matches("/data/v1.0/*", "/data/v1x0/a") is False
''')

_ACCESS_HIDDEN_AUDIT = _src(r'''
"""Acceptance tests for the access audit trail."""

from __future__ import annotations

import pytest

from audit import AuditLog


def test_lines_are_oldest_first() -> None:
    log = AuditLog()
    log.record("ann", "read", "/docs/a.pdf", True, "allow viewer read /docs/**")
    log.record("bob", "write", "/finance/q1.xlsx", False, "no matching rule")
    assert log.lines() == [
        "ALLOW ann read /docs/a.pdf: allow viewer read /docs/**",
        "DENY bob write /finance/q1.xlsx: no matching rule",
    ]
    assert len(log) == 2


def test_lines_for_one_user() -> None:
    log = AuditLog()
    for user in ("ann", "bob", "ann"):
        log.record(user, "read", "/wiki", True, "allow staff read /**")
    assert log.lines("ann") == ["ALLOW ann read /wiki: allow staff read /**"] * 2
    assert log.lines("cy") == []


def test_oldest_entries_are_dropped() -> None:
    log = AuditLog(max_entries=2)
    for number in range(1, 5):
        log.record("ann", "read", f"/doc{number}", number % 2 == 0, "r")
    assert log.lines() == ["DENY ann read /doc3: r", "ALLOW ann read /doc4: r"]
    assert len(log) == 2


def test_new_log_is_empty() -> None:
    log = AuditLog(max_entries=1)
    assert log.lines() == []
    assert len(log) == 0


def test_invalid_size_rejected() -> None:
    for size in (0, -3):
        with pytest.raises(ValueError):
            AuditLog(max_entries=size)
''')

_ACCESS_HIDDEN_POLICY = _src(r'''
"""Acceptance tests for portal access decisions."""

from __future__ import annotations

import pytest

from audit import AuditLog
from policy import Policy
from rules import ALLOW, DENY, Rule

INHERITS = {"admin": ["editor"], "editor": ["viewer"]}
RULES = [
    Rule(ALLOW, "viewer", "read", "/docs/**"),
    Rule(ALLOW, "editor", "write", "/docs/**"),
    Rule(DENY, "viewer", "*", "/docs/hr/**"),
    Rule(ALLOW, "admin", "*", "/**"),
    Rule(DENY, "contractor", "read", "/finance/**"),
]


def test_inherited_roles_grant_access() -> None:
    policy = Policy(RULES, INHERITS)
    assert policy.is_allowed("ann", ["editor"], "read", "/docs/guide.md") is True
    assert policy.is_allowed("ann", ["editor"], "write", "/docs/a/b.md") is True
    assert policy.is_allowed("vic", ["viewer"], "write", "/docs/guide.md") is False


def test_deny_rules_win_wherever_they_are_listed() -> None:
    policy = Policy(RULES, INHERITS)
    assert policy.is_allowed("ada", ["admin"], "read", "/docs/hr/salaries.xlsx") is False
    assert policy.is_allowed("ada", ["admin"], "delete", "/finance/q1.xlsx") is True
    assert policy.is_allowed("cy", ["admin", "contractor"], "read", "/finance/q1.xlsx") is False
    assert policy.is_allowed("cy", ["admin", "contractor"], "write", "/finance/q1.xlsx") is True


def test_no_applicable_rule_means_no_access() -> None:
    policy = Policy(RULES, INHERITS)
    assert policy.is_allowed("gus", [], "read", "/docs/guide.md") is False
    assert policy.is_allowed("gus", ["guest"], "read", "/docs/guide.md") is False


def test_without_inheritance_roles_stand_alone() -> None:
    policy = Policy(RULES)
    assert policy.is_allowed("ann", ["editor"], "read", "/docs/guide.md") is False
    assert policy.is_allowed("ann", ["editor", "viewer"], "read", "/docs/guide.md") is True


def test_exact_rules_still_work() -> None:
    policy = Policy([Rule(ALLOW, "viewer", "read", "/wiki/home"), Rule(DENY, "viewer", "read", "/wiki/home")])
    assert policy.is_allowed("vic", ["viewer"], "read", "/wiki/home") is False
    policy = Policy([Rule(ALLOW, "viewer", "read", "/wiki/home")])
    assert policy.is_allowed("vic", ["viewer"], "read", "/wiki/home") is True
    assert policy.is_allowed("vic", ["viewer"], "read", "/wiki/home/edit") is False


def test_decisions_are_audited() -> None:
    log = AuditLog()
    policy = Policy(RULES, INHERITS, audit=log)
    policy.is_allowed("ann", ["editor"], "read", "/docs/guide.md")
    policy.is_allowed("ada", ["admin"], "read", "/docs/hr/salaries.xlsx")
    policy.is_allowed("gus", ["guest"], "read", "/docs/guide.md")
    assert log.lines() == [
        "ALLOW ann read /docs/guide.md: allow viewer read /docs/**",
        "DENY ada read /docs/hr/salaries.xlsx: deny viewer * /docs/hr/**",
        "DENY gus read /docs/guide.md: no matching rule",
    ]


def test_first_applicable_deny_rule_is_the_reason() -> None:
    log = AuditLog()
    rules = [Rule(ALLOW, "staff", "read", "/**"), Rule(DENY, "staff", "read", "/finance/**"),
             Rule(DENY, "contractor", "*", "/finance/**")]
    assert Policy(rules, audit=log).is_allowed("cy", ["contractor", "staff"], "read", "/finance/q1.xlsx") is False
    assert log.lines() == ["DENY cy read /finance/q1.xlsx: deny staff read /finance/**"]


def test_unknown_effect_rejected() -> None:
    with pytest.raises(ValueError):
        Policy([Rule("maybe", "viewer", "read", "/**")])


def test_inheritance_cycles_propagate() -> None:
    policy = Policy(RULES, {"a": ["b"], "b": ["a"]})
    with pytest.raises(ValueError):
        policy.is_allowed("ann", ["a"], "read", "/docs/guide.md")
''')


def _ho_access() -> TaskFixture:
    return TaskFixture(
        id="HO-D",
        split=SPLIT_HELDOUT,
        category=CATEGORY_DECOMPOSABLE,
        title="Role inheritance, path patterns and deny rules for portal access",
        request=_ACCESS_REQUEST,
        files={
            "rules.py": _ACCESS_RULES,
            "roles.py": _ACCESS_ROLES_STUB,
            "patterns.py": _ACCESS_PATTERNS_STUB,
            "audit.py": _ACCESS_AUDIT_STUB,
            "policy.py": _ACCESS_POLICY_BASE,
            "test_access_smoke.py": _ACCESS_PUBLIC_TEST,
        },
        public_test_paths=("test_access_smoke.py",),
        protected_paths=("rules.py",),
        hidden_tests={
            "test_hidden_roles.py": _ACCESS_HIDDEN_ROLES,
            "test_hidden_patterns.py": _ACCESS_HIDDEN_PATTERNS,
            "test_hidden_audit.py": _ACCESS_HIDDEN_AUDIT,
            "test_hidden_policy.py": _ACCESS_HIDDEN_POLICY,
        },
        reference_files={
            "roles.py": _ACCESS_ROLES_REF,
            "patterns.py": _ACCESS_PATTERNS_REF,
            "audit.py": _ACCESS_AUDIT_REF,
            "policy.py": _ACCESS_POLICY_REF,
        },
        component_files=("roles.py", "patterns.py", "audit.py"),
        integration_files=("policy.py",),
        notes=(
            "Decomposable, mixed feature and bugfix. roles, patterns and audit are independent (no repo imports); "
            "policy.py is the only module that imports them, together with the protected rules model. Baseline: "
            "component stubs raise NotImplementedError and Policy.is_allowed is first-match-wins over exact roles, "
            "actions and paths, so an earlier allow rule beats a later deny rule (the reported bug). Hidden tests "
            "pin transitive inheritance with cycle detection only on reachable roles (shared ancestors are not "
            "cycles), segment-wise patterns with literal regex characters, the bounded audit log, deny-overrides "
            "independent of rule order, '*' actions, the first deciding rule as the audit reason and propagated "
            "cycle errors."
        ),
    )


# ----------------------------------------------------------------------------------------------------------------
# HO-CONTROL: days and weeks for one duration parser (control)
# ----------------------------------------------------------------------------------------------------------------

_DURATION_REQUEST = _paragraphs(
    """
    Our job scheduler reads durations such as `timeout = "1h30m"` with `durations.parse_duration`, which today
    only understands hours, minutes and seconds. Please let it accept days and weeks as well: the units become `w`
    (7 days), `d` (24 hours), `h`, `m` and `s`, written in that order, each at most once and each preceded by a
    whole number, so `parse_duration("1w2d")` is 777600 seconds and `parse_duration("2d12h")` is 216000. Everything
    else must keep working exactly as it does now: letter case and surrounding spaces are ignored, values such as
    "45s", "1h30m" and "2h5m10s" give the same results as before, numbers are taken as they are ("90m" is 5400
    seconds), and an empty string, a unit without a number, a repeated unit, units out of order, a number without a
    unit or any other character raises `ValueError`. `format_duration` in the same file must not change: it still
    writes hours, minutes and seconds only, so `format_duration(90000)` stays "25h".
    """,
)

_DURATION_BASE = _src(r'''
"""Duration settings for the job scheduler, such as `timeout = "1h30m"`."""

from __future__ import annotations

import re

_DURATION = re.compile(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?")


def parse_duration(text: str) -> int:
    """Seconds in a duration like '45s', '1h30m' or '2h5m10s' (units h, m, s in that order, each at most once)."""
    cleaned = text.strip().lower()
    match = _DURATION.fullmatch(cleaned)
    if not cleaned or match is None:
        raise ValueError(f"invalid duration: {text!r}")
    hours, minutes, seconds = (int(group or 0) for group in match.groups())
    return hours * 3600 + minutes * 60 + seconds


def format_duration(seconds: int) -> str:
    """Compact text for a number of seconds: 5400 -> '1h30m', 59 -> '59s', 0 -> '0s'."""
    if seconds < 0:
        raise ValueError(f"seconds must not be negative, got {seconds}")
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    parts = [f"{value}{unit}" for value, unit in ((hours, "h"), (minutes, "m"), (secs, "s")) if value]
    return "".join(parts) or "0s"
''')

_DURATION_REF = _src(r'''
"""Duration settings for the job scheduler, such as `timeout = "1h30m"`."""

from __future__ import annotations

import re

_DURATION = re.compile(r"(?:(\d+)w)?(?:(\d+)d)?(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?")
_UNIT_SECONDS = (7 * 24 * 3600, 24 * 3600, 3600, 60, 1)


def parse_duration(text: str) -> int:
    """Seconds in a duration like '1w2d', '1h30m' or '45s' (units w, d, h, m, s in that order, each at most once)."""
    cleaned = text.strip().lower()
    match = _DURATION.fullmatch(cleaned)
    if not cleaned or match is None:
        raise ValueError(f"invalid duration: {text!r}")
    return sum(int(group or 0) * unit for group, unit in zip(match.groups(), _UNIT_SECONDS))


def format_duration(seconds: int) -> str:
    """Compact text for a number of seconds: 5400 -> '1h30m', 59 -> '59s', 0 -> '0s'."""
    if seconds < 0:
        raise ValueError(f"seconds must not be negative, got {seconds}")
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    parts = [f"{value}{unit}" for value, unit in ((hours, "h"), (minutes, "m"), (secs, "s")) if value]
    return "".join(parts) or "0s"
''')

_DURATION_PUBLIC_TEST = _src(r'''
"""Checks for scheduler durations."""

from __future__ import annotations

from durations import format_duration, parse_duration


def test_hours_and_minutes() -> None:
    assert parse_duration("1h30m") == 5400


def test_format_duration() -> None:
    assert format_duration(5400) == "1h30m"


def test_days_are_accepted() -> None:
    assert parse_duration("2d12h") == 216000
''')

_DURATION_HIDDEN = _src(r'''
"""Acceptance tests for day and week durations."""

from __future__ import annotations

import pytest

from durations import format_duration, parse_duration


def test_existing_units_unchanged() -> None:
    assert parse_duration("45s") == 45
    assert parse_duration("2h5m10s") == 7510
    assert parse_duration("90m") == 5400
    assert parse_duration("0s") == 0


def test_days() -> None:
    assert parse_duration("1d") == 86400
    assert parse_duration("3d") == 259200


def test_weeks() -> None:
    assert parse_duration("1w") == 604800
    assert parse_duration("2w") == 1209600


def test_every_unit_together() -> None:
    assert parse_duration("1w2d3h4m5s") == 788645


def test_days_with_smaller_units() -> None:
    assert parse_duration("1d30m") == 88200
    assert parse_duration("2d5s") == 172805


def test_case_and_surrounding_spaces_ignored() -> None:
    assert parse_duration("  1W2D ") == 777600
    assert parse_duration("1H30M") == 5400


def test_numbers_are_taken_as_they_are() -> None:
    assert parse_duration("10d48h") == 1036800
    assert parse_duration("0w0d1s") == 1


def test_unit_order_is_enforced() -> None:
    assert parse_duration("1w1d1h") == 694800
    for text in ("2d1w", "1h1d", "30m2d", "5s1w"):
        with pytest.raises(ValueError):
            parse_duration(text)


def test_repeated_or_bare_units_rejected() -> None:
    for text in ("1d1d", "1w2w", "d", "w", "1dd", "1d2h3h"):
        with pytest.raises(ValueError):
            parse_duration(text)


def test_other_invalid_text_rejected() -> None:
    for text in ("", "   ", "10", "1y", "1d 2h", "-1d", "1.5d", "two days"):
        with pytest.raises(ValueError):
            parse_duration(text)


def test_format_duration_unchanged() -> None:
    assert format_duration(90000) == "25h"
    assert format_duration(5400) == "1h30m"
    assert format_duration(3661) == "1h1m1s"
    assert format_duration(0) == "0s"
    with pytest.raises(ValueError):
        format_duration(-1)
''')


def _ho_control() -> TaskFixture:
    return TaskFixture(
        id="HO-CONTROL",
        split=SPLIT_HELDOUT,
        category=CATEGORY_CONTROL,
        title="Days and weeks in scheduler durations",
        request=_DURATION_REQUEST,
        files={"durations.py": _DURATION_BASE, "test_durations.py": _DURATION_PUBLIC_TEST},
        public_test_paths=("test_durations.py",),
        hidden_tests={"test_hidden_durations.py": _DURATION_HIDDEN},
        reference_files={"durations.py": _DURATION_REF},
        notes=(
            "Control. Two more units for durations.parse_duration in a single small file; one worker clearly "
            "suffices. Hidden tests pin the new units, the strict w-d-h-m-s order, values taken without carrying, "
            "the unchanged rejection rules and the unchanged format_duration."
        ),
    )


# ----------------------------------------------------------------------------------------------------------------
# HO-R1: cart stock reservations (decomposable, reserve)
# ----------------------------------------------------------------------------------------------------------------

_RESERVE_REQUEST = _paragraphs(
    """
    We oversell popular products: stock is only checked when an order ships, so two customers can both put the
    last unit in their carts and both pay for it. Please add cart reservations: putting an item in a cart holds the
    units for a while, checkout turns the held units into shipped stock, holds that are not checked out in time
    expire, and product pages show live availability with a short stock label. Time is passed in as whole minutes
    (`now`); there are no clocks, threads or sleeps.
    """,
    """
    `catalog.py` is shared and must not change. It defines `Hold(cart_id, sku, quantity, expires_at)`, a hold of
    `quantity` units of `sku` for one cart that is active while `now < expires_at`, and the `OutOfStock` exception.
    """,
    """
    `stock.StockLevels()` tracks the units physically on hand. `receive(sku, quantity)` adds units,
    `ship(sku, quantity)` removes them and `on_hand(sku)` returns the current count (0 for a SKU it has never seen).
    A `quantity` below 1 raises `ValueError` and shipping more units than are on hand raises `OutOfStock`; neither
    changes anything.
    """,
    """
    `holds.HoldBook()` stores holds, at most one per cart and SKU. `place(hold)` stores a `Hold`, replacing the
    cart's previous hold on the same SKU; a hold with a quantity below 1 raises `ValueError` and changes nothing.
    `get(cart_id, sku)` returns the cart's hold on that SKU or `None`. `held(sku, now)` is the total quantity of
    the active holds on `sku`. `expire(now)` removes every hold that is no longer active (`expires_at <= now`) and
    returns them sorted by cart id and then SKU. `take(cart_id)` removes all holds of a cart, active or not, and
    returns them sorted by SKU.
    """,
    """
    `labels.stock_label(available, low_at=3) -> str` is the label for product pages: "Sold out" when `available`
    is 0 or less, "Only N left" with the number filled in (for example "Only 2 left") from 1 up to and including
    `low_at`, and "In stock" above `low_at`. A negative `low_at` raises `ValueError`.
    """,
    """
    `reservations.Reservations(hold_minutes=15)` puts it together; a `hold_minutes` below 1 raises `ValueError`.
    `restock(sku, quantity)` receives stock. `available(sku, now)` is the number of units on hand minus the units
    in active holds. `reserve(cart_id, sku, quantity, now) -> Hold` first removes expired holds, then holds
    `quantity` units for the cart until `now + hold_minutes` and returns the new hold. When the cart already has an
    active hold on that SKU, the new hold replaces it and the units of the old hold count as available for the new
    one, so a cart holding 2 units can change to 3 when one more unit is free. A `quantity` below 1 raises
    `ValueError` and a quantity larger than the units available to the cart raises `OutOfStock`; in both cases the
    cart's existing hold stays as it was. `checkout(cart_id, now) -> dict` first removes expired holds, then ships
    every remaining hold of the cart, removes those holds and returns `{sku: quantity}` with the SKUs in sorted
    order; a cart without active holds raises `KeyError`. `label(sku, now)` is the `stock_label` for the units
    available at `now`.
    """,
)

_RESERVE_CATALOG = _src(r'''
"""Shared stock data model. Do not change this file."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Hold:
    """`quantity` units of `sku` held for cart `cart_id`; active while `now < expires_at` (whole minutes)."""

    cart_id: str
    sku: str
    quantity: int
    expires_at: int


class OutOfStock(Exception):
    """Raised when a request needs more units than are available."""
''')

_RESERVE_STOCK_STUB = _src(r'''
"""Units on hand per SKU."""

from __future__ import annotations


class StockLevels:
    """Tracks how many units of each SKU are physically on hand."""

    def receive(self, sku: str, quantity: int) -> None:
        raise NotImplementedError

    def ship(self, sku: str, quantity: int) -> None:
        raise NotImplementedError

    def on_hand(self, sku: str) -> int:
        raise NotImplementedError
''')

_RESERVE_HOLDS_STUB = _src(r'''
"""Cart holds that expire."""

from __future__ import annotations

from catalog import Hold


class HoldBook:
    """At most one hold per cart and SKU; a hold is active while `now < expires_at`."""

    def place(self, hold: Hold) -> None:
        raise NotImplementedError

    def get(self, cart_id: str, sku: str) -> Hold | None:
        raise NotImplementedError

    def held(self, sku: str, now: int) -> int:
        raise NotImplementedError

    def expire(self, now: int) -> list[Hold]:
        raise NotImplementedError

    def take(self, cart_id: str) -> list[Hold]:
        raise NotImplementedError
''')

_RESERVE_LABELS_STUB = _src(r'''
"""Stock labels for product pages."""

from __future__ import annotations


def stock_label(available: int, low_at: int = 3) -> str:
    """'Sold out', 'Only N left' or 'In stock'."""
    raise NotImplementedError
''')

_RESERVE_SHOP_BASE = _src(r'''
"""Cart reservations."""

from __future__ import annotations

from catalog import Hold, OutOfStock


class Reservations:
    """For now stock is only checked when an order ships, so carts never hold anything."""

    def __init__(self, hold_minutes: int = 15) -> None:
        self.hold_minutes = hold_minutes
        self._stock: dict[str, int] = {}
        self._carts: dict[str, dict[str, int]] = {}

    def restock(self, sku: str, quantity: int) -> None:
        self._stock[sku] = self._stock.get(sku, 0) + quantity

    def available(self, sku: str, now: int) -> int:
        return self._stock.get(sku, 0)

    def reserve(self, cart_id: str, sku: str, quantity: int, now: int) -> Hold:
        self._carts.setdefault(cart_id, {})[sku] = quantity
        return Hold(cart_id, sku, quantity, now + self.hold_minutes)

    def checkout(self, cart_id: str, now: int) -> dict[str, int]:
        items = self._carts.pop(cart_id)
        for sku, quantity in items.items():
            if quantity > self._stock.get(sku, 0):
                raise OutOfStock(sku)
            self._stock[sku] -= quantity
        return dict(sorted(items.items()))

    def label(self, sku: str, now: int) -> str:
        return "In stock" if self.available(sku, now) > 0 else "Sold out"
''')

_RESERVE_PUBLIC_TEST = _src(r'''
"""Smoke checks for cart reservations."""

from __future__ import annotations

import pytest

from catalog import Hold, OutOfStock
from holds import HoldBook
from labels import stock_label
from reservations import Reservations
from stock import StockLevels


def test_stock_ships_only_what_is_on_hand() -> None:
    stock = StockLevels()
    stock.receive("mug", 2)
    with pytest.raises(OutOfStock):
        stock.ship("mug", 3)
    assert stock.on_hand("mug") == 2


def test_holds_count_until_they_expire() -> None:
    book = HoldBook()
    book.place(Hold("c1", "mug", 2, 15))
    assert book.held("mug", 14) == 2
    assert book.held("mug", 15) == 0


def test_low_stock_label() -> None:
    assert stock_label(2) == "Only 2 left"


def test_last_unit_cannot_be_reserved_twice() -> None:
    shop = Reservations()
    shop.restock("mug", 1)
    shop.reserve("c1", "mug", 1, now=0)
    with pytest.raises(OutOfStock):
        shop.reserve("c2", "mug", 1, now=5)
    assert shop.available("mug", 5) == 0
''')

_RESERVE_STOCK_REF = _src(r'''
"""Units on hand per SKU."""

from __future__ import annotations

from catalog import OutOfStock


class StockLevels:
    """Tracks how many units of each SKU are physically on hand."""

    def __init__(self) -> None:
        self._units: dict[str, int] = {}

    def receive(self, sku: str, quantity: int) -> None:
        if quantity < 1:
            raise ValueError("quantity must be at least 1")
        self._units[sku] = self.on_hand(sku) + quantity

    def ship(self, sku: str, quantity: int) -> None:
        if quantity < 1:
            raise ValueError("quantity must be at least 1")
        if quantity > self.on_hand(sku):
            raise OutOfStock(f"only {self.on_hand(sku)} of {sku!r} on hand, cannot ship {quantity}")
        self._units[sku] = self.on_hand(sku) - quantity

    def on_hand(self, sku: str) -> int:
        return self._units.get(sku, 0)
''')

_RESERVE_HOLDS_REF = _src(r'''
"""Cart holds that expire."""

from __future__ import annotations

from catalog import Hold


class HoldBook:
    """At most one hold per cart and SKU; a hold is active while `now < expires_at`."""

    def __init__(self) -> None:
        self._holds: dict[tuple[str, str], Hold] = {}

    def place(self, hold: Hold) -> None:
        """Store `hold`, replacing the cart's previous hold on the same SKU."""
        if hold.quantity < 1:
            raise ValueError("a hold needs a quantity of at least 1")
        self._holds[(hold.cart_id, hold.sku)] = hold

    def get(self, cart_id: str, sku: str) -> Hold | None:
        return self._holds.get((cart_id, sku))

    def held(self, sku: str, now: int) -> int:
        """Units of `sku` in active holds."""
        return sum(hold.quantity for hold in self._holds.values() if hold.sku == sku and now < hold.expires_at)

    def expire(self, now: int) -> list[Hold]:
        """Remove and return the holds that are no longer active, sorted by cart id and SKU."""
        keys = sorted(key for key, hold in self._holds.items() if hold.expires_at <= now)
        return [self._holds.pop(key) for key in keys]

    def take(self, cart_id: str) -> list[Hold]:
        """Remove and return all holds of `cart_id`, sorted by SKU."""
        keys = sorted(key for key in self._holds if key[0] == cart_id)
        return [self._holds.pop(key) for key in keys]
''')

_RESERVE_LABELS_REF = _src(r'''
"""Stock labels for product pages."""

from __future__ import annotations


def stock_label(available: int, low_at: int = 3) -> str:
    """'Sold out', 'Only N left' or 'In stock'."""
    if low_at < 0:
        raise ValueError("low_at must not be negative")
    if available <= 0:
        return "Sold out"
    if available <= low_at:
        return f"Only {available} left"
    return "In stock"
''')

_RESERVE_SHOP_REF = _src(r'''
"""Cart reservations: units are held for a cart until checkout or until the hold expires."""

from __future__ import annotations

from catalog import Hold, OutOfStock
from holds import HoldBook
from labels import stock_label
from stock import StockLevels


class Reservations:
    """Stock levels plus expiring cart holds."""

    def __init__(self, hold_minutes: int = 15) -> None:
        if hold_minutes < 1:
            raise ValueError("hold_minutes must be at least 1")
        self.hold_minutes = hold_minutes
        self._stock = StockLevels()
        self._holds = HoldBook()

    def restock(self, sku: str, quantity: int) -> None:
        self._stock.receive(sku, quantity)

    def available(self, sku: str, now: int) -> int:
        return self._stock.on_hand(sku) - self._holds.held(sku, now)

    def reserve(self, cart_id: str, sku: str, quantity: int, now: int) -> Hold:
        """Hold `quantity` units for the cart, replacing its active hold on the same SKU."""
        if quantity < 1:
            raise ValueError("quantity must be at least 1")
        self._holds.expire(now)
        current = self._holds.get(cart_id, sku)
        free = self.available(sku, now) + (current.quantity if current else 0)
        if quantity > free:
            raise OutOfStock(f"only {free} of {sku!r} available, cannot hold {quantity}")
        hold = Hold(cart_id, sku, quantity, now + self.hold_minutes)
        self._holds.place(hold)
        return hold

    def checkout(self, cart_id: str, now: int) -> dict[str, int]:
        """Ship the cart's active holds and return {sku: quantity} in SKU order."""
        self._holds.expire(now)
        holds = self._holds.take(cart_id)
        if not holds:
            raise KeyError(cart_id)
        for hold in holds:
            self._stock.ship(hold.sku, hold.quantity)
        return {hold.sku: hold.quantity for hold in holds}

    def label(self, sku: str, now: int) -> str:
        return stock_label(self.available(sku, now))
''')

_RESERVE_HIDDEN_STOCK = _src(r'''
"""Acceptance tests for stock levels."""

from __future__ import annotations

import pytest

from catalog import OutOfStock
from stock import StockLevels


def test_unknown_sku_has_nothing_on_hand() -> None:
    assert StockLevels().on_hand("lamp") == 0


def test_receive_and_ship() -> None:
    stock = StockLevels()
    stock.receive("lamp", 5)
    stock.receive("lamp", 2)
    stock.ship("lamp", 6)
    assert stock.on_hand("lamp") == 1
    stock.ship("lamp", 1)
    assert stock.on_hand("lamp") == 0


def test_skus_are_independent() -> None:
    stock = StockLevels()
    stock.receive("lamp", 3)
    stock.receive("desk", 1)
    stock.ship("desk", 1)
    assert (stock.on_hand("lamp"), stock.on_hand("desk")) == (3, 0)


def test_overshipping_changes_nothing() -> None:
    stock = StockLevels()
    stock.receive("lamp", 2)
    with pytest.raises(OutOfStock):
        stock.ship("lamp", 3)
    with pytest.raises(OutOfStock):
        stock.ship("desk", 1)
    assert (stock.on_hand("lamp"), stock.on_hand("desk")) == (2, 0)


def test_invalid_quantities_rejected() -> None:
    stock = StockLevels()
    stock.receive("lamp", 2)
    for quantity in (0, -1):
        with pytest.raises(ValueError):
            stock.receive("lamp", quantity)
        with pytest.raises(ValueError):
            stock.ship("lamp", quantity)
    assert stock.on_hand("lamp") == 2
''')

_RESERVE_HIDDEN_HOLDS = _src(r'''
"""Acceptance tests for expiring cart holds."""

from __future__ import annotations

import pytest

from catalog import Hold
from holds import HoldBook


def test_active_holds_are_summed_per_sku() -> None:
    book = HoldBook()
    book.place(Hold("c1", "lamp", 2, 20))
    book.place(Hold("c2", "lamp", 1, 30))
    book.place(Hold("c2", "desk", 4, 30))
    assert book.held("lamp", 10) == 3
    assert book.held("lamp", 20) == 1
    assert book.held("lamp", 30) == 0
    assert book.held("desk", 29) == 4
    assert book.held("chair", 0) == 0


def test_new_hold_replaces_the_carts_previous_hold() -> None:
    book = HoldBook()
    book.place(Hold("c1", "lamp", 2, 20))
    book.place(Hold("c1", "lamp", 5, 40))
    assert book.get("c1", "lamp") == Hold("c1", "lamp", 5, 40)
    assert book.held("lamp", 30) == 5
    assert book.get("c1", "desk") is None


def test_expire_removes_and_returns_inactive_holds() -> None:
    book = HoldBook()
    book.place(Hold("c2", "lamp", 1, 10))
    book.place(Hold("c1", "lamp", 2, 10))
    book.place(Hold("c1", "desk", 1, 5))
    book.place(Hold("c3", "lamp", 1, 11))
    assert book.expire(10) == [Hold("c1", "desk", 1, 5), Hold("c1", "lamp", 2, 10), Hold("c2", "lamp", 1, 10)]
    assert book.expire(10) == []
    assert book.get("c3", "lamp") == Hold("c3", "lamp", 1, 11)


def test_take_removes_every_hold_of_a_cart() -> None:
    book = HoldBook()
    book.place(Hold("c1", "lamp", 1, 10))
    book.place(Hold("c1", "desk", 2, 3))
    book.place(Hold("c2", "lamp", 1, 10))
    assert book.take("c1") == [Hold("c1", "desk", 2, 3), Hold("c1", "lamp", 1, 10)]
    assert book.take("c1") == []
    assert book.held("lamp", 0) == 1


def test_invalid_hold_rejected() -> None:
    book = HoldBook()
    book.place(Hold("c1", "lamp", 2, 20))
    with pytest.raises(ValueError):
        book.place(Hold("c1", "lamp", 0, 20))
    assert book.get("c1", "lamp") == Hold("c1", "lamp", 2, 20)
''')

_RESERVE_HIDDEN_LABELS = _src(r'''
"""Acceptance tests for product page stock labels."""

from __future__ import annotations

import pytest

from labels import stock_label


def test_sold_out() -> None:
    assert stock_label(0) == "Sold out"
    assert stock_label(-2) == "Sold out"


def test_low_stock_shows_the_number() -> None:
    assert [stock_label(n) for n in (1, 2, 3)] == ["Only 1 left", "Only 2 left", "Only 3 left"]


def test_plenty_in_stock() -> None:
    assert stock_label(4) == "In stock"
    assert stock_label(250) == "In stock"


def test_custom_low_threshold() -> None:
    assert stock_label(10, low_at=10) == "Only 10 left"
    assert stock_label(11, low_at=10) == "In stock"
    assert stock_label(1, low_at=0) == "In stock"
    assert stock_label(0, low_at=0) == "Sold out"


def test_negative_threshold_rejected() -> None:
    with pytest.raises(ValueError):
        stock_label(5, low_at=-1)
''')

_RESERVE_HIDDEN_SHOP = _src(r'''
"""Acceptance tests for cart reservations."""

from __future__ import annotations

import pytest

from catalog import Hold, OutOfStock
from reservations import Reservations


def _shop(**stock: int) -> Reservations:
    shop = Reservations()
    for sku, quantity in stock.items():
        shop.restock(sku, quantity)
    return shop


def test_reserve_returns_the_hold_and_reduces_availability() -> None:
    shop = _shop(lamp=5)
    assert shop.reserve("c1", "lamp", 2, now=100) == Hold("c1", "lamp", 2, 115)
    assert shop.available("lamp", 100) == 3
    assert shop.available("lamp", 114) == 3
    assert shop.available("lamp", 115) == 5


def test_cannot_reserve_more_than_available() -> None:
    shop = _shop(lamp=3)
    shop.reserve("c1", "lamp", 2, now=0)
    with pytest.raises(OutOfStock):
        shop.reserve("c2", "lamp", 2, now=1)
    assert shop.reserve("c2", "lamp", 1, now=1) == Hold("c2", "lamp", 1, 16)
    assert shop.available("lamp", 1) == 0


def test_expired_holds_free_their_units() -> None:
    shop = _shop(lamp=1)
    shop.reserve("c1", "lamp", 1, now=0)
    assert shop.reserve("c2", "lamp", 1, now=15) == Hold("c2", "lamp", 1, 30)
    with pytest.raises(KeyError):
        shop.checkout("c1", now=16)


def test_changing_quantity_reuses_the_carts_own_units() -> None:
    shop = _shop(lamp=4)
    shop.reserve("c1", "lamp", 2, now=0)
    shop.reserve("c2", "lamp", 1, now=0)
    assert shop.reserve("c1", "lamp", 3, now=5) == Hold("c1", "lamp", 3, 20)
    assert shop.available("lamp", 5) == 0
    with pytest.raises(OutOfStock):
        shop.reserve("c1", "lamp", 4, now=6)
    assert shop.available("lamp", 6) == 0
    assert shop.reserve("c1", "lamp", 1, now=7) == Hold("c1", "lamp", 1, 22)
    assert shop.available("lamp", 7) == 2


def test_checkout_ships_the_held_units() -> None:
    shop = _shop(lamp=3, desk=2)
    shop.reserve("c1", "lamp", 2, now=0)
    shop.reserve("c1", "desk", 1, now=3)
    assert list(shop.checkout("c1", now=10).items()) == [("desk", 1), ("lamp", 2)]
    assert (shop.available("lamp", 10), shop.available("desk", 10)) == (1, 1)
    with pytest.raises(KeyError):
        shop.checkout("c1", now=11)


def test_checkout_skips_expired_holds() -> None:
    shop = _shop(lamp=3, desk=2)
    shop.reserve("c1", "lamp", 2, now=0)
    shop.reserve("c1", "desk", 1, now=10)
    assert shop.checkout("c1", now=20) == {"desk": 1}
    assert (shop.available("lamp", 20), shop.available("desk", 20)) == (3, 1)


def test_holds_of_other_carts_survive_checkout() -> None:
    shop = _shop(lamp=3)
    shop.reserve("c1", "lamp", 1, now=0)
    shop.reserve("c2", "lamp", 2, now=0)
    shop.checkout("c1", now=1)
    assert shop.available("lamp", 1) == 0
    assert shop.checkout("c2", now=2) == {"lamp": 2}
    assert shop.available("lamp", 2) == 0


def test_labels_follow_live_availability() -> None:
    shop = _shop(lamp=5)
    assert shop.label("lamp", 0) == "In stock"
    shop.reserve("c1", "lamp", 3, now=0)
    assert shop.label("lamp", 1) == "Only 2 left"
    shop.reserve("c2", "lamp", 2, now=1)
    assert shop.label("lamp", 2) == "Sold out"
    assert shop.label("lamp", 15) == "Only 3 left"
    assert shop.label("chair", 0) == "Sold out"


def test_invalid_requests_change_nothing() -> None:
    shop = _shop(lamp=2)
    shop.reserve("c1", "lamp", 1, now=0)
    with pytest.raises(ValueError):
        shop.reserve("c1", "lamp", 0, now=1)
    with pytest.raises(OutOfStock):
        shop.reserve("c1", "desk", 1, now=1)
    assert shop.available("lamp", 1) == 1
    assert list(shop.checkout("c1", now=2).items()) == [("lamp", 1)]
    with pytest.raises(ValueError):
        Reservations(hold_minutes=0)


def test_custom_hold_time() -> None:
    shop = Reservations(hold_minutes=60)
    shop.restock("lamp", 1)
    assert shop.reserve("c1", "lamp", 1, now=30) == Hold("c1", "lamp", 1, 90)
    assert shop.available("lamp", 89) == 0
    assert shop.available("lamp", 90) == 1
''')


def _ho_reservations() -> TaskFixture:
    return TaskFixture(
        id="HO-R1",
        split=SPLIT_HELDOUT,
        category=CATEGORY_DECOMPOSABLE,
        title="Cart reservations that stop overselling",
        request=_RESERVE_REQUEST,
        files={
            "catalog.py": _RESERVE_CATALOG,
            "stock.py": _RESERVE_STOCK_STUB,
            "holds.py": _RESERVE_HOLDS_STUB,
            "labels.py": _RESERVE_LABELS_STUB,
            "reservations.py": _RESERVE_SHOP_BASE,
            "test_reservations_smoke.py": _RESERVE_PUBLIC_TEST,
        },
        public_test_paths=("test_reservations_smoke.py",),
        protected_paths=("catalog.py",),
        hidden_tests={
            "test_hidden_stock.py": _RESERVE_HIDDEN_STOCK,
            "test_hidden_holds.py": _RESERVE_HIDDEN_HOLDS,
            "test_hidden_labels.py": _RESERVE_HIDDEN_LABELS,
            "test_hidden_reservations.py": _RESERVE_HIDDEN_SHOP,
        },
        reference_files={
            "stock.py": _RESERVE_STOCK_REF,
            "holds.py": _RESERVE_HOLDS_REF,
            "labels.py": _RESERVE_LABELS_REF,
            "reservations.py": _RESERVE_SHOP_REF,
        },
        component_files=("stock.py", "holds.py", "labels.py"),
        integration_files=("reservations.py",),
        notes=(
            "Decomposable (reserve case). stock, holds and labels are independent: stock and holds import only the "
            "protected catalog model (Hold, OutOfStock), labels imports nothing; reservations.py is the only module "
            "that imports them. Baseline: component stubs raise NotImplementedError and Reservations only checks "
            "stock at checkout, so carts never hold units. Hidden tests pin expiry at expires_at <= now, "
            "replace-per-cart-and-SKU holds, sorted expire/take results, the label thresholds, a cart reusing its "
            "own held units when changing a quantity, unchanged holds after rejected requests and checkout "
            "skipping expired holds."
        ),
    )


# ----------------------------------------------------------------------------------------------------------------
# Public API
# ----------------------------------------------------------------------------------------------------------------


def get_heldout_fixtures() -> list[TaskFixture]:
    """All held-out fixtures in a stable order; every call builds fresh objects."""
    return [_ho_webhooks(), _ho_search(), _ho_stays(), _ho_access(), _ho_control(), _ho_reservations()]


def get_heldout_fixture(task_id: str) -> TaskFixture:
    """The held-out fixture with `task_id`; raises KeyError for unknown ids."""
    for fixture in get_heldout_fixtures():
        if fixture.id == task_id:
            return fixture
    raise KeyError(f"unknown held-out fixture {task_id!r}; expected one of {HELDOUT_FIXTURE_IDS}")

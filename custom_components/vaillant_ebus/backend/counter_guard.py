"""Guard for counters that briefly show the answer of another register.

A reply on the bus carries no register id. On the owner's HMU00 the reply to the indoor unit's `B509 2802`
(`02000505165f0100 "HMU01"`) was decoded as `HcElecConsTotal` (7.75988e-10), and `YieldHwc` read 3145857 for one
5-minute read. A `total_increasing` sensor turns such a value into a permanent jump in the statistics.

Pure: it decides which value is shown and which register needs a fresh read. The coordinator does the reads.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

# A counter that cannot be read actively needs this long, and a value that moved on, before a break is accepted.
HOLD_SECONDS = 1800.0
# At most one fresh read per counter in this time, and this many per poll, so a bad bus is not loaded further.
CONFIRM_INTERVAL = 300.0
MAX_CONFIRM_READS = 10
# ebusd prints floats with six significant digits, so the same counter may appear to step back by that much.
DECREASE_TOLERANCE = 1e-5
# Fresh reads without any answer after which a counter counts as unreadable for now.
MAX_UNANSWERED_READS = 3
# A larger step is checked with a fresh read. Counters in kWh or hours and start counters move slowly; energy in Wh,
# expansion valve steps and raw counters of unknown unit move in larger numbers.
STEP_LIMIT = 100.0
LARGE_STEP_LIMIT = 50_000.0
# A non-zero float this small is bytes of another layout, never an energy or a count.
VANISHING_VALUE = 1e-6

# Counters of a day, week, month or year start at zero again by design, so a decrease says nothing there.
_PERIODIC_NAME = re.compile(r"day|week|month|year", re.IGNORECASE)


@dataclass(frozen=True)
class CounterKey:
    """One counter field and how far it may move in one step."""

    circuit: str
    name: str
    field: str
    step_limit: float = STEP_LIMIT

    # Identity of the counter; ebusd names are matched without case.
    @property
    def fold(self) -> str:
        return f"{self.circuit}.{self.name}.{self.field}".casefold()


# The step a counter may make without a check, from its unit and register name.
def step_limit(unit: str, name: str) -> float:
    slow = unit in ("kWh", "h") or name.casefold().endswith(("starts", "switches", "hours"))
    return STEP_LIMIT if slow else LARGE_STEP_LIMIT


# True when a counter restarts every period (`YieldHcDay`, `HcEnvYieldMonth`), judged by its register name.
def is_periodic_counter(name: str) -> bool:
    return _PERIODIC_NAME.search(name) is not None


# True when a new value follows from the previous one: no decrease (unless periodic) and no large step.
def is_plausible_step(previous: float, value: float, limit: float, periodic: bool) -> bool:
    if value < previous - abs(previous) * DECREASE_TOLERANCE:
        return periodic
    return value - previous <= limit


# The number behind a raw value, or None when no counter can have it (not finite, or a vanishing float).
def _counter_number(raw: str) -> float | None:
    value = float(raw)
    if not math.isfinite(value) or 0 < abs(value) < VANISHING_VALUE:
        return None
    return value


@dataclass
class _Candidate:
    """A value that is not shown yet, and what is known about it."""

    counter: CounterKey
    value: float
    since: float
    moved: bool = False


class CounterGuard:
    """Remember the accepted value per counter and hold back values that do not follow from it."""

    # Start without any accepted value.
    def __init__(self) -> None:
        self._accepted: dict[str, float] = {}
        self._accepted_raw: dict[str, str] = {}
        self._candidates: dict[str, _Candidate] = {}
        self._unreadable: set[str] = set()
        self._unanswered: dict[str, int] = {}
        # Kept when a value is accepted, so a wrong row that `find` keeps listing cannot cause a read on every poll.
        self._last_read: dict[str, float] = {}

    # Take a value from the register cache as the starting point.
    def seed(self, counter: CounterKey, raw: str) -> None:
        try:
            value = _counter_number(raw)
        except ValueError:
            return
        if value is not None:
            self._store(counter, value, raw)

    # Return the raw value when it is shown, else None (unknown). `now` is a monotonic time in seconds. ebusd answers
    # from its cache, so seeing the same value again on the next poll proves nothing. Text is not judged here.
    def accept(self, counter: CounterKey, raw: str, now: float) -> str | None:
        try:
            value = _counter_number(raw)
        except ValueError:
            return raw
        if value is None:
            return None
        previous = self._accepted.get(counter.fold)
        if previous is not None and self._follows(counter, previous, value):
            return self._store(counter, value, raw)
        candidate = self._track(counter, value, now)
        if counter.fold in self._unreadable and (
            previous is None or (candidate.moved and now - candidate.since >= HOLD_SECONDS)
        ):
            return self._store(counter, value, raw)
        return None

    # The counters that need a fresh read now, marked as read; a few per poll.
    def take_confirm_reads(self, now: float) -> list[CounterKey]:
        due = [
            candidate
            for fold, candidate in self._candidates.items()
            if fold not in self._unreadable
            and (fold not in self._last_read or now - self._last_read[fold] >= CONFIRM_INTERVAL)
        ][:MAX_CONFIRM_READS]
        for candidate in due:
            self._last_read[candidate.counter.fold] = now
        return [candidate.counter for candidate in due]

    # Judge a value that was just read from the bus. It settles the wait when it follows from the accepted value or
    # from the value that waits: the same wrong answer twice, from two separate reads, is not expected.
    def confirm(self, counter: CounterKey, raw: str, now: float) -> None:
        try:
            value = _counter_number(raw)
        except ValueError:
            return
        if value is None:
            return
        previous = self._accepted.get(counter.fold)
        candidate = self._candidates.get(counter.fold)
        if (previous is not None and self._follows(counter, previous, value)) or (
            candidate is not None and self._follows(counter, candidate.value, value, periodic=False)
        ):
            self._store(counter, value, raw)
            return
        self._track(counter, value, now)

    # ebusd has no usable active read for this counter (a passive message, or no data), so only time and movement can
    # settle it, until it is accepted again.
    def mark_unreadable(self, counter: CounterKey) -> None:
        self._unreadable.add(counter.fold)

    # A fresh read got no answer (timeout, paused bus). After a few, stop waiting for one: an unknown counter because
    # the adapter is stuck would be worse than the value ebusd has.
    def note_unanswered(self, counter: CounterKey) -> None:
        self._unanswered[counter.fold] = self._unanswered.get(counter.fold, 0) + 1
        if self._unanswered[counter.fold] >= MAX_UNANSWERED_READS:
            self.mark_unreadable(counter)

    # The last accepted raw value, for the register cache: without it a restart while a value waits would lose the
    # starting point.
    def last_accepted(self, counter: CounterKey) -> str | None:
        return self._accepted_raw.get(counter.fold)

    # Whether a value follows from an earlier one for this counter.
    def _follows(self, counter: CounterKey, earlier: float, value: float, periodic: bool | None = None) -> bool:
        restarts = is_periodic_counter(counter.name) if periodic is None else periodic
        return is_plausible_step(earlier, value, counter.step_limit, restarts)

    # Accept a value and end any wait.
    def _store(self, counter: CounterKey, value: float, raw: str) -> str:
        self._accepted[counter.fold] = value
        self._accepted_raw[counter.fold] = raw
        self._candidates.pop(counter.fold, None)
        self._unreadable.discard(counter.fold)
        self._unanswered.pop(counter.fold, None)
        return raw

    # Keep a value waiting. A different value that does not follow from the waiting one starts a new wait.
    def _track(self, counter: CounterKey, value: float, now: float) -> _Candidate:
        candidate = self._candidates.get(counter.fold)
        if candidate is not None and self._follows(counter, candidate.value, value, periodic=False):
            candidate.moved = candidate.moved or value > candidate.value
            candidate.value = value
            return candidate
        fresh = _Candidate(counter, value, now)
        self._candidates[counter.fold] = fresh
        return fresh

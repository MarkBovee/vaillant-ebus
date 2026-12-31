"""Read and write single weekdays of a controller timer program over ebusd.

Shared by the calendar platform and the `read_time_program` / `write_time_program` services, so both use the same
safety rules: a slot that cannot be read stops a change, a day is written slot 0 first, and every write is read back.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.exceptions import HomeAssistantError

from .backend.models import STATUS_WRITE_SUFFIX
from .backend.timer_program import (
    DAY_MESSAGE_SELECTOR,
    MAX_SLOTS_PER_DAY,
    SLOT_COUNT_SUFFIXES,
    WEEKDAYS,
    TimerProgramError,
    TimeSlot,
    build_day_message_write,
    build_day_writes,
    day_message_problem,
    ensure_all_slots_visible,
    has_temperature_column,
    parse_day_message,
    parse_slot,
    parse_slot_counts,
    validate_day,
)

if TYPE_CHECKING:
    from .coordinator import VaillantCoordinator


_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class DayRead:
    """What the controller answered for one weekday."""

    # The visible slots in controller order.
    slots: list[TimeSlot]
    # Whether the slot messages carry a temperature column (the write message then expects one too).
    with_temperature: bool
    # The slot count from the count message, or None when this configuration has no count message.
    counted: int | None
    # How many slot messages this configuration can read (0 to `limit`).
    readable: int
    # How many slots a day this program has messages for: 3, or more where the controller holds more (BASV0 heating).
    limit: int = MAX_SLOTS_PER_DAY
    # The day selector of a whole-day message (`Mo_Fr`), which may cover more weekdays than this one.
    day_selector: str | None = None
    # The whole-day message as the controller answered it, which a restore writes back unchanged.
    raw: str | None = None

    # Whether every slot the controller counts is visible, so the day can be shown and rewritten safely.
    @property
    def complete(self) -> bool:
        if self.counted is None:
            return self.readable == self.limit
        return self.counted <= len(self.slots)


class TimerProgramAccess:
    """One timer program (`Z1Timer`, `HwcTimer`, ...) on one circuit."""

    # Remember the coordinator, the message prefix and the circuit that hosts the program.
    def __init__(self, coordinator: VaillantCoordinator, prefix: str, circuit: str) -> None:
        self.coordinator = coordinator
        self.prefix = prefix
        self.circuit = circuit
        # Slots per weekday that this configuration can read, learned at each read of the day.
        self.readable_slots: dict[str, int] = {}
        # The last inspection of each weekday. `write_day` checks it for hidden slots before its first bus write.
        self._last_reads: dict[str, DayRead] = {}

    # How many slot messages a day this program has: the controller's own set where the integration defines one over
    # `B555` (BASV0 heating: 12), else the three of ebusd's configurations.
    @property
    def slot_limit(self) -> int:
        return self.coordinator.timer_program_slot_limit(self.circuit, self.prefix) or MAX_SLOTS_PER_DAY

    # Read one weekday without judging it: slots, layout, count and how many slot messages decode.
    # `force` reads past ebusd's cache; a read for display may use the cache.
    async def inspect_day(self, day: str, force: bool = True) -> DayRead:
        if self.coordinator.timer_program_day_message(self.circuit, self.prefix) is True:
            return await self._inspect_day_message(day, force)
        limit = self.slot_limit
        raw = [await self._read(f"{self.prefix}_{day}{index}", force) for index in range(limit)]
        counted = await self._slot_count(day, force)
        # Slots at or above the controller's count keep the times of a removed slot (issue #256): they are not part
        # of the day. Without the cut, the read-back after removing a slot would still show it and fail the write.
        in_use = raw if counted is None else raw[:counted]
        slots = [slot for slot in (parse_slot(value) for value in in_use) if slot is not None]
        readable = sum(value is not None for value in raw)
        self.readable_slots[day] = readable
        read = DayRead(
            slots=slots,
            with_temperature=any(has_temperature_column(value) for value in raw if value),
            counted=counted,
            readable=readable,
            limit=limit,
        )
        self._last_reads[day] = read
        return read

    # Read a weekday that is one message (VRT 350, VRC 470). Each day shows what its own message answers: the day
    # selector is passed on and never used to fill other days.
    async def _inspect_day_message(self, day: str, force: bool) -> DayRead:
        raw = await self._read(f"{self.prefix}_{day}", force)
        parsed = parse_day_message(raw)
        slots, selector = parsed if parsed is not None else ([], None)
        readable = 0 if parsed is None else MAX_SLOTS_PER_DAY
        self.readable_slots[day] = readable
        read = DayRead(
            slots=slots, with_temperature=False, counted=None, readable=readable, day_selector=selector, raw=raw
        )
        self._last_reads[day] = read
        return read

    # Read every slot of a weekday straight from the controller and check that none is hidden.
    # Returns the visible slots in order and whether the layout carries a temperature per slot.
    async def read_day(self, day: str) -> tuple[list[TimeSlot], bool]:
        read = await self.inspect_day(day)
        self.ensure_no_hidden_slots(day, read)
        # A copy: callers edit the list in place (the calendar pops a slot), and the guard in `write_day` must still
        # see what the controller answered.
        return list(read.slots), read.with_temperature

    # Refuse a change to a day that holds a slot this configuration cannot read, because rewriting the day would
    # drop it. `write_day` runs it before its first write, so every write path refuses before anything is written.
    @staticmethod
    def ensure_no_hidden_slots(day: str, read: DayRead) -> None:
        if read.counted is None and read.readable < read.limit:
            # Without a count message, an undefined slot read could hide a slot; only a fully readable day is safe.
            raise HomeAssistantError(
                f"Not every time slot of {day} can be read on this controller; nothing was changed"
            )
        try:
            ensure_all_slots_visible(day, read.slots, read.counted)
        except TimerProgramError as exc:
            raise HomeAssistantError(str(exc)) from exc

    # Refuse a day that holds, or would get, more slots than the program has messages for: a longer day would be
    # rewritten without its later slots. Callers of several days check all of them before the first write.
    def ensure_writable_size(self, day: str, stored: int, requested: int) -> None:
        limit = self.slot_limit
        if max(stored, requested) > limit:
            raise HomeAssistantError(
                f"Only days of at most {limit} time slots can be changed on this controller ({day}); "
                "nothing was changed"
            )

    # Refuse more slots than this configuration can read: a slot that cannot be read back could neither be checked nor
    # shown (issue #208 config).
    def _ensure_readable(self, day: str, requested: int) -> None:
        readable = self.readable_slots.get(day, self.slot_limit)
        if requested > readable:
            raise HomeAssistantError(
                f"This controller configuration can only read {readable} time slot(s) per day; nothing was changed"
            )

    # Refuse new slots that `write_day` would refuse for their number or their times. A change of several days calls it
    # for every day before its first write: a move rewrites the old day first, so a later refusal loses the slot.
    def ensure_day_accepts(self, day: str, stored: int, slots: list[TimeSlot]) -> None:
        if self.coordinator.timer_program_day_message(self.circuit, self.prefix) is True:
            self._day_message_value(day, slots)
            return
        self.ensure_writable_size(day, stored, len(slots))
        self._ensure_readable(day, len(slots))
        try:
            validate_day(slots, self.slot_limit)
        except TimerProgramError as exc:
            raise HomeAssistantError(f"{exc}; nothing was changed") from exc

    # The value a whole-day write of these slots would send, after every refusal of such a write. `write_day` calls it,
    # and a change of several days calls it for all of them before its first write.
    def _day_message_value(self, day: str, slots: list[TimeSlot]) -> str:
        if self.coordinator.timer_program_read_only(self.circuit, self.prefix):
            raise HomeAssistantError(f"{self.prefix} can only be read on this controller; nothing was changed")
        last_read = self._last_reads.get(day)
        if last_read is None:
            raise HomeAssistantError(f"{self.prefix}_{day} was not read before the change; nothing was changed")
        try:
            return build_day_message_write(last_read.raw, slots)
        except TimerProgramError as exc:
            raise HomeAssistantError(f"{self.prefix}_{day}: {exc}; nothing was changed") from exc

    # Write one day of a day-message program (VRT 350, issue #317). One message replaces the whole day, so all seven
    # days are read before and after, and a day that changed is written back.
    async def _write_day_message(self, day: str, slots: list[TimeSlot], value: str, before: str) -> list[TimeSlot]:
        async with self.coordinator.timer_day_lock:
            week = await self._read_week()
            if week[day] != before:
                raise HomeAssistantError(f"{day} changed on the controller in the meantime; nothing was changed")
            await self._send_day(day, value)
            try:
                after = await self._read_week()
            except HomeAssistantError as exc:
                raise HomeAssistantError(
                    f"{day} was sent to the controller, but the week could not be read back; check it there"
                ) from exc
            await self.coordinator.async_request_refresh()
            parsed = parse_day_message(after[day])
            stored = (
                parsed is not None
                and parsed[1] == DAY_MESSAGE_SELECTOR
                and _same_slots(parsed[0], sorted(slots), False)
            )
            others = [name for name in WEEKDAYS if name != day and after[name] != week[name]]
            if parsed is not None and stored and not others:
                return parsed[0]
            changed = [name for name in WEEKDAYS if after[name] != week[name]]
            if not changed:
                raise HomeAssistantError(f"The controller did not store {day}; it still holds the old times")
            raise HomeAssistantError(await self._restore_week(week, changed))

    # Write the old value of every changed day back where that is possible, and say what the controller then holds.
    async def _restore_week(self, week: dict[str, str], changed: list[str]) -> str:
        for name in changed:
            if day_message_problem(week[name]) is None:
                await self._send_day(name, week[name])
        failed = f"The controller did not store the change as asked (changed: {', '.join(changed)})"
        try:
            held = await self._read_week()
        except HomeAssistantError:
            return f"{failed}, and the week could not be read back; check it there"
        await self.coordinator.async_request_refresh()
        differing = [
            f"{name} now holds {held[name]}, was {week[name]}" for name in WEEKDAYS if held[name] != week[name]
        ]
        if not differing:
            return f"{failed}; the old times were put back"
        return f"{failed} and not every day could be put back: {'; '.join(differing)}"

    # Read the raw message of all seven weekdays. It leaves `_last_reads` alone: that holds what the caller's change
    # was made from.
    async def _read_week(self) -> dict[str, str]:
        return {name: await self._read(f"{self.prefix}_{name}", True) or "" for name in WEEKDAYS}

    # Send one whole-day message. Whether it was stored is judged by reading the week, not by the answer.
    async def _send_day(self, day: str, value: str) -> None:
        try:
            await self.coordinator.async_write_register(
                self.circuit,
                f"{self.prefix}_{day}",
                value,
                strict_verify=False,
                refresh=False,
                require_discovered=False,
                day_write=True,
            )
        except Exception:
            _LOGGER.exception("Writing %r to %s_%s failed", value, self.prefix, day)

    # Write one weekday slot by slot, then read it back and refresh the coordinator.
    # A write the controller acknowledges but ignores is caught by comparing the read-back with the request.
    # Returns the slots the controller stored.
    async def write_day(
        self,
        day: str,
        slots: list[TimeSlot],
        with_temperature: bool,
        default_temperature: float | None,
        compare_temperature: bool = False,
    ) -> list[TimeSlot]:
        # A program the integration reads over its own B555 definitions has no tested write message on that
        # controller (circulation on the BASS3 and BASV0, silent mode off the CTLV3 SW0808): refuse before the first
        # bus write, with a clear message. `async_write_registers` refuses the same messages for every other write path.
        if self.coordinator.timer_program_read_only(self.circuit, self.prefix):
            raise HomeAssistantError(f"{self.prefix} can only be read on this controller; nothing was changed")
        if self.coordinator.timer_program_day_message(self.circuit, self.prefix) is True:
            value = self._day_message_value(day, slots)
            # Shielded and locked like the slot-counted days: a cancelled caller must not leave the week unchecked.
            task = asyncio.ensure_future(self._write_day_message(day, slots, value, self._last_reads[day].raw or ""))
            task.add_done_callback(_consume_exception)
            return await asyncio.shield(task)
        # The hidden-slot guard lives here, not in the callers: the PR #229 action skipped it once, and the count
        # write would have dropped slots this configuration cannot read. Without an inspection there is nothing to
        # check, so the write is refused.
        last_read = self._last_reads.get(day)
        if last_read is None:
            raise HomeAssistantError(f"{self.prefix}_{day} was not read before the change; nothing was changed")
        self.ensure_no_hidden_slots(day, last_read)
        self._ensure_readable(day, len(slots))
        self.ensure_writable_size(day, max(len(last_read.slots), last_read.counted or 0), len(slots))
        try:
            writes = build_day_writes(slots, with_temperature, default_temperature, last_read.limit)
        except TimerProgramError as exc:
            raise HomeAssistantError(str(exc)) from exc
        # Where the program has one setpoint, the controller would keep the last temperature for every slot (issue
        # #307). Judged on the built writes, so a default temperature filled in for a slot counts as well.
        if (
            self.coordinator.timer_program_one_setpoint(self.circuit, self.prefix) is True
            and len({value.rsplit(";", 1)[1] for value in writes}) > 1
        ):
            raise HomeAssistantError(
                f"{self.prefix} has one target temperature for all time slots on this controller, so give every slot "
                "the same temperature; nothing was changed"
            )
        name = f"{self.prefix}_{day}"
        if self.coordinator.timer_program_uses_day_writes(self.circuit, self.prefix) is True:
            # Shielded: a cancelled caller (an automation that restarts) must not stop between two slots, so the day
            # is always finished or put back. The lock keeps a calendar edit and an action from mixing their slots.
            write = asyncio.ensure_future(
                self._write_whole_day(day, slots, writes, last_read, compare_temperature and with_temperature)
            )
            write.add_done_callback(_consume_exception)
            return await asyncio.shield(write)
        for value in writes:
            ok = await self.coordinator.async_write_register(
                self.circuit, name, value, strict_verify=False, refresh=False, require_discovered=False
            )
            if not ok:
                raise HomeAssistantError(f"ebusd did not accept writing {value!r} to {name}")
        stored, _ = await self.read_day(day)
        if not _same_slots(stored, sorted(slots), compare_temperature and with_temperature):
            raise HomeAssistantError(f"The controller did not store the new time slots for {day}")
        await self.coordinator.async_request_refresh()
        return stored

    # Write a day whose every slot message carries the slot count and answers with a status (BASS3, issue #235).
    # The first slot already changes the day, so a refusal after it leaves a mixed day: the old slots are then written
    # back once, from slot 0 in order, and the error says what the controller holds. Everything needed for that is
    # checked before the first write; an empty day cannot be written or restored (clearing has no test on this path).
    async def _write_whole_day(
        self, day: str, slots: list[TimeSlot], writes: list[str], before: DayRead, compare_temperature: bool
    ) -> list[TimeSlot]:
        if not slots or not before.slots:
            raise HomeAssistantError(
                f"A day without time slots cannot be changed on this controller ({day}); nothing was changed"
            )
        try:
            if not before.with_temperature:
                raise TimerProgramError(f"The temperatures of {day} could not be read")
            restore = build_day_writes(before.slots, True, None, before.limit)
        except TimerProgramError as exc:
            raise HomeAssistantError(f"{exc}; nothing was changed") from exc
        async with self.coordinator.timer_day_lock:
            # The request was made from `before`, which is also what a restore writes: both are only right while the
            # controller still holds it (another edit or the panel may have changed the day since).
            current = await self.inspect_day(day)
            self.ensure_no_hidden_slots(day, current)
            if not _same_slots(current.slots, before.slots, True):
                raise HomeAssistantError(f"{day} changed on the controller in the meantime; nothing was changed")
            accepted = await self._write_slots(day, writes)
            if accepted == len(writes):
                try:
                    stored, _ = await self.read_day(day)
                except HomeAssistantError as exc:
                    raise HomeAssistantError(
                        f"The new time slots of {day} were written, but could not be read back; check them there"
                    ) from exc
                await self.coordinator.async_request_refresh()
                if not _same_slots(stored, sorted(slots), compare_temperature):
                    raise HomeAssistantError(f"The controller did not store the new time slots for {day}")
                return stored
            # A first slot without a clear answer (a timeout) may still have been stored: only the read-back can say
            # that nothing changed. Otherwise the day is put back like after a later refusal.
            if accepted == 0 and await self._still_holds(day, before):
                raise HomeAssistantError(f"The controller refused the change of {day}; nothing was changed")
            restored = await self._write_slots(day, restore) == len(restore)
            raise HomeAssistantError(await self._restore_report(day, before, restored))

    # Whether the controller certainly still holds the day as it was read before; an unreadable day is not certain.
    async def _still_holds(self, day: str, before: DayRead) -> bool:
        try:
            return _same_slots((await self.inspect_day(day)).slots, before.slots, True)
        except HomeAssistantError:
            return False

    # Say what the controller holds after a refused day write and one attempt to put the old slots back.
    async def _restore_report(self, day: str, before: DayRead, restored: bool) -> str:
        try:
            held = await self.inspect_day(day)
        except HomeAssistantError:
            return f"The controller refused a time slot of {day}, and the day could not be read back; check it there"
        await self.coordinator.async_request_refresh()
        if restored and _same_slots(held.slots, before.slots, True):
            return f"The controller refused a time slot of {day}; the old slots were put back"
        now = ", ".join(f"{slot.start:%H:%M}-{slot.end:%H:%M}" for slot in held.slots) or "no time slots"
        return (
            f"The controller refused a time slot of {day} and the old slots could not be put back; it now holds {now}"
        )

    # Write slots in order until one is not accepted; returns how many were. A failing call counts as not accepted,
    # because it must lead to the restore as well.
    async def _write_slots(self, day: str, writes: list[str]) -> int:
        for index, value in enumerate(writes):
            try:
                accepted = await self.coordinator.async_write_register(
                    self.circuit,
                    f"{self.prefix}_{day}{STATUS_WRITE_SUFFIX}",
                    value,
                    strict_verify=False,
                    refresh=False,
                    require_discovered=False,
                    day_write=True,
                )
            except Exception:
                _LOGGER.exception("Writing %r to %s_%s failed", value, self.prefix, day)
                return index
            if not accepted:
                return index
        return len(writes)

    # Read one register; a message this configuration does not define reads as no value.
    # Any other failure stops the change: a slot that could not be read would look free, and rewriting the day
    # would then drop it.
    async def _read(self, name: str, force: bool) -> str | None:
        value = await self.coordinator.async_read_register(self.circuit, name, force=force)
        if value is None or (value.startswith("ERR:") and "element not found" not in value.casefold()):
            # One retry: a single bus error (a read timeout on the owner's controller) should not block the change.
            value = await self.coordinator.async_read_register(self.circuit, name, force=True)
        if value is not None and "element not found" in value.casefold():
            return None
        if value is None or value.startswith("ERR:"):
            raise HomeAssistantError(f"Could not read {name} from the controller; nothing was changed")
        return value

    # Read the controller's slot count for a weekday, or None when this configuration has no count message.
    async def _slot_count(self, day: str, force: bool) -> int | None:
        for suffix in SLOT_COUNT_SUFFIXES:
            counts = parse_slot_counts(await self._read(f"{self.prefix}_{suffix}", force))
            if counts is not None:
                return counts[WEEKDAYS.index(day)]
        return None


# Retrieve the exception of a day write whose caller was cancelled, so asyncio does not report it as lost.
def _consume_exception(task: asyncio.Future[list[TimeSlot]]) -> None:
    if not task.cancelled() and (exc := task.exception()) is not None:
        _LOGGER.debug("Day write ended with: %s", exc)


# Compare stored and requested slots by their times and, when asked, by their temperatures.
def _same_slots(stored: list[TimeSlot], requested: list[TimeSlot], with_temperature: bool) -> bool:
    if with_temperature:
        return stored == requested
    return [(slot.start, slot.end) for slot in stored] == [(slot.start, slot.end) for slot in requested]

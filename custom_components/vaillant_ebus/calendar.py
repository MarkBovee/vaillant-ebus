"""eBUS timer programs as Home Assistant calendars; the hot water program can be edited (issue #208)."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, time, timedelta
from typing import Any

from homeassistant.components.calendar import CalendarEntity, CalendarEntityFeature, CalendarEvent
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .backend.timer_program import (
    END_OF_DAY,
    SLOT_COUNT_SUFFIXES,
    TimeSlot,
    parse_day_message,
    parse_slot_counts,
    slot_to_output,
)
from .const import DOMAIN
from .coordinator import VaillantCoordinator, get_register_value
from .entity_naming import TranslatedNameMixin
from .timer_access import TimerProgramAccess

WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
SCHEDULES = {
    # `CcTimer` is the hot water circulation program (issue #235), not the heating program (that is `Z1Timer`).
    "Circulation Program": "CcTimer",
    "Zone Program": "Z1Timer",
    "Domestic Hot Water Program": "HwcTimer",
    "Cooling Program": "Z1CoolingTimer",
    "Cooling Program 2": "Z2CoolingTimer",
}
# Programs whose slots may be written: the hot water program (proven on two CTLV2 configurations, issue #208) and the
# silent mode program, whose calendar exists only on the CTLV3 SW0808 where its write was tested (issue #256). The
# BASS3 programs with a whole-day write are editable as well (issue #235); the coordinator knows them from the hardware.
WRITABLE_PREFIXES = frozenset({"HwcTimer", "SilentTimer"})
_BYDAY = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}


# Create calendar entities for heating/DHW schedules
async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: VaillantCoordinator = hass.data[DOMAIN][entry.entry_id]
    added_prefixes: set[str] = set()

    # Add each discovered schedule once, including schedules found later.
    # A fixed added flag would lose capabilities arriving during rediscovery.
    def _ensure_calendars() -> None:
        if not coordinator.discovery_ready or coordinator.heating_circuit is None:
            return
        schedules = {
            "Circulation Program": ("CcTimer", coordinator.heating_circuit, coordinator.heating_circuit),
            "Domestic Hot Water Program": ("HwcTimer", coordinator.heating_circuit, "dhw"),
        }
        # The silent mode program (issue #256) only where all its slots can be read: ebusd's own configuration
        # decodes slot 0 only, so a calendar from slot 0 alone would hide the second slot.
        if coordinator.has_controller_register("SilentTimer_Monday1"):
            schedules["Silent Mode Program"] = ("SilentTimer", coordinator.heating_circuit, coordinator.heating_circuit)
        for zone in coordinator.zone_circuits():
            number = zone[1:]
            circuit = coordinator.zone_circuits()[zone]
            schedules.setdefault(
                "Zone Program" if number == "1" else f"Zone {number} Program",
                (f"Z{number}Timer", circuit, zone),
            )
            schedules.setdefault(
                "Cooling Program" if number == "1" else f"Cooling Program {number}",
                (f"Z{number}CoolingTimer", circuit, zone),
            )
        # A VRT 350 or VRC 470 keeps one message per weekday; its heating program is `HcTimer` (issue #317).
        controller = coordinator.heating_circuit
        if coordinator.timer_program_day_message(controller, "HcTimer") is True:
            schedules["Zone Program"] = ("HcTimer", controller, controller)
        available = [
            (name, prefix, circuit, device_circuit)
            for name, (prefix, circuit, device_circuit) in schedules.items()
            if prefix not in added_prefixes
            and circuit is not None
            and (
                coordinator.timer_program_day_message(circuit, prefix) is True
                or (
                    coordinator.has_zone_register(circuit, device_circuit, f"{prefix[2:]}_Monday0")
                    if device_circuit.startswith("z")
                    else coordinator.has_controller_register(f"{prefix}_Monday0")
                )
            )
        ]
        if not available:
            return
        async_add_entities(
            EbusdCalendar(coordinator, entry, name, prefix, circuit, device_circuit)
            for name, prefix, circuit, device_circuit in available
        )
        added_prefixes.update(prefix for _, prefix, _, _ in available)

    _ensure_calendars()
    coordinator.register_post_discovery_callback(_ensure_calendars)


class EbusdCalendar(TranslatedNameMixin, CoordinatorEntity[VaillantCoordinator], CalendarEntity):
    """Expose a weekly eBUS timer program; the hot water program also accepts new, changed and deleted slots."""

    _attr_has_entity_name = True

    # Initialize calendar entity with timer prefix
    def __init__(
        self,
        coordinator: VaillantCoordinator,
        entry: ConfigEntry,
        name: str,
        prefix: str,
        circuit: str | None = None,
        device_circuit: str | None = None,
    ) -> None:
        super().__init__(coordinator)
        self._prefix = prefix
        self._circuit = circuit or coordinator.heating_circuit
        self._set_entity_name(name, "calendar")
        self._attr_unique_id = f"{entry.entry_id}_calendar_{prefix.lower()}"
        self._attr_device_info = coordinator.get_device_info(device_circuit or self._circuit)
        # One change at a time: each edit reads a whole day and writes it back.
        self._edit_lock = asyncio.Lock()
        # Reads and writes of single weekdays, shared with the time program services.
        self._access = TimerProgramAccess(coordinator, prefix, self._circuit or "")
        # How many slot messages a day the program has (3, or more on a controller whose B555 limits are known).
        self._slot_limit = self._access.slot_limit
        # One message per weekday instead of one per slot (issue #317).
        self._day_message = coordinator.timer_program_day_message(self._circuit or "", prefix) is True
        # A program the integration reads over its own B555 set (BASS3) offers no editing: the write would be refused.
        self._whole_days = coordinator.timer_program_uses_day_writes(self._circuit or "", prefix) is True
        read_only = coordinator.timer_program_read_only(self._circuit or "", prefix)
        if (prefix in WRITABLE_PREFIXES or self._whole_days or self._day_message) and not read_only:
            self._attr_supported_features = (
                CalendarEntityFeature.CREATE_EVENT
                | CalendarEntityFeature.UPDATE_EVENT
                | CalendarEntityFeature.DELETE_EVENT
            )

    # The event that is active now, or the next one within the coming eight days.
    @property
    def event(self) -> CalendarEvent | None:
        now = dt_util.now()
        events = self._events_between(now, now + timedelta(days=8))
        active = [event for event in events if event.start <= now < event.end]
        return active[0] if active else next((event for event in events if event.start >= now), None)

    # Return calendar events in the given date range
    async def async_get_events(
        self,
        hass: HomeAssistant,
        start_date: datetime,
        end_date: datetime,
    ) -> list[CalendarEvent]:
        return self._events_between(start_date, end_date)

    # Build list of timer events between start and end dates
    def _events_between(
        self,
        start_date: datetime,
        end_date: datetime,
    ) -> list[CalendarEvent]:
        events: list[CalendarEvent] = []
        counts = self._slot_counts()
        day = start_date.date()
        while day <= end_date.date():
            weekday = WEEKDAYS[day.weekday()]
            # A slot at or above the controller's count for the day is a leftover of a removed slot (issue #256).
            limit = self._slot_limit if counts is None else min(self._slot_limit, counts[day.weekday()])
            for slot, value in enumerate(self._slot_values(weekday, limit)):
                event = _parse_slot(day, value, self.name or self.english_name or "", uid=f"{weekday}:{slot}")
                if event and event.end > start_date and event.start < end_date:
                    events.append(event)
            day += timedelta(days=1)
        return events

    # The `from;to` values of one weekday: one register per slot, or the pairs of the day's single message.
    def _slot_values(self, weekday: str, limit: int) -> list[str | None]:
        if not self._day_message:
            return [self._value(f"{self._prefix}_{weekday}{slot}") for slot in range(limit)]
        parsed = parse_day_message(self._value(f"{self._prefix}_{weekday}"))
        return [f"{entry['start']};{entry['end']}" for entry in map(slot_to_output, parsed[0] if parsed else [])]

    # Add a slot on every weekday the new event covers: its own weekday, or each BYDAY of a weekly rule.
    # The controller only stores weekly slots, so a single event is stored as a weekly slot too (issue #208).
    async def async_create_event(self, **kwargs: Any) -> None:
        slot = _slot_from_times(kwargs["dtstart"], kwargs["dtend"])
        async with self._edit_lock:
            days = {day: await self._read_day(day) for day in _event_weekdays(kwargs["dtstart"], kwargs.get("rrule"))}
            # Checked for every day before the first write, so a refused day does not leave the others changed.
            if self._whole_days and any(not slots for slots, _ in days.values()):
                raise HomeAssistantError("An empty day cannot be filled on this controller; nothing was changed")
            for day, (slots, _) in days.items():
                self._access.ensure_day_accepts(day, len(slots), [*slots, slot])
            await self._write_days([(day, [*slots, slot], column) for day, (slots, column) in days.items()])

    # Remove the slot behind an event; the uid names the weekday and the slot index.
    # Every occurrence of a weekly slot is the same controller slot, so the recurrence range does not matter.
    async def async_delete_event(
        self, uid: str, recurrence_id: str | None = None, recurrence_range: str | None = None
    ) -> None:
        day, index = _parse_uid(uid)
        async with self._edit_lock:
            slots, with_temperature = await self._read_day(day)
            if index >= len(slots):
                raise HomeAssistantError("This time slot no longer exists; refresh the calendar")
            remaining = [slot for position, slot in enumerate(slots) if position != index]
            await self._write_day(day, remaining, with_temperature)

    # Move or resize a slot: remove it from its weekday, then add the new times on the event's weekday(s).
    # The slot keeps its target temperature when it stays on the same layout.
    async def async_update_event(
        self,
        uid: str,
        event: dict[str, Any],
        recurrence_id: str | None = None,
        recurrence_range: str | None = None,
    ) -> None:
        day, index = _parse_uid(uid)
        targets = _event_weekdays(event["dtstart"], event.get("rrule"))
        async with self._edit_lock:
            slots, with_temperature = await self._read_day(day)
            if index >= len(slots):
                raise HomeAssistantError("This time slot no longer exists; refresh the calendar")
            old = slots.pop(index)
            new = _slot_from_times(event["dtstart"], event["dtend"], old.temperature)
            days = {target: await self._read_day(target) for target in targets if target != day}
            # A program written as whole days cannot empty a day or fill an empty one. Checked before the first write:
            # the slot would otherwise be gone from its old day when the new day refuses it.
            if self._whole_days and ((day not in targets and not slots) or any(not read[0] for read in days.values())):
                raise HomeAssistantError(
                    "A day cannot be emptied or filled from empty on this controller; nothing was changed"
                )
            # Every target that cannot take the slot (too many, overlap) is refused before the first write, for the same
            # reason. A day-message program also checks the old day, which may be refused for what it is left with.
            if self._day_message and day not in targets:
                self._access.ensure_day_accepts(day, len(slots) + 1, slots)
            for target in targets:
                current = slots if target == day else days[target][0]
                self._access.ensure_day_accepts(target, len(current), [*current, new])
            writes = []
            for target in targets:
                current, target_temperature = (slots, with_temperature) if target == day else days[target]
                writes.append((target, [*current, new], target_temperature))
            # The old day last: a failure halfway then leaves the slot on both days instead of on neither.
            if day not in targets:
                writes.append((day, slots, with_temperature))
            await self._write_days(writes)

    # Read every slot of a weekday straight from the controller and check that none is hidden.
    # Returns the visible slots in order and whether the layout carries a temperature per slot.
    async def _read_day(self, day: str) -> tuple[list[TimeSlot], bool]:
        return await self._access.read_day(day)

    # Write several weekdays in order. A failure after the first one names the days that did change, so the message
    # never says that nothing was changed when something was.
    async def _write_days(self, writes: list[tuple[str, list[TimeSlot], bool]]) -> None:
        done: list[str] = []
        for day, slots, with_temperature in writes:
            try:
                await self._write_day(day, slots, with_temperature)
            except HomeAssistantError as exc:
                if not done:
                    raise
                reason = str(exc).replace("; nothing was changed", "")
                raise HomeAssistantError(
                    f"Only part of the change was made: {', '.join(done)} already changed, then {day} failed. {reason}"
                ) from exc
            done.append(day)

    # Write one weekday slot by slot; the shared access reads it back and refreshes the coordinator.
    async def _write_day(self, day: str, slots: list[TimeSlot], with_temperature: bool) -> None:
        await self._access.write_day(day, slots, with_temperature, self._default_temperature(slots))

    # The temperature for a new slot: one of the day's slots, else the hot water setpoint for the hot water program. The
    # heating and cooling programs get no default: the hot water setpoint is no room temperature.
    def _default_temperature(self, slots: list[TimeSlot]) -> float | None:
        known = next((slot.temperature for slot in slots if slot.temperature is not None), None)
        if known is not None:
            return known
        if self._prefix != "HwcTimer":
            return None
        try:
            return float(self._value("HwcTempDesired") or "")
        except ValueError:
            return None

    # The controller's slot count per weekday from the program's count message, or None when it has none.
    def _slot_counts(self) -> list[int] | None:
        for suffix in SLOT_COUNT_SUFFIXES:
            counts = parse_slot_counts(self._value(f"{self._prefix}_{suffix}"))
            if counts is not None:
                return counts
        return None

    # Get timer register value from coordinator data or register cache
    def _value(self, name: str) -> str | None:
        c = self._circuit
        if c is None:
            return None
        value = get_register_value(self.coordinator, c, name)
        if value is not None:
            return value
        expected = f"{c}.{name}".casefold()
        register = next(
            (value for key, value in self.coordinator.registers.items() if key.casefold() == expected),
            None,
        )
        return register.value.get("value") if register else None


# Parse a timer slot string into a CalendarEvent.
# With a uid the event is one occurrence of a weekly slot, so editing "all events" maps to the controller slot.
def _parse_slot(day: date, value: str | None, name: str, uid: str | None = None) -> CalendarEvent | None:
    if not value:
        return None
    parts = value.split(";")
    if len(parts) < 2 or parts[0] == "00:00" and parts[1] == "00:00":
        return None
    # The controller ends a slot at midnight with `24:00`, which `strptime` rejects; it is 00:00 of the next day.
    # Issue #256 - the silent mode slot 21:00-24:00 vanished from the calendar because of it.
    ends_at_midnight = parts[1].strip() == "24:00"
    try:
        start_time = datetime.strptime(parts[0], "%H:%M").time()
        end_time = datetime.strptime("00:00" if ends_at_midnight else parts[1], "%H:%M").time()
    except ValueError:
        return None
    start = dt_util.as_local(datetime.combine(day, start_time))
    end = dt_util.as_local(datetime.combine(day, end_time))
    if end <= start:
        end += timedelta(days=1)
    description = f"Target temperature: {parts[2]} C" if len(parts) > 2 and parts[2] != "-" else None
    if uid is None:
        return CalendarEvent(start=start, end=end, summary=name, description=description)
    return CalendarEvent(
        start=start,
        end=end,
        summary=name,
        description=description,
        uid=uid,
        rrule="FREQ=WEEKLY",
        recurrence_id=day.isoformat(),
    )


# Turn an event's start and end into a slot of one day.
# The controller has no slot across midnight, so the event must start and end on the same date. A slot that runs to
# midnight is the exception: the calendar shows it ending at 00:00 on the next day (`_parse_slot`), and the controller
# calls that end 24:00, so an edit of such an event has to map back to it.
def _slot_from_times(start: Any, end: Any, temperature: float | None = None) -> TimeSlot:
    if not isinstance(start, datetime) or not isinstance(end, datetime):
        raise HomeAssistantError("A time slot needs a start and end time, not a whole day")
    local_start, local_end = dt_util.as_local(start), dt_util.as_local(end)
    end_time = local_end.time().replace(second=0, microsecond=0)
    if local_end.date() != local_start.date():
        if local_end.date() != local_start.date() + timedelta(days=1) or end_time != time.min:
            raise HomeAssistantError("A time slot must start and end on the same day")
        end_time = END_OF_DAY
    return TimeSlot(local_start.time().replace(second=0, microsecond=0), end_time, temperature)


# List the weekdays an event covers: each BYDAY of a weekly rule, else the weekday of its start.
# Only a weekly rule (or none) matches how the controller stores slots, so any other rule is refused.
def _event_weekdays(start: Any, rrule: str | None) -> list[str]:
    days: list[str] = []
    rules = {
        key.strip().upper(): value.strip()
        for key, _, value in (part.partition("=") for part in (rrule or "").split(";") if part.strip())
    }
    # `INTERVAL=1` is the default weekly repeat; some clients write it out, so only another interval is refused.
    interval = rules.get("INTERVAL", "1").strip()
    if rules and (rules.get("FREQ", "").upper() != "WEEKLY" or interval != "1" or {"COUNT", "UNTIL"} & rules.keys()):
        raise HomeAssistantError("Time slots repeat every week without end; use a plain weekly rule or none")
    for code in rules.get("BYDAY", "").split(","):
        key = code.strip()[-2:].upper()
        if not key:
            continue
        if key not in _BYDAY:
            raise HomeAssistantError(f"Unknown weekday {code!r} in the repeat rule")
        days.append(WEEKDAYS[_BYDAY[key]])
    if days:
        return list(dict.fromkeys(days))
    return [WEEKDAYS[dt_util.as_local(start).weekday() if isinstance(start, datetime) else start.weekday()]]


# Split an event uid (`Monday:1`) into the weekday and the slot index.
def _parse_uid(uid: str) -> tuple[str, int]:
    day, _, index = uid.partition(":")
    if day not in WEEKDAYS or not index.isdigit():
        raise HomeAssistantError(f"Unknown time slot {uid!r}")
    return day, int(index)

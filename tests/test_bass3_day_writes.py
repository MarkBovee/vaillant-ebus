"""BASS3 day writes over B555, from the time program access to the ebusd commands (issue #235)."""

from __future__ import annotations

import asyncio
import re
import sys
import tempfile
from datetime import datetime, time
from unittest.mock import AsyncMock

import pytest
import yaml

from tests import test_coordinator as tc
from tests.fake_ebusd import FIXTURES_DIR, load_find_lines

mock_homeassistant = sys.modules["homeassistant"]

from vaillant_ebus.backend.ebus_service import EbusService  # noqa: E402
from vaillant_ebus.backend.models import SendResult  # noqa: E402
from vaillant_ebus.backend.timer_program import TimeSlot  # noqa: E402
from vaillant_ebus.coordinator import VaillantCoordinator  # noqa: E402
from vaillant_ebus.timer_access import TimerProgramAccess  # noqa: E402

THREE_SLOTS = ["00:00;03:00;27.0", "10:00;20:30;27.0", "22:30;24:00;27.0"]
END_OF_DAY = time.max


class _Bass3:
    """A BASS3 as jlrosende measured it: the slot count cuts the day, a slot is only accepted after the one before."""

    # Start with the Monday slots of one program; `refuse` lists the write numbers that get the given status.
    def __init__(self, slots: list[str], refuse: dict[int, str] | None = None) -> None:
        self.slots = list(slots)
        self.refuse = refuse or {}
        self.writes: list[str] = []
        self.last_slot: int | None = None

    # Answer one ebusd TCP command.
    async def send(self, cmd: str) -> SendResult:
        if match := re.fullmatch(r"write -c bass (\w+)_MondayB555 (.*)", cmd):
            self.writes.append(match.group(2))
            return SendResult(data=self._write(match.group(2)))
        if match := re.search(r"_Monday(\d)$", cmd):
            index = int(match.group(1))
            return SendResult(data=self.slots[index] if index < len(self.slots) else "00:00;00:00;-")
        if cmd.endswith("_Timeslots"):
            return SendResult(data=f"{len(self.slots)};1;1;1;1;1;1")
        return SendResult(data="ERR: element not found")

    # Apply one slot write and return the status byte.
    def _write(self, value: str) -> str:
        index, count, rest = value.split(";", 2)
        if (status := self.refuse.get(len(self.writes))) is not None:
            return status
        if int(index) and self.last_slot != int(index) - 1:
            return "4"
        self.last_slot = int(index)
        self.slots = (self.slots + ["00:00;00:00;-"] * 3)[: int(count)]
        self.slots[int(index)] = rest
        return "0"


# Build the access for one BASS3 program on a real coordinator and transport, with only the socket replaced.
def _access(tmpdir: str, bass3: _Bass3, prefix: str = "Z1CoolingTimer") -> TimerProgramAccess:
    coordinator = VaillantCoordinator(tc._hass(tmpdir), tc._entry())
    coordinator.ebus = EbusService(host="127.0.0.1", port=1)
    coordinator.ebus.send_command = bass3.send
    coordinator.ebus._writer = coordinator.ebus._reader = AsyncMock()
    coordinator._graph = tc.DISCOVERY.DiscoveryService.build_device_graph(
        load_find_lines("community/geniaset_bass3_discovery.yaml", after=True)
    )
    coordinator._ebusd_connected = True
    coordinator.async_request_refresh = AsyncMock()
    return TimerProgramAccess(coordinator, prefix, "bass")


CHANGED = [
    TimeSlot(time(0, 0), time(3, 0), 27.0),
    TimeSlot(time(10, 0), time(19, 0), 26.0),
    TimeSlot(time(22, 30), END_OF_DAY, 27.0),
]


# Intent: the write definition is byte for byte the one jlrosende tested, per program and day.
# Why: issue #235 - the telegram, the HTM times and the trailing status field were verified on a real BASS3.
def test_day_write_definition_matches_the_tested_one() -> None:
    graph = tc.DISCOVERY.DiscoveryService.build_device_graph(
        load_find_lines("community/geniaset_bass3_discovery.yaml", after=True)
    )
    writes = [d for d in tc.RUNTIME_DEFINITIONS.b555_timer_definitions(graph) if d.startswith("w,")]

    assert (
        "w,bass,Z1CoolingTimer_MondayB555,,,15,B555,a6000100,slot,,UCH,,,,count,,UCH,,,,from,,HTM,,,,to,,HTM,,,,"
        "temp,,UIN,10,,,status,s,UCH,,," in writes
    )
    assert len(writes) == 3 * 7
    assert not any("CcTimer" in d for d in writes)
    keys = tc.RUNTIME_DEFINITIONS.calendar_slot_register_keys(graph)
    assert "bass.z1coolingtimer_mondayb555" in keys


# Intent: the definitions and the read-only set stay the same once ebusd lists them.
# Why: AGENTS.md - a gate must survive our own definitions in `find`.
def test_day_writes_survive_rediscovery() -> None:
    lines = load_find_lines("community/geniaset_bass3_discovery.yaml", after=True)
    build = tc.DISCOVERY.DiscoveryService.build_device_graph
    first = tc.RUNTIME_DEFINITIONS.b555_timer_definitions(build(lines))
    listed = [f"{p[1]} {p[2]} = no data stored" for d in first if (p := d.split(",", 3))]

    assert tc.RUNTIME_DEFINITIONS.b555_timer_definitions(build(lines + listed)) == first


# Intent: a changed day is rewritten whole, slot 0 first, with the same count, and read back.
# Why: issue #235 - a smaller count drops slots and a slot out of order is refused with status 4.
@pytest.mark.parametrize("prefix", ["Z1Timer", "Z1CoolingTimer", "HwcTimer"])
async def test_day_is_rewritten_in_order(prefix: str) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        bass3 = _Bass3(THREE_SLOTS)
        access = _access(tmpdir, bass3, prefix)
        await access.read_day("Monday")

        stored = await access.write_day("Monday", CHANGED, True, None)

        assert bass3.writes == ["0;3;00:00;03:00;27.0", "1;3;10:00;19:00;26.0", "2;3;22:30;24:00;27.0"]
        assert len(stored) == 3


# Intent: a refused first slot changes nothing and sends nothing more.
# Why: write safety - status 1 (or any answer but 0, such as ebusd's `empty` or `done`) is never an acceptance.
@pytest.mark.parametrize("answer", ["1", "4", "empty", "done", "", "ERR: SYN received"])
async def test_refused_first_slot_changes_nothing(answer: str) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        bass3 = _Bass3(THREE_SLOTS, {1: answer})
        access = _access(tmpdir, bass3)
        await access.read_day("Monday")

        with pytest.raises(Exception, match="nothing was changed"):
            await access.write_day("Monday", CHANGED, True, None)

        assert len(bass3.writes) == 1
        assert bass3.slots == THREE_SLOTS


# Intent: a refusal halfway puts the old day back, from slot 0 in order.
# Why: the first slot already changed the day, so stopping there would leave a mixed program running.
async def test_refusal_halfway_restores_the_old_day() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        bass3 = _Bass3(THREE_SLOTS, {2: "4"})
        access = _access(tmpdir, bass3)
        await access.read_day("Monday")

        with pytest.raises(Exception, match="the old slots were put back"):
            await access.write_day("Monday", [TimeSlot(time(5, 0), time(6, 0), 25.0), *CHANGED[1:]], True, None)

        assert bass3.slots == THREE_SLOTS
        assert bass3.writes[2:] == ["0;3;00:00;03:00;27.0", "1;3;10:00;20:30;27.0", "2;3;22:30;24:00;27.0"]


# Intent: when the old day cannot be put back, the error says what the controller now holds; no further attempts.
# Why: the user must know the real program instead of a generic failure.
async def test_failed_restore_reports_the_stored_day() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        bass3 = _Bass3(THREE_SLOTS, {2: "1", 3: "1"})
        access = _access(tmpdir, bass3)
        await access.read_day("Monday")

        with pytest.raises(Exception, match="could not be put back; it now holds 05:00-06:00"):
            await access.write_day("Monday", [TimeSlot(time(5, 0), time(6, 0), 25.0), *CHANGED[1:]], True, None)

        assert len(bass3.writes) == 3


# Intent: clearing a day, filling an empty day and a day with an unreadable temperature are refused unwritten.
# Why: none of them can be restored with a tested write.
@pytest.mark.parametrize(
    ("held", "slots"),
    [(THREE_SLOTS, []), ([], CHANGED[:1]), (["10:00;20:30;-"], CHANGED[:1])],
)
async def test_day_without_a_way_back_is_refused(held: list[str], slots: list[TimeSlot]) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        bass3 = _Bass3(held)
        access = _access(tmpdir, bass3)
        await access.read_day("Monday")

        with pytest.raises(Exception, match="nothing was changed"):
            await access.write_day("Monday", slots, True, 25.0)

        assert bass3.writes == []


# Intent: circulation stays read-only on the calendar and action path.
# Why: it needs `ffff` as temperature, which nobody tested on this path.
async def test_circulation_stays_read_only() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        bass3 = _Bass3(["06:00;22:00;-"])
        access = _access(tmpdir, bass3, "CcTimer")
        await access.inspect_day("Monday")

        with pytest.raises(Exception, match="can only be read"):
            await access.write_day("Monday", CHANGED[:1], False, None)

        assert bass3.writes == []


# Intent: a new slot without its own temperature gets the default and the write succeeds.
# Why: audit of 1.16.4 - a calendar event has no temperature; the read-back compared None with 27.0 and reported a
#      failure after the day was written.
async def test_new_slot_takes_the_default_temperature() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        bass3 = _Bass3(THREE_SLOTS[:2])
        access = _access(tmpdir, bass3)
        held, _ = await access.read_day("Monday")

        stored = await access.write_day("Monday", [*held, TimeSlot(time(21, 0), time(22, 0), None)], True, 25.0)

        assert len(stored) == 3 and bass3.slots[2] == "21:00;22:00;25.0"
        access.coordinator.async_request_refresh.assert_awaited()


# Intent: cancelling the caller halfway still ends with a complete day.
# Why: audit of 1.16.4 - an automation in restart mode stopped between two slots and left a mixed day.
async def test_cancelled_caller_leaves_no_half_day() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        bass3 = _Bass3(THREE_SLOTS)
        access = _access(tmpdir, bass3)
        await access.read_day("Monday")
        send = bass3.send
        started = asyncio.Event()

        # Give the caller time to be cancelled after the first slot write.
        async def _slow(cmd: str) -> SendResult:
            result = await send(cmd)
            if cmd.startswith("write"):
                started.set()
                await asyncio.sleep(0.01)
            return result

        access.coordinator.ebus.send_command = _slow
        caller = asyncio.ensure_future(access.write_day("Monday", CHANGED, True, None))
        await started.wait()
        caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await caller
        async with access.coordinator.timer_day_lock:
            pass

        assert bass3.slots == ["00:00;03:00;27.0", "10:00;19:00;26.0", "22:30;24:00;27.0"]


# Intent: of two writes to one day at the same time exactly one wins, and the other changes nothing.
# Why: audit of 1.16.4 - the calendar and an action each restored their own old day over the other's slots.
async def test_concurrent_writes_do_not_mix() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        bass3 = _Bass3(THREE_SLOTS)
        first = _access(tmpdir, bass3)
        second = TimerProgramAccess(first.coordinator, "Z1CoolingTimer", "bass")
        await first.read_day("Monday")
        await second.read_day("Monday")

        results = await asyncio.gather(
            first.write_day("Monday", CHANGED, True, None),
            second.write_day("Monday", CHANGED[:1], True, None),
            return_exceptions=True,
        )

        assert sum(isinstance(result, Exception) for result in results) == 1
        assert bass3.slots == ["00:00;03:00;27.0", "10:00;19:00;26.0", "22:30;24:00;27.0"]


# Intent: a day changed on the panel after it was read is not overwritten.
# Why: the request and the restore are both based on the earlier read.
async def test_day_changed_in_the_meantime_is_refused() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        bass3 = _Bass3(THREE_SLOTS)
        access = _access(tmpdir, bass3)
        await access.read_day("Monday")
        bass3.slots = ["08:00;09:00;24.0"]

        with pytest.raises(Exception, match="nothing was changed"):
            await access.write_day("Monday", CHANGED, True, None)

        assert bass3.writes == []


# Intent: an unexpected error between two slots also leads to the restore.
# Why: audit of 1.16.4 - only a refusal did.
async def test_exception_halfway_restores_the_old_day() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        bass3 = _Bass3(THREE_SLOTS)
        access = _access(tmpdir, bass3)
        await access.read_day("Monday")
        send = bass3.send

        # Fail the second write before it reaches the controller.
        async def _failing(cmd: str) -> SendResult:
            if cmd.startswith("write") and len(bass3.writes) == 1 and not failed:
                failed.append(cmd)
                raise RuntimeError("boom")
            return await send(cmd)

        failed: list[str] = []
        access.coordinator.ebus.send_command = _failing
        with pytest.raises(Exception, match="the old slots were put back"):
            await access.write_day("Monday", [TimeSlot(time(5, 0), time(6, 0), 25.0), *CHANGED[1:]], True, None)

        assert bass3.slots == THREE_SLOTS


# Intent: a slot that became hidden after the first read stops the write.
# Why: the re-read before the write compares visible slots only; a rewrite would drop a slot that cannot be read.
async def test_hidden_slot_at_the_second_read_is_refused() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        bass3 = _Bass3(THREE_SLOTS[:1])
        access = _access(tmpdir, bass3)
        await access.read_day("Monday")
        send = bass3.send

        # Count one slot more than can be read.
        async def _hidden(cmd: str) -> SendResult:
            return SendResult(data="2;1;1;1;1;1;1") if cmd.endswith("_Timeslots") else await send(cmd)

        access.coordinator.ebus.send_command = _hidden
        with pytest.raises(Exception, match="only 1 can be read"):
            await access.write_day("Monday", CHANGED[:1], True, None)

        assert bass3.writes == []


# Intent: a first slot that was stored although its answer got lost is put back, and not reported as unchanged.
# Why: review of 1.16.4 - a timeout after ebusd sent the telegram is no proof that nothing changed.
async def test_lost_answer_of_the_first_slot_is_checked() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        bass3 = _Bass3(THREE_SLOTS)
        access = _access(tmpdir, bass3)
        await access.read_day("Monday")
        send = bass3.send

        # Store the first write but lose its answer.
        async def _lossy(cmd: str) -> SendResult:
            result = await send(cmd)
            if cmd.startswith("write") and len(bass3.writes) == 1:
                return SendResult(data="", error="timeout")
            return result

        access.coordinator.ebus.send_command = _lossy
        with pytest.raises(Exception, match="the old slots were put back"):
            await access.write_day("Monday", [TimeSlot(time(5, 0), time(6, 0), 25.0), *CHANGED[1:]], True, None)

        assert bass3.slots == THREE_SLOTS


# Intent: a lost answer followed by unreadable reads tries the restore and never claims that nothing changed.
# Why: the read-back raised "nothing was changed" although the first slot may have been stored.
async def test_unreadable_day_after_a_lost_answer_is_reported_honestly() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        bass3 = _Bass3(THREE_SLOTS)
        access = _access(tmpdir, bass3)
        await access.read_day("Monday")
        send = bass3.send

        # Lose every answer from the first write on.
        async def _dead(cmd: str) -> SendResult:
            result = await send(cmd)
            return SendResult(data="ERR: SYN received") if bass3.writes else result

        access.coordinator.ebus.send_command = _dead
        with pytest.raises(Exception, match="check it there"):
            await access.write_day("Monday", CHANGED, True, None)

        assert len(bass3.writes) == 2


# Intent: a day that was written but cannot be read back is reported as written.
# Why: audit of 1.16.4 - the read error claims that nothing was changed.
async def test_written_day_that_cannot_be_read_back() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        bass3 = _Bass3(THREE_SLOTS)
        access = _access(tmpdir, bass3)
        await access.read_day("Monday")
        send = bass3.send

        # Fail every read after the last write.
        async def _dead(cmd: str) -> SendResult:
            result = await send(cmd)
            return SendResult(data="ERR: SYN received") if len(bass3.writes) == 3 and "read" in cmd else result

        access.coordinator.ebus.send_command = _dead
        with pytest.raises(Exception, match="were written, but could not be read back"):
            await access.write_day("Monday", CHANGED, True, None)

        assert len(bass3.writes) == 3


# Build the calendar of one BASS3 program on the same coordinator and socket double.
def _calendar(tmpdir: str, bass3: _Bass3, prefix: str = "Z1CoolingTimer"):
    access = _access(tmpdir, bass3, prefix)
    calendar = sys.modules["vaillant_ebus.calendar"].EbusdCalendar(
        access.coordinator, tc._entry(), "Cooling Program", prefix, "bass", "bass"
    )
    calendar.coordinator = access.coordinator
    return calendar


# Intent: the heating, cooling and hot water calendars of a BASS3 offer editing; circulation does not.
# Why: issue #235 - 1.16.4 announced editing from the calendars, but only the hot water calendar offered it.
@pytest.mark.parametrize(
    ("prefix", "editable"), [("Z1Timer", True), ("Z1CoolingTimer", True), ("HwcTimer", True), ("CcTimer", False)]
)
def test_bass3_calendars_offer_editing(prefix: str, editable: bool) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        calendar = _calendar(tmpdir, _Bass3(THREE_SLOTS), prefix)

        assert bool(getattr(calendar, "_attr_supported_features", 0)) is editable


# Intent: moving a slot in the cooling calendar writes the whole day in order and keeps its temperature.
# Why: issue #235 - the controller applies a day only as a whole, from slot 0.
async def test_bass3_calendar_edit_writes_the_whole_day() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        bass3 = _Bass3(THREE_SLOTS)
        calendar = _calendar(tmpdir, bass3)

        await calendar.async_update_event(
            "Monday:1", {"dtstart": datetime(2026, 11, 2, 10, 0), "dtend": datetime(2026, 11, 2, 20, 0)}
        )

        assert bass3.slots == ["00:00;03:00;27.0", "10:00;20:00;27.0", "22:30;24:00;27.0"]
        assert [write[0] for write in bass3.writes] == ["0", "1", "2"]


# Intent: a move that would empty a day, or fill an empty one, writes nothing.
# Why: the slot would be gone from its old day when the new day refuses it (Write Safety Guards).
async def test_bass3_calendar_refuses_a_move_that_could_lose_the_slot() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        bass3 = _Bass3(["10:00;20:30;27.0"])
        calendar = _calendar(tmpdir, bass3)
        tuesday = {"dtstart": datetime(2026, 11, 3, 10, 0), "dtend": datetime(2026, 11, 3, 20, 0)}
        filled = [TimeSlot(time(6, 0), time(7, 0), 27.0)]

        for target in (filled, []):
            calendar._read_day = AsyncMock(
                side_effect=lambda day, target=target: (
                    ([TimeSlot(time(10, 0), time(20, 30), 27.0)], True) if day == "Monday" else (target, True)
                )
            )
            with pytest.raises(sys.modules["homeassistant.exceptions"].HomeAssistantError, match="nothing was changed"):
                await calendar.async_update_event("Monday:0", tuesday)
        with pytest.raises(sys.modules["homeassistant.exceptions"].HomeAssistantError, match="nothing was changed"):
            await calendar.async_create_event(**tuesday)

        assert bass3.writes == []


# Intent: a new slot in the heating program never takes the hot water temperature.
# Why: the hot water setpoint (50 degC) was the default for every program; only its own program may use it.
def test_only_the_hot_water_program_uses_the_hot_water_setpoint() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        for prefix, expected in (("HwcTimer", 48.0), ("Z1Timer", None)):
            calendar = _calendar(tmpdir, _Bass3(THREE_SLOTS), prefix)
            calendar._value = lambda name: "48.0" if name == "HwcTempDesired" else None

            assert calendar._default_temperature([TimeSlot(time(6, 0), time(7, 0), None)]) == expected


FIVE_SLOTS = ["00:00;01:00;20.0", "02:00;03:00;20.0", "04:00;05:00;20.0", "06:00;07:00;20.0", "08:00;09:00;20.0"]


# Intent: a day with five slots is read whole, and a change to it, or to four slots, writes nothing.
# Why: issue #307 - the BASS3 holds twelve slots, but only days of at most three have a tested write.
async def test_more_than_three_slots_are_read_but_not_written() -> None:
    error = sys.modules["homeassistant.exceptions"].HomeAssistantError
    with tempfile.TemporaryDirectory() as tmpdir:
        for held, requested in ((FIVE_SLOTS, CHANGED), (THREE_SLOTS, [*CHANGED, TimeSlot(time(20, 40), time(21, 0))])):
            bass3 = _Bass3(held)
            access = _access(tmpdir, bass3)

            slots, with_temperature = await access.read_day("Monday")
            with pytest.raises(error, match="at most 3 time slots.*nothing was changed"):
                await access.write_day("Monday", requested, with_temperature, 20.0)

            assert len(slots) == len(held)
            assert bass3.writes == []


# Intent: a fourth slot added from the calendar on two days writes neither of them.
# Why: the refusal of one day must come before the first write of another.
async def test_calendar_refuses_a_fourth_slot_before_any_write() -> None:
    error = sys.modules["homeassistant.exceptions"].HomeAssistantError
    with tempfile.TemporaryDirectory() as tmpdir:
        bass3 = _Bass3(THREE_SLOTS)
        calendar = _calendar(tmpdir, bass3)
        two = [TimeSlot(time(1, 0), time(2, 0), 27.0)]
        three = [*two, TimeSlot(time(3, 0), time(4, 0), 27.0), TimeSlot(time(5, 0), time(6, 0), 27.0)]
        calendar._read_day = AsyncMock(side_effect=lambda day: (two if day == "Monday" else three, True))
        calendar._write_day = AsyncMock()

        with pytest.raises(error, match="at most 3 time slots"):
            await calendar.async_create_event(
                dtstart=datetime(2026, 11, 2, 20, 0),
                dtend=datetime(2026, 11, 2, 21, 0),
                rrule="FREQ=WEEKLY;BYDAY=MO,TU",
            )

        calendar._write_day.assert_not_awaited()


# Intent: the captured `a3` answers give the slot counts the programs are defined with.
# Why: the twelve-slot read set rests on these replies (issue #307).
def test_slot_limits_match_the_captured_replies() -> None:
    capture = yaml.safe_load((FIXTURES_DIR / "community/bass3_sw0708_issue307_b555_limits.yaml").read_text())
    graph = tc.DISCOVERY.DiscoveryService.build_device_graph(
        load_find_lines("community/geniaset_bass3_discovery.yaml", after=True)
    )

    for reply in capture["replies"]:
        answered = bytes.fromhex(reply["response"])[2]
        assert answered == reply["slots"] == tc.RUNTIME_DEFINITIONS.b555_slot_limit(graph, "bass", reply["program"])
    for program, slots in capture["reported_slots"].items():
        assert tc.RUNTIME_DEFINITIONS.b555_slot_limit(graph, "bass", program) == slots


# Intent: moving a slot onto a day with three or five slots writes nothing, and the slot stays where it was.
# Why: the old day was rewritten first, so the refusal of the new day lost the slot.
@pytest.mark.parametrize("target_slots", [3, 5])
async def test_calendar_move_onto_a_full_day_writes_nothing(target_slots: int) -> None:
    error = sys.modules["homeassistant.exceptions"].HomeAssistantError
    with tempfile.TemporaryDirectory() as tmpdir:
        calendar = _calendar(tmpdir, _Bass3(THREE_SLOTS))
        monday = [TimeSlot(time(1, 0), time(2, 0), 27.0), TimeSlot(time(3, 0), time(4, 0), 27.0)]
        tuesday = [TimeSlot(time(hour, 0), time(hour, 30), 27.0) for hour in range(5, 5 + target_slots)]
        calendar._read_day = AsyncMock(side_effect=lambda day: (list(monday if day == "Monday" else tuesday), True))
        calendar._write_day = AsyncMock()

        with pytest.raises(error, match="at most 3 time slots"):
            await calendar.async_update_event(
                "Monday:0", {"dtstart": datetime(2026, 11, 3, 20, 0), "dtend": datetime(2026, 11, 3, 21, 0)}
            )

        calendar._write_day.assert_not_awaited()

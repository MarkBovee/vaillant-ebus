"""BASV0 SW0217/HW8803 (sensoCOMFORT VRC 720f): weekly time programs over B555, read and written.

The fixtures are the bus of contributor howlettonline, 2026-12-21: an `f -a` capture and read-only `a3`/`a4`/`a5` B555
reads. ebusd loads `15.basv.csv` there, whose B524 day messages answer `ERR: invalid position in decode`, so the
integration defines the B555 reads itself, up to 12 slots a day for heating and cooling, and the whole-day writes of
heating, cooling and hot water. The write rules (status 4 for a lone later slot, a count that cuts the day) are what the
contributor measured live; the tests run against a simulation of them, not against a real controller.
"""

from __future__ import annotations

import re
import sys
import tempfile
from dataclasses import replace
from datetime import date, datetime, time
from unittest.mock import AsyncMock, MagicMock

import pytest

from tests import test_coordinator as tc
from tests.fake_ebusd import load_discovery_dump, load_find_lines

mock_homeassistant = sys.modules["homeassistant"]

from vaillant_ebus.backend import reread_plan  # noqa: E402
from vaillant_ebus.backend.ebus_service import EbusService  # noqa: E402
from vaillant_ebus.backend.models import SendResult  # noqa: E402
from vaillant_ebus.backend.timer_program import WEEKDAYS, TimerProgramError, TimeSlot, validate_day  # noqa: E402
from vaillant_ebus.coordinator import VaillantCoordinator  # noqa: E402
from vaillant_ebus.timer_access import DayRead, TimerProgramAccess  # noqa: E402

HomeAssistantError = sys.modules["homeassistant.exceptions"].HomeAssistantError
FIXTURE = "community/basv0_sw0217_vrc720f_2026-12-21_discovery.yaml"
READS = load_discovery_dump("community/basv0_sw0217_b555_timer_reads.yaml")["reads"]
PROGRAMS = ("Z1Timer", "Z1CoolingTimer", "HwcTimer", "CcTimer")
SLOT_LIMITS = {"Z1Timer": 12, "Z1CoolingTimer": 12, "HwcTimer": 3, "CcTimer": 3}


# Intent: build the device graph of the contributor's bus, or of the given find lines.
# Why: every test starts from the same capture, only the field it is about changes.
def _graph(lines: list[str] | None = None) -> object:
    return tc.DISCOVERY.DiscoveryService.build_device_graph(lines or load_find_lines(FIXTURE))


# Intent: decode one captured B555 slot answer the way the runtime definition does: the status byte is ignored, the
#         times are HTM, the temperature is a little-endian number in tenths of a degree and `ffff` is none.
# Why: the tests compare what the integration reads with what the capture says the controller holds.
def _decode_slot(raw: str) -> str:
    _, from_hour, from_minute, to_hour, to_minute, low, high = (int(part, 16) for part in raw.split())
    temperature = (high << 8) | low
    shown = "-" if temperature == 0xFFFF else f"{temperature / 10:.1f}"
    return f"{from_hour:02d}:{from_minute:02d};{to_hour:02d}:{to_minute:02d};{shown}"


# Intent: decode the captured slot count answer (status, seven counts, one trailing byte) like `_Timeslots` does.
# Why: the simulated controller and the plausibility checks need the number of slots in use per weekday.
def _decode_counts(raw: str) -> str:
    return ";".join(str(int(part, 16)) for part in raw.split()[1:8])


# Intent: the slots of one program and weekday as the capture holds them, in use only, decoded.
# Why: this is the starting state of the simulated controller and the expected value of the read tests.
def _captured_day(prefix: str, day_index: int) -> list[str]:
    count = int(_decode_counts(READS[f"{prefix}.counts"]).split(";")[day_index])
    return [_decode_slot(READS[f"{prefix}.{day_index}.{slot}"]) for slot in range(count)]


class _Basv0:
    """The BASV0 as measured: slots answer from the capture, a day is written slot by slot.

    The controller counts the slots of a day, a slot is only accepted after the one before it (else status 4), and a
    lower count drops the slots behind it (measured live, 2026-12-21). `refuse` maps a write number to its status.
    """

    # Intent: start a controller that holds the captured programs and refuses the writes listed in `refuse`.
    # Why: a refusal halfway through a day is the case that needs a restore.
    def __init__(self, refuse: dict[int, str] | None = None) -> None:
        self.commands: list[str] = []
        self.refuse = refuse or {}
        self.days: dict[tuple[str, int], list[str]] = {}
        self.last_slot: dict[tuple[str, int], int] = {}

    # Intent: the slots in use of one program and weekday, from the capture until a write changes them.
    # Why: reads and writes must see the same state, loaded once per day.
    def _day(self, prefix: str, day: int) -> list[str]:
        if (prefix, day) not in self.days:
            self.days[prefix, day] = _captured_day(prefix, day)
        return self.days[prefix, day]

    # Intent: answer one ebusd TCP command: a slot or count read from the held state, a write by `_write`.
    # Why: the access and the coordinator only talk to ebusd through this call.
    async def send(self, cmd: str) -> SendResult:
        self.commands.append(cmd)
        if match := re.fullmatch(r"write -c basv (\w+?)_(\w+?)B555 (.*)", cmd):
            return SendResult(data=self._write(match[1], WEEKDAYS.index(match[2]), match[3]))
        if match := re.search(r" (Z1Timer|Z1CoolingTimer|HwcTimer|CcTimer)_(\w+?)(\d+)$", cmd):
            prefix, day, slot = match[1], match[2], int(match[3])
            if day in WEEKDAYS and f"{prefix}.{WEEKDAYS.index(day)}.{slot}" in READS:
                held = self._day(prefix, WEEKDAYS.index(day))
                return SendResult(data=held[slot] if slot < len(held) else "00:00;00:00;-")
            return SendResult(data="ERR: element not found")
        if match := re.search(r" (Z1Timer|Z1CoolingTimer|HwcTimer|CcTimer)_Timeslots$", cmd):
            counts = [str(len(self._day(match[1], day))) for day in range(7)]
            return SendResult(data=";".join(counts))
        return SendResult(data="ERR: element not found")

    # Intent: apply one slot write the way the controller does and return its status byte: 4 for a slot that does not
    #         follow the one before it, the count cuts the day, and `refuse` can force any status.
    # Why: these are the rules measured live on 2026-12-21; the write path is only as good as this simulation.
    def _write(self, prefix: str, day: int, value: str) -> str:
        if (status := self.refuse.get(len([w for w in self.commands if w.startswith("write")]))) is not None:
            return status
        index, count, rest = value.split(";", 2)
        key = (prefix, day)
        if int(index) and self.last_slot.get(key) != int(index) - 1:
            return "4"
        self.last_slot[key] = int(index)
        held = self._day(prefix, day)
        self.days[key] = (held + ["00:00;00:00;-"] * 12)[: int(count)]
        self.days[key][int(index)] = rest
        return "0"

    # Intent: the write commands sent so far.
    # Why: tests assert what reached the bus, and that nothing did when a write must be refused.
    @property
    def writes(self) -> list[str]:
        return [cmd for cmd in self.commands if cmd.startswith("write")]


# Intent: build the time program access for one program on a real coordinator and transport, with only the socket
#         replaced by the simulated controller.
# Why: the guards under test live in the access and the coordinator, so they must be the real ones.
def _access(tmpdir: str, bus: _Basv0, prefix: str) -> tuple[TimerProgramAccess, VaillantCoordinator]:
    coordinator = VaillantCoordinator(tc._hass(tmpdir), tc._entry())
    coordinator.ebus = EbusService(host="127.0.0.1", port=1)
    coordinator.ebus.send_command = bus.send
    coordinator.ebus._writer = coordinator.ebus._reader = AsyncMock()
    coordinator._graph = _graph()
    coordinator._ebusd_connected = True
    coordinator.async_request_refresh = AsyncMock()
    return TimerProgramAccess(coordinator, prefix, "basv"), coordinator


# Intent: the contributor's bus builds a BASV0 heating controller with the heat pump and hydraulic station beside it.
# Why: the profile only applies when the scan identity and the circuit role agree.
def test_basv0_graph_has_the_controller_and_its_scan_identity() -> None:
    graph = _graph()
    node = graph.nodes["basv"]

    assert node.device_type == tc.DISCOVERY.DeviceType.HEATING_CONTROLLER
    assert (node.scan_type, node.scan_sw, node.scan_hw) == ("BASV0", "0217", "8803")
    assert graph.nodes["hmu"].device_type == tc.DISCOVERY.DeviceType.HEAT_PUMP
    known = {key for key in (*graph.raw_registers, *graph.placeholder_registers)}
    assert "basv.Z1Timer_Monday" in known
    assert not any(key.startswith("basv.Z1Timer_Monday0") for key in known)


# Intent: the runtime definitions read every slot of every program the controller holds, and write only the days of
#         the programs with a tested write (not circulation).
# Why: the `a3` limits are 12 slots for heating and cooling and 3 for hot water and circulation; a 13th or 4th slot
#      message would read an out-of-range slot.
def test_basv0_defines_slot_and_count_reads_up_to_the_controller_limits() -> None:
    definitions = tc.RUNTIME_DEFINITIONS.b555_timer_definitions(_graph())
    names = {d.split(",", 3)[2] for d in definitions}

    reads = [d for d in definitions if d.startswith("r,basv,")]
    writes = [d for d in definitions if d.startswith("w,basv,")]
    assert len(reads) == 7 * (12 + 12 + 3 + 3) + 4
    assert len(writes) == 3 * 7 and len(definitions) == len(reads) + len(writes)
    assert not any("CcTimer" in d for d in writes)
    # The write message used live on 2026-12-21: heating, Wednesday.
    assert (
        "w,basv,Z1Timer_WednesdayB555,,,15,B555,a6000002,slot,,UCH,,,,count,,UCH,,,,from,,HTM,,,,to,,HTM,,,,"
        "temp,,UIN,10,,,status,s,UCH,,,"
    ) in writes
    assert "Z1Timer_Sunday11" in names and "Z1CoolingTimer_Monday11" in names
    assert "Z1Timer_Monday12" not in names
    assert "HwcTimer_Monday2" in names and "HwcTimer_Monday3" not in names
    assert "CcTimer_Monday2" in names and "CcTimer_Monday3" not in names
    assert (
        "r,basv,Z1Timer_Sunday11,Z1Timer_Sunday11,31,15,B555,a50000060b,ign,,IGN:1,,,,from,,HTM,,,,to,,HTM,,,,"
        "temp,,UIN,10,°C," in definitions
    )
    assert any(d.startswith("r,basv,Z1Timer_Timeslots,Z1Timer_Timeslots,31,15,B555,a40000,") for d in definitions)


# Intent: every captured B555 answer decodes to a plausible day with the layout the definitions use.
# Why: the fixture is the correctness gate for this hardware (AGENTS.md): the status byte, HTM times and tenths of a
#      degree must give sorted, non-overlapping slots inside the limits and the counts must match the slots in use.
@pytest.mark.parametrize("prefix", PROGRAMS)
def test_captured_programs_decode_to_plausible_days(prefix: str) -> None:
    counts = _decode_counts(READS[f"{prefix}.counts"]).split(";")

    for day_index in range(7):
        in_use = _captured_day(prefix, day_index)
        assert len(in_use) == int(counts[day_index]) <= SLOT_LIMITS[prefix]
        starts = [tuple(int(x) for x in slot.split(";")[0].split(":")) for slot in in_use]
        ends = [tuple(int(x) for x in slot.split(";")[1].split(":")) for slot in in_use]
        assert all(start < end for start, end in zip(starts, ends))
        assert all(end <= start for end, start in zip(ends, starts[1:]))
        # Slots past the count answer as valid empty slots (status 02), never as another slot.
        for slot in range(int(counts[day_index]), SLOT_LIMITS[prefix]):
            assert READS[f"{prefix}.{day_index}.{slot}"].startswith("02 ")
    assert _decode_slot(READS["Z1Timer.0.0"]) == "00:00;04:00;19.0"
    assert _decode_slot(READS["HwcTimer.0.0"]).endswith(";55.0")
    assert _decode_slot(READS["CcTimer.0.0"]).endswith(";-")


# Intent: the first time program read shows all 8 heating slots of a day, which the old cap of three hid.
# Why: the contributor uses 8 heating slots on every weekday; showing three would be wrong data, not missing data.
async def test_heating_day_reads_all_eight_slots() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        access, _ = _access(tmpdir, _Basv0(), "Z1Timer")

        read = await access.inspect_day("Monday")

        assert access.slot_limit == 12
        assert read.limit == 12 and read.counted == 8 and read.complete
        assert read.with_temperature is True
        assert [slot.start for slot in read.slots][:2] == [time(0, 0), time(4, 0)]
        assert len(read.slots) == 8
        # `validate_day` is the write-side cap of three, so a day of eight is only ever read here.
        with pytest.raises(TimerProgramError, match="at most"):
            validate_day(read.slots)


# Intent: hot water and circulation have one slot a day and keep the limit of three the controller reports.
# Why: the limit comes from the program, not from the controller family.
@pytest.mark.parametrize(("prefix", "limit"), [("HwcTimer", 3), ("CcTimer", 3), ("Z1CoolingTimer", 12)])
async def test_other_programs_keep_their_own_limit(prefix: str, limit: int) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        access, _ = _access(tmpdir, _Basv0(), prefix)

        read = await access.inspect_day("Sunday")

        assert access.slot_limit == limit
        assert read.complete and len(read.slots) == 1


# Intent: circulation stays read-only, also through ebusd's own B524 day message, and nothing is sent to the bus.
# Why: AGENTS.md write safety - its write needs `ffff` as temperature, which nobody tested, and the B524 day write
#      answers an invalid position on this controller.
async def test_circulation_refuses_writes_and_sends_nothing() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        bus = _Basv0()
        access, coordinator = _access(tmpdir, bus, "CcTimer")
        assert coordinator.timer_program_read_only("basv", "CcTimer") is True
        await access.inspect_day("Monday")

        with pytest.raises(HomeAssistantError, match="can only be read"):
            await access.write_day("Monday", [], False, None)
        refused = await coordinator.async_write_register(
            "basv", "CcTimer_Monday", "0;1;06:00;22:00", require_discovered=False
        )

        assert refused is False
        assert bus.writes == []


# Intent: ebusd's own B524 day message stays refused for the programs that are writable, so it never reaches the bus.
# Why: on this controller that write answers an invalid position (or empty, which reads as accepted).
@pytest.mark.parametrize("prefix", ["Z1Timer", "Z1CoolingTimer", "HwcTimer"])
async def test_the_b524_day_message_is_still_refused(prefix: str) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        bus = _Basv0()
        _, coordinator = _access(tmpdir, bus, prefix)
        assert coordinator.timer_program_read_only("basv", prefix) is False
        assert coordinator.timer_program_uses_day_writes("basv", prefix) is True

        refused = await coordinator.async_write_register(
            "basv", f"{prefix}_Monday", "0;1;00:00;24:00;20.0", require_discovered=False
        )

        assert refused is False
        assert bus.writes == []


WEDNESDAY = 2
# The eight heating slots of a weekday as the contributor holds them, decoded.
HEATING_DAY = _captured_day("Z1Timer", WEDNESDAY)


# Intent: the heating day of eight slots is rewritten whole, slot 0 first, with count 8, and only the changed slot
#         differs: the exact sequence sent live on 2026-12-21.
# Why: the controller refuses a lone later slot (status 4) and the old cap of three made this day unwritable.
async def test_heating_day_of_eight_slots_is_written_whole_in_order() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        bus = _Basv0()
        access, _ = _access(tmpdir, bus, "Z1Timer")
        held, with_temperature = await access.read_day("Wednesday")
        changed = [replace(slot, start=time(10, 10)) if slot.start == time(10, 0) else slot for slot in held]

        stored = await access.write_day("Wednesday", changed, with_temperature, None, compare_temperature=True)

        assert bus.writes == [
            "write -c basv Z1Timer_WednesdayB555 0;8;00:00;04:00;19.0",
            "write -c basv Z1Timer_WednesdayB555 1;8;04:00;05:00;19.5",
            "write -c basv Z1Timer_WednesdayB555 2;8;05:00;07:00;20.0",
            "write -c basv Z1Timer_WednesdayB555 3;8;10:10;13:00;19.0",
            "write -c basv Z1Timer_WednesdayB555 4;8;13:00;14:00;19.5",
            "write -c basv Z1Timer_WednesdayB555 5;8;14:00;16:00;20.0",
            "write -c basv Z1Timer_WednesdayB555 6;8;19:00;22:00;19.0",
            "write -c basv Z1Timer_WednesdayB555 7;8;22:00;24:00;20.0",
        ]
        assert len(stored) == 8 and stored[3].start == time(10, 10)
        assert bus.days["Z1Timer", WEDNESDAY][3] == "10:10;13:00;19.0"


# Intent: a no-op rewrite of the day sends the same slots and leaves the controller as it was.
# Why: the first live write was exactly this; it must stay possible and harmless.
async def test_a_no_op_rewrite_changes_nothing() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        bus = _Basv0()
        access, _ = _access(tmpdir, bus, "Z1CoolingTimer")
        held, with_temperature = await access.read_day("Monday")

        await access.write_day("Monday", held, with_temperature, None, compare_temperature=True)

        assert bus.writes == ["write -c basv Z1CoolingTimer_MondayB555 0;1;08:00;24:00;20.0"]
        assert bus.days["Z1CoolingTimer", 0] == ["08:00;24:00;20.0"]


# Intent: a slot refused halfway puts the old eight slots back, from slot 0, and the error says so.
# Why: the first slot already changed the day; the restore must build eight slots, which the old cap of three refused.
async def test_a_refusal_halfway_restores_the_eight_slot_day() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        bus = _Basv0(refuse={5: "1"})
        access, _ = _access(tmpdir, bus, "Z1Timer")
        held, with_temperature = await access.read_day("Wednesday")
        changed = [replace(slot, start=time(10, 10)) if slot.start == time(10, 0) else slot for slot in held]

        with pytest.raises(HomeAssistantError, match="the old slots were put back"):
            await access.write_day("Wednesday", changed, with_temperature, None, compare_temperature=True)

        assert bus.days["Z1Timer", WEDNESDAY] == HEATING_DAY
        assert len(bus.writes) == 5 + 8


# Intent: a day over the program's limit is refused with nothing written: 13 heating slots, 4 hot water slots.
# Why: the limits come from the controller's `a3` answer; more would be refused or dropped by the controller.
@pytest.mark.parametrize(("prefix", "limit"), [("Z1Timer", 12), ("Z1CoolingTimer", 12), ("HwcTimer", 3)])
async def test_a_day_over_the_limit_is_refused_unwritten(prefix: str, limit: int) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        bus = _Basv0()
        access, _ = _access(tmpdir, bus, prefix)
        held, with_temperature = await access.read_day("Wednesday")
        extra = [TimeSlot(time(h, 0), time(h, 10), 19.0) for h in range(1, 24, 2)]
        too_many = [*held[:1], *extra][: limit + 1]
        assert len(too_many) == limit + 1

        with pytest.raises(HomeAssistantError, match=f"can only read {limit} time slot"):
            await access.write_day("Wednesday", too_many, with_temperature, 19.0)

        assert bus.writes == []


# Intent: exactly the limit is written: twelve heating slots with count 12.
# Why: pins the boundary the controller's `a3` answer gave (12 slots, 10-minute step).
async def test_twelve_heating_slots_are_written() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        bus = _Basv0()
        access, _ = _access(tmpdir, bus, "Z1Timer")
        await access.read_day("Wednesday")
        twelve = [TimeSlot(time(2 * i, 0), time(2 * i + 1, 0), 19.0) for i in range(12)]

        stored = await access.write_day("Wednesday", twelve, True, None, compare_temperature=True)

        assert len(stored) == 12 and bus.writes[0].endswith(" 0;12;00:00;01:00;19.0")
        assert bus.writes[-1].endswith(" 11;12;22:00;23:00;19.0")


# Intent: emptying a day or filling an empty one stays refused unwritten.
# Why: no clear write has been tested on this controller, and an emptied day cannot be restored.
async def test_clearing_a_day_is_refused_unwritten() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        bus = _Basv0()
        access, _ = _access(tmpdir, bus, "Z1CoolingTimer")
        await access.read_day("Monday")

        with pytest.raises(HomeAssistantError, match="nothing was changed"):
            await access.write_day("Monday", [], True, 20.0)

        assert bus.writes == []


# Intent: the time program action writes the heating day through the same guarded path, with eight slots.
# Why: `write_time_program` validated at most three slots before the per-program limit.
async def test_write_time_program_accepts_eight_heating_slots() -> None:
    from vaillant_ebus import time_program_service as service

    with tempfile.TemporaryDirectory() as tmpdir:
        bus = _Basv0()
        _, coordinator = _access(tmpdir, bus, "Z1Timer")
        slots = [
            {
                "start": s.start.strftime("%H:%M"),
                "end": "24:00" if s.end == time.max else s.end.strftime("%H:%M"),
                "temperature": s.temperature,
            }
            for s in (parse for parse in _heating_slots())
        ]

        result = await service.async_write_time_program(coordinator, "Z1Timer", ["wednesday"], slots)

        assert len(result["days"]["wednesday"]) == 8
        assert len(bus.writes) == 8


# Intent: the time program action refuses more slots than the program holds before anything is read or written.
# Why: `write_time_program` validated a request against a fixed three; now against the program's own limit.
@pytest.mark.parametrize(("prefix", "limit"), [("Z1Timer", 12), ("HwcTimer", 3)])
async def test_write_time_program_refuses_more_than_the_limit(prefix: str, limit: int) -> None:
    from vaillant_ebus import time_program_service as service

    with tempfile.TemporaryDirectory() as tmpdir:
        bus = _Basv0()
        _, coordinator = _access(tmpdir, bus, prefix)
        slots = [{"start": f"{i:02d}:00", "end": f"{i:02d}:10", "temperature": 19} for i in range(limit + 1)]

        with pytest.raises(HomeAssistantError, match=f"at most {limit}"):
            await service.async_write_time_program(coordinator, prefix, ["wednesday"], slots)

        assert bus.writes == []


# Intent: the eight heating slots of the captured Wednesday as TimeSlot objects.
# Why: the service test sends the same day the controller holds.
def _heating_slots() -> list[TimeSlot]:
    from vaillant_ebus.backend.timer_program import parse_slot

    return [slot for value in HEATING_DAY if (slot := parse_slot(value)) is not None]


# Intent: the heating, cooling and hot water calendars offer editing and circulation does not.
# Why: the calendar follows the coordinator's read-only answer; a refused write must not be offered.
@pytest.mark.parametrize(
    ("prefix", "editable"), [("Z1Timer", True), ("Z1CoolingTimer", True), ("HwcTimer", True), ("CcTimer", False)]
)
async def test_calendar_editing_follows_the_programs(prefix: str, editable: bool) -> None:
    from tests.test_calendar import EbusdCalendar, _entry

    with tempfile.TemporaryDirectory() as tmpdir:
        _, coordinator = _access(tmpdir, _Basv0(), prefix)
        coordinator.data = {"ebusd": {}}
        coordinator.registers = {}
        coordinator.get_device_info = MagicMock(return_value={"identifiers": {("vaillant_ebus", "basv")}})

        calendar = EbusdCalendar(coordinator, _entry(), prefix, prefix, "basv", "basv")

        assert bool(getattr(calendar, "_attr_supported_features", 0)) is editable


# Intent: the gate needs the exact scan identity and ebusd's B524 day message; another firmware gets nothing.
# Why: the profile is evidence for SW0217/HW8803 only, and an absent register must never create a definition.
@pytest.mark.parametrize(
    ("case", "edit"),
    [
        ("other firmware", lambda line: line.replace("BASV0;0217;8803", "BASV0;0218;8803")),
        ("other hardware", lambda line: line.replace("BASV0;0217;8803", "BASV0;0217;8804")),
        ("other controller", lambda line: line.replace("BASV0;0217;8803", "BASV2;0217;8803")),
        ("no B524 day message", lambda line: "" if line.startswith("basv Z1Timer_Monday ") else line),
    ],
)
def test_basv0_gate_is_exact(case: str, edit: object) -> None:
    lines = [edited for line in load_find_lines(FIXTURE) if (edited := edit(line))]

    graph = _graph(lines)

    assert tc.RUNTIME_DEFINITIONS.b555_timer_definitions(graph) == [], case
    assert tc.RUNTIME_DEFINITIONS.read_only_timer_programs(graph) == frozenset(), case


# Intent: the definitions and the read-only set stay the same once ebusd lists the messages the integration defined.
# Why: AGENTS.md - a gate must survive our own definitions in `find`.
def test_basv0_definitions_survive_rediscovery() -> None:
    lines = load_find_lines(FIXTURE)
    first = tc.RUNTIME_DEFINITIONS.b555_timer_definitions(_graph(lines))
    listed = [f"{p[1]} {p[2]} = no data stored" for d in first if (p := d.split(",", 3))]

    graph = _graph(lines + listed)

    assert tc.RUNTIME_DEFINITIONS.b555_timer_definitions(graph) == first
    assert tc.RUNTIME_DEFINITIONS.read_only_timer_programs(graph) == frozenset({("basv", "cctimer")})


# Intent: the new profile leaves the BASS3 programs as they were; only BASS3 cooling and hot water have one setpoint.
# Why: BASV0 shares the B555 builders with the BASS3, whose writes were tested (issues #235, #307).
def test_bass3_programs_beside_basv0() -> None:
    graph = tc.DISCOVERY.DiscoveryService.build_device_graph(
        load_find_lines("community/geniaset_bass3_discovery.yaml", after=True)
    )
    definitions = tc.RUNTIME_DEFINITIONS.b555_timer_definitions(graph)

    assert len([d for d in definitions if d.startswith("r,")]) == 2 * 7 * 12 + 2 * 7 * 3 + 4
    assert len([d for d in definitions if d.startswith("w,")]) == 3 * 7
    assert tc.RUNTIME_DEFINITIONS.b555_slot_limit(graph, "bass", "Z1Timer") == 12
    assert tc.RUNTIME_DEFINITIONS.b555_one_setpoint(graph, "bass", "Z1CoolingTimer")
    assert tc.RUNTIME_DEFINITIONS.b555_one_setpoint(graph, "bass", "HwcTimer")
    assert not tc.RUNTIME_DEFINITIONS.b555_one_setpoint(graph, "bass", "Z1Timer")
    assert not tc.RUNTIME_DEFINITIONS.b555_one_setpoint(_graph(), "basv", "HwcTimer")
    assert not tc.RUNTIME_DEFINITIONS.b555_one_setpoint(_graph(), "basv", "Z1CoolingTimer")
    assert tc.RUNTIME_DEFINITIONS.read_only_timer_programs(graph) == frozenset({("bass", "cctimer")})
    assert tc.RUNTIME_DEFINITIONS.b555_slot_limit(_graph(), "basv", "Z1Timer") == 12
    assert tc.RUNTIME_DEFINITIONS.b555_slot_limit(_graph(), "hmu", "Z1Timer") is None
    assert tc.RUNTIME_DEFINITIONS.b555_slot_limit(_graph(), "basv", "SilentTimer") is None


# Intent: the heating calendar shows every slot the controller counts, not only the first three.
# Why: the same eight-slot day must reach the calendar the access reads.
def test_heating_calendar_shows_eight_slots() -> None:
    from tests.test_calendar import EbusdCalendar, _coordinator, _entry

    registers = {
        f"basv.Z1Timer_Monday{slot}": MagicMock(value={"value": value})
        for slot, value in enumerate(_captured_day("Z1Timer", 0))
    }
    registers["basv.Z1Timer_Timeslots"] = MagicMock(value={"value": _decode_counts(READS["Z1Timer.counts"])})
    coordinator = _coordinator(registers=registers)
    coordinator.timer_program_slot_limit = MagicMock(return_value=12)
    coordinator.timer_program_one_setpoint = MagicMock(return_value=False)
    calendar = EbusdCalendar(coordinator, _entry(), "Zone Program", "Z1Timer")
    monday = date(2026, 12, 21)

    events = calendar._events_between(datetime(2026, 12, 21, 0, 0), datetime(2026, 12, 22, 0, 0))

    assert monday.weekday() == 0
    assert len(events) == 8
    assert events[0].description == "Target temperature: 19.0 C"


# Intent: the 15-minute re-read covers slots 10 and 11 of a twelve-slot program while the slot counts are unknown.
# Why: a single-digit slot pattern would silently stop re-reading the last two slots (frozen calendar).
def test_slots_above_nine_are_reread() -> None:
    definitions = {
        f"basv.Z1Timer_Monday{slot}": f"r,basv,Z1Timer_Monday{slot},x,31,15,B555,a500{slot:02x},value,,IGN:1"
        for slot in (9, 10, 11)
    }

    reads = reread_plan._calendar_slot_reads(_graph(), definitions)

    assert {name for _, name in reads} >= {"Z1Timer_Monday10", "Z1Timer_Monday11"}


# Intent: without a count message a twelve-slot day is only complete when all twelve slots decode.
# Why: judging it by the three slots of other controllers would let a rewrite drop slots it never read.
def test_a_twelve_slot_day_without_counts_needs_every_slot() -> None:
    three = DayRead(slots=[], with_temperature=True, counted=None, readable=3, limit=12)

    assert not three.complete
    assert replace(three, readable=12).complete

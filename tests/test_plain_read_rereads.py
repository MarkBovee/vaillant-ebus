"""Plain-`r` values and time programs of a CTLV2 / HMU00 system from the ebusd `find` line to the entity."""

from __future__ import annotations

import sys
import tempfile
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from tests import test_coordinator as tc

mock_homeassistant = sys.modules["homeassistant"]

from vaillant_ebus.backend.ebus_service import EbusService  # noqa: E402
from vaillant_ebus.backend.entity_factory import EntityFactoryService  # noqa: E402
from vaillant_ebus.backend.fallback_planner import plan_fallback_reads  # noqa: E402
from vaillant_ebus.backend.mapping import REGISTER_MAP  # noqa: E402
from vaillant_ebus.backend.runtime_definitions import TIMER_WEEKDAYS  # noqa: E402
from vaillant_ebus.calendar import EbusdCalendar  # noqa: E402
from vaillant_ebus.coordinator import VaillantCoordinator  # noqa: E402
from vaillant_ebus.sensor import EbusdSensor  # noqa: E402

# The scan identities and the cached value of the system that reported the frozen sensor (ebusd 26.1, read 2026-12-05).
LINES = [
    "scan.08 = MF=Vaillant;ID=HMU00;SW=0607;HW=5103",
    "scan.15 = MF=Vaillant;ID=CTLV2;SW=0514;HW=1104",
    "hmu FlowTemp = 30.5",
    "ctlv2 Z1OpMode = auto",
    "ctlv2 HwcOpMode = auto",
    "ctlv2 HwcStorageTemp = 45.5",
]


# Intent: after the energy interval the sensor shows the value the controller answers, not the one `find` still caches.
# Why: ebusd defines `ctlv2 HwcStorageTemp` as a plain `r` message and never polls it; on the reporting system its last
#      update was six days old while the integration polled every 30 s.
async def test_ctlv2_storage_temperature_follows_the_controller() -> None:
    cache = {"HwcStorageTemp": "45.5"}

    # Intent: model a bus read that replaces the cached value the next `find` lists.
    # Why: the re-read must be shown to change what the integration sees afterwards.
    async def read_register(circuit: str, name: str, *args: object, **kwargs: object) -> str | None:
        if (circuit, name) != ("ctlv2", "HwcStorageTemp"):
            return None
        cache[name] = "52"
        return cache[name]

    # Intent: model `find` listing the cached value only.
    # Why: a plain `r` register is only refreshed by an explicit read.
    async def find_registers() -> list[str]:
        return [*LINES[:-1], f"ctlv2 HwcStorageTemp = {cache['HwcStorageTemp']}"]

    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = VaillantCoordinator(tc._hass(tmpdir), tc._entry())
        coordinator.ebus = MagicMock(spec=EbusService)
        coordinator.ebus.is_connected = True
        coordinator.ebus.last_find_usable = True
        coordinator.ebus.define_register = AsyncMock(return_value="done")
        coordinator.ebus.read_register = AsyncMock(side_effect=read_register)
        coordinator.ebus.find_registers = AsyncMock(side_effect=find_registers)
        coordinator.ebus.get_info = AsyncMock(return_value={"scan": "finished"})
        coordinator._cache_seeded = coordinator._ebusd_connected = True
        coordinator._last_energy_poll = datetime.min
        coordinator._last_placeholder_poll = datetime.now()
        coordinator._graph = tc.DISCOVERY.DiscoveryService.build_device_graph(LINES)

        coordinator.data = await coordinator._async_update_data()
        coordinator.data = await coordinator._async_update_data()

        descriptions = EntityFactoryService().generate(coordinator._graph)
        description = next(d for d in descriptions if d.circuit == "ctlv2" and d.name == "HwcStorageTemp")
        sensor = EbusdSensor(coordinator, description, description.unique_id, tc._entry())
        assert float(sensor.native_value) == 52.0


# The values `find` still cached on the reporting system six days after the last read, and what the bus answered.
STALE = {
    ("ctlv2", "HwcStorageTemp"): ("45.5", "68"),
    ("ctlv2", "HwcFlowTemp"): ("0.0", "55"),
    ("ctlv2", "HwcLockTime"): ("60", "45"),
    ("ctlv2", "MaxCylinderChargeTime"): ("90", "60"),
    ("ctlv2", "Z1RoomTemp"): ("18.6", "20.1625"),
    ("ctlv2", "Z1HolidayStartPeriod"): ("01.03.2025", "20.12.2026"),
    ("ctlv2", "HwcHolidayEndPeriod"): ("01.03.2025", "27.12.2026"),
    ("hmu", "RunDataAirInletTemp"): ("3.11688", "2.92208"),
    ("hmu", "RunDataBuildingCPumpPower"): ("100", "40"),
    ("hmu", "RunDataCompressorInletTemp"): ("-2.21198", "11.6527"),
    ("hmu", "RunDataCompressorOutletTemp"): ("35.8252", "15.4237"),
    ("hmu", "RunDataCompressorSpeed"): ("41.96", "0.0"),
    ("hmu", "RunDataStatuscode"): ("heat_compressor_active", "heat_compressor_shutdown"),
    ("hmu", "RunDataEEVOutletTemp"): ("0.157895", "5.18018"),
    ("hmu", "RunDataEEVPositionAbs"): ("113", "250"),
}


# Intent: return the planner's reads for the given `find` lines.
# Why: the tests compare planned reads without a live graph or circuit aliases.
def _planned(lines: list[str], **kwargs: bool) -> set[tuple[str, str]]:
    graph = tc.DISCOVERY.DiscoveryService.build_device_graph(lines)
    keys = set(graph.raw_registers) | set(graph.placeholder_registers)
    return set(plan_fallback_reads(graph, keys, {}, lambda circuit: circuit, REGISTER_MAP, **kwargs))


# Intent: every value reported as frozen is read again on the energy interval, and not on the plain 30 s poll.
# Why: all of them are plain `r` messages that `find` already lists, so no pass of the planner ever read them.
@pytest.mark.parametrize("register", sorted(STALE))
def test_frozen_register_is_reread_on_the_energy_interval(register: tuple[str, str]) -> None:
    lines = [*LINES[:2], "ctlv2 Z1OpMode = auto", "ctlv2 HwcOpMode = auto", "hmu FlowTemp = 30.5"]
    lines.append(f"{register[0]} {register[1]} = {STALE[register][0]}")

    assert register in _planned(lines, include_energy=True)
    assert register not in _planned(lines)


# Intent: the time programs ebusd lists without data are read on the 15-minute interval: the count message and the
#         slots the controller counts, but no slot above that count and nothing for an unused zone.
# Why: nobody ever read them, so the calendars stayed empty although the controller answers every slot.
def test_time_programs_are_read_on_the_placeholder_interval() -> None:
    lines = [*LINES[:2], "ctlv2 Z1OpMode = auto", "ctlv2 HwcOpMode = auto", "ctlv2 Hc2CircuitType = inactive"]
    for prefix in ("HwcTimer", "CcTimer", "Z1Timer", "Z2Timer"):
        lines.append(f"ctlv2 {prefix}_Timeframes = 1;1;1;1;1;1;1")
        lines += [f"ctlv2 {prefix}_Monday{slot} = no data stored" for slot in range(3)]

    reads = _planned(lines, include_placeholders=True)

    for prefix in ("HwcTimer", "CcTimer", "Z1Timer"):
        assert {("ctlv2", f"{prefix}_Timeframes"), ("ctlv2", f"{prefix}_Monday0")} <= reads
        assert not {("ctlv2", f"{prefix}_Monday1"), ("ctlv2", f"{prefix}_Monday2")} & reads
    assert not [read for read in reads if read[1].startswith("Z2Timer")]
    assert not [read for read in _planned(lines) if "Timer_Monday" in read[1] or "Timer_Timeframes" in read[1]]


# Intent: while the slot count is unknown, every slot of a day is read.
# Why: after an ebusd restart the count message has no data either; skipping slots then would hide them.
def test_time_program_without_a_count_reads_every_slot() -> None:
    lines = [*LINES[:2], "ctlv2 Z1OpMode = auto", "ctlv2 HwcOpMode = auto"]
    lines.append("ctlv2 HwcTimer_Timeframes = no data stored")
    lines += [f"ctlv2 HwcTimer_Monday{slot} = no data stored" for slot in range(3)]

    reads = _planned(lines, include_placeholders=True)

    assert {("ctlv2", f"HwcTimer_Monday{slot}") for slot in range(3)} <= reads


# Intent: a time program ebusd lists without data shows its slots as calendar events after one poll.
# Why: the DHW program calendar of the reporting system stayed empty although the controller answered every slot.
async def test_dhw_program_calendar_shows_the_controller_slots() -> None:
    lines = [*LINES[:2], "ctlv2 Z1OpMode = auto", "ctlv2 HwcOpMode = auto"]
    lines.append("ctlv2 HwcTimer_Timeframes = no data stored")
    lines += [f"ctlv2 HwcTimer_{day}0 = no data stored" for day in TIMER_WEEKDAYS]
    answers = {f"HwcTimer_{day}0": "10:00;17:00;45.0" for day in TIMER_WEEKDAYS}
    answers["HwcTimer_Timeframes"] = "1;1;1;1;1;1;1"

    # Intent: let only the time program messages answer a read.
    # Why: the test must prove the time programs are read, not just the other registers.
    async def read_register(circuit: str, name: str, *args: object, **kwargs: object) -> str | None:
        return answers.get(name)

    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = VaillantCoordinator(tc._hass(tmpdir), tc._entry())
        coordinator.ebus = MagicMock(spec=EbusService)
        coordinator.ebus.is_connected = True
        coordinator.ebus.last_find_usable = True
        coordinator.ebus.define_register = AsyncMock(return_value="done")
        coordinator.ebus.read_register = AsyncMock(side_effect=read_register)
        coordinator.ebus.find_registers = AsyncMock(return_value=lines)
        coordinator.ebus.get_info = AsyncMock(return_value={"scan": "finished"})
        coordinator._cache_seeded = coordinator._ebusd_connected = True
        coordinator._last_energy_poll = datetime.now()
        coordinator._last_placeholder_poll = datetime.min
        coordinator._graph = tc.DISCOVERY.DiscoveryService.build_device_graph(lines)

        coordinator.data = await coordinator._async_update_data()

        calendar = EbusdCalendar(coordinator, tc._entry(), "Domestic Hot Water Program", "HwcTimer", "ctlv2", "dhw")
        events = calendar._events_between(datetime(2026, 12, 7), datetime(2026, 12, 7, 23, 59))
        assert [(event.start.hour, event.end.hour) for event in events] == [(10, 17)]

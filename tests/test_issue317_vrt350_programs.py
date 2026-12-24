"""VRT 350 time programs from the calendar and the services down to the ebusd commands (issue #317)."""

from __future__ import annotations

import sys
import tempfile
from datetime import datetime, time
from unittest.mock import AsyncMock

import pytest

from tests import test_coordinator as tc
from tests.fake_ebusd import load_find_lines

FIXTURE = "community/vrc350_issue179_2026-10-06_082936_discovery.yaml"
MONDAY = "06:00;16:20;16:20;22:00;22:00;22:00;Mo_Fr"

mock_homeassistant = sys.modules["homeassistant"]

from vaillant_ebus.backend.ebus_service import EbusService  # noqa: E402
from vaillant_ebus.backend.models import SendResult  # noqa: E402
from vaillant_ebus.backend.timer_program import TimeSlot  # noqa: E402
from vaillant_ebus.coordinator import VaillantCoordinator  # noqa: E402
from vaillant_ebus.time_program_service import async_read_time_program, async_write_time_program  # noqa: E402
from vaillant_ebus.timer_access import TimerProgramAccess  # noqa: E402


# Intent: an ebusd that answers every day message and records each command.
# Why: a refused write must be proven by the commands that reached the bus.
class _Vrt350:
    # Intent: start with no commands.
    # Why: each test reads only its own.
    def __init__(self) -> None:
        self.commands: list[str] = []

    # Intent: answer one ebusd TCP command.
    # Why: the reads need a day message, the writes must show up in the list.
    async def send(self, cmd: str) -> SendResult:
        self.commands.append(cmd)
        return SendResult(data=MONDAY if "Timer_" in cmd and cmd.startswith("read") else "ERR: element not found")


# Intent: a coordinator on the reporter's graph, talking to the recording ebusd.
# Why: the refusal and the reads run through the real register path.
def _coordinator(tmpdir: str, controller: _Vrt350) -> VaillantCoordinator:
    coordinator = VaillantCoordinator(tc._hass(tmpdir), tc._entry())
    coordinator.ebus = EbusService(host="127.0.0.1", port=1)
    coordinator.ebus.send_command = controller.send
    coordinator.ebus._writer = coordinator.ebus._reader = AsyncMock()
    coordinator._graph = tc.DISCOVERY.DiscoveryService.build_device_graph(load_find_lines(FIXTURE))
    coordinator._refresh_find_keys()
    coordinator._ebusd_connected = True
    coordinator.async_request_refresh = AsyncMock()
    return coordinator


# Intent: the service reads each weekday from its own message and passes the day selector on.
# Why: the selector may name more days than the message's own, so it must not be used to copy days.
async def test_read_time_program_returns_slots_and_day_selector() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        program = await async_read_time_program(_coordinator(tmpdir, _Vrt350()), "HcTimer")

        assert [(slot["start"], slot["end"]) for slot in program["days"]["monday"]] == [
            ("06:00", "16:20"),
            ("16:20", "22:00"),
        ]
        assert program["day_selector"]["sunday"] == "Mo_Fr"
        assert program["incomplete"] == []


# Intent: neither the service nor the day write itself changes a VRT 350 program.
# Why: no write of these messages is tested.
async def test_writing_a_program_is_refused_before_any_write() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        controller = _Vrt350()
        coordinator = _coordinator(tmpdir, controller)
        slot = {"start": "07:00", "end": "08:00"}
        with pytest.raises(Exception, match="can only be read"):
            await async_write_time_program(coordinator, "HcTimer", ["monday"], [slot])
        access = TimerProgramAccess(coordinator, "HwcTimer", "350")
        await access.read_day("Monday")
        with pytest.raises(Exception, match="can only be read"):
            await access.write_day("Monday", [TimeSlot(time(7), time(8))], False, None)

        assert await coordinator.async_write_register("350", "CcTimer_Monday", "x", require_discovered=False) is False
        assert not [cmd for cmd in controller.commands if cmd.startswith("write")]


# Intent: the three calendars show the slots of the cached day messages and offer no editing.
# Why: issue #317 asks to see the programs.
@pytest.mark.parametrize("prefix", ["HcTimer", "HwcTimer", "CcTimer"])
def test_calendars_show_the_day_message_slots(prefix: str) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, _Vrt350())
        coordinator.data = {"ebusd": {f"350.{prefix}_Monday.value": MONDAY}}
        calendar = sys.modules["vaillant_ebus.calendar"].EbusdCalendar(
            coordinator, tc._entry(), "Zone Program", prefix, "350", "350"
        )
        calendar.coordinator = coordinator

        events = calendar._events_between(datetime(2026, 1, 12), datetime(2026, 1, 12, 23, 59))

        assert len(events) == 2
        assert not getattr(calendar, "_attr_supported_features", 0)


# Intent: the platform creates the zone, hot water and circulation calendars for a VRT 350.
# Why: it has no per-slot message, which the calendar gate looked for.
async def test_vrt350_gets_three_calendars() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, _Vrt350())
        hass = tc._hass(tmpdir)
        hass.data = {"vaillant_ebus": {tc._entry().entry_id: coordinator}}
        added: list = []

        await sys.modules["vaillant_ebus.calendar"].async_setup_entry(hass, tc._entry(), lambda new: added.extend(new))

        assert sorted(calendar._prefix for calendar in added) == ["CcTimer", "HcTimer", "HwcTimer"]

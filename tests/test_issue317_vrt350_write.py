"""Writing the VRT 350 heating program on the tested firmware (issue #317).

The fixture is the SW0114 capture with its scan lines changed to the reporter's SW0109, and the day values are the ones
cl20-ff read: a synthetic bus, not a capture of this firmware.
"""

from __future__ import annotations

import re
import sys
import tempfile
from datetime import datetime
from unittest.mock import AsyncMock

import pytest

from tests import test_coordinator as tc
from tests.fake_ebusd import load_find_lines

FIXTURE = "community/vrc350_issue179_2026-10-06_082936_discovery.yaml"
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
WEEK = dict(
    zip(
        DAYS,
        (
            "06:00;10:30;17:00;22:00;22:00;23:00;selected",
            "09:30;17:00;17:00;21:00;21:00;21:00;selected",
            "06:00;16:20;16:20;22:00;22:00;22:00;selected",
            "08:20;12:00;12:00;12:00;22:00;22:00;selected",
            "06:00;16:20;16:20;22:00;22:00;22:00;selected",
            "08:40;16:30;16:30;22:00;22:00;22:00;selected",
            "07:50;16:20;16:20;22:00;22:00;22:00;selected",
        ),
    )
)
NEW = "06:00;10:30;17:00;22:00;22:00;22:00;selected"
SLOTS = [{"start": "06:00", "end": "10:30"}, {"start": "17:00", "end": "22:00"}]

mock_homeassistant = sys.modules["homeassistant"]

from vaillant_ebus.backend.ebus_service import EbusService  # noqa: E402
from vaillant_ebus.backend.models import SendResult  # noqa: E402
from vaillant_ebus.coordinator import VaillantCoordinator  # noqa: E402
from vaillant_ebus.time_program_service import async_write_time_program  # noqa: E402


# Intent: a controller that holds seven day messages and can misbehave on a write.
# Why: the refusals and the restore must be proven by what reaches the bus and what the controller then holds.
class _Controller:
    # Intent: start from the reporter's week.
    # Why: it holds unused pairs in the forms the real controller stores.
    def __init__(self) -> None:
        self.week = dict(WEEK)
        self.writes: list[tuple[str, str]] = []
        self.stores = True
        self.side_effects: dict[str, str] = {}

    # Intent: answer one ebusd TCP command.
    # Why: the write path talks to ebusd only through this.
    async def send(self, cmd: str) -> SendResult:
        day = re.search(r"HcTimer_(\w+?day)\b", cmd)
        if day is None:
            return SendResult(data="ERR: element not found")
        if cmd.startswith("write"):
            self.writes.append((day[1], cmd.split()[-1]))
            if self.stores:
                self.week[day[1]] = cmd.split()[-1]
            self.week.update(self.side_effects)
            self.side_effects = {}
            return SendResult(data="empty")
        return SendResult(data=self.week[day[1]])


# Intent: a coordinator on the VRT 350 graph with the given software, talking to the controller above.
# Why: the gate is decided from the scan identity.
def _coordinator(tmpdir: str, controller: _Controller, software: str = "0109") -> VaillantCoordinator:
    coordinator = VaillantCoordinator(tc._hass(tmpdir), tc._entry())
    coordinator.ebus = EbusService(host="127.0.0.1", port=1)
    coordinator.ebus.send_command = controller.send
    coordinator.ebus._writer = coordinator.ebus._reader = AsyncMock()
    original = load_find_lines(FIXTURE)
    assert any("Vaillant;35000;0114;7102" in line for line in original)
    lines = [line.replace("Vaillant;35000;0114;7102", f"Vaillant;35000;{software};7102") for line in original]
    coordinator._graph = tc.DISCOVERY.DiscoveryService.build_device_graph(lines)
    coordinator._refresh_find_keys()
    coordinator._ebusd_connected = True
    coordinator.async_request_refresh = AsyncMock()
    return coordinator


# Intent: a change is sent as one message with the unused pair repeating the last end, and reports what was stored.
# Why: that is the form the controller stores itself.
async def test_write_sends_one_day_message() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        controller = _Controller()

        result = await async_write_time_program(_coordinator(tmpdir, controller), "HcTimer", ["monday"], SLOTS)

        assert controller.writes == [("Monday", NEW)]
        assert [(s["start"], s["end"]) for s in result["days"]["monday"]] == [("06:00", "10:30"), ("17:00", "22:00")]


# Intent: each unsafe request is refused with nothing written.
# Why: only the tested form, firmware and program may reach the controller.
@pytest.mark.parametrize(
    ("software", "program", "slots", "monday", "message"),
    [
        ("0114", "HcTimer", SLOTS, None, "can only be read"),
        ("0109", "HwcTimer", SLOTS, None, "can only be read"),
        ("0109", "CcTimer", SLOTS, None, "can only be read"),
        ("0109", "HcTimer", [], None, "cannot be emptied"),
        ("0109", "HcTimer", [{"start": "22:00", "end": "24:00"}], None, "midnight"),
        ("0109", "HcTimer", [{"start": "06:00", "end": "08:00", "temperature": 21}], None, "no target temperature"),
        ("0109", "HcTimer", [{"start": f"0{h}:00", "end": f"0{h}:30"} for h in (1, 2, 3, 4)], None, "at most 3"),
        ("0109", "HcTimer", SLOTS, "06:00;10:30;17:00;22:00;22:00;23:00;Mo_Fr", "day selector"),
        ("0109", "HcTimer", SLOTS, "22:00;22:00;22:00;22:00;22:00;22:00;selected", "no time slot"),
        ("0109", "HcTimer", SLOTS, "06:00;24:00;24:00;24:00;24:00;24:00;selected", "24:00"),
    ],
)
async def test_unsafe_write_is_refused(software: str, program: str, slots: list, monday: str, message: str) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        controller = _Controller()
        controller.week["Monday"] = monday or controller.week["Monday"]

        with pytest.raises(Exception, match=message):
            await async_write_time_program(_coordinator(tmpdir, controller, software), program, ["monday"], slots)

        assert not controller.writes


# Intent: a day that cannot be written stops a change of several days before the first one.
# Why: a half-written week is what the check across days is for.
async def test_one_refused_day_stops_all_days() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        controller = _Controller()
        controller.week["Friday"] = "06:00;16:20;16:20;22:00;22:00;22:00;Mo_Fr"

        with pytest.raises(Exception, match="day selector"):
            coordinator = _coordinator(tmpdir, controller)
            await async_write_time_program(coordinator, "HcTimer", ["monday", "friday"], SLOTS)

        assert not controller.writes


# Intent: a day the controller does not store is reported as unchanged after a read, without a restore.
# Why: there is nothing to put back.
async def test_ignored_write_is_reported() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        controller = _Controller()
        controller.stores = False

        with pytest.raises(Exception, match="still holds the old times"):
            await async_write_time_program(_coordinator(tmpdir, controller), "HcTimer", ["monday"], SLOTS)

        assert len(controller.writes) == 1
        assert controller.week == WEEK


# Intent: when the write also changes another day, both days get their old value back, byte for byte.
# Why: one message replaces a day, so a side effect must be undone with the exact old value.
async def test_changed_other_day_is_restored() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        controller = _Controller()
        controller.side_effects = {"Thursday": NEW}

        with pytest.raises(Exception, match="old times were put back"):
            await async_write_time_program(_coordinator(tmpdir, controller), "HcTimer", ["monday"], SLOTS)

        assert controller.week == WEEK


# Intent: an old value in an untested form is not written back, and the error names the day.
# Why: the restore must not send what no test has sent.
async def test_unrestorable_day_is_named() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        controller = _Controller()
        controller.week["Sunday"] = "07:50;16:20;16:20;22:00;22:00;22:00;Mo_Su"
        controller.side_effects = {"Sunday": NEW}

        with pytest.raises(Exception, match="Sunday now holds"):
            await async_write_time_program(_coordinator(tmpdir, controller), "HcTimer", ["monday"], SLOTS)

        assert [day for day, _ in controller.writes] == ["Monday", "Monday"]
        assert controller.week["Monday"] == WEEK["Monday"]


# Intent: a change made on the panel between the read and the write refuses the write.
# Why: the request was made from the older value.
async def test_panel_edit_between_reads_is_refused() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        controller = _Controller()
        coordinator = _coordinator(tmpdir, controller)
        access = sys.modules["vaillant_ebus.timer_access"].TimerProgramAccess(coordinator, "HcTimer", "350")
        await access.read_day("Monday")
        controller.week["Monday"] = NEW
        slot = sys.modules["vaillant_ebus.backend.timer_program"].slot_from_input("07:00", "08:00")

        with pytest.raises(Exception, match="in the meantime"):
            await access.write_day("Monday", [slot], False, None)

        assert not controller.writes


# Intent: the raw write service cannot send a day message.
# Why: it would skip every check above.
async def test_raw_write_is_refused() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        controller = _Controller()

        written = await _coordinator(tmpdir, controller).async_write_register(
            "350", "HcTimer_Monday", NEW, require_discovered=False
        )

        assert written is False
        assert not controller.writes


# Intent: the zone program calendar of this coordinator.
# Why: the calendar is one of the write paths.
def _calendar(coordinator: VaillantCoordinator):
    calendar = sys.modules["vaillant_ebus.calendar"].EbusdCalendar(
        coordinator, tc._entry(), "Zone Program", "HcTimer", "350", "350"
    )
    calendar.coordinator = coordinator
    return calendar


# Intent: the calendar offers editing on the tested firmware only.
# Why: an edit button that is always refused helps nobody.
@pytest.mark.parametrize(("software", "editable"), [("0109", True), ("0114", False)])
def test_calendar_editing_follows_the_firmware(software: str, editable: bool) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        calendar = _calendar(_coordinator(tmpdir, _Controller(), software))

        assert bool(getattr(calendar, "_attr_supported_features", 0)) is editable


# Intent: moving a slot onto a day that refuses it writes nothing, also not the old day.
# Why: the slot would otherwise be gone from its old day.
async def test_refused_calendar_move_writes_nothing() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        controller = _Controller()
        controller.week["Tuesday"] = "09:30;17:00;17:00;21:00;21:00;21:00;Mo_Fr"
        calendar = _calendar(_coordinator(tmpdir, controller))
        # 13 January 2026 is a Tuesday.
        event = {"dtstart": datetime(2026, 1, 13, 7, 0), "dtend": datetime(2026, 1, 13, 8, 0)}

        with pytest.raises(Exception, match="day selector"):
            await calendar.async_update_event("Monday:1", event)

        assert not controller.writes


# Intent: a slot added in front of the others through the calendar is stored and reported as stored.
# Why: the calendar appends the new slot, while the controller holds them in time order.
async def test_calendar_add_before_the_others_is_stored() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        controller = _Controller()
        calendar = _calendar(_coordinator(tmpdir, controller))

        # 13 January 2026 is a Tuesday, with two used slots.
        await calendar.async_create_event(dtstart=datetime(2026, 1, 13, 3, 0), dtend=datetime(2026, 1, 13, 4, 0))

        assert controller.writes == [("Tuesday", "03:00;04:00;09:30;17:00;17:00;21:00;selected")]


# Intent: a move to another day that fails halfway keeps the slot and says which day was changed.
# Why: the old day was written first, so a failed read before the second write lost the slot under a message that said
# nothing was changed.
async def test_failed_move_keeps_the_slot_and_names_the_changed_day() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        controller = _Controller()
        calendar = _calendar(_coordinator(tmpdir, controller))
        answer = controller.send
        saturday_reads = []

        # Intent: stop answering Saturday at its third read.
        # Why: the first write reads the week before and after; the third read is the one before the second write.
        async def send(cmd: str) -> SendResult:
            if cmd.startswith("read") and "HcTimer_Saturday" in cmd:
                saturday_reads.append(cmd)
                if len(saturday_reads) > 2:
                    return SendResult(data="ERR: read timeout")
            return await answer(cmd)

        calendar.coordinator.ebus.send_command = send
        # 13 January 2026 is a Tuesday, with two used slots.
        event = {"dtstart": datetime(2026, 1, 13, 7, 0), "dtend": datetime(2026, 1, 13, 8, 0)}

        with pytest.raises(Exception, match="Only part of the change was made: Tuesday") as error:
            await calendar.async_update_event("Monday:1", event)

        assert "nothing was changed" not in str(error.value)
        assert controller.week["Monday"] == WEEK["Monday"]

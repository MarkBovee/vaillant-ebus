"""Runtime definitions are sent again after ebusd lost them (owner request 2026-11-29)."""

from __future__ import annotations

import asyncio
import sys
import tempfile
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from tests import test_coordinator as tc

mock_homeassistant = sys.modules["homeassistant"]

from vaillant_ebus.backend.ebus_service import EbusService  # noqa: E402
from vaillant_ebus.coordinator import VaillantCoordinator  # noqa: E402

LINES = [
    "scan.08 = MF=Vaillant;ID=HMU00;SW=0522;HW=5103",
    "scan.15 = MF=Vaillant;ID=CTLV2;SW=0514;HW=1104",
    "hmu FlowTemp = 30.5",
    "ctlv2 Z1OpMode = auto",
    "ctlv2 HwcOpMode = auto",
]
SETTLED = {"scan": "finished"}
SCANNING = {"scan": "running"}


# A coordinator that is connected to a fake ebusd and whose regular interval passes are not due.
def _coordinator(tmpdir: str) -> VaillantCoordinator:
    coordinator = VaillantCoordinator(tc._hass(tmpdir), tc._entry())
    coordinator.ebus = MagicMock(spec=EbusService)
    coordinator.ebus.is_connected = True
    coordinator.ebus.last_find_usable = True
    coordinator.ebus.define_register = AsyncMock(return_value="done")
    coordinator.ebus.read_register = AsyncMock(return_value=None)
    coordinator.ebus.get_info = AsyncMock(return_value=SETTLED)
    coordinator._cache_seeded = coordinator._ebusd_connected = True
    coordinator._last_energy_poll = coordinator._last_placeholder_poll = datetime.now()
    coordinator._graph = tc.DISCOVERY.DiscoveryService.build_device_graph(LINES)
    return coordinator


# The `find` lines for everything ebusd accepted so far.
def _listed(coordinator: VaillantCoordinator) -> list[str]:
    return [
        f"{parts[1]} {parts[2]} = no data stored"
        for definition in coordinator._runtime_definitions.values()
        if (parts := definition.split(",", 3))[0] in ("r", "u")
    ]


# Poll once with the given `find` lines and return the definitions sent during that poll.
async def _poll(coordinator: VaillantCoordinator, lines: list[str]) -> list[str]:
    coordinator.ebus.define_register.reset_mock()
    coordinator.ebus.find_registers = AsyncMock(return_value=lines)
    await coordinator._async_update_data()
    return [call.args[0] for call in coordinator.ebus.define_register.await_args_list]


# Intent: the first settled poll defines at once, an unchanged bus sends nothing, and a lost set is sent again.
# Why: after an add-on restart ebusd has none of our definitions; without a seen disconnect they stayed away.
async def test_lost_definitions_are_sent_again() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir)
        assert any(",RunDataElPowerConsumption," in d for d in await _poll(coordinator, LINES))
        listed = LINES + _listed(coordinator)
        record = dict(coordinator._runtime_definitions)

        assert await _poll(coordinator, listed) == []
        resent = await _poll(coordinator, LINES)

        assert any(",RunDataElPowerConsumption," in definition for definition in resent)
        assert coordinator._runtime_definitions == record
        assert await _poll(coordinator, LINES) == []
        coordinator._last_definition_resend = datetime.now() - timedelta(minutes=6)
        assert await _poll(coordinator, LINES) != []


# Intent: a definition ebusd never listed is no sign of a restart.
# Why: a passive message may stay unlisted until its telegram passes; resending it every 5 minutes would churn.
async def test_never_listed_definition_is_not_resent() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir)
        await _poll(coordinator, LINES)

        assert await _poll(coordinator, LINES) == []


# Intent: nothing is sent while ebusd scans; a rejected resend keeps the record.
# Why: a partial `find` during a scan is no loss, and a dropped record would make our own registers look foreign.
@pytest.mark.parametrize("info", [SCANNING, SETTLED])
async def test_resend_waits_for_the_scan_and_keeps_the_record(info: dict[str, str]) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir)
        await _poll(coordinator, LINES)
        await _poll(coordinator, LINES + _listed(coordinator))
        record = dict(coordinator._runtime_definitions)
        coordinator.ebus.get_info = AsyncMock(return_value=info)
        coordinator.ebus.define_register = AsyncMock(return_value="ERR: duplicate entry")

        sent = await _poll(coordinator, LINES)

        assert bool(sent) is (info is SETTLED)
        assert coordinator._runtime_definitions == record


# Intent: a reconnect forgets what was listed, so the next setup starts clean.
# Why: a stale memory would report a loss on the first poll after every reconnect.
def test_reconnect_forgets_the_listing() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir)
        coordinator._listed_definitions.add("hmu.x")
        coordinator._defined_on_settled_scan = True

        coordinator._forget_runtime_definitions()

        assert not coordinator._listed_definitions
        assert coordinator._defined_on_settled_scan is False


# Intent: two define passes never overlap.
# Why: both rewrite the withheld set and the record while awaiting ebusd.
async def test_define_passes_do_not_overlap() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir)
        active = peak = 0

        # Count how many passes are inside a define at the same time.
        async def _define(_definition: str) -> str:
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0)
            active -= 1
            return "done"

        coordinator.ebus.define_register = _define
        await asyncio.gather(coordinator._define_custom_registers(), coordinator._define_custom_registers())

        assert peak == 1

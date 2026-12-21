"""Issue #298: preset `none` must end a quick veto on a ctlv3, which has `Z1ManualTemp` and no `Z1DayTemp`."""

from __future__ import annotations

import sys
import tempfile
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from tests import test_coordinator as tc
from tests._component_loader import MockHomeAssistantError
from tests.fake_ebusd import load_find_lines

EbusdClimate = sys.modules["vaillant_ebus.climate"].EbusdClimate
VaillantCoordinator = sys.modules["vaillant_ebus.coordinator"].VaillantCoordinator

FIXTURE = "community/ctlv3_sw0808_issue256_2026-11-23_discovery.yaml"


# Intent: A config entry stub with default options.
# Why: the tests in this file share it.
def _entry() -> MagicMock:
    entry = MagicMock()
    entry.entry_id = "entry-1"
    entry.options = {}
    entry.data = {}
    return entry


# Intent: Build a coordinator on the ctlv3 capture with an active Z1 veto; `manual_temp` None drops the setpoint value.
# Why: the tests in this file share it.
def _coordinator(tmpdir: str, manual_temp: str | None) -> VaillantCoordinator:
    lines = [line for line in load_find_lines(FIXTURE) if not (manual_temp is None and "Z1ManualTemp" in line)]
    graph = tc.DISCOVERY.DiscoveryService.build_device_graph(lines)
    coordinator = VaillantCoordinator(tc._hass(tmpdir), _entry())
    coordinator._graph = graph
    coordinator._ebusd_connected = True
    coordinator._last_find_keys = set(graph.raw_registers) | set(graph.placeholder_registers)
    coordinator.ebus = MagicMock()
    coordinator.ebus.version = "26.1"
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%d.%m.%Y")
    values = {
        "ctlv3.Z1OpMode.value": "auto",
        "ctlv3.Z1QuickVetoTemp.value": "20.5",
        "ctlv3.Z1QuickVetoEndDate.value": tomorrow,
        "ctlv3.Z1QuickVetoEndTime.value": "23:59:00",
    }
    if manual_temp is not None:
        values["ctlv3.Z1ManualTemp.value"] = manual_temp
    coordinator.data = {"ebusd": values}
    coordinator.async_write_register = AsyncMock(return_value=True)
    return coordinator


# Intent: on the ctlv3 capture, preset none writes the manual setpoint into Z1QuickVetoTemp.
# Why: issue #298 - the cancel read only DayTemp, which a ctlv3 lacks, so it wrote nothing and the veto stayed.
async def test_issue298_ctlv3_preset_none_writes_manual_setpoint() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, "21.5")
        z1 = EbusdClimate(coordinator, _entry(), "z1", "ctlv2")
        assert z1.preset_mode == "boost"

        await z1.async_set_preset_mode("none")

        coordinator.async_write_register.assert_awaited_once()
        circuit, name, value = coordinator.async_write_register.await_args.args
        assert (coordinator.resolve_register_circuit(circuit), name, value) == ("ctlv3", "Z1QuickVetoTemp", "21.5")


# Intent: without any setpoint value the cancel raises and writes nothing.
# Why: issue #298 - the silent return looked like success; a write of a guessed value would be worse.
async def test_issue298_cancel_without_setpoint_raises_and_writes_nothing() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, None)
        z1 = EbusdClimate(coordinator, _entry(), "z1", "ctlv2")

        with pytest.raises(MockHomeAssistantError, match="cannot be cancelled"):
            await z1.async_set_preset_mode("none")

        coordinator.async_write_register.assert_not_awaited()

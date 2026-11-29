"""The error registers from the ebusd `find` line to the Error and Trouble Codes entities (issues #264, #267)."""

from __future__ import annotations

import sys
import tempfile
from datetime import datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from tests import test_coordinator as tc

mock_homeassistant = sys.modules["homeassistant"]

from vaillant_ebus.backend.ebus_service import EbusService  # noqa: E402
from vaillant_ebus.backend.entity_factory import EntityFactoryService  # noqa: E402
from vaillant_ebus.backend.reread_plan import plan_rereads  # noqa: E402
from vaillant_ebus.binary_sensor import EbusdFaultSensor  # noqa: E402
from vaillant_ebus.coordinator import VaillantCoordinator  # noqa: E402
from vaillant_ebus.sensor import EbusdSensor  # noqa: E402

HMU_SCAN = "scan.08 = MF=Vaillant;ID=HMU00;SW=0308;HW=0403"
HMUX0_SCAN = "scan.08 = MF=Vaillant;ID=HMUX0;SW=0502;HW=0504"
CTLV2_SCAN = "scan.15 = MF=Vaillant;ID=CTLV2;SW=0514;HW=1104"
CTLV3_SCAN = "scan.15 = MF=Vaillant;ID=CTLV3;SW=0813;HW=8004"
HMU_LINES = [HMU_SCAN, CTLV2_SCAN, "hmu FlowTemp = 30.5", "ctlv2 Z1OpMode = auto", "ctlv2 HwcOpMode = auto"]
HMUX0_LINES = [HMUX0_SCAN, CTLV3_SCAN, "hmux0 FlowTemp = 30.5", "ctlv3 Z1OpMode = auto", "ctlv3 HwcOpMode = auto"]


# Poll a real coordinator once per list of `find` lines, so every value takes the production path.
async def _poll(tmpdir: str, *snapshots: list[str]) -> VaillantCoordinator:
    coordinator = VaillantCoordinator(tc._hass(tmpdir), tc._entry())
    coordinator.ebus = MagicMock(spec=EbusService)
    coordinator.ebus.is_connected = True
    coordinator.ebus.last_find_usable = True
    coordinator.ebus.define_register = AsyncMock(return_value="done")
    coordinator.ebus.read_register = AsyncMock(return_value=None)
    coordinator.ebus.get_info = AsyncMock(return_value={"scan": "finished"})
    coordinator._cache_seeded = coordinator._ebusd_connected = True
    coordinator._last_energy_poll = coordinator._last_placeholder_poll = datetime.now()
    coordinator._graph = tc.DISCOVERY.DiscoveryService.build_device_graph(snapshots[0])
    for lines in snapshots:
        coordinator.ebus.find_registers = AsyncMock(return_value=lines)
        coordinator.data = await coordinator._async_update_data()
    return coordinator


# Build the Error entity of one circuit from the coordinator's graph and return what Home Assistant would show.
def _error_state(coordinator: VaillantCoordinator, circuit: str) -> Any:
    descriptions = EntityFactoryService().generate(coordinator._graph)
    description = next(d for d in descriptions if d.circuit == circuit and d.name.casefold() == "currenterror")
    assert description.entity_type in (None, "sensor")
    assert description.enabled_by_default is True
    return EbusdSensor(coordinator, description, description.unique_id, tc._entry()).native_value


# Intent: each form of an error answer gives the right Trouble Codes state through the whole poll.
# Why: issues #264/#267 - 1.16.3 dropped the all-dash "no error" answer before the sensor and counted the `-1` of an
#      empty HMUX0 slot as a fault; its tests filled the sensor by hand and proved neither.
@pytest.mark.parametrize(
    ("base", "answers", "expected"),
    [
        (HMU_LINES, ["hmu Currenterror = -;-;-;-;-", "ctlv2 Currenterror = -;-;-;-;-"], False),
        (HMU_LINES, ["hmu Currenterror = -;-;-;-;-", "ctlv2 CurrentError = -;-;-;-;-"], False),
        (HMU_LINES, ["hmu Currenterror = 710;-;-;-;-", "ctlv2 Currenterror = -;-;-;-;-"], True),
        (HMU_LINES, ["hmu Currenterror = no data stored", "ctlv2 Currenterror = ERR: element not found"], None),
        (HMUX0_LINES, ["hmux0 Currenterror = -1", "ctlv3 Currenterror = -;-;-;-;-"], False),
        (HMUX0_LINES, ["hmux0 Currenterror = -1"], False),
        (HMUX0_LINES, ["ctlv3 Currenterror = -;-;-;-;-"], False),
        (HMUX0_LINES, ["hmux0 Currenterror = 22", "ctlv3 Currenterror = -;-;-;-;-"], True),
    ],
)
async def test_trouble_codes_follow_the_bus_answer(base: list[str], answers: list[str], expected: bool | None) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = await _poll(tmpdir, base + answers)

        assert EbusdFaultSensor(coordinator, tc._entry()).is_on is expected


# Intent: a fault that clears turns Trouble Codes off and the Error entity to `none` at the next poll.
# Why: issue #267 - cmarqu's F.710 came and went; the cleared answer became unknown instead of off.
async def test_cleared_fault_turns_off() -> None:
    quiet = "ctlv2 Currenterror = -;-;-;-;-"
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = await _poll(
            tmpdir,
            [*HMU_LINES, "hmu Currenterror = 710;-;-;-;-", quiet],
            [*HMU_LINES, "hmu Currenterror = -;-;-;-;-", quiet],
        )

        assert EbusdFaultSensor(coordinator, tc._entry()).is_on is False
        assert _error_state(coordinator, "hmu") == "none"
        assert _error_state(coordinator, "ctlv2") == "none"


# Intent: the Error entity keeps showing a real code as before, and `none` for the HMUX0 form.
# Why: the all-dash change must not alter what a real fault looks like.
@pytest.mark.parametrize(
    ("base", "circuit", "line", "expected"),
    [
        (HMU_LINES, "hmu", "hmu Currenterror = 710;-;-;-;-", "710;-;-;-;-"),
        (HMUX0_LINES, "hmux0", "hmux0 Currenterror = -1", "none"),
    ],
)
async def test_error_entity_state(base: list[str], circuit: str, line: str, expected: str) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = await _poll(tmpdir, [*base, line])

        assert _error_state(coordinator, circuit) == expected


# Intent: an all-dash answer of any other register stays missing data, and "no error" alone makes no device live.
# Why: only the error register means something with empty slots; a solar or mixer node without data must stay hidden.
def test_only_the_error_register_treats_dashes_as_data() -> None:
    graph = tc.DISCOVERY.DiscoveryService.build_device_graph(
        [*HMU_LINES, "hmu Status01 = -;-;-;-;-;-", "sc Currenterror = -;-;-;-;-", "sc Col = no data stored"]
    )

    assert "hmu.Status01" in graph.placeholder_registers
    assert not any(node.has_data for node in graph.nodes.values() if node.circuit == "sc")


# Intent: the error register of the heat pump and the controller is re-read on the energy interval, only where listed.
# Why: issue #267 - ebusd's message is plain `r`; a cleared fault stayed on until somebody read it.
def test_error_registers_are_reread() -> None:
    graph = tc.DISCOVERY.DiscoveryService.build_device_graph(
        [*HMU_LINES, "hmu Currenterror = 710;-;-;-;-", "vr_70 Currenterror = -;-;-;-;-"]
    )
    reads = plan_rereads(graph, {}, include_energy=True)

    assert ("hmu", "Currenterror") in reads
    assert not any(circuit in ("ctlv2", "vr_70") and name == "Currenterror" for circuit, name in reads)
    assert ("hmu", "Currenterror") not in plan_rereads(graph, {}, include_energy=False)


# Intent: a boiler or module whose error register says "no error" is still re-read every 15 minutes.
# Why: the v1.16.3 differential showed these reads disappear once "no error" counts as an answer, so a new boiler fault
#      would never be read.
def test_module_error_registers_keep_their_reread() -> None:
    graph = tc.DISCOVERY.DiscoveryService.build_device_graph(
        [*HMU_LINES, "bai Currenterror = -;-;-;-;-", "bai FlowTemp = 40", "vr_71 Currenterror = -;-;-;-;-"]
    )

    due = plan_rereads(graph, {}, include_energy=False, include_placeholders=True)
    assert {("bai", "Currenterror"), ("vr_71", "Currenterror")} <= set(due)
    assert not [read for read in plan_rereads(graph, {}, include_energy=True) if read[0] in ("bai", "vr_71")]


# Intent: the error entity of an unmapped module stays present and off, as it was without data.
# Why: the v1.16.3 differential showed it disappear, which offers a working row for deletion in the repair.
def test_unmapped_module_error_entity_stays_off() -> None:
    graph = tc.DISCOVERY.DiscoveryService.build_device_graph(
        [*HMU_LINES, "vr_70 Currenterror = -;-;-;-;-", "vr_70 Mc2Operation = on;36.5;on;0"]
    )
    entity = next(e for e in EntityFactoryService().generate(graph) if e.key == "vr_70.Currenterror.value")

    assert entity.enabled_by_default is False


# Intent: "no error" does not switch on the disabled error row of an unmapped module; a mapped row comes on.
# Why: review of 1.16.4 - the enable pass looks at live registers only and would undo the default.
async def test_enable_pass_leaves_quiet_module_errors_off() -> None:
    lines = [*HMU_LINES, "vr_70 Currenterror = -;-;-;-;-", "vr_70 Mc2Operation = on;36.5;on;0"]
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = VaillantCoordinator(tc._hass(tmpdir), tc._entry())
        graph = tc.DISCOVERY.DiscoveryService.build_device_graph([*lines, "hmu Currenterror = -;-;-;-;-"])
        rows = {
            f"sensor.{circuit}_error": MagicMock(
                unique_id=f"{coordinator._entry.entry_id}_ebusd_{circuit}_currenterror",
                config_entry_id=coordinator._entry.entry_id,
                disabled_by="integration",
            )
            for circuit in ("vr_70", "hmu")
        }
        registry = MagicMock(entities=rows)
        from homeassistant.helpers import entity_registry

        entity_registry.async_get = MagicMock(return_value=registry)

        enabled = await coordinator._enable_registry_entities(
            list(graph.raw_registers), EntityFactoryService().generate(graph)
        )

        assert enabled == ["sensor.hmu_error"]

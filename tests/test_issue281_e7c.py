"""Tests for the E7C room controller on a boiler without a system controller (issue #281)."""

from __future__ import annotations

import sys
import tempfile
from unittest.mock import AsyncMock, MagicMock

from tests import _component_loader  # noqa: F401 — loads the shared modules once
from tests import test_coordinator as tc
from tests.fake_ebusd import load_find_lines

DISCOVERY = sys.modules["vaillant_ebus.backend.discovery_service"]
ENTITY = sys.modules["vaillant_ebus.backend.entity_factory"]
REREAD = sys.modules["vaillant_ebus.backend.reread_plan"]

ISSUE281_FIXTURE = "community/bai_e7c00_issue281_2026-12-08_222917_discovery.yaml"
# A boiler with a CTLV2 system controller and no E7C on the bus.
NO_E7C_FIXTURE = "community/ecotec_vrt380_ctlv2_discovery.yaml"

E7C_TEMPERATURES = (
    "RoomTemp",
    "DisplayedRoomTemp",
    "HeatingTempSet",
    "HeatingOverrideTemp",
    "HeatingTemp1",
    "HeatingTemp2",
    "RoomTempMaxAllowed",
    "RoomTempCorr",
    "RoomTempCorrFact",
)


# Build the device graph of a fixture, the same way live discovery does.
def _graph(fixture: str):
    return DISCOVERY.DiscoveryService.build_device_graph(load_find_lines(fixture))


# Return the generated entity descriptions of the E7C circuit, keyed by register name.
def _e7c_entities(fixture: str) -> dict:
    return {
        entity.name: entity
        for entity in ENTITY.EntityFactoryService().generate(_graph(fixture))
        if entity.circuit.casefold() == "e7c"
    }


# Intent: the issue #281 capture has a scanned E7C00 next to the BAI00 boiler and lists the room temperature with its
#         sensor status.
# Why: the tests below rest on this capture; a stripped fixture would make them pass for the wrong reason.
def test_issue281_fixture_has_e7c_room_controller() -> None:
    graph = _graph(ISSUE281_FIXTURE)

    assert graph.nodes["e7c"].scan_type == "E7C00"
    assert graph.raw_registers["e7c.RoomTemp"] == "21.75;ok"
    assert graph.raw_registers["e7c.HeatingTempSet"] == "22.00"


# Intent: every E7C temperature is a degC temperature sensor, and the room temperature is a measurement.
# Why: issue #281 - the values came without unit or device class, so HA kept no statistics and showed plain numbers.
def test_issue281_e7c_temperatures_have_unit_and_device_class() -> None:
    entities = _e7c_entities(ISSUE281_FIXTURE)

    for name in E7C_TEMPERATURES:
        meta = entities[name].meta
        assert meta.unit == "°C", name
        assert meta.device_class == "temperature", name
    assert entities["RoomTemp"].meta.state_class == "measurement"
    assert entities["DisplayedRoomTemp"].meta.state_class == "measurement"


# Intent: the raw room temperature (`21.75;ok`) gets an enabled sensor entity.
# Why: issue #281 - an unmapped multi-field value is never exposed, so the measured room temperature had no entity.
def test_issue281_e7c_room_temperature_is_exposed() -> None:
    room = _e7c_entities(ISSUE281_FIXTURE)["RoomTemp"]

    assert room.meta.entity_type in ("", "sensor")
    assert room.enabled_by_default is True


# Intent: the captured room-temperature telegram reaches the Home Assistant sensor as a number.
# Why: the register includes a sensor-status field, which must not make its temperature unknown.
async def test_issue281_room_temperature_reaches_sensor() -> None:
    lines = load_find_lines(ISSUE281_FIXTURE)
    graph = DISCOVERY.DiscoveryService.build_device_graph(lines)
    with tempfile.TemporaryDirectory() as tmpdir:
        entry = tc._entry()
        coordinator = tc.VaillantCoordinator(tc._hass(tmpdir), entry)
        coordinator.ebus = MagicMock(spec=tc.EbusService)
        coordinator.ebus.is_connected = True
        coordinator.ebus.find_registers = AsyncMock(return_value=lines)
        coordinator.ebus.read_register = AsyncMock(return_value=None)
        coordinator.ebus.define_register = AsyncMock(return_value="done")
        coordinator._cache_seeded = coordinator._ebusd_connected = True
        coordinator._fallback_read = AsyncMock()
        await coordinator._apply_discovery_graph(graph, "initial")
        coordinator.data = await coordinator._async_update_data()
        description = next(e for e in coordinator.entities if e.circuit == "e7c" and e.name == "RoomTemp")
        sensor = sys.modules["vaillant_ebus.sensor"].EbusdSensor(coordinator, description, "test_e7c", entry)

        assert coordinator.data["ebusd"]["e7c.RoomTemp.value"] == "21.75"
        assert sensor.native_value == 21.75


# Intent: the E7C on/off settings stay read-only binary sensors with a name.
# Why: no write of the E7C has been verified by the integration yet; a map row must not turn them into controls.
def test_issue281_e7c_switches_stay_read_only() -> None:
    entities = _e7c_entities(ISSUE281_FIXTURE)

    for name in ("HeatingEnable", "HeatingScheduleEnable", "HeatingOverrideEnable", "VacationEnable"):
        assert entities[name].meta.entity_type == "binary_sensor", name
        assert entities[name].meta.writable is False, name


# Intent: the E7C values are re-read on the energy interval, and not on every poll.
# Why: issue #281 - they are plain `r` in `15.e7c.csv`; the displayed room temperature stood still for four days.
def test_issue281_e7c_values_are_re_read() -> None:
    graph = _graph(ISSUE281_FIXTURE)

    every_poll = set(REREAD.plan_rereads(graph, {}, include_energy=False))
    energy = set(REREAD.plan_rereads(graph, {}, include_energy=True))

    for name in ("RoomTemp", "DisplayedRoomTemp", "HeatingTempSet", "HeatingEnable"):
        assert ("e7c", name) in energy - every_poll, name


# Intent: a system without an E7C gets no E7C entity and no E7C read.
# Why: the map rows and the re-read rule are additive; they must stay silent where the register is absent.
def test_issue281_no_e7c_without_e7c_on_the_bus() -> None:
    graph = _graph(NO_E7C_FIXTURE)

    assert "e7c" not in graph.nodes
    assert not _e7c_entities(NO_E7C_FIXTURE)
    assert not [read for read in REREAD.plan_rereads(graph, {}, include_energy=True) if read[0].casefold() == "e7c"]

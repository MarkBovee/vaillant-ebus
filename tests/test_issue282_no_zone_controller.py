"""Issue #282: on a bus without a zone controller, the dead Zone 1 rows and the empty controller device are offered."""

from __future__ import annotations

import sys
import tempfile
import types
from unittest.mock import AsyncMock, MagicMock

from tests import test_coordinator as tc
from tests.fake_ebusd import load_find_lines

cleanup = sys.modules["vaillant_ebus.cleanup"]
EbusService = sys.modules["vaillant_ebus.backend.ebus_service"].EbusService
VaillantCoordinator = sys.modules["vaillant_ebus.coordinator"].VaillantCoordinator

ENTRY_ID = "entry-1"
E7C_FIXTURE = "community/bai_e7c00_issue281_2026-12-08_222917_discovery.yaml"
VRC700_FIXTURE = "community/vrc700_issue217_2026-11-03_122414_discovery.yaml"
# The reporter's leftover rows: the Zone 1 flow range and away mode switch of an earlier release.
ROWS = {
    f"{ENTRY_ID}_climate_flow_temp_range": ("climate.zone_1_flow_temperature_range", "dev-zone1"),
    f"{ENTRY_ID}_away_mode": ("switch.zone_1_away_mode", "dev-zone1"),
}


# Intent: A registry row in the live shape that points to `device_id`.
# Why: the tests in this file share it.
def _row(unique_id: str, entity_id: str, device_id: str) -> types.SimpleNamespace:
    return types.SimpleNamespace(
        entity_id=entity_id,
        unique_id=unique_id,
        platform="vaillant_ebus",
        config_entry_id=ENTRY_ID,
        device_id=device_id,
        disabled_by=None,
        hidden_by=None,
        name=None,
        icon=None,
        area_id=None,
        labels=set(),
        aliases=[],
        options={},
    )


# Intent: A device of this entry registered under `circuit`.
# Why: the tests in this file share it.
def _device(device_id: str, circuit: str, name: str) -> types.SimpleNamespace:
    return types.SimpleNamespace(
        id=device_id,
        identifiers={("vaillant_ebus", circuit)},
        config_entries={ENTRY_ID},
        name=name,
        name_by_user=None,
        labels=set(),
        area_id=None,
        disabled_by=None,
    )


# Intent: Run discovery of a capture on a coordinator whose registry holds the leftover rows, and report.
# Why: the tests in this file share it.
async def _report(fixture: str):
    from homeassistant.helpers import entity_registry

    rows = {entity_id: _row(unique_id, entity_id, device) for unique_id, (entity_id, device) in ROWS.items()}
    registry = MagicMock()
    registry.entities = MagicMock()
    registry.entities.values.side_effect = lambda: list(rows.values())
    registry.entities.items.side_effect = lambda: list(rows.items())
    registry.entities.get_entries_for_config_entry_id.side_effect = lambda _id: list(rows.values())
    registry.async_update_entity = MagicMock()
    entity_registry.async_get = MagicMock(return_value=registry)
    with tempfile.TemporaryDirectory() as tmpdir:
        entry = tc._entry()
        entry.entry_id = ENTRY_ID
        entry.options = {}
        coordinator = VaillantCoordinator(tc._hass(tmpdir), entry)
        coordinator.ebus = MagicMock(spec=EbusService)
        coordinator.ebus.is_connected = True
        coordinator.ebus.get_info = AsyncMock(return_value={"scan": "finished"})
        coordinator.ebus.read_register = AsyncMock(return_value=None)
        coordinator._ebusd_connected = True
        graph = tc.DISCOVERY.DiscoveryService.build_device_graph(load_find_lines(fixture))
        await coordinator._apply_discovery_graph(graph, "initial")
        restored = types.SimpleNamespace(state="unavailable", attributes={"restored": True})
        devices = [_device("dev-zone1", "z1", "Zone 1"), _device("dev-ctl", "ctlv2", "Vaillant sensoCOMFORT Control")]
        states = MagicMock()
        states.get = MagicMock(return_value=restored)
        return cleanup.stale_report(registry, states, ENTRY_ID, "vaillant_ebus", coordinator, devices)


# Intent: on the boiler + E7C capture the Zone 1 rows are offered as removable orphans and the empty controller device
#         is listed; nothing is removed by building the report.
# Why: issue #282 - only a controller can declare a zone unused, so with no zone controller the rows stayed for ever.
async def test_issue282_zone_rows_are_offered_without_a_zone_controller() -> None:
    report = await _report(E7C_FIXTURE)

    assert {orphan.entity_id for orphan in report.orphans} >= {
        "climate.zone_1_flow_temperature_range",
        "switch.zone_1_away_mode",
    }
    assert "dev-ctl" in {device.device_id for device in report.empty_devices}
    assert report.has_work


# Intent: with a zone controller on the bus, the restored Zone 1 flow range is not an automatic orphan.
# Why: issue #192 - a short read error must never get a real zone's controls offered as stale.
async def test_issue282_zone_rows_stay_with_a_zone_controller() -> None:
    report = await _report(VRC700_FIXTURE)

    assert "climate.zone_1_flow_temperature_range" not in {orphan.entity_id for orphan in report.orphans}

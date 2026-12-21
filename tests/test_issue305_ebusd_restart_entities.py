"""Issue #305: after an ebusd restart, registers ebusd still lists without a value keep their entities."""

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

FIXTURE = "community/vrc700_issue217_2026-11-03_122414_discovery.yaml"
ENTRY_ID = "entry-1"
# The reporter's rows (VRC 700 as circuit `700`) with the platform each had before the restart.
ROWS = {
    "ebusd_700_time": "sensor.controller_time",
    "ebusd_700_pumpadditionaltime": "sensor.pumpadditionaltime",
    "ebusd_700_globalsystemoff": "binary_sensor.globalsystemoff",
    "ebusd_700_prfuelsumhc": "sensor.fuel_consumption_heating",
    "ebusd_hmu_datetime_outsidetemp": "sensor.outside_temperature_date_time_message",
}


# Intent: A registry row in the live shape (no user name, icon, area, labels or options).
# Why: the tests in this file share it.
def _row(unique_id: str, entity_id: str) -> types.SimpleNamespace:
    return types.SimpleNamespace(
        entity_id=entity_id,
        unique_id=f"{ENTRY_ID}_{unique_id}",
        platform="vaillant_ebus",
        config_entry_id=ENTRY_ID,
        device_id=None,
        disabled_by=None,
        hidden_by=None,
        name=None,
        icon=None,
        area_id=None,
        labels=set(),
        aliases=[],
        options={},
    )


# Intent: The capture's find lines after an ebusd restart: the four controller registers read `no data stored` (as
#         in the capture itself) and `hmu DateTime` lists its value.
# Why: the tests in this file share it.
def _find_lines() -> list[str]:
    return load_find_lines(FIXTURE)


# Intent: Build a coordinator whose registry holds the reporter's rows; every `async_update_entity` call is recorded.
# Why: the tests in this file share it.
def _coordinator(tmpdir: str) -> tuple[VaillantCoordinator, MagicMock]:
    from homeassistant.helpers import device_registry, entity_registry

    rows = {entity_id: _row(unique_id, entity_id) for unique_id, entity_id in ROWS.items()}
    registry = MagicMock()
    registry.entities = MagicMock()
    registry.entities.values.side_effect = lambda: list(rows.values())
    registry.entities.items.side_effect = lambda: list(rows.items())
    registry.entities.get_entries_for_config_entry_id.side_effect = lambda _id: list(rows.values())
    registry.async_update_entity = MagicMock()
    entity_registry.async_get = MagicMock(return_value=registry)
    device_registry.async_entries_for_config_entry = MagicMock(return_value=[])
    entry = tc._entry()
    entry.entry_id = ENTRY_ID
    entry.options = {}
    coordinator = VaillantCoordinator(tc._hass(tmpdir), entry)
    coordinator.ebus = MagicMock(spec=EbusService)
    coordinator.ebus.is_connected = True
    coordinator.ebus.get_info = AsyncMock(return_value={"scan": "finished"})
    coordinator.ebus.read_register = AsyncMock(return_value=None)
    coordinator._ebusd_connected = True
    return coordinator, registry


# Intent: from the find lines on, the reporter's live rows keep an entity, none is disabled, and the stale-entity
#         repair offers none of them, even with restored placeholder states.
# Why: issue #305 - after an ebusd restart these registers read `no data stored`; 1.18.4 dropped their entities
#      (they are never read by the integration), and the repair listed the live rows for removal.
async def test_issue305_listed_registers_without_data_keep_their_entities() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator, registry = _coordinator(tmpdir)
        graph = tc.DISCOVERY.DiscoveryService.build_device_graph(_find_lines())
        for key in ("700.Time", "700.PumpAdditionalTime", "700.GlobalSystemOff", "700.PrFuelSumHc"):
            assert key in graph.placeholder_registers and key not in graph.raw_registers

        await coordinator._apply_discovery_graph(graph, "initial")
        coordinator.disable_no_data_entities()

        generated = {entity.unique_id: entity for entity in coordinator.entities}
        for unique_id, entity_id in ROWS.items():
            assert unique_id in generated, unique_id
            assert generated[unique_id].entity_type == entity_id.partition(".")[0], unique_id
        disabled = [call.args[0] for call in registry.async_update_entity.call_args_list]
        assert not set(disabled) & set(ROWS.values())

        # The controller rows still show restored placeholders (no value since the restart); DateTime has a value.
        restored = types.SimpleNamespace(state="unavailable", attributes={"restored": True})
        live = types.SimpleNamespace(state="6.25", attributes={})
        coordinator.hass.states.get = MagicMock(
            side_effect=lambda entity_id: live if "date_time" in entity_id else restored
        )
        report = cleanup.stale_report(registry, coordinator.hass.states, ENTRY_ID, "vaillant_ebus", coordinator)
        assert report is not None
        assert not {orphan.entity_id for orphan in report.orphans} & set(ROWS.values())


# Intent: a register that ebusd no longer lists at all is still offered when its row is a restored placeholder.
# Why: the guard covers messages ebusd still defines; a real leftover must stay removable.
async def test_issue305_absent_register_row_is_still_offered() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator, registry = _coordinator(tmpdir)
        lines = [line for line in _find_lines() if not line.startswith("700 PumpAdditionalTime")]
        graph = tc.DISCOVERY.DiscoveryService.build_device_graph(lines)

        await coordinator._apply_discovery_graph(graph, "initial")

        assert "ebusd_700_pumpadditionaltime" not in {entity.unique_id for entity in coordinator.entities}
        coordinator.hass.states.get = MagicMock(
            return_value=types.SimpleNamespace(state="unavailable", attributes={"restored": True})
        )
        report = cleanup.stale_report(registry, coordinator.hass.states, ENTRY_ID, "vaillant_ebus", coordinator)
        assert "sensor.pumpadditionaltime" in {orphan.entity_id for orphan in report.orphans}


# Intent: a register without a registry row and without data still gets no entity of its own.
# Why: the exception is for existing entities only; ebusd's many empty messages must not create new ones.
async def test_issue305_no_new_entity_without_a_row() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator, _registry = _coordinator(tmpdir)
        graph = tc.DISCOVERY.DiscoveryService.build_device_graph(_find_lines())

        await coordinator._apply_discovery_graph(graph, "initial")

        assert "ebusd_700_pumpadditionaltime" in {entity.unique_id for entity in coordinator.entities}
        assert "ebusd_700_prfuelsumhwc" not in {entity.unique_id for entity in coordinator.entities}

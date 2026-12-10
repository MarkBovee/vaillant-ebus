"""VRC 700 hybrid settings reported in issue #280."""

from __future__ import annotations

import struct
import sys
import tempfile
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from tests import _component_loader  # noqa: F401
from tests import test_coordinator as tc
from tests.fake_ebusd import load_find_lines

DISCOVERY = sys.modules["vaillant_ebus.backend.discovery_service"]
RUNTIME = sys.modules["vaillant_ebus.backend.runtime_definitions"]
FACTORY = sys.modules["vaillant_ebus.backend.entity_factory"]
REREAD = sys.modules["vaillant_ebus.backend.reread_plan"]

FIXTURE = "community/vrc700_issue217_2026-11-03_122414_discovery.yaml"
# Issue #280 reports these read replies on the same system as the full #217 dump.
REPLIES = {
    "HybridManager": ("0f", "0603000f000100", "bivalence"),
    "HcAlternativePoint": ("22", "080300220000000040", "2"),
    "HcBivalencePoint": ("23", "080300230000000000", "0.0"),
    "BackupBoiler": ("24", "06030024000100", "heat"),
    "HcEmergencyTemp": ("26", "08030026000000c841", "25"),
}


# Build the reported controller graph with optional reporter-observed values.
def _graph(extra: list[str] | None = None):
    return DISCOVERY.DiscoveryService.build_device_graph(load_find_lines(FIXTURE) + (extra or []))


# Select only the hybrid definitions under test.
def _hybrid_definitions(graph) -> dict[str, str]:
    return {key.split(".", 1)[1]: definition for key, definition in RUNTIME.build_hybrid_temporary_reads(graph).items()}


# Generate descriptions for values that came from temporary reads rather than native ebusd messages.
def _temporary_entities(graph, overrides=None):
    keys = frozenset(f"700.{name}".casefold() for name in REPLIES)
    return FACTORY.EntityFactoryService().generate(graph, overrides, temporary_keys=keys)


# Intent: the five reporter responses have the stated B524 echo, length and numerical values.
# Why: the capture only establishes the hardware identity; the replies are separate reported evidence.
def test_issue280_reported_replies_decode() -> None:
    excerpt = (Path(__file__).parent / "fixtures" / "community" / "vrc700_issue280_reported_replies.txt").read_text(
        encoding="utf-8"
    )
    reported = {}
    for line in excerpt.splitlines():
        if " -> " in line:
            request, answer = line.split(" -> ", 1)
            reported[request] = answer.split("(", 1)[0].replace(" ", "")
    for name, (ident, raw, expected) in REPLIES.items():
        assert reported[f"15b5240602000000{ident}00"] == raw
        reply = bytes.fromhex(raw)
        assert reply[0] == len(reply) - 1
        assert reply[1:5] == bytes.fromhex(f"0300{ident}00")
        if name in {"HybridManager", "BackupBoiler"}:
            assert reply[5] == 1
        else:
            assert struct.unpack("<f", reply[5:9])[0] == float(expected)


# Intent: the actual scan receives only the five reported read definitions with the same request IDs.
# Why: the payload must omit the telegram length byte and must remain stable after rediscovery.
def test_issue280_definitions_are_read_only_and_survive_rediscovery() -> None:
    graph = _graph()
    assert graph.nodes["700"].scan_type == "70000"
    assert any("SOL00;0614;6903" in line for line in load_find_lines(FIXTURE))
    definitions = _hybrid_definitions(graph)
    persistent = RUNTIME.build_runtime_defines(graph, datetime(2026, 12, 8))
    assert not {definition.split(",")[2] for definition in persistent} & REPLIES.keys()
    excerpt_definitions = (
        (Path(__file__).parent / "fixtures" / "community" / "vrc700_issue280_reported_replies.txt")
        .read_text(encoding="utf-8")
        .splitlines()
    )
    assert set(definitions) == set(REPLIES)
    for name, (ident, _, _) in REPLIES.items():
        parts = definitions[name].split(",")
        assert parts[:8] == ["r", "700", name, name, "31", "15", "B524", f"02000000{ident}00"]
        assert definitions[name] in excerpt_definitions

    next_graph = _graph([f"700 {name} = no data stored" for name in REPLIES])
    assert _hybrid_definitions(next_graph) == definitions


# Intent: temporary reads are limited to the reported firmware and never enter the persistent re-read table.
# Why: reads on unsupported buses and replacing a native ebusd definition are both unsafe.
def test_issue280_reread_is_profile_scoped() -> None:
    graph = _graph()
    definitions = _hybrid_definitions(graph)
    runtime = {f"r.700.{name}": definition for name, definition in definitions.items()}
    reads = set(REREAD.plan_rereads(graph, runtime, include_energy=True))
    every_poll = set(REREAD.plan_rereads(graph, runtime, include_energy=False))
    assert not {("700", name) for name in REPLIES} & (reads | every_poll)

    lines = [line.replace("70000;0614;6903", "70000;0615;6903") for line in load_find_lines(FIXTURE)]
    other = DISCOVERY.DiscoveryService.build_device_graph(lines)
    assert _hybrid_definitions(other) == {}
    conflicting = _graph(["scan.15  = Vaillant;70000;0615;6903"])
    assert _hybrid_definitions(conflicting) == {}
    stale = replace(graph, scan_identities=conflicting.scan_identities)
    assert _hybrid_definitions(stale) == {}
    assert _hybrid_definitions(replace(graph, scan_identities=())) == {}
    lines = [line.replace("70000;0614;6903", "70000;0614;6904") for line in load_find_lines(FIXTURE)]
    assert _hybrid_definitions(DISCOVERY.DiscoveryService.build_device_graph(lines)) == {}
    lines = [line.replace("scan.15 ", "scan.16 ") for line in load_find_lines(FIXTURE)]
    assert _hybrid_definitions(DISCOVERY.DiscoveryService.build_device_graph(lines)) == {}


# Intent: five sensor descriptions use stable IDs, start disabled and accept explicit YAML opt-in.
# Why: the decoded meanings are strong assumptions and must not create duplicates or writable controls.
def test_issue280_entities_are_read_only_and_disabled() -> None:
    graph = _graph([f"700 {name} = {value}" for name, (_, _, value) in REPLIES.items()])
    entities = [entity for entity in _temporary_entities(graph) if entity.circuit == "700" and entity.name in REPLIES]
    assert len(entities) == 5
    assert len({entity.unique_id for entity in entities}) == 5
    for entity in entities:
        assert entity.unique_id == f"ebusd-temporary_700_{entity.name.lower()}"
        assert entity.unique_id != FACTORY.description_unique_id("700", f"temporary_{entity.name}")
        assert entity.enabled_by_default is False
        assert entity.meta.writable is False

    enabled = _temporary_entities(graph, {"700.HybridManager": {"enabled": True}})
    hybrid = next(entity for entity in enabled if entity.circuit == "700" and entity.name == "HybridManager")
    assert hybrid.enabled_by_default


# Intent: an existing BASV3 BackupBoiler keeps its original platform and category.
# Why: shared ctlv2 metadata must not change unrelated controllers when adding the VRC 700 setting.
def test_issue280_existing_controller_metadata_is_unchanged() -> None:
    graph = DISCOVERY.DiscoveryService.build_device_graph(
        load_find_lines("community/basv3_issue31_2026-09-17_203723_discovery.yaml")
    )
    entity = next(
        entity
        for entity in FACTORY.EntityFactoryService().generate(graph)
        if entity.circuit == "basv3" and entity.name == "BackupBoiler"
    )
    assert entity.entity_type == "binary_sensor"
    assert not entity.meta.entity_category


# Intent: missing replies do not create available hybrid settings.
# Why: the full capture predates the definitions and never contains the reported measurements.
def test_issue280_missing_values_are_not_exposed() -> None:
    entities = FACTORY.EntityFactoryService().generate(_graph())
    assert not [entity for entity in entities if entity.circuit == "700" and entity.name in REPLIES]


# Intent: live data does not turn a strong-assumption entity on behind the user's back.
# Why: registry reconciliation must preserve the disabled default while still honoring an explicit opt-in.
async def test_issue280_registry_keeps_strong_assumption_disabled(monkeypatch) -> None:
    from homeassistant.helpers import entity_registry

    graph = _graph(["700 HybridManager = bivalence"])
    registry = MagicMock()
    registry.entities = {
        "sensor.hybrid": SimpleNamespace(
            unique_id="ebusd-temporary_700_hybridmanager", config_entry_id="entry-1", disabled_by="integration"
        )
    }
    monkeypatch.setattr(entity_registry, "async_get", MagicMock(return_value=registry))
    with tempfile.TemporaryDirectory() as tmpdir:
        entry = tc._entry()
        entry.entry_id = "entry-1"
        coordinator = tc.VaillantCoordinator(tc._hass(tmpdir), entry)
        coordinator._graph = graph
        assert await coordinator._enable_registry_entities(["700.HybridManager"], _temporary_entities(graph)) == []
        registry.async_update_entity.assert_not_called()
        opted_in = _temporary_entities(graph, {"700.HybridManager": {"enabled": True}})
        assert await coordinator._enable_registry_entities(["700.HybridManager"], opted_in) == ["sensor.hybrid"]


# Intent: conflicting rediscovery does not change the platform or enable a previously disabled hybrid entity.
# Why: stale runtime definitions can remain listed while the scan no longer authorizes the profile.
async def test_issue280_conflicting_scan_preserves_disabled_sensor(monkeypatch) -> None:
    from homeassistant.helpers import entity_registry

    graph = _graph()
    conflicting = sys.modules["vaillant_ebus.backend.graph_merge"].merge_device_graphs(
        graph, _graph(["scan.15  = Vaillant;70000;0615;6903"])
    )
    registry = MagicMock()
    registry.entities = {
        "sensor.backup": SimpleNamespace(
            unique_id="ebusd-temporary_700_backupboiler", config_entry_id="entry-1", disabled_by="integration"
        )
    }
    monkeypatch.setattr(entity_registry, "async_get", MagicMock(return_value=registry))
    with tempfile.TemporaryDirectory() as tmpdir:
        entry = tc._entry()
        entry.entry_id = "entry-1"
        coordinator = tc.VaillantCoordinator(tc._hass(tmpdir), entry)
        coordinator.ebus = MagicMock(spec=tc.EbusService)
        coordinator.ebus.is_connected = True
        coordinator._ebusd_connected = True
        coordinator._graph = graph
        coordinator._temporary_values["700.BackupBoiler"] = "off"
        coordinator.entities = coordinator._generate_entities(graph, {})
        original = next(entity for entity in coordinator.entities if entity.name == "BackupBoiler")
        coordinator._graph = conflicting
        entities = coordinator._generate_entities(conflicting, {})
        matches = [entity for entity in entities if entity.circuit == "700" and entity.name == "BackupBoiler"]
        assert matches == []
        assert original.entity_type == "sensor"
        assert original.enabled_by_default is False
        assert coordinator.temporary_register_value("700", "BackupBoiler") is None
        assert await coordinator._enable_registry_entities(["700.BackupBoiler"], entities) == []
        registry.async_update_entity.assert_not_called()


# Intent: existing ebusd definitions are never replaced by the hybrid settings.
# Why: native definitions can share either a name or message ID with the reporter's definitions.
async def test_issue280_native_definition_is_not_replaced() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = tc.VaillantCoordinator(tc._hass(tmpdir), tc._entry())
        coordinator._graph = _graph()
        coordinator.ebus = MagicMock(spec=tc.EbusService)
        coordinator.ebus.is_connected = True
        replaced = []

        async def define(definition: str, *, replace: bool = True) -> str:
            name = definition.split(",")[2]
            if name == "BackupBoiler":
                if replace:
                    replaced.append(name)
                    return "done"
                return "ERR: duplicate ID"
            return "done"

        coordinator.ebus.define_register = AsyncMock(side_effect=define)
        await coordinator._define_custom_registers()
        assert replaced == []
        assert "r.700.BackupBoiler" not in coordinator._runtime_definitions


# Intent: a definition resend also leaves native hybrid messages untouched.
# Why: an ebusd restart may load a native message before the integration notices a lost definition.
async def test_issue280_resend_does_not_replace_native_definition() -> None:
    graph = _graph()
    definition = _hybrid_definitions(graph)["BackupBoiler"]
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = tc.VaillantCoordinator(tc._hass(tmpdir), tc._entry())
        coordinator.ebus = MagicMock(spec=tc.EbusService)
        coordinator.ebus.is_connected = True
        replaced = []

        async def define(sent: str, *, replace: bool = True) -> str:
            if replace:
                replaced.append(sent)
                return "done"
            return "ERR: duplicate ID"

        coordinator.ebus.define_register = AsyncMock(side_effect=define)
        coordinator._async_bus_scan_settled = AsyncMock(return_value=True)
        coordinator._runtime_definitions = {"r.700.BackupBoiler": definition}
        coordinator._listed_definitions = {"700.backupboiler"}
        await coordinator._resend_lost_definitions([])
        assert replaced == []


# Intent: an existing native name is not replaced or read through the temporary definition.
# Why: native data must not be reinterpreted as a VRC 700 strong-assumption value.
async def test_issue280_temporary_reads_leave_native_name_untouched() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = tc.VaillantCoordinator(tc._hass(tmpdir), tc._entry())
        coordinator._graph = _graph(["700 BackupBoiler = off"])
        coordinator._ebusd_connected = True
        coordinator.ebus = MagicMock(spec=tc.EbusService)
        coordinator.ebus.is_connected = True
        coordinator._async_bus_scan_settled = AsyncMock(return_value=True)
        coordinator.ebus.read_temporary_definition = AsyncMock(return_value="2")
        coordinator._temporary_values["700.BackupBoiler"] = "heat"
        coordinator._async_load_yaml_overrides = AsyncMock(return_value={})
        await coordinator._read_temporary_settings()
        names = {call.args[0].split(",")[2] for call in coordinator.ebus.read_temporary_definition.await_args_list}
        assert names == set(REPLIES) - {"BackupBoiler"}
        assert "700.BackupBoiler" not in coordinator._temporary_values
        assert coordinator._graph.raw_registers["700.BackupBoiler"] == "off"
        assert not any(entity.temporary and entity.name == "BackupBoiler" for entity in coordinator.entities)


# Intent: each temporary read is rate-limited and a failed subsequent read clears the displayed value.
# Why: direct definitions bypass ebusd's cache and must not freeze a value when the device stops answering.
async def test_issue280_temporary_reads_are_limited_and_clear_errors() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = tc.VaillantCoordinator(tc._hass(tmpdir), tc._entry())
        coordinator._graph = _graph()
        coordinator._ebusd_connected = True
        coordinator.ebus = MagicMock(spec=tc.EbusService)
        coordinator.ebus.is_connected = True
        coordinator.ebus.read_temporary_definition = AsyncMock(return_value="2")
        coordinator._async_bus_scan_settled = AsyncMock(return_value=True)
        coordinator._async_load_yaml_overrides = AsyncMock(return_value={})
        await coordinator._read_temporary_settings()
        assert coordinator.ebus.read_temporary_definition.await_count == 5
        await coordinator._read_temporary_settings()
        assert coordinator.ebus.read_temporary_definition.await_count == 5
        coordinator._temporary_last_read.clear()
        coordinator.ebus.read_temporary_definition.return_value = "ERR: no data stored"
        await coordinator._read_temporary_settings()
        assert coordinator._temporary_values == {}
        assert coordinator.temporary_register_value("700", "BackupBoiler") is None


# Intent: missing scan identity or a paused bus guard prevents all temporary active reads.
# Why: old cached owner information must not authorize traffic on an unknown or failing bus.
@pytest.mark.parametrize("reason", ["missing_scan", "guard_paused", "unusable_find", "scan_unsettled"])
async def test_issue280_temporary_reads_fail_closed(reason: str) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = tc.VaillantCoordinator(tc._hass(tmpdir), tc._entry())
        graph = _graph()
        coordinator._graph = replace(graph, scan_identities=()) if reason == "missing_scan" else graph
        coordinator._ebusd_connected = True
        coordinator.ebus = MagicMock(spec=tc.EbusService)
        coordinator.ebus.is_connected = True
        coordinator.ebus.last_find_usable = reason != "unusable_find"
        coordinator.ebus.read_temporary_definition = AsyncMock()
        coordinator._temporary_values["700.BackupBoiler"] = "heat"
        coordinator._async_bus_scan_settled = AsyncMock(return_value=reason != "scan_unsettled")
        if reason == "guard_paused":
            coordinator._bus_guard.allow = MagicMock(return_value=False)
        await coordinator._read_temporary_settings()
        coordinator.ebus.read_temporary_definition.assert_not_awaited()
        assert coordinator._temporary_values == {}


# Intent: a temporary-read transport failure clears every temporary value and propagates to the reconnect path.
# Why: one failed direct read must not leave stale hybrid measurements from earlier bus replies available.
async def test_issue280_temporary_read_transport_failure_clears_all_values() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = tc.VaillantCoordinator(tc._hass(tmpdir), tc._entry())
        coordinator._graph = _graph()
        coordinator._ebusd_connected = True
        coordinator.ebus = MagicMock(spec=tc.EbusService)
        coordinator.ebus.is_connected = True
        coordinator._async_bus_scan_settled = AsyncMock(return_value=True)
        coordinator.ebus.read_temporary_definition = AsyncMock(side_effect=ConnectionError("lost"))
        coordinator._temporary_values["700.BackupBoiler"] = "heat"
        coordinator._temporary_values["700.HybridManager"] = "bivalence"

        with pytest.raises(ConnectionError):
            await coordinator._read_temporary_settings()

        assert coordinator._temporary_values == {}


# Intent: a scan that changes during an in-flight temporary read cannot publish the returned value.
# Why: the old graph is not authority for data received after its hardware identity becomes ambiguous.
async def test_issue280_scan_changes_during_temporary_read() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = tc.VaillantCoordinator(tc._hass(tmpdir), tc._entry())
        graph = _graph()
        coordinator._graph = graph
        coordinator._ebusd_connected = True
        coordinator.ebus = MagicMock(spec=tc.EbusService)
        coordinator.ebus.is_connected = True
        coordinator._async_bus_scan_settled = AsyncMock(return_value=True)

        async def change_scan(_definition: str, **_kwargs) -> str:
            coordinator._graph = replace(graph, scan_identities=())
            return "2"

        coordinator.ebus.read_temporary_definition = AsyncMock(side_effect=change_scan)
        await coordinator._read_temporary_settings()
        assert coordinator.ebus.read_temporary_definition.await_count == 1
        assert coordinator._temporary_values == {}
        assert coordinator.temporary_register_value("700", "BackupBoiler") is None


# Intent: an uncertain scan clears temporary values even if a valid scan returns before the next energy poll.
# Why: recovered identity must not resurrect a measurement from before the interruption.
async def test_issue280_scan_recovery_does_not_restore_stale_value() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = tc.VaillantCoordinator(tc._hass(tmpdir), tc._entry())
        coordinator._graph = _graph()
        coordinator._ebusd_connected = True
        coordinator.ebus = MagicMock(spec=tc.EbusService)
        coordinator.ebus.is_connected = True
        coordinator._temporary_values["700.BackupBoiler"] = "heat"
        lines = load_find_lines(FIXTURE)
        await coordinator._refresh_graph_from_usable_find(lines + ["scan.15  = Vaillant;70000;0615;6903"])
        await coordinator._refresh_graph_from_usable_find(lines)
        assert coordinator._temporary_values == {}
        assert coordinator.temporary_register_value("700", "BackupBoiler") is None


# Intent: the reporter's decoded values reach read-only sensors through discovery and the coordinator.
# Why: testing a decoder or a filled coordinator alone would not prove the values survive the real data path.
@pytest.mark.parametrize(
    ("alternative", "backup", "expected_alternative", "expected_backup"),
    [("2", "heat", "2", "heat"), ("2", "off", "2", "off"), ("-21", "4", "off", "4"), ("-21.0", "4", "off", "4")],
)
async def test_issue280_values_reach_sensors(
    alternative: str, backup: str, expected_alternative: str, expected_backup: str
) -> None:
    values = {name: value for name, (_, _, value) in REPLIES.items()}
    values.update(HcAlternativePoint=alternative, BackupBoiler=backup)
    lines = load_find_lines(FIXTURE)
    graph = DISCOVERY.DiscoveryService.build_device_graph(lines)
    with tempfile.TemporaryDirectory() as tmpdir:
        entry = tc._entry()
        coordinator = tc.VaillantCoordinator(tc._hass(tmpdir), entry)
        coordinator.ebus = MagicMock(spec=tc.EbusService)
        coordinator.ebus.is_connected = True
        coordinator.ebus.find_registers = AsyncMock(return_value=lines)
        coordinator.ebus.read_register = AsyncMock(return_value=None)
        coordinator.ebus.define_register = AsyncMock(return_value="done")
        coordinator.ebus.read_temporary_definition = AsyncMock(
            side_effect=lambda definition, **_: values[definition.split(",")[2]]
        )
        coordinator._cache_seeded = coordinator._ebusd_connected = True
        coordinator._async_bus_scan_settled = AsyncMock(return_value=True)
        coordinator._define_custom_registers = AsyncMock()
        coordinator._resend_lost_definitions = AsyncMock()
        await coordinator._apply_discovery_graph(graph, "initial")
        coordinator.data = await coordinator._async_update_data()
        descriptions = {e.name: e for e in coordinator.entities if e.circuit == "700" and e.name in REPLIES}
        assert set(descriptions) == set(REPLIES)
        assert descriptions["BackupBoiler"].entity_type == "sensor"
        expected = {
            "HybridManager": "bivalence",
            "HcAlternativePoint": expected_alternative,
            "HcBivalencePoint": 0.0,
            "BackupBoiler": expected_backup,
            "HcEmergencyTemp": 25.0,
        }
        for name, value in expected.items():
            sensor = sys.modules["vaillant_ebus.sensor"].EbusdSensor(coordinator, descriptions[name], "test", entry)
            assert sensor.native_value == value

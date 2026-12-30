"""Unit tests for the climate platform — per-zone thermostat and flow range.

Uses the shared homeassistant mock scaffolding from tests._component_loader, so every
component test file reads one set of sys.modules entries.
"""

from __future__ import annotations

import sys
import tempfile
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from tests import test_coordinator as tc  # noqa: F401 — shared test helpers
from tests._component_loader import (  # loads the shared modules once
    HVACAction,
    HVACMode,
    MockHomeAssistantError,
)
from tests.fake_ebusd import load_find_lines

mock_homeassistant = sys.modules["homeassistant"]
const_module = sys.modules["vaillant_ebus.const"]
CLIMATE = sys.modules["vaillant_ebus.climate"]

from vaillant_ebus.backend.models import DeviceGraph, DeviceNode, DeviceType  # noqa: E402
from vaillant_ebus.climate import EbusdClimate, EbusdFlowTempRange  # noqa: E402
from vaillant_ebus.coordinator import VaillantCoordinator  # noqa: E402


def _entry(entry_id: str = "entry-1", options: dict | None = None) -> MagicMock:
    e = MagicMock()
    e.entry_id = entry_id
    e.options = options or {}
    e.data = {}
    return e


# Build a coordinator whose find-set contains raw and placeholder discovery keys.
def _coordinator(
    tmpdir: str, graph: DeviceGraph | None, data: dict | None = None, options: dict | None = None
) -> VaillantCoordinator:
    c = VaillantCoordinator(tc._hass(tmpdir), _entry(options=options))
    c._graph = graph
    c._ebusd_connected = graph is not None
    if graph is not None:
        # Mirrors _apply_discovery_graph: the find set marks discovery complete.
        c._last_find_keys = set(graph.raw_registers) | set(graph.placeholder_registers)
    c.ebus = MagicMock()
    c.ebus.version = "23.2"
    c.data = data or {"ebusd": {}}
    return c


# Two-zone graph on ctlv2 (mirrors the #75 multizone fixture). With full
# parity, the Z2 cooling/quick-veto registers are present as placeholders.
def _graph_two_zone(full_parity: bool = True) -> DeviceGraph:
    raw_registers = {
        "hmu.RunDataStatuscode": "standby",
        "ctlv2.Z1RoomTemp": "21.5",
        "ctlv2.Z1DayTemp": "22.0",
        "ctlv2.Z1OpMode": "day",
        "ctlv2.Z1ActualRoomTempDesired": "22.0",
        "ctlv2.Z2RoomTemp": "20.5",
        "ctlv2.Z2DayTemp": "21.0",
        "ctlv2.Z2OpMode": "auto",
        "ctlv2.Z2ActualRoomTempDesired": "21.0",
        "ctlv2.Hc1FlowTemp": "35.0",
        "ctlv2.Hc2FlowTemp": "30.0",
    }
    placeholders: set[str] = set()
    if full_parity:
        placeholders.update(
            {
                "ctlv2.Z1CoolingTemp",
                "ctlv2.Z1QuickVetoDuration",
                "ctlv2.Z1QuickVetoTemp",
                "ctlv2.Z1QuickVetoEndDate",
                "ctlv2.Z1QuickVetoEndTime",
                "ctlv2.Z1HolidayStartPeriod",
                "ctlv2.Z1HolidayEndPeriod",
                "ctlv2.Z1HolidayTemp",
                "ctlv2.Hc1MinFlowTempDesired",
                "ctlv2.Hc1MaxFlowTempDesired",
                "ctlv2.Z2CoolingTemp",
                "ctlv2.Z2QuickVetoDuration",
                "ctlv2.Z2QuickVetoTemp",
                "ctlv2.Z2QuickVetoEndDate",
                "ctlv2.Z2QuickVetoEndTime",
                "ctlv2.Z2HolidayStartPeriod",
                "ctlv2.Z2HolidayEndPeriod",
                "ctlv2.Z2HolidayTemp",
                "ctlv2.Hc2MinFlowTempDesired",
                "ctlv2.Hc2MaxFlowTempDesired",
                "ctlv2.ManualCoolingStartDate",
                "ctlv2.ManualCoolingEndDate",
                "ctlv2.HwcHolidayStartPeriod",
                "ctlv2.HwcHolidayEndPeriod",
            }
        )
    nodes = {
        "hmu": DeviceNode(
            circuit="hmu",
            device_type=DeviceType.HEAT_PUMP,
            registers=["hmu.RunDataStatuscode"],
            has_data=True,
            scan_type="HMU00",
        ),
        "ctlv2": DeviceNode(
            circuit="ctlv2",
            device_type=DeviceType.HEATING_CONTROLLER,
            registers=[],
            has_data=True,
            zone_circuits=["z1", "z2"],
            parent="hmu",
            scan_type="CTLV2",
        ),
        "z1": DeviceNode(
            circuit="z1",
            device_type=DeviceType.ZONE,
            registers=["ctlv2.Z1RoomTemp"],
            has_data=True,
            parent="ctlv2",
        ),
        "z2": DeviceNode(
            circuit="z2",
            device_type=DeviceType.ZONE,
            registers=["ctlv2.Z2RoomTemp"],
            has_data=True,
            parent="ctlv2",
        ),
    }
    return DeviceGraph(nodes=nodes, raw_registers=raw_registers, placeholder_registers=placeholders)


# Intent: climate reads tolerate lower-case register spellings from a find dump.
# Why: casing must not turn a valid discovered zone value into an unavailable state.
def test_lowercase_zone_register_lookup() -> None:
    coordinator = _coordinator(
        "/tmp",
        _graph_two_zone(),
        {"ebusd": {"ctlv2.z2roomtemp.value": "20.5"}},
    )

    assert EbusdClimate(coordinator, _entry(), "z2", "ctlv2").current_temperature == 20.5


# Single-zone graph: only z1 carries live data; z2 registers are placeholders.
def _graph_single_zone() -> DeviceGraph:
    graph = _graph_two_zone(full_parity=True)
    graph.nodes["z2"].has_data = False
    for name in ("Z2RoomTemp", "Z2DayTemp", "Z2OpMode", "Z2ActualRoomTempDesired"):
        graph.raw_registers.pop(f"ctlv2.{name}")
        graph.placeholder_registers.add(f"ctlv2.{name}")
    return graph


# Ghost-zone graph: every Z2 register exists but is unused — mapping "none" and
# no live core data — so z2 must NOT get a climate entity.
# Ghost zone: mapping "none", room temp sentinel, and only static set-point
# defaults on DayTemp/OpMode — exactly what ebusd reports on an unused zone.
# These defaults must NOT count as live data (regression: they used to make
# zone_is_valid accept the ghost zone).
def _graph_ghost_zone() -> DeviceGraph:
    graph = _graph_single_zone()
    graph.raw_registers["ctlv2.Z2RoomZoneMapping"] = "none"
    graph.raw_registers["ctlv2.Z2RoomTemp"] = "empty"
    graph.raw_registers["ctlv2.Z2DayTemp"] = "21.0"
    graph.raw_registers["ctlv2.Z2OpMode"] = "auto"
    graph.nodes["z2"].has_data = True
    return graph


# Real-but-idle graph: z2 has a real thermostat mapping but no live data yet,
# so the climate entity exists but reports unavailable values.
def _graph_idle_zone() -> DeviceGraph:
    graph = _graph_single_zone()
    graph.raw_registers["ctlv2.Z2RoomZoneMapping"] = "VR91_1"
    return graph


def _setup_data() -> dict:
    return {
        "ebusd": {
            "ctlv2.Z1RoomTemp.value": "21.5",
            "ctlv2.Z2RoomTemp.value": "20.5",
            "ctlv2.Hc2FlowTemp.value": "30.0",
        }
    }


# Intent: A two-zone discovery graph yields one thermostat and one flow-range
# entity per zone, each bound to its own device.
# Why: Pins per-zone entity creation and unique_id/device identity so a graph
# with z1 and z2 never collapses to one shared climate.
async def test_async_setup_entry_creates_per_zone_entities() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, _graph_two_zone(), _setup_data())
        hass = MagicMock()
        hass.data = {"vaillant_ebus": {"entry-1": coordinator}}
        added: list = []
        await CLIMATE.async_setup_entry(hass, _entry(), lambda entities: added.extend(entities))

        climates = [e for e in added if isinstance(e, EbusdClimate)]
        ranges = [e for e in added if isinstance(e, EbusdFlowTempRange)]
        assert len(climates) == 2
        assert len(ranges) == 2
        z1 = next(e for e in climates if e._attr_unique_id.endswith("_climate_z1"))
        z2 = next(e for e in climates if e._attr_unique_id.endswith("_climate_z2"))
        assert z1._attr_unique_id == "entry-1_climate_z1"
        assert z2._attr_unique_id == "entry-1_climate_z2"
        assert z1._attr_device_info["identifiers"] == {("vaillant_ebus", "entry-1_z1")}
        assert z2._attr_device_info["identifiers"] == {("vaillant_ebus", "entry-1_z2")}
        assert {r._attr_unique_id for r in ranges} == {
            "entry-1_climate_flow_temp_range",
            "entry-1_climate_flow_temp_range_z2",
        }


# Intent: a zone-2 thermostat reads its own Z2 registers, not Z1's.
# Why: prevents a per-zone entity from surfacing zone 1's room temperature when both zones share one controller circuit.
async def test_zone2_reads_own_registers() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, _graph_two_zone(), _setup_data())
        z2 = EbusdClimate(coordinator, _entry(), "z2", "ctlv2")
        z1 = EbusdClimate(coordinator, _entry(), "z1", "ctlv2")
        assert z2.current_temperature == 20.5
        assert z1.current_temperature == 21.5


# Intent: target-temperature writes follow mode semantics — time-controlled
# (auto) zones start a quick veto; manual/day zones write day temp directly.
# Why: guards the mypyllant-aligned quick-veto path so an auto-mode target
# change never overwrites the permanent day setpoint.
async def test_zone2_set_temperature_auto_starts_quick_veto() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(
            tmpdir,
            _graph_two_zone(),
            data={"ebusd": {"ctlv2.Z2OpMode.value": "auto"}},
        )
        coordinator.async_write_register = AsyncMock(return_value=True)
        z2 = EbusdClimate(coordinator, _entry(), "z2", "ctlv2")
        await z2.async_set_temperature(temperature=22.0)
        calls = [(c.args[0], c.args[1], c.args[2]) for c in coordinator.async_write_register.call_args_list]
        assert ("ctlv2", "Z2QuickVetoTemp", "22.0") in calls
        assert ("ctlv2", "Z2QuickVetoDuration", "3") in calls
        assert ("ctlv2", "Z2DayTemp", "22.0") not in calls


# Intent: In manual/day mode a target-temperature change writes the zone's DayTemp directly and starts no quick veto.
# Why: pins the mode-dependent write path so day mode keeps a permanent setpoint while auto mode uses quick veto.
async def test_zone1_set_temperature_day_writes_day_temp() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(
            tmpdir,
            _graph_two_zone(),
            data={"ebusd": {"ctlv2.Z1OpMode.value": "day"}},
        )
        coordinator.async_write_register = AsyncMock(return_value=True)
        z1 = EbusdClimate(coordinator, _entry(), "z1", "ctlv2")
        await z1.async_set_temperature(temperature=22.0)
        calls = [(c.args[0], c.args[1], c.args[2]) for c in coordinator.async_write_register.call_args_list]
        assert ("ctlv2", "Z1DayTemp", "22.0") in calls
        assert ("ctlv2", "Z1QuickVetoTemp", "22.0") not in calls


# Intent: an active device-side veto (survives restarts) reports BOOST and
# routes temperature changes to a temp-only quick-veto update.
# Why: ensures a veto already active on the device is recognised after a restart
# and a temp update reuses it without a new duration.
async def test_device_side_veto_reports_boost_and_updates_temp_only() -> None:
    from datetime import datetime, timedelta

    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%d.%m.%Y")
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(
            tmpdir,
            _graph_two_zone(),
            data={
                "ebusd": {
                    "ctlv2.Z2OpMode.value": "auto",
                    "ctlv2.Z2QuickVetoEndDate.value": tomorrow,
                    "ctlv2.Z2QuickVetoEndTime.value": "23:59:00",
                    "ctlv2.Z2QuickVetoTemp.value": "21.0",
                }
            },
        )
        coordinator.async_write_register = AsyncMock(return_value=True)
        z2 = EbusdClimate(coordinator, _entry(), "z2", "ctlv2")
        assert z2.preset_mode == "boost"
        await z2.async_set_temperature(temperature=24.0)
        writes = [(c.args[0], c.args[1]) for c in coordinator.async_write_register.call_args_list]
        assert ("ctlv2", "Z2QuickVetoTemp") in writes
        assert ("ctlv2", "Z2QuickVetoDuration") not in writes


# Intent: the idle sentinel end date (01.01.2019) must never read as BOOST;
# a temperature change then starts a fresh veto like any auto-mode zone.
# Why: prevents the idle veto sentinel date from being misread as an active
# boost, which would hide the target and block a fresh veto.
async def test_past_sentinel_end_date_reports_no_boost() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(
            tmpdir,
            _graph_two_zone(),
            data={
                "ebusd": {
                    "ctlv2.Z2OpMode.value": "auto",
                    "ctlv2.Z2QuickVetoEndDate.value": "01.01.2019",
                    "ctlv2.Z2QuickVetoTemp.value": "21.0",
                }
            },
        )
        coordinator.async_write_register = AsyncMock(return_value=True)
        z2 = EbusdClimate(coordinator, _entry(), "z2", "ctlv2")
        assert z2.preset_mode == "none"
        await z2.async_set_temperature(temperature=22.0)
        calls = [(c.args[0], c.args[1], c.args[2]) for c in coordinator.async_write_register.call_args_list]
        assert ("ctlv2", "Z2QuickVetoTemp", "22.0") in calls
        assert ("ctlv2", "Z2QuickVetoDuration", "3") in calls


# Intent: A holiday period starting tomorrow reads preset "none", while a period bracketing today reads "away".
# Why: guards the date-window logic so scheduling a future absence does not immediately flip the zone into away mode.
def test_future_holiday_period_is_not_away_and_active_period_is_away() -> None:
    from datetime import date, timedelta

    today = date.today()
    future = {
        "ctlv2.Z1OpMode.value": "auto",
        "ctlv2.Z1HolidayStartPeriod.value": (today + timedelta(days=1)).strftime("%d.%m.%Y"),
        "ctlv2.Z1HolidayEndPeriod.value": (today + timedelta(days=7)).strftime("%d.%m.%Y"),
    }
    active = {
        "ctlv2.Z1OpMode.value": "auto",
        "ctlv2.Z1HolidayStartPeriod.value": (today - timedelta(days=1)).strftime("%d.%m.%Y"),
        "ctlv2.Z1HolidayEndPeriod.value": (today + timedelta(days=1)).strftime("%d.%m.%Y"),
    }
    with tempfile.TemporaryDirectory() as tmpdir:
        future_zone = EbusdClimate(_coordinator(tmpdir, _graph_two_zone(), {"ebusd": future}), _entry(), "z1", "ctlv2")
        active_zone = EbusdClimate(_coordinator(tmpdir, _graph_two_zone(), {"ebusd": active}), _entry(), "z1", "ctlv2")

        assert future_zone.preset_mode == "none"
        assert active_zone.preset_mode == "away"


# Intent: boost on a zone with quick-veto support writes the zone's veto registers.
# Why: pins that the configured quick_veto_temp and duration reach the zone's own QuickVeto registers.
async def test_zone2_boost_writes_quick_veto() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(
            tmpdir,
            _graph_two_zone(),
            data={"ebusd": {"ctlv2.Z2RoomTemp.value": "20.5"}},
            options={"quick_veto_temp": 23.0},
        )
        coordinator.async_write_register = AsyncMock(return_value=True)
        z2 = EbusdClimate(coordinator, _entry(), "z2", "ctlv2")
        await z2.async_set_preset_mode("boost")
        calls = [(c.args[0], c.args[1], c.args[2]) for c in coordinator.async_write_register.call_args_list]
        assert ("ctlv2", "Z2QuickVetoTemp", "23.0") in calls
        assert ("ctlv2", "Z2QuickVetoDuration", "3") in calls


# Intent: COOL and BOOST are hidden for zones without the supporting registers.
# Why: prevents exposing cooling or boost controls the hardware cannot back with registers.
async def test_cool_and_boost_omitted_without_registers() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, _graph_two_zone(full_parity=False))
        z2 = EbusdClimate(coordinator, _entry(), "z2", "ctlv2")
        z1 = EbusdClimate(coordinator, _entry(), "z1", "ctlv2")
        assert HVACMode.COOL not in z2.hvac_modes
        assert "boost" not in z2.preset_modes
        assert HVACMode.COOL not in z1.hvac_modes
        assert "boost" not in z1.preset_modes


# Auto temperature control must reject an unavailable veto capability before it writes either veto register.
# Intent: BASS3 without Z1QuickVetoDuration raises a normal service error and leaves controller state untouched.
# Why: writing only QuickVetoTemp neither starts a veto nor gives the caller a safe result;
#      the duration write returns ERR.
async def test_auto_temperature_rejects_missing_quick_veto_duration() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(
            tmpdir,
            _graph_two_zone(full_parity=False),
            data={"ebusd": {"ctlv2.Z1OpMode.value": "auto"}},
        )
        coordinator.async_write_register = AsyncMock(return_value=True)
        z1 = EbusdClimate(coordinator, _entry(), "z1", "ctlv2")

        with pytest.raises(MockHomeAssistantError, match="Quick veto is unavailable for Z1"):
            await z1.async_set_temperature(temperature=22.0)

        coordinator.async_write_register.assert_not_awaited()
        assert z1._quick_veto_until is None
        assert z1._optimistic_target is None


# The reported BASS3 capture must retain the no-duration path that caused the original HTTP 500.
# Intent: the real GeniaSet BASS3 discovery graph rejects an AUTO setpoint without a QuickVeto write.
# Why: synthetic absence alone could miss the controller circuit and placeholder behavior in the community evidence.
async def test_bass3_fixture_rejects_quick_veto_without_duration() -> None:
    graph = tc.DISCOVERY.DiscoveryService.build_device_graph(load_find_lines("community/geniaset_bass3_discovery.yaml"))
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, graph, data={"ebusd": {"bass.Z1OpMode.value": "auto"}})
        coordinator.async_write_register = AsyncMock(return_value=True)
        z1 = EbusdClimate(coordinator, _entry(), "z1", "bass")

        assert coordinator.zone_register_discovery_status("bass", "z1", "QuickVetoDuration") is False
        with pytest.raises(MockHomeAssistantError, match="Quick veto is unavailable for Z1"):
            await z1.async_set_temperature(temperature=22.0)

        coordinator.async_write_register.assert_not_awaited()


# Startup cache data must not authorize a bus write before a real find response proves duration support.
# Intent: an unknown quick-veto capability blocks the operation without any partial register write.
# Why: BASS3 can load its climate entity from cache before authoritative discovery exposes the absent duration register.
async def test_auto_temperature_rejects_quick_veto_before_discovery() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, None, data={"ebusd": {"ctlv2.Z1OpMode.value": "auto"}})
        coordinator.ebus = MagicMock()
        coordinator.ebus.is_connected = True
        coordinator.ebus.write_register = AsyncMock()
        z1 = EbusdClimate(coordinator, _entry(), "z1", "ctlv2")

        await z1.async_set_temperature(temperature=22.0)

        coordinator.ebus.write_register.assert_not_awaited()


# A stale device-side veto must not bypass the duration capability gate during a target update.
# Intent: a reported future veto without discovered duration support rejects QuickVetoTemp writes.
# Why: the BASS3 failure path must remain safe even when cached end-date data resembles an active boost.
async def test_active_veto_rejects_missing_quick_veto_duration() -> None:
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%d.%m.%Y")
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(
            tmpdir,
            _graph_two_zone(full_parity=False),
            data={
                "ebusd": {
                    "ctlv2.Z1OpMode.value": "auto",
                    "ctlv2.Z1QuickVetoEndDate.value": tomorrow,
                    "ctlv2.Z1QuickVetoEndTime.value": "23:59:00",
                }
            },
        )
        coordinator.async_write_register = AsyncMock(return_value=True)
        z1 = EbusdClimate(coordinator, _entry(), "z1", "ctlv2")

        with pytest.raises(MockHomeAssistantError, match="Quick veto is unavailable for Z1"):
            await z1.async_set_temperature(temperature=22.0)

        coordinator.async_write_register.assert_not_awaited()


# Clearing a stale boost must fail cleanly without hiding the device-side veto or writing QuickVetoTemp.
# Intent: preset cancellation follows the same duration capability gate as quick-veto starts and updates.
# Why: BASS3 end-date cache data must not turn a normal clear action into the original unsupported write.
async def test_boost_cancellation_rejects_missing_quick_veto_duration() -> None:
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%d.%m.%Y")
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(
            tmpdir,
            _graph_two_zone(full_parity=False),
            data={
                "ebusd": {
                    "ctlv2.Z1OpMode.value": "auto",
                    "ctlv2.Z1QuickVetoEndDate.value": tomorrow,
                    "ctlv2.Z1QuickVetoEndTime.value": "23:59:00",
                    "ctlv2.Z1DayTemp.value": "20.0",
                }
            },
        )
        coordinator.async_write_register = AsyncMock(return_value=True)
        z1 = EbusdClimate(coordinator, _entry(), "z1", "ctlv2")

        with pytest.raises(MockHomeAssistantError, match="Quick veto is unavailable for Z1"):
            await z1.async_set_preset_mode("none")

        coordinator.async_write_register.assert_not_awaited()
        assert z1.preset_mode == "boost"


# Supported controllers retain the soft-cancel write that holds the day setpoint for the existing veto.
# Intent: a confirmed duration register allows cancellation to write QuickVetoTemp with the current DayTemp.
# Why: guarding unsupported hardware must not remove the established cancellation path from working controllers.
async def test_boost_cancellation_writes_day_temp_with_discovered_duration() -> None:
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%d.%m.%Y")
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(
            tmpdir,
            _graph_two_zone(full_parity=True),
            data={
                "ebusd": {
                    "ctlv2.Z1OpMode.value": "auto",
                    "ctlv2.Z1QuickVetoEndDate.value": tomorrow,
                    "ctlv2.Z1QuickVetoEndTime.value": "23:59:00",
                    "ctlv2.Z1DayTemp.value": "20.0",
                }
            },
        )
        coordinator.async_write_register = AsyncMock(return_value=True)
        z1 = EbusdClimate(coordinator, _entry(), "z1", "ctlv2")

        await z1.async_set_preset_mode("none")

        coordinator.async_write_register.assert_awaited_once_with("ctlv2", "Z1QuickVetoTemp", "20.0")


# Changing HVAC mode must fail before the soft-cancel write when a stale boost is unsupported.
# Intent: HEAT mode preserves the device-reported boost and does not write Z1OpMode on no-duration hardware.
# Why: HVAC mode changes previously reached _cancel_quick_veto() independently of the preset service.
async def test_hvac_mode_change_rejects_stale_boost_quick_veto_write() -> None:
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%d.%m.%Y")
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(
            tmpdir,
            _graph_two_zone(full_parity=False),
            data={
                "ebusd": {
                    "ctlv2.Z1OpMode.value": "auto",
                    "ctlv2.Z1QuickVetoEndDate.value": tomorrow,
                    "ctlv2.Z1QuickVetoEndTime.value": "23:59:00",
                    "ctlv2.Z1DayTemp.value": "20.0",
                }
            },
        )
        coordinator.async_write_register = AsyncMock(return_value=True)
        z1 = EbusdClimate(coordinator, _entry(), "z1", "ctlv2")

        with pytest.raises(MockHomeAssistantError, match="Quick veto is unavailable for Z1"):
            await z1.async_set_hvac_mode(HVACMode.HEAT)

        calls = [(call.args[1], call.args[2]) for call in coordinator.async_write_register.await_args_list]
        assert ("Z1QuickVetoTemp", "20.0") not in calls
        assert ("Z1OpMode", "day") not in calls
        assert z1.hvac_mode == HVACMode.AUTO
        assert z1.preset_mode == "boost"


# A provisional ctlv2 entity must resolve its capability against the discovered controller circuit.
# Intent: post-discovery CTLV3 duration support remains available without recreating the climate entity.
# Why: startup fallback entities keep their logical circuit while writes and capability checks
#      must follow graph ownership.
def test_quick_veto_capability_resolves_discovered_controller_circuit() -> None:
    graph = tc.DISCOVERY.DiscoveryService.build_device_graph(
        load_find_lines("community/arotherm_plus_2zone_discovery.yaml")
    )
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, graph)
        z1 = EbusdClimate(coordinator, _entry(), "z1", "ctlv2")

        assert coordinator.resolve_register_circuit("ctlv2") == "ctlv3"
        assert z1._quick_veto_capability() is True


# Logical ctlv2 climate entities must read mode and veto values from their discovered controller owner.
# Intent: CTLV3 data drives the pre-existing z1 entity after a startup fallback created it with ctlv2.
# Why: circuit resolution must apply to reads as well as writes or working quick-veto support becomes unreachable.
def test_climate_reads_quick_veto_state_from_discovered_controller_circuit() -> None:
    graph = tc.DISCOVERY.DiscoveryService.build_device_graph(
        load_find_lines("community/arotherm_plus_2zone_discovery.yaml")
    )
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%d.%m.%Y")
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(
            tmpdir,
            graph,
            data={
                "ebusd": {
                    "ctlv3.Z1OpMode.value": "auto",
                    "ctlv3.Z1QuickVetoEndDate.value": tomorrow,
                    "ctlv3.Z1QuickVetoEndTime.value": "23:59:00",
                }
            },
        )
        z1 = EbusdClimate(coordinator, _entry(), "z1", "ctlv2")

        assert z1.hvac_mode == HVACMode.AUTO
        assert z1.preset_mode == "boost"


# Direct boost requests must use the same discovery capability gate as auto temperature writes.
# Intent: missing QuickVetoDuration rejects BOOST and never emits a partial QuickVetoTemp write.
# Why: hiding the preset alone does not protect callers that invoke the climate service directly.
async def test_boost_rejects_missing_quick_veto_duration_without_writes() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, _graph_two_zone(full_parity=False))
        coordinator.async_write_register = AsyncMock(return_value=True)
        z1 = EbusdClimate(coordinator, _entry(), "z1", "ctlv2")

        with pytest.raises(ValueError, match="Unsupported preset: boost"):
            await z1.async_set_preset_mode("boost")

        coordinator.async_write_register.assert_not_awaited()


# Intent: a zone with full parity offers COOL, HEAT, AUTO and all presets.
# Why: pins the exact mode and preset lists for a zone whose cooling and veto registers are discovered.
async def test_cool_and_boost_offered_with_registers() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, _graph_two_zone(full_parity=True))
        z2 = EbusdClimate(coordinator, _entry(), "z2", "ctlv2")
        assert z2.hvac_modes == [HVACMode.OFF, HVACMode.HEAT, HVACMode.COOL, HVACMode.AUTO]
        assert z2.preset_modes == ["none", "boost", "away"]


# Intent: single-zone systems keep exactly the legacy z1 entities and ids.
# Why: protects backwards-compatible entity ids and the "Home" name for existing single-zone installs.
async def test_single_zone_setup_keeps_z1_identity() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, _graph_single_zone(), _setup_data())
        hass = MagicMock()
        hass.data = {"vaillant_ebus": {"entry-1": coordinator}}
        added: list = []
        await CLIMATE.async_setup_entry(hass, _entry(), lambda entities: added.extend(entities))

        assert len(added) == 2
        assert added[0]._attr_unique_id == "entry-1_climate_z1"
        assert added[1]._attr_unique_id == "entry-1_climate_flow_temp_range"
        assert added[0].english_name == "Home"


# Intent: ghost zones (mapping "none", no live core data) get no climate entity.
# Why: stops an unused zone's static defaults from creating a phantom thermostat entity.
async def test_ghost_zone_gets_no_climate_entity() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, _graph_ghost_zone(), _setup_data())
        hass = MagicMock()
        hass.data = {"vaillant_ebus": {"entry-1": coordinator}}
        added: list = []
        await CLIMATE.async_setup_entry(hass, _entry(), lambda entities: added.extend(entities))

        assert len(added) == 2
        assert {e._attr_unique_id for e in added} == {
            "entry-1_climate_z1",
            "entry-1_climate_flow_temp_range",
        }


# Intent: with no discovery graph yet, setup creates no climate entities.
# Why: a physical zone owner is unknown before discovery, so a synthetic z1 entity is unsafe.
async def test_setup_with_empty_graph_defers_boost_until_discovery() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, None, _setup_data())
        hass = MagicMock()
        hass.data = {"vaillant_ebus": {"entry-1": coordinator}}
        added: list = []
        await CLIMATE.async_setup_entry(hass, _entry(), lambda entities: added.extend(entities))

        assert added == []


# Intent: zones discovered after setup still get their climate entities via the
# post-discovery callback, so a fresh install does not require an entry reload.
# Why: ensures late-discovered zones are added live, without an integration reload.
async def test_post_discovery_adds_missing_zone_entities() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, None, _setup_data())
        hass = MagicMock()
        hass.data = {"vaillant_ebus": {"entry-1": coordinator}}
        added: list = []
        await CLIMATE.async_setup_entry(hass, _entry(), lambda entities: added.extend(entities))
        assert added == []

        graph = _graph_two_zone()
        coordinator._graph = graph
        coordinator._ebusd_connected = True
        coordinator._last_find_keys = set(graph.raw_registers) | set(graph.placeholder_registers)
        for callback in coordinator._post_discovery_callbacks:
            callback()

        assert len(added) == 4
        assert {e._attr_unique_id for e in added} == {
            "entry-1_climate_z1",
            "entry-1_climate_flow_temp_range",
            "entry-1_climate_z2",
            "entry-1_climate_flow_temp_range_z2",
        }


# Intent: a real but idle zone still gets a climate entity; reads are unavailable.
# Why: distinguishes a wired-but-idle zone (entity exists, values unknown) from a ghost zone (no entity).
async def test_real_idle_zone_gets_climate_entity() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, _graph_idle_zone(), {"ebusd": {"ctlv2.Z1RoomTemp.value": "21.5"}})
        hass = MagicMock()
        hass.data = {"vaillant_ebus": {"entry-1": coordinator}}
        added: list = []
        await CLIMATE.async_setup_entry(hass, _entry(), lambda entities: added.extend(entities))

        assert len(added) == 4
        z2 = next(e for e in added if e._attr_unique_id == "entry-1_climate_z2")
        assert z2.current_temperature is None
        assert z2.hvac_mode is None


# Intent: the per-zone flow range reads and writes the zone's HcN registers.
# Why: prevents the zone-2 flow range from reading or writing zone-1 HC registers.
async def test_flow_temp_range_zone2_reads_and_writes_hc2() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, _graph_two_zone(), _setup_data())
        coordinator.async_write_register = AsyncMock(return_value=True)
        r2 = EbusdFlowTempRange(coordinator, _entry(), "z2", "ctlv2")
        assert r2.current_temperature == 30.0
        assert r2._attr_unique_id == "entry-1_climate_flow_temp_range_z2"
        await r2.async_set_temperature(target_temp_low=25, target_temp_high=45)
        calls = [(c.args[0], c.args[1], c.args[2]) for c in coordinator.async_write_register.call_args_list]
        assert ("ctlv2", "Hc2MinFlowTempDesired", "25") in calls
        assert ("ctlv2", "Hc2MaxFlowTempDesired", "45") in calls


# Intent: hvac_action stays heat-pump-global while zone status gates it.
# Why: keeps hvac_action driven by the shared compressor status while the zone's
# Hc status decides whether it reports heating.
async def test_hvac_action_uses_shared_compressor_state() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(
            tmpdir,
            _graph_two_zone(),
            data={
                "ebusd": {
                    "hmu.RunDataStatuscode.value": "heat_compressor_active",
                    "ctlv2.Hc2Status.value": "1",
                    "ctlv2.Z2OpMode.value": "day",
                }
            },
        )
        z2 = EbusdClimate(coordinator, _entry(), "z2", "ctlv2")
        assert z2.hvac_action == HVACAction.HEATING


# Intent: an active heating circuit reports heating without a global compressor status.
# Why: BASS3/gas-boiler systems expose the circuit status but no usable heat-pump status.
async def test_hvac_action_uses_active_zone_status_without_global_compressor() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(
            tmpdir,
            _graph_two_zone(),
            data={"ebusd": {"ctlv2.Hc2Status.value": "1", "ctlv2.Z2OpMode.value": "day"}},
        )
        z2 = EbusdClimate(coordinator, _entry(), "z2", "ctlv2")
        assert z2.hvac_action == HVACAction.HEATING


# Intent: an explicitly inactive zone stays idle while another circuit is active.
# Why: the zone status must override the shared compressor state for per-zone climate actions.
async def test_hvac_action_uses_inactive_zone_status_over_global_compressor() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(
            tmpdir,
            _graph_two_zone(),
            data={
                "ebusd": {
                    "hmu.RunDataStatuscode.value": "heat_compressor_active",
                    "ctlv2.Hc2Status.value": "0",
                    "ctlv2.Z2OpMode.value": "day",
                }
            },
        )
        z2 = EbusdClimate(coordinator, _entry(), "z2", "ctlv2")
        assert z2.hvac_action == HVACAction.IDLE


# Intent: pump activity supplies the zone action when the circuit status is unavailable.
# Why: some controllers expose a readable pump register but no usable HcNStatus value.
async def test_hvac_action_falls_back_to_zone_pump_status() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(
            tmpdir,
            _graph_two_zone(),
            data={"ebusd": {"ctlv2.Hc2PumpStatus.value": "running", "ctlv2.Z2OpMode.value": "day"}},
        )
        z2 = EbusdClimate(coordinator, _entry(), "z2", "ctlv2")
        assert z2.hvac_action == HVACAction.HEATING


# Intent: an active zone program keeps the heating action while the compressor temporarily serves hot water.
# Why: the heat pump switches the circuit to hot water until the cylinder is ready and then returns to the zone, so
# an active HcNStatus is still "heating" for the program (owner's flexoTHERM: Hc1Status 1, Hc1PumpStatus 0 during
# DHW charging); issue #192 must not be "fixed" by reporting idle here.
@pytest.mark.parametrize("pump", ["0", "1"])
async def test_hvac_action_stays_heating_while_the_compressor_charges_hot_water(pump: str) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(
            tmpdir,
            _graph_two_zone(),
            data={
                "ebusd": {
                    "hmu.RunDataStatuscode.value": "hwc_compressor_active",
                    "ctlv2.Hc2Status.value": "1",
                    "ctlv2.Hc2PumpStatus.value": pump,
                    "ctlv2.Z2OpMode.value": "auto",
                }
            },
        )
        z2 = EbusdClimate(coordinator, _entry(), "z2", "ctlv2")
        assert z2.hvac_action == HVACAction.HEATING


# Intent: manual cooling keeps the shared date register and writes the zone op mode.
# Why: pins manual cooling to the shared ManualCoolingEndDate plus the zone's own OpMode write.
async def test_zone2_manual_cooling_uses_shared_date() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, _graph_two_zone())
        coordinator.async_write_registers = AsyncMock(return_value=True)
        z2 = EbusdClimate(coordinator, _entry(), "z2", "ctlv2")
        await z2.async_set_hvac_mode(HVACMode.COOL)
        writes = coordinator.async_write_registers.await_args.args[0]
        expected_end = (datetime.now().date() + timedelta(days=3)).strftime("%d.%m.%Y")
        assert ("ctlv2", "ManualCoolingEndDate", expected_end) in writes
        assert ("ctlv2", "Z2OpMode", "auto") in writes


# Intent: switching to HEAT from a non-COOL mode writes day without touching
# the shared manual-cooling date, so heating-only hardware never depends on
# the cooling cancel path (issue #130).
# Why: _cancel_manual_cooling() can fail when no cooling system is installed
# (strict read-back of ManualCoolingEndDate fails), blocking the Z*OpMode day
# write entirely.
async def test_heat_from_non_cool_writes_day_without_cancel() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(
            tmpdir,
            _graph_two_zone(),
            data={"ebusd": {"ctlv2.Z2OpMode.value": "auto"}},
        )
        coordinator.async_write_register = AsyncMock(return_value=True)
        coordinator.async_write_registers = AsyncMock(return_value=True)
        z2 = EbusdClimate(coordinator, _entry(), "z2", "ctlv2")
        await z2.async_set_hvac_mode(HVACMode.HEAT)
        calls = [(c.args[0], c.args[1], c.args[2]) for c in coordinator.async_write_register.call_args_list]
        assert ("ctlv2", "Z2OpMode", "day") in calls
        assert not any(name == "ManualCoolingEndDate" for _, name, _ in calls)


# Intent: switching from COOL to HEAT clears the armed cooling window first.
# Why: keeps the cooling-exit path pinned so a future cleanup cannot drop the
# ManualCoolingEndDate reset when leaving manual cooling.
async def test_heat_from_cool_cancels_manual_cooling_then_writes_day() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, _graph_two_zone())
        coordinator.async_write_register = AsyncMock(return_value=True)
        coordinator.async_write_registers = AsyncMock(return_value=True)
        z2 = EbusdClimate(coordinator, _entry(), "z2", "ctlv2")
        await z2.async_set_hvac_mode(HVACMode.COOL)
        await z2.async_set_hvac_mode(HVACMode.HEAT)
        calls = [(c.args[0], c.args[1], c.args[2]) for c in coordinator.async_write_register.call_args_list]
        assert ("ctlv2", "ManualCoolingEndDate", "01.01.2015") in calls
        assert ("ctlv2", "Z2OpMode", "day") in calls


# Intent: switching to HEAT clears the armed cooling window even when the
# compressor is idle and OpMode reads auto (post-restart scenario).
# Why: the cooling-exit path must not depend on the live compressor state; an
# armed window would otherwise survive a switch to heating after a restart.
async def test_heat_cancels_armed_cooling_window_when_idle() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(
            tmpdir,
            _graph_two_zone(),
            data={"ebusd": {"ctlv2.Z2OpMode.value": "auto", "ctlv2.ManualCoolingEndDate.value": "25.09.2026"}},
        )
        coordinator.async_write_register = AsyncMock(return_value=True)
        coordinator.async_write_registers = AsyncMock(return_value=True)
        z2 = EbusdClimate(coordinator, _entry(), "z2", "ctlv2")
        await z2.async_set_hvac_mode(HVACMode.HEAT)
        calls = [(c.args[0], c.args[1], c.args[2]) for c in coordinator.async_write_register.call_args_list]
        assert ("ctlv2", "ManualCoolingEndDate", "01.01.2015") in calls
        assert ("ctlv2", "Z2OpMode", "day") in calls


# Intent: the cooling window is also cleared when the device still reports an
# active cooling state even though the optimistic COOL flag was confirmed away.
# Why: after a refresh the device reports OpMode auto while manual cooling is
# still running; previous mode alone would skip the cancel and leave the armed
# cooling window active under HEAT.
async def test_heat_with_active_cooling_state_cancels_manual_cooling() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(
            tmpdir,
            _graph_two_zone(),
            data={
                "ebusd": {
                    "hmu.RunDataStatuscode.value": "cool_compressor_active",
                    "ctlv2.Z2OpMode.value": "auto",
                }
            },
        )
        coordinator.async_write_register = AsyncMock(return_value=True)
        coordinator.async_write_registers = AsyncMock(return_value=True)
        z2 = EbusdClimate(coordinator, _entry(), "z2", "ctlv2")
        await z2.async_set_hvac_mode(HVACMode.HEAT)
        calls = [(c.args[0], c.args[1], c.args[2]) for c in coordinator.async_write_register.call_args_list]
        assert ("ctlv2", "ManualCoolingEndDate", "01.01.2015") in calls
        assert ("ctlv2", "Z2OpMode", "day") in calls


# Intent: The climate entity is available whenever the coordinator's last refresh succeeded.
# Why: decouples entity availability from per-register data so a zone with no live values still reports a state.
async def test_available_tracks_coordinator() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, _graph_two_zone())
        z2 = EbusdClimate(coordinator, _entry(), "z2", "ctlv2")
        assert z2.available is True


# Intent: extra zones are named "Climate" and "Flow Temperature Range" inside their own "Zone N" device.
# Why: issue #152 - "Zone 2" inside the "Zone 2" device produced the entity id climate.zone_2_zone_2.
async def test_extra_zone_entity_names_do_not_repeat_the_device_name() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, _graph_two_zone(full_parity=True))
        assert EbusdClimate(coordinator, _entry(), "z2", "ctlv2").english_name == "Climate"
        assert EbusdClimate(coordinator, _entry(), "z1", "ctlv2").english_name == "Home"


# Intent: the flow temperature range entity of an extra zone drops the repeated "Zone N" suffix too.
# Why: issue #152 - the device already carries the zone name.
async def test_extra_zone_flow_range_name_does_not_repeat_the_device_name() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, _graph_two_zone(full_parity=True))
        assert CLIMATE.EbusdFlowTempRange(coordinator, _entry(), "z2", "ctlv2").english_name == "Flow Temperature Range"


# Build the two-zone graph with the off/auto/manual layout of issue #207: Z1 has ManualTemp and TempDesired, but no
# DayTemp and no ActualRoomTempDesired.
def _graph_manual_layout() -> DeviceGraph:
    graph = _graph_two_zone()
    for name in ("Z1DayTemp", "Z1ActualRoomTempDesired"):
        graph.raw_registers.pop(f"ctlv2.{name}")
    graph.raw_registers.update(
        {"ctlv2.Z1OpMode": "manual", "ctlv2.Z1ManualTemp": "20.5", "ctlv2.Z1TempDesired": "20.5"}
    )
    return graph


_MANUAL_LAYOUT_DATA = {
    "ebusd": {
        "ctlv2.Z1OpMode.value": "manual",
        "ctlv2.Z1ManualTemp.value": "20.5",
        "ctlv2.Z1TempDesired.value": "20.5",
        "ctlv2.Z1RoomTemp.value": "21.2",
    }
}


# Intent: a zone reporting OpMode "manual" shows HEAT with the manual setpoint as target.
# Why: issue #207 - the CTLV2 off/auto/manual layout left the entity `unknown` with an empty target.
async def test_manual_layout_reads_heat_and_the_manual_setpoint() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, _graph_manual_layout(), data=_MANUAL_LAYOUT_DATA)
        z1 = EbusdClimate(coordinator, _entry(), "z1", "ctlv2")

        assert z1.hvac_mode == HVACMode.HEAT
        assert z1.target_temperature == 20.5


# Intent: HEAT writes "manual" and a target in manual mode writes ManualTemp on the off/auto/manual layout.
# Why: issue #207 - ebusd rejected "day" with `ERR: invalid numeric argument` and the DayTemp write was skipped.
async def test_manual_layout_writes_manual_mode_and_manual_setpoint() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, _graph_manual_layout(), data=_MANUAL_LAYOUT_DATA)
        coordinator.async_write_register = AsyncMock(return_value=True)
        coordinator.async_write_registers = AsyncMock(return_value=True)
        z1 = EbusdClimate(coordinator, _entry(), "z1", "ctlv2")

        await z1.async_set_hvac_mode(HVACMode.HEAT)
        z1._optimistic_hvac_mode = None
        await z1.async_set_temperature(temperature=21.5)

        calls = [(c.args[0], c.args[1], c.args[2]) for c in coordinator.async_write_register.call_args_list]
        assert ("ctlv2", "Z1OpMode", "manual") in calls
        assert ("ctlv2", "Z1ManualTemp", "21.5") in calls
        assert not any(name in {"Z1DayTemp"} or value == "day" for _, name, value in calls)


# Intent: a zone that has DayTemp keeps writing "day" and DayTemp, even when ManualTemp is also discovered.
# Why: the owner's CTLV2 config (flexotherm_ctlv2_cooling fixture) uses the day enum; it must not change.
async def test_day_layout_keeps_day_even_with_manual_temp_present() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        graph = _graph_two_zone()
        graph.raw_registers["ctlv2.Z1ManualTemp"] = "20.0"
        coordinator = _coordinator(tmpdir, graph, data={"ebusd": {"ctlv2.Z1OpMode.value": "day"}})
        coordinator.async_write_register = AsyncMock(return_value=True)
        coordinator.async_write_registers = AsyncMock(return_value=True)
        z1 = EbusdClimate(coordinator, _entry(), "z1", "ctlv2")

        await z1.async_set_hvac_mode(HVACMode.HEAT)
        z1._optimistic_hvac_mode = None
        await z1.async_set_temperature(temperature=21.5)

        calls = [(c.args[0], c.args[1], c.args[2]) for c in coordinator.async_write_register.call_args_list]
        assert ("ctlv2", "Z1OpMode", "day") in calls
        assert ("ctlv2", "Z1DayTemp", "21.5") in calls


# Intent: a CTLV2 zone whose circuit reports `HcNStatus = on` and `HcNPumpStatus = heat` shows HEATING, `cool` shows
#         COOLING, and `off`/`exthwc` show IDLE, even when the heat pump status code is unusable.
# Why: issue #207 - the zone stayed `idle` while heating, because the text `on` was parsed as a number, `heat` was not
#      a known pump value and `RunDataStatuscode` read `0` on that HMU firmware.
@pytest.mark.parametrize(
    ("hc_status", "pump_status", "expected"),
    [
        ("on", "heat", HVACAction.HEATING),
        (None, "heat", HVACAction.HEATING),
        (None, "cool", HVACAction.COOLING),
        ("off", "off", HVACAction.IDLE),
        (None, "exthwc", HVACAction.IDLE),
        ("1", None, HVACAction.HEATING),
        ("0", "heat", HVACAction.IDLE),
    ],
)
async def test_zone_hvac_action_reads_text_circuit_states(
    hc_status: str | None, pump_status: str | None, expected: HVACAction
) -> None:
    data = dict(_MANUAL_LAYOUT_DATA["ebusd"])
    data["hmu.RunDataStatuscode.value"] = "0"
    if hc_status is not None:
        data["ctlv2.Hc1Status.value"] = hc_status
    if pump_status is not None:
        data["ctlv2.Hc1PumpStatus.value"] = pump_status
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, _graph_manual_layout(), data={"ebusd": data})
        z1 = EbusdClimate(coordinator, _entry(), "z1", "ctlv2")

        assert z1.hvac_action == expected


# Intent: zone 1's flow temperature range keeps the legacy unique id, extra zones get a zone suffix, and no two clash.
# Why: 1.13.2 review - renaming the extra-zone entity (#152) must not touch the unique ids, or Home Assistant would
#      orphan the zone 1 entity of every existing install and merge the extra zones into one.
async def test_flow_range_unique_ids_keep_the_legacy_pattern() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, _graph_two_zone(full_parity=True))
        ids = [
            CLIMATE.EbusdFlowTempRange(coordinator, _entry(), zone, "ctlv2")._attr_unique_id
            for zone in ("z1", "z2", "z3")
        ]
        entry_id = _entry().entry_id

        assert ids == [
            f"{entry_id}_climate_flow_temp_range",
            f"{entry_id}_climate_flow_temp_range_z2",
            f"{entry_id}_climate_flow_temp_range_z3",
        ]


# Intent: the quick-veto confirm timer hands Home Assistant a function marked `@callback`, and firing it schedules the
#         coordinator refresh on the event loop.
# Why: issue #207 - without the mark Home Assistant ran the timer in a worker thread, where `async_create_task`
#      raised a RuntimeError and the confirm refresh after a setpoint write never ran.
async def test_confirm_refresh_timer_runs_on_the_event_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, _graph_two_zone())
        z1 = EbusdClimate(coordinator, _entry(), "z1", "ctlv2")
        z1.hass = MagicMock()
        coordinator.async_request_refresh = AsyncMock()
        scheduled: list[object] = []
        monkeypatch.setattr(
            CLIMATE, "async_call_later", lambda _hass, _delay, job: scheduled.append(job) or MagicMock()
        )

        z1._schedule_confirm_refresh()

        assert len(scheduled) == 1
        fire = scheduled[0]
        assert getattr(fire, "_hass_callback", False) is True
        fire(datetime(2026, 10, 30, 8, 0))
        assert z1._cancel_confirm_refresh is None
        z1.hass.async_create_task.assert_called_once()
        await z1.hass.async_create_task.call_args.args[0]
        coordinator.async_request_refresh.assert_awaited_once()


# Intent: on a BASV the duration and end date have to hold a value before a quick veto is written.
# Why: issue #319 - the integration defines them itself, so being listed proves nothing about the controller.
@pytest.mark.parametrize(("duration", "written"), [(None, False), ("3", True)])
async def test_basv_quick_veto_needs_answered_registers(duration: str | None, written: bool) -> None:
    lines = load_find_lines("community/arotherm_basv_boost_off_discovery.yaml")
    listed = [f"basv Z1QuickVeto{name} = no data stored" for name in ("Duration", "EndDate", "EndTime")]
    graph = tc.DISCOVERY.DiscoveryService.build_device_graph([*lines, *listed])
    values = {"basv.Z1OpMode.value": "auto", "basv.Z1QuickVetoEndDate.value": "01.01.2019"}
    if duration is not None:
        values["basv.Z1QuickVetoDuration.value"] = duration
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, graph, data={"ebusd": values})
        coordinator._quick_veto_defined = {"basv.z1quickvetoduration", "basv.z1quickvetoenddate"}
        coordinator.async_write_register = AsyncMock(return_value=True)
        z1 = EbusdClimate(coordinator, _entry(), "z1", "basv")

        if written:
            await z1.async_set_temperature(temperature=22.0)
        else:
            with pytest.raises(MockHomeAssistantError, match="Quick veto is unavailable for Z1"):
                await z1.async_set_temperature(temperature=22.0)

        assert bool(coordinator.async_write_register.await_count) is written

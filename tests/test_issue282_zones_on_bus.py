"""Tests for the zone numbers a bus knows, used by the stale-entity report (issue #282)."""

from __future__ import annotations

import sys

from tests import _component_loader  # noqa: F401 — loads the shared modules once
from tests.fake_ebusd import load_find_lines

DISCOVERY = sys.modules["vaillant_ebus.backend.discovery_service"]
MODELS = sys.modules["vaillant_ebus.backend.models"]

# A BAI00 boiler with an E7C00 room thermostat and no zone controller.
ROOM_THERMOSTAT_FIXTURE = "community/bai_e7c00_issue281_2026-12-08_222917_discovery.yaml"


# Build the device graph of a fixture, the same way live discovery does.
def _graph(fixture: str):
    return DISCOVERY.DiscoveryService.build_device_graph(load_find_lines(fixture))


# Intent: the boiler + room thermostat capture knows no zone at all; a two-zone controller capture knows both zones.
# Why: issue #282 - the stale-entity report drops a zone row only when no device on the bus knows the zone, so a real
#      zone must always be found and a system without zones must report none.
def test_zone_numbers_on_bus() -> None:
    assert MODELS.zone_numbers_on_bus(_graph(ROOM_THERMOSTAT_FIXTURE)) == frozenset()
    assert {1, 2} <= MODELS.zone_numbers_on_bus(_graph("community/arotherm_plus_2zone_discovery.yaml"))


# Intent: boiler registers that start with `Hc` but carry no number (`HcPumpMode`) are no zone.
# Why: a BAI00 lists `HcPumpMode`, `HcPumpStarts` and `HcUnderHundredStarts`; reading them as zone 0 or 1 would keep
#      the stale Zone 1 rows of issue #282.
def test_unnumbered_hc_registers_are_no_zone() -> None:
    graph = _graph(ROOM_THERMOSTAT_FIXTURE)

    assert any(key.startswith("bai.HcPump") for key in (*graph.raw_registers, *graph.placeholder_registers))
    assert 1 not in MODELS.zone_numbers_on_bus(graph)

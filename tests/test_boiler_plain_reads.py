"""Tests for the boiler (BAI) plain-`r` live values and counters that the energy poll re-reads."""

from __future__ import annotations

import sys
from dataclasses import replace

from tests import _component_loader  # noqa: F401 — loads the shared modules once
from tests.fake_ebusd import load_find_lines

DISCOVERY = sys.modules["vaillant_ebus.backend.discovery_service"]
REREAD = sys.modules["vaillant_ebus.backend.reread_plan"]
RUNTIME = sys.modules["vaillant_ebus.backend.runtime_definitions"]

VRC470_FIXTURE = "community/bai00_vrc470_2026-12-10_162249_discovery.yaml"
# A heat pump system without a boiler: the HMU lists counters with boiler-like names.
HEAT_PUMP_FIXTURE = "community/arotherm_plus_basv3_discovery.yaml"

FROZEN_IN_CAPTURE = ("FanSpeed", "IonisationVoltageLevel", "PrEnergySumHc1", "DeactivationsIFC")


# Build the device graph of a fixture, the same way live discovery does.
def _graph(fixture: str):
    return DISCOVERY.DiscoveryService.build_device_graph(load_find_lines(fixture))


# Intent: the capture lists the boiler values that stood still, with the values the integration kept showing.
# Why: the tests below rest on this capture; a stripped fixture would make them pass for the wrong reason.
def test_boiler_fixture_lists_the_frozen_values() -> None:
    graph = _graph(VRC470_FIXTURE)

    assert graph.nodes["bai"].scan_type == "BAI00"
    assert graph.raw_registers["bai.Statenumber"] == "31"
    assert graph.raw_registers["bai.PrEnergySumHc1"] == "2365000167"


# Intent: the boiler live values and counters are re-read on the energy interval, and not on every poll.
# Why: ebusd's `bai` CSV defines them as plain `r`; the energy counter held 2365000167 for hours while the burner fired.
def test_boiler_plain_values_are_re_read() -> None:
    graph = _graph(VRC470_FIXTURE)

    every_poll = set(REREAD.plan_rereads(graph, {}, include_energy=False))
    energy = set(REREAD.plan_rereads(graph, {}, include_energy=True))

    for name in FROZEN_IN_CAPTURE:
        assert ("bai", name) in energy - every_poll, name


# Intent: a heat pump that lists counters with the same names gets no boiler re-read.
# Why: the rule is gated on the BAI profile; `HcHours` or `HcStarts` on an HMU must not add bus reads.
def test_boiler_reads_absent_without_bai() -> None:
    graph = _graph(HEAT_PUMP_FIXTURE)

    assert not any(node.scan_type.upper().startswith("BAI") for node in graph.nodes.values())
    reads = REREAD._boiler_plain_reads(graph, {})
    assert reads == []


# Intent: stale BAI node metadata cannot authorize boiler re-reads after scan evidence disappears.
# Why: cache merge or rediscovery may retain the BAI node while the current scan no longer proves it.
def test_boiler_reads_fail_closed_without_current_scan() -> None:
    graph = replace(_graph(VRC470_FIXTURE), scan_identities=())

    assert REREAD._boiler_plain_reads(graph, {}) == []


# Intent: the boiler flow temperature and water pressure are re-read on the energy interval while `find` lists a value.
# Why: the map pass reads them only while `find` lacks them; after an HA restart with both in ebusd's cache nothing read
#      them again, and the pressure (and the alerts built on it) stood at 1.151 bar for 12 hours.
def test_boiler_flow_temperature_and_pressure_are_re_read() -> None:
    graph = _graph(VRC470_FIXTURE)

    assert graph.raw_registers["bai.FlowTemp"] == "33.25;ok"
    assert graph.raw_registers["bai.WaterPressure"] == "1.311;ok"
    every_poll = set(REREAD.plan_rereads(graph, {}, include_energy=False))
    energy = set(REREAD.plan_rereads(graph, {}, include_energy=True))

    for name in ("FlowTemp", "WaterPressure"):
        assert ("bai", name) in energy - every_poll, name


# Intent: the state number is read on every poll where `find` lists it, not where it is passive or not listed.
# Why: issue #295 - it says why the boiler stopped, and on the energy interval short stops passed unseen.
def test_state_number_follows_every_poll() -> None:
    graph = _graph(VRC470_FIXTURE)
    passive = {"u.bai.Statenumber": "u,bai,Statenumber,Statenumber,,08,B509,0dab3c,value,,UCH,,,"}
    planner = sys.modules["vaillant_ebus.backend.fallback_planner"]

    assert ("bai", "Statenumber") in REREAD.plan_rereads(graph, {}, include_energy=False)
    assert ("bai", "Statenumber") not in REREAD.plan_rereads(_graph(HEAT_PUMP_FIXTURE), {}, include_energy=False)
    assert ("bai", "statenumber") in REREAD.plan_live_reads(graph, {})
    planned = planner.plan_fallback_reads(graph, {}, passive, lambda circuit: circuit, {})
    assert not [read for read in planned if read[1] == "Statenumber"]

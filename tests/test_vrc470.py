"""Tests for a VRC 470 controller (scan id `47000`, circuit `470`) on a BAI00 boiler."""

from __future__ import annotations

import sys
from dataclasses import replace
from datetime import datetime

from tests import _component_loader  # noqa: F401 — loads the shared modules once
from tests.fake_ebusd import load_find_lines

DISCOVERY = sys.modules["vaillant_ebus.backend.discovery_service"]
REREAD = sys.modules["vaillant_ebus.backend.reread_plan"]
RUNTIME = sys.modules["vaillant_ebus.backend.runtime_definitions"]

VRC470_FIXTURE = "community/bai00_vrc470_2026-12-10_162249_discovery.yaml"
# A boiler with a CTLV2 system controller and no VRC 470 on the bus.
NO_VRC470_FIXTURE = "community/ecotec_vrt380_ctlv2_discovery.yaml"

LIVE_VALUES = ("OutsideTemp", "DisplayedRoomTemp", "Time", "Hc1Pump", "Hc1DayTemp", "Hc1OPMode", "HwcOPMode")


# Build the device graph of a fixture, the same way live discovery does.
def _graph(fixture: str):
    return DISCOVERY.DiscoveryService.build_device_graph(load_find_lines(fixture))


# Intent: the capture has a scanned VRC 470 next to the BAI00 boiler, listed at two scan addresses.
# Why: the tests below rest on this capture; a stripped fixture would make them pass for the wrong reason.
def test_vrc470_fixture_has_controller() -> None:
    graph = _graph(VRC470_FIXTURE)

    assert graph.nodes["470"].scan_type == "47000"
    assert graph.nodes["bai"].scan_type == "BAI00"
    assert graph.raw_registers["470.OutsideTemp"] == "7.62;ok"
    assert [row.address for row in graph.scan_identities if row.scan_type == "47000"] == ["scan.15", "scan.26"]


# Intent: the VRC 470 is the heating controller, not the BAI boiler interface.
# Why: typed UNKNOWN, the VRC 470 lost to the BAI, and every controller rule read the boiler instead.
def test_vrc470_resolves_as_heating_controller() -> None:
    result = _graph(VRC470_FIXTURE).heating_controller_result()

    assert result.circuit == "470"


# Intent: the VRC 470 live values are re-read on the energy interval, and not on every poll.
# Why: `15.470.csv` defines them as plain `r`; the outside temperature held 8.94 degC for a day while the bus said 8.25.
def test_vrc470_live_values_are_re_read() -> None:
    graph = _graph(VRC470_FIXTURE)

    every_poll = set(REREAD.plan_rereads(graph, {}, include_energy=False))
    energy = set(REREAD.plan_rereads(graph, {}, include_energy=True))

    for name in LIVE_VALUES:
        assert ("470", name) in energy - every_poll, name


# Intent: the CTLV2 B524 runtime definitions are withheld on a VRC 470.
# Why: the VRC 470 answers B524 with `invalid position in decode` (as the BAI of issue #179 does).
def test_vrc470_withholds_b524_definitions() -> None:
    withheld: set[tuple[str, str]] = set()
    defines = RUNTIME.build_runtime_defines(_graph(VRC470_FIXTURE), datetime(2026, 1, 15, 12, 0), withheld)

    assert not [definition for definition in defines if definition.split(",")[6:7] == ["B524"]]
    assert ("470", "z1roomhumidity") in withheld


# Intent: a system without a VRC 470 gets no VRC 470 read.
# Why: the profile gate must keep the generic names (`Time`, `OutsideTemp`) off other controllers.
def test_vrc470_reads_absent_without_vrc470() -> None:
    graph = _graph(NO_VRC470_FIXTURE)

    assert all(node.scan_type != "47000" for node in graph.nodes.values())
    reads = set(REREAD.plan_rereads(graph, {}, include_energy=True))
    assert not [read for read in reads if read[1] in {"Hc1Pump", "Hc1OPMode", "HwcOPMode", "DisplayedRoomTemp"}]


def test_vrc470_reads_fail_closed_without_current_scan() -> None:
    graph = replace(_graph(VRC470_FIXTURE), scan_identities=())

    assert REREAD._vrc470_plain_reads(graph, {}) == []


# Intent: conflicting VRC470 scan rows cannot authorize reads.
# Why: duplicate or conflicting firmware/hardware evidence must fail closed.
def test_vrc470_reads_fail_closed_on_conflicting_scan() -> None:
    graph = _graph(VRC470_FIXTURE)
    conflicting = tuple(
        replace(row, scan_sw="9999") if row.address == "scan.26" else row
        for row in graph.scan_identities
        if row.scan_type == "47000"
    )
    graph = replace(
        graph,
        scan_identities=(
            *tuple(row for row in graph.scan_identities if row.scan_type != "47000"),
            *conflicting,
        ),
    )

    assert REREAD._vrc470_plain_reads(graph, {}) == []


# Intent: stale VRC470 node firmware or address metadata cannot authorize rereads.
# Why: complete 47000 rows elsewhere must not make a mismatched retained controller node authoritative.
def test_vrc470_reads_fail_closed_on_mismatched_node_metadata() -> None:
    graph = _graph(VRC470_FIXTURE)
    stale_controller = replace(
        graph.nodes["470"],
        scan_address="scan.99",
        scan_sw="9999",
        scan_hw="9999",
    )
    graph = replace(graph, nodes={**graph.nodes, "470": stale_controller})

    assert REREAD._vrc470_plain_reads(graph, {}) == []


# Intent: stale VRC470 node metadata cannot authorize plain-r reads after the current scan disappears.
# Why: merge/rediscovery may keep the old node; only a complete current 47000 identity can nominate bus traffic.

"""Re-reads of plain-`r` counters added in 1.19.0: the controller yield and gas counters (#301), the boiler pump power
(#295)."""

from __future__ import annotations

import sys

from tests import _component_loader  # noqa: F401 — loads the shared modules once
from tests.fake_ebusd import load_find_lines

DISCOVERY = sys.modules["vaillant_ebus.backend.discovery_service"]
REREAD = sys.modules["vaillant_ebus.backend.reread_plan"]

VRC700_FIXTURE = "community/vrc700_issue217_2026-11-03_122414_discovery.yaml"
BOILER_FIXTURE = "community/ecotec_vrt380_ctlv2_discovery.yaml"
# A heat pump system whose HMUX0 lists a B516 `YieldTotal` of its own and has no BAI.
HEAT_PUMP_FIXTURE = "community/hmux0_sw0502_ctlv3_r91g_discussion31_2026-11-26_201727_discovery.yaml"


# Intent: Build the device graph of a fixture from its find lines, the way live discovery does.
# Why: the tests in this file share it.
def _graph(fixture: str, extra: list[str] | None = None):
    return DISCOVERY.DiscoveryService.build_device_graph(load_find_lines(fixture) + (extra or []))


# Intent: the VRC 700 `YieldTotal` is re-read on the 15-minute interval once `find` lists a value for it.
# Why: issue #301 - the yield stood still for days because the plain-`r` message was in `find` and nobody read it.
def test_issue301_vrc700_yield_total_is_re_read() -> None:
    graph = _graph(VRC700_FIXTURE, ["700 YieldTotal = 65624"])

    assert graph.raw_registers["700.YieldTotal"] == "65624"
    reads = set(REREAD.plan_rereads(graph, {}, include_energy=True, include_placeholders=True))
    assert ("700", "YieldTotal") in reads
    assert ("700", "YieldTotal") not in set(REREAD.plan_rereads(graph, {}, include_energy=True))


# Intent: the controller gas counters `PrFuelSum*` are re-read on the controller like the electricity counters.
# Why: issue #301 - they are the same plain-`r` family and froze the same way (owner row `700.PrFuelSumHc`).
def test_issue301_controller_fuel_counters_are_re_read() -> None:
    graph = _graph(VRC700_FIXTURE, ["700 PrFuelSumHc = 1234"])

    reads = set(REREAD.plan_rereads(graph, {}, include_energy=True, include_placeholders=True))
    assert ("700", "PrFuelSumHc") in reads
    assert ("700", "PrFuelSumHwcThisMonth") in reads


# Intent: the controller's solar yield counter is re-read on the 15-minute interval like the other counters.
# Why: 1.19.0 (#301 follow-up) - `SolarYieldTotal` is the same plain-`r` B524 counter family and froze the same way.
def test_controller_solar_yield_total_is_re_read() -> None:
    graph = _graph(VRC700_FIXTURE, ["700 SolarYieldTotal = 12"])

    reads = set(REREAD.plan_rereads(graph, {}, include_energy=True, include_placeholders=True))
    assert ("700", "SolarYieldTotal") in reads


# Intent: a controller without the counters gets no read for them.
# Why: the rule nominates only what `find` lists; a VRC 470 bus must not get YieldTotal reads.
def test_issue301_absent_counters_are_not_read() -> None:
    lines = [line for line in load_find_lines(VRC700_FIXTURE) if "YieldTotal" not in line and "PrFuelSum" not in line]
    graph = DISCOVERY.DiscoveryService.build_device_graph(lines)

    reads = REREAD._controller_slow_counter_reads(graph, {})
    assert not any(name == "YieldTotal" or name.startswith("PrFuelSum") for _, name in reads)


# Intent: the heat pump's own `YieldTotal` is not nominated by the controller rule.
# Why: the rule is bound to the resolved controller; the HMUX0 B516 counter has its own handling.
def test_issue301_heat_pump_yield_total_is_not_nominated() -> None:
    graph = _graph(HEAT_PUMP_FIXTURE)
    controller = graph.heating_controller_result().node

    reads = REREAD._controller_slow_counter_reads(graph, {})
    assert all(circuit.casefold() == controller.circuit.casefold() for circuit, _ in reads)
    assert not any(circuit.casefold().startswith("hmu") for circuit, _ in reads)


# Intent: the boiler pump power is re-read on the energy interval on a BAI.
# Why: issue #295 - the pump state went off while the pump power stayed at 15 %; ebusd defines it as plain `r`.
def test_issue295_boiler_pump_power_is_re_read() -> None:
    graph = _graph(BOILER_FIXTURE)

    assert graph.raw_registers["bai.PumpPower"] == "0"
    every_poll = set(REREAD.plan_rereads(graph, {}, include_energy=False))
    energy = set(REREAD.plan_rereads(graph, {}, include_energy=True))
    assert ("bai", "PumpPower") in energy - every_poll


# Intent: a system without a boiler gets no pump power read.
# Why: the BAI gate must keep the read off heat pumps and modules.
def test_issue295_pump_power_absent_without_bai() -> None:
    graph = _graph(HEAT_PUMP_FIXTURE)

    assert ("bai", "PumpPower") not in set(REREAD._boiler_plain_reads(graph, {}))
    assert not any(name == "PumpPower" for _, name in REREAD._boiler_plain_reads(graph, {}))

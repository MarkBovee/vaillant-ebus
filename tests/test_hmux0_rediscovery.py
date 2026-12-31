"""The HMUX0 runtime definitions on a bus where ebusd already lists what the integration defined (issue #260)."""

from __future__ import annotations

from datetime import datetime

import pytest

from tests import test_coordinator as tc
from tests.fake_ebusd import load_find_lines

ROAN_FIXTURE = "community/hmux0_sw0406_issue260_2026-11-28_113730_discovery.yaml"
NOW = datetime(2026, 11, 29)
BASE_LINES = [
    "scan.15 = MF=Vaillant;ID=CTLV3;SW=0813;HW=8004",
    "ctlv3 Z1OpMode = auto",
    "ctlv3 HwcOpMode = auto",
]


# Build the graph of some `find` lines and the definitions the integration makes for it.
def _definitions(lines: list[str]) -> list[str]:
    graph = tc.DISCOVERY.DiscoveryService.build_device_graph(lines)
    return tc.RUNTIME_DEFINITIONS.build_runtime_defines(graph, NOW)


# The register names defined on the heat pump circuit.
def _hmux0_names(definitions: list[str]) -> set[str]:
    return {parts[2] for d in definitions if (parts := d.split(",", 3))[1] == "hmux0"}


# The `find` lines ebusd adds for accepted definitions.
def _listed(definitions: list[str]) -> list[str]:
    return [f"{parts[1]} {parts[2]} = no data stored" for d in definitions if (parts := d.split(",", 3))[0] in "ru"]


# Intent: Roan's bus, where ebusd lists our own SW0406 names, gets the SW0406 set and its live reads.
# Why: issue #260 - the status code was left out because of our own listed names, and the whole SW0406 set was then
#      dropped because of the listed status code; every live value fell back to 5 minutes.
def test_roan_bus_keeps_the_sw0406_set_and_its_live_reads() -> None:
    lines = load_find_lines(ROAN_FIXTURE, after=True)
    graph = tc.DISCOVERY.DiscoveryService.build_device_graph(lines)
    definitions = _definitions(lines)
    accepted = {str(number): definition for number, definition in enumerate(definitions)}

    assert {"HMUStatusCode", "RunDataElPowerConsumption", "BuildingCircuitFlow"} <= _hmux0_names(definitions)
    live = tc.plan_live_reads(graph, accepted)
    for name in ("rundataelpowerconsumption", "buildingcircuitflow", "energyintegral", "rundatafan1speed"):
        assert ("hmux0", name) in live, name
    assert ("hmux0", "RunDataElPowerConsumption") in tc.plan_rereads(graph, accepted, include_energy=False)


# Intent: for every HMUX0 firmware the second and third discovery build the same definitions as the first.
# Why: AGENTS.md - a gate must survive our own names in `find`; two gates fed each other from 1.16.0 to 1.16.3.
@pytest.mark.parametrize("software", ["0302", "0303", "0405", "0406", "0407", "0502"])
def test_definitions_survive_rediscovery(software: str) -> None:
    lines = [f"scan.08 = MF=Vaillant;ID=HMUX0;SW={software};HW=0504", *BASE_LINES]
    first = _definitions(lines)
    second = _definitions(lines + _listed(first))
    third = _definitions(lines + _listed(first) + _listed(second))

    assert "HMUStatusCode" in _hmux0_names(first)
    assert sorted(second) == sorted(first)
    assert sorted(third) == sorted(first)


# Intent: a definition left by another firmware's set (an ebusd that was not restarted) does not drop the set.
# Why: ebusd keeps definitions until it restarts, also those of an integration version that has been replaced.
def test_names_left_by_another_set_are_ours() -> None:
    lines = [*BASE_LINES, "scan.08 = MF=Vaillant;ID=HMUX0;SW=0406;HW=0504"]
    left = ["hmux0 RunStatsDeiceHours = no data stored", "hmux0 KmKreisHochdruck = no data stored"]

    assert _definitions(lines + left) == _definitions(lines)


# Intent: a heat pump register the integration never defines still means ebusd has its own configuration.
# Why: issue #171/#188 - defining the same names next to a loaded CSV clashes; that protection must stay.
@pytest.mark.parametrize("foreign", ["hmux0 SomeCsvRegister = 1", "hmu SomeCsvRegister = 1"])
def test_own_configuration_still_blocks_the_set(foreign: str) -> None:
    lines = [*BASE_LINES, "scan.08 = MF=Vaillant;ID=HMUX0;SW=0406;HW=0504", "hmux0 Status00 = no data stored", foreign]

    assert "RunDataElPowerConsumption" not in _hmux0_names(_definitions(lines))

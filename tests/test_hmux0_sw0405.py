"""HMUX0 SW0405 decodes what passes on the bus and asks nothing new (discussion #31, heimgreg's capture)."""

from __future__ import annotations

import sys
from datetime import datetime

from tests import test_coordinator as tc
from tests.fake_ebusd import load_find_lines
from tests.test_compressor_power import derive_operating_state

MODELS = sys.modules["vaillant_ebus.backend.models"]
FIXTURE = "community/hmux0_sw0405_discussion31_2026-12-30_211915_discovery.yaml"
NOW = datetime(2026, 12, 30)


# Intent: build the heat pump definitions of the capture, optionally with another scan line.
# Why: the gates are decided from that line.
def _heat_pump_definitions(software: str = "0405", hardware: str = "0504") -> list[str]:
    scan = "Vaillant;HMUX0;0405;0504"
    original = load_find_lines(FIXTURE)
    assert any(scan in line for line in original)
    lines = [line.replace(scan, f"Vaillant;HMUX0;{software};{hardware}") for line in original]
    graph = tc.DISCOVERY.DiscoveryService.build_device_graph(lines)
    definitions = tc.RUNTIME_DEFINITIONS.build_runtime_defines(graph, NOW)
    return [definition for definition in definitions if definition.split(",", 3)[1] == "hmux0"]


# Intent: the names of the definitions of one kind.
# Why: `r` is read on the bus, `u` only decodes.
def _names(definitions: list[str], kind: str) -> set[str]:
    return {parts[2] for d in definitions if (parts := d.split(",", 3))[0] == kind}


# Intent: SW0405 gets the passive status and live values, and only the energy reads it already had.
# Why: the capture answers none of the SW0407 active reads, so sending them would be unproven bus traffic.
def test_sw0405_decodes_passively_and_adds_no_read() -> None:
    definitions = _heat_pump_definitions()
    other = _heat_pump_definitions(hardware="0000")

    passive = _names(definitions, "u")
    assert {"HMUStatusCode", "RunDataStatuscode", "RunDataCompressorSpeed", "Status00", "Status01"} <= passive
    assert _names(definitions, "r") == _names(other, "r")
    assert not _names(definitions, "r") & {"HcEnvYieldTotal", "BuildingCircuitFlow", "CompressorStartHeating"}


# Intent: the same software on other hardware gets none of the passive set.
# Why: the capture is HW0504 only.
def test_other_hardware_gets_no_passive_set() -> None:
    assert not _names(_heat_pump_definitions(hardware="0000"), "u")


# Intent: the heat output of SW0405 starts disabled.
# Why: no capture holds a non-zero reading of its own for it.
def test_sw0405_heat_output_starts_disabled() -> None:
    graph = tc.DISCOVERY.DiscoveryService.build_device_graph(load_find_lines(FIXTURE))

    assert "hmux0.rundataheatoutput" in tc.RUNTIME_DEFINITIONS.strong_assumption_register_keys(graph)


# Intent: the captured status code of this heat pump makes the energy manager state Heating.
# Why: the reporter's entity was always unavailable; `B503 0003` answered 104, which the SW0405 definition must name.
def test_captured_status_code_reads_heating() -> None:
    definition = next(d for d in _heat_pump_definitions() if d.split(",")[2] == "HMUStatusCode")
    code = int.from_bytes(bytes.fromhex("0a6800ffffffffffffffff")[1:3], "little")
    labels = dict(item.split("=") for item in MODELS.HMUX0_STATUS_CODE_VALUES.split(";"))

    assert MODELS.HMUX0_STATUS_CODE_VALUES in definition
    assert derive_operating_state({"hmux0.HMUStatusCode.value": labels[str(code)]}, "hmux0") == "Heating"

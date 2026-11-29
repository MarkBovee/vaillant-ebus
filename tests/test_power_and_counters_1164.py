"""Heat output, SW0407 power, Stat counters and boiler heating of 1.16.4 (issues #259, #268, #191, #260)."""

from __future__ import annotations

import json
import struct
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from tests import test_coordinator as tc
from tests.fake_ebusd import load_discovery_dump, load_find_lines

mock_homeassistant = sys.modules["homeassistant"]

from vaillant_ebus.backend.entity_factory import EntityFactoryService  # noqa: E402
from vaillant_ebus.backend.fallback_planner import plan_fallback_reads  # noqa: E402
from vaillant_ebus.water_heater import EbusdWaterHeater  # noqa: E402

NOW = datetime(2026, 11, 29)
SW0407 = "community/hmux0_issue175_2026-10-03_103853_discovery.yaml"


# The graph and the accepted definitions of a bus with one heat pump scan.
def _bus(scan: str, circuit: str, extra: list[str] | None = None):
    lines = [f"scan.08 = {scan}", "scan.15 = MF=Vaillant;ID=CTLV2;SW=0514;HW=1104", f"{circuit} FlowTemp = 30"]
    graph = tc.DISCOVERY.DiscoveryService.build_device_graph([*lines, "ctlv2 HwcOpMode = auto", *(extra or [])])
    definitions = {str(n): d for n, d in enumerate(tc.RUNTIME_DEFINITIONS.build_runtime_defines(graph, NOW))}
    return graph, definitions


# The active reads of one ordinary poll.
def _reads(graph, definitions) -> list[tuple[str, str]]:
    return plan_fallback_reads(graph, set(), definitions, lambda c: c, {})


# Intent: the heat output frame of issue #259 decodes to watts with the integration's own definition.
# Why: 4571 W stands next to 3.7 kW yield and 0.8 kW consumption in the same capture.
def test_heat_output_frame_decodes_to_watts() -> None:
    _graph, definitions = _bus("MF=Vaillant;ID=HMU00;SW=0517;HW=5103", "hmu")
    definition = next(d for d in definitions.values() if ",RunDataHeatOutput," in d)
    fields = definition.split(",", 8)
    payload = bytes.fromhex("0802015e0dd4d78e45")[1:]

    assert fields[6:8] == ["B509", "5402005e0d"]
    assert struct.unpack("<f", payload[4:])[0] == pytest.approx(4570.98, abs=0.01)
    assert tc._decode_definition_fields(fields[8], payload)["value"] == pytest.approx(4570.98, abs=0.01)


# Intent: heat output and power are read every poll on the firmwares with a reading, and nowhere else.
# Why: firmware scope is where the value was read (AGENTS.md); SW0502 shares the passive set but has no reading.
@pytest.mark.parametrize(
    ("scan", "circuit", "power", "heat"),
    [
        ("MF=Vaillant;ID=HMU00;SW=0517;HW=5103", "hmu", True, True),
        ("MF=Vaillant;ID=HMU00;SW=0522;HW=5103", "hmu", True, True),
        ("MF=Vaillant;ID=HMU00;SW=0901;HW=5103", "hmu", True, True),
        ("MF=Vaillant;ID=HMU00;SW=0308;HW=0403", "hmu", False, False),
        ("MF=Vaillant;ID=HMUX0;SW=0407;HW=0504", "hmux0", True, True),
        ("MF=Vaillant;ID=HMUX0;SW=0502;HW=0504", "hmux0", False, False),
    ],
)
def test_power_and_heat_output_reads(scan: str, circuit: str, power: bool, heat: bool) -> None:
    graph, definitions = _bus(scan, circuit)
    reads = _reads(graph, definitions)

    assert ((circuit, "RunDataElPowerConsumption") in reads) is power
    assert ((circuit, "RunDataHeatOutput") in reads) is heat
    names = [(p[0], p[2]) for d in definitions.values() if (p := d.split(",", 3))[1] == circuit]
    assert len(names) == len(set(names))


# Intent: SW0502 keeps both values as passive definitions; a rejected SW0407 define plans no read.
# Why: the shared profile must not leak the active read, and a read without a definition only returns an error.
def test_sw0502_stays_passive_and_rejected_define_reads_nothing() -> None:
    _graph, definitions = _bus("MF=Vaillant;ID=HMUX0;SW=0502;HW=0504", "hmux0")
    kinds = {p[2]: p[0] for d in definitions.values() if (p := d.split(",", 3))[1] == "hmux0"}
    assert kinds["RunDataElPowerConsumption"] == kinds["RunDataHeatOutput"] == "u"

    graph, definitions = _bus("MF=Vaillant;ID=HMUX0;SW=0407;HW=0504", "hmux0")
    accepted = {k: d for k, d in definitions.items() if ",RunDataHeatOutput," not in d}
    assert ("hmux0", "RunDataHeatOutput") not in _reads(graph, accepted)


# Intent: the heat output entity starts enabled with a real reading, disabled where only 0 W or nothing was seen.
# Why: a strong assumption starts disabled (docs/register-discovery.md).
@pytest.mark.parametrize(
    ("scan", "circuit", "enabled"),
    [
        ("MF=Vaillant;ID=HMU00;SW=0522;HW=5103", "hmu", True),
        ("MF=Vaillant;ID=HMU00;SW=0901;HW=5103", "hmu", False),
        ("MF=Vaillant;ID=HMUX0;SW=0407;HW=0504", "hmux0", True),
        ("MF=Vaillant;ID=HMUX0;SW=0502;HW=0504", "hmux0", False),
    ],
)
def test_heat_output_entity_default(scan: str, circuit: str, enabled: bool) -> None:
    graph, _definitions = _bus(scan, circuit, [f"{circuit} RunDataHeatOutput = 1711.6"])
    entity = next(e for e in EntityFactoryService().generate(graph) if e.name == "RunDataHeatOutput")

    assert entity.enabled_by_default is enabled
    assert (entity.meta.unit, entity.meta.state_class) == ("W", "measurement")


# Intent: the four lifetime counters of issue #268 get units and statistics; they are re-read on SW0308 only.
# Why: cmarqu's `read -V` shows hours for two of them; without a state class Home Assistant keeps no statistics.
def test_stat_counters() -> None:
    values = {"StatCompressorHours": "10548", "StatBuildingPumpHours": "33043"}
    values |= {"StatBuildingPumpStarts": "2974", "StatEEVSteps": "24759"}
    extra = [f"hmu {name} = {value}" for name, value in values.items()]
    graph, definitions = _bus("MF=Vaillant;ID=HMU00;SW=0308;HW=0403", "hmu", extra)
    entities = {e.name: e for e in EntityFactoryService().generate(graph) if e.name in values}

    assert set(entities) == set(values)
    for name, entity in entities.items():
        assert entity.meta.state_class == "total_increasing", name
        assert entity.meta.unit == ("h" if name.endswith("Hours") else ""), name
        assert ("hmu", name) in tc.plan_rereads(graph, definitions, include_energy=True), name
    other, other_definitions = _bus("MF=Vaillant;ID=HMU00;SW=0522;HW=5103", "hmu", extra)
    assert ("hmu", "StatEEVSteps") not in tc.plan_rereads(other, other_definitions, include_energy=True)


# Intent: on a gas boiler the water heater shows `heating` like the "DHW Heating" sensor.
# Why: issue #191 - TheMagnificent7 asked for one entity that shows it; 1.16.3 only followed a heat pump.
@pytest.mark.parametrize(("state", "expected"), [("hwc", {"heating": True}), ("on", {"heating": False})])
def test_boiler_water_heater_heating(state: str, expected: dict[str, bool]) -> None:
    from vaillant_ebus.coordinator import VaillantCoordinator

    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = VaillantCoordinator(tc._hass(tmpdir), tc._entry())
        coordinator._graph = tc.DISCOVERY.DiscoveryService.build_device_graph(
            load_find_lines("community/saunier_duval_f34_issue191_2026-10-20_094755_discovery.yaml", after=True)
        )
        coordinator.data = {"ebusd": {"bai.Status01.pumpstate": state}}

        assert EbusdWaterHeater(coordinator, MagicMock(entry_id="e")).extra_state_attributes == expected


# Intent: every operation mode of the water heater has an icon under its translation key.
# Why: discussion 31 - the modes showed as plain dots; a key that does not match the entity shows nothing.
def test_water_heater_mode_icons() -> None:
    from vaillant_ebus import water_heater

    icons = json.loads((Path(tc.COMPONENT_PATH) / "icons.json").read_text(encoding="utf8"))
    states = icons["entity"]["water_heater"][EbusdWaterHeater._attr_translation_key]["state_attributes"]

    assert set(states["operation_mode"]["state"]) == set(water_heater.OPERATION_MODES)


# Intent: the issue #259 capture set contains the power frame that the definition decodes on SW0517.
# Why: keeps the evidence next to the profile; the fixture must not lose it.
def test_sw0517_fixture_identity() -> None:
    dump = load_discovery_dump("community/hmu00_sw0517_issue259_2026-11-26_091330_discovery.yaml")

    assert "SW=0517" in dump["metadata"]["ebusd_info"]["loaded_configs"]["08"]["scanned"]

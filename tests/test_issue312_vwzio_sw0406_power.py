"""VWZIO SW0406/HW0504 station power (issue #312): the gateway's passive `B516/14` frame."""

from __future__ import annotations

import struct
from datetime import datetime

import pytest

from tests.backend_loader import load_backend
from tests.fake_ebusd import load_discovery_dump, load_find_lines

DISCOVERY = load_backend("discovery_service")
FACTORY = load_backend("entity_factory")
RUNTIME = load_backend("runtime_definitions")

FIXTURE = "community/vwzio_sw0406_issue312_2026-12-31_144738_discovery.yaml"
DEFINE = "u,vwzio,PowerConsumptionVwz,PowerConsumptionVwz,f1,76,B516,14,"


# Intent: the runtime definitions sent for a bus described by `find` lines.
# Why: the gate is decided from the scan identity in those lines.
def _definitions(lines: list[str]) -> list[str]:
    return RUNTIME.build_runtime_defines(
        DISCOVERY.DiscoveryService.build_device_graph(lines), datetime(2026, 1, 15, 12)
    )


# Intent: the captured frame holds the backup heater's power while the compressor is off.
# Why: the definition is only evidence-backed if the reported bytes decode to a plausible value.
def test_captured_frame_decodes_to_the_heater_power() -> None:
    row = next(r for r in load_discovery_dump(FIXTURE)["unknown_telegrams"] if r["request"] == "f176b5160114")

    response = bytes.fromhex(row["resp"])

    assert struct.unpack_from("<f", response, 2)[0] == pytest.approx(2245.0)


# Intent: a VWZIO SW0406/HW0504 gets the passive power definition, also after ebusd lists our own names.
# Why: a gate that reads our definitions back would drop them on the next rediscovery.
@pytest.mark.parametrize("after", [False, True])
def test_sw0406_gets_the_passive_power_definition(after: bool) -> None:
    lines = load_find_lines(FIXTURE, after=after) + (["vwzio PowerConsumptionVwz = 2.245"] if after else [])

    definitions = _definitions(lines)

    assert (
        [d for d in definitions if ",PowerConsumptionVwz," in d]
        == [d for d in definitions if d.startswith(DEFINE)]
        != []
    )
    assert not [d for d in definitions if ",RunStatsImmersionHeaterHwc," in d]


# Intent: the value becomes a power sensor on the station, and there is no entity without it.
# Why: a passive message has no value until the gateway sends it.
def test_power_entity_exists_only_with_a_value() -> None:
    graph = DISCOVERY.DiscoveryService.build_device_graph(
        load_find_lines(FIXTURE) + ["vwzio PowerConsumptionVwz = 2.245"]
    )
    bare = DISCOVERY.DiscoveryService.build_device_graph(load_find_lines(FIXTURE))

    entity = {e.key: e for e in FACTORY.EntityFactoryService().generate(graph)}["vwzio.PowerConsumptionVwz.value"]

    assert (entity.meta.device_class, entity.meta.unit, entity.meta.fallback_read) == ("power", "kW", False)
    assert "vwzio.PowerConsumptionVwz.value" not in {e.key for e in FACTORY.EntityFactoryService().generate(bare)}


# Intent: an untested VWZIO software gets no definition.
# Why: the layout is only seen on the listed software versions.
def test_other_software_gets_no_power_definition() -> None:
    lines = [line.replace("VWZIO;0406;0504", "VWZIO;0405;0504") for line in load_find_lines(FIXTURE)]

    assert not [d for d in _definitions(lines) if ",PowerConsumptionVwz," in d]


# Intent: a bus where ebusd lists nothing for the station gets no station definition at all.
# Why: an active `Status01` probe would come with it, and no capture shows such a bus.
def test_bus_without_station_lines_gets_no_station_definition() -> None:
    lines = [line for line in load_find_lines(FIXTURE) if not line.startswith("vwzio ")]

    assert not [d for d in _definitions(lines) if d.split(",")[1] == "vwzio"]

"""geoTHERM (`ehp`) readings from a reporter's dump (issue #318)."""

from __future__ import annotations

from tests.backend_loader import load_backend
from tests.fake_ebusd import load_find_lines

DISCOVERY = load_backend("discovery_service")
FACTORY = load_backend("entity_factory")
MAPPING = load_backend("mapping")

FIXTURE = "community/geotherm_ehp_issue318_2026-12-22_230626_discovery.yaml"


# Intent: the entities of the reporter's geoTHERM, keyed by register and field.
# Why: the values come from the real `find` lines.
def _entities() -> dict[tuple[str, str], object]:
    graph = DISCOVERY.DiscoveryService.build_device_graph(load_find_lines(FIXTURE))
    entities = FACTORY.EntityFactoryService().generate(graph)
    return {(entity.name, entity.field): entity for entity in entities if entity.circuit == "ehp"}


# Intent: the flow and brine temperatures, the yield and the environment power are sensors with their unit.
# Why: the two temperatures were dropped as opaque `;` values, the others had no unit.
def test_geotherm_readings_have_units() -> None:
    entities = _entities()

    for name, unit in (
        ("FlowTemp", "°C"),
        ("SourceTempInput", "°C"),
        ("YieldTotal", "kWh"),
        ("ActualEnvironmentPowerFine", "kW"),
    ):
        assert entities[(name, "value")].meta.unit == unit
    flow = entities[("FlowTemp", "value")]
    assert MAPPING.split_multi_field("ehp.FlowTemp", flow.raw_value)["value"] == "38.69"
    assert entities[("FlowTemp", "value")].meta.state_class == "measurement"


# Intent: a temperature whose sensor reports a fault is unavailable.
# Why: the number beside `circuit` or `cutoff` is not a temperature.
def test_geotherm_temperature_needs_a_working_sensor() -> None:
    assert MAPPING.split_multi_field("ehp.SourceTempInput", "-2.56;ok")["value"] == "-2.56"
    assert MAPPING.split_multi_field("ehp.SourceTempInput", "-60.00;cutoff")["value"] is None


# Intent: a forced read keeps the sensor status, so the temperature survives the split.
# Why: the status is stripped as an ebusd suffix on other registers, which would blank the value.
async def test_geotherm_read_keeps_the_sensor_status() -> None:
    models = load_backend("models")
    service = load_backend("ebus_service").EbusService(host="127.0.0.1", port=1)

    # Intent: answer every command like the reporter's ebusd.
    # Why: only the read is under test.
    async def _send(cmd: str):
        return models.SendResult(data="38.69;ok")

    service.send_command = _send
    service._writer = service._reader = object()

    assert await service.read_register("ehp", "FlowTemp") == "38.69;ok"


# Intent: the hot water mode and status of the geoTHERM reach sensors, one per value.
# Why: both lines hold several values, so they were skipped and the hot water device showed no data.
def test_hot_water_mode_and_status_are_split_into_sensors() -> None:
    graph = DISCOVERY.DiscoveryService.build_device_graph(load_find_lines(FIXTURE))
    hwc = {
        (entity.name, entity.field): entity
        for entity in FACTORY.EntityFactoryService().generate(graph)
        if entity.circuit == "hwc"
    }

    assert hwc[("Status", "temp_1")].raw_value == "51.38"
    assert hwc[("Status", "onoff")].raw_value == "off"
    assert hwc[("Mode", "hwcmode")].raw_value == "auto"
    assert hwc[("Mode", "temp")].raw_value == "45"
    assert ("Mode", "value") not in hwc and ("Status", "value") not in hwc


# Intent: a hot water mode that reads `off` is still a text sensor.
# Why: it became a binary sensor, and a second entity appeared once the mode read `auto`.
def test_hot_water_mode_off_stays_a_sensor() -> None:
    lines = [
        "hwc Mode = 45;off;disabled;hwc;00;night" if line.startswith("hwc Mode ") else line
        for line in load_find_lines(FIXTURE)
    ]
    graph = DISCOVERY.DiscoveryService.build_device_graph(lines)
    fields = {
        entity.field: entity.entity_type
        for entity in FACTORY.EntityFactoryService().generate(graph)
        if (entity.circuit, entity.name) == ("hwc", "Mode")
    }

    assert fields["hwcmode"] == fields["hwcmode_1"] == "sensor"


# Intent: the three hot water temperatures carry the names the reporter reads on the unit.
# Why: the maximum of 80 was called the setpoint and the current temperature had no name of its own.
def test_hot_water_temperature_names() -> None:
    graph = DISCOVERY.DiscoveryService.build_device_graph(load_find_lines(FIXTURE))
    status = {
        entity.field: (entity.meta.friendly_name, entity.enabled_by_default)
        for entity in FACTORY.EntityFactoryService().generate(graph)
        if (entity.circuit, entity.name) == ("hwc", "Status")
    }

    assert status["temp"] == ("Maximum Temperature", False)
    assert status["temp_1"] == ("Current Temperature", True)
    assert status["temp_2"] == ("Desired Temperature", True)

"""Issue #306: field entities for the controller's `hmu.SetMode` request, on the exact `hmu` circuit only."""

from __future__ import annotations

import sys

from tests import _component_loader  # noqa: F401 — loads the shared modules once
from tests.fake_ebusd import load_find_lines

DISCOVERY = sys.modules["vaillant_ebus.backend.discovery_service"]
FACTORY = sys.modules["vaillant_ebus.backend.entity_factory"]
MAPPING = sys.modules["vaillant_ebus.backend.mapping"]
MODELS = sys.modules["vaillant_ebus.backend.models"]

VRC700_FIXTURE = "community/vrc700_issue217_2026-11-03_122414_discovery.yaml"
HMUX0_FIXTURE = "community/arotherm_hmux0_dhw_holiday_discovery.yaml"
BAI_FIXTURE = "community/ecotec_vrt380_ctlv2_discovery.yaml"
FLAGS = ("disablehc", "disablehwctapping", "disablehwcload", "remotecontrolhcpump", "releasebackup", "releasecooling")


# Intent: Generate the SetMode entities of a capture from its find lines (plus extra lines), keyed by field.
# Why: the tests in this file share it.
def _setmode_entities(fixture: str, extra: list[str] | None = None) -> dict[str, object]:
    graph = DISCOVERY.DiscoveryService.build_device_graph(load_find_lines(fixture) + (extra or []))
    return {
        entity.field: entity
        for entity in FACTORY.EntityFactoryService().generate(graph)
        if entity.name.casefold() == "setmode"
    }


# Intent: the VRC 700 capture's `hmu SetMode` gives one entity per field, flags as binary sensors.
# Why: issue #306 - 1.18.4 skipped the opaque `a;b;c` value, so the backup heater release was nowhere visible.
def test_issue306_setmode_fields_on_hmu() -> None:
    entities = _setmode_entities(VRC700_FIXTURE)

    assert "value" not in entities
    assert entities["hcmode"].raw_value == "auto"
    assert entities["flowtempdesired"].raw_value == "32.0"
    assert entities["flowtempdesired"].enabled_by_default is False
    for flag in FLAGS:
        assert entities[flag].meta.entity_type == "binary_sensor", flag
    assert entities["disablehwctapping"].raw_value == "1"
    assert entities["releasebackup"].raw_value == "0"
    assert entities["releasebackup"].unique_id == "ebusd_hmu_setmode_releasebackup"


# Intent: a hot water target of `-` is no data, not a value.
# Why: issue #306 - `hwctempdesired` is `-` while there is no hot water request.
def test_issue306_dash_field_is_unavailable() -> None:
    entities = _setmode_entities(VRC700_FIXTURE)

    assert entities["hwctempdesired"].raw_value == "-"
    assert entities["hwctempdesired"].enabled_by_default is False


# Intent: an HMUX0 and a boiler with a `SetMode` of the same shape get no SetMode fields.
# Why: the layout is evidenced on the exact `hmu` circuit; the alias lookup must not hand it to other devices.
def test_issue306_no_setmode_fields_on_hmux0_or_bai() -> None:
    assert MAPPING.multi_field_fields("hmux0.SetMode") is None
    assert MAPPING.multi_field_fields("bai.SetMode") is None
    assert not any(field in FLAGS for field in _setmode_entities(HMUX0_FIXTURE))
    assert not any(field in FLAGS for field in _setmode_entities(BAI_FIXTURE))


# Intent: a SetMode value with another number of parts gives no field values.
# Why: a shifted split would show a flow temperature as a flag; another length is another layout.
def test_issue306_other_layout_gives_no_field_values() -> None:
    values = MAPPING.split_multi_field("hmu.SetMode", "auto;32.0;-;-;0;1;1;0;0")

    assert values["value"] == "auto;32.0;-;-;0;1;1;0;0"
    assert all(values[field] is None for field in ("hcmode", *FLAGS))


# Intent: the cooling and heating checks of `models.py` read SetMode as before.
# Why: they read `hmu.SetMode.value` by index; the new field keys must not change that value.
def test_issue306_setmode_value_users_unchanged() -> None:
    raw = "auto;32.5;-;-;0;1;1;0;0;1"
    values = {f"hmu.SetMode.{field}": value for field, value in MAPPING.split_multi_field("hmu.SetMode", raw).items()}

    assert values["hmu.SetMode.value"] == raw
    assert MODELS._setmode_release_cooling(values, "hmu") is True
    assert MODELS._setmode_heating_request(values, "hmu") is True

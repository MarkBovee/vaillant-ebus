"""Translated entity names: the key lookup, the English entity id and the translation files."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest
from vaillant_ebus.backend.entity_name_keys import ENTITY_NAMES  # noqa: E402
from vaillant_ebus.backend.entity_names import translation_ref  # noqa: E402

from tests._component_loader import COMPONENT_PATH
from tests.fake_ebusd import FIXTURES_DIR, load_find_lines
from tests.test_sensor import _coordinator, _desc

NAMING = sys.modules["vaillant_ebus.entity_naming"]
SENSOR = sys.modules["vaillant_ebus.sensor"]
DISCOVERY = sys.modules["vaillant_ebus.backend.discovery_service"]
FACTORY = sys.modules["vaillant_ebus.backend.entity_factory"]
FILES = ("strings.json", "translations/en.json", "translations/de.json")
GENERATOR_PATH = Path(__file__).parents[1] / "tools" / "entity_translations.py"


# Intent: load the translation generator tool as a module for the name tests.
# Why: the tool lives outside the package, so it is loaded by path, like the audit tool tests do.
def _generator():
    spec = importlib.util.spec_from_file_location("entity_translations_tool", GENERATOR_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Intent: build a real sensor entity whose register metadata carries the given English name.
# Why: the naming path must run on a real entity, not on a stub that skips it.
def _sensor(name: str):
    description = _desc()
    description.meta.friendly_name = name
    return SENSOR.EbusdSensor(_coordinator({}), description, "uid", None)


# Intent: a listed name resolves to its key, numbered names carry the number as a placeholder.
# Why: one translation must serve every heating circuit and zone.
@pytest.mark.parametrize(
    ("name", "platform", "expected"),
    [
        ("Water Pressure", "sensor", ("water_pressure", {})),
        ("Flow Temperature (HC1)", "sensor", ("flow_temperature_hc_n", {"circuit": "1"})),
        ("Flow Temperature (HC12)", "sensor", ("flow_temperature_hc_n", {"circuit": "12"})),
        ("Day Temperature (Z2)", "number", ("day_temperature_z_n", {"zone": "2"})),
        ("Zone 3 Holiday Start", "date", ("zone_n_holiday_start", {"zone": "3"})),
        ("Cooling Program 2", "calendar", ("cooling_program_n", {"zone": "2"})),
        ("Room Temperature Zone 2", "sensor", ("room_temperature_zone_2", {})),
        # Issue #280: the VRC 700 hybrid settings were shown without a translation key on 1.18.3.
        ("Hybrid Manager", "sensor", ("hybrid_manager", {})),
        ("Backup Heater For", "sensor", ("backup_heater_for", {})),
        ("Alternative Point", "sensor", ("alternative_point", {})),
        ("Water Pressure", "switch", None),
        ("Flow Temperature (Z1)", "sensor", None),
        ("My own name", "sensor", None),
    ],
)
def test_translation_ref(name, platform, expected) -> None:
    assert translation_ref(name, platform) == expected


# Intent: a translated sensor sets the key, leaves `_attr_name` unset and suggests the English object id.
# Why: `_attr_name` would win over the translation, and a German object id would break shared automations.
def test_translated_sensor_keeps_english_object_id() -> None:
    entity = _sensor("Flow Temperature (HC2)")

    assert entity._attr_translation_key == "flow_temperature_hc_n"
    assert entity._attr_translation_placeholders == {"circuit": "2"}
    assert getattr(entity, "_attr_name", None) is None
    assert entity.suggested_object_id == "Flow Temperature (HC2)"


# Intent: a name without a translation is shown as before.
# Why: unmapped registers and YAML names must not lose their name.
def test_unknown_name_stays_literal() -> None:
    entity = _sensor("My own name")

    assert entity._attr_name == "My own name"
    assert getattr(entity, "_attr_translation_key", None) is None


# Intent: the generated files match the source file.
# Why: a hand-edited or stale generated file would show a wrong or missing name.
def test_generated_files_are_up_to_date() -> None:
    stale = [
        str(path.name)
        for path, content in _generator().expected_files().items()
        if path.read_text(encoding="utf-8") != content
    ]

    assert stale == [], "run: python tools/entity_translations.py"


# Intent: every name has a text in each file; English equals the source name and the placeholders match.
# Why: a missing text or placeholder leaves the entity without a proper name.
@pytest.mark.parametrize("filename", FILES)
def test_translation_files_cover_every_key(filename) -> None:
    section = json.loads((COMPONENT_PATH / filename).read_text(encoding="utf-8"))["entity"]

    for english, (key, platforms) in ENTITY_NAMES.items():
        for platform in platforms:
            text = section[platform][key]["name"]
            assert text.strip()
            assert re.findall(r"{\w+}", text) == re.findall(r"{\w+}", english)
            if filename != "translations/de.json":
                assert text == english
    assert sum(len(platforms) for _, platforms in ENTITY_NAMES.values()) == sum(
        len(items) for items in section.values()
    )


# Intent: every entity name the factory builds from a community capture has a German text for its platform.
# Why: a name without a translation would silently stay English; this lists the gaps when a name is added.
def test_every_fixture_entity_name_is_translated() -> None:
    missing: set[tuple[str, str]] = set()
    for fixture in sorted((FIXTURES_DIR / "community").glob("*.yaml")):
        for after in (False, True):
            try:
                lines = load_find_lines(f"community/{fixture.name}", after=after)
            except ValueError:  # a capture without find lines, such as dumpvalues.yaml
                continue
            graph = DISCOVERY.DiscoveryService.build_device_graph(lines)
            for entity in FACTORY.EntityFactoryService().generate(graph):
                name = entity.meta.friendly_name
                platform = entity.entity_type or "sensor"
                if name and translation_ref(name, platform) is None:
                    missing.add((platform, name))

    assert sorted(missing) == []


# Intent: device names resolve to a key; zone and heating circuit numbers become a placeholder.
# Why: one translation must serve every zone and heating circuit device.
@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Domestic Hot Water", ("domestic_hot_water", {})),
        ("Vaillant sensoCOMFORT Control", ("vaillant_sensocomfort_control", {})),
        ("Zone 2", ("zone_n", {"number": "2"})),
        ("Heating Circuit 3", ("heating_circuit_n", {"number": "3"})),
        ("Vaillant VR_71", None),
    ],
)
def test_device_name_ref(name, expected) -> None:
    from vaillant_ebus.backend.device_names import device_name_ref

    assert device_name_ref(name) == expected


# Intent: every device name has a text in each file and the German texts the owner chose are used.
# Why: a device without a text would show its translation key as its name.
@pytest.mark.parametrize("filename", FILES)
def test_device_names_are_translated(filename) -> None:
    from vaillant_ebus.backend.device_name_keys import DEVICE_NAMES

    section = json.loads((COMPONENT_PATH / filename).read_text(encoding="utf-8"))["device"]

    assert set(section) == set(DEVICE_NAMES.values())
    if filename == "translations/de.json":
        assert section["domestic_hot_water"]["name"] == "Warmwasser"
        assert section["vaillant_sensocomfort_control"]["name"] == "Vaillant sensoCOMFORT Steuerung"
        assert section["vaillant_arotherm_heat_pump"]["name"] == "Vaillant aroTHERM Wärmepumpe"


# Intent: the empty error answer `none` has a German state text, and English keeps `none`.
# Why: the frontend looks the state up by its exact value; the key must be lower case for hassfest.
def test_none_state_is_translated() -> None:
    german = json.loads((COMPONENT_PATH / "translations/de.json").read_text(encoding="utf-8"))
    english = json.loads((COMPONENT_PATH / "translations/en.json").read_text(encoding="utf-8"))

    assert german["entity"]["sensor"]["error"]["state"] == {"none": "keine"}
    assert english["entity"]["sensor"]["error"]["state"] == {"none": "none"}


# Intent: a new translated entity gets the entity id from the English device and entity names.
# Why: Home Assistant would take the German names of a German system and break shared automations.
def test_new_entity_id_uses_english_names() -> None:
    class Base:
        entity_id = None

        # Intent: stand in for the Home Assistant hook that runs when the platform adds the entity.
        # Why: the entity id must be set without a running Home Assistant platform.
        def add_to_platform_start(self, hass, platform, parallel_updates) -> None:
            return None

    class Entity(NAMING.TranslatedNameMixin, Base):
        pass

    entity = Entity()
    entity._attr_device_info = {"name": "Vaillant aroTHERM heat pump"}
    entity._set_entity_name("Flow Temperature (HC1)", "sensor")
    entity.add_to_platform_start(None, type("Platform", (), {"domain": "sensor"})(), None)

    assert entity.entity_id == "sensor.vaillant_arotherm_heat_pump_flow_temperature_hc1"

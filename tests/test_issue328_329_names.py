"""Issues #328 and #329: the `ContinuosHeating` spelling and the bare `SFMode` registers get readable names."""

from __future__ import annotations

import sys
from unittest.mock import MagicMock

import pytest

from tests import test_coordinator as tc  # noqa: F401 — loads the shared modules once
from tests.fake_ebusd import load_find_lines

DISCOVERY = sys.modules["vaillant_ebus.backend.discovery_service"]
FACTORY = sys.modules["vaillant_ebus.backend.entity_factory"]
MAPPING = sys.modules["vaillant_ebus.backend.mapping"]

from vaillant_ebus.sensor import EbusdSensor  # noqa: E402

BASV = "community/arotherm_basv_boost_on_discovery.yaml"


# Intent: generate the entities of a capture, keyed by circuit and register name.
# Why: the tests look up single entities that a real `find` capture produces.
def _entities(fixture: str) -> dict[str, object]:
    graph = DISCOVERY.DiscoveryService.build_device_graph(load_find_lines(fixture))
    return {f"{e.circuit}.{e.name}": e for e in FACTORY.EntityFactoryService().generate(graph)}


# Intent: the `ContinuosHeating` line of a real capture ends in a sensor named like `ContinuousHeating` that shows off.
# Why: issue #328 - `15.700` spells the message with a typo, so it showed the raw name and the value `-26`.
def test_continuos_heating_is_named_and_shows_off() -> None:
    desc = _entities(BASV)["basv.ContinuosHeating"]
    coordinator = MagicMock()
    coordinator.data = {"ebusd": {"basv.ContinuosHeating.value": desc.raw_value}}
    sensor = EbusdSensor(coordinator, desc, "uid", MagicMock())
    assert desc.raw_value == "-26"
    assert sensor.english_name == "Continuous Heating"
    assert sensor.native_value == "off"


# Intent: every `SFMode` register found in the captures has a "Special Function" name.
# Why: issue #329 - bare and per-circuit `SFMode` rows showed the raw register name.
@pytest.mark.parametrize(
    ("fixture", "key", "expected"),
    [
        (BASV, "basv.SFMode", "Special Function"),
        ("community/bai00_vrc470_2026-12-10_162249_discovery.yaml", "470.Hc1SFMode", "Special Function (HC1)"),
        ("community/ecotec_b7v_discussion31_2026-10-21_205103_discovery.yaml", "b7v.SFMode", "Special Function"),
        ("community/ecotec_b7v_discussion31_2026-10-21_205103_discovery.yaml", "b7v.Z1SFMode", "Zone Special Function"),
    ],
)
def test_special_function_registers_are_named(fixture: str, key: str, expected: str) -> None:
    assert _entities(fixture)[key].meta.friendly_name == expected


# Intent: a label adds no register to the map, so nothing new is read, probed in a dump or kept because of it.
# Why: a map entry for these names would have read them on controllers that lack them.
def test_labels_are_not_register_map_entries() -> None:
    names = {key.split(".", 1)[1].casefold() for key in MAPPING.REGISTER_MAP}
    assert "continuosheating" not in names
    assert "sfmode" not in names
    assert not any(name.startswith("hc") and name.endswith("sfmode") for name in names)

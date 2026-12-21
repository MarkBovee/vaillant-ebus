"""Issue #280 follow-up: the VRC 700 hybrid settings keep their names when ebusd lists them as its own messages."""

from __future__ import annotations

import sys

from tests import _component_loader  # noqa: F401 — loads the shared modules once
from tests.fake_ebusd import load_find_lines

DISCOVERY = sys.modules["vaillant_ebus.backend.discovery_service"]
FACTORY = sys.modules["vaillant_ebus.backend.entity_factory"]

FIXTURE = "community/vrc700_issue217_2026-11-03_122414_discovery.yaml"
# The values the reporter's `find` listed after his own definitions (1.18.4 comment of 2026-12-15).
NATIVE_LINES = ["700 HcAlternativePoint = 2", "700 HybridManager = bivalence", "700 BackupBoiler = heat"]
EXPECTED = {
    "HcAlternativePoint": "Alternative Point",
    "HybridManager": "Hybrid Manager",
    "BackupBoiler": "Backup Heater For",
}


# Intent: Generate the entity descriptions of the VRC 700 capture plus extra `find` lines, from the find lines on.
# Why: the tests in this file share it.
def _entities(extra: list[str], fixture: str = FIXTURE) -> dict[str, object]:
    graph = DISCOVERY.DiscoveryService.build_device_graph(load_find_lines(fixture) + extra)
    return {entity.name: entity for entity in FACTORY.EntityFactoryService().generate(graph)}


# Intent: native hybrid settings of the VRC 700 SW0614 owner get the profile name and diagnostic category.
# Why: issue #280 - on 1.18.4 the factory applied the profile only to temporary reads, so the reporter's native rows
#      showed `HcAlternativePoint` without category or the -21 = off label.
def test_issue280_native_hybrid_settings_use_profile_metadata() -> None:
    entities = _entities(NATIVE_LINES)

    for name, friendly in EXPECTED.items():
        entity = entities[name]
        assert entity.meta.friendly_name == friendly, name
        assert entity.meta.entity_category == "diagnostic", name
        assert not entity.temporary
        assert entity.unique_id == FACTORY.description_unique_id("700", name)
    assert entities["HcAlternativePoint"].meta.value_labels["-21"] == "off"


# Intent: the same register names on a controller that is not the profile owner keep the generic metadata.
# Why: the profile is evidence for VRC 700 SW0614 only; another controller must not get its labels.
def test_issue280_profile_metadata_absent_on_other_controller() -> None:
    fixture = "community/ctlv3_sw0808_issue256_2026-11-23_discovery.yaml"
    entities = _entities(["ctlv3 HcAlternativePoint = 2"], fixture)

    entity = entities.get("HcAlternativePoint")
    assert entity is None or entity.meta.friendly_name != "Alternative Point"

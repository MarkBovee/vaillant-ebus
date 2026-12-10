"""Preview-bound selection for the two registry cleanup flows."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import voluptuous as vol
from homeassistant.helpers import selector

from . import cleanup


@dataclass(frozen=True)
class CleanupPreview:
    """The displayed candidates and their registry state at preview time."""

    report: cleanup.OrphanReport
    entities: dict[str, tuple[str, ...]]
    devices: dict[str, tuple[str, ...]]


@dataclass(frozen=True)
class CleanupSelection:
    """Candidates explicitly selected and still eligible at confirmation."""

    entities: tuple[str, ...]
    dormant: tuple[str, ...]
    devices: tuple[str, ...]


# Snapshot every displayed candidate, including custom settings that can change while the form is open.
def make_preview(report: cleanup.OrphanReport, registry: Any, devices: Sequence[Any]) -> CleanupPreview:
    rows = (*report.orphans, *report.customized_orphans, *report.ambiguous_zones, *report.dormant)
    entries = {item.entity_id: registry.async_get(item.entity_id) for item in rows}
    fingerprints = {
        key: cleanup.registry_snapshot(entry, cleanup.ENTITY_SNAPSHOT_FIELDS)
        for key, entry in entries.items()
        if entry is not None
    }
    displayed_devices = {item.device_id for item in report.empty_devices}
    device_fingerprints = {
        device.id: cleanup.registry_snapshot(device, cleanup.DEVICE_SNAPSHOT_FIELDS)
        for device in devices
        if device.id in displayed_devices
    }
    return CleanupPreview(report, fingerprints, device_fingerprints)


# Build a separate, initially empty multi-select for each kind of cleanup action.
def form_schema(preview: CleanupPreview) -> vol.Schema:
    report = preview.report
    groups = {
        "entities": [(item.entity_id, item.label) for item in report.orphans],
        "customized_entities": [(item.entity_id, item.label) for item in report.customized_orphans],
        "zone_entities": [(item.entity_id, item.label) for item in report.ambiguous_zones],
        "dormant": [(item.entity_id, item.label) for item in report.dormant],
        "devices": [(item.device_id, item.label) for item in report.empty_devices],
    }
    fields: dict[Any, Any] = {}
    for key, items in groups.items():
        if items:
            options = [{"value": item_id, "label": f"{label} ({item_id})"} for item_id, label in items]
            fields[vol.Optional(key, default=[])] = selector.SelectSelector({"options": options, "multiple": True})
    return vol.Schema(fields)


# Refuse the whole selection if any item was not shown or changed identity, eligibility or user settings.
def resolve_selection(
    preview: CleanupPreview,
    current: cleanup.OrphanReport,
    registry: Any,
    devices: Sequence[Any],
    user_input: Mapping[str, Any],
) -> CleanupSelection | None:
    groups = {
        "entities": (preview.report.orphans, current.orphans),
        "customized_entities": (preview.report.customized_orphans, current.customized_orphans),
        "zone_entities": (preview.report.ambiguous_zones, current.ambiguous_zones),
        "dormant": (preview.report.dormant, current.dormant),
        "devices": (preview.report.empty_devices, current.empty_devices),
    }
    selected: dict[str, tuple[str, ...]] = {}
    current_devices = {device.id: device for device in devices}
    for key, (before, after) in groups.items():
        values = user_input.get(key, [])
        if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
            return None
        previous = {getattr(item, "device_id" if key == "devices" else "entity_id"): item for item in before}
        now = {getattr(item, "device_id" if key == "devices" else "entity_id"): item for item in after}
        for item_id in values:
            if item_id not in previous or previous[item_id] != now.get(item_id):
                return None
            entry = current_devices.get(item_id) if key == "devices" else registry.async_get(item_id)
            fingerprints = preview.devices if key == "devices" else preview.entities
            fields = cleanup.DEVICE_SNAPSHOT_FIELDS if key == "devices" else cleanup.ENTITY_SNAPSHOT_FIELDS
            if (
                entry is None
                or item_id not in fingerprints
                or cleanup.registry_snapshot(entry, fields) != fingerprints[item_id]
            ):
                return None
        selected[key] = tuple(dict.fromkeys(values))
    return CleanupSelection(
        (*selected["entities"], *selected["customized_entities"], *selected["zone_entities"]),
        selected["dormant"],
        selected["devices"],
    )


# Apply only confirmed candidates; the removal helpers recheck registry snapshots before each change.
def apply_selection(
    selection: CleanupSelection,
    preview: CleanupPreview,
    registry: Any,
    device_registry: Any,
    devices: Sequence[Any],
    states: Any,
    domain: str,
    entry_id: str,
    disabler: Any,
) -> tuple[cleanup.RemovalResult, int]:
    selected_devices = {device_id: preview.devices[device_id] for device_id in selection.devices}
    removed = cleanup.remove_orphans(
        registry, device_registry, domain, entry_id, selection.entities, devices, preview.entities, selected_devices
    )
    switched = cleanup.disable_dormant(
        registry, selection.dormant, disabler, expected_entities=preview.entities, states=states
    )
    return removed, switched

"""Preview-bound selection for the two registry cleanup flows."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import voluptuous as vol
from homeassistant.helpers import selector

from . import cleanup

# Tick box of the first step -> the group it selects as a whole. Customized and possibly active zone entities have no
# tick box on purpose: removing them is only ever an item by item choice.
BULK_FIELDS = {"all_entities": "entities", "all_dormant": "dormant", "all_devices": "devices"}
CHOOSE_FIELD = "choose_individually"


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


# List the displayed candidates of every selection group as (id, label) pairs.
def _group_items(report: cleanup.OrphanReport) -> dict[str, list[tuple[str, str]]]:
    return {
        "entities": [(item.entity_id, item.label) for item in report.orphans],
        "customized_entities": [(item.entity_id, item.label) for item in report.customized_orphans],
        "zone_entities": [(item.entity_id, item.label) for item in report.ambiguous_zones],
        "dormant": [(item.entity_id, item.label) for item in report.dormant],
        "devices": [(item.device_id, item.label) for item in report.empty_devices],
    }


# Report whether the first step has any tick box to show; without one the flow opens the item lists directly.
def has_bulk_groups(preview: CleanupPreview) -> bool:
    groups = _group_items(preview.report)
    return any(groups[group] for group in BULK_FIELDS.values())


# Report whether the item lists must follow the first step: the user asked for them, or some candidates can only be
# picked there.
def needs_item_step(preview: CleanupPreview, user_input: Mapping[str, Any]) -> bool:
    report = preview.report
    return user_input.get(CHOOSE_FIELD) is True or bool(report.customized_orphans or report.ambiguous_zones)


# Turn the ticked boxes into the ids of the previewed groups, so "all" never includes a later arrival.
def bulk_picks(preview: CleanupPreview, user_input: Mapping[str, Any]) -> dict[str, list[str]]:
    groups = _group_items(preview.report)
    return {
        group: [item_id for item_id, _label in groups[group]]
        for field, group in BULK_FIELDS.items()
        if user_input.get(field) is True and groups[group]
    }


# Build the first step: one unticked box per group that can be taken as a whole. The box to open the item lists is
# left out when those lists follow anyway.
def bulk_schema(preview: CleanupPreview) -> vol.Schema:
    groups = _group_items(preview.report)
    fields: dict[Any, Any] = {
        vol.Optional(field, default=False): bool for field, group in BULK_FIELDS.items() if groups[group]
    }
    if not needs_item_step(preview, {}):
        fields[vol.Optional(CHOOSE_FIELD, default=False)] = bool
    return vol.Schema(fields)


# Build a separate multi-select for each kind of cleanup action, prefilled with what the first step picked.
# The prefill is a suggested value with an empty default: a list the user clears may be left out of the submit, and a
# prefilled default would then select everything again.
def form_schema(preview: CleanupPreview, picks: Mapping[str, list[str]] | None = None) -> vol.Schema:
    fields: dict[Any, Any] = {}
    for key, items in _group_items(preview.report).items():
        if items:
            options = [{"value": item_id, "label": f"{label} ({item_id})"} for item_id, label in items]
            suggested = {"suggested_value": (picks or {}).get(key, [])}
            fields[vol.Optional(key, default=[], description=suggested)] = selector.SelectSelector(
                {"options": options, "multiple": True}
            )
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

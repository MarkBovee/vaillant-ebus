"""One-time move of the device registry to identifiers per config entry (#273).

Home Assistant has two device models. From 2026.8 a device has one `config_entry_id` and core has already split shared
devices, so the identifier is only renamed. Older cores share one device between all entries that use the identifier,
and detaching an entry from it removes that entry's entities still on the device. So a shared device is split: a new
device for this entry, its entities moved there, and only then the old one detached.

Entities are never removed, and unique ids and entity ids stay. A rerun after a partial run finishes the work.
"""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry, entity_registry

from .const import DOMAIN
from .device_ids import device_identifier

_LOGGER = logging.getLogger(__name__)


# Move every device of one entry to this entry's identifiers. Return False when a device failed, so the caller keeps
# the old minor version and the next start tries again. Never raises for a single device: the entry must still load.
def migrate_device_identifiers(hass: HomeAssistant, entry_id: str) -> bool:
    devices: Any = device_registry.async_get(hass)
    entities: Any = entity_registry.async_get(hass)
    entry_ids = {entry.entry_id for entry in hass.config_entries.async_entries(DOMAIN)} | {entry_id}
    complete = True
    for device in list(device_registry.async_entries_for_config_entry(devices, entry_id)):
        try:
            _migrate_device(devices, entities, device, entry_id, entry_ids)
        except Exception:
            _LOGGER.exception("Could not move device %s to the identifier of this config entry", device.id)
            complete = False
    # A second pass, because a parent can be split after its children were handled.
    for device in list(device_registry.async_entries_for_config_entry(devices, entry_id)):
        try:
            _relink_parent(devices, device, entry_id, entry_ids)
        except Exception:
            _LOGGER.exception("Could not link device %s to its parent", device.id)
            complete = False
    return complete


# Return the circuit names of the identifiers that do not carry any entry id yet.
def _bare_circuits(device: Any, entry_ids: set[str]) -> set[str]:
    prefixes = tuple(f"{entry_id}_" for entry_id in entry_ids)
    return {str(value) for domain, value in device.identifiers if domain == DOMAIN and not value.startswith(prefixes)}


# Find the device of this entry that carries one of the identifiers, with the lookup of either device model.
def _find_device(devices: Any, identifiers: set[tuple[str, str]], entry_id: str) -> Any:
    scoped = hasattr(type(devices), "async_get_device_by_identifier")
    for identifier in sorted(identifiers):
        found = (
            devices.async_get_device_by_identifier(identifier, entry_id)
            if scoped
            else devices.async_get_device(identifiers={identifier})
        )
        if found is not None:
            return found
    return None


# Give one device this entry's identifiers: rename it, or move the entry's entities to a device that has them.
def _migrate_device(devices: Any, entities: Any, device: Any, entry_id: str, entry_ids: set[str]) -> None:
    bare = _bare_circuits(device, entry_ids)
    if not bare:
        return
    targets = {device_identifier(DOMAIN, entry_id, circuit) for circuit in bare}
    renamed = (set(device.identifiers) - {(DOMAIN, circuit) for circuit in bare}) | targets
    # Only the older model lacks `config_entry_id`; reading `config_entries` is deprecated where a device has one owner.
    shared_model = getattr(device, "config_entry_id", None) is None
    # A foreign integration on the device does not count: only another system of this integration needs the old one.
    shared = shared_model and bool(set(device.config_entries) & (entry_ids - {entry_id}))
    target = _find_device(devices, targets, entry_id)
    if target is None or target.id == device.id:
        if not shared:
            devices.async_update_device(device.id, new_identifiers=renamed)
            return
        target = _create_device(devices, device, targets, entry_id)
    elif shared_model and entry_id not in target.config_entries:
        devices.async_update_device(target.id, add_config_entry_id=entry_id)
    # User fields go first: updating the device after the move would act on the moved entities as well.
    _copy_user_fields(devices, device, target)
    for row in list(entities.entities.values()):
        if row.device_id == device.id and row.config_entry_id == entry_id:
            entities.async_update_entity(row.entity_id, device_id=target.id)
    if shared:
        devices.async_update_device(device.id, remove_config_entry_id=entry_id)


# Create this entry's copy of a shared device on the older model. Only a user disable is carried over.
def _create_device(devices: Any, device: Any, identifiers: set[tuple[str, str]], entry_id: str) -> Any:
    return devices.async_get_or_create(
        config_entry_id=entry_id,
        identifiers=identifiers,
        name=device.name,
        manufacturer=device.manufacturer,
        model=device.model,
        sw_version=device.sw_version,
        hw_version=device.hw_version,
        disabled_by=device.disabled_by if _disabled_by_user(device) else None,
    )


# Report whether the user switched the device off.
def _disabled_by_user(device: Any) -> bool:
    return str(getattr(device.disabled_by, "value", device.disabled_by)) == "user"


# Fill the empty user fields of the target from the old device and keep what the target already has.
def _copy_user_fields(devices: Any, source: Any, target: Any) -> None:
    changes: dict[str, Any] = {}
    if source.area_id and not target.area_id:
        changes["area_id"] = source.area_id
    if source.name_by_user and not target.name_by_user:
        changes["name_by_user"] = source.name_by_user
    if source.labels and not target.labels:
        changes["labels"] = set(source.labels)
    if source.via_device_id and not target.via_device_id:
        changes["via_device_id"] = source.via_device_id
    if _disabled_by_user(source) and target.disabled_by is None:
        changes["disabled_by"] = source.disabled_by
    if changes:
        devices.async_update_device(target.id, **changes)


# Point a child at this entry's parent device when it still points at a shared or bare one.
def _relink_parent(devices: Any, device: Any, entry_id: str, entry_ids: set[str]) -> None:
    parent = devices.async_get(device.via_device_id) if device.via_device_id else None
    if parent is None:
        return
    circuits = _bare_circuits(parent, entry_ids)
    for domain, value in parent.identifiers:
        if domain != DOMAIN:
            continue
        for other in entry_ids:
            if str(value).startswith(f"{other}_"):
                circuits.add(str(value)[len(other) + 1 :])
    own = _find_device(devices, {device_identifier(DOMAIN, entry_id, circuit) for circuit in circuits}, entry_id)
    if own is not None and own.id != parent.id:
        devices.async_update_device(device.id, via_device_id=own.id)

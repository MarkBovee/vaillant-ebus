"""One-time migrations for breaking entity-platform changes."""

from __future__ import annotations

from typing import Any

LEGACY_DATE_REGISTER_NAMES = frozenset(
    (
        "Z1HolidayStartPeriod",
        "Z1HolidayEndPeriod",
        "HwcHolidayStartPeriod",
        "HwcHolidayEndPeriod",
        "ManualCoolingStartDate",
        "ManualCoolingEndDate",
    )
)


# Retire only the former datetime entities that the date platform replaces.
def remove_legacy_datetime_date_entities(registry: Any, entry_id: str, domain: str) -> None:
    legacy_unique_ids = {f"{entry_id}_{name.lower()}" for name in LEGACY_DATE_REGISTER_NAMES}
    for registry_entry in registry.entities.get_entries_for_config_entry_id(entry_id):
        if (
            registry_entry.platform == domain
            and registry_entry.unique_id in legacy_unique_ids
            and registry_entry.entity_id.startswith("datetime.")
        ):
            registry.async_remove(registry_entry.entity_id)


# Remove legacy sensor registry rows when discovery replaces them with selects.
# HA cannot safely retain two platform entities with the same unique ID.
def remove_legacy_room_temp_switch_sensor_entities(
    registry: Any,
    entry_id: str,
    domain: str,
    select_unique_ids: set[str],
) -> None:
    if not select_unique_ids:
        return
    for registry_entry in registry.entities.get_entries_for_config_entry_id(entry_id):
        if (
            registry_entry.platform == domain
            and registry_entry.unique_id in select_unique_ids
            and registry_entry.entity_id.startswith("sensor.")
        ):
            registry.async_remove(registry_entry.entity_id)


# Restore the legacy CTLV2 sensor after an integration disable caused by no-data startup.
# This register remains a supported CTLV2 sensor even when ebusd temporarily reports no value.
def enable_legacy_room_temp_switch_sensor_entities(
    registry: Any,
    entry_id: str,
    domain: str,
    sensor_unique_ids: set[str],
) -> None:
    if not sensor_unique_ids:
        return
    entries = getattr(registry.entities, "get_entries_for_config_entry_id", lambda _entry_id: [])(entry_id)
    for registry_entry in entries:
        if (
            registry_entry.platform == domain
            and registry_entry.unique_id in sensor_unique_ids
            and registry_entry.entity_id.startswith("sensor.")
            and registry_entry.disabled_by == "integration"
        ):
            registry.async_update_entity(registry_entry.entity_id, disabled_by=None)


# Disable stale room-temperature sensor entries from another controller alias.
# A CTLV3 select must not coexist with a restored CTLV2 sensor for the same logical control.
def disable_legacy_room_temp_switch_sensor_aliases(
    registry: Any,
    entry_id: str,
    domain: str,
    register_name: str,
) -> None:
    entries = getattr(registry.entities, "get_entries_for_config_entry_id", lambda _entry_id: [])(entry_id)
    suffix = f"_{register_name.casefold()}"
    for registry_entry in entries:
        if (
            registry_entry.platform == domain
            and registry_entry.entity_id.startswith("sensor.")
            and registry_entry.unique_id.casefold().endswith(suffix)
            and registry_entry.disabled_by != "user"
        ):
            registry.async_update_entity(registry_entry.entity_id, disabled_by="integration")


# Counters whose long-term statistics were recorded before the integration gave them a unit. Each row is
# (circuit, register, unit, unit class). Only the stored unit is relabelled; the recorded values stay as they are.
UNIT_RELABELED_COUNTERS: tuple[tuple[str, str, str, str], ...] = (
    ("ctlv2", "YieldTotal", "kWh", "energy"),
    # E7C room controller temperatures that were plain numbers before issue #281 (owner-tested: Home Assistant
    # suppressed the statistics of `DisplayedRoomTemp` after the unit changed from none to degC).
    *(
        ("e7c", name, "°C", "temperature")
        for name in (
            "RoomTemp",
            "DisplayedRoomTemp",
            "HeatingTempSet",
            "HeatingOverrideTemp",
            "VacationTempSet",
            "HeatingTemp1",
            "HeatingTemp2",
            "RoomTempMaxAllowed",
            "RoomTempCorr",
            "RoomTempCorrFact",
        )
    ),
)


# Decide whether a recorder metadata row still has no unit, so the stored unit must be relabelled.
# Only rows written by the recorder qualify; another source or a row that already has a unit stays untouched.
def statistics_needs_unit_relabel(metadata: dict[str, Any] | None) -> bool:
    if metadata is None:
        return False
    return metadata.get("source") == "recorder" and metadata.get("unit_of_measurement") in (None, "")

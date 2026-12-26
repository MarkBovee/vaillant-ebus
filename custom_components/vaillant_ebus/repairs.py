"""Repairs for Vaillant eBUS."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from homeassistant.components.repairs import ConfirmRepairFlow, RepairsFlow
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry, entity_registry
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.entity_registry import RegistryEntryDisabler

from . import cleanup, cleanup_selection
from .const import DOMAIN
from .recorded_history import async_history_entity_ids

if TYPE_CHECKING:
    from homeassistant.data_entry_flow import FlowResult

_LOGGER = logging.getLogger(__name__)

ISSUE_EBUSD_UNREACHABLE = "ebusd_unreachable"
ISSUE_DETECTION_INCOMPLETE = "detection_incomplete"
ISSUE_STALE_ENTITIES = "stale_entities"


# Provide the fix flow Home Assistant requires of every repairs platform module.
# Without `async_create_fix_flow` HA logs "Invalid repairs platform" and the fixable issue cannot be resolved.
async def async_create_fix_flow(
    hass: HomeAssistant, issue_id: str, data: dict[str, str | int | float | None] | None
) -> RepairsFlow:
    """Return the flow for one issue: a preview and removal for stale entities, a plain confirm otherwise.

    The ebusd repair stays confirm-only; the coordinator re-checks ebusd and recreates the issue if it is still down.
    """
    if issue_id == ISSUE_STALE_ENTITIES and data and data.get("entry_id"):
        return StaleEntitiesRepairFlow(str(data["entry_id"]))
    return ConfirmRepairFlow()


# Show cleanup candidates and act only on items selected from an unchanged preview.
class StaleEntitiesRepairFlow(RepairsFlow):
    """Preview and remove the stale Vaillant eBUS registry entities."""

    # Remember which config entry the issue belongs to.
    # The flow recomputes the stale entities of exactly that entry at each step.
    def __init__(self, entry_id: str) -> None:
        self._entry_id = entry_id
        self._cleanup_preview: cleanup_selection.CleanupPreview | None = None

    # Start at the confirmation step, which shows the preview.
    # The repair has one decision only, so there is no separate first screen.
    async def async_step_init(self, user_input: dict[str, str] | None = None) -> FlowResult:
        return await self.async_step_confirm()

    # First step: show the preview and take whole groups with one tick each.
    # Nothing may be removed before the user submits, and the list must be true at that moment.
    async def async_step_confirm(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        report = await self._async_cleanup_report()
        if report is None:
            return self.async_abort(reason="cleanup_unavailable")
        if user_input is None:
            if report.has_work:
                # The issue's counts date from the last 15-minute check; show what the dialog lists now (issue #305).
                await async_create_stale_entities(self.hass, self._entry_id, cleanup.report_placeholders(report))
            if not report.has_manual_work:
                return self.async_create_entry(data={})
            registry, _devices, device_entries = self._cleanup_registries()
            self._cleanup_preview = cleanup_selection.make_preview(report, registry, device_entries)
            if not cleanup_selection.has_bulk_groups(self._cleanup_preview):
                return self._show_items({})
            return self.async_show_form(
                step_id="confirm",
                data_schema=cleanup_selection.bulk_schema(self._cleanup_preview),
                description_placeholders=cleanup.report_placeholders(report),
            )
        if self._cleanup_preview is None:
            return self.async_abort(reason="selection_changed")
        picks = cleanup_selection.bulk_picks(self._cleanup_preview, user_input)
        if cleanup_selection.needs_item_step(self._cleanup_preview, user_input):
            return self._show_items(picks)
        return self._apply(report, picks)

    # Second step: pick item by item, starting from what the first step ticked.
    async def async_step_items(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        report = await self._async_cleanup_report()
        if report is None:
            return self.async_abort(reason="cleanup_unavailable")
        if user_input is None or self._cleanup_preview is None:
            return self.async_abort(reason="selection_changed")
        return self._apply(report, user_input)

    # Return the entity registry, the device registry and the device rows of this entry.
    def _cleanup_registries(self) -> tuple[Any, Any, list[Any]]:
        devices = device_registry.async_get(self.hass)
        entries = device_registry.async_entries_for_config_entry(devices, self._entry_id)
        return entity_registry.async_get(self.hass), devices, entries

    # Build the current cleanup report, or None while discovery cannot be trusted.
    async def _async_cleanup_report(self) -> cleanup.OrphanReport | None:
        coordinator = self.hass.data.get(DOMAIN, {}).get(self._entry_id)
        registry, _devices, device_entries = self._cleanup_registries()
        history = await async_history_entity_ids(self.hass, registry, self._entry_id)
        if history is None:
            return None
        report = cleanup.stale_report(registry, self.hass.states, self._entry_id, DOMAIN, coordinator, device_entries)
        if report is None or not await coordinator._async_bus_scan_settled():
            return None
        if self.hass.data.get(DOMAIN, {}).get(self._entry_id) is not coordinator:
            return None
        registry, _devices, device_entries = self._cleanup_registries()
        return cleanup.stale_report(
            registry, self.hass.states, self._entry_id, DOMAIN, coordinator, device_entries, history
        )

    # Show the item lists with the given groups already selected.
    def _show_items(self, picks: dict[str, list[str]]) -> FlowResult:
        assert self._cleanup_preview is not None
        return self.async_show_form(
            step_id="items",
            data_schema=cleanup_selection.form_schema(self._cleanup_preview, picks),
            description_placeholders=cleanup.report_placeholders(self._cleanup_preview.report),
        )

    # Apply the selected ids, but only while they still match the preview.
    def _apply(self, report: cleanup.OrphanReport, picked: dict[str, Any]) -> FlowResult:
        assert self._cleanup_preview is not None
        registry, devices, device_entries = self._cleanup_registries()
        selection = cleanup_selection.resolve_selection(self._cleanup_preview, report, registry, device_entries, picked)
        if selection is None:
            return self.async_abort(reason="selection_changed")
        if not (selection.entities or selection.dormant or selection.devices):
            return self.async_abort(reason="nothing_selected")
        removed, switched_off = cleanup_selection.apply_selection(
            selection,
            self._cleanup_preview,
            registry,
            devices,
            device_entries,
            self.hass.states,
            DOMAIN,
            self._entry_id,
            RegistryEntryDisabler.INTEGRATION,
        )
        _LOGGER.info(
            "Removed %d selected Vaillant eBUS entities and %d empty devices; switched off %d entities",
            removed.entities,
            removed.devices,
            switched_off,
        )
        return self.async_create_entry(data={})


# Create or update the fixable repair issue that is shown while ebusd is unreachable.
async def async_create_ebusd_unreachable(hass: HomeAssistant) -> None:
    """Create or update a repair issue for ebusd being unreachable."""
    ir.async_create_issue(
        hass,
        DOMAIN,
        ISSUE_EBUSD_UNREACHABLE,
        is_fixable=True,
        severity=ir.IssueSeverity.CRITICAL,
        translation_key=ISSUE_EBUSD_UNREACHABLE,
        learn_more_url="https://github.com/MarkBovee/vaillant-ebus#troubleshooting",
    )


# Remove the ebusd-unreachable repair issue.
# Once ebusd answers again the repair must not stay open.
async def async_dismiss_ebusd_unreachable(hass: HomeAssistant) -> None:
    """Dismiss the ebusd unreachable repair issue."""
    ir.async_delete_issue(hass, DOMAIN, ISSUE_EBUSD_UNREACHABLE)


# Remove the detection-incomplete repair issue.
# A successful discovery makes the stale detection warning untrue.
async def async_dismiss_detection_incomplete(hass: HomeAssistant) -> None:
    """Remove stale detection issues after a successful discovery."""
    ir.async_delete_issue(hass, DOMAIN, ISSUE_DETECTION_INCOMPLETE)


# Create or update the repair issue that lists the stale entities, the entities without data and empty devices.
# The issue carries the entry id for the fix flow and the counts and names (`cleanup.report_placeholders`) for the text.
async def async_create_stale_entities(hass: HomeAssistant, entry_id: str, placeholders: dict[str, str]) -> None:
    """Create or update the repair issue that lists stale entities for removal and dormant ones to switch off."""
    ir.async_create_issue(
        hass,
        DOMAIN,
        ISSUE_STALE_ENTITIES,
        is_fixable=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_STALE_ENTITIES,
        translation_placeholders=placeholders,
        data={"entry_id": entry_id},
    )


# Remove the stale entities repair issue.
# Once nothing is stale the repair must not stay open.
async def async_dismiss_stale_entities(hass: HomeAssistant) -> None:
    """Remove the stale entities repair issue once nothing is stale."""
    ir.async_delete_issue(hass, DOMAIN, ISSUE_STALE_ENTITIES)

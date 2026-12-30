"""Config flow for Vaillant eBUS."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import aiohttp
import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, OptionsFlow
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry, entity_registry
from homeassistant.helpers.entity_registry import RegistryEntryDisabler

from . import cleanup, cleanup_selection
from .const import (
    CONF_AWAY_DURATION,
    CONF_COOLING_DURATION,
    CONF_EBUSD_HOST,
    CONF_EBUSD_PORT,
    CONF_ENERGY_DIVISOR,
    CONF_QUICK_VETO_DURATION,
    CONF_QUICK_VETO_TEMP,
    CONF_SCAN_INTERVAL,
    DEFAULT_AWAY_DURATION,
    DEFAULT_COOLING_DURATION,
    DEFAULT_EBUSD_POLL_INTERVAL,
    DEFAULT_EBUSD_PORT,
    DEFAULT_ENERGY_DIVISOR,
    DEFAULT_QUICK_VETO_DURATION,
    DEFAULT_QUICK_VETO_TEMP,
    DISCOVERY_CANDIDATES,
    DISCOVERY_PORT,
    DISCOVERY_TIMEOUT,
    DOMAIN,
)
from .recorded_history import async_history_entity_ids


# Detect host IP from HA supervisor network info for auto-discovery
async def _get_host_ip() -> str:
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get("http://supervisor/network/info") as resp:
                data = await resp.json()
                for iface in data.get("data", {}).get("interfaces", []):
                    if iface.get("primary"):
                        for addr in iface.get("ipv4", {}).get("address", []):
                            ip = addr.split("/")[0]
                            if ip and ip != "127.0.0.1":
                                return ip
    except Exception:
        pass
    return ""


_LOGGER = logging.getLogger(__name__)


# Attempt a TCP connect + state command against one ebusd candidate.
# Returns (host, port, "acquired") on success, None on failure.
async def _probe_candidate(host: str, port: int = DISCOVERY_PORT) -> tuple[str, int, str] | None:
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port),
            timeout=DISCOVERY_TIMEOUT,
        )
        writer.write(b"s\n")
        await writer.drain()
        data = await asyncio.wait_for(reader.read(4096), timeout=DISCOVERY_TIMEOUT)
        writer.close()
        await writer.wait_closed()
        status = data.decode("utf-8", errors="replace").strip().lower()
        if "acquired" in status:
            return host, port, status
    except (OSError, TimeoutError, ConnectionError) as e:
        _LOGGER.debug("Probe failed for %s:%s: %s", host, port, e)
    return None


class VaillantConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 2
    MINOR_VERSION = 2

    # User-facing config step: probe host or auto-discover, then confirm
    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            host = user_input[CONF_EBUSD_HOST]
            port = user_input[CONF_EBUSD_PORT]

            result = await _probe_candidate(host, port)
            if result is None:
                errors["base"] = "cannot_connect"
            else:
                self._discovered_host = host
                self._discovered_port = port
                self._discovered_info = result[2]
                unique_id = f"ebusd_{host}:{port}"
                await self.async_set_unique_id(unique_id)
                self._abort_if_unique_id_configured()
                return await self.async_step_confirm()

        # Issue #273: with an entry configured, discovery finds that same ebusd on port 8888 again and aborts, or offers
        # it again under another host alias; a second ebusd is then only reachable through the form.
        if not errors and not self._async_current_entries():
            found = await self._try_discover()
            if found:
                host, port, info = found
                self._discovered_host = host
                self._discovered_port = port
                self._discovered_info = info
                return await self.async_step_confirm()

        defaults = {CONF_EBUSD_HOST: await _get_host_ip(), CONF_EBUSD_PORT: DEFAULT_EBUSD_PORT}
        return self.async_show_form(
            step_id="user",
            data_schema=_user_schema(defaults),
            errors=errors or None,
        )

    # Confirm step: show connection info and accept scan interval
    async def async_step_confirm(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if user_input is not None:
            return self._create_entry(self._discovered_host, self._discovered_port, user_input)

        return self.async_show_form(
            step_id="confirm",
            description_placeholders={
                "info": f"Connected to **{self._discovered_host}:{self._discovered_port}** — signal acquired."
            },
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_SCAN_INTERVAL,
                        default=DEFAULT_EBUSD_POLL_INTERVAL,
                    ): vol.All(vol.Coerce(int), vol.Range(min=10, max=300)),
                }
            ),
        )

    # Try all discovery candidates, return first ebusd with acquired signal
    async def _try_discover(self) -> tuple[str, int, str] | None:
        candidates = set(DISCOVERY_CANDIDATES)
        host_ip = await _get_host_ip()
        if host_ip:
            candidates.add(host_ip)
        for host in candidates:
            _LOGGER.debug("Probing ebusd candidate: %s", host)
            result = await _probe_candidate(host, DISCOVERY_PORT)
            if result is None:
                continue
            found_host, found_port, info = result
            _LOGGER.info("ebusd discovered at %s:%s", found_host, found_port)
            unique_id = f"ebusd_{found_host}:{found_port}"
            await self.async_set_unique_id(unique_id)
            self._abort_if_unique_id_configured()
            self._discovered_info = info
            return found_host, found_port, info

        _LOGGER.info("No ebusd discovered on candidates")
        return None

    # Create the config entry with host, port, and scan interval
    def _create_entry(
        self,
        host: str,
        port: int,
        user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        return self.async_create_entry(
            title="Vaillant eBUS (ebusd)",
            data={
                CONF_EBUSD_HOST: host,
                CONF_EBUSD_PORT: port,
                CONF_SCAN_INTERVAL: user_input.get(CONF_SCAN_INTERVAL, DEFAULT_EBUSD_POLL_INTERVAL)
                if user_input
                else DEFAULT_EBUSD_POLL_INTERVAL,
            },
        )

    # Return the options flow handler for this config entry
    @staticmethod
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return VaillantOptionsFlow(config_entry)


class VaillantOptionsFlow(OptionsFlow):
    # Initialize options flow with config entry
    def __init__(self, config_entry: ConfigEntry) -> None:
        self._config_entry = config_entry
        self._cleanup_preview: cleanup_selection.CleanupPreview | None = None

    # Menu: choose between settings, maintenance actions, and export dump
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        return self.async_show_menu(
            step_id="init",
            menu_options=["settings", "purge_entities", "rediscover", "export_dump"],
        )

    # First cleanup step: preview the candidates and take whole groups with one tick each.
    async def async_step_purge_entities(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        report = await self._async_cleanup_report()
        if report is None:
            return self.async_abort(reason="purge_unavailable")
        if user_input is None:
            if not report.has_manual_work:
                return self.async_abort(reason="nothing_to_purge")
            registry, devices = self._cleanup_registries()
            self._cleanup_preview = cleanup_selection.make_preview(report, registry, devices[1])
            if not cleanup_selection.has_bulk_groups(self._cleanup_preview):
                return self._show_purge_items({})
            return self.async_show_form(
                step_id="purge_entities",
                description_placeholders=cleanup.report_placeholders(report),
                data_schema=cleanup_selection.bulk_schema(self._cleanup_preview),
            )
        if self._cleanup_preview is None:
            return self.async_abort(reason="purge_selection_changed")
        picks = cleanup_selection.bulk_picks(self._cleanup_preview, user_input)
        if cleanup_selection.needs_item_step(self._cleanup_preview, user_input):
            return self._show_purge_items(picks)
        return self._apply_purge(report, picks)

    # Second cleanup step: pick item by item, starting from what the first step ticked.
    async def async_step_purge_items(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        report = await self._async_cleanup_report()
        if report is None:
            return self.async_abort(reason="purge_unavailable")
        if user_input is None or self._cleanup_preview is None:
            return self.async_abort(reason="purge_selection_changed")
        return self._apply_purge(report, user_input)

    # Return the entity registry and the device registry with the device rows of this entry.
    def _cleanup_registries(self) -> tuple[Any, tuple[Any, list[Any]]]:
        devices = device_registry.async_get(self.hass)
        entries = device_registry.async_entries_for_config_entry(devices, self._config_entry.entry_id)
        return entity_registry.async_get(self.hass), (devices, entries)

    # Build the current cleanup report, or None while discovery cannot be trusted.
    async def _async_cleanup_report(self) -> cleanup.OrphanReport | None:
        entry_id = self._config_entry.entry_id
        registry, (_devices, device_entries) = self._cleanup_registries()
        coordinator = self.hass.data.get(DOMAIN, {}).get(entry_id)
        history = await async_history_entity_ids(self.hass, registry, entry_id)
        if history is None:
            return None
        report = cleanup.stale_report(registry, self.hass.states, entry_id, DOMAIN, coordinator, device_entries)
        if report is None or not await coordinator._async_bus_scan_settled():
            _LOGGER.warning("Refusing to purge Vaillant eBUS entities without a settled, active discovery")
            return None
        if self.hass.data.get(DOMAIN, {}).get(entry_id) is not coordinator:
            return None
        registry, (_devices, device_entries) = self._cleanup_registries()
        return cleanup.stale_report(registry, self.hass.states, entry_id, DOMAIN, coordinator, device_entries, history)

    # Show the item lists with the given groups already selected.
    def _show_purge_items(self, picks: dict[str, list[str]]) -> FlowResult:
        assert self._cleanup_preview is not None
        return self.async_show_form(
            step_id="purge_items",
            description_placeholders=cleanup.report_placeholders(self._cleanup_preview.report),
            data_schema=cleanup_selection.form_schema(self._cleanup_preview, picks),
        )

    # Apply the selected ids, but only while they still match the preview.
    def _apply_purge(self, report: cleanup.OrphanReport, picked: dict[str, Any]) -> FlowResult:
        assert self._cleanup_preview is not None
        entry_id = self._config_entry.entry_id
        registry, (devices, device_entries) = self._cleanup_registries()
        selection = cleanup_selection.resolve_selection(self._cleanup_preview, report, registry, device_entries, picked)
        if selection is None:
            return self.async_abort(reason="purge_selection_changed")
        if not (selection.entities or selection.dormant or selection.devices):
            return self.async_abort(reason="purge_not_confirmed")
        removed, switched_off = cleanup_selection.apply_selection(
            selection,
            self._cleanup_preview,
            registry,
            devices,
            device_entries,
            self.hass.states,
            DOMAIN,
            entry_id,
            RegistryEntryDisabler.INTEGRATION,
        )
        _LOGGER.info(
            "Removed %d selected Vaillant eBUS entities and %d empty devices; switched off %d entities",
            removed.entities,
            removed.devices,
            switched_off,
        )
        return self.async_abort(reason="entities_purged")

    # Options step: after confirmation, reconnect to ebusd and rebuild the discovery graph.
    async def async_step_rediscover(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Reconnect to ebusd and rebuild the discovery graph."""
        if user_input is not None:
            if not user_input.get("confirm"):
                return self.async_abort(reason="rediscover_not_confirmed")
            coordinator = self.hass.data.get(DOMAIN, {}).get(self._config_entry.entry_id)
            if coordinator is None:
                _LOGGER.error("Refusing to rediscover Vaillant eBUS without a loaded coordinator")
                return self.async_abort(reason="rediscover_unavailable")
            await coordinator.async_request_rediscover()
            return self.async_abort(reason="rediscover_started")

        return self.async_show_form(
            step_id="rediscover",
            description_placeholders={"host": str(self._config_entry.data.get(CONF_EBUSD_HOST, "ebusd"))},
            data_schema=vol.Schema({vol.Required("confirm", default=False): cv.boolean}),
        )

    # Settings form. Connection fields (host/port/scan interval) belong to
    # entry data — where the coordinator reads them — while behavior options
    # stay in entry.options. Both are written in one async_update_entry so the
    # update listener reloads the entry exactly once.
    _OPTION_KEYS = (
        CONF_AWAY_DURATION,
        CONF_QUICK_VETO_DURATION,
        CONF_QUICK_VETO_TEMP,
        CONF_COOLING_DURATION,
        CONF_ENERGY_DIVISOR,
    )

    # Options step: edit the ebusd connection and the behaviour options; a connection-only change keeps the stored
    # options.
    async def async_step_settings(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if user_input is not None:
            data = dict(self._config_entry.data)
            host = str(user_input.get(CONF_EBUSD_HOST) or "").strip()
            # An emptied host keeps the stored value instead of silently
            # disabling the connection.
            if not host:
                host = data.get(CONF_EBUSD_HOST, "")
            if host:
                data[CONF_EBUSD_HOST] = host
            if user_input.get(CONF_EBUSD_PORT) is not None:
                data[CONF_EBUSD_PORT] = user_input[CONF_EBUSD_PORT]
            if user_input.get(CONF_SCAN_INTERVAL) is not None:
                data[CONF_SCAN_INTERVAL] = user_input[CONF_SCAN_INTERVAL]
            submitted_options = {key: user_input[key] for key in self._OPTION_KEYS if key in user_input}
            # Merge so a connection-only change preserves stored behavior options.
            merged_options = {**self._config_entry.options, **submitted_options}
            self.hass.config_entries.async_update_entry(self._config_entry, data=data, options=merged_options)
            return self.async_abort(reason="changes_saved")

        data = self._config_entry.data if hasattr(self._config_entry, "data") else self._config_entry
        options = self._config_entry.options if hasattr(self._config_entry, "options") else {}
        return self.async_show_form(
            step_id="settings",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_EBUSD_HOST,
                        default=data.get(CONF_EBUSD_HOST, ""),
                    ): str,
                    vol.Optional(
                        CONF_EBUSD_PORT,
                        default=data.get(CONF_EBUSD_PORT, DEFAULT_EBUSD_PORT),
                    ): vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
                    vol.Optional(
                        CONF_SCAN_INTERVAL,
                        default=data.get(CONF_SCAN_INTERVAL, DEFAULT_EBUSD_POLL_INTERVAL),
                    ): vol.All(vol.Coerce(int), vol.Range(min=10, max=300)),
                    vol.Optional(
                        CONF_AWAY_DURATION,
                        default=options.get(CONF_AWAY_DURATION, DEFAULT_AWAY_DURATION),
                    ): vol.All(vol.Coerce(int), vol.Range(min=1, max=365)),
                    vol.Optional(
                        CONF_QUICK_VETO_DURATION,
                        default=options.get(CONF_QUICK_VETO_DURATION, DEFAULT_QUICK_VETO_DURATION),
                    ): vol.Coerce(int),
                    vol.Optional(
                        CONF_QUICK_VETO_TEMP,
                        default=options.get(CONF_QUICK_VETO_TEMP, DEFAULT_QUICK_VETO_TEMP),
                    ): vol.Coerce(float),
                    vol.Optional(
                        CONF_COOLING_DURATION,
                        default=options.get(CONF_COOLING_DURATION, DEFAULT_COOLING_DURATION),
                    ): vol.Coerce(int),
                    vol.Optional(
                        CONF_ENERGY_DIVISOR,
                        default=options.get(CONF_ENERGY_DIVISOR, DEFAULT_ENERGY_DIVISOR),
                    ): vol.All(vol.Coerce(float), vol.Range(min=0.000001, max=1000000)),
                }
            ),
        )

    # Export dump: confirm + grab_duration, runs in background so long grabs
    # do not block the flow (frontend times out otherwise). Ends with abort so
    # the frontend shows our own message instead of "Options successfully saved".
    async def async_step_export_dump(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if user_input is not None:
            coordinator = self.hass.data[DOMAIN].get(self._config_entry.entry_id)
            if coordinator:
                grab_duration = user_input.get("grab_duration", 10)
                from .dump_service import async_export_discovery_dump

                self.hass.async_create_task(async_export_discovery_dump(self.hass, coordinator, grab_duration))
            return self.async_abort(reason="export_started")

        return self.async_show_form(
            step_id="export_dump",
            data_schema=vol.Schema(
                {
                    vol.Optional("grab_duration", default=10): vol.All(vol.Coerce(int), vol.Range(min=0, max=300)),
                }
            ),
        )


# Build vol schema for user config step with optional defaults
def _user_schema(defaults: dict[str, Any] | None = None) -> vol.Schema:
    defaults = defaults or {}
    return vol.Schema(
        {
            vol.Required(CONF_EBUSD_HOST, default=defaults.get(CONF_EBUSD_HOST, "")): str,
            vol.Required(CONF_EBUSD_PORT, default=defaults.get(CONF_EBUSD_PORT, DEFAULT_EBUSD_PORT)): int,
            vol.Optional(
                CONF_SCAN_INTERVAL,
                default=defaults.get(CONF_SCAN_INTERVAL, DEFAULT_EBUSD_POLL_INTERVAL),
            ): vol.All(vol.Coerce(int), vol.Range(min=10, max=300)),
        }
    )

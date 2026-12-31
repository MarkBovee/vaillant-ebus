"""Coordinator for Vaillant eBUS — thin orchestration layer."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import datetime, timedelta
from functools import lru_cache, partial
from typing import Any, TypedDict

import yaml
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry, entity_registry
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_registry import RegistryEntryDisabler
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from . import cleanup, repairs
from .backend.analysis_service import AnalysisResult, AnalysisService
from .backend.counter_guard import CounterGuard, CounterKey, step_limit
from .backend.device_names import device_name_ref
from .backend.discovery_service import HIDDEN_DEVICE_KEYWORDS, DiscoveryService, bus_scan_settled
from .backend.ebus_service import EBUSD_STATUS_SUFFIXES, BusErrorGuard, EbusService
from .backend.entity_factory import (
    EntityDescription,
    EntityFactoryService,
    determined_platforms,
    keeps_known_entity,
    listed_without_data,
    register_unique_id_folds,
    unused_zone_numbers,
)
from .backend.fallback_planner import fallback_candidate, plan_fallback_reads
from .backend.graph_merge import is_stale_legacy_alias, merge_device_graphs, merge_entities
from .backend.hardware_profiles import day_message_programs, quick_veto_zones, unreliable_register_keys
from .backend.mapping import (
    REGISTER_MAP,
    get_meta,
    metadata_circuits,
    multi_field_fields,
    split_multi_field,
)
from .backend.models import (
    ALL_ZONE_NUMBERS,
    CIRCUIT_NAMES,
    COMPRESSOR_STATUS_LABELS,
    HMUX0_PRECISE_TEMPERATURE_REGISTERS,
    STATUS_WRITE_SUFFIX,
    DeviceGraph,
    DeviceNode,
    DeviceType,
    EbusdRegister,
    ResolutionStatus,
    boiler_status_circuit,
    derive_boiler_dhw_heating,
    derive_dhw_heating,
    heat_pump_product,
    is_ebusd_error_value,
    is_heat_pump_circuit,
    is_no_data_value,
    is_no_error_answer,
    is_plausible_decode,
    is_transient_ebusd_error,
    valid_zone_owners,
    zero_idle_registers,
    zone_controller_absent,
)
from .backend.reread_plan import plan_live_reads
from .backend.runtime_definitions import (
    b555_one_setpoint,
    b555_slot_limit,
    build_hybrid_temporary_reads,
    build_runtime_defines,
    is_hybrid_temporary_read,
    read_only_timer_programs,
    strong_assumption_register_keys,
    uses_b555_day_writes,
)
from .backend.wide_reads import build_wide_reads, is_command_not_enabled, overlay_find_lines
from .backend.writable_settings import WRITABLE_SETTING_NAMES, setting_write_text, writable_setting
from .const import (
    CONF_EBUSD_HOST,
    CONF_EBUSD_PORT,
    CONF_ENERGY_DIVISOR,
    CONF_SCAN_INTERVAL,
    DEFAULT_EBUSD_POLL_INTERVAL,
    DEFAULT_ENERGY_DIVISOR,
    DOMAIN,
)
from .device_ids import device_identifier
from .migration import (
    disable_legacy_room_temp_switch_sensor_aliases,
    enable_legacy_room_temp_switch_sensor_entities,
    remove_legacy_room_temp_switch_sensor_entities,
)
from .recorded_history import async_history_entity_ids

_LOGGER = logging.getLogger(__name__)

# Whether this Home Assistant translates device names from a `translation_key` (added in 2026.11). Older versions
# reject the unknown key, so they keep the English name.
DEVICE_NAME_TRANSLATION_SUPPORTED = "translation_key" in getattr(DeviceInfo, "__annotations__", {})


# Whether a registry unique id matches an entity description id, with or without the config-entry prefix Home Assistant
# adds.
def _registry_matches_description(registry_unique_id: str, description_unique_id: str) -> bool:
    """Match HA's config-entry-prefixed ID to integration entity ID."""
    return registry_unique_id == description_unique_id or registry_unique_id.endswith(f"_{description_unique_id}")


DELAYED_REDISCOVERY_DELAY = timedelta(minutes=5)
DEFINITION_RESEND_INTERVAL = timedelta(minutes=5)
ANALYSIS_INTERVAL = timedelta(minutes=15)
PLACEHOLDER_POLL_INTERVAL = timedelta(minutes=15)
ENERGY_POLL_INTERVAL = timedelta(minutes=5)
# Register-cache entry that holds the last proven heat pump product name (issue #310).
HEAT_PUMP_PRODUCT_CACHE_KEY = "_heat_pump_product"
# Cache key of the quick veto messages the integration defined: `<ebusd version>|` and the casefolded `circuit.name`
# keys, `;`-separated (issue #319).
QUICK_VETO_CACHE_KEY = "_quick_veto_defined"
# Cache key of the casefolded `circuit.name` keys of every register that ever had data, `;`-separated. The cleanup and
# the no-data disabling must not forget them on a restart.
SEEN_WITH_DATA_CACHE_KEY = "_seen_with_data"
# The program prefix of a weekly timer message (`SilentTimer_Monday`, `Z1Timer_Tuesday1`, `HwcTimer_Timeslots`).
_TIMER_PROGRAM_MESSAGE = re.compile(r"^([a-z][a-z0-9]*timer)_", re.IGNORECASE)
# How long ebusd may stay unusable (no connection or no device graph) before the last values are marked unavailable.
# Issue #193 - after an ebusd restart on a stuck adapter, setup kept failing and the old values stayed on screen.
# Ten minutes matches the longest bus-guard pause, so a short ebusd restart still keeps the values.
STALE_VALUES_AFTER = timedelta(minutes=10)
WRITE_LOG_SIZE = 100

# (circuit, register) pairs of the HMUX0 precise temperatures, for poll-time key matching.
_HMUX0_PRECISE_TEMPERATURE_KEYS = frozenset(("hmux0", name) for name in HMUX0_PRECISE_TEMPERATURE_REGISTERS)

HMUX0_RUNTIME_REGISTERS = frozenset(
    {
        "RunDataFlowTemp",
        "RunDataReturnTemp",
        "YieldHc",
        "YieldHcDay",
        "YieldHcMonth",
        "YieldHwc",
        "YieldHwcDay",
        "YieldHwcMonth",
        "CopHc",
        "CopHcMonth",
        "CopHwc",
        "CopHwcMonth",
    }
)


# Build the per-field value dict for a register (split multi-field values).
def _register_values(register_key: str, raw: str | None) -> dict[str, str | None]:
    return split_multi_field(register_key, raw)


# The counter behind a register field when the metadata says it only counts up, else None. Cached: it is asked for
# every value on every poll.
@lru_cache(maxsize=4096)
def _counter_key(circuit: str, name: str, field: str) -> CounterKey | None:
    meta = get_meta(circuit, name, field)
    if meta.state_class != "total_increasing":
        return None
    return CounterKey(circuit, name, field, step_limit(meta.unit, name))


# Delete a staged file, ignoring one that is already gone.
# Staging files are removed from the executor so the unlink never blocks the event loop.
def remove_staged_file(staged_path: str, label: str) -> None:
    try:
        os.unlink(staged_path)
    except FileNotFoundError:
        pass
    except OSError as exc:
        _LOGGER.warning("Failed to remove %s staging file: %s", label, exc)


# Remove a staged file through the executor, falling back to a direct delete during shutdown.
# The executor refuses new jobs once Home Assistant is stopping, and a leftover staging file is worse than one
# short unlink at that point.
def schedule_staged_file_removal(hass: HomeAssistant, staged_path: str, label: str) -> None:
    try:
        asyncio.ensure_future(hass.async_add_executor_job(remove_staged_file, staged_path, label))
    except RuntimeError:
        remove_staged_file(staged_path, label)


# Discard a staged cache after its executor finishes if its caller was cancelled.
# The temporary path is returned only when the executor job completes; the unlink runs in the executor.
def _discard_cancelled_cache_write(hass: HomeAssistant, future: asyncio.Future[str]) -> None:
    try:
        staged_path = future.result()
    except asyncio.CancelledError:
        return
    except Exception as exc:
        _LOGGER.warning("Failed to finish cancelled register-cache write: %s", exc)
        return
    schedule_staged_file_removal(hass, staged_path, "cancelled register-cache")


# Stage register-cache JSON before lifecycle-gated replacement.
# Executor completion can race with config-entry teardown or reload.
def _write_cache_temp(cache_path: str, values: dict[str, str]) -> str:
    cache_dir = os.path.dirname(cache_path)
    # Directory creation is blocking disk I/O, so it runs here in the executor, not on the event loop.
    os.makedirs(cache_dir, exist_ok=True)
    file_descriptor, staged_path = tempfile.mkstemp(prefix=".register_cache_", suffix=".tmp", dir=cache_dir)
    try:
        with os.fdopen(file_descriptor, "w", encoding="utf-8") as cache_file:
            json.dump(values, cache_file)
    except Exception:
        os.unlink(staged_path)
        raise
    return staged_path


# Atomically publish a staged register cache and always remove the staging file.
# Replace and cleanup are blocking disk I/O and must run in the executor; the lifecycle check
# stays inside the job so an unload that starts while the job is queued still prevents the commit.
def _publish_cache(staged_path: str, cache_path: str, is_active: Callable[[], bool]) -> None:
    try:
        if is_active():
            os.replace(staged_path, cache_path)
    finally:
        remove_staged_file(staged_path, "register-cache")


class CoordinatorState(TypedDict):
    ebusd: dict[str, str]


# Return the raw value unless it is an ebusd sentinel or a known invalid temperature decode, in which case None.
def _usable_register_value(register_key: str, raw: str | None) -> str | None:
    """Reject ebusd sentinels and known invalid temperature decodes."""
    circuit, _, register_name = register_key.partition(".")
    if is_no_error_answer(register_name, raw):
        return raw
    if raw is None or is_no_data_value(raw):
        return None
    if not is_plausible_decode(circuit, register_name, raw):
        return None
    return raw


# Whether an enabled REGISTER_MAP entry accounts for a register, applying the
# same ctlv2/hmu circuit aliasing as get_meta(). Registers covered by the map
# may legitimately be present via runtime definitions or the fallback read even
# when the current find output does not list them.
# Report whether a map entry may support a cache-only register.
# Disabled fallback reads must not keep stale B524 values alive after discovery.
def _register_has_enabled_map_entry(register_key: str) -> bool:
    return bool(_enabled_map_entry_circuits(register_key))


# List the metadata circuits whose enabled, fallback-read map entry matches a register key.
# Callers need to know which family (controller, heat pump, boiler) supplies the metadata, not just that one does.
def _enabled_map_entry_circuits(register_key: str) -> list[str]:
    if "." not in register_key:
        return []
    circuit, name = register_key.split(".", 1)
    matches: list[str] = []
    for alt in metadata_circuits(circuit):
        meta = next(
            (value for key, value in REGISTER_MAP.items() if key.casefold() == f"{alt}.{name}".casefold()),
            None,
        )
        if meta is not None and meta.enabled and meta.fallback_read:
            matches.append(alt)
    return matches


# Detect a cache-only register whose only metadata twin belongs to a heat pump that is not on the bus.
# Gas-boiler systems (issue #152, BASS3 + BAI) cached bai/bass Stat*EnergySum rows that borrow hmu metadata; the
# fallback read can never refresh them without a heat pump, so they would show frozen values forever.
def _is_heat_pump_only_cache_register(register_key: str, graph: DeviceGraph) -> bool:
    circuit = register_key.split(".", 1)[0]
    if is_heat_pump_circuit(circuit):
        return False
    twins = _enabled_map_entry_circuits(register_key)
    if not twins or not all(is_heat_pump_circuit(twin) for twin in twins):
        return False
    if graph.heat_pump_result().status != ResolutionStatus.MISSING:
        return False
    # A heat pump whose scan row is still blank (ebusd just restarted) is unproven, so it must not look absent.
    # Require a completed BAI boiler scan and no heat-pump scan row at all, complete or not.
    if any(not identity.complete for identity in graph.scan_identities):
        return False
    scan_types = [identity.scan_type.casefold() for identity in graph.scan_identities]
    has_boiler_scan = any(scan_type.startswith("bai") for scan_type in scan_types)
    has_heat_pump_scan = any(scan_type.startswith(("hmu", "hmux")) for scan_type in scan_types)
    return has_boiler_scan and not has_heat_pump_scan


# Detect placeholders that metadata explicitly forbids polling or exposing.
# Cached descriptions must not survive when a live error is the only discovery result.
def _register_disables_fallback_placeholder(register_key: str) -> bool:
    if "." not in register_key:
        return False
    circuit, name = register_key.split(".", 1)
    for alt in metadata_circuits(circuit):
        meta = next(
            (value for key, value in REGISTER_MAP.items() if key.casefold() == f"{alt}.{name}".casefold()),
            None,
        )
        if meta is not None and meta.enabled and not meta.fallback_read:
            return True
    return False


# Resolve a register dictionary key while preferring the current spelling.
# cache/live updates with different casing must update one register object.
def _mapping_key(mapping: Mapping[str, object], key: str) -> str | None:
    if key in mapping:
        return key
    expected = key.casefold()
    return next((current for current in mapping if current.casefold() == expected), None)


# Determine whether a cache-only mapped register still belongs to the
# discovered circuit rather than a legacy logical alias.
# A BASS3/BAI bus can retain ctlv2 or hmu cache values from an older
# installation; preserving those aliases creates stale entities and ghost
# devices even though initial discovery has authoritative circuit metadata.
def _cache_register_is_supported(register_key: str, live_keys: set[str], graph: DeviceGraph) -> bool:
    register_fold = register_key.casefold()
    raw_keys = {key.casefold() for key in graph.raw_registers}
    placeholder_keys = {key.casefold() for key in graph.placeholder_registers}
    if register_fold in raw_keys:
        return True
    if register_fold in placeholder_keys:
        return False
    # Passive broadcast values describe the last telegram and are valid only when today's find lists them.
    if register_fold == "broadcast.outsidetemp":
        return False
    if register_fold in {key.casefold() for key in live_keys}:
        return True
    if not _register_has_enabled_map_entry(register_key):
        return False
    if _is_heat_pump_only_cache_register(register_key, graph):
        return False
    circuit = register_key.split(".", 1)[0]
    if is_stale_legacy_alias(circuit, graph):
        return False
    # A cache-only zone/heating-circuit register whose live twin sits under another circuit is the same physical
    # register cached under a stale label (issue #152: bai.z1RoomHumidity next to the live bass.z1RoomHumidity).
    name = register_key.split(".", 1)[1] if "." in register_key else ""
    if re.match(r"^(?:z|hc)\d+", name, re.IGNORECASE) and any(
        raw_key.casefold().partition(".")[2] == name.casefold()
        and raw_key.casefold().partition(".")[0] != circuit.casefold()
        for raw_key in graph.raw_registers
    ):
        return False
    return True


# Casefolded parent register key of a description (`circuit.Register`, without a `.field` suffix).
def _parent_register_fold(description: Any) -> str:
    name = str(getattr(description, "name", "") or "").partition(".")[0]
    return f"{getattr(description, 'circuit', '')}.{name}".casefold()


# Disable registry entries whose cached source circuit disappeared from
# the current discovery graph.
# Cache-seeded platform entities may already be registered before the first
# real discovery completes; leaving them enabled would keep stale alias devices
# visible after the coordinator prunes their descriptions.
# An entry the user customised (renamed, labelled, placed in an area) stays enabled: the user chose it, and a register
# that only reports "no data stored" at the first discovery would otherwise switch it off without asking.
def _disable_stale_registry_entities(hass: HomeAssistant, entry_id: str, entities: list[EntityDescription]) -> None:
    registry = entity_registry.async_get(hass)
    stale_uids = {entity.unique_id for entity in entities}
    for entity_id, entry in registry.entities.items():
        if (
            entry.config_entry_id == entry_id
            and any(_registry_matches_description(entry.unique_id, uid) for uid in stale_uids)
            and entry.disabled_by != "user"
            and not cleanup.is_customized(entry)
        ):
            registry.async_update_entity(entity_id, disabled_by=RegistryEntryDisabler.INTEGRATION)


# Retrieve a register value case-insensitively from a coordinator-like object.
# Platform tests and delayed discovery stubs may provide a coordinator without the concrete method.
def get_register_value(coordinator: Any, circuit: str, name: str, field: str = "value") -> str | None:
    expected = f"{circuit}.{name}.{field}".casefold()
    data = getattr(coordinator, "data", {}) or {}
    ebusd = data.get("ebusd", {}) if isinstance(data, dict) else {}
    exact_key = f"{circuit}.{name}.{field}"
    if exact_key in ebusd:
        value = ebusd[exact_key]
        return str(value) if value is not None else None
    for key, value in ebusd.items():
        if key.casefold() == expected:
            return str(value) if value is not None else None
    return None


# Whether the domestic hot water is being heated; the "DHW Heating" sensor and the water heater share it. A heat pump
# decides when it has a status code (hybrids too); a system with only a gas boiler uses its Status01 (issue #191).
def dhw_heating_state(coordinator: Any) -> bool | None:
    data = (coordinator.data or {}).get("ebusd", {})
    if coordinator.has_heat_pump_register("RunDataStatuscode") or coordinator.boiler_status_circuit is None:
        return derive_dhw_heating(data, coordinator.heat_pump_circuit)
    return derive_boiler_dhw_heating(data, coordinator.boiler_status_circuit)


class VaillantCoordinator(DataUpdateCoordinator[CoordinatorState]):
    # Initialize per-entry connection, cache and recovery state.
    # Setup and retry tasks rely on one consistent starting lifecycle.
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self._entry = entry
        self._stopped = False
        self._unload_requested = False
        self._pending_ebus: EbusService | None = None
        self._started = False
        self._setup_task: asyncio.Task[None] | None = None
        self._active_dump_tasks: set[asyncio.Task] = set()
        self._ebusd_connected = False
        self._ebusd_repair_pending = False
        # When ebusd last became unusable; None while connected. Drives STALE_VALUES_AFTER.
        self._unreachable_since: datetime | None = None
        # Desired DHW boost state (True when boost was requested). HwcSFMode
        # reports "load" while the cylinder charges even after boost is turned
        # off, so the switch/water-heater report this desired value instead of
        # the raw register. None until the user toggles boost.
        self.dhw_boost_desired: bool | None = None

        self.ebus: EbusService | None = None
        self.discovery: DiscoveryService | None = None
        self.entity_factory = EntityFactoryService()
        # Platform each entity got from a real value, by casefolded unique id (issue #152); see _generate_entities.
        self._determined_platforms: dict[str, str] = {}
        self.registers: dict[str, EbusdRegister] = {}
        self.entities: list[EntityDescription] = []
        self._graph: DeviceGraph | None = None
        self._last_find_keys: set[str] = set()
        self._remembered_heat_pump = ""
        # Quick veto registers this integration defined, kept in the register cache. After a restart ebusd still lists
        # them, and by name alone they look like ebusd's own, so they would never be defined again (issue #319).
        self._quick_veto_defined: set[str] = set()
        # The ebusd version they were defined on: another version may bring its own registers of these names.
        self._quick_veto_version = ""
        self._cancel_delayed_rediscovery: Callable[[], None] | None = None
        self._delayed_rediscovery_scheduled = False
        self._delayed_rediscovery_retry_count = 0
        # Whether ebusd's bus scan was settled at the last check. Until it is, nothing is pruned or switched off for
        # missing data (issue #221). True at start so a cache-seeded setup behaves as before; discovery re-checks it.
        self._bus_scan_settled = True
        self._live_since_analysis: set[str] = set()
        # Register keys (casefolded, parent register) that carried data at least once in this session. A register that
        # later reads "no data stored" for a while (an idle compressor, a passive gateway frame, an unset timer slot)
        # keeps its entity enabled; only an entity that never had data is switched off (issues #262, #152).
        self._registers_seen_with_data: set[str] = set()
        self._cancel_analysis: Callable[[], None] | None = None
        self._analysis_scheduled = False
        self._last_placeholder_poll = datetime.min
        self._last_energy_poll = datetime.min
        # Pauses the cyclic active reads while the adapter fails every bus request (issue #193).
        self._bus_guard = BusErrorGuard()
        self._runtime_definitions: dict[str, str] = {}
        self._temporary_values: dict[str, str] = {}
        self._temporary_last_read: dict[str, float] = {}
        # ebusd's answer to each runtime definition (`ok` or the error text), for the discovery dump (issue #31 HMUX0).
        self._runtime_define_results: dict[str, str] = {}
        # Accepted definitions (casefolded `circuit.name`) that a usable `find` has listed. One that disappears again
        # means ebusd restarted and lost it; one that was never listed proves nothing (a passive message may not be).
        self._listed_definitions: set[str] = set()
        self._last_definition_resend = datetime.min
        # Whether the define pass ran on a settled bus scan since the last connect: the firmware-gated definitions need
        # the scan, which ebusd repeats after a restart.
        self._defined_on_settled_scan = False
        self._define_lock = asyncio.Lock()
        # One whole-day timer write at a time (BASS3): the calendar and the actions use separate access objects.
        self.timer_day_lock = asyncio.Lock()
        # (circuit, name) pairs whose runtime definition was withheld because the owner cannot answer it.
        # Rebuilt by every `_define_custom_registers` run, which follows each connect and reconnect. It must survive
        # between polls (the fallback read consults it) and must not be cleared with `_runtime_definitions`, or a poll
        # before the next define would read the withheld registers again.
        self._withheld_runtime_registers: set[tuple[str, str]] = set()
        self._write_log: list[dict] = []  # recent write attempts (verification/telegram diag)
        self._cancel_set_mode_override: Callable[[], None] | None = None
        self._set_mode_override_payload: str | None = None
        self._analysis = AnalysisService()
        self._counter_guard = CounterGuard()
        # Issue #303: last full-width value per mapped counter key (casefolded), and whether ebusd refused `read -def`.
        self._wide_values: dict[str, str] = {}
        self._wide_reads_refused = False
        self._wide_first_read_tried: set[str] = set()
        self.entity_adders: dict[str, Callable[[list[EntityDescription]], None]] = {}
        self._post_discovery_callbacks: list[Callable[[], None]] = []

        options = entry.options if isinstance(entry.options, dict) else {}
        scan_interval = options.get(
            CONF_SCAN_INTERVAL,
            entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_EBUSD_POLL_INTERVAL),
        )
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=scan_interval),
        )

        self._cache_seeded = False

    # Configured ebusd host.
    @property
    def ebusd_host(self) -> str:
        return self._entry.data.get(CONF_EBUSD_HOST, "")

    # Configured ebusd TCP port (8888 by default).
    @property
    def ebusd_port(self) -> int:
        return self._entry.data.get(CONF_EBUSD_PORT, 8888)

    # Report when reads and writes can trust the current discovery graph.
    # A live TCP socket alone does not establish register ownership.
    @property
    def discovery_ready(self) -> bool:
        return self._ebusd_connected and self._graph is not None and bool(self._graph.nodes)

    # Circuit of the heating controller, or None until discovery found exactly one.
    @property
    def heating_circuit(self) -> str | None:
        if self._graph is None:
            return None
        result = self._graph.heating_controller_result()
        return result.circuit if result.status == ResolutionStatus.UNIQUE else None

    # Circuit of the heat pump, or None until discovery found exactly one.
    @property
    def heat_pump_circuit(self) -> str | None:
        if self._graph is None:
            return None
        result = self._graph.heat_pump_result()
        return result.circuit if result.status == ResolutionStatus.UNIQUE else None

    # Circuit of the gas boiler that reports the DHW heating state in `Status01` (issue #191), or None. Only on a
    # system without a heat pump: on a hybrid the boiler's `hwc` would hide the heat pump's own hot water state.
    @property
    def boiler_status_circuit(self) -> str | None:
        if self._graph is None or self._graph.heat_pump_result().status != ResolutionStatus.MISSING:
            return None
        return boiler_status_circuit(self._graph)

    # Map a logical register circuit from the map to the circuit discovered on this bus; None when the graph cannot
    # resolve it uniquely.
    def resolve_register_circuit(self, circuit: str) -> str | None:
        """Resolve legacy map circuits to circuits discovered on this bus."""
        if self._graph is not None:
            resolution = self._graph.resolve_circuit_result(circuit)
            if resolution.status != ResolutionStatus.UNIQUE:
                return None
            return resolution.circuit or circuit
        return None

    # Allow user-initiated reads only after the discovered graph is authoritative.
    # Cache-seeded aliases must not route requests during initial discovery.
    async def async_read_register(self, circuit: str, name: str, field: str = "", force: bool = False) -> str | None:
        """Read a register only after resolving its discovered circuit owner; `force` bypasses ebusd's cache."""
        if (
            self._stopped
            or self._unload_requested
            or not self.ebus
            or not self.ebus.is_connected
            or not self.discovery_ready
        ):
            return None
        resolved_circuit = self.resolve_register_circuit(circuit)
        if resolved_circuit is None:
            _LOGGER.warning("Read skipped: unresolved discovered circuit for %s.%s", circuit, name)
            return None
        # A full-width counter (issue #303) answers with its ULG value here too, never with ebusd's truncated one.
        definition = self._wide_definition(resolved_circuit, name) if field in ("", "value") else None
        if definition is not None:
            answer = await self.ebus.read_temporary_definition(definition)
            raw = answer if isinstance(answer, str) else None
            if not self._wide_read_refused_by(resolved_circuit, name, raw):
                return raw
        if force:
            return await self.ebus.read_register(resolved_circuit, name, field, force=True)
        return await self.ebus.read_register(resolved_circuit, name, field)

    # Active heating zones (zone id -> hosting circuit) derived from the
    # discovery graph. A zone counts as active when it has a room-zone mapping
    # (ZNRoomZoneMapping with a value other than none/empty) or live data on a
    # core register (ZNRoomTemp / ZNDayTemp / ZNOpMode / ZNActualRoomTempDesired).
    # Ghost zones - every ZN register present but unused (mapping none and no
    # live data) - are skipped so they never produce a permanently-unavailable
    # climate entity. Deliberately NOT filtered on the zone node's has_data:
    # ebusd reports ghost mapping values like "none" as real register values.
    def zone_circuits(self) -> dict[str, str]:
        return {} if self._graph is None else valid_zone_owners(self._graph)

    # Select the lowest-numbered discovered active zone as the primary UI zone.
    # Primary-zone entities must not assume that z1 is present on every controller.
    @property
    def primary_zone(self) -> str | None:
        zones = self.zone_circuits()
        if not zones:
            return None
        return min(zones, key=lambda zone: int(zone[1:]) if zone[1:].isdigit() else zone)

    # Read a coordinator value without depending on ebusd register casing.
    # Protocol dumps may preserve lower-case names while metadata uses canonical casing.
    def value_for_register(self, circuit: str, name: str, field: str = "value") -> str | None:
        return get_register_value(self, circuit, name, field)

    # Return whether a zone register is supported, unsupported, or not discovered yet.
    def zone_register_discovery_status(self, circuit: str, zone: str, name: str) -> bool | None:
        if self._graph is None or not self._last_find_keys:
            return None
        key = f"{circuit}.{zone.upper()}{name}"
        if key in self._graph.raw_registers or key in self._graph.placeholder_registers:
            return True
        lower = key.lower()
        return any(rk.lower() == lower for rk in self._graph.raw_registers) or any(
            rk.lower() == lower for rk in self._graph.placeholder_registers
        )

    # Preserve optimistic pre-discovery UI feature visibility for non-write capabilities.
    def has_zone_register(self, circuit: str, zone: str, name: str) -> bool:
        status = self.zone_register_discovery_status(circuit, zone, name)
        return status is not False

    # Check a discovered HcN register on its owning source circuit.
    # Flow-range and heating-circuit writes must not be confused with ZN registers.
    def has_heating_circuit_register(self, circuit: str, heating_circuit: str, name: str) -> bool:
        if self._graph is None or not self._last_find_keys:
            return False
        resolved = self.resolve_register_circuit(circuit) or circuit
        key = f"{resolved}.{heating_circuit.upper()}{name}"
        return (
            key in self._graph.raw_registers
            or key in self._graph.placeholder_registers
            or any(rk.casefold() == key.casefold() for rk in self._last_find_keys)
        )

    # Whether a weekly program is read over the integration's own B555 definitions without a tested write message
    # (BASS3 and BASV0 circulation, untested silent mode). Decided from the current graph, so it follows a
    # rediscovery. The prefix is compared without case: ebusd finds `silentTimer_Monday` as `SilentTimer_Monday`.
    def timer_program_read_only(self, circuit: str, prefix: str) -> bool:
        resolved = (self.resolve_register_circuit(circuit) or circuit).casefold()
        return (resolved, prefix.casefold()) in read_only_timer_programs(self._graph)

    # Whether the quick veto registers of this circuit are the integration's own, so a value must prove them (#319).
    def quick_veto_needs_values(self, circuit: str, zone: str) -> bool:
        target = quick_veto_zones(self._graph)
        resolved = (self.resolve_register_circuit(circuit) or circuit).casefold()
        if target is None or target[0].casefold() != resolved:
            return False
        # Only for messages this integration defined: ebusd's own registers behave as before.
        return any(key.startswith(f"{resolved}.{zone.casefold()}quickveto") for key in self._quick_veto_defined)

    # Whether a weekly program is one message per weekday (VRT 350, VRC 470, issue #317).
    def timer_program_day_message(self, circuit: str, prefix: str) -> bool:
        resolved = (self.resolve_register_circuit(circuit) or circuit).casefold()
        return any(
            (owner.casefold(), name.casefold()) == (resolved, prefix.casefold())
            for owner, name in day_message_programs(self._graph)
        )

    # Whether a weekly program is written with the integration's own whole-day messages (BASS3, issue #235).
    def timer_program_uses_day_writes(self, circuit: str, prefix: str) -> bool:
        return uses_b555_day_writes(self._graph, self.resolve_register_circuit(circuit) or circuit, prefix)

    # How many slots a day the integration reads for a weekly program it defines over B555 (BASS3 and BASV0 heating and
    # cooling: 12, hot water: 3), or None for a program that ebusd's own messages decode.
    def timer_program_slot_limit(self, circuit: str, prefix: str) -> int | None:
        return b555_slot_limit(self._graph, self.resolve_register_circuit(circuit) or circuit, prefix)

    # Whether a weekly program has one target temperature for all its days (BASS3 cooling and hot water, #307).
    def timer_program_one_setpoint(self, circuit: str, prefix: str) -> bool:
        return b555_one_setpoint(self._graph, self.resolve_register_circuit(circuit) or circuit, prefix)

    # Whether a controller-owned register exists on the discovered controller circuit.
    def has_controller_register(self, name: str) -> bool:
        return self._graph_lists_register(self.heating_circuit, name)

    # Report whether the discovered heat pump circuit lists a register in the discovery graph.
    # Derived heat pump entities (DHW heating) need a backing register on the circuit that owns it.
    def has_heat_pump_register(self, name: str) -> bool:
        return self._graph_lists_register(self.heat_pump_circuit, name)

    # Shared lookup of "circuit.name" among the raw and placeholder registers of the graph, ignoring case.
    # One capability check for the controller and the heat pump instead of two copies.
    def _graph_lists_register(self, circuit: str | None, name: str) -> bool:
        if self._graph is None or not self._last_find_keys or circuit is None:
            return False
        key = f"{circuit}.{name}"
        if key in self._graph.raw_registers or key in self._graph.placeholder_registers:
            return True
        lower = key.lower()
        return any(rk.lower() == lower for rk in self._graph.raw_registers) or any(
            rk.lower() == lower for rk in self._graph.placeholder_registers
        )

    # Retain no-data discovery keys while polling so capability gates stay authoritative.
    def _refresh_find_keys(self) -> None:
        if self._graph is None:
            self._last_find_keys = set(self.registers)
            return
        self._last_find_keys = set(self._graph.raw_registers) | set(self._graph.placeholder_registers)

    # Stage cached discovery state until all asynchronous inputs are ready.
    # Cache and YAML reads may overlap an unload request.
    async def _async_seed_entities_from_cache(self) -> None:
        cache = await self._async_load_cache()
        if self._stopped or self._unload_requested:
            return
        self._remembered_heat_pump = str(cache.get(HEAT_PUMP_PRODUCT_CACHE_KEY, ""))
        version, _, keys = str(cache.get(QUICK_VETO_CACHE_KEY, "")).rpartition("|")
        self._quick_veto_version = version
        self._quick_veto_defined |= set(filter(None, keys.split(";")))
        self._registers_seen_with_data |= set(filter(None, str(cache.get(SEEN_WITH_DATA_CACHE_KEY, "")).split(";")))
        find_lines: list[str] = []
        cached_registers: dict[str, EbusdRegister] = {}
        seen_keys: set[str] = set()

        for cache_key, cached_value in cache.items():
            parts = cache_key.split(".")
            if len(parts) < 2:
                continue
            if cached_value is None or not cached_value.strip():
                continue
            if is_no_data_value(cached_value) and not is_no_error_answer(parts[1], cached_value):
                continue
            if len(parts) > 2 and parts[2].casefold() != "value":
                continue
            circuit, name = parts[0], parts[1]
            broadcast_outside_temperature = circuit.casefold() == "broadcast" and name.casefold() == "outsidetemp"
            if any(kw in circuit.lower() for kw in HIDDEN_DEVICE_KEYWORDS) and not broadcast_outside_temperature:
                continue
            rk = f"{circuit}.{name}"
            normalized = rk.lower()
            if normalized in seen_keys:
                continue
            seen_keys.add(normalized)
            find_lines.append(f"{circuit} {name} = {cached_value}")
            cached_registers[rk] = EbusdRegister(
                circuit=circuit,
                name=name,
                fields=["value"],
                value=_register_values(rk, cached_value),
                has_data=True,
            )

        # Reuse live discovery so cached ZN and HcN registers form logical devices.
        graph = DiscoveryService.build_device_graph(find_lines)
        yaml_overrides = await self._async_load_yaml_overrides()
        if self._stopped or self._unload_requested:
            return
        cached_entities = self._generate_entities(graph, yaml_overrides)
        self.registers.update(cached_registers)
        for register in cached_registers.values():
            for field, cached in register.value.items():
                counter = _counter_key(register.circuit, register.name, field)
                if counter is not None and cached is not None:
                    self._counter_guard.seed(counter, cached)
        if graph.nodes:
            self._graph = graph
        self.entities = [entity for entity in cached_entities if not entity.meta.writable]
        _LOGGER.info(
            "Seeded %d entities from %d cache entries (%d circuits)", len(self.entities), len(cache), len(graph.nodes)
        )

    # Establish a working ebusd session before clearing connection repairs.
    # A prior startup failure must stop surfacing once fresh discovery succeeds.
    async def _ebusd_connect_and_discover(self) -> None:
        if self._stopped or self._unload_requested:
            return
        host = self.ebusd_host
        if not host:
            self._started = False
            return
        ebus = EbusService(host=host, port=self.ebusd_port)
        self._pending_ebus = ebus
        try:
            await ebus.connect()
        except Exception as exc:
            self._pending_ebus = None
            if self._stopped or self._unload_requested:
                self._started = False
                return
            await self._async_mark_ebusd_unreachable(f"connect failed: {exc}")
            return
        if self._stopped or self._unload_requested:
            await ebus.disconnect()
            self._pending_ebus = None
            self._started = False
            return
        self.ebus = ebus
        self._pending_ebus = None
        self.discovery = DiscoveryService(ebus, find_filter=self._overlay_wide_find)
        self._forget_runtime_definitions()
        self._last_energy_poll = datetime.min

        version = ebus.version
        if version:
            _LOGGER.info("ebusd version: %s", version)

        try:
            graph = await self.discovery.discover()
        except Exception as exc:
            await ebus.disconnect()
            if self._stopped or self._unload_requested:
                self._started = False
                return
            await self._async_mark_ebusd_unreachable(f"discovery failed: {exc}")
            return
        if self._stopped or self._unload_requested:
            await ebus.disconnect()
            self.ebus = None
            self.discovery = None
            self._started = False
            return
        if not graph.nodes:
            _LOGGER.warning("ebusd discovery returned no usable graph; retaining the repair and retrying setup")
            await ebus.disconnect()
            self.ebus = None
            self.discovery = None
            await self._async_mark_ebusd_unreachable("initial discovery returned no device graph")
            return

        # Scan-only nodes preserve identity when ebusd has no matching CSV. Runtime
        # definitions are therefore always resolved from discovered ownership.
        self._graph = graph
        try:
            await self._define_custom_registers()
            if self._stopped or self._unload_requested:
                await ebus.disconnect()
                self.ebus = None
                self.discovery = None
                self._started = False
                return
            # Refresh once so every newly defined register enters the initial graph.
            # This also avoids polling generic HMU definitions before scan discovery
            # can identify an HMUX0 device.
            if self._runtime_definitions:
                refreshed_graph = await self.discovery.discover()
                if self._stopped or self._unload_requested:
                    await ebus.disconnect()
                    self.ebus = None
                    self.discovery = None
                    self._started = False
                    return
                if graph.nodes and not refreshed_graph.nodes:
                    if getattr(ebus, "last_find_usable", None) is not False:
                        _LOGGER.warning(
                            "Post-definition find returned no graph nodes; merging the current scan snapshot"
                        )
                        graph = merge_device_graphs(graph, refreshed_graph)
                    else:
                        _LOGGER.warning("Post-definition find was unusable; retaining the initial discovery graph")
                    if self._ebusd_repair_pending:
                        await ebus.disconnect()
                        await self._async_mark_ebusd_unreachable(
                            "post-definition find returned no usable graph during recovery"
                        )
                        return
                else:
                    graph = refreshed_graph
        except Exception as exc:
            await ebus.disconnect()
            await self._async_mark_ebusd_unreachable(f"post-definition discovery failed: {exc}")
            return
        try:
            self._ebusd_connected = True
            await self._apply_discovery_graph(graph, "initial")
        except Exception as exc:
            self._ebusd_connected = False
            await ebus.disconnect()
            await self._async_mark_ebusd_unreachable(f"initial graph application failed: {exc}")
            return
        if not ebus.is_connected:
            if not self._ebusd_repair_pending:
                await self._async_mark_ebusd_unreachable("connection closed while applying initial discovery")
            return
        self._ebusd_connected = True
        self._unreachable_since = None
        await repairs.async_dismiss_ebusd_unreachable(self.hass)
        self._ebusd_repair_pending = False
        await repairs.async_dismiss_detection_incomplete(self.hass)
        self._delayed_rediscovery_retry_count = 0
        self._schedule_delayed_rediscovery()
        self._schedule_analysis()

    # Restore retry eligibility and clean up transport state after setup cancellation.
    # Cancelled background setup must not strand a pending ebusd connection.
    async def _async_run_setup_task(self) -> None:
        try:
            await self._ebusd_connect_and_discover()
        except asyncio.CancelledError:
            clients = [self._pending_ebus]
            if self.ebus is not self._pending_ebus:
                clients.append(self.ebus)
            for ebus in clients:
                if ebus is None:
                    continue
                ebus.request_shutdown()
                await ebus.disconnect()
                if self._pending_ebus is ebus:
                    self._pending_ebus = None
                if self.ebus is ebus:
                    self.ebus = None
                    self.discovery = None
                    self._ebusd_connected = False
            self._started = False
            raise
        finally:
            if not self._ebusd_connected and not self._stopped and not self._unload_requested:
                self._started = False

    # Mark every entity unavailable once ebusd has been unusable for STALE_VALUES_AFTER.
    # Issue #193 - with no connection or no device graph nothing is read, so the last values would stay on screen as
    # if they were current. The setup retry keeps running; the first successful setup brings the values back.
    def _raise_when_values_are_stale(self) -> None:
        since = self._unreachable_since
        if since is None or datetime.now() - since < STALE_VALUES_AFTER:
            return
        raise UpdateFailed(
            f"ebusd has not been usable since {since:%Y-%m-%d %H:%M:%S}; values are unavailable until it recovers. "
            "If the eBUS adapter is stuck, reset it and restart ebusd"
        )

    # Reset the coordinator after an ebusd transport or discovery failure.
    # Future polls must launch a fresh connection instead of reusing a dead client.
    async def _async_mark_ebusd_unreachable(self, reason: str) -> None:
        if self._stopped or self._unload_requested:
            return
        self._ebusd_connected = False
        self._temporary_values.clear()
        self._started = False
        self._ebusd_repair_pending = True
        if self._unreachable_since is None:
            self._unreachable_since = datetime.now()
        _LOGGER.warning("ebusd unavailable, will retry: %s", reason)
        await repairs.async_create_ebusd_unreachable(self.hass)

    # Apply discovery results to cached and generated entity descriptions.
    # Initial and delayed rediscovery must retire stale entities before forwarding replacements.
    async def _apply_discovery_graph(self, graph: DeviceGraph, source: str) -> None:
        if self._stopped or self._unload_requested:
            return
        current_graph = graph
        # Delayed rediscovery merges into the known graph so existing entities
        # survive; only registers that are still missing get added afterwards.
        previous = self._graph if source == "delayed" else None
        if previous is not None:
            graph = merge_device_graphs(previous, graph)
        self._graph = graph
        self._temporary_values = self._usable_temporary_values()

        for rk, raw in graph.raw_registers.items():
            if "." not in rk:
                continue
            circuit, name = rk.split(".", 1)
            existing_key = _mapping_key(self.registers, rk)
            if existing_key is None:
                self.registers[rk] = EbusdRegister(
                    circuit=circuit,
                    name=name,
                    fields=["value"],
                    value=_register_values(rk, raw),
                    has_data=True,
                )
            else:
                register = self.registers[existing_key]
                if existing_key != rk:
                    del self.registers[existing_key]
                    register.circuit, register.name = rk.split(".", 1)
                    self.registers[rk] = register
                register.value.update(_register_values(rk, raw))
                register.has_data = True

        raw_key_folds = {key.casefold() for key in graph.raw_registers}
        for key in graph.placeholder_registers:
            if key.casefold() in raw_key_folds:
                continue
            existing_key = _mapping_key(self.registers, key)
            if existing_key is not None:
                register = self.registers[existing_key]
                register.value = _register_values(existing_key, None)
                register.has_data = False

        self._refresh_find_keys()

        # A cache-seeded rebuild at startup can carry registers the real bus no
        # longer exposes (e.g. a stale test register from an old CSV or session).
        # Registers explained by neither the discovered graph nor an enabled
        # REGISTER_MAP entry are pruned so ghost devices cannot survive on
        # cached leftovers. Normally only on initial discovery: delayed rediscovery blends
        # into a growing graph and must not drop registers that were merely slow
        # to appear. While ebusd still scans the bus, a missing register is only not read yet, so nothing is removed or
        # switched off (issue #221). Sentinels still clear, and the first delayed rediscovery with a settled scan runs
        # the skipped prune once against the merged graph.
        if source == "initial":
            self._bus_scan_settled = await self._async_bus_scan_settled()
            self._prune_absent_registers(graph, self._bus_scan_settled)
        elif not self._bus_scan_settled and await self._async_bus_scan_settled():
            # The startup prune was skipped while ebusd scanned; run it once now that the scan is settled.
            self._bus_scan_settled = True
            self._prune_absent_registers(graph, True)

        try:
            await self._fallback_read()
        except Exception as exc:
            _LOGGER.warning("%s fallback read failed: %s", source.capitalize(), exc)
            if not self.ebus or not self.ebus.is_connected:
                await self._async_mark_ebusd_unreachable(f"{source} fallback read lost transport: {exc}")
        if self._stopped or self._unload_requested:
            return

        generated_entities = self._generate_entities(graph, await self._async_load_yaml_overrides())
        if self._stopped or self._unload_requested:
            return
        unreliable_keys = unreliable_register_keys(current_graph)
        generated_keys = {(entity.entity_type, entity.unique_id.casefold()) for entity in generated_entities}
        withheld_entities = [
            entity
            for entity in self.entities
            if f"{entity.circuit}.{entity.name}".casefold() in unreliable_keys
            and (entity.entity_type, entity.unique_id.casefold()) not in generated_keys
        ]
        if withheld_entities and await self._async_bus_scan_settled():
            if self._stopped or self._unload_requested:
                return
            withheld_keys = {(entity.entity_type, entity.unique_id.casefold()) for entity in withheld_entities}
            self.entities = [
                entity
                for entity in self.entities
                if (entity.entity_type, entity.unique_id.casefold()) not in withheld_keys
            ]
            _disable_stale_registry_entities(self.hass, self._entry.entry_id, withheld_entities)
        room_temp_select_unique_ids = {
            entity.unique_id
            for entity in generated_entities
            if entity.name.casefold() == "hc1roomtempswitchon" and entity.entity_type == "select"
        }
        if room_temp_select_unique_ids:
            self.entities = [
                entity
                for entity in self.entities
                if not (entity.name.casefold() == "hc1roomtempswitchon" and entity.entity_type == "sensor")
            ]
            remove_legacy_room_temp_switch_sensor_entities(
                entity_registry.async_get(self.hass),
                self._entry.entry_id,
                DOMAIN,
                {f"{self._entry.entry_id}_{unique_id}" for unique_id in room_temp_select_unique_ids},
            )
            disable_legacy_room_temp_switch_sensor_aliases(
                entity_registry.async_get(self.hass),
                self._entry.entry_id,
                DOMAIN,
                "Hc1RoomTempSwitchOn",
            )
        controller = graph.heating_controller_result().node
        if controller is not None and controller.scan_type.upper() == "CTLV2":
            room_temp_sensor_unique_ids = {
                entity.unique_id
                for entity in generated_entities
                if entity.name.casefold() == "hc1roomtempswitchon"
                and entity.entity_type == "sensor"
                and entity.circuit.casefold() == controller.circuit.casefold()
            }
            for entity in generated_entities:
                if entity.unique_id in room_temp_sensor_unique_ids:
                    entity.enabled_by_default = True
            enable_legacy_room_temp_switch_sensor_entities(
                entity_registry.async_get(self.hass),
                self._entry.entry_id,
                DOMAIN,
                {f"{self._entry.entry_id}_{unique_id}" for unique_id in room_temp_sensor_unique_ids},
            )
        # The generated list is merged into self.entities only below, so pass it: the enable rules need this generation.
        await self._enable_registry_entities(list(graph.raw_registers), generated_entities)
        self._registers_seen_with_data.update(key.casefold() for key in graph.raw_registers)
        existing_entity_keys = {(entity.entity_type, entity.unique_id.casefold()) for entity in self.entities}
        additions = [
            entity
            for entity in generated_entities
            if (entity.entity_type, entity.unique_id.casefold()) not in existing_entity_keys
        ]
        # Platforms can already be loaded from cache, even on "initial" discovery.
        # Retain known keys across reconnects to avoid adding the same entity twice.
        self.entities = merge_entities(self.entities, generated_entities)
        self._disable_no_data_registry_entities(generated_entities)
        self._add_new_entities(additions)
        platform_counts: dict[str, int] = {}
        for entity in self.entities:
            ptype = str(entity.entity_type or "sensor")
            platform_counts[ptype] = platform_counts.get(ptype, 0) + 1
        _LOGGER.info(
            "Generated %d entity descriptions after %s ebusd discovery: %s (%d new entities)",
            len(self.entities),
            source,
            ", ".join(f"{count} {ptype}" for ptype, count in sorted(platform_counts.items())),
            len(additions),
        )
        if source == "delayed":
            values = await self._async_values_from_registers()
            if self._stopped or self._unload_requested:
                return
            self.async_set_updated_data({"ebusd": values})
        else:
            self.async_update_listeners()
        for callback in self._post_discovery_callbacks:
            try:
                callback()
            except Exception:
                _LOGGER.warning("Post-discovery callback failed", exc_info=True)

    # Refresh live scan ownership from each usable find before any runtime definition or fallback read.
    # Discovery-ready graphs still need current address evidence when bus identities change.
    async def _refresh_graph_from_usable_find(self, find_lines: list[str]) -> None:
        discovered = DiscoveryService.build_device_graph(find_lines)
        if self.discovery_ready and self._graph is not None:
            self._graph = merge_device_graphs(self._graph, discovered)
        elif discovered.nodes:
            await self._apply_discovery_graph(discovered, "delayed")
        elif self._graph is not None:
            self._graph = merge_device_graphs(self._graph, discovered)
        self._temporary_values = self._usable_temporary_values()

    # Remove cached registers the bus no longer explains and switch off their entities; clear sentinel values.
    # `prune_allowed` False keeps every register and entity (ebusd still scans, issue #221) but still clears sentinels.
    def _prune_absent_registers(self, graph: DeviceGraph, prune_allowed: bool) -> None:
        live_keys = set(graph.raw_registers) | set(graph.placeholder_registers)
        # Registers the integration defined on this bus keep their entities while ebusd has no value.
        # `define` can drop the cached value, so a post-define find lists them as no-data placeholders
        # or omits them until the next telegram or read; pruning them disabled user-enabled entities (#175)
        # and, once the fallback read re-enabled them, made Home Assistant reload the entry in a loop (#171).
        runtime_defined_key_folds = self.runtime_defined_key_folds()
        stale = [
            rk
            for rk in self.registers
            if prune_allowed
            and rk.casefold() not in runtime_defined_key_folds
            and not _cache_register_is_supported(rk, live_keys, graph)
        ]
        for rk in stale:
            del self.registers[rk]
        if stale:
            _LOGGER.info(
                "Pruned %d stale cache register(s) absent from the bus: %s",
                len(stale),
                ", ".join(sorted(stale)),
            )
        stale_keys = set(stale)
        raw_key_folds = {key.casefold() for key in graph.raw_registers}
        placeholder_keys = {key for key in graph.placeholder_registers if key.casefold() not in raw_key_folds}
        # A runtime-defined register that find omits must not show its previous-session value.
        # It is kept for its entity, but no telegram has arrived since `define`, so it is unavailable.
        listed_folds = raw_key_folds | {key.casefold() for key in graph.placeholder_registers}
        for register_key, register in self.registers.items():
            if register_key.casefold() in runtime_defined_key_folds and register_key.casefold() not in listed_folds:
                register.value = _register_values(register_key, None)
                register.has_data = False
        omitted_runtime_folds = runtime_defined_key_folds - listed_folds
        pruneable_placeholder_keys = {
            key for key in placeholder_keys if prune_allowed and key.casefold() not in runtime_defined_key_folds
        }
        # Issue #305: a register ebusd still lists without a value keeps an entity that already exists; after an ebusd
        # restart these were removed here and the stale-entity repair offered the live rows for removal.
        listed_folds = listed_without_data(graph)
        known_unique_ids = self._known_entity_unique_ids()
        non_exposable_placeholder_keys = {
            key
            for key in pruneable_placeholder_keys
            if _register_disables_fallback_placeholder(key)
            and not keeps_known_entity(key, listed_folds, known_unique_ids)
        }
        pruneable_placeholder_folds = {key.casefold() for key in pruneable_placeholder_keys}
        for entity in self.entities:
            entity_key = f"{entity.circuit}.{entity.name}"
            if entity_key.casefold() in {key.casefold() for key in placeholder_keys} | omitted_runtime_folds:
                # A sentinel is unavailable, never the stale cached number, even for runtime-defined registers.
                entity.raw_value = ""
                if entity_key.casefold() in pruneable_placeholder_folds:
                    entity.enabled_by_default = False
        stale_entity_key_folds = {
            key.casefold() for key in (stale_keys - placeholder_keys) | non_exposable_placeholder_keys
        }
        stale_entities = [
            entity for entity in self.entities if f"{entity.circuit}.{entity.name}".casefold() in stale_entity_key_folds
        ]
        if stale_entities:
            self.entities = [
                entity
                for entity in self.entities
                if f"{entity.circuit}.{entity.name}".casefold() not in stale_entity_key_folds
            ]
            _disable_stale_registry_entities(self.hass, self._entry.entry_id, stale_entities)
            _LOGGER.info("Pruned %d stale cache entit(y/ies) after discovery", len(stale_entities))

    # Ask ebusd whether its bus scan is settled; an unreadable `info` counts as not settled so nothing is pruned.
    # Without an ebusd client there is no scan to wait for (a graph applied from cache or in tests).
    async def _async_bus_scan_settled(self) -> bool:
        if self.ebus is None:
            return True
        try:
            ebusd_info = await self.ebus.get_info()
        except Exception as exc:
            _LOGGER.debug("ebusd info unavailable before pruning: %s", exc)
            return False
        if bus_scan_settled(ebusd_info):
            return True
        _LOGGER.info("ebusd is still scanning the bus; keeping registers missing from find for now")
        return False

    # Keep at most one delayed discovery callback pending.
    # One bounded retry handles transient find failures without polling continuously.
    def _schedule_delayed_rediscovery(self) -> None:
        if self._stopped or self._unload_requested or self._delayed_rediscovery_scheduled:
            return
        self._delayed_rediscovery_scheduled = True
        self._cancel_delayed_rediscovery = async_call_later(
            self.hass,
            DELAYED_REDISCOVERY_DELAY,
            self._async_delayed_rediscover,
        )

    # Refresh discovery once after the initial ebusd startup window.
    # Delayed discovery can fill registers that were unavailable during setup.
    async def _async_delayed_rediscover(self, _: datetime) -> None:
        if self._stopped or self._unload_requested:
            self._cancel_delayed_rediscovery = None
            self._delayed_rediscovery_scheduled = False
            return
        self._cancel_delayed_rediscovery = None
        self._delayed_rediscovery_scheduled = False
        if not self.ebus or not self.ebus.is_connected:
            if self._ebusd_connected:
                await self._async_mark_ebusd_unreachable("ebusd disconnected before delayed discovery")
            return
        if not self.discovery:
            _LOGGER.warning("Delayed ebusd discovery skipped: no discovery service is available")
            return
        try:
            graph = await self.discovery.discover()
        except Exception as exc:
            _LOGGER.warning("Delayed ebusd discovery failed: %s", exc)
            if not self.ebus.is_connected:
                await self._async_mark_ebusd_unreachable(f"delayed discovery lost transport: {exc}")
            elif self._delayed_rediscovery_retry_count == 0:
                self._delayed_rediscovery_retry_count = 1
                if not self._unload_requested:
                    self._schedule_delayed_rediscovery()
            return
        if not graph.nodes:
            _LOGGER.warning("Delayed find returned no graph; retaining current discovery")
            if self._delayed_rediscovery_retry_count == 0:
                self._delayed_rediscovery_retry_count = 1
                if not self._unload_requested:
                    self._schedule_delayed_rediscovery()
            return
        try:
            await self._apply_discovery_graph(graph, "delayed")
        except Exception as exc:
            _LOGGER.warning("Delayed ebusd graph application failed: %s", exc)
            if self._delayed_rediscovery_retry_count == 0:
                self._delayed_rediscovery_retry_count = 1
                if not self._unload_requested:
                    self._schedule_delayed_rediscovery()
            return
        self._delayed_rediscovery_retry_count = 0

    # Schedule the recurring background analysis for recently live registers.
    def _schedule_analysis(self) -> None:
        if self._stopped or self._unload_requested or self._analysis_scheduled:
            return
        self._analysis_scheduled = True
        self._cancel_analysis = async_call_later(
            self.hass,
            ANALYSIS_INTERVAL,
            self._async_run_analysis,
        )

    # Reschedule the analysis loop and hand the live-register set to the service.
    async def _async_run_analysis(self, _: datetime) -> None:
        if self._stopped or self._unload_requested:
            self._cancel_analysis = None
            self._analysis_scheduled = False
            return
        self._cancel_analysis = None
        self._analysis_scheduled = False
        try:
            if self.ebus and self.ebus.is_connected:
                await self._analyze_live_registers()
                await self._async_refresh_stale_entities_issue()
        except Exception:
            _LOGGER.warning("Background register analysis failed", exc_info=True)
        finally:
            if not self._stopped:
                self._schedule_analysis()

    # Raise or clear the repair issue that lists registry entities no entity provides any more, and enabled
    # entities without data that the discovery switches off by default.
    # The old purge was hidden in the options and missed them; a repair with a preview and a confirmation is the
    # way they get removed or switched off. The report is refused while ebusd is disconnected, so a restart never
    # raises it by mistake.
    # Issue #304: the fix flow refuses to run until ebusd's scan is settled, so an issue raised before that could only
    # be closed; it stayed open for good on a bus that kept scanning. The issue follows the same gate: while the scan is
    # not settled it is removed, and it comes back on the first check after the scan settles.
    async def _async_refresh_stale_entities_issue(self) -> None:
        if self._stopped or self._unload_requested:
            return
        if not await self._async_bus_scan_settled():
            await repairs.async_dismiss_stale_entities(self.hass)
            return
        devices = device_registry.async_entries_for_config_entry(
            device_registry.async_get(self.hass), self._entry.entry_id
        )
        registry = entity_registry.async_get(self.hass)
        history = await async_history_entity_ids(self.hass, registry, self._entry.entry_id)
        if history is None or self._stopped or self._unload_requested:
            return
        report = cleanup.stale_report(registry, self.hass.states, self._entry.entry_id, DOMAIN, self, devices, history)
        if report is None:
            return
        if report.has_work:
            await repairs.async_create_stale_entities(
                self.hass, self._entry.entry_id, cleanup.report_placeholders(report)
            )
        else:
            await repairs.async_dismiss_stale_entities(self.hass)

    # Analyze registers that went live since the last tick, discover + enable.
    async def _analyze_live_registers(self) -> None:
        if self._stopped or self._unload_requested:
            return
        live: dict[str, str] = {}
        for key in list(self._live_since_analysis):
            register = self.registers.get(key)
            raw = register.value.get("value") if register else None
            if raw is not None:
                live[key] = raw
        self._live_since_analysis.clear()
        if not live or self._graph is None:
            return

        result: AnalysisResult = self._analysis.analyze(live, self._graph, self.entities)
        if result.new_entities:
            self.entities = merge_entities(self.entities, result.new_entities)
            self._add_new_entities(result.new_entities)
        if result.registers_to_enable:
            await self._enable_registry_entities(result.registers_to_enable)
        for suggestion in result.suggestions:
            _LOGGER.info("Analysis suggestion: %s", suggestion)

    # Register a platform callback to add newly discovered entities at runtime.
    def register_entity_adder(self, entity_type: str, callback: Callable[[list[EntityDescription]], None]) -> None:
        self.entity_adders[entity_type] = callback

    # Register a callback invoked after every applied discovery graph, so
    # hand-built platforms (climate) can add entities once the graph exists.
    def register_post_discovery_callback(self, callback: Callable[[], None]) -> None:
        self._post_discovery_callbacks.append(callback)

    # Run a background analysis pass on-demand (used by the analyze service).
    async def async_run_analysis(self) -> None:
        if not self.ebus or not self.ebus.is_connected:
            return
        await self._analyze_live_registers()

    # Full rediscovery requested by the "rediscover" service: drop the ebusd
    # connection so the next poll reconnects and discovers from scratch.
    async def async_request_rediscover(self) -> None:
        if self._stopped or self._unload_requested:
            return
        _LOGGER.info("Manual ebusd rediscovery requested; reconnecting and rebuilding the discovery graph")
        if self.ebus:
            await self.ebus.disconnect()
        self.ebus = None
        self._ebusd_connected = False
        self._started = False
        self._bus_guard.reset()
        if self._stopped or self._unload_requested:
            return
        await self.async_request_refresh()

    # Push newly discovered entity descriptions to the matching platform adder.
    def _add_new_entities(self, new_entities: list[EntityDescription]) -> None:
        if self._stopped or self._unload_requested:
            return
        by_type: dict[str, list[EntityDescription]] = {}
        for entity in new_entities:
            by_type.setdefault(entity.entity_type, []).append(entity)
        for entity_type, descriptions in by_type.items():
            adder = self.entity_adders.get(entity_type)
            if adder is None:
                _LOGGER.debug("No adder for entity type %s", entity_type)
                continue
            try:
                adder(descriptions)
            except Exception as exc:
                _LOGGER.warning("Entity adder failed for %s: %s", entity_type, exc)

    # Zone numbers the controllers themselves declare unused (`HcNCircuitType = inactive`).
    # The cleanup treats the hand-built climate rows of any other zone as live, even while the zone reports no value.
    def unused_zone_numbers(self) -> frozenset[int]:
        if self._graph is None:
            return frozenset()
        # Issue #282: without any zone controller every zone row is a leftover. The cleanup still only offers them
        # in the repair; nothing is removed without the user's selection.
        if self.discovery_ready and zone_controller_absent(self._graph):
            return ALL_ZONE_NUMBERS
        return unused_zone_numbers(self._graph)

    # The runtime definitions ebusd accepted and ebusd's answer to every definition sent since the last connect.
    # The discovery dump records both, so a dump shows why a defined register is missing.
    def runtime_define_report(self) -> dict[str, object]:
        return {
            "accepted": sorted(self._runtime_definitions.values()),
            "results": dict(sorted(self._runtime_define_results.items())),
        }

    # Casefolded unique ids (without the entry prefix) of the entities this entry already has: its registry rows and
    # the platforms decided this session (the same source as the factory's platform hints).
    def _known_entity_unique_ids(self) -> set[str]:
        known = cleanup.registry_unique_id_folds(entity_registry.async_get(self.hass), self._entry.entry_id)
        known.update(key.casefold() for key in self._determined_platforms)
        return known

    # Casefolded unique ids of the entities of registers ebusd still lists without a value (issue #305). The cleanup
    # never offers their rows: the message exists, only ebusd's cache is empty, as after an ebusd restart.
    def listed_without_data_unique_ids(self) -> set[str]:
        if self._graph is None:
            return set()
        listed_folds = listed_without_data(self._graph)
        return {
            unique_id
            for key in self._graph.placeholder_registers
            if key.casefold() in listed_folds
            for unique_id in register_unique_id_folds(key)
        }

    # Casefolded unique ids of the entities of every register that ever had data. The cleanup never takes them in bulk.
    def seen_with_data_unique_ids(self) -> set[str]:
        return {unique_id for key in self._registers_seen_with_data for unique_id in register_unique_id_folds(key)}

    # Casefolded unique ids of the entities whose register only lacks a read: ebusd lists it as `no data stored`, or
    # it had a value earlier this session. The cleanup does not offer to switch these off (issue #305).
    def unread_unique_ids(self) -> set[str]:
        keys = set(self._registers_seen_with_data)
        if self._graph is not None:
            keys.update(key.casefold() for key in self._graph.unread_registers)
        return {unique_id for key in keys for unique_id in register_unique_id_folds(key)}

    # Casefolded `circuit.name` keys of the registers this integration defined on the current bus.
    # Discovery pruning and no-data disabling must leave these alone while ebusd has no value for them.
    def runtime_defined_key_folds(self) -> set[str]:
        defined = {
            f"{parts[1]}.{parts[2]}".casefold()
            for definition_key in self._runtime_definitions
            if len(parts := definition_key.split(".", 2)) == 3
        }
        # The full-width counters of issue #303 are read by the integration itself; until the first full read their
        # find line says `no data stored` on purpose, which must not prune or switch off their entities.
        return defined | {key.casefold() for key in self._wide_read_plan()}

    # The `read -def` definitions of the full-width counters on the current bus (issue #303); none once ebusd refused
    # `read -def`, so the native value is used again.
    def _wide_read_plan(self, graph: DeviceGraph | None = None) -> dict[str, str]:
        if self._wide_reads_refused:
            return {}
        return build_wide_reads(graph if graph is not None else self._graph)

    # Rewrite the find lines of the full-width counters (issue #303) so ebusd's truncated number never reaches an
    # entity. Before the first discovery the plan comes from the lines themselves.
    def _overlay_wide_find(self, lines: list[str]) -> list[str]:
        if self._wide_reads_refused:
            return lines
        # A graph seeded from the register cache has no scan rows, so the plan then comes from the lines themselves;
        # otherwise ebusd's truncated number would reach the first discovery after a restart.
        graph = self._graph
        if graph is None or not graph.scan_identities:
            graph = DiscoveryService.build_device_graph(lines)
        plan = self._wide_read_plan(graph)
        return overlay_find_lines(lines, plan, self._wide_values) if plan else lines

    # Read one register from the bus for the integration's own reads. A full-width counter (issue #303) is read with
    # its temporary ULG definition; only a `not enabled` refusal falls back to ebusd's native message, a timeout or
    # bus error never does. The arguments follow `EbusService.read_register`.
    async def _read_active(
        self, circuit: str, name: str, *, force: bool = False, max_age: int | None = None
    ) -> str | None:
        if self.ebus is None:
            raise ConnectionError("ebusd is not connected")
        definition = self._wide_definition(circuit, name)
        if definition is not None:
            answer = await self.ebus.read_temporary_definition(definition, raise_transport_errors=True)
            raw = answer if isinstance(answer, str) else None
            if not self._wide_read_refused_by(circuit, name, raw):
                return raw
        # Same arguments as before the full-width reads, so ebusd and test doubles see unchanged native reads.
        if force:
            return await self.ebus.read_register(circuit, name, force=True, raise_transport_errors=True)
        if max_age is not None:
            return await self.ebus.read_register(circuit, name, raise_transport_errors=True, max_age=max_age)
        return await self.ebus.read_register(circuit, name, raise_transport_errors=True)

    # The full-width counters that have no full value yet and are not planned this cycle (issue #303): one first read
    # each per connection, so the entity does not wait for the energy interval. ebusd errors are left to the planner's
    # error gate; the reads still go through the bus guard in the caller.
    def _first_wide_reads(self, planned: list[tuple[str, str]]) -> list[tuple[str, str]]:
        if self._graph is None:
            return []
        planned_folds = {f"{circuit}.{name}".casefold() for circuit, name in planned}
        error_folds = {key.casefold() for key in self._graph.error_registers}
        reads: list[tuple[str, str]] = []
        for key in self._wide_read_plan():
            fold = key.casefold()
            if fold in self._wide_values or fold in planned_folds or fold in error_folds:
                continue
            if fold in self._wide_first_read_tried:
                continue
            self._wide_first_read_tried.add(fold)
            circuit, name = key.split(".", 1)
            reads.append((circuit, name))
        return reads

    # The full-width definition of a register on this bus (issue #303), or None for every other register.
    def _wide_definition(self, circuit: str, name: str) -> str | None:
        key = f"{circuit}.{name}".casefold()
        return next((value for plan_key, value in self._wide_read_plan().items() if plan_key.casefold() == key), None)

    # Record the answer of a full-width read: keep a usable value for the find overlay, and switch the full-width reads
    # off for good when ebusd refuses `read -def`. Returns True when the caller must read the native message instead.
    def _wide_read_refused_by(self, circuit: str, name: str, raw: str | None) -> bool:
        key = f"{circuit}.{name}"
        if is_command_not_enabled(raw):
            _LOGGER.warning("ebusd refuses read -def; %s keeps ebusd's own 16-bit value", key)
            self._wide_reads_refused = True
            self._wide_values.clear()
            return True
        if raw is not None and _usable_register_value(key, raw) is not None:
            self._wide_values[key.casefold()] = raw.strip()
        return False

    # Disable existing no-data entities after rediscovery; analysis re-enables
    # them when the register later returns a real value. An enabled registry
    # entry (disabled_by is None) whose description carries no live value is
    # disabled unless it is a non-default entity — Home Assistant never
    # auto-enables such an entity, so an enabled entry there is an explicit
    # user choice that a temporary no-data result must not undo (issue #152).
    # The supported CTLV2 room-temperature threshold sensor also stays enabled
    # as unknown while its register has no current value.
    def _disable_no_data_registry_entities(self, descriptions: list[EntityDescription]) -> None:
        # Why: while ebusd still scans, a missing value only means "not read yet"; switching the entity off then left
        # 19 Zone 1 settings disabled after an ebusd restart (issue #221). The next settled discovery decides.
        if not self._bus_scan_settled:
            return
        registry = entity_registry.async_get(self.hass)
        disabled = 0
        runtime_defined = self.runtime_defined_key_folds()
        controller = self._graph.heating_controller_result().node if self._graph is not None else None
        listed_folds = listed_without_data(self._graph) if self._graph is not None else set()
        for description in descriptions:
            if (
                str(getattr(description, "name", "") or "").casefold() == "hc1roomtempswitchon"
                and getattr(description, "entity_type", None) == "sensor"
                and controller is not None
                and controller.circuit.casefold() == getattr(description, "circuit", "").casefold()
                and controller.scan_type.upper() == "CTLV2"
            ):
                continue
            if description.raw_value:
                continue
            # A register the integration never reads itself waits for someone else to read it; ebusd still lists it,
            # so its entity is only empty after an ebusd restart, not gone (issue #305).
            parent_key = cleanup.register_key_fold(description)
            if parent_key in listed_folds and _register_disables_fallback_placeholder(parent_key):
                continue
            # Never flip the registry state of a register the integration defined itself.
            # Passive definitions legitimately have no value until the next telegram, and every disabled_by
            # change makes Home Assistant reload the whole entry (issues #171, #175).
            if cleanup.register_key_fold(description) in runtime_defined:
                continue
            # A register that had data earlier in this session is only idle now: switching its entity off made it
            # "no longer provided" and every disabled_by change reloads the whole entry (issues #262, #152).
            if _parent_register_fold(description) in self._registers_seen_with_data:
                continue
            # Only the integration may manage (re-disable) entries it already
            # disabled; a user-disabled entry is never touched.
            for entity_id, entry in registry.entities.items():
                if entry.config_entry_id != self._entry.entry_id or not _registry_matches_description(
                    entry.unique_id, description.unique_id
                ):
                    continue
                if entry.disabled_by is None:
                    # Default-enabled entities lose their enabled state when
                    # no data is present; non-default entities stay as the user
                    # left them.
                    if not description.enabled_by_default:
                        continue
                    registry.async_update_entity(entity_id, disabled_by=RegistryEntryDisabler.INTEGRATION)
                    disabled += 1
        if disabled:
            _LOGGER.info("Disabled %d no-data entities after discovery", disabled)

    # Disable restored entities whose current descriptions have no data, and the known stale B516 month-even counter.
    def disable_no_data_entities(self) -> None:
        """Disable restored entities whose current descriptions have no data."""
        self._disable_no_data_registry_entities(self.entities)
        registry = entity_registry.async_get(self.hass)
        for entity_id, entry in registry.entities.items():
            if (
                entry.config_entry_id == self._entry.entry_id
                and entry.platform == DOMAIN
                and entry.unique_id.lower().endswith("_ebusd_hmu_tmpb516montheven")
                and entry.disabled_by is None
            ):
                registry.async_update_entity(entity_id, disabled_by=RegistryEntryDisabler.INTEGRATION)

    # Enable entities that map to recently live registers (respect user choice).
    # `entities` is the fresh generation that proves a withheld register still has a current entity.
    async def _enable_registry_entities(
        self, register_keys: list[str], entities: list[EntityDescription] | None = None
    ) -> list[str]:
        registry = entity_registry.async_get(self.hass)
        current_entities = self.entities if entities is None else entities
        desired_uids: set[str] = set()
        # A field the factory starts disabled (no data such as an unconnected VR 70/71 input `-`, or metadata with
        # enabled=False) stays off: a live parent register says nothing about that one field (issue #246).
        fields_off_by_default = {
            entity.unique_id.casefold()
            for entity in current_entities
            if entity.field != "value" and entity.enabled_by_default is False
        }
        # "No error" of a module whose error entity starts off is no reason to switch that entity on (issue #267).
        quiet_errors = {
            cleanup.register_key_fold(entity)
            for entity in current_entities
            if entity.enabled_by_default is False and is_no_error_answer(entity.name, entity.raw_value)
        }
        strong_keys = strong_assumption_register_keys(self._graph)
        strong_off = {
            cleanup.register_key_fold(entity)
            for entity in current_entities
            if entity.enabled_by_default is False and cleanup.register_key_fold(entity) in strong_keys
        }
        unreliable_keys = unreliable_register_keys(self._graph)
        generated_register_keys = {f"{entity.circuit}.{entity.name}".casefold() for entity in entities or []}
        for key in register_keys:
            # Raw live data alone cannot re-enable a firmware-unreliable register's stale row.
            if key.casefold() in unreliable_keys and key.casefold() not in generated_register_keys:
                continue
            if key.casefold() in quiet_errors | strong_off:
                continue
            circuit, name = key.split(".", 1)
            suffix = name.lower().replace(" ", "_")
            fields = multi_field_fields(key) or []
            # A multi-field register has no entity for its combined text any more (1.13.5); re-enabling that old row
            # would only bring back an unavailable leftover.
            if not any(field != "value" for field in fields):
                desired_uids.add(f"ebusd_{circuit}_{suffix}")
            # Multi-field registers also expose per-field entities whose
            # unique ids carry a _{field} suffix; include those candidates so
            # they are auto-enabled as well.
            for field in fields:
                field_uid = f"ebusd_{circuit}_{suffix}_{field}"
                if field_uid.casefold() not in fields_off_by_default:
                    desired_uids.add(field_uid)
        desired_uids.update(
            entity.unique_id.casefold() for entity in current_entities if entity.temporary and entity.enabled_by_default
        )
        # A row on another platform than the one generated now (an old `sensor.*` copy of a Status07 bit that is a
        # binary sensor today) shares the unique id but no longer has an entity, so it must stay disabled.
        generated_platforms = {entity.unique_id: entity.entity_type or "sensor" for entity in current_entities}
        enabled: list[str] = []
        for entity_id, entry in registry.entities.items():
            if entry.config_entry_id != self._entry.entry_id:
                continue
            if not any(_registry_matches_description(entry.unique_id, uid) for uid in desired_uids):
                continue
            platform = next(
                (
                    kind
                    for uid, kind in generated_platforms.items()
                    if _registry_matches_description(entry.unique_id, uid)
                ),
                None,
            )
            if platform is not None and entity_id.split(".", 1)[0] != platform:
                continue
            if entry.disabled_by != "integration":
                continue
            registry.async_update_entity(entity_id, disabled_by=None)
            enabled.append(entity_id)
        if enabled:
            _LOGGER.info("Auto-enabled entities with live data: %s", ", ".join(enabled))
        return enabled

    # Drop everything remembered about the definitions of one ebusd connection.
    def _forget_runtime_definitions(self) -> None:
        self._runtime_definitions.clear()
        self._runtime_define_results.clear()
        self._listed_definitions.clear()
        self._last_definition_resend = datetime.min
        self._defined_on_settled_scan = False
        # A new connection may be another ebusd: ask `read -def` again and allow one first full-width read (#303).
        self._wide_reads_refused = False
        self._wide_first_read_tried.clear()

    # Send the definitions of a circuit again when ebusd lost them (an add-on restart without a seen disconnect).
    # The record is kept until ebusd accepts a replacement, so a rejected resend never makes a register look foreign.
    # Definitions cost no bus traffic; the time limit keeps a definition ebusd keeps dropping from looping.
    async def _resend_lost_definitions(self, lines: list[str]) -> None:
        listed = {
            f"{circuit}.{name}".casefold()
            for circuit, name, _ in (DiscoveryService._parse_register(line) for line in lines)
            if circuit and name
        }
        accepted = {
            f"{parts[1]}.{parts[2]}".casefold(): parts[1].casefold()
            for definition in self._runtime_definitions.values()
            if (parts := definition.split(",", 3))[0][:1] in ("r", "u")
        }
        lost_circuits = {
            circuit for key, circuit in accepted.items() if key in self._listed_definitions and key not in listed
        }
        self._listed_definitions.update(key for key in accepted if key in listed)
        if not lost_circuits or datetime.now() - self._last_definition_resend < DEFINITION_RESEND_INTERVAL:
            return
        if not await self._async_bus_scan_settled():
            return
        async with self._define_lock:
            if self._stopped or self._unload_requested or not self.ebus or not self.ebus.is_connected:
                return
            self._last_definition_resend = datetime.now()
            _LOGGER.info("ebusd no longer lists our definitions on %s; sending them again", sorted(lost_circuits))
            for key, definition in list(self._runtime_definitions.items()):
                if definition.split(",", 3)[1].casefold() not in lost_circuits:
                    continue
                if is_hybrid_temporary_read(definition):
                    _LOGGER.warning("Skipping obsolete persistent hybrid definition %s", key)
                    continue
                response = await self.ebus.define_register(definition)
                if self._stopped or self._unload_requested:
                    return
                self._runtime_define_results[key] = response.strip() if response.startswith("ERR:") else "ok"

    # Run one define pass at a time: setup, the energy poll and a resend must not interleave their records.
    async def _define_custom_registers(self) -> None:
        async with self._define_lock:
            await self._define_custom_registers_locked()

    # Inject only evidence-backed runtime register definitions after the bus owner is known.
    # Definitions must follow discovered circuit identity and preserve safe absent-register behavior.
    async def _define_custom_registers_locked(self) -> None:
        if (
            self._stopped
            or self._unload_requested
            or not self.ebus
            or not self.ebus.is_connected
            or self._graph is None
        ):
            return
        self._withheld_runtime_registers.clear()
        self._forget_quick_veto_of_other_ebusd()
        # Definitions may target hardware not present on this bus. ebusd
        # reports those as unavailable; fallback/entity filtering handles that.
        # Keep only definitions verified by upstream or community evidence here.
        #
        # The b516 cooling-energy registers (Z=5 usage code, upstream issue
        # #490) are absent from the shipped HW5103 CSV (upstream issue #600).
        # They report environmental yield / electric consumption for cooling
        # regardless of compressor operation, so they also cover passive
        # brine cooling. Verified live against ebusd; values are Wh. Day and
        # Month variants carry a date payload that must also roll over while
        # connected. Only changed or previously failed definitions are sent.
        defines = build_runtime_defines(
            self._graph,
            datetime.now(),
            self._withheld_runtime_registers,
            frozenset(self.runtime_defined_key_folds() | self._quick_veto_defined),
        )
        defined = 0
        unavailable: list[str] = []
        for definition in defines:
            if self._stopped or self._unload_requested:
                return
            access, circuit, name = definition.split(",", 3)[:3]
            key = f"{access}.{circuit}.{name}"
            if self._runtime_definitions.get(key) == definition:
                continue
            try:
                resp = await self.ebus.define_register(definition)
                if self._stopped:
                    return
                if resp.startswith("ERR:"):
                    unavailable.append(f"{circuit}.{name} ({resp.strip()})")
                    self._runtime_define_results[key] = resp.strip()
                    _LOGGER.debug("Runtime register unavailable: %s (%s)", name, resp)
                else:
                    self._runtime_definitions[key] = definition
                    self._runtime_define_results[key] = "ok"
                    if "quickveto" in name.casefold():
                        self._quick_veto_defined.add(f"{circuit}.{name}".casefold())
                    defined += 1
                    _LOGGER.debug("Runtime register defined: %s", name)
            except Exception as exc:
                unavailable.append(f"{circuit}.{name} ({exc})")
                self._runtime_define_results[key] = f"failed: {exc}"
                _LOGGER.warning("Failed to define register: %s", exc)
        if defined or unavailable:
            # Name the rejected definitions: on the HMUX0 SW0406 bus of discussion 31 none of the defined registers
            # appeared and the count alone could not tell which ones ebusd refused, or why.
            _LOGGER.info(
                "Runtime register definitions complete: %d defined, %d unavailable, %d total%s",
                defined,
                len(unavailable),
                len(defines),
                f"; unavailable: {', '.join(unavailable)}" if unavailable else "",
            )

    # Avoid cache I/O and state publication after teardown begins.
    # An in-flight poll may reach this helper after unload is requested.
    async def _async_values_from_registers(self, registers: list[EbusdRegister] | None = None) -> dict[str, str]:
        if self._stopped or self._unload_requested:
            return {}
        values: dict[str, str] = {}
        held: dict[str, str] = {}
        for reg in registers or list(self.registers.values()):
            for field, value in reg.value.items():
                if value is not None:
                    translated = value
                    if (
                        self.heat_pump_circuit is not None
                        and reg.key.casefold() == f"{self.heat_pump_circuit}.RunDataStatuscode".casefold()
                    ):
                        translated = COMPRESSOR_STATUS_LABELS.get(value, value)
                    for suffix in EBUSD_STATUS_SUFFIXES:
                        if translated.endswith(suffix):
                            translated = translated[: -len(suffix)]
                            break
                    value_key = f"{reg.circuit}.{reg.name}.{field}"
                    # Last step before Home Assistant and the cache, so every source (find, reread, cache) is covered.
                    counter = _counter_key(reg.circuit, reg.name, field)
                    if counter is not None:
                        accepted = self._counter_guard.accept(counter, translated, time.monotonic())
                        if accepted is None:
                            _LOGGER.debug("Holding back implausible counter value %s = %s", value_key, translated)
                            if (last := self._counter_guard.last_accepted(counter)) is not None:
                                held[value_key] = last
                            continue
                    values[value_key] = translated
        if self._stopped or self._unload_requested:
            return {}
        await self._async_save_cache({**values, **held, **self._remembered_cache_entries()})
        if self._stopped or self._unload_requested:
            return {}
        return values

    # Forget the remembered quick veto messages once ebusd reports another version. An upgraded ebusd has restarted
    # without our definitions, so a name it lists then is from its own configuration and must not be replaced.
    def _forget_quick_veto_of_other_ebusd(self) -> None:
        version = self.ebus.version if self.ebus else None
        if not isinstance(version, str) or not version:
            return
        if self._quick_veto_version and version != self._quick_veto_version:
            self._quick_veto_defined.clear()
        self._quick_veto_version = version

    # What the register cache keeps besides values. The keys have no dot, so the loader never takes them for registers.
    def _remembered_cache_entries(self) -> dict[str, str]:
        entries = self._heat_pump_product_cache()
        if self._quick_veto_defined:
            keys = ";".join(sorted(self._quick_veto_defined))
            entries[QUICK_VETO_CACHE_KEY] = f"{self._quick_veto_version}|{keys}"
        if self._registers_seen_with_data:
            entries[SEEN_WITH_DATA_CACHE_KEY] = ";".join(sorted(self._registers_seen_with_data))
        return entries

    # The product name to keep in the register cache, so a restart names new entities right before the bus scan is
    # read (issue #310). The key has no dot, so the cache loader never takes it for a register.
    def _heat_pump_product_cache(self) -> dict[str, str]:
        name = heat_pump_product(self._graph)[0] or self._remembered_heat_pump
        return {HEAT_PUMP_PRODUCT_CACHE_KEY: name} if name else {}

    # Show the current counter values to the guard without publishing them.
    def _judge_counters(self, now: float) -> None:
        for register in self.registers.values():
            for field, value in register.value.items():
                counter = _counter_key(register.circuit, register.name, field)
                if counter is not None and value is not None:
                    self._counter_guard.accept(counter, value, now)

    # Read counters again whose value is held back, straight from the bus, so a wrong answer is replaced and a real
    # reset or jump is accepted. Runs behind the bus guard like every active read; transport errors go to the poll.
    async def _confirm_held_counters(self) -> None:
        if self.ebus is None:
            return
        # Judge the new values first, so a real large step is confirmed in this poll instead of reading unknown once.
        self._judge_counters(time.monotonic())
        for counter in self._counter_guard.take_confirm_reads(time.monotonic()):
            if self._stopped or self._unload_requested:
                return
            if not self._bus_guard.allow():
                self._counter_guard.note_unanswered(counter)
                continue
            try:
                raw = await self._read_active(counter.circuit, counter.name, force=True)
            except ConnectionError, TimeoutError, OSError:
                self._bus_guard.observe_transport_failure()
                raise
            self._bus_guard.observe(counter.circuit, raw)
            register_key = f"{counter.circuit}.{counter.name}"
            usable = _usable_register_value(register_key, raw)
            if usable is None:
                # A passive message answers `element not found` to a forced read; a timeout may work next time.
                if is_transient_ebusd_error(raw):
                    self._counter_guard.note_unanswered(counter)
                else:
                    self._counter_guard.mark_unreadable(counter)
                continue
            fields = _register_values(register_key, usable)
            fresh = fields.get(counter.field)
            if fresh is None:
                self._counter_guard.mark_unreadable(counter)
                continue
            register = self.registers.get(_mapping_key(self.registers, register_key) or register_key)
            if register is not None:
                register.value.update(fields)
            self._counter_guard.confirm(counter, fresh, time.monotonic())

    # Path of the JSON file that stores the last register values of this config entry.
    # Each entry has its own file: two entries (two ebusd instances) used to overwrite one shared cache.
    @property
    def _cache_path(self) -> str:
        return self.hass.config.path(DOMAIN, f"register_cache_{self._entry.entry_id}.json")

    # Path of the cache file that all entries shared before each entry got its own file. It is only read.
    @property
    def _legacy_cache_path(self) -> str:
        return self.hass.config.path(DOMAIN, "register_cache.json")

    # Path of the optional user-edited entity metadata override file.
    def _yaml_overrides_path(self) -> str:
        """Path of the optional user-facing entity metadata override file."""
        return self.hass.config.path(DOMAIN, "entities.yaml")

    # Global energy-counter divisor from the options flow.
    @property
    def _energy_counter_divisor(self) -> float:
        """Global energy-counter scale (divisor) from the Options Flow.

        Defaults to 1.0 (identity), so existing installations see no change.
        The reported value is divided by this factor for the Wh-declared b516
        energy counters; a local ebusd definition that already scales a counter
        (e.g. reports kWh on a Wh register) can be corrected once for the whole
        installation by setting the divisor below/above 1.0 (issue #141).
        """
        options = self._entry.options if hasattr(self._entry, "options") else {}
        raw = options.get(CONF_ENERGY_DIVISOR, DEFAULT_ENERGY_DIVISOR)
        try:
            value = float(raw)
        except TypeError:
            return DEFAULT_ENERGY_DIVISOR
        except ValueError:
            return DEFAULT_ENERGY_DIVISOR
        return value if value > 0 else DEFAULT_ENERGY_DIVISOR

    # Keep temporary read values only while their current owner is proven and no native register uses the name.
    def _usable_temporary_values(self) -> dict[str, str]:
        if (
            self._graph is None
            or not self._ebusd_connected
            or self.ebus is None
            or not self.ebus.is_connected
            or getattr(self.ebus, "last_find_usable", None) is False
        ):
            return {}
        allowed = {key.casefold() for key in build_hybrid_temporary_reads(self._graph)}
        native = {key.casefold() for key in (*self._graph.raw_registers, *self._graph.placeholder_registers)}
        return {
            key: value
            for key, value in self._temporary_values.items()
            if key.casefold() in allowed and key.casefold() not in native
        }

    # Read a temporary sensor value without falling back to a native register or the persistent cache.
    def temporary_register_value(self, circuit: str, name: str) -> str | None:
        expected = f"{circuit}.{name}".casefold()
        return next(
            (value for key, value in self._usable_temporary_values().items() if key.casefold() == expected), None
        )

    # Generate the entity descriptions with a platform hint per unique id, then record the platforms real values chose.
    # A register that reads `no data stored` keeps the platform it had (issue #152): the factory used to fall back to
    # `sensor`, Home Assistant kept both registry rows and the stale-entity repair listed the abandoned one. The hints
    # are rebuilt on every call because the registry changes between the cache seed, discovery and fallback passes.
    def _generate_entities(
        self, graph: DeviceGraph, yaml_overrides: dict[str, dict[str, object]]
    ) -> list[EntityDescription]:
        hints = cleanup.registry_platforms(entity_registry.async_get(self.hass), self._entry.entry_id)
        hints.update(self._determined_platforms)
        entities = self.entity_factory.generate(graph, yaml_overrides=yaml_overrides, known_platforms=hints)
        temporary = self._usable_temporary_values() if graph is self._graph else {}
        if temporary:
            nodes = dict(graph.nodes)
            for key in temporary:
                circuit, _ = key.split(".", 1)
                node = nodes[circuit]
                nodes[circuit] = replace(node, registers=[*node.registers, key], has_data=True)
            projected = replace(graph, nodes=nodes, raw_registers={**graph.raw_registers, **temporary})
            temporary_keys = frozenset(key.casefold() for key in temporary)
            entities.extend(
                entity
                for entity in self.entity_factory.generate(
                    projected, yaml_overrides=yaml_overrides, known_platforms=hints, temporary_keys=temporary_keys
                )
                if entity.temporary
            )
        self._determined_platforms.update(determined_platforms(entities))
        return entities

    # Load the user's entities.yaml metadata overrides in the executor, so reading the file never blocks the event loop.
    async def _async_load_yaml_overrides(self) -> dict[str, dict[str, object]]:
        """Load ``config/vaillant_ebus/entities.yaml`` metadata overrides.

        The file is optional; a missing or invalid file yields an empty mapping
        (with a warning for invalid YAML) so discovery and entity generation
        always proceed. Keys are ``<circuit>.<name>`` register keys, values are
        the metadata keys documented in ``docs/setup.md``.
        """
        overrides: dict[str, dict[str, object]] = {}
        path = self._yaml_overrides_path()
        if await self.hass.async_add_executor_job(os.path.isfile, path):
            # Executor job: parse the overrides YAML file.
            def _read() -> object:
                with open(path, encoding="utf-8") as handle:
                    return yaml.safe_load(handle)

            try:
                raw = await self.hass.async_add_executor_job(_read)
            except Exception as exc:  # noqa: BLE001 - surface invalid YAML safely
                _LOGGER.warning("Unable to load %s: %s", path, exc)
                raw = None

            if raw is not None and not isinstance(raw, dict):
                _LOGGER.warning("%s must be a mapping; ignoring invalid overrides", path)
                raw = None
            if isinstance(raw, dict):
                for key, value in raw.items():
                    if isinstance(key, str) and isinstance(value, dict):
                        overrides[key] = dict(value)

        # Apply Options Flow settings even when the optional YAML file is absent
        # or invalid; the global setting must not depend on a second config file.
        self._apply_global_energy_divisor(overrides)
        return overrides

    # Wh-declared energy counters that carry a scalar accumulation and may be
    # scaled differently by local ebusd definitions (issue #141). When the
    # global energy-counter divisor differs from 1.0, the reported value is
    # divided by it here unless the user's entities.yaml already sets an
    # explicit per-register divisor.
    _ENERGY_DIVISOR_REGISTERS = (
        "CoolEnvYieldTotal",
        "CoolEnvYieldDay",
        "CoolEnvYieldMonth",
        "CoolElecConsTotal",
        "CoolElecConsDay",
        "HcElecConsTotal",
        "HcElecConsDay",
        "HwcElecConsTotal",
        "HwcElecConsDay",
    )

    # Add the global divisor to the energy-counter overrides that do not set their own; a divisor of 1 changes nothing.
    def _apply_global_energy_divisor(self, overrides: dict[str, dict[str, object]]) -> None:
        divisor = self._energy_counter_divisor
        if divisor == 1.0:
            return
        # The b516/runtime energy counters live on the discovered heat-pump circuit.
        # This is only a metadata override namespace; it is not a bus target.
        circuit = self.heat_pump_circuit or "hmu"
        for name in self._ENERGY_DIVISOR_REGISTERS:
            key = f"{circuit}.{name}"
            entry = overrides.setdefault(key, {})
            if "divisor" not in entry:
                entry["divisor"] = divisor

    # Report whether the coordinator may still commit work to disk.
    # The cache publish job reads this flag from the executor thread right before it replaces the file.
    def _is_active(self) -> bool:
        return not (self._stopped or self._unload_requested)

    # Commit register-cache updates only while the coordinator is active.
    # A late executor write can overwrite cache data from a reloaded coordinator.
    async def _async_save_cache(self, values: dict[str, str]) -> None:
        if self._stopped or self._unload_requested:
            return
        cache_path = self._cache_path
        try:
            write_future = asyncio.ensure_future(
                self.hass.async_add_executor_job(_write_cache_temp, cache_path, values)
            )
            try:
                staged_path = await asyncio.shield(write_future)
            except asyncio.CancelledError:
                write_future.add_done_callback(partial(_discard_cancelled_cache_write, self.hass))
                raise
            # The publish job replaces the file only while active and removes the staging file in every case.
            # Shielded so cancelling the caller cannot stop a queued publish job, which owns the staging-file cleanup.
            await asyncio.shield(
                asyncio.ensure_future(
                    self.hass.async_add_executor_job(_publish_cache, staged_path, cache_path, self._is_active)
                )
            )
        except Exception:
            # Log the path and failure class only — never cache values.
            _LOGGER.warning("Failed to save register cache to %s", cache_path, exc_info=True)

    # Read the register cache in the executor; a missing or unreadable file gives an empty cache.
    async def _async_load_cache(self) -> dict[str, str]:
        try:
            # Executor job: read the cache file as JSON. An entry without its own file yet starts from the
            # shared file of earlier versions, so an update does not drop the cached values.
            def _read():
                try:
                    cache_file = open(self._cache_path)
                except FileNotFoundError:
                    cache_file = open(self._legacy_cache_path)
                with cache_file as f:
                    return json.load(f)

            return await self.hass.async_add_executor_job(_read)
        except FileNotFoundError:
            # First run without a cache file is normal — not a failure.
            return {}
        except Exception:
            # Corrupt or unreadable cache falls back to empty; keep the reason visible.
            _LOGGER.warning("Could not read register cache from %s; using empty cache", self._cache_path, exc_info=True)
            return {}

    # Whether a circuit is present in the current discovery graph. Used to
    # decide whether a Home Assistant device is still provided by the
    # integration (and may not be deleted) or is a stale ghost.
    def has_discovered_circuit(self, circuit: str) -> bool:
        return self._graph is not None and any(key.casefold() == circuit.casefold() for key in self._graph.nodes)

    # Name the logical DHW device after the hardware that owns it: a heat pump
    # has a hot-water cylinder, not a boiler. Boiler-only and unresolved buses
    # keep the historical "Boiler (DHW)" name for stability.
    def _dhw_device_name(self) -> str:
        if self._graph is not None and self._graph.heat_pump_result().status == ResolutionStatus.UNIQUE:
            return "Domestic Hot Water"
        return CIRCUIT_NAMES.get("dhw", "Boiler (DHW)")

    # Build the Home Assistant device info of a circuit: name and model from the heat pump, the circuit tables or the
    # scan type, versions from the scan, linked to its parent device.
    def get_device_info(self, circuit: str) -> DeviceInfo:
        scan_type = ""
        scan_sw = ""
        scan_hw = ""
        parent: str | None = None
        node: DeviceNode | None = None

        if self._graph is not None:
            node = next(
                (candidate for key, candidate in self._graph.nodes.items() if key.casefold() == circuit.casefold()),
                None,
            )

        if node:
            scan_type = node.scan_type
            scan_sw = node.scan_sw
            scan_hw = node.scan_hw
            parent = node.parent

        circuit_lower = circuit.lower()
        if node is not None and node.device_type == DeviceType.HEAT_PUMP:
            name, manufacturer = heat_pump_product(self._graph)
            if not name and self._remembered_heat_pump:
                name = self._remembered_heat_pump
                manufacturer = "Saunier Duval" if name.startswith("Saunier Duval") else "Vaillant"
            elif not name:
                name = CIRCUIT_NAMES.get("hmu", "Vaillant heat pump")
                manufacturer = "Vaillant"
        elif circuit_lower == "dhw":
            name = self._dhw_device_name()
            manufacturer = "Vaillant"
        elif circuit_lower in CIRCUIT_NAMES:
            name = CIRCUIT_NAMES[circuit_lower]
            manufacturer = "Vaillant"
        elif len(circuit_lower) == 5 and circuit_lower.startswith("ctlv") and circuit_lower[-1].isdigit():
            name = "Vaillant sensoCOMFORT Control"
            manufacturer = "Vaillant"
        elif scan_type:
            name = f"Vaillant {scan_type}"
            manufacturer = "Vaillant"
        elif circuit_lower.startswith("z"):
            name = f"Zone {circuit[1:]}"
            manufacturer = "Vaillant"
        elif circuit_lower.startswith("hc"):
            name = f"Heating Circuit {circuit[2:]}"
            manufacturer = "Vaillant"
        else:
            name = f"Vaillant {circuit}"
            manufacturer = "Vaillant"

        ebusd_version = self.ebus.version if self.ebus else None
        # The device name is translated where Home Assistant supports it (2026.11 and newer). The English name stays
        # in the info: it is the model, the fallback and the base of the entity ids.
        translation: dict[str, Any] = {}
        ref = device_name_ref(name) if DEVICE_NAME_TRANSLATION_SUPPORTED else None
        if ref is not None:
            translation = {"translation_key": ref[0], "translation_placeholders": ref[1]}
        fields: dict[str, Any] = {
            "identifiers": {device_identifier(DOMAIN, self._entry.entry_id, circuit)},
            "name": name,
            "manufacturer": manufacturer,
            "model": name,
            "sw_version": scan_sw or ebusd_version,
            "hw_version": scan_hw,
            **translation,
        }
        if parent:
            link = self._parent_link(parent)
            if not link:
                _LOGGER.debug("Parent device %s is not registered yet", parent)
            fields.update(link)
        # Built in one call: Home Assistant deprecates changing `DeviceInfo` like a dict.
        return DeviceInfo(**fields)

    # Link a child device to this config entry's parent device. From 2026.8 the registry has a lookup scoped to the
    # config entry and accepts `via_device_id`; older cores reject that key and take `via_device`. The class is asked,
    # not the instance, so a test double without the method counts as an older core.
    def _parent_link(self, parent: str) -> dict[str, Any]:
        registry = device_registry.async_get(self.hass)
        identifier = device_identifier(DOMAIN, self._entry.entry_id, parent)
        if hasattr(type(registry), "async_get_device_by_identifier"):
            scoped = registry.async_get_device_by_identifier(identifier, self._entry.entry_id)
            return {} if scoped is None else {"via_device_id": scoped.id}
        device = registry.async_get_device(identifiers={identifier})
        if device is None or self._entry.entry_id not in device.config_entries:
            return {}
        return {"via_device": identifier}

    # Select a unique discovered owner for a logical register map entry.
    def _fallback_candidate(self, logical_circuit: str, name: str) -> str | None:
        return fallback_candidate(self._graph, self.resolve_register_circuit, logical_circuit, name)

    # Read temporary settings only with current hardware proof and without replacing native ebusd messages.
    async def _read_temporary_settings(self) -> None:
        if self._graph is None or self.ebus is None or not self._ebusd_connected or not self.ebus.is_connected:
            return
        ebus = self.ebus
        if not await self._async_bus_scan_settled():
            self._temporary_values.clear()
            return
        if getattr(ebus, "last_find_usable", None) is False:
            self._temporary_values.clear()
            return
        definitions = build_hybrid_temporary_reads(self._graph)
        allowed = {key.casefold() for key in definitions}
        native = {key.casefold() for key in (*self._graph.raw_registers, *self._graph.placeholder_registers)}
        self._temporary_values = {
            key: value
            for key, value in self._temporary_values.items()
            if key.casefold() in allowed and key.casefold() not in native
        }
        added = False
        for key, definition in definitions.items():
            if self._stopped or self._unload_requested:
                return
            if (
                self._graph is None
                or key not in build_hybrid_temporary_reads(self._graph)
                or self.ebus is not ebus
                or not self._ebusd_connected
                or getattr(ebus, "last_find_usable", None) is False
                or not ebus.is_connected
            ):
                self._temporary_values.clear()
                break
            native = {item.casefold() for item in (*self._graph.raw_registers, *self._graph.placeholder_registers)}
            if key.casefold() in native:
                continue
            if not self._bus_guard.allow():
                self._temporary_values.clear()
                return
            now = time.monotonic()
            if (
                now - self._temporary_last_read.get(key.casefold(), float("-inf"))
                < ENERGY_POLL_INTERVAL.total_seconds()
            ):
                continue
            self._temporary_last_read[key.casefold()] = now
            circuit, _ = key.split(".", 1)
            try:
                raw = await ebus.read_temporary_definition(definition, raise_transport_errors=True)
            except ConnectionError, TimeoutError, OSError:
                self._bus_guard.observe_transport_failure()
                self._temporary_values.clear()
                raise
            if self._stopped or self._unload_requested:
                return
            if self._bus_guard.observe(circuit, raw):
                _LOGGER.warning("Pausing active ebusd reads after repeated bus errors (last: %s)", key)
            current_definitions = build_hybrid_temporary_reads(self._graph)
            current_native = (
                {item.casefold() for item in (*self._graph.raw_registers, *self._graph.placeholder_registers)}
                if self._graph is not None
                else set()
            )
            if (
                key not in current_definitions
                or key.casefold() in current_native
                or self.ebus is not ebus
                or not self._ebusd_connected
                or getattr(ebus, "last_find_usable", None) is False
                or not ebus.is_connected
            ):
                self._temporary_values.pop(key, None)
                continue
            value = _usable_register_value(key, raw)
            if value is None:
                self._temporary_values.pop(key, None)
                _LOGGER.warning("Temporary ebusd read %s returned no usable value: %s", key, raw)
                continue
            added |= key not in self._temporary_values
            self._temporary_values[key] = value
        if added and self._graph is not None:
            graph = self._graph
            yaml_overrides = await self._async_load_yaml_overrides()
            if self._stopped or self._unload_requested or self._graph is not graph:
                return
            generated = self._generate_entities(graph, yaml_overrides)
            known = {(entity.entity_type, entity.unique_id) for entity in self.entities}
            additions = [entity for entity in generated if (entity.entity_type, entity.unique_id) not in known]
            self.entities = merge_entities(self.entities, generated)
            self._add_new_entities(additions)
            await self._enable_registry_entities([], generated)

    # Read only mapped registers that are safe for active fallback polling.
    # Fallback probes must not bypass per-register polling restrictions.
    async def _fallback_read(
        self,
        include_placeholders: bool = False,
        include_energy: bool = False,
        skip_cache: set[str] | None = None,
        skip_reads: set[str] | None = None,
        retry_reads: set[str] | None = None,
    ) -> None:
        if not self.ebus or not self.ebus.is_connected or self._graph is None:
            return
        # Do not let a retained graph authorize polls after an unusable find.
        # Its circuit ownership may no longer match the devices currently on the bus.
        if getattr(self.ebus, "last_find_usable", None) is False:
            return
        # Send no active read while the bus guard is paused after repeated bus errors.
        # A stuck adapter fails every request, and repeating the whole read set each cycle keeps it busy.
        if not self._bus_guard.allow():
            _LOGGER.debug("Fallback read skipped: active reads are paused after repeated ebusd bus errors")
            return
        candidates = plan_fallback_reads(
            self._graph,
            self._last_find_keys,
            self._runtime_definitions,
            self.resolve_register_circuit,
            REGISTER_MAP,
            include_placeholders=include_placeholders,
            include_energy=include_energy,
            skip_reads=skip_reads,
            withheld=self._withheld_runtime_registers,
            retry_reads=retry_reads or set(),
        )
        # Every-poll values ask ebusd for a value younger than half the poll interval; all other reads may use its
        # cache (300 s by default), which keeps settings and counters off the bus (issue #260).
        candidates.extend(self._first_wide_reads(candidates))
        live_reads = plan_live_reads(self._graph, self._runtime_definitions)
        live_max_age = max(5, int(self.update_interval.total_seconds()) // 2) if self.update_interval else 5
        _LOGGER.info("Fallback reading %d known register(s)", len(candidates))
        added = 0
        read_with_data = 0
        for circuit, name in candidates:
            if self._stopped or self._unload_requested:
                return
            key = f"{circuit}.{name}"
            register_key = _mapping_key(self.registers, key) or key
            if not self._bus_guard.allow():
                continue
            try:
                # A probe after a pause must reach the bus: a cached answer would close the guard on a stuck adapter.
                if self._bus_guard.probing:
                    read = self._read_active(circuit, name, force=True)
                elif (circuit.casefold(), name.casefold()) in live_reads:
                    read = self._read_active(circuit, name, max_age=live_max_age)
                else:
                    read = self._read_active(circuit, name)
                try:
                    value = await read
                except ConnectionError, TimeoutError, OSError:
                    self._bus_guard.observe_transport_failure()
                    raise
                if self._stopped or self._unload_requested:
                    return
                if self._bus_guard.observe(circuit, value):
                    _LOGGER.warning(
                        "Pausing active ebusd reads for %d s after repeated bus errors (last: %s on %s). "
                        "If the adapter is stuck, resetting it clears the error; cached values stay available",
                        self._bus_guard.snapshot()["pause_seconds"],
                        value,
                        key,
                    )
                was_new = register_key not in self.registers
                value = _usable_register_value(register_key, value)
                if value and (value.startswith("or:") or "read [-" in value):
                    value = None
                if value is None:
                    # Never resurrect a stale value for a register the bus no
                    # longer exposes: the issue #99 clearing reports "no data
                    # stored" as unknown, so the cache may only back a value for
                    # a register the discovery graph still configures (currently
                    # idle) or before a graph exists (startup/cache seeding).
                    graph = self._graph
                    if graph is None or any(raw_key.casefold() == key.casefold() for raw_key in graph.raw_registers):
                        cache = await self._async_load_cache()
                        if self._stopped or self._unload_requested:
                            return
                        cache_key = f"{circuit}.{name}.value"
                        cached = next(
                            (
                                cached_value
                                for cached_name, cached_value in cache.items()
                                if cached_name.casefold() == cache_key.casefold()
                            ),
                            None,
                        )
                        cached = _usable_register_value(register_key, cached)
                        skipped = {item.casefold() for item in (skip_cache or set())}
                        if cached is not None and key.casefold() not in skipped:
                            value = cached
                if value is None:
                    register = self.registers.get(register_key)
                    current_value = register.value.get("value") if register is not None else None
                    is_empty_marker = isinstance(current_value, str) and current_value.strip().lower().startswith(
                        "(empty"
                    )
                    if (
                        register is not None
                        and (
                            graph is None
                            or not any(raw_key.casefold() == key.casefold() for raw_key in graph.raw_registers)
                        )
                        and not is_empty_marker
                    ):
                        register.value = _register_values(register_key, None)
                        register.has_data = False
                    continue
                if value is not None:
                    read_with_data += 1
                    if was_new:
                        self.registers[register_key] = EbusdRegister(
                            circuit=circuit,
                            name=name,
                            fields=["value"],
                            value=_register_values(register_key, value),
                            has_data=True,
                        )
                        added += 1
                    else:
                        self.registers[register_key].value.update(_register_values(register_key, value))
                        self.registers[register_key].has_data = True
                    _LOGGER.debug("Fallback read %s = %s", key, value)
            except ConnectionError, TimeoutError, OSError:
                raise
            except Exception as exc:
                _LOGGER.warning("Fallback read failed: %s (%s)", key, exc)
        if include_energy:
            await self._read_temporary_settings()
        if self._stopped or self._unload_requested:
            return
        if self._graph is not None:
            graph = self._graph
            graph_additions = [
                (key, register)
                for key, register in self.registers.items()
                if register.has_data and key not in graph.raw_registers and register.circuit in graph.nodes
            ]
            if graph_additions:
                yaml_overrides = await self._async_load_yaml_overrides()
                if self._stopped or self._unload_requested:
                    return
                graph = self._graph
                if graph is None:
                    return
                graph_additions = [
                    (key, register)
                    for key, register in self.registers.items()
                    if register.has_data and key not in graph.raw_registers and register.circuit in graph.nodes
                ]
                for key, register in graph_additions:
                    node = graph.nodes[register.circuit]
                    graph.raw_registers[key] = register.value.get("value") or ""
                    if key not in node.registers:
                        node.registers.append(key)
                    node.has_data = True
                    self._last_find_keys.add(key)
                if graph_additions:
                    _LOGGER.info("Fallback read added %d register(s) to discovery", len(graph_additions))
                    generated = self._generate_entities(graph, yaml_overrides)
                    if self._stopped or self._unload_requested:
                        return
                    known = {(entity.entity_type, entity.unique_id) for entity in self.entities}
                    additions = [entity for entity in generated if (entity.entity_type, entity.unique_id) not in known]
                    self.entities = merge_entities(self.entities, generated)
                    self._add_new_entities(additions)
                    await self._enable_registry_entities(list(graph.raw_registers), generated)
                    if self._stopped or self._unload_requested:
                        return
        _LOGGER.info(
            "Fallback read complete: %d/%d registers with data (%d new)", read_with_data, len(candidates), added
        )

    # Refresh register data and recover disconnected ebusd sessions.
    # Failed reconnects must retry, and repairs clear only after a valid poll cycle.
    async def _async_update_data(self) -> CoordinatorState:
        if self._stopped or self._unload_requested:
            return {"ebusd": {}}
        if not self._cache_seeded:
            await self._async_seed_entities_from_cache()
            if self._stopped or self._unload_requested:
                return {"ebusd": {}}
            self._cache_seeded = True

        if self._ebusd_connected and (self.ebus is None or not self.ebus.is_connected):
            await self._async_mark_ebusd_unreachable("ebusd transport closed between coordinator polls")
            if self._stopped or self._unload_requested:
                return {"ebusd": {}}

        if not self._ebusd_connected:
            if self._setup_task is not None:
                if not self._setup_task.done():
                    # A setup attempt on a stuck adapter can run for minutes; the old values must not count as
                    # current meanwhile, or the entities flip between unavailable and available (issue #193).
                    self._raise_when_values_are_stale()
                    return {"ebusd": await self._async_values_from_registers()}
                setup_task = self._setup_task
                self._setup_task = None
                setup_failed = setup_task.cancelled()
                if not setup_failed:
                    setup_error = setup_task.exception()
                    if setup_error is not None:
                        _LOGGER.error("ebusd setup task failed unexpectedly: %s", setup_error)
                        setup_failed = True
                if setup_failed or not self._ebusd_connected:
                    self._started = False
            if not self._started:
                self._started = True
                if not self._unload_requested:
                    self._setup_task = self.hass.async_create_task(self._async_run_setup_task())
            self._raise_when_values_are_stale()
            return {"ebusd": await self._async_values_from_registers()}

        if self.ebus and self.ebus.is_connected:
            try:
                now = datetime.now()
                poll_energy = now - self._last_energy_poll >= ENERGY_POLL_INTERVAL
                lines = self._overlay_wide_find(await self.ebus.find_registers())
                if self._stopped or self._unload_requested:
                    return {"ebusd": await self._async_values_from_registers()}
                if getattr(self.ebus, "last_find_usable", None) is False:
                    _LOGGER.warning("ebusd find returned no usable rows; keeping the current graph topology")
                    self._temporary_values.clear()
                    error_registers: set[str] = set()
                    for line in lines:
                        circuit, name, value = DiscoveryService._parse_register(line)
                        if not circuit or not name or value is not None or "." in name:
                            continue
                        raw_value = line.partition("=")[2]
                        if not is_ebusd_error_value(raw_value):
                            continue
                        source_key = f"{circuit}.{name}"
                        register_key = _mapping_key(self.registers, source_key) or source_key
                        error_registers.update((source_key, register_key))
                        register = self.registers.get(register_key)
                        if register is not None:
                            register.value = _register_values(register_key, None)
                            register.has_data = False
                    if self._graph is not None:
                        self._graph.error_registers = error_registers
                    return {"ebusd": await self._async_values_from_registers()}
                await self._refresh_graph_from_usable_find(lines)
                if self._stopped or self._unload_requested or not self.ebus or not self.ebus.is_connected:
                    return {"ebusd": await self._async_values_from_registers()}
                if not self._ebusd_connected and self.discovery_ready:
                    self._ebusd_connected = True
                await self._resend_lost_definitions(lines)
                if self._stopped or self._unload_requested or not self.ebus or not self.ebus.is_connected:
                    return {"ebusd": await self._async_values_from_registers()}
                if poll_energy or (self._bus_scan_settled and not self._defined_on_settled_scan):
                    self._defined_on_settled_scan = self._bus_scan_settled
                    previous_definitions = self._runtime_definitions.copy()
                    await self._define_custom_registers()
                    if self._stopped or self._unload_requested:
                        return {"ebusd": await self._async_values_from_registers()}
                    if self._runtime_definitions != previous_definitions:
                        lines = self._overlay_wide_find(await self.ebus.find_registers())
                        if self._stopped or self._unload_requested:
                            return {"ebusd": await self._async_values_from_registers()}
                        if getattr(self.ebus, "last_find_usable", None) is False:
                            _LOGGER.warning(
                                "Post-definition ebusd find returned no usable rows; skipping active fallback reads"
                            )
                            return {"ebusd": await self._async_values_from_registers()}
                        await self._refresh_graph_from_usable_find(lines)
                        if self._stopped or self._unload_requested or not self.ebus or not self.ebus.is_connected:
                            return {"ebusd": await self._async_values_from_registers()}
                updated = 0
                invalid_values: set[str] = set()
                no_data_values: set[str] = set()
                error_values: set[str] = set()
                transient_error_values: set[str] = set()
                batch_with_data: set[str] = set()
                for line in lines:
                    # Shared parser: sentinel/no-data values come back as None.
                    circuit, name, val = DiscoveryService._parse_register(line)
                    if not circuit or not name:
                        continue
                    source_key = f"{circuit}.{name}"
                    if "." in name:
                        continue
                    key = source_key
                    key = _mapping_key(self.registers, key) or key
                    if val is None:
                        no_data_values.add(key)
                        if is_ebusd_error_value(line.partition("=")[2]) and key not in batch_with_data:
                            error_values.update((source_key, key))
                            if is_transient_ebusd_error(line.partition("=")[2]):
                                transient_error_values.update((source_key, key))
                        if key.lower().partition(".")[::2] in _HMUX0_PRECISE_TEMPERATURE_KEYS:
                            raw = line.split("=", 1)[1].strip()
                            if not is_no_data_value(raw):
                                invalid_values.add(key)
                        # The DHW storage-temp register can return an explicit
                        # empty/NaN sentinel ("(empty ...7fffffff)") that means a
                        # cylinder is NOT connected. That is a meaningful value,
                        # not generic "no data", so keep it through to the
                        # tank-presence sensor instead of collapsing it to None.
                        # Only is_no_data_value-known sentinels that are NOT the
                        # empty-NaN marker stay generic no-data.
                        elif name.lower() == "hwcstoragetemp":
                            raw = line.split("=", 1)[1].strip()
                            is_empty_marker = raw.strip().lower().startswith("(empty")
                            if is_empty_marker and key not in batch_with_data:
                                self.registers.setdefault(
                                    key,
                                    EbusdRegister(
                                        circuit=circuit,
                                        name=name,
                                        fields=["value"],
                                        value=_register_values(key, raw.strip()),
                                        has_data=False,
                                    ),
                                ).value.update(_register_values(key, raw.strip()))
                                # Guard against a later stale "no data stored"
                                # double-line in the same batch wiping this
                                # explicit marker: treat it as "has data" for
                                # this pass like a readable value.
                                batch_with_data.add(key)
                                continue
                        # A register that no longer carries data must not keep
                        # emitting its last value, otherwise the entity freezes
                        # at a stale reading (issue #99). But ebusd's `find -a`
                        # lists some registers twice — a readable definition and
                        # a stale one reporting "no data stored". When this batch
                        # already carried a readable value for the key, the stale
                        # line must not wipe it.
                        if key not in batch_with_data and key in self.registers:
                            # Clear every field, not just the synthetic `value`:
                            # a multi-field register (e.g. hmu Status01) stores
                            # its named fields separately, and leaving them set
                            # would keep the per-field sensors frozen at their
                            # last decode (issue #99/#102).
                            self.registers[key].value = _register_values(key, None)
                        continue
                    val = _usable_register_value(key, val)
                    if val is None:
                        continue
                    error_values.discard(source_key)
                    error_values.discard(key)
                    transient_error_values.discard(source_key)
                    transient_error_values.discard(key)
                    self._live_since_analysis.add(key)
                    self._registers_seen_with_data.add(key.casefold())
                    batch_with_data.add(key)
                    if key not in self.registers:
                        self.registers[key] = EbusdRegister(
                            circuit=circuit,
                            name=name,
                            fields=["value"],
                            value=_register_values(key, val),
                            has_data=True,
                        )
                        updated += 1
                    else:
                        self.registers[key].value.update(_register_values(key, val))
                        self.registers[key].has_data = True
                        updated += 1
                self._refresh_find_keys()
                if self._graph is not None:
                    self._graph.error_registers = error_values
                poll_placeholders = now - self._last_placeholder_poll >= PLACEHOLDER_POLL_INTERVAL
                if poll_placeholders:
                    self._last_placeholder_poll = now
                await self._fallback_read(
                    include_placeholders=poll_placeholders,
                    include_energy=poll_energy,
                    skip_cache=invalid_values | no_data_values,
                    # Why: a register cached with a transient bus error (read timeout) is read again on the placeholder
                    # interval, so one failure does not stop it for good (issue #223). Layout errors stay skipped.
                    skip_reads=error_values - transient_error_values if poll_placeholders else error_values,
                    retry_reads=transient_error_values if poll_placeholders else None,
                )
                if self._stopped or self._unload_requested:
                    return {"ebusd": await self._async_values_from_registers()}
                await self._confirm_held_counters()
                if self._stopped or self._unload_requested:
                    return {"ebusd": await self._async_values_from_registers()}
                self._disable_no_data_registry_entities(self.entities)
                if poll_energy:
                    self._last_energy_poll = now
                heat_pump_circuit = self.heat_pump_circuit
                if heat_pump_circuit is not None:
                    zero_idle_registers(self.registers, heat_pump_circuit)
                if self._ebusd_repair_pending and self.discovery_ready:
                    await repairs.async_dismiss_ebusd_unreachable(self.hass)
                    if self._stopped or self._unload_requested:
                        return {"ebusd": {}}
                    self._ebusd_repair_pending = False
                if self._ebusd_connected:
                    self._unreachable_since = None
                if updated:
                    _LOGGER.info("Poll updated %d registers", updated)
                return {"ebusd": await self._async_values_from_registers()}
            except ConnectionError, TimeoutError, OSError:
                if self._stopped or self._unload_requested:
                    return {"ebusd": await self._async_values_from_registers()}
                _LOGGER.warning("ebusd connection lost, reconnecting")
                self._ebusd_repair_pending = True
                try:
                    # Only dismiss the repair issue when this call actually
                    # dialed; a skipped single-flight reconnect proves nothing.
                    reconnected = await self.ebus._reconnect() if self.ebus else False
                    if self._stopped or self._unload_requested:
                        return {"ebusd": await self._async_values_from_registers()}
                    if reconnected:
                        # Keep the bus guard as it is across a transport reconnect.
                        # Issue #193 - the adapter sits behind ebusd, so a new TCP connection says nothing about
                        # it being reset; clearing the guard here restarted the pause at 60 s and sent the whole
                        # read set again. A rediscovery requested by the owner still resets it.
                        self._forget_runtime_definitions()
                        self._last_energy_poll = datetime.min
                        ebus = self.ebus
                        if ebus:
                            await ebus.disconnect()
                        self.ebus = None
                        self.discovery = None
                        await self._async_mark_ebusd_unreachable("transport restored; fresh discovery is required")
                except Exception as exc:
                    _LOGGER.error("ebusd reconnect failed: %s", exc)
                    reconnected = False
                if not reconnected:
                    await self._async_mark_ebusd_unreachable("transport reconnect failed")

        return {"ebusd": await self._async_values_from_registers()}

    # Write one or more registers through the central write path. Each write is
    # verified by read-back. Sequences are dependent: stop at the first failure
    # instead of writing later registers on a broken assumption; refresh only
    # after full success. Already-written registers are reported, not rolled back.
    # Keep the most recent write attempts for the discovery dump's `writes`
    # section. Bounded ring buffer; never raises — diagnostics must not break
    # the write path.
    def _record_write(
        self, circuit: str, name: str, value: str, resolved_circuit: str | None, success: bool, error: str | None = None
    ) -> None:
        try:
            self._write_log.append(
                {
                    "timestamp": datetime.now().isoformat(),
                    "circuit": circuit,
                    "name": name,
                    "value": str(value),
                    "resolved_circuit": resolved_circuit,
                    "success": bool(success),
                    "error": error,
                }
            )
        except Exception:
            return
        if len(self._write_log) > WRITE_LOG_SIZE:
            del self._write_log[: len(self._write_log) - WRITE_LOG_SIZE]

    # Verify a write target remains present in the authoritative graph.
    # Entities can outlive a partial reconnect and must fail closed before any batch write.
    def _graph_has_register(self, circuit: str, name: str) -> bool:
        if self._graph is None:
            return False
        expected = f"{circuit}.{name}".casefold()
        return any(
            key.casefold() == expected for key in (*self._graph.raw_registers, *self._graph.placeholder_registers)
        )

    # Write only through an authoritative discovered register owner.
    # Service calls during setup must not target cached or assumed circuits.
    async def async_write_registers(
        self,
        writes: list[tuple[str, str, str]],
        strict_verify: bool = True,
        refresh: bool = True,
        require_discovered: bool = True,
        day_write: bool = False,
    ) -> bool:
        if (
            self._stopped
            or self._unload_requested
            or not self.ebus
            or not self.ebus.is_connected
            or not self.discovery_ready
        ):
            return False
        # Every write path ends here (calendar, time program services, `write_parameter`): a message of a read-only
        # weekly program (BASS3, CTLV3 silent mode) is refused before the first bus write.
        for circuit, name, value in writes:
            # A day write with a slot count drops the slots it does not send, so only `TimerProgramAccess.write_day`,
            # which checks for hidden slots and can restore the day, may send one (issue #235).
            if name.casefold().endswith(STATUS_WRITE_SUFFIX.casefold()) and not day_write:
                _LOGGER.warning("Write refused: %s.%s is only written as a whole day", circuit, name)
                self._record_write(circuit, name, value, None, False, "only written as a whole day")
                return False
            program = _TIMER_PROGRAM_MESSAGE.match(name)
            # On such a controller ebusd's own timer message is answered empty, which reads as an accepted write.
            if program and not day_write and self.timer_program_uses_day_writes(circuit, program.group(1)):
                _LOGGER.warning("Write refused: %s.%s has no effect on this controller", circuit, name)
                self._record_write(circuit, name, value, None, False, "message has no effect on this controller")
                return False
            if program and self.timer_program_read_only(circuit, program.group(1)):
                _LOGGER.warning("Write refused: %s.%s belongs to a read-only time program", circuit, name)
                self._record_write(circuit, name, value, self.resolve_register_circuit(circuit), False, "read-only")
                return False
            # One message replaces a whole day, so only `TimerProgramAccess.write_day` may send one (issue #317).
            if program and not day_write and self.timer_program_day_message(circuit, program.group(1)):
                _LOGGER.warning("Write refused: %s.%s is only written as a whole day", circuit, name)
                self._record_write(circuit, name, value, None, False, "only written as a whole day")
                return False
        # The limits of an installer setting are checked here, not in the number entity, because `write_parameter`
        # ends here too.
        checked: list[tuple[str, str, str]] = []
        for circuit, name, value in writes:
            if name.casefold() in WRITABLE_SETTING_NAMES:
                resolved_circuit = self.resolve_register_circuit(circuit)
                setting = writable_setting(self._graph, resolved_circuit, name)
                text = setting_write_text(setting, value) if setting is not None else None
                if text is None:
                    reason = "value not accepted" if setting is not None else "no tested write on this heat pump"
                    _LOGGER.warning("Write refused: %s.%s=%s: %s", circuit, name, value, reason)
                    self._record_write(circuit, name, value, resolved_circuit, False, reason)
                    return False
                value = text
            checked.append((circuit, name, value))
        writes = checked
        if require_discovered:
            for circuit, name, value in writes:
                resolved_circuit = self.resolve_register_circuit(circuit)
                mapped = any(
                    any(map_key.casefold() == f"{alias}.{name}".casefold() for map_key in REGISTER_MAP)
                    for alias in metadata_circuits(circuit)
                )
                if mapped and (resolved_circuit is None or not self._graph_has_register(resolved_circuit, name)):
                    self._record_write(circuit, name, value, resolved_circuit, False, "register not discovered")
                    return False
        for circuit, name, value in writes:
            resolved_circuit = self.resolve_register_circuit(circuit)
            if resolved_circuit is None:
                _LOGGER.warning("Write skipped: ambiguous discovered circuit for %s.%s", circuit, name)
                self._record_write(circuit, name, value, None, False, "ambiguous discovered circuit")
                return False
            result = await self.ebus.write_register(resolved_circuit, name, value, strict_verify=strict_verify)
            if not result.success:
                _LOGGER.warning("Write failed %s.%s=%s: %s", circuit, name, value, result.error_message)
                self._record_write(circuit, name, value, resolved_circuit, False, result.error_message)
                return False
            self._record_write(circuit, name, value, resolved_circuit, True)
            if self._stopped or self._unload_requested or not self.ebus or not self.ebus.is_connected:
                return False
        if refresh:
            await self.async_request_refresh()
        return True

    # Convenience wrapper for a single-register write through the central path.
    async def async_write_register(
        self,
        circuit: str,
        name: str,
        value: str,
        strict_verify: bool = True,
        refresh: bool = True,
        require_discovered: bool = True,
        day_write: bool = False,
    ) -> bool:
        return await self.async_write_registers(
            [(circuit, name, value)],
            strict_verify=strict_verify,
            refresh=refresh,
            require_discovered=require_discovered,
            day_write=day_write,
        )

    # Write the eloBLOCK B510 mode override and, with keep_alive, write it again every 50 seconds.
    async def async_set_mode_override(
        self,
        flow_temperature: float,
        storage_temperature: float,
        mode: int = 0,
        keep_alive: bool = True,
    ) -> bool:
        """Write eloBLOCK B510 override and optionally refresh it periodically."""
        if not self.ebus or not self.ebus.is_connected:
            return False
        payload = f"{mode};{flow_temperature:g};{storage_temperature:g};-;-;0;0;0;-;0;0;0"
        ok = await self.async_write_register(
            "bai", "SetModeOverride", payload, strict_verify=False, require_discovered=False
        )
        if not ok:
            return False
        self.async_clear_mode_override()
        self._set_mode_override_payload = payload if keep_alive else None
        if keep_alive:
            self._cancel_set_mode_override = async_track_time_interval(
                self.hass, self._async_keep_mode_override_alive, timedelta(seconds=50)
            )
        return True

    # Timer callback: write the stored mode override again while one is set and ebusd is connected.
    async def _async_keep_mode_override_alive(self, _now: datetime) -> None:
        if not self._set_mode_override_payload or not self.ebus or not self.ebus.is_connected:
            return
        await self.async_write_register("bai", "SetModeOverride", self._set_mode_override_payload, strict_verify=False)

    # Stop the keep-alive refresh and forget the stored mode override payload.
    def async_clear_mode_override(self) -> None:
        if self._cancel_set_mode_override:
            self._cancel_set_mode_override()
            self._cancel_set_mode_override = None
        self._set_mode_override_payload = None

    # Stop polling, scheduled work, and the active ebusd session.
    # A successfully unloaded config entry must not retain transport or callbacks.
    async def async_stop(self) -> None:
        self._stopped = True
        self._ebusd_connected = False
        self._started = False
        self._post_discovery_callbacks.clear()
        self.entity_adders.clear()
        self.async_clear_mode_override()
        if self._cancel_delayed_rediscovery:
            self._cancel_delayed_rediscovery()
            self._cancel_delayed_rediscovery = None
        if self._cancel_analysis:
            self._cancel_analysis()
            self._cancel_analysis = None
        current_task = asyncio.current_task()
        dump_tasks = tuple(task for task in self._active_dump_tasks if task is not current_task)
        for task in dump_tasks:
            if not task.done() and task.cancelling() == 0:
                task.cancel()
        if dump_tasks:
            await asyncio.gather(*dump_tasks, return_exceptions=True)
        setup_task = self._setup_task
        if setup_task is not None:
            if not setup_task.done():
                setup_task.cancel()
            try:
                await setup_task
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                _LOGGER.warning("ebusd setup task failed during stop: %s", exc)
            self._setup_task = None
        clients = [self._pending_ebus]
        if self.ebus is not self._pending_ebus:
            clients.append(self.ebus)
        for ebus in clients:
            if ebus is None:
                continue
            request_shutdown = getattr(ebus, "request_shutdown", None)
            if request_shutdown is not None:
                request_shutdown()
            await ebus.disconnect()
        self._pending_ebus = None
        self.ebus = None
        self.discovery = None

    # Block transport reconnects while Home Assistant unloads platforms.
    # Platform teardown may await while a failed poll is sleeping before reconnect.
    def request_unload(self) -> None:
        self._unload_requested = True
        self._started = False
        current_task = asyncio.current_task()
        for task in tuple(self._active_dump_tasks):
            if task is not current_task and not task.done() and task.cancelling() == 0:
                task.cancel()
        for ebus in (self.ebus, self._pending_ebus):
            if ebus is None:
                continue
            request_shutdown = getattr(ebus, "request_shutdown", None)
            if request_shutdown is not None:
                request_shutdown()

    # Restore transport reconnects when platform unload did not complete.
    # HA may retry an unload using the still-loaded coordinator.
    def cancel_unload_request(self) -> None:
        self._unload_requested = False
        self._started = False
        for ebus in (self.ebus, self._pending_ebus):
            if ebus is None:
                continue
            clear_shutdown = getattr(ebus, "clear_shutdown_request", None)
            if clear_shutdown is not None:
                clear_shutdown()
        if not self._stopped and self.ebus and self.ebus.is_connected:
            self._schedule_delayed_rediscovery()
            self._schedule_analysis()

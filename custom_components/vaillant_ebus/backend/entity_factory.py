"""Entity mapping — pure function from device graph to HA EntityDescriptions."""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from copy import copy
from typing import Any

from .hardware_profiles import controller_owner, profile_owner, unreliable_register_keys
from .mapping import (
    ELOBLOCK_GAS_REGISTERS,
    REGISTER_MAP,
    get_meta,
    is_field_key,
    label_unnamed_register,
    multi_field_fields,
    secondary_zone_setting_number,
    split_multi_field,
)
from .models import (
    DeviceGraph,
    DeviceNode,
    DeviceType,
    EbusdRegister,
    RegisterMeta,
    declared_unused_zones,
    is_no_data_value,
    is_no_error_answer,
    unused_zone_numbers,
    valid_zone_owners,
    zone_reports_room_temperature,
)
from .register_map_controller import CONTROLLER_REGISTER_OVERRIDES, PROFILE_REGISTER_OVERRIDES
from .runtime_definitions import calendar_slot_register_keys, strong_assumption_register_keys, withheld_register_keys
from .writable_settings import WRITABLE_SETTING_NAMES, setting_labels, writable_setting

_LOGGER = logging.getLogger(__name__)

_DHW_PREFIXES = ("dhw", "hwc", "cylinder", "maxcylinder", "solar")


class EntityDescription:
    """Store entity metadata linking register to HA platform."""

    # Store the circuit, register name, field and metadata that identify one entity.
    def __init__(
        self,
        circuit: str,
        name: str,
        field: str,
        meta: RegisterMeta,
        register: EbusdRegister,
        raw_value: str | None = None,
        enabled_by_default: bool = True,
        device_circuit: str | None = None,
        temporary: bool = False,
    ) -> None:
        self.circuit = circuit
        self.name = name
        self.field = field
        self.meta = meta
        self.register = register
        self.raw_value = raw_value or ""
        self.enabled_by_default = enabled_by_default
        self._device_circuit = device_circuit
        self.temporary = temporary

    # Globally unique entity id for the Home Assistant registry: circuit, name and, for multi-field registers, the
    # field.
    @property
    def unique_id(self) -> str:
        """Globally unique entity identifier for HA registry."""
        unique_id = description_unique_id(self.circuit, self.name, self.field)
        return f"ebusd-temporary_{unique_id.removeprefix('ebusd_')}" if self.temporary else unique_id

    # Dot-separated circuit.name.field key used to look up the entity's data.
    @property
    def key(self) -> str:
        """Dot-separated key for data lookup."""
        return f"{self.circuit}.{self.name}.{self.field}"

    # Circuit whose Home Assistant device the entity belongs to; a mapped device circuit wins over the register's own
    # circuit.
    @property
    def device_circuit(self) -> str:
        """Resolve logical device circuit for grouping in HA."""
        if self.meta.device_circuit:
            return self.meta.device_circuit
        return self._device_circuit or self.circuit

    # Home Assistant platform of the entity (sensor, binary_sensor, ...).
    @property
    def entity_type(self) -> str:
        """Return HA platform type (sensor, binary_sensor, etc.).

        `generate()` always classifies before construction, so this is set
        for every production entity.
        """
        return self.meta.entity_type


# Whether the string parses as a number.
def _is_numeric(value: str) -> bool:
    """Check if string can be parsed as a number."""
    try:
        float(value)
        return True
    except ValueError, TypeError:
        return False


# Register-name fragments that mark a numeric measurement (counter, energy, power) rather than a flag.
# A counter that currently reads 0 or 1 (for example YieldTotal at 0) must stay a sensor and not flip
# into a binary_sensor that disagrees with its own later values.
_NUMERIC_MEASURE_NAME_PATTERN = re.compile(
    r"(yield|energy|hours|starts|cycles|count|total|sum(?!mer)|power|consumption)", re.IGNORECASE
)


# Build the registry unique id of an entity description (circuit, name and, for multi-field registers, the field).
# Kept outside the class so the factory can look up a platform hint before the description exists.
def description_unique_id(circuit: str, name: str, field: str = "value") -> str:
    suffix = name.lower().replace(" ", "_")
    if field != "value":
        suffix += f"_{field}"
    return f"ebusd_{circuit}_{suffix}"


# The unique ids (casefolded) of every entity a register can produce: the register itself and each mapped field.
def register_unique_id_folds(register_key: str) -> set[str]:
    circuit, _, name = register_key.partition(".")
    fields = [field for field in multi_field_fields(register_key) or () if field != "value"]
    return {description_unique_id(circuit, name).casefold()} | {
        description_unique_id(circuit, name, field).casefold() for field in fields
    }


# The registers ebusd still lists without a value (`no data stored`, not an `ERR:` answer). ebusd defines the message;
# only its cache is empty, as after an ebusd restart (issue #305).
def listed_without_data(graph: DeviceGraph) -> set[str]:
    raw_folds = {key.casefold() for key in graph.raw_registers}
    error_folds = {key.casefold() for key in graph.error_registers}
    return {
        key.casefold()
        for key in graph.placeholder_registers
        if key.casefold() not in raw_folds and key.casefold() not in error_folds
    }


# True when a register ebusd lists without a value already has an entity row (`known` holds casefolded unique ids).
# Issue #305: after an ebusd restart, registers the integration never reads itself (`fallback_read=False`) lost their
# entities until someone read them, and the stale-entity repair offered the live rows for removal.
def keeps_known_entity(register_key: str, listed_folds: set[str], known: Mapping[str, str] | set[str]) -> bool:
    if register_key.casefold() not in listed_folds:
        return False
    return any(unique_id in known for unique_id in register_unique_id_folds(register_key))


# True when a raw value says something about the register's shape. None, empty, `-` and every no-data or error
# sentinel do not: the platform chosen from them is only a guess.
def value_has_shape(raw_value: str | None) -> bool:
    if raw_value is None or raw_value == "" or raw_value == "-":
        return False
    return not is_no_data_value(raw_value)


# Report whether a platform hint fits the register shape, so a hint can never create a control the register does not
# support (write safety) or bring back a binary_sensor that issue #216 turned into a sensor.
def _hint_fits_register(platform: str, register: EbusdRegister, meta: RegisterMeta) -> bool:
    if platform == "binary_sensor":
        return not (
            register.writable or meta.unit or meta.device_class or _NUMERIC_MEASURE_NAME_PATTERN.search(register.name)
        )
    if platform == "switch":
        return register.writable
    if platform == "number":
        return register.writable and meta.min_value is not None and meta.max_value is not None
    return False


# Pick the Home Assistant platform for a register: an explicit entity type wins, otherwise the platform follows the
# shape of the value and whether the register is writable. A value without shape keeps the platform the register had
# before (`known_platform`, issue #152): otherwise every `no data stored` turned a binary_sensor into a sensor, Home
# Assistant kept both registry rows and the stale-entity repair listed the one that was left behind.
def _classify_register(
    register: EbusdRegister,
    field: str,
    raw_value: str | None,
    meta: RegisterMeta,
    known_platform: str | None = None,
) -> str:
    """Auto-detect HA platform type for a register+value."""
    if meta.entity_type:
        return meta.entity_type

    if raw_value is None or not value_has_shape(raw_value):
        if known_platform and _hint_fits_register(known_platform, register, meta):
            return known_platform
        return "sensor"

    low = raw_value.strip().lower()
    if low in ("on", "off", "true", "false"):
        return "binary_sensor" if not register.writable else "switch"
    if low in ("0", "1", "yes", "no"):
        if meta.unit or meta.device_class:
            return "sensor"
        if not register.writable and _NUMERIC_MEASURE_NAME_PATTERN.search(register.name):
            return "sensor"
        if register.writable:
            return "switch"
        # Why: a read-only number that happens to be 0 or 1 at load (FanSpeed with the burner off, a block time that
        # ran out) must not become a binary_sensor, or its type changes with every reload (issue #216).
        if low in ("0", "1"):
            return "sensor"
        return "binary_sensor"
    if register.writable and _is_numeric(raw_value):
        meta_min = meta.min_value
        meta_max = meta.max_value
        if meta_min is not None and meta_max is not None:
            return "number"

    return "sensor"


# Merge user-facing overrides without changing the register's polling policy.
# YAML entity overrides can adjust presentation, but cannot make unsafe fallback reads safe.
def _merge_overrides(meta: RegisterMeta, override: dict[str, Any]) -> RegisterMeta:
    """Merge YAML overrides into a RegisterMeta, returning new instance."""
    if not override:
        return copy(meta)
    merged = RegisterMeta(
        friendly_name=override.get("friendly_name", meta.friendly_name),
        icon=override.get("icon", meta.icon),
        unit=override.get("unit", meta.unit),
        device_class=override.get("device_class", meta.device_class),
        state_class=override.get("state_class", meta.state_class),
        entity_category=override.get("entity_category", meta.entity_category),
        writable=override.get("writable", meta.writable),
        min_value=override.get("min", meta.min_value),
        max_value=override.get("max", meta.max_value),
        step=override.get("step", meta.step),
        options=override.get("options", meta.options),
        enabled=override.get("enabled", meta.enabled),
        entity_type=override.get("entity_type", meta.entity_type),
        device_circuit=override.get("device_circuit", meta.device_circuit),
        divisor=override.get("divisor", meta.divisor),
        fallback_read=meta.fallback_read,
        # Value labels are part of decoding (an error code's -1 = none), not presentation; an override keeps them.
        value_labels=meta.value_labels,
    )
    return merged


# Decide whether an entity starts enabled: never when the map disables it or the value is a no-data sentinel, otherwise
# when the register or its node has live data.
def _determine_enabled_by_default(
    register_key: str,
    raw_value: str | None,
    node_has_data: bool,
    meta: RegisterMeta,
) -> bool:
    """Determine if entity should be enabled by default in HA."""
    if not meta.enabled:
        return False
    known_in_map = register_key in REGISTER_MAP
    mapped_variant = not known_in_map and bool(meta.friendly_name)
    if raw_value is not None and not is_no_error_answer(register_key.rpartition(".")[2], raw_value):
        rv = raw_value.strip().lower()
        if is_no_data_value(rv) or "no data" in rv:
            return False
    if raw_value is None and not known_in_map and not mapped_variant:
        return False
    if not known_in_map and not mapped_variant and is_no_error_answer(register_key.rpartition(".")[2], raw_value):
        return False
    if known_in_map:
        return raw_value is not None
    if node_has_data:
        return True
    if raw_value is not None:
        return True
    return False


# Report whether the controller itself declares heating circuit N unused.
# ebusd keeps static defaults (heat curve, min flow) for unused circuits, so they look live (issue #152);
# only the controller's own `HcNCircuitType = inactive` is evidence, and an unreadable type must never hide a circuit.
def _heating_circuit_inactive(graph: DeviceGraph, circuit: str, number: str) -> bool:
    expected = f"{circuit}.Hc{number}CircuitType".casefold()
    value = next((raw for key, raw in graph.raw_registers.items() if key.casefold() == expected), None)
    return value is not None and value.strip().casefold() == "inactive"


# The ebusd circuit of the solar controller configuration (ec.sol.sc.csv).
SOLAR_CIRCUIT = "sc"


_ZONE_DATE_REGISTER = re.compile(r"^(z\d+)holiday(?:start|end)period$")
_DHW_DATE_REGISTER = re.compile(r"^hwcholiday(?:start|end)period$")
_MANUAL_COOLING_DATES = ("manualcoolingstartdate", "manualcoolingenddate")


# Report whether the date platform already serves this register of the heating controller as a date control.
# Holiday periods and the manual-cooling window are also created as sensors that repeat the same text, so the owner's
# HA listed every date twice. The date platform reads them from the heating controller only; a zone holiday needs a
# valid zone with one owner, and the manual-cooling controls need both dates. Anything else keeps its sensor, because
# dropping it would leave the value without any entity.
def _served_by_date_platform(
    graph: DeviceGraph,
    controller: DeviceNode | None,
    valid_zones: Mapping[str, str],
    circuit: str,
    name_lower: str,
) -> bool:
    if controller is None or controller.circuit.casefold() != circuit.casefold():
        return False
    if _DHW_DATE_REGISTER.fullmatch(name_lower):
        return True
    zone_match = _ZONE_DATE_REGISTER.fullmatch(name_lower)
    if zone_match is not None:
        return zone_match.group(1) in valid_zones
    if name_lower not in _MANUAL_COOLING_DATES:
        return False
    listed = {key.casefold() for key in (*graph.raw_registers, *graph.placeholder_registers)}
    return all(f"{circuit}.{pair}".casefold() in listed for pair in _MANUAL_COOLING_DATES)


# List the solar-controller circuits that only mirror the heating controller.
# In all 14 captures with a scan of address `ec` the "solar controller" has the same SW and HW as the heating
# controller and every `sc` row reads `no data stored`; the controller answers at the solar address. A real solar module
# has its own identity and answers its registers, so either difference keeps the circuit.
def ghost_solar_circuits(graph: DeviceGraph) -> frozenset[str]:
    all_keys = (*graph.raw_registers, *graph.placeholder_registers)
    solar_keys = [key for key in all_keys if _circuit_of(key) == SOLAR_CIRCUIT]
    if not solar_keys:
        return frozenset()
    if any(key in graph.raw_registers and not is_no_data_value(graph.raw_registers[key]) for key in solar_keys):
        return frozenset()
    controller = graph.heating_controller_result().node
    scans = [identity for identity in graph.scan_identities if identity.scan_type.upper().startswith("SOL")]
    if controller is None or not controller.scan_sw or not scans:
        return frozenset()
    mirrored = all(
        identity.complete and (identity.scan_sw, identity.scan_hw) == (controller.scan_sw, controller.scan_hw)
        for identity in scans
    )
    return frozenset({SOLAR_CIRCUIT}) if mirrored else frozenset()


# Return the zone or heating-circuit number of a zone node circuit such as `z2` or `hc3`, or None.
# Zone devices are matched to the declared-unused numbers by this number.
def _zone_node_number(circuit: str) -> int | None:
    digits = re.sub(r"^\D+", "", circuit)
    return int(digits) if digits.isdigit() else None


# Return the lower-cased circuit part of a `circuit.name` register key.
# Circuit names are compared case-insensitively everywhere in the graph.
def _circuit_of(register_key: str) -> str:
    return register_key.partition(".")[0].casefold()


# Give a placeholder zone's setting the empty metadata it had before zone templating.
# The zone keeps showing its raw value as a plain sensor, exactly as in 1.11.1, without a write control.
def _placeholder_zone_meta() -> RegisterMeta:
    return RegisterMeta()


# Whether the BAI part number identifies the confirmed eloBLOCK VE 28 hardware.
def _is_eloblock(graph: DeviceGraph) -> bool:
    """Identify the confirmed eloBLOCK VE 28 BAI hardware."""
    for key, raw in graph.raw_registers.items():
        if not key.lower().endswith(".partnumberbox"):
            continue
        normalized = "".join(character for character in (raw or "").lower() if character.isalnum())
        if normalized == "0020260270":
            return True
    return False


# Find the Home Assistant device group of an entity from the graph; None for a no-data orphan circuit, which gets no
# entity.
def _resolve_device_circuit(
    register_key: str,
    node: DeviceNode,
    graph: DeviceGraph,
) -> str | None:
    """Determine which HA device group this entity belongs to from the device graph.

    Returns None when the entity should be suppressed (no-data orphan circuit).
    """
    parent = node.parent
    if node.device_type == DeviceType.BUS:
        return parent or node.circuit
    if node.has_data:
        return node.circuit
    if parent:
        return parent
    if "." in register_key and register_key in graph.raw_registers:
        raw = graph.raw_registers[register_key]
        if raw is not None and not is_no_data_value(raw):
            return register_key.split(".", 1)[0]
    return None


# Return a zone or heating-circuit number from a register name.
def _extract_prefixed_number(name: str, prefix: str) -> str:
    suffix = name[len(prefix) :]
    digits = ""
    for character in suffix:
        if not character.isdigit():
            break
        digits += character
    return digits


_HC_CIRCUIT_TYPE = re.compile(r"^hc\d+circuittype$")


# Place controller-owned sub-device registers on their logical devices.
def _redistribute_device_assignments(
    entities: list[EntityDescription],
    graph: DeviceGraph,
    yaml_overrides: dict[str, dict[str, Any]],
) -> list[EntityDescription]:
    # A zone the controller declares unused keeps no zone device, so its circuit type lands on the controller device.
    unused_numbers = unused_zone_numbers(graph)
    active_zones = {
        node.circuit
        for node in graph.nodes.values()
        if node.device_type == DeviceType.ZONE
        and node.has_data
        and _zone_node_number(node.circuit) not in unused_numbers
    }
    redistributed: list[EntityDescription] = []

    for entity in entities:
        override = yaml_overrides.get(f"{entity.circuit}.{entity.name}", {})
        if override.get("device_circuit"):
            redistributed.append(entity)
            continue

        name_lower = entity.name.lower()
        zone_number = _extract_prefixed_number(name_lower, "z") if name_lower.startswith("z") else ""
        heating_circuit_number = _extract_prefixed_number(name_lower, "hc") if name_lower.startswith("hc") else ""
        target_zone = f"z{zone_number or heating_circuit_number}"

        if _HC_CIRCUIT_TYPE.fullmatch(name_lower):
            # The circuit type is a property of the controller, not of one zone, so HC1, HC2 and HC3 are listed
            # together on the controller device instead of HC1 under Zone 1 and the inactive ones elsewhere.
            entity._device_circuit = entity.circuit
        elif zone_number or heating_circuit_number:
            if target_zone in active_zones:
                entity._device_circuit = target_zone
            elif target_zone != "z1":
                entity._device_circuit = entity.circuit
        elif name_lower.startswith(_DHW_PREFIXES) and "dhw" in graph.nodes:
            entity._device_circuit = "dhw"
        elif name_lower == "hydraulicscheme" and entity.circuit.lower() == "sc":
            controller = graph.heating_controller()
            if controller:
                entity._device_circuit = controller.circuit

        redistributed.append(entity)

    return redistributed


# Record the platform of every entity whose platform rests on evidence, keyed by casefolded unique id: a value with a
# shape, or the platform its REGISTER_MAP entry names (a zone control the placeholder rule did not demote). The
# coordinator keeps this between generations so a later `no data stored` keeps that platform (issue #152).
def determined_platforms(entities: list[EntityDescription]) -> dict[str, str]:
    return {
        entity.unique_id.casefold(): entity.entity_type
        for entity in entities
        if entity.entity_type
        and (
            value_has_shape(entity.raw_value)
            or entity.entity_type == get_meta(entity.circuit, entity.name, entity.field).entity_type
        )
    }


class EntityFactoryService:
    """Pure mapper: device graph + REGISTER_MAP → EntityDescription list."""

    # Map each discovered register using its owning hardware metadata.
    # Writable controls must not leak across controller variants.
    def generate(
        self,
        graph: DeviceGraph,
        yaml_overrides: dict[str, dict[str, Any]] | None = None,
        known_platforms: Mapping[str, str] | None = None,
        temporary_keys: frozenset[str] = frozenset(),
    ) -> list[EntityDescription]:
        """Generate HA entity descriptions from a device graph.

        ``known_platforms`` maps casefolded unique ids to the platform the entity had before; it is consulted only for
        values without shape (issue #152).
        """
        overrides = yaml_overrides or {}
        hints = known_platforms or {}
        eloblock = _is_eloblock(graph)
        seen: set[str] = set()
        entities: list[EntityDescription] = []
        controller = graph.heating_controller_result().node
        unused_zones = declared_unused_zones(graph)
        ghost_solar = ghost_solar_circuits(graph)
        valid_zones = valid_zone_owners(graph)
        unreliable_keys = unreliable_register_keys(graph)
        strong_keys = strong_assumption_register_keys(graph)
        calendar_keys = calendar_slot_register_keys(graph)
        withheld_keys = withheld_register_keys(graph)
        listed_folds = listed_without_data(graph)
        profile_metadata = {
            (owner.casefold(), name.casefold()): meta
            for profile, registers in PROFILE_REGISTER_OVERRIDES
            if (owner := profile_owner(graph, profile)) is not None
            for name, meta in registers.items()
        } | {
            (owner.casefold(), name.casefold()): meta
            for profile, registers in CONTROLLER_REGISTER_OVERRIDES
            if (owner := controller_owner(graph, profile)) is not None
            for name, meta in registers.items()
        }

        reg_to_node: dict[str, DeviceNode] = {}
        for node in graph.nodes.values():
            for rk in node.registers:
                reg_to_node.setdefault(rk, node)

        for node in graph.nodes.values():
            for rk in node.registers:
                if reg_to_node.get(rk) is not node:
                    continue
                if rk.lower() in seen:
                    continue
                if "." not in rk:
                    continue
                seen.add(rk.lower())

                circuit, name = rk.split(".", 1)
                name_lower = name.casefold()
                raw = graph.raw_registers.get(rk)
                # Keys containing a second dot are parsed fields of a parent
                # register, not standalone ebusd registers.
                if is_field_key(rk):
                    continue
                temporary = rk.casefold() in temporary_keys
                # Issue #280: the profile metadata belongs to the owner's register, whether ebusd defines it (native) or
                # the integration reads it once (temporary); native rows fell back to raw names without it.
                specific_meta = profile_metadata.get((circuit.casefold(), name_lower))
                base_meta = copy(specific_meta or get_meta(circuit, name))
                zone_setting_number = secondary_zone_setting_number(name)
                # Why: a zone whose setting already had its control platform keeps it while the room temperature
                # reads no data for a moment. Deciding again from that one value turned the zone 2 controls into
                # sensors and back, and the stale-entity repair listed the abandoned rows (issue #152).
                if (
                    zone_setting_number is not None
                    and base_meta.writable
                    and not zone_reports_room_temperature(graph, circuit, zone_setting_number)
                    and hints.get(description_unique_id(circuit, name).casefold()) != base_meta.entity_type
                ):
                    base_meta = _placeholder_zone_meta()
                if (
                    name_lower == "hc1roomtempswitchon"
                    and controller is not None
                    and controller.circuit.casefold() == circuit.casefold()
                    and controller.scan_type.upper() == "CTLV3"
                    and controller.scan_sw.upper() == "0808"
                    and controller.scan_hw.upper() == "8004"
                ):
                    base_meta.friendly_name = "Room Temperature Influence (HC1)"
                    base_meta.icon = "mdi:thermostat"
                    base_meta.unit = ""
                    base_meta.writable = True
                    base_meta.options = ["off", "modulating", "thermostat"]
                    base_meta.entity_type = "select"
                    base_meta.entity_category = "config"

                if name_lower in WRITABLE_SETTING_NAMES:
                    # Without a scan row (the cache seed) it is unknown whether this is the control or the sensor.
                    # Creating the sensor first would leave it behind next to the control of live discovery.
                    if not graph.scan_identities:
                        continue
                    setting = writable_setting(graph, circuit, name)
                    if setting is not None:
                        base_meta.writable = True
                        base_meta.entity_type = "select"
                        base_meta.entity_category = "config"
                        base_meta.friendly_name = setting.label
                        base_meta.icon = setting.icon
                        base_meta.unit = ""
                        base_meta.value_labels = setting_labels(setting)
                        base_meta.options = list(base_meta.value_labels)

                # The threshold is an ebusd enum (`off`, `modulating`, `thermostat`), never a temperature (issue #152);
                # a unit on a text value makes the sensor report unknown, and the first reading may still be empty.
                if re.fullmatch(r"hc\d+roomtempswitchon", name_lower):
                    base_meta.unit = ""
                    base_meta.device_class = ""

                # Date-like empty sentinel is not a supported entity value;
                # unlike normal no-data placeholders it cannot become useful
                # through later polling and should not create a device.
                if raw and raw.strip() == "-.-.-":
                    continue

                # Do not expose opaque multi-field ebusd values as a raw sensor.
                # Registers with an explicit MULTI_FIELD_FIELDS mapping still
                # generate their parsed field entities below.
                if (
                    raw
                    and ";" in raw
                    and not multi_field_fields(rk)
                    and not base_meta.friendly_name
                    # "No error" of an unmapped module keeps the (disabled) entity it had as a register without data.
                    and not is_no_error_answer(name, raw)
                ):
                    continue

                override = overrides.get(rk) or {}
                # Skip registers of devices and zones that the bus proves unused; `enabled: true` overrides win.
                # A mirrored solar controller and zones the controller declares inactive only add dead entities.
                if override.get("enabled") is not True:
                    if circuit.casefold() in ghost_solar:
                        continue
                    # The owner's firmware reports this register with another layout (issue #233, HMU00 SW0308).
                    # It needs the scan identity, so a cache-seeded graph without scan rows keeps the entity until
                    # the first live discovery removes it.
                    if rk.casefold() in unreliable_keys:
                        continue
                    # Slot messages the integration defines for a calendar (issues #235, #256) are no sensors: 88 BASS3
                    # and 14 silent mode slots would be entities without meaning. ebusd's own slot messages keep theirs.
                    if rk.casefold() in calendar_keys:
                        continue
                    # The date platform owns the date registers of the heating controller; a text sensor repeats them.
                    if _served_by_date_platform(graph, controller, valid_zones, circuit, name_lower):
                        continue
                    unused_match = re.match(r"^(?:Z|Hc)(\d+)", name, re.IGNORECASE)
                    if (
                        unused_match
                        and not name_lower.endswith("circuittype")
                        and (circuit.casefold(), int(unused_match.group(1))) in unused_zones
                    ):
                        continue
                keep_ctlv2_sensor = (
                    name_lower == "hc1roomtempswitchon"
                    and controller is not None
                    and controller.circuit.casefold() == circuit.casefold()
                )
                if name_lower == "hc1roomtempswitchon" and not keep_ctlv2_sensor:
                    continue
                live_zone_register = bool(
                    re.match(
                        r"^(?:Z\d+(?:RoomTemp|ActualRoomTempDesired)|Hc\d+(?:FlowTemp|ActualFlowTempDesired|PumpStatus))$",
                        name,
                        re.IGNORECASE,
                    )
                )
                if (
                    node.device_type == DeviceType.ZONE
                    and not node.has_data
                    and override.get("enabled") is not True
                    and not keep_ctlv2_sensor
                    and not (raw is not None and live_zone_register)
                ):
                    continue
                zone_match = re.match(r"^(?:Z|Hc)(\d+)", name, re.IGNORECASE)
                if (
                    zone_match
                    and override.get("enabled") is not True
                    and (zone_node := graph.nodes.get(f"z{zone_match.group(1)}")) is not None
                    and not zone_node.has_data
                    # Why: only this controller's own zone rows speak for its heating circuit. A boiler that once
                    # got our z1RoomHumidity definition leaves an empty zone 1 that hid every Hc1 setting (#317).
                    and any(key.casefold().startswith(f"{circuit}.".casefold()) for key in zone_node.registers)
                    and name_lower != "hc1roomtempswitchon"
                ):
                    continue
                inactive_match = re.match(r"^Hc(\d+)", name, re.IGNORECASE)
                if (
                    inactive_match
                    and override.get("enabled") is not True
                    and not name_lower.endswith("circuittype")
                    and _heating_circuit_inactive(graph, circuit, inactive_match.group(1))
                ):
                    continue
                if (
                    node.device_type == DeviceType.ZONE
                    and not node.has_data
                    and node.circuit.startswith("hc")
                    and node.circuit[2:].isdigit()
                    and f"z{node.circuit[2:]}" in graph.nodes
                ):
                    continue
                meta = _merge_overrides(base_meta, override)
                # A metadata-only register is exposed only after ebusd returns a live value, unless its entity already
                # exists and ebusd still lists the message without a value (issue #305: an ebusd restart).
                if raw is None and not meta.fallback_read and not keeps_known_entity(rk, listed_folds, hints):
                    continue
                if raw is None and rk.casefold() in withheld_keys:
                    continue
                # A message ebusd can only write never has a value, so an unmapped one is no sensor (issue #318).
                if (
                    raw is None
                    and rk.casefold() in graph.write_only_registers
                    and not base_meta.friendly_name
                    and override.get("enabled") is not True
                ):
                    continue

                dc = _resolve_device_circuit(rk, node, graph)
                if dc is None:
                    continue
                if override.get("device_circuit"):
                    dc = override["device_circuit"]

                entity_enabled = override.get(
                    "enabled",
                    _determine_enabled_by_default(rk, raw, node.has_data, meta),
                )
                # A strong assumption on this firmware starts disabled; an explicit YAML `enabled` still decides.
                if "enabled" not in override and (temporary or rk.casefold() in strong_keys):
                    entity_enabled = False
                if (
                    name_lower == "hc1roomtempswitchon"
                    and override.get("entity_type", base_meta.entity_type) != "select"
                    and controller is not None
                    and controller.circuit.casefold() == circuit.casefold()
                    and controller.scan_type.upper() == "CTLV2"
                ):
                    entity_enabled = True
                if eloblock and circuit.lower() == "bai" and name in ELOBLOCK_GAS_REGISTERS:
                    entity_enabled = False
                # The composite "a;b;c" text of a multi-field register repeats what the per-field entities expose and
                # changes on almost every poll, so it gets no entity of its own; a YAML `enabled: true` still adds it.
                # A mapping that lists `value` itself keeps the base entity: the field loop skips `value` because the
                # base entity represents it, so dropping the base would lose that measurement (issue #237).
                field_names = multi_field_fields(rk)
                composite = bool(field_names) and "value" not in (field_names or ())
                skip_composite = composite and override.get("enabled") is not True

                dummy_reg = EbusdRegister(
                    circuit=circuit,
                    name=name,
                    fields=["value"],
                    value={"value": raw},
                    has_data=node.has_data,
                    writable=meta.writable,
                )

                if not meta.entity_type:
                    hint = hints.get(description_unique_id(circuit, name).casefold())
                    meta.entity_type = _classify_register(dummy_reg, "value", raw, meta, hint)

                entity = EntityDescription(
                    circuit=circuit,
                    name=name,
                    field="value",
                    meta=label_unnamed_register(meta, name),
                    register=dummy_reg,
                    raw_value=raw,
                    enabled_by_default=entity_enabled,
                    device_circuit=dc,
                    temporary=temporary,
                )
                if not skip_composite:
                    entities.append(entity)

                if field_names:
                    field_values = split_multi_field(rk, raw)
                    for field_name in field_names:
                        if field_name == "value":
                            # Single-field mappings reuse the base entity.
                            continue
                        field_raw = field_values.get(field_name)
                        field_meta = get_meta(circuit, name, field_name)
                        field_override = overrides.get(f"{rk}.{field_name}") or {}
                        field_meta = _merge_overrides(field_meta, field_override)
                        field_enabled = _determine_enabled_by_default(
                            f"{rk}.{field_name}", field_raw, node.has_data, field_meta
                        )
                        field_reg = EbusdRegister(
                            circuit=circuit,
                            name=name,
                            fields=[field_name],
                            value={field_name: field_raw},
                            has_data=field_raw is not None,
                            writable=field_meta.writable,
                        )
                        if not field_meta.entity_type:
                            field_hint = hints.get(description_unique_id(circuit, name, field_name).casefold())
                            field_meta.entity_type = _classify_register(
                                field_reg, field_name, field_raw, field_meta, field_hint
                            )
                        entities.append(
                            EntityDescription(
                                circuit=circuit,
                                name=name,
                                field=field_name,
                                meta=field_meta,
                                register=field_reg,
                                raw_value=field_raw,
                                enabled_by_default=field_enabled,
                                device_circuit=dc,
                            )
                        )

        entities = _redistribute_device_assignments(entities, graph, overrides)
        _LOGGER.info("Generated %d entity descriptions from device graph", len(entities))
        return entities

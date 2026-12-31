"""Default mapping metadata for all ebusd registers."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime

from .hardware_profiles import (
    HMUX0_PRECISE_TEMPERATURE,
    HMUX0_STATUS_CODE,
    HMUX0_SW0303,
    HMUX0_SW0406,
    HMUX0_SW0407,
    HMUX0_SW0407_ACTIVE_SET,
    VWZ_STATION_76,
    VWZIO_B516_ENERGY,
    VWZIO_SW0500,
    HardwareProfile,
    has_current_unique_scan_identity,
    profile_owner,
    scan_matches,
)
from .models import DeviceGraph, RegisterMeta, ScanIdentity, is_controller_circuit, is_heat_pump_circuit
from .register_map_controller import CONTROLLER_REGISTERS
from .register_map_heat_pump import HEAT_PUMP_AND_BOILER_REGISTERS
from .register_map_other import E7C_ROOM_CONTROLLER_REGISTERS, SYSTEM_AND_OTHER_REGISTERS

HMUX0_SW0407_FALLBACK_BLOCKLIST: frozenset[str] = frozenset(
    {
        "Status00",
        "Status01",
        "Status07",
        "BuildingCircuitFlow",
        "CopCooling",
        "CopCoolingMonth",
        "CopHc",
        "CopHcMonth",
        "CopHwc",
        "CopHwcMonth",
        "CurrentCompressorUtil",
        "CurrentConsumedPower",
        "CurrentYieldPower",
        "FlowTemp",
        "FlowTemperature",
        "HoursCool",
        "LiveMonitorCurrentConsumedPower",
        "SourcePressure",
        "SourceTempInput",
        "SourceTempOutput",
        "TotalEnergyUsage",
        "YieldCoolDay",
        "YieldCooling",
        "YieldCoolingMonth",
        "YieldHc",
        "YieldHcDay",
        "YieldHcMonth",
        "YieldHwc",
        "YieldHwcDay",
        "YieldHwcMonth",
    }
)
HMUX0_SW0407_PASSIVE_REGISTER_NAMES: frozenset[str] = frozenset(
    {
        "RunDataStatuscode",
        "RunDataCompressorSpeed",
        "RunDataElPowerConsumption",
        "RunDataBuildingCPumpPower",
        "KmKreisVerflTemp",
        "UnterkuehlungSoll",
        "UnterkuehlungIst",
        "EEVAuslassTemp",
        "KmKreisKompEinlTemp",
        "KmKreisKompAuslTemp",
        "KmKreisHochdruck",
        "PowerConsumptionHmu",
        "CompressorHc",
        "CompressorHwc",
        "RunStatsCompressorHours",
        "RunStatsCompressorStarts",
        "RunStatsFan1Hours",
        "RunStatsFan1Starts",
        "RunStatsFan2Hours",
        "RunStatsFan2Starts",
        "RunStatsDeiceHours",
        "RunStatsDeiceStarts",
        "RunStatsCoolingHours",
        "RunStatsCoolingStarts",
        "RunDataEvaporationTemp",
        "RunDataCondensateTemp",
        "RunDataHeatOutput",
        "HMUStatusCode",
        "Currenterror",
    }
)
HMUX0_SW0407_FALLBACK_NAMES: frozenset[str] = frozenset(
    item.casefold() for item in HMUX0_SW0407_FALLBACK_BLOCKLIST | HMUX0_SW0407_PASSIVE_REGISTER_NAMES
)
HMUX0_SW0407_ENVYIELD_REGISTERS: frozenset[str] = frozenset(
    {
        "HcEnvYieldTotal",
        "HcEnvYieldDay",
        "HcEnvYieldMonth",
        "HwcEnvYieldTotal",
        "HwcEnvYieldDay",
        "HwcEnvYieldMonth",
    }
)
# SW0407 registers the integration defines and reads itself, although their name stays in the blocklist above.
# Discussion #213: `ebusctl hex 08b51a0405ff323c` answered 645 and 580 l/h while heating and 0 while idle; ebusd has no
# hmux0 configuration, so the map probe can only report `element not found`. The blocklist keeps guarding every
# uncertain HMUX0 scan; only the confirmed SW0407 owner gets this active read.
# Issue #259: the electrical power and heat output are defined as `r` on SW0407 only, so SW0502 reads neither.
HMUX0_SW0407_ACTIVE_READ_REGISTERS: frozenset[str] = frozenset(
    {"BuildingCircuitFlow", "RunDataElPowerConsumption", "RunDataHeatOutput"}
)
VWZIO_SW0500_FALLBACK_BLOCKLIST: frozenset[str] = frozenset(
    {"PowerConsumptionVwz", "RunStatsImmersionHeaterHwc", "HeaterYieldHwcTotal", "Status01", "StationTemperatures"}
)
VWZIO_SW0500_FALLBACK_NAMES: frozenset[str] = frozenset(item.casefold() for item in VWZIO_SW0500_FALLBACK_BLOCKLIST)


# Return the discovered circuit only for the exact HMUX0 firmware whose map probes are unavailable.
# The fallback blocklist must not leak to other heat-pump variants or guessed circuits.
def hmux0_sw0407_circuit(graph: DeviceGraph | None) -> str | None:
    return profile_owner(graph, HMUX0_SW0407)


# Return the SW0407-family owner that may also be asked actively. SW0405 only decodes what passes on the bus.
def hmux0_sw0407_active_circuit(graph: DeviceGraph | None) -> str | None:
    return profile_owner(graph, HMUX0_SW0407_ACTIVE_SET)


# Identify HMUX0 circuits whose latest scan evidence cannot authorize fallback polling.
# Retained firmware metadata must not bypass hardware-specific blocklists after incomplete or conflicting scans.
def hmux0_uncertain_scan_circuits(graph: DeviceGraph | None) -> frozenset[str]:
    if graph is None:
        return frozenset()
    return frozenset(
        node.circuit
        for node in graph.nodes.values()
        if node.device_type.name == "HEAT_PUMP"
        and (
            node.scan_type.casefold() == "hmux0"
            or any(
                row.scan_type.casefold() == "hmux0"
                and _normalize_scan_name(node.circuit) == _normalize_scan_name(row.scan_type)
                for row in graph.scan_identities
            )
        )
        and not has_current_unique_scan_identity(graph, node)
    )


# Normalize a scan identity or circuit name for generic ownership comparison.
# Incomplete scan rows still need to identify the circuit whose hardware fallback must fail closed.
def _normalize_scan_name(value: str) -> str:
    return "".join(character for character in value.casefold() if character.isalnum())


# Share HMUX0 fallback restrictions between coordinator polling and dump map probes.
# Both readers must block confirmed SW0407 and uncertain current scan identities identically.
def hmux0_fallback_blocked_circuits(graph: DeviceGraph | None) -> frozenset[str]:
    blocked = set(hmux0_uncertain_scan_circuits(graph))
    sw0407 = hmux0_sw0407_circuit(graph)
    if sw0407 is not None:
        blocked.add(sw0407)
    return frozenset(blocked)


# Identify HMUX0 scan evidence for one physical heat-pump owner, including aliases.
# ebusd may expose a scanned HMUX0 device through the logical `hmu` circuit.
def hmux0_owner_scan(graph: DeviceGraph | None) -> tuple[str, ScanIdentity] | None:
    if graph is None:
        return None
    owners = [node for node in graph.nodes.values() if node.device_type.name == "HEAT_PUMP"]
    scans = [row for row in graph.scan_identities if row.scan_type.casefold() == "hmux0"]
    identified = [
        node
        for node in owners
        if node.scan_type.casefold() == "hmux0" and has_current_unique_scan_identity(graph, node)
    ]
    if len(scans) == 1 and len(identified) == 1:
        return identified[0].circuit, scans[0]
    if not graph.scan_identities and len(owners) == 1 and owners[0].scan_type.casefold() == "hmux0":
        return None
    if len(owners) != 1 or len(scans) != 1:
        return None
    node = owners[0]
    scan = scans[0]
    if node.scan_type and node.scan_type.casefold() != "hmux0":
        return None
    return node.circuit, scan


# HMUX0 firmware revisions (with HW0504) whose B509 RunDataFlowTemp/RunDataReturnTemp are read actively.
# SW0303 was confirmed live (issue #171, 1/16 degC layout); SW0406 answers the same ids as a 4-byte float
# (issue #188), which the SW0406 runtime definition decodes as `EXP` and ebusd's own CSV does too. Reading the float
# with the 1/16 layout gave 27.3125, `-` or 0.00. Other HMUX0 revisions returned absurd decodes (issue #99), so they
# stay out until they have their own evidence.
HMUX0_PRECISE_TEMPERATURE_SW_VERSIONS: frozenset[str] = HMUX0_PRECISE_TEMPERATURE.sw


# Return the HMUX0 owner circuit only when its complete, current, unique scan matches the given firmware set.
# Retained node firmware fields cannot authorize a definition or an active read after a partial refresh.
def _hmux0_owner_for_profile(graph: DeviceGraph | None, profile: HardwareProfile) -> str | None:
    owner_scan = hmux0_owner_scan(graph)
    if graph is None or owner_scan is None:
        return None
    circuit, scan = owner_scan
    if not scan_matches(profile, scan):
        return None
    if (
        graph.scan_identities
        and graph.nodes[circuit].scan_type
        and not has_current_unique_scan_identity(graph, graph.nodes[circuit])
    ):
        return None
    return circuit


# Allow SW0303-only runtime definitions only for current unique evidence.
# ebusd's own CSV lacks the SW0303 RunData definitions, so only this revision needs a runtime `define`.
def hmux0_sw0303_owner(graph: DeviceGraph | None) -> str | None:
    return _hmux0_owner_for_profile(graph, HMUX0_SW0303)


# Return the HMUX0 owner whose firmware has evidence for the `B503 0003` status code, from a complete, unique scan.
def hmux0_status_code_owner(graph: DeviceGraph | None) -> str | None:
    return _hmux0_owner_for_profile(graph, HMUX0_STATUS_CODE)


# Allow SW0406/HW0504 runtime definitions only for a complete, unique, current HMUX0 scan.
# The #188 capture proves these layouts on SW0406/HW0504 only; ebusd supplies them itself when its hmux0 CSV loads.
def hmux0_sw0406_owner(graph: DeviceGraph | None) -> str | None:
    return _hmux0_owner_for_profile(graph, HMUX0_SW0406)


# Allow active RunDataFlowTemp/RunDataReturnTemp reads only for HMUX0 revisions with evidenced layout.
# SW0406 units already receive both registers from ebusd's CSV and need polling, not a `define` (issue #171).
def hmux0_precise_temperature_owner(graph: DeviceGraph | None) -> str | None:
    return _hmux0_owner_for_profile(graph, HMUX0_PRECISE_TEMPERATURE)


# Identify circuits that may be an HMUX0 owner when identity is incomplete.
# Only these candidates need the HMUX0-specific RunDataReturnTemp fallback restriction.
def hmux0_candidate_circuits(graph: DeviceGraph | None) -> frozenset[str]:
    if graph is None:
        return frozenset()
    if any(row.scan_type.casefold() == "hmux0" for row in graph.scan_identities):
        return frozenset(node.circuit for node in graph.nodes.values() if node.device_type.name == "HEAT_PUMP")
    if not graph.scan_identities:
        if any(node.scan_type.casefold() == "hmux0" for node in graph.nodes.values()):
            return frozenset(node.circuit for node in graph.nodes.values() if node.device_type.name == "HEAT_PUMP")
        return frozenset()
    return frozenset()


# Resolve the discovered circuit only for the VWZIO scan with passive telemetry evidence.
# SW0500/HW0504 supports captured B516/B511 frames, not HW5103's active Status01 probe.
def vwzio_sw0500_circuit(graph: DeviceGraph | None) -> str | None:
    return profile_owner(graph, VWZIO_SW0500)


# Keep existing station Status01 definitions; a B516-only scan needs a Status01 row before it can create a probe.
# Generic VWZ/VWZIO Status01 definitions embed address 0x76 and cannot follow a matching device elsewhere.
def vwz_station_scan_76_circuit(graph: DeviceGraph | None) -> str | None:
    if graph is None:
        return None
    circuit = profile_owner(graph, VWZ_STATION_76)
    if circuit is None:
        return None
    if profile_owner(graph, VWZIO_B516_ENERGY) is not None:
        status_key = f"{circuit}.status01".casefold()
        if not any(key.casefold() == status_key for key in (*graph.raw_registers, *graph.placeholder_registers)):
            return None
    return circuit


# BAI registers that are gas/combustion-specific and do not apply to the
# electric eloBLOCK. They remain discoverable, but are disabled by default
# when the confirmed eloBLOCK part number is present.
ELOBLOCK_GAS_REGISTERS: frozenset[str] = frozenset(
    {
        "Gasvalve",
        "Gasvalve3UC",
        "GasvalveASICFeedback",
        "GasvalveUC",
        "ExternGasvalve",
        "Fluegasvalve",
        "FluegasvalveOpen",
        "FanSpeed",
        "FanMaxSpeedOperation",
        "FanMinSpeedOperation",
        "TargetFanSpeed",
        "TargetFanSpeedOutput",
        "Flame",
        "FlameSensingASIC",
        "Ignitor",
        "IonisationVoltageLevel",
        "AverageIgnitiontime",
        "MaxIgnitiontime",
        "CounterStartattempts1",
        "CounterStartattempts2",
        "CounterStartAttempts3",
        "CounterStartAttempts4",
        "HcStarts",
        "HwcStarts",
    }
)

# Multi-field registers: register key -> field names in semicolon order of the
# raw ebusd value. Field names follow the ebusd CSV definitions.
# Source: ebusd vaillant CSV (08.hmu.csv) + community dumps.
MULTI_FIELD_FIELDS: dict[str, list[str]] = {
    # Issue #205: ebusd answers `valid;07:45:36;29.10.2026;8.184`, the standard dcfstate/time/date/outside-temp layout.
    "hmu.DateTime": ["dcfstate", "time", "date", "outsidetemp"],
    # Issue #306: the controller's passive request to the heat pump (`uw,hmu,SetMode,,08,b510,00` in ebusd's
    # `08.hmu.csv`), field names in ebusd's order. Exact `hmu` circuit only (`EXACT_CIRCUIT_MULTI_FIELDS`).
    # Issue #318: geoTHERM hot water controller at 25. The layouts are ebusd's own definitions in the reporter's
    # `find -d -f`; `IGN` parts do not appear in the value.
    "hwc.Mode": ["temp", "hwcmode", "hwcmode_1", "mctype", "hex", "daynight"],
    "hwc.Status": ["temp", "onoff", "temp_1", "temp_2"],
    "hmu.SetMode": [
        "hcmode",
        "flowtempdesired",
        "hwctempdesired",
        "hwcflowtempdesired",
        "disablehc",
        "disablehwctapping",
        "disablehwcload",
        "remotecontrolhcpump",
        "releasebackup",
        "releasecooling",
    ],
    "hmu.Status01": ["temp", "temp_1", "temp_2", "temp_3", "temp_4", "pumpstate"],
    # VWZIO/VWZ Hydraulikstation Status01 (upstream PR #598) reuses the HMU
    # layout on address 0x76; the fields are parsed the same way.
    "vwz.Status01": ["temp", "temp_1", "temp_2", "temp_3", "temp_4", "pumpstate"],
    "vwzio.Status01": ["temp", "temp_1", "temp_2", "temp_3", "temp_4", "pumpstate"],
    # VWZIO SW0500/HW0504 passive B512/030f0001 (issue #175 capture); the ignored bytes produce no value.
    "vwzio.StationTemperatures": ["storagetemp", "flowtemp"],
    "hmu.Status00": [
        "supplytemp",
        "waterpressure",
        "compressormodulation",
        "compressorstate",
        "heatingstate",
        "field6",
        "defrost",
        "compressorpower",
    ],
    "hmu.Status07": [
        "power",
        "dailyenvyield",
        "display_b0_heaterenabled",
        "display_b1",
        "display_b2_backupheater",
        "display_b3",
        "display_b4",
        "display_b5_noisereduction",
        "display_b6_dhwecomode",
        "display_b7",
        "heatermain_b0",
        "heatermain_b1_error",
        "heatermain_b2",
        "heatermain_b3_heating",
        "heatermain_b4_cooling",
        "heatermain_b5_pressureloss",
        "heatermain_b6",
        "heatermain_b7_warmwater",
        "displaypressure",
        "heaterbackup_b0",
        "heaterbackup_b1_error",
        "heaterbackup_b2",
        "heaterbackup_b3_heating",
        "heaterbackup_b4_cooling",
        "heaterbackup_b5_pressureloss",
        "heaterbackup_b6",
        "heaterbackup_b7_warmwater",
    ],
    "hmux0.Status01": ["temp", "temp_1", "temp_2", "temp_3", "temp_4", "pumpstate"],
    "bai.Status01": ["temp", "temp_1", "temp_2", "temp_3", "temp_4", "pumpstate"],
    "hmu.CompressorHc": ["runtime", "cycles"],
    "hmu.CompressorHwc": ["runtime", "cycles"],
    "hmu.RunStatsCompressorHc": ["runtime", "cycles"],
    "hmu.RunStatsCompressorHwc": ["runtime", "cycles"],
    "vwzio.RunStatsImmersionHeaterHc": ["runtime", "cycles"],
    "vwzio.RunStatsImmersionHeaterHwc": ["runtime", "cycles"],
    "hmu.RunDataElPowerConsumption": ["value"],
    # v32 gas boiler (ecoTEC plus via VR32, bai.308523.inc + hcmode.inc).
    # Status01/Status02 share the hmu Status01 layout (hcmode.inc B511).
    # Single-field sensor registers expose only the first field; the trailing
    # fields are tempmirror/status values (see _templates.tsp models).
    "v32.Status01": ["temp", "temp_1", "temp_2", "temp_3", "temp_4", "pumpstate"],
    "v32.Status02": ["hwcmode", "temp0", "temp1", "temp0_1", "temp1_1"],
    "v32.FlowTemp": ["value"],
    "v32.ReturnTemp": ["value"],
    "v32.StorageTemp": ["value"],
    "v32.WaterPressure": ["value"],
    "v32.HwcTemp": ["value"],
    "v32.OutdoorstempSensor": ["value"],
    # VR 70 / VR 71 sensor inputs (issue #246, discussion #232). Upstream 52.vr_70 `SensorData` is s1..s6 and
    # 26.vr_71 `SensorData1` is s1..s7 and `SensorData2` is s8..s12 plus `Sx`, all DATA2B/16 temperatures, each
    # followed by a status HEX blob. The HEX blob is not listed, so it gets no entity; an unconnected input is `-`.
    "vr_70.SensorData": ["s1", "s2", "s3", "s4", "s5", "s6"],
    "vr_71.SensorData1": ["s1", "s2", "s3", "s4", "s5", "s6", "s7"],
    "vr_71.SensorData2": ["s8", "s9", "s10", "s11", "s12", "sx"],
}


# Multi-field registers whose layout is only known on their exact circuit. `hmu.SetMode` is evidenced on the HMU00 with
# a VRC 700 (issue #306); an HMUX0 or a boiler with a message of the same name gets no fields from it.
EXACT_CIRCUIT_MULTI_FIELDS = frozenset({"hmu.setmode", "hwc.mode", "hwc.status"})


# Resolve multi-field metadata without depending on register-name casing.
# Lower-case Status registers must still expose their parsed fields.
def _multi_field_lookup(register_key: str) -> list[str] | None:
    fields = MULTI_FIELD_FIELDS.get(register_key)
    if fields is not None:
        return fields
    expected = register_key.casefold()
    fields = next((fields for key, fields in MULTI_FIELD_FIELDS.items() if key.casefold() == expected), None)
    if fields is not None:
        return fields
    if "." not in register_key:
        return None
    if f"hmu.{register_key.split('.', 1)[1]}".casefold() in EXACT_CIRCUIT_MULTI_FIELDS:
        return None
    circuit, name = register_key.split(".", 1)
    for alias in metadata_circuits(circuit)[1:]:
        alias_key = f"{alias}.{name}".casefold()
        fields = next(
            (value for key, value in MULTI_FIELD_FIELDS.items() if key.casefold() == alias_key),
            None,
        )
        if fields is not None:
            return fields
    return None


# Field names of a multi-field register such as Status01, or None for a single-value register.
def multi_field_fields(register_key: str) -> list[str] | None:
    """Return the field names for a multi-field register, or None."""
    return _multi_field_lookup(register_key)


# Identify parsed field keys so callers never poll them as ebusd registers.
def is_field_key(register_key: str) -> bool:
    return register_key.count(".") > 1


# Return the parent register key for a parsed field, preserving ordinary keys.
def parent_register_name(register_key: str) -> str:
    return register_key.rsplit(".", 1)[0] if is_field_key(register_key) else register_key


# These recoVAIR registers return temperature plus a real sensor-status field,
# not an ebusd transport suffix. The exact names avoid changing V32 boiler data.
RECOVAIR_TEMPERATURE_REGISTERS = frozenset(
    f"v32.{name}" for name in ("OutsideAirTemp", "SupplyAirTemp", "ExhaustAirTemp", "ExitAirTemp")
)
# The geoTHERM brine and flow sensors use the same `temp;sensor status` layout (`08.ehp.csv` `tempsensor`, issue #318).
EHP_TEMPERATURE_REGISTERS = frozenset({"ehp.FlowTemp", "ehp.SourceTempInput"})
SENSOR_STATUS_REGISTERS = RECOVAIR_TEMPERATURE_REGISTERS | EHP_TEMPERATURE_REGISTERS
MULTI_FIELD_FIELDS.update({key: ["value", "sensor"] for key in SENSOR_STATUS_REGISTERS})


# Split a raw multi-field value on ';' into named fields; the raw value stays available under 'value'.
def split_multi_field(register_key: str, raw: str | None) -> dict[str, str | None]:
    """Split a raw register value into named fields; keep the raw value under "value"."""
    fields = _multi_field_lookup(register_key)
    values: dict[str, str | None] = {"value": raw}
    if not fields or raw is None:
        return values
    parts = raw.split(";")
    # A value of another length is another layout: its fields are unknown, never shifted (issue #306).
    if register_key.casefold() in EXACT_CIRCUIT_MULTI_FIELDS and len(parts) != len(fields):
        values.update(dict.fromkeys(fields))
        return values
    values.update({field: parts[i] if i < len(parts) else None for i, field in enumerate(fields)})
    if register_key.casefold() in {key.casefold() for key in SENSOR_STATUS_REGISTERS}:
        if str(values.get("sensor") or "").strip().casefold() not in {"ok", "0"}:
            values["value"] = None
    return values


REGISTER_MAP: dict[str, RegisterMeta] = {
    **HEAT_PUMP_AND_BOILER_REGISTERS,
    **CONTROLLER_REGISTERS,
    **SYSTEM_AND_OTHER_REGISTERS,
    **E7C_ROOM_CONTROLLER_REGISTERS,
}


# Labels for discovered registers that have no map entry of their own, by lower-case register name on any circuit:
# `15.700` spells `ContinuosHeating` with a typo (issue #328), and some templates list `SFMode` without a zone, per
# heating circuit, or on a circuit such as `b7v` that is no controller alias (issue #329). They are not `REGISTER_MAP`
# entries on purpose: an entry would change what is read, probed in dumps, enabled or kept.
def _special_function_label(friendly_name: str) -> RegisterMeta:
    return RegisterMeta(friendly_name=friendly_name, icon="mdi:information-outline", entity_category="diagnostic")


REGISTER_LABELS: dict[str, RegisterMeta] = {
    "continuosheating": REGISTER_MAP["ctlv2.ContinuousHeating"],
    "sfmode": _special_function_label("Special Function"),
    "hwcsfmode": _special_function_label("DHW Special Function"),
    **{f"z{number}sfmode": _special_function_label("Zone Special Function") for number in (1, 2, 3)},
    **{f"hc{number}sfmode": _special_function_label(f"Special Function (HC{number})") for number in (1, 2, 3)},
}


# Give a register without a name the label of `REGISTER_LABELS`. Only the shown texts change; everything that decides
# whether the entity exists, is enabled or is read stays as the factory chose it.
def label_unnamed_register(meta: RegisterMeta, name: str) -> RegisterMeta:
    label = REGISTER_LABELS.get(name.casefold())
    if label is None or meta.friendly_name:
        return meta
    return replace(
        meta,
        friendly_name=label.friendly_name,
        icon=meta.icon or label.icon,
        entity_category=meta.entity_category or label.entity_category,
        value_labels=meta.value_labels or label.value_labels,
    )


# The Z1 settings that every further zone offers with the same metadata (issue #186).
# ebusd exposes `Z2*`/`Z3*` under the same names and layout as `Z1*`; hard-coding only Z1 left a live second zone
# with read-only raw sensors. DayTemp and RoomTemp keep their own explicit entries above.
SECONDARY_ZONE_SETTING_NAMES: tuple[str, ...] = (
    "OpMode",
    "OpModeCooling",
    "NightTemp",
    "QuickVetoTemp",
    "QuickVetoDuration",
    "HolidayTemp",
    "SFMode",
    "HolidayStartPeriod",
    "HolidayEndPeriod",
    "QuickVetoEndDate",
    "QuickVetoEndTime",
    "Name1",
    "Name2",
    "Shortname",
    "RoomZoneMapping",
    "ValveStatus",
    "BankHolidayStartPeriod",
    "BankHolidayEndPeriod",
)
SECONDARY_ZONE_NUMBERS: tuple[int, ...] = (2, 3)


# Copy a Z1 metadata entry for another zone, renaming the zone suffix of its label.
# The label carries "(Z1)" only where the first zone's entity name needs it; other labels stay generic.
def _zone_metadata_from_first_zone(meta: RegisterMeta, zone_number: int) -> RegisterMeta:
    zone_meta = replace(meta, options=list(meta.options) if meta.options else None)
    zone_meta.friendly_name = meta.friendly_name.replace("(Z1)", f"(Z{zone_number})")
    return zone_meta


# Add the Z2/Z3 settings next to the explicit entries, never replacing an existing entry.
# Entity existence still comes from discovery; this only supplies metadata for registers ebusd reports.
for _zone_number in SECONDARY_ZONE_NUMBERS:
    for _setting in SECONDARY_ZONE_SETTING_NAMES:
        _first_zone_meta = REGISTER_MAP.get(f"ctlv2.Z1{_setting}")
        if _first_zone_meta is not None:
            REGISTER_MAP.setdefault(
                f"ctlv2.Z{_zone_number}{_setting}", _zone_metadata_from_first_zone(_first_zone_meta, _zone_number)
            )
del _zone_number, _setting, _first_zone_meta


# Return the zone number when a register is one of the shared secondary-zone settings, else None.
# The entity factory restricts these writable settings to zones that report a live room temperature.
def secondary_zone_setting_number(name: str) -> int | None:
    lowered = name.casefold()
    for zone_number in SECONDARY_ZONE_NUMBERS:
        for setting in SECONDARY_ZONE_SETTING_NAMES:
            if lowered == f"z{zone_number}{setting}".casefold():
                return zone_number
    return None


# VWZIO/VWZ Hydraulikstation Status01 (upstream PR #598) reuses the HMU layout.
# Give it explicit metadata so the outside/storage fields are enabled here: the
# shared HMU entries disable those because a heat pump exposes them elsewhere.
for _vwz_circuit in ("vwz", "vwzio"):
    REGISTER_MAP.update(
        {
            f"{_vwz_circuit}.Status01": RegisterMeta(
                friendly_name="Status", icon="mdi:information", entity_category="diagnostic"
            ),
            f"{_vwz_circuit}.Status01.temp": RegisterMeta(
                friendly_name="Flow Temperature", device_class="temperature", unit="°C"
            ),
            f"{_vwz_circuit}.Status01.temp_1": RegisterMeta(
                friendly_name="Return Temperature", device_class="temperature", unit="°C"
            ),
            f"{_vwz_circuit}.Status01.temp_2": RegisterMeta(
                friendly_name="Outside Temperature", device_class="temperature", unit="°C"
            ),
            f"{_vwz_circuit}.Status01.temp_3": RegisterMeta(
                friendly_name="Hot Water Temperature", device_class="temperature", unit="°C"
            ),
            f"{_vwz_circuit}.Status01.temp_4": RegisterMeta(
                friendly_name="Storage Temperature", device_class="temperature", unit="°C"
            ),
            f"{_vwz_circuit}.Status01.pumpstate": RegisterMeta(
                friendly_name="Pump State", entity_type="binary_sensor", entity_category="diagnostic"
            ),
        }
    )
del _vwz_circuit


# VWZIO SW0500/HW0504 passive station temperatures (strong assumption from one captured state, issue #175): off by
# default, unavailable until the gateway or controller sends the telegram, and named as assumed.
REGISTER_MAP.update(
    {
        "vwzio.StationTemperatures": RegisterMeta(
            friendly_name="Station Temperatures", icon="mdi:information", entity_category="diagnostic", enabled=False
        ),
        "vwzio.StationTemperatures.storagetemp": RegisterMeta(
            friendly_name="Station Storage Temperature (assumed)",
            device_class="temperature",
            unit="°C",
            state_class="measurement",
            enabled=False,
        ),
        "vwzio.StationTemperatures.flowtemp": RegisterMeta(
            friendly_name="Flow Temperature After Backup Heater (assumed)",
            device_class="temperature",
            unit="°C",
            state_class="measurement",
            enabled=False,
        ),
    }
)


# Temperatures and pressures that are a setting, limit or chosen target, not a reading (issue #311). Every other
# read-only temperature or pressure sensor gets long-term statistics, including the flow targets the control loop
# calculates, which change over the day.
SETTING_SENSORS_WITHOUT_STATISTICS: frozenset[str] = frozenset(
    {
        "hmu.BrineFrostProtection",
        "hmu.SetMode.hwctempdesired",
        "hmu.SetMode.hwcflowtempdesired",
        "bai.StorageTempDesired",
        "ctlv2.HcBivalencePoint",
        "ctlv2.HcEmergencyTemp",
        *(f"ctlv2.Hc{number}HeatingFlowTemp{bound}" for number in (1, 2, 3) for bound in ("Max", "Min")),
        "ctlv2.Z1CoolingTempDesired",
        "v32.StorageTempDesired",
        "v32.FlowTempMax",
        "v32.ReturnTempMax",
        "v32.Maintenancedata_HwcTempMax",
        "e7c.HeatingTempSet",
        "e7c.HeatingOverrideTemp",
        "e7c.VacationTempSet",
        "e7c.HeatingTemp1",
        "e7c.HeatingTemp2",
        "e7c.RoomTempMaxAllowed",
        "e7c.RoomTempCorr",
        "e7c.RoomTempCorrFact",
    }
)


# Report whether an entry is a measured temperature or pressure that should keep long-term statistics.
def _is_live_measurement(key: str, meta: RegisterMeta) -> bool:
    return (
        meta.device_class in ("temperature", "pressure")
        and not meta.writable
        and meta.entity_type in ("", "sensor")
        and key not in SETTING_SENSORS_WITHOUT_STATISTICS
    )


for _key, _meta in list(REGISTER_MAP.items()):
    if _is_live_measurement(_key, _meta) and not _meta.state_class:
        REGISTER_MAP[_key] = replace(_meta, state_class="measurement")
del _key, _meta


# Encode the W/V/QQ date bytes of the b516 energy-statistics API (upstream
# john30/ebusd-configuration issue #490). W is a month nibble that restarts at
# 0 for the last five months of the year, V a day nibble, and QQ counts
# half-years since 2000 plus one from August onwards. Each month owns two W
# values: days 1-15 stay on the even value (V=day), days 16-31 flip to the
# odd value with V=day-16. Worked examples from the thread: Feb 23 2025 ->
# "5732", Aug 24 2026 -> "1835".
def b516_date_bytes(now: datetime) -> str:
    qq = (now.year - 2000) * 2
    if now.month >= 8:
        qq += 1
        w = (now.month - 8) * 2
    else:
        w = now.month * 2
    if now.day > 15:
        w += 1
        v = now.day - 16
    else:
        v = now.day
    return f"{(w << 4) | v:02x}{qq:02x}"


# Return metadata namespaces applicable to a discovered circuit.
# Physical controller numbers map to the shared controller metadata without becoming targets.
def metadata_circuits(circuit: str) -> tuple[str, ...]:
    if is_controller_circuit(circuit):
        return (circuit, "ctlv2", "hmu")
    if is_heat_pump_circuit(circuit):
        return (circuit, "hmu", "ctlv2")
    if circuit.casefold() in {"vwz", "vwzio"}:
        return (circuit, "vwz", "vwzio")
    if circuit.casefold() in {"bai", "v32"}:
        return (circuit, "hmu", "ctlv2")
    if circuit.isdigit():
        return (circuit, "ctlv2", "hmu")
    return (circuit,)


# Look up register metadata without depending on ebusd name casing.
# Lower-case discovery keys must retain their canonical metadata and entity type.
def _map_get(key: str) -> RegisterMeta | None:
    meta = REGISTER_MAP.get(key)
    if meta is not None:
        return meta
    key_lower = key.casefold()
    return next((value for map_key, value in REGISTER_MAP.items() if map_key.casefold() == key_lower), None)


# Look up RegisterMeta by circuit.name, return empty meta if unknown
def get_meta(circuit: str, name: str, field: str = "value") -> RegisterMeta:
    key = f"{circuit}.{name}"
    if field != "value":
        key += f".{field}"
    meta = _map_get(key)
    # Fallbacks for hardware variants that expose the same register under a
    # different circuit. The ctlv2 variant can appear as its own circuit (do not
    # self-alias), and heat-pump statistics (Stat* energy, etc.) map onto the hmu
    # keys across controller circuits.
    if meta is None:
        for alt_circuit in metadata_circuits(circuit)[1:]:
            if alt_circuit == circuit:
                continue
            alt = f"{alt_circuit}.{name}"
            if field != "value":
                alt += f".{field}"
            meta = _map_get(alt)
            if meta is not None:
                break
    return meta or RegisterMeta()

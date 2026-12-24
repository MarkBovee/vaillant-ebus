"""Data models for EBUS backend."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
from warnings import deprecated

# ebusd values that mean "no usable data" rather than a measured value.
# Exact-match set; prefix/substring forms are handled by is_no_data_value().
# "none" is deliberately excluded: RoomZoneMapping legitimately reports it.
EBUSD_NO_DATA_VALUES: frozenset[str] = frozenset({"", "-", "empty", "unknown", "unavailable", "-.-.-"})

# Sensor fault statuses from the Vaillant sensor enum (Values_sensor in the
# upstream ebusd configuration: ok=0, circuit=85, cutoff=170). Registers whose
# trailing sensor-status field reports a fault (e.g. "116.06;circuit",
# "-60.44;cutoff") carry no usable measurement: the sensor is not present.
SENSOR_FAULT_STATUSES: frozenset[str] = frozenset({"circuit", "cutoff"})


# Name suffix of a runtime-defined write whose answer is a status byte instead of ebusd's `done` (BASS3, issue #235).
STATUS_WRITE_SUFFIX = "B555"
# Register that lists the active error codes of a device, one slot per code (Vaillant `B503 0001`), casefolded.
ERROR_SLOT_REGISTER = "currenterror"
# Fault log of a Vaillant device (`errors.inc`: B503 `01`, master field `index`, ten entries). Exact case: the
# ZENERION `ErrorHistory` is another message without an index. Entry 0 is the newest (issue #291).
ERROR_HISTORY_REGISTER = "Errorhistory"
ERROR_HISTORY_NEWEST_INDEX = "0"
# Forms of an empty error slot: ebusd's `-`, and `-1` where the slot is decoded as a signed number (HMUX0, `ffff`).
EMPTY_ERROR_SLOTS: frozenset[str] = frozenset({"", "-", "-1"})


# Whether a value is the "no error" answer of an error register: every slot empty. This is an answer, not missing
# data, although the same dashes mean "no data" in any other register (issues #264, #267).
def is_no_error_answer(register_name: str, raw: str | None) -> bool:
    if raw is None or not raw.strip() or register_name.casefold() != ERROR_SLOT_REGISTER:
        return False
    return all(part.strip() in EMPTY_ERROR_SLOTS for part in raw.split(";"))


# Return whether an ebusd value carries no usable data: an exact sentinel,
# a "no data stored..." reply, an "(empty ...)" placeholder, an "(ERR...)" error,
# a bare "ERR: ..." reply from a direct read, or a sensor-fault status.
def is_no_data_value(raw: str | None) -> bool:
    if raw is None:
        return True
    low = raw.strip().lower()
    if low in EBUSD_NO_DATA_VALUES:
        return True
    if low.endswith((";circuit", ";cutoff")) or low in SENSOR_FAULT_STATUSES:
        return True
    if ";" in low and all(part.strip() in EBUSD_NO_DATA_VALUES for part in low.split(";")):
        return True
    return low.startswith("no data stored") or low.startswith("(empty ") or low.startswith("err:") or "(err" in low


# Identify ebusd error responses separately from ordinary no-data sentinels.
# Error rows remain diagnostic placeholders but must not authorize active polling.
def is_ebusd_error_value(raw: str | None) -> bool:
    if raw is None:
        return False
    low = raw.strip().casefold()
    return low.startswith(("err:", "(err:")) or "(err" in low


# ebusd errors that come from the bus at that moment, not from the message layout. A register cached with one of these
# answered before and may answer again; `invalid position` or `element not found` mean the layout does not fit.
_TRANSIENT_EBUSD_ERRORS = ("read timeout", "arbitration lost", "syn received", "wrong symbol", "no signal")


# An `invalid position` error whose answer is a single data byte (`/ 01xx`). The F34 boiler and BASS controller of
# issue #152 sometimes answer B509/B524 reads with `0101` and give the full value on the next read; ebusd then keeps the
# error until someone reads again. A real layout mismatch answers with its own length (or nothing) on every read.
_SHORT_ANSWER_INVALID_POSITION = re.compile(r"invalid position for [0-9a-f]+ / 01[0-9a-f]{2}\)?$")


# Whether an ebusd error value is a transient bus failure worth one more read later (issues #223, #152).
def is_transient_ebusd_error(raw: str | None) -> bool:
    if not is_ebusd_error_value(raw):
        return False
    low = (raw or "").strip().casefold()
    return any(marker in low for marker in _TRANSIENT_EBUSD_ERRORS) or bool(_SHORT_ANSWER_INVALID_POSITION.search(low))


# Lower-cased names of the HMUX0 B509 1/16 degC flow/return temperature registers.
# Both share one layout, so they must share the same plausibility guard and fallback restriction.
HMUX0_PRECISE_TEMPERATURE_REGISTERS: frozenset[str] = frozenset({"rundataflowtemp", "rundatareturntemp"})


# Plausibility check for an HMUX0 flow or return temperature decode: -50 to 100 degC is accepted, anything else is a
# wrong decode and stays unavailable.
def is_valid_hmux0_return_temperature(raw: str) -> bool:
    """Return whether an HMUX0 flow/return-temperature decode is physically plausible."""
    try:
        return -50 <= float(raw) <= 100
    except ValueError:
        return False


# Lower-cased names of the HMU B509 float temperatures that flexoTHERM units (HMU00 SW0308, VWF 117/4, flexoTHERM 133)
# answer with a shorter layout. ebusd then decodes a tiny number such as 9.8e-42 instead of a temperature (issue #217).
HMU_FLOAT_TEMPERATURE_REGISTERS: frozenset[str] = frozenset({"rundatareturntemp", "rundataairinlettemp"})

# Below this size a non-zero float decode is a wrong layout, never a temperature or reading.
_DENORMAL_DECODE_LIMIT = 1e-6


# Plausibility check for an HMU float temperature: a real reading lies between -50 and 100 degC and is not a vanishing
# non-zero float. 0.0 stays valid; 9.8e-42 does not.
def is_valid_hmu_float_temperature(raw: str) -> bool:
    """Return whether an HMU B509 float temperature decode is physically plausible."""
    try:
        value = float(raw)
    except ValueError:
        return False
    if value != 0 and abs(value) < _DENORMAL_DECODE_LIMIT:
        return False
    return -50 <= value <= 100


# Widest range reported for the heat pump installer settings (`B51A 05ff34xx/35xx`, lower-cased names): the limits in
# the replies of the owner's HMU00 SW0522, SW0902/SW0905 (upstream PR #660), #218 and #265. A value outside it is the
# answer of another register: the owner's D.230 read 129 on 2026-11-26.
HEAT_PUMP_SETTING_RANGES: dict[str, tuple[float, float]] = {
    "compressorstartheating": (-120, -30),
    "compressorstartcooling": (30, 120),
    "compressorhysteresisheat": (3, 15),
    "compressorhysteresiscool": (3, 15),
    # SW0308 reports 1100 mbar as its maximum (issue #272), so the upper limit is the device's own.
    "maxresidualhead": (200, 1100),
    "brinefrostprotection": (-14, 5),
}


# Plausibility check for an installer setting: a number inside the range the devices report.
def is_valid_heat_pump_setting(name_key: str, raw: str) -> bool:
    low, high = HEAT_PUMP_SETTING_RANGES[name_key]
    try:
        return low <= float(raw) <= high
    except ValueError:
        return False


# Whether a register value ebusd decoded is plausible, so a known wrong decode becomes unavailable instead of data.
# Only the specific registers with evidence of a bad decode are checked; every other value passes unchanged.
def is_plausible_decode(circuit: str, name: str, raw: str) -> bool:
    """Return False for a known wrong decode of the given circuit/register, True otherwise."""
    circuit_key = circuit.casefold()
    name_key = name.casefold()
    if circuit_key == "hmu" and name_key == "sourcetempinput":
        try:
            return float(raw) >= -100
        except ValueError:
            return False
    if circuit_key == "hmux0" and name_key in HMUX0_PRECISE_TEMPERATURE_REGISTERS:
        return is_valid_hmux0_return_temperature(raw)
    if circuit_key == "hmu" and name_key in HMU_FLOAT_TEMPERATURE_REGISTERS:
        return is_valid_hmu_float_temperature(raw)
    if is_heat_pump_circuit(circuit) and name_key in HEAT_PUMP_SETTING_RANGES:
        return is_valid_heat_pump_setting(name_key, raw)
    return True


COMPRESSOR_ACTIVE_STATUS_CODES = {104, 114, 134}
COMPRESSOR_STATUS_CODES = {
    34,
    100,
    101,
    102,
    103,
    107,
    111,
    112,
    113,
    117,
    125,
    132,
    133,
    135,
    137,
    141,
    142,
    151,
    152,
    202,
    240,
    252,
    255,
    256,
    260,
    275,
    277,
    280,
    281,
    282,
    283,
    284,
    285,
    286,
    287,
    288,
    289,
    302,
    303,
    304,
    305,
    306,
    308,
    312,
    314,
    351,
    516,
    575,
    581,
    590,
} | COMPRESSOR_ACTIVE_STATUS_CODES


@dataclass
class EbusdRegister:
    circuit: str
    name: str
    fields: list[str]
    value: dict[str, str | None] = field(default_factory=dict)
    has_data: bool = False
    writable: bool = False
    message_type: str = ""
    address: str = ""

    # Dot-separated circuit.name key that identifies the register.
    @property
    def key(self) -> str:
        return f"{self.circuit}.{self.name}"


# String statuses that explicitly indicate the compressor is NOT idle.
_COMPRESSOR_ACTIVE_STATUS_STRINGS: set[str] = {
    "hwc_compressor_active",
    "heat_compressor_active",
    "cooling_compressor_active",
    "cool_compressor_active",
    "defrost",
}

# String statuses that explicitly indicate the compressor IS idle.
_COMPRESSOR_IDLE_STATUS_STRINGS: set[str] = {
    "standby",
}

# Outdoor unit status code (community CSV row HMUStatusCode, R91g; upstream PR #707). The 10-byte answer is the status
# as UIN and eight more bytes. Every capture with both frames shows the same value as `B509 5402008813`.
HMUX0_STATUS_CODE_VALUES = (
    "34=frost_protect;100=standby;101=heat_compressor_shutdown;102=heat_compressor_blocked;103=heat_prerun;"
    "104=heat_compressor_active;107=heat_overrun;111=cool_compressor_shutdown;112=cool_compressor_blocked;"
    "113=cool_prerun;114=cool_compressor_active;117=cool_overrun;125=heat_immersion_heater_active;"
    "132=hwc_compressor_blocked;133=hwc_prerun;134=hwc_compressor_active;135=hwc_immersion_heater_active;"
    "137=hwc_overrun;141=heat_immersion_heater_shutdown;142=heat_immersion_heater_blocked;"
    "151=hwc_immersion_heater_shutdown;152=hwc_immersion_heater_blocked;202=air_purging_program_active;"
    "240=compressor_oil_heating_active;252=fan1_blocked;255=fan1_airinlet_too_high;256=fan1_airinlet_too_low;"
    "260=fan2_blocked;275=building_circuit_flow_too_low;277=building_circuit_pump_fault;"
    "280=frequency_converter_fault_compressor;281=frequency_converter_fault_mains_voltage;"
    "282=frequency_converter_fault_overheating;283=deicing_time_too_long;284=deicing_flow_temp_too_low;"
    "285=compressor_outlet_temp_too_high;286=hot_gas_temp_switch_open;287=fan1_wind;288=fan2_wind;"
    "289=current_limit_active;302=high_pressure_switch_open;303=compressor_outlet_temp_too_high_1;"
    "304=evaporation_temp_too_low;305=condensation_temp_too_low;306=evaporation_temp_too_high;"
    "308=condensation_temp_too_high;312=building_circuit_return_temp_too_low;"
    "314=building_circuit_return_temp_too_high;351=immersion_heater_flow_temp_too_high;516=deicing_active;"
    "575=frequency_converter_fault;581=connection_fault_frequency_converter;590=four_port_valve_position_fault"
)


# Readable form of an ebusd status code without its own label: the words of the code, with the heating, hot water or
# cooling prefix as a suffix in brackets (`heat_overrun` becomes "Overrun (Heating)", `deicing_active` "Deicing
# active"). Issue #259 - most codes showed raw. Display only: the data keeps the raw code the logic compares.
def humanize_status_code(code: str) -> str:
    words = code.split("_")
    modes = {"heat": "Heating", "hwc": "DHW", "cool": "Cooling", "cooling": "Cooling"}
    mode = modes.get(words[0]) if len(words) > 1 else None
    text = " ".join(words[1:] if mode else words)
    text = text[:1].upper() + text[1:]
    return f"{text} ({mode})" if mode else text


# Display labels for every status code name of the heat pump (`Values_hmucode`, the same list `HMUStatusCode`
# decodes): an explicit label where the integration has one, otherwise the readable form.
def status_code_display_labels() -> dict[str, str]:
    names = [item.split("=", 1)[1] for item in HMUX0_STATUS_CODE_VALUES.split(";") if "=" in item]
    return {name: COMPRESSOR_STATUS_LABELS.get(name, humanize_status_code(name)) for name in names}


# Map ebusd compressor status strings to human-readable labels.
COMPRESSOR_STATUS_LABELS: dict[str, str] = {
    "standby": "Standby",
    "hwc_compressor_active": "Active (DHW)",
    "heat_compressor_active": "Active (Heating)",
    "cooling_compressor_active": "Active (Cooling)",
    "cool_compressor_active": "Active (Cooling)",
    "heat_compressor_shutdown": "Shutdown (Heating)",
    "defrost": "Defrost",
}


# Find a register regardless of casing used by a discovery response.
# Compressor and tank derivation must not depend on canonical register spelling.
def _register_lookup(registers: Mapping[str, EbusdRegister], key: str) -> EbusdRegister | None:
    register = registers.get(key)
    if register is not None:
        return register
    expected = key.casefold()
    return next((value for name, value in registers.items() if name.casefold() == expected), None)


# Return whether current compressor state explicitly indicates idle.
# hp_circuit lets callers whose heat pump answers on a non-"hmu" circuit
# resolve the status/speed registers correctly.
def compressor_is_idle(registers: Mapping[str, EbusdRegister], hp_circuit: str = "hmu") -> bool:
    status = _register_lookup(registers, f"{hp_circuit}.RunDataStatuscode")
    raw_status = status.value.get("value") if status else None
    if raw_status is not None:
        try:
            status_code = int(raw_status)
        except TypeError, ValueError:
            if raw_status in _COMPRESSOR_ACTIVE_STATUS_STRINGS:
                return False
            if raw_status in _COMPRESSOR_IDLE_STATUS_STRINGS:
                return True
            # Unknown string: don't assume idle
            return False

        if status_code in COMPRESSOR_ACTIVE_STATUS_CODES:
            return False
        if status_code in COMPRESSOR_STATUS_CODES:
            return True

    signals: list[float] = []
    for key in (f"{hp_circuit}.RunDataCompressorSpeed", f"{hp_circuit}.CurrentCompressorUtil"):
        register = _register_lookup(registers, key)
        raw_value = register.value.get("value") if register else None
        if raw_value is None:
            continue
        try:
            signals.append(float(raw_value))
        except ValueError:
            continue
    return bool(signals) and all(value == 0 for value in signals)


# Bare register names zeroed out when the compressor is idle (stale-value
# prevention); they live on the resolved heat-pump circuit.
COMPRESSOR_ZERO_REGISTER_NAMES: frozenset[str] = frozenset(
    {
        "CurrentConsumedPower",
        "CurrentYieldPower",
        "CurrentCompressorUtil",
        "RunDataCompressorSpeed",
        "RunDataFan1Speed",
        "RunDataFan2Speed",
        "RunDataEEVPositionAbs",
    }
)


# Zero stale compressor-dependent registers when the compressor is idle.
def zero_idle_registers(registers: Mapping[str, EbusdRegister], hp_circuit: str = "hmu") -> None:
    if not compressor_is_idle(registers, hp_circuit):
        return
    for name in COMPRESSOR_ZERO_REGISTER_NAMES:
        reg = _register_lookup(registers, f"{hp_circuit}.{name}")
        if reg:
            reg.value["value"] = "0"
            reg.has_data = True


# Operating states exposed by the derived Energy Manager State sensor.
OPERATING_STATE_HEATING = "Heating"
OPERATING_STATE_DHW = "DHW"
OPERATING_STATE_COOLING = "Cooling"
OPERATING_STATE_STANDBY = "Standby"
OPERATING_STATE_DEFROST = "Defrost"

_ON_BITS = frozenset({"on", "1", "true", "yes"})


# Whether a status value is one of the 'on' bit values; a no-data sentinel is never on.
def _value_is_on(value: str | None) -> bool:
    return not is_no_data_value(value) and (value or "").strip().lower() in _ON_BITS


# Normalize a status string to lower case; ebusd no-data sentinels become an empty string.
def _clean(value: str | None) -> str:
    """Normalize a status string, treating ebusd no-data sentinels as empty."""
    return "" if is_no_data_value(value) else (value or "").strip().lower()


# Semicolon-separated field index of the releaseCooling bit in the hmu SetMode
# value. Field order: hcmode, flowtempdesired, hwctempdesired,
# hwcflowtempdesired, disablehc, disablehwctapping, disablehwcload,
# remoteControlHcPump, releaseBackup, releaseCooling.
SETMODE_RELEASE_COOLING_INDEX = 9


# Retrieve derived-state fields independently of register-name casing.
# Energy-state decoding consumes the raw coordinator data map directly.
def _value_lookup(values: Mapping[str, str | None], key: str) -> str | None:
    value = values.get(key)
    if value is not None:
        return value
    expected = key.casefold()
    return next((value for name, value in values.items() if name.casefold() == expected), None)


# Whether the heat pump asks for cooling: the releaseCooling field of the SetMode register is '1'.
def _setmode_release_cooling(values: Mapping[str, str | None], hp_circuit: str) -> bool:
    """Return whether the heat pump requests cooling via SetMode.releaseCooling."""
    raw = _value_lookup(values, f"{hp_circuit}.SetMode.value")
    if not raw:
        return False
    parts = str(raw).split(";")
    return len(parts) > SETMODE_RELEASE_COOLING_INDEX and parts[SETMODE_RELEASE_COOLING_INDEX].strip() == "1"


# SetMode field indexes of the heating request: flowtempdesired and disablehc (see the field order above).
SETMODE_FLOW_TEMP_DESIRED_INDEX = 1
SETMODE_DISABLE_HC_INDEX = 4


# Whether SetMode carries a heating request: heating is not disabled and the flow target is above 0 degC.
# Issue #102 (HMU00 SW0308): standby reads `auto;0.0;-;-;1;...`, heating `auto;31.0;-;-;0;...`.
def _setmode_heating_request(values: Mapping[str, str | None], hp_circuit: str) -> bool:
    raw = _value_lookup(values, f"{hp_circuit}.SetMode.value")
    parts = str(raw or "").split(";")
    if len(parts) <= SETMODE_DISABLE_HC_INDEX or parts[SETMODE_DISABLE_HC_INDEX].strip() != "0":
        return False
    try:
        return float(parts[SETMODE_FLOW_TEMP_DESIRED_INDEX]) > 0
    except ValueError:
        return False


# Suffixes of the `B503 0003` status codes that describe what the unit is doing. Fault and blocked codes
# (`frequency_converter_fault_overheating`, `heat_compressor_blocked`) also contain "heat" and must not read as heating.
_OPERATING_STATUS_SUFFIXES = ("_active", "_prerun", "_overrun", "_shutdown")


# Keep a `B503 0003` status code only when it names an operating state; faults, blocks and unknown codes give "".
def _operating_status_code(code: str) -> str:
    if code in ("standby", "frost_protect"):
        return code
    if code.endswith(_OPERATING_STATUS_SUFFIXES) and code != "compressor_oil_heating_active":
        return code
    return ""


# Derive one Energy Manager State from the protocol data the integration
# already polls. This is a direct mapping of the compressor status and heater
# bits the controller reports, not an invented state machine:
#   - RunDataStatuscode (translated label or raw string), else the gateway's B503
#     HMUStatusCode (operating states only): standby, defrost / deicing_active,
#     hwc_compressor_active, heat_compressor_active/*_prerun/*_overrun,
#     cool_compressor_active/*_prerun.
#   - HMUX0/HMU Status00 compressorstate/defrost: off, heating*, hot_water,
#     defrosting.
#   - HMU00 HW5103 Status07 heatermain bits: heating/cooling/warmwater.
#   - SetMode.releaseCooling: units without Status00/Status07 (e.g. HMU00/CTLV3)
#     keep RunDataStatuscode at 0 while a cooling period is active and expose
#     only this request flag.
# Returns None when no status field carries data, so the entity stays unknown
# rather than guessing a state.
def derive_operating_state(values: Mapping[str, str | None], hp_circuit: str | None) -> str | None:
    if not hp_circuit:
        return None
    # Two status code sources, `B509 5402008813` and the gateway's `B503 0003` (community CSV), carry the same code.
    status = _clean(_value_lookup(values, f"{hp_circuit}.RunDataStatuscode.value")) or _operating_status_code(
        _clean(_value_lookup(values, f"{hp_circuit}.HMUStatusCode.value"))
    )
    compressor = _clean(_value_lookup(values, f"{hp_circuit}.Status00.compressorstate"))
    heating_state = _clean(_value_lookup(values, f"{hp_circuit}.Status00.heatingstate"))
    defrost_bit = _value_lookup(values, f"{hp_circuit}.Status00.defrost")
    heating_bit = _value_lookup(values, f"{hp_circuit}.Status07.heatermain_b3_heating")
    cooling_bit = _value_lookup(values, f"{hp_circuit}.Status07.heatermain_b4_cooling")
    warmwater_bit = _value_lookup(values, f"{hp_circuit}.Status07.heatermain_b7_warmwater")
    release_cooling = _setmode_release_cooling(values, hp_circuit)
    # Status01.pumpstate reports the 3-way valve / pump position (0=off,
    # 1=on, 2=overrun, 4=hwc). On units without Status00/Status07 and with
    # RunDataStatuscode stuck at 0 during DHW demand (e.g. HMU00/CTLV3), the
    # DHW position is the only reliable DHW-active signal.
    pumpstate_hwc = _clean(_value_lookup(values, f"{hp_circuit}.Status01.pumpstate")) == "hwc"

    blob = " ".join(part for part in (status, compressor, heating_state) if part)
    if (
        not blob
        and not release_cooling
        and not pumpstate_hwc
        and not any(_value_is_on(bit) for bit in (heating_bit, cooling_bit, warmwater_bit, defrost_bit))
    ):
        return None

    # The B503 status code names defrost `deicing_active`; the deicing fault codes (283, 284) end a defrost, not start
    # one, so only the active state counts.
    if "defrost" in blob or "deicing_active" in blob or _value_is_on(defrost_bit):
        return OPERATING_STATE_DEFROST
    # A shutdown/standby status string means the controller reports no active
    # demand; it always wins over any request flag.
    if "shutdown" in blob or "standby" in blob:
        return OPERATING_STATE_STANDBY
    # An explicit Status00 compressor-off also reports idle regardless of any
    # cooling descriptor or request flag.
    if compressor in ("off", "0"):
        return OPERATING_STATE_STANDBY
    if "hwc" in blob or "hot_water" in blob or "dhw" in blob or _value_is_on(warmwater_bit) or pumpstate_hwc:
        return OPERATING_STATE_DHW
    if "cool" in blob or _value_is_on(cooling_bit):
        return OPERATING_STATE_COOLING
    if "heat" in blob or _value_is_on(heating_bit):
        return OPERATING_STATE_HEATING
    # Fallback for units without Status00/Status07 (e.g. HMU00/CTLV3): they keep
    # RunDataStatuscode at 0 while a cooling period is active and only expose
    # the SetMode releaseCooling request flag. Never use it to contradict an
    # explicit Status00 compressor-off or a literal "off" status.
    if release_cooling and compressor not in ("off", "0") and status != "off":
        return OPERATING_STATE_COOLING
    # Same units, heating side (issue #102): RunDataStatuscode stays 0, so a heating request in SetMode together with
    # the building pump running is the only heating signal. It shows demand, not proof that the compressor runs.
    if (
        compressor not in ("off", "0")
        and _setmode_heating_request(values, hp_circuit)
        and _value_is_on(_value_lookup(values, f"{hp_circuit}.Status01.pumpstate"))
    ):
        return OPERATING_STATE_HEATING
    if status in ("off", "0") or compressor in ("off", "0"):
        return OPERATING_STATE_STANDBY
    return OPERATING_STATE_STANDBY


# Reset sentinel of the HwcStorageTemp poll, returned as "(empty ...7fffffff)".
# _clean() normalizes an empty/NaN read to "", so we detect it there.


# Parse a storage temperature; a sentinel, an empty value or a non-positive reading gives None.
def _parse_temp(raw: str | None) -> float | None:
    """Return a positive storage temperature, or None for a sentinel/absence."""
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    if is_no_data_value(s):
        return None
    try:
        val = float(s)
    except ValueError:
        return None
    return val if val > 0.0 else None


# Derive whether a DHW storage tank/cylinder is present from the controller's
# HwcStorageTemp register. On buses without a connected tank the storage-temp
# read returns an explicit empty/NaN marker ("(empty ...7fffffff)" on the b524
# poll), while a real tank reports a live temperature. Return tri-state:
#   True  -> a positive temperature was read (tank present)
#   False -> the explicit empty-NaN sentinel was read (no tank connected)
#   None  -> no value at all or an ambiguous/other sentinel (unknown)
# The owning circuit is the resolved heating controller (the DHW storage
# registers live on the controller circuit, not the heat-pump or a bare alias).
# Only the explicit "(empty" NaN marker counts as a proven "no tank"; generic
# no-data / unavailable sentinels stay unknown so they are never mistaken for a
# confirmed absent tank.
def derive_tank_presence(values: Mapping[str, str | None], dhw_circuit: str | None) -> bool | None:
    if not dhw_circuit:
        return None
    expected = f"{dhw_circuit}.HwcStorageTemp.value".casefold()
    raw = next((value for key, value in values.items() if key.casefold() == expected), None)
    if raw is None:
        return None
    temp = _parse_temp(raw)
    if temp is not None:
        return True
    if str(raw).strip().lower().startswith("(empty"):
        # The ebusd NaN/empty decoded as an explicit marker on the registered
        # storage-temp message: the controller answers but no tank value exists.
        return False
    return None


# Status fields that can report hot water demand on units where RunDataStatuscode stays at 0 (HMU00/CTLV3).
_DHW_SIGNAL_FIELDS = ("Status00.compressorstate", "Status01.pumpstate", "Status07.heatermain_b7_warmwater")


# Derive whether the heat pump is in hot water mode (charging the cylinder) from its status fields.
# Issue #191 - a water heater entity has no heating state, so a binary sensor reuses the operating-state logic,
# which also reads Status00, Status01.pumpstate and Status07 for units whose RunDataStatuscode stays at 0 during hot
# water demand. A blocked or switched-off hot water heater is not on. No usable status is unknown, never off, and a
# bare numeric status without any other signal is unknown because the code is not decoded here and such a unit may
# be charging without saying so.
def derive_dhw_heating(values: Mapping[str, str | None], heat_pump_circuit: str | None) -> bool | None:
    state = derive_operating_state(values, heat_pump_circuit)
    if state is None:
        return None
    status = _clean(_value_lookup(values, f"{heat_pump_circuit}.RunDataStatuscode.value"))
    if "blocked" in status or status.endswith("_off"):
        return False
    has_other_signal = any(
        _clean(_value_lookup(values, f"{heat_pump_circuit}.{field}")) for field in _DHW_SIGNAL_FIELDS
    )
    if state == OPERATING_STATE_STANDBY and status.isdigit() and not has_other_signal:
        return None
    return state == OPERATING_STATE_DHW


# Boiler `Status01` last-field states (upstream `bai` CSV: off, on, overrun, hwc) mapped to the DHW heating state.
# Issue #191: `hwc` while the cylinder is heated and `on` while the flame runs for heating (F34 timeline). `overrun`
# stays unknown: upstream calls it pump overrun, but an ecoTEC classic showed it during a hot water draw.
BOILER_DHW_HEATING_STATES: Mapping[str, bool] = {"hwc": True, "on": False, "off": False}


# Return the boiler circuit for the DHW heating state: the one circuit that owns both `Flame` and `Status01` in the
# discovery graph. The owner comes from the registers' source circuit, never from a circuit name such as `bai`.
def boiler_status_circuit(graph: DeviceGraph | None) -> str | None:
    if graph is None:
        return None
    names_by_circuit: dict[str, set[str]] = {}
    # `Flame` often reads "no data stored" until someone asks (issue #152), so placeholders count as listed too.
    for key in (*graph.raw_registers, *graph.placeholder_registers):
        circuit, _, name = key.partition(".")
        names_by_circuit.setdefault(circuit, set()).add(name.casefold())
    owners = [circuit for circuit, names in names_by_circuit.items() if {"flame", "status01"} <= names]
    return owners[0] if len(owners) == 1 else None


# Derive whether a gas boiler heats the cylinder from the last field of its `Status01` (issue #191). None for a
# missing value or a state the evidence does not settle (`overrun`).
def derive_boiler_dhw_heating(values: Mapping[str, str | None], boiler_circuit: str | None) -> bool | None:
    if boiler_circuit is None:
        return None
    state = _clean(_value_lookup(values, f"{boiler_circuit}.Status01.pumpstate"))
    return BOILER_DHW_HEATING_STATES.get(state)


# VWZ hydraulic-module scan TYPEs split the heat-pump product lines. The
# flexoTHERM (hybrid) and aroTHERM/Pro (split) families both share the bare
# ``hmu`` circuit, so the scan identity of the VWZ module and/or the heat-pump
# hardware distinguish them. A VWZ00 module (hydraulic station) marks the
# flexoTHERM hybrid; a VWZIO module marks the aroTHERM/Pro split. When no VWZ
# node got scanned, the heat-pump scan_hw is the fallback (0403 -> flexoTHERM).
def _heat_pump_scan_vwz(graph: DeviceGraph | None) -> str:
    """Return the VWZ module scan TYPE (VWZ00/VWZIO) if a node exposes it."""
    if graph is None:
        return ""
    for node in graph.nodes.values():
        if node.scan_type and node.scan_type.strip().upper().startswith("VWZ"):
            return node.scan_type.strip().upper()
    return ""


# Product name and manufacturer for the discovered heat pump, derived from scan
# metadata (VWZ module + heat-pump scan_hw) so a flexoTHERM is never mislabeled
# as an aroTHERM. GeniaSet is a Saunier Duval rebrand and gets its own name and
# manufacturer. Falls back to a generic "Vaillant heat pump" when the graph or
# scan identity is unavailable, never guessing an unsupported product line.
def heat_pump_product(graph: DeviceGraph | None) -> tuple[str, str]:
    heat_pump = graph.heat_pump() if graph is not None else None
    if heat_pump is None:
        return "", ""
    scan_hw = (heat_pump.scan_hw or "").strip()
    vwz = _heat_pump_scan_vwz(graph)

    if scan_hw == "2204":
        return "Saunier Duval GeniaSet heat pump", "Saunier Duval"
    if vwz == "VWZ00" or (not vwz and scan_hw == "0403"):
        return "Vaillant flexoTHERM heat pump", "Vaillant"
    if not vwz and not scan_hw:
        # No scan identity yet (a graph seeded from the register cache): Home Assistant keeps the entity id it makes
        # from this name, so a product line must not be guessed (issue #310).
        return "", ""
    return "Vaillant aroTHERM heat pump", "Vaillant"


CIRCUIT_NAMES: dict[str, str] = {
    "hmu": "Vaillant heat pump",
    "basv": "Vaillant BASV2 Heating Control",
    "bai": "Vaillant boiler controller",
    "sc": "Vaillant solar controller",
    "vwz": "Vaillant Hydraulic Station",
    "vwzio": "Vaillant Hydraulic Station",
    "z1": "Zone 1",
    "dhw": "Boiler (DHW)",
    "hc1": "Heating Circuit 1",
    "Broadcast": "Vaillant eBUS (Diagnostic)",
    "global": "ebusd (Daemon)",
    "scan": "Scan",
}


@dataclass
class RegisterMeta:
    friendly_name: str = ""
    icon: str = ""
    unit: str = ""
    device_class: str = ""
    state_class: str = ""
    entity_category: str = ""
    writable: bool = False
    min_value: float | None = None
    max_value: float | None = None
    step: float | None = None
    options: list[str] | None = None
    enabled: bool = True
    entity_type: str = ""
    device_circuit: str | None = None
    divisor: float | None = None
    fallback_read: bool = True
    # Raw values shown under another label, for a value ebusd cannot name itself (its value lists reject the
    # replacement and negative values). Example: the error code `-1` (`ffff`, no error) shows as `none`.
    value_labels: dict[str, str] | None = None


@dataclass
class SendResult:
    data: str
    error: str | None = None


@dataclass
class WriteResult:
    success: bool
    error_message: str = ""
    verified_value: str | None = None
    # The controller's status byte for a message that answers with one (`STATUS_WRITE_SUFFIX`).
    status: str | None = None


class DeviceType(Enum):
    HEAT_PUMP = "heat_pump"
    HEATING_CONTROLLER = "controller"
    ZONE = "zone"
    DHW = "dhw"
    VENTILATION = "ventilation"
    PASSIVE_COOLING = "cooling"
    BUS = "bus"
    SOLAR = "solar"
    MIXING_MODULE = "mixing_module"
    UNKNOWN = "unknown"


class ResolutionStatus(Enum):
    UNIQUE = "unique"
    MISSING = "missing"
    AMBIGUOUS = "ambiguous"
    FALLBACK = "fallback"


@dataclass(frozen=True)
class ScanIdentity:
    address: str
    scan_type: str
    scan_sw: str
    scan_hw: str
    complete: bool = True


@dataclass
class DeviceNode:
    circuit: str
    device_type: DeviceType
    registers: list[str] = field(default_factory=list)
    parent: str | None = None
    zone_circuits: list[str] = field(default_factory=list)
    heating_circuits: list[str] = field(default_factory=list)
    has_data: bool = False
    scan_type: str = ""
    scan_sw: str = ""
    scan_hw: str = ""
    scan_address: str = ""


@dataclass(frozen=True)
class ResolutionResult:
    status: ResolutionStatus
    circuit: str | None = None
    node: DeviceNode | None = None
    reason: str = ""


# Whether a node is a numeric VRC controller: its circuit name is all digits and its scan type is that name plus '00'.
def _is_numeric_vrc_controller(node: DeviceNode) -> bool:
    return node.circuit.isdigit() and node.scan_type == f"{node.circuit}00"


# Identify numbered and family-level controller circuit aliases.
# Owner resolution must support ctlv1 through ctlv9 without a ctlv2 default.
def is_controller_circuit(circuit: str) -> bool:
    """Return whether a circuit name identifies a numbered controller family."""
    lower = circuit.casefold()
    return lower in {"ctlv", "basv", "bass"} or any(
        lower.startswith(prefix) and lower[len(prefix) :].isdigit() for prefix in ("ctlv", "basv", "bass")
    )


# Identify heat-pump circuit aliases without choosing a physical default.
# HMU and HMUX variants need the same role-based resolver.
def is_heat_pump_circuit(circuit: str) -> bool:
    """Return whether a circuit name identifies a heat-pump family."""
    lower = circuit.casefold()
    return (
        lower in {"hmu", "hmux"}
        or (lower.startswith("hmux") and lower[4:].isdigit())
        or (lower.startswith("hmu") and lower[3:].isdigit())
    )


@dataclass
class DeviceGraph:
    nodes: dict[str, DeviceNode]
    raw_registers: dict[str, str]
    placeholder_registers: set[str]
    error_registers: set[str] = field(default_factory=set)
    scan_identities: tuple[ScanIdentity, ...] = ()
    # Keys ebusd lists as `no data stored`: nothing read them since ebusd started, so the device may well have them.
    # An `(empty ...)` or error answer is not in here: the device was asked and had nothing (issue #305).
    unread_registers: set[str] = field(default_factory=set)
    # Casefolded keys ebusd can only write (issue #318); empty when it was not asked.
    write_only_registers: frozenset[str] = frozenset()

    # Register names that identify the heating/DHW controller. Their source
    # circuit is authoritative even when ebusd exposes them under a logical
    # sub-device: the DHW node owns ``ctlv3.HwcOpMode`` while the controller
    # node itself lists no Hwc registers.
    _CONTROL_REGISTERS: frozenset[str] = frozenset(
        {
            "HwcTempDesired",
            "HwcStorageTemp",
            "HwcOpMode",
            "HwcSFMode",
            "HwcHolidayStartPeriod",
            "HwcHolidayEndPeriod",
            "Z1DayTemp",
            "Z1OpMode",
            "Z1RoomZoneMapping",
        }
    )

    # Classify controller/DHW register names, including numbered zones.
    # A placeholder Z9/Hc9 control register still proves its source owner.
    @classmethod
    def _is_control_register(cls, name: str) -> bool:
        lower = name.casefold()
        if lower in {item.casefold() for item in cls._CONTROL_REGISTERS}:
            return True
        return bool(
            re.match(
                r"^(?:z\d+(?:daytemp|opmode|roomzonemapping|holidaystartperiod|holidayendperiod|holidaytemp|"
                r"quickvetoduration|quickvetotemp|quickvetoenddate|quickvetoendtime|actualroomtempdesired|"
                r"nighttemp|coolingtemp|coolingopmode|coolingmanualtemp|coolingsetbacktemp)|"
                r"hc\d+(?:actualflowtempdesired|flowtemp|pumpstatus|minflowtempdesired|maxflowtempdesired|"
                r"roomtempswitchon|heatcurve|summertemplimit|mincoolingtempdesired|coolingenabled|"
                r"coolingflowtempmin|dewpointmonitoring|dewpointoffset|autooffmode))$",
                lower,
            )
        )

    # Source circuits that own a discovered controller/DHW control register.
    # Runtime-defined registers can create a bare ``ctlv2`` node on a bus whose
    # real controller is ``ctlv3``; the control register's source circuit, not
    # the logical device that happens to list it, identifies the controller.
    def _control_owner_circuits(self) -> set[str]:
        owners: set[str] = set()
        for key in (*self.raw_registers, *self.placeholder_registers):
            if self._is_control_register(key.rsplit(".", 1)[-1]):
                owners.add(key.split(".", 1)[0].casefold())
        return owners

    # Resolve the discovered heating controller without relying on node order.
    def heating_controller_result(self) -> ResolutionResult:
        controllers = sorted(
            (node for node in self.nodes.values() if node.device_type == DeviceType.HEATING_CONTROLLER),
            key=lambda node: node.circuit.casefold(),
        )
        control_owners = self._control_owner_circuits()
        control_candidates = [
            node
            for node in controllers
            if node.circuit.casefold() in control_owners
            or any(self._is_control_register(register.rsplit(".", 1)[-1]) for register in node.registers)
        ]
        identified_control = [node for node in control_candidates if node.scan_type]
        if len(identified_control) == 1:
            node = identified_control[0]
            return ResolutionResult(ResolutionStatus.UNIQUE, node.circuit, node, "scanned control owner")
        numeric_scan_control = [node for node in control_candidates if _is_numeric_vrc_controller(node)]
        if len(numeric_scan_control) == 1:
            node = numeric_scan_control[0]
            return ResolutionResult(ResolutionStatus.UNIQUE, node.circuit, node, "numeric VRC scan control registers")
        # A BAI boiler interface also exposes DHW control registers
        # (HwcTempDesired), but it is a burner, not the heating controller.
        # When a real controller circuit (ctlv*/basv*/bass*) also owns control
        # registers, it is authoritative; a bare runtime-probed ctlv2 alias must
        # never outrank it. This is what makes ecoTEC/VRT380 (bai + ctlv0)
        # resolve deterministically instead of staying AMBIGUOUS.
        prefix_control = [
            node for node in control_candidates if node.circuit.casefold().startswith(("ctlv", "basv", "bass"))
        ]
        if len(prefix_control) == 1:
            node = prefix_control[0]
            return ResolutionResult(
                ResolutionStatus.UNIQUE, node.circuit, node, "control registers (controller prefix)"
            )
        if len(prefix_control) > 1:
            return ResolutionResult(ResolutionStatus.AMBIGUOUS, reason="multiple controllers own control registers")
        if len(control_candidates) == 1:
            node = control_candidates[0]
            return ResolutionResult(ResolutionStatus.UNIQUE, node.circuit, node, "control registers")
        if len(control_candidates) > 1:
            return ResolutionResult(ResolutionStatus.AMBIGUOUS, reason="multiple controllers own control registers")

        prefix_candidates: list[DeviceNode] = []
        for prefix in ("ctlv", "basv", "bass"):
            prefix_candidates.extend(node for node in controllers if node.circuit.lower().startswith(prefix))
        if len(prefix_candidates) == 1:
            node = prefix_candidates[0]
            return ResolutionResult(ResolutionStatus.UNIQUE, node.circuit, node, "controller circuit prefix")
        if len(prefix_candidates) > 1:
            return ResolutionResult(ResolutionStatus.AMBIGUOUS, reason="multiple controller circuit prefixes")
        if len(controllers) == 1:
            node = controllers[0]
            return ResolutionResult(ResolutionStatus.UNIQUE, node.circuit, node, "only controller")
        if controllers:
            return ResolutionResult(ResolutionStatus.AMBIGUOUS, reason="multiple heating controllers")
        return ResolutionResult(ResolutionStatus.MISSING, reason="no heating controller discovered")

    # Resolve the discovered heat pump without relying on node order.
    def heat_pump_result(self) -> ResolutionResult:
        heat_pumps = sorted(
            (node for node in self.nodes.values() if node.device_type == DeviceType.HEAT_PUMP),
            key=lambda node: node.circuit.casefold(),
        )
        if len(heat_pumps) == 1:
            node = heat_pumps[0]
            return ResolutionResult(ResolutionStatus.UNIQUE, node.circuit, node, "only heat pump")
        identified = [node for node in heat_pumps if node.scan_type]
        if len(identified) == 1:
            node = identified[0]
            return ResolutionResult(ResolutionStatus.UNIQUE, node.circuit, node, "identified heat pump")
        if heat_pumps:
            return ResolutionResult(ResolutionStatus.AMBIGUOUS, reason="multiple heat pumps")
        return ResolutionResult(ResolutionStatus.MISSING, reason="no heat pump discovered")

    # Preserve the compact node API for callers that only need a unique owner.
    def heating_controller(self) -> DeviceNode | None:
        return self.heating_controller_result().node

    # Preserve the compact node API for callers that only need a unique owner.
    def heat_pump(self) -> DeviceNode | None:
        return self.heat_pump_result().node

    # Resolve logical metadata circuits and expose ambiguity to safety-sensitive callers.
    def resolve_circuit_result(self, circuit: str) -> ResolutionResult:
        exact_node = self.nodes.get(circuit)
        if exact_node is None:
            exact_node = next(
                (node for key, node in self.nodes.items() if key.casefold() == circuit.casefold()),
                None,
            )
        expected_type = (
            DeviceType.HEATING_CONTROLLER
            if is_controller_circuit(circuit)
            else DeviceType.HEAT_PUMP
            if is_heat_pump_circuit(circuit)
            else DeviceType.HEATING_CONTROLLER
            if circuit.casefold() == "bai"
            else None
        )
        if is_controller_circuit(circuit):
            # Runtime-defined registers can leave a bare ctlv2 node behind even
            # when the real controller answering DHW/heating is ctlv3. Prefer
            # the controller that owns the control registers; fall back to the
            # exact discovered node only when that ownership is not unique.
            result = self.heating_controller_result()
            if result.status == ResolutionStatus.UNIQUE:
                return result
            if result.status == ResolutionStatus.AMBIGUOUS:
                exact_controls = self._control_owner_circuits()
                if circuit.casefold() in exact_controls:
                    return ResolutionResult(
                        ResolutionStatus.UNIQUE, circuit, exact_node, "exact controller owns control registers"
                    )
                return ResolutionResult(result.status, circuit, reason=result.reason)
            return ResolutionResult(ResolutionStatus.MISSING, circuit, reason=result.reason)
        if exact_node is not None and circuit.casefold() in {"vwz", "vwzio"}:
            passive = sorted(
                (node for node in self.nodes.values() if node.device_type == DeviceType.PASSIVE_COOLING),
                key=lambda node: node.circuit.casefold(),
            )
            identified = [node for node in passive if node.scan_type]
            if len(identified) == 1:
                return ResolutionResult(
                    ResolutionStatus.UNIQUE, identified[0].circuit, identified[0], "scanned passive module owner"
                )
            if len(passive) == 1:
                return ResolutionResult(ResolutionStatus.UNIQUE, passive[0].circuit, passive[0], "passive module owner")
        if exact_node is not None and (expected_type is None or exact_node.device_type == expected_type):
            return ResolutionResult(ResolutionStatus.UNIQUE, exact_node.circuit, exact_node, "exact discovered circuit")
        if exact_node is not None and expected_type is not None:
            return ResolutionResult(
                ResolutionStatus.AMBIGUOUS, circuit=circuit, reason="exact circuit has wrong device role"
            )
        if circuit.casefold() == "bai":
            bai_controllers = sorted(
                (
                    node
                    for node in self.nodes.values()
                    if node.device_type == DeviceType.HEATING_CONTROLLER and node.circuit.lower().startswith("bai")
                ),
                key=lambda node: node.circuit.casefold(),
            )
            if len(bai_controllers) == 1:
                node = bai_controllers[0]
                return ResolutionResult(ResolutionStatus.UNIQUE, node.circuit, node, "only BAI controller")
            if bai_controllers:
                return ResolutionResult(ResolutionStatus.AMBIGUOUS, circuit=circuit, reason="multiple BAI controllers")
            return ResolutionResult(ResolutionStatus.MISSING, circuit, reason="no BAI controller discovered")
        if is_heat_pump_circuit(circuit):
            result = self.heat_pump_result()
            if result.status == ResolutionStatus.UNIQUE:
                return result
            if result.status == ResolutionStatus.AMBIGUOUS:
                return ResolutionResult(result.status, circuit, reason=result.reason)
            return ResolutionResult(ResolutionStatus.MISSING, circuit, reason=result.reason)
        if circuit.casefold() in {"vwz", "vwzio"}:
            passive = sorted(
                (node for node in self.nodes.values() if node.device_type == DeviceType.PASSIVE_COOLING),
                key=lambda node: node.circuit.casefold(),
            )
            if len(passive) == 1:
                node = passive[0]
                return ResolutionResult(ResolutionStatus.UNIQUE, node.circuit, node, "only passive cooling module")
            if len(passive) > 1:
                return ResolutionResult(ResolutionStatus.AMBIGUOUS, circuit, reason="multiple passive cooling modules")
            return ResolutionResult(ResolutionStatus.MISSING, circuit, reason="no passive cooling module discovered")
        return ResolutionResult(ResolutionStatus.FALLBACK, circuit, reason="literal circuit")

    # Deprecated compatibility wrapper. Ownership-sensitive callers must use
    # resolve_circuit_result() so unresolved topology cannot be mistaken for a circuit.
    @deprecated("Use resolve_circuit_result() for ownership-sensitive resolution")
    def resolve_circuit(self, circuit: str) -> str:
        result = self.resolve_circuit_result(circuit)
        return result.circuit or circuit


# Registers whose live value proves a numbered zone is real; static defaults (DayTemp, OpMode) do not.
ZONE_LIVE_REGISTERS: tuple[str, ...] = ("RoomTemp", "ActualRoomTempDesired")


# Whether a raw zone-register value proves real data: anything the shared no-data helper rejects, except "none", which
# is a legitimate RoomZoneMapping value for unused zones and must not count as live data.
def zone_value_has_data(raw: str | None) -> bool:
    return raw is not None and not is_no_data_value(raw) and raw.strip().lower() != "none"


# Whether a discovered zone of one circuit is a real heating zone rather than a ghost.
# A room-zone mapping with a value proves it; otherwise a measured value on a live register does. A read error on a
# live register is not evidence of absence: on the issue #191 capture `Z2RoomTemp` answered `ERR: invalid position`
# for one discovery, the Zone 2 climate was not created and the repair later deleted its row. Such a zone stays valid
# unless the controller itself declares its heating circuit inactive; `no data stored` still means a ghost.
# A declared-inactive circuit (zone 2 and up) is a ghost unless the zone reports a live room temperature, the same rule
# `declared_unused_zones` applies: issue #152 - the F34's `Z3ActualRoomTempDesired = 0.0` placeholder created a zone 3
# climate, flow climate and holiday dates on a controller that reports `Hc3CircuitType = inactive`.
def zone_is_valid(graph: DeviceGraph, circuit: str, zone: str) -> bool:
    zone_upper = zone.upper()
    number = zone_upper[1:]
    if (
        number.isdigit()
        and int(number) >= 2
        and zone_circuit_declared_inactive(graph, circuit, number)
        and not zone_reports_room_temperature(graph, circuit, int(number))
    ):
        return False
    expected_mapping = f"{circuit}.{zone_upper}RoomZoneMapping".casefold()
    mapping = next((value for key, value in graph.raw_registers.items() if key.casefold() == expected_mapping), None)
    if zone_value_has_data(mapping):
        return True
    live_keys = {f"{circuit}.{zone_upper}{name}".casefold() for name in ZONE_LIVE_REGISTERS}
    if any(zone_value_has_data(raw) for key, raw in graph.raw_registers.items() if key.casefold() in live_keys):
        return True
    unreadable = any(key.casefold() in live_keys for key in graph.error_registers)
    return unreadable and not zone_circuit_declared_inactive(graph, circuit, zone_upper[1:])


# Whether the controller reports `HcNCircuitType = inactive` for the heating circuit of zone N.
# Only this explicit answer may overrule an unreadable zone; a missing or unreadable type never does.
def zone_circuit_declared_inactive(graph: DeviceGraph, circuit: str, number: str) -> bool:
    expected = f"{circuit}.Hc{number}CircuitType".casefold()
    value = next((raw for key, raw in graph.raw_registers.items() if key.casefold() == expected), None)
    return value is not None and value.strip().casefold() == "inactive"


# `<circuit>.Hc<N>CircuitType`, the controller's own statement whether heating circuit N is used.
_CIRCUIT_TYPE_KEY = re.compile(r"^([^.]+)\.Hc(\d+)CircuitType$", re.IGNORECASE)


# Report whether zone N currently reports a real room temperature.
# The controller keeps static defaults for a zone that is not installed (issue #186, Z3); only a live room
# temperature proves the zone exists, so writable settings must not appear for a placeholder zone.
def zone_reports_room_temperature(graph: DeviceGraph, circuit: str, zone_number: int) -> bool:
    expected = f"{circuit}.Z{zone_number}RoomTemp".casefold()
    value = next((raw for key, raw in graph.raw_registers.items() if key.casefold() == expected), None)
    return value is not None and not is_no_data_value(value)


# List the (circuit, number) pairs of secondary heating circuits that the controller itself declares unused.
# ebusd and the controller answer static defaults for zones that are not installed (day temperature 21.0, holiday
# dates 2015), so their registers look live and created about 40 entities for two zones that do not exist (the owner's
# HA, issue #152). Only `HcNCircuitType = inactive` is evidence. Zone 1 is never declared unused, an unreadable
# type never is, and a zone that reports a room temperature is kept because contradictory evidence must fail safe.
def declared_unused_zones(graph: DeviceGraph) -> frozenset[tuple[str, int]]:
    unused: set[tuple[str, int]] = set()
    for key, raw in graph.raw_registers.items():
        match = _CIRCUIT_TYPE_KEY.match(key)
        if match is None or int(match.group(2)) < 2:
            continue
        circuit, number = match.group(1), int(match.group(2))
        if raw is None or raw.strip().casefold() != "inactive":
            continue
        if zone_reports_room_temperature(graph, circuit, number):
            continue
        unused.add((circuit.casefold(), number))
    return frozenset(unused)


# List the zone numbers that every reporting controller declares unused.
# Zone devices are shared by number across controllers, so a number is unused only when none of them uses it.
def unused_zone_numbers(graph: DeviceGraph) -> frozenset[int]:
    declared = declared_unused_zones(graph)
    in_use = {
        int(match.group(2))
        for key in graph.raw_registers
        if (match := _CIRCUIT_TYPE_KEY.match(key)) and (match.group(1).casefold(), int(match.group(2))) not in declared
    }
    return frozenset({number for _, number in declared} - in_use)


# Every zone number a hand-built zone entity can carry, for a bus that has no zone controller at all.
ALL_ZONE_NUMBERS = frozenset(range(1, 100))
_ZONE_REGISTER_NAME = re.compile(r"^(?:Z|Hc)\d+", re.IGNORECASE)


# True when a live discovery (scan rows present) shows no zone controller: no zone or heating circuit node and no
# `Z<N>*`/`Hc<N>*` register on any circuit. Issue #282: a boiler with an E7C room unit kept the Zone 1 rows of an
# earlier release for ever, because only a controller can declare a zone unused and there was none.
def zone_controller_absent(graph: DeviceGraph) -> bool:
    if not graph.nodes or not graph.scan_identities:
        return False
    if any(node.zone_circuits or node.device_type == DeviceType.ZONE for node in graph.nodes.values()):
        return False
    # An `ERR:` answer for a zone register still says the controller is there.
    keys = (*graph.raw_registers, *graph.placeholder_registers, *graph.error_registers)
    return not any(_ZONE_REGISTER_NAME.match(key.partition(".")[2]) for key in keys)


# Map each valid zone to its single owning circuit; a zone claimed by two circuits belongs to none.
# The coordinator and the entity factory share this so a zone-based decision cannot drift between them.
def valid_zone_owners(graph: DeviceGraph) -> dict[str, str]:
    owners: dict[str, set[str]] = {}
    for node in graph.nodes.values():
        for zone in node.zone_circuits:
            if zone_is_valid(graph, node.circuit, zone):
                owners.setdefault(zone, set()).add(node.circuit)
    return {zone: next(iter(circuits)) for zone, circuits in owners.items() if len(circuits) == 1}

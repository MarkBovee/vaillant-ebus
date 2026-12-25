"""Register metadata for broadcast, vwz and v32 boiler registers."""

from __future__ import annotations

from collections.abc import Iterable

from .models import RegisterMeta

# Status07 bits without a known meaning, with the display label of each (field name -> label).
_STATUS07_UNKNOWN_BITS: dict[str, str] = {
    **{f"display_b{bit}": f"Display Bit {bit}" for bit in (1, 3, 4, 7)},
    **{f"heatermain_b{bit}": f"Main Heater Bit {bit}" for bit in (0, 2, 6)},
    "heaterbackup_b0": "Backup Heater Bit 0",
    "heaterbackup_b1_error": "Backup Heater Error",
    "heaterbackup_b2": "Backup Heater Bit 2",
    "heaterbackup_b3_heating": "Backup Heater Heating",
    "heaterbackup_b4_cooling": "Backup Heater Cooling",
    "heaterbackup_b5_pressureloss": "Backup Heater Pressure Loss",
    "heaterbackup_b6": "Backup Heater Bit 6",
    "heaterbackup_b7_warmwater": "Backup Heater Warm Water",
}


# Temperature metadata for the numbered sensor inputs of a VR 70 / VR 71 sensor message (field `s1` -> "Sensor S1").
# An unconnected input reads `-`, so its entity is unknown and starts disabled through the usual no-data rule.
def _sensor_input_fields(register: str, inputs: Iterable[int | str], enabled: bool = True) -> dict[str, RegisterMeta]:
    return {
        f"{register}.s{str(sensor).lower()}": RegisterMeta(
            friendly_name=f"Sensor S{sensor} Temperature",
            icon="mdi:thermometer",
            device_class="temperature",
            unit="°C",
            state_class="measurement",
            enabled=enabled,
        )
        for sensor in inputs
    }


SYSTEM_AND_OTHER_REGISTERS: dict[str, RegisterMeta] = {
    # geoTHERM (`08.ehp.csv`, issue #318): units and scales from the upstream templates.
    "ehp.FlowTemp": RegisterMeta(friendly_name="Flow Temperature", device_class="temperature", unit="°C"),
    "ehp.SourceTempInput": RegisterMeta(friendly_name="Source Temp Input", device_class="temperature", unit="°C"),
    "ehp.YieldTotal": RegisterMeta(
        friendly_name="Environment Energy", device_class="energy", unit="kWh", state_class="total_increasing"
    ),
    "ehp.ActualEnvironmentPower": RegisterMeta(
        friendly_name="Environment Power", device_class="power", unit="kW", state_class="measurement"
    ),
    "ehp.ActualEnvironmentPowerFine": RegisterMeta(
        friendly_name="Environment Power (High Resolution)",
        device_class="power",
        unit="kW",
        state_class="measurement",
    ),
    # Broadcast (System)
    "Broadcast.Outsidetemp": RegisterMeta(
        friendly_name="Outside Temperature",
        device_class="temperature",
        unit="°C",
    ),
    "Broadcast.Vdatetime": RegisterMeta(
        friendly_name="Date/Time",
        icon="mdi:clock",
        entity_category="diagnostic",
    ),
    "Broadcast.Datetime": RegisterMeta(
        friendly_name="Date/Time (alt)",
        icon="mdi:clock",
        entity_category="diagnostic",
    ),
    "Broadcast.Error": RegisterMeta(
        friendly_name="System Error",
        icon="mdi:alert",
        entity_category="diagnostic",
    ),
    "Broadcast.HwcStatus": RegisterMeta(
        friendly_name="DHW Status",
        entity_type="binary_sensor",
        entity_category="diagnostic",
    ),
    "Broadcast.WaterPressure": RegisterMeta(
        friendly_name="Water Pressure",
        device_class="pressure",
        unit="bar",
    ),
    "Broadcast.FlowTemp": RegisterMeta(
        friendly_name="Flow Temperature",
        device_class="temperature",
        unit="°C",
    ),
    # vwz (Valve) — test registers, disabled
    "vwz.TestHwcTemp": RegisterMeta(
        friendly_name="DHW Temperature (test)",
        device_class="temperature",
        unit="°C",
        entity_category="diagnostic",
        enabled=False,
    ),
    "vwz.TestOutdoorTemp": RegisterMeta(
        friendly_name="Outdoor Temperature (test)",
        device_class="temperature",
        unit="°C",
        entity_category="diagnostic",
        enabled=False,
    ),
    "vwz.TestThreeWayValve": RegisterMeta(
        friendly_name="Three-Way Valve (test)",
        entity_category="diagnostic",
        enabled=False,
    ),
    # v32 (recoVAIR ventilation) — from szflo's dump, discussion #31
    "v32.ExhaustAirHumidity": RegisterMeta(
        friendly_name="Exhaust Air Humidity",
        icon="mdi:water-percent",
        unit="%",
    ),
    "v32.SupplyAirTemp": RegisterMeta(
        friendly_name="Supply Air Temperature",
        device_class="temperature",
        unit="°C",
        state_class="measurement",
        entity_type="sensor",
    ),
    "v32.ExhaustAirTemp": RegisterMeta(
        friendly_name="Exhaust Air Temperature",
        device_class="temperature",
        unit="°C",
        state_class="measurement",
        entity_type="sensor",
    ),
    "v32.OutsideAirTemp": RegisterMeta(
        friendly_name="Outside Air Temperature (Ventilation)",
        device_class="temperature",
        unit="°C",
        state_class="measurement",
        entity_type="sensor",
    ),
    # Only recoVAIR units list `ExitAirTemp`; probing it from the map would read it on every poll on every V32 coupler
    # whose bus does not have it (for example the boiler-only `v32_boiler_discovery` capture).
    "v32.ExitAirTemp": RegisterMeta(
        friendly_name="Discharge Air Temperature",
        device_class="temperature",
        unit="°C",
        state_class="measurement",
        entity_type="sensor",
        fallback_read=False,
    ),
    **{
        f"v32.{name}.sensor": RegisterMeta(
            friendly_name=f"{label} Sensor Status",
            entity_category="diagnostic",
            entity_type="sensor",
        )
        for name, label in (
            ("OutsideAirTemp", "Outside Air Temperature (Ventilation)"),
            ("SupplyAirTemp", "Supply Air Temperature"),
            ("ExhaustAirTemp", "Exhaust Air Temperature"),
            ("ExitAirTemp", "Discharge Air Temperature"),
        )
    },
    "v32.VentilationLevelDay": RegisterMeta(
        friendly_name="Ventilation Level Day",
        icon="mdi:fan",
    ),
    "v32.VentilationLevelNight": RegisterMeta(
        friendly_name="Ventilation Level Night",
        icon="mdi:fan",
    ),
    "v32.BypassPosition": RegisterMeta(
        friendly_name="Bypass Position",
        icon="mdi:valve",
        unit="%",
    ),
    "v32.YieldMonth": RegisterMeta(
        friendly_name="Yield Month",
        device_class="energy",
        unit="kWh",
    ),
    "v32.YieldToday": RegisterMeta(
        friendly_name="Yield Today",
        device_class="energy",
        unit="kWh",
    ),
    "v32.YieldYear": RegisterMeta(
        friendly_name="Yield Year",
        device_class="energy",
        unit="kWh",
        state_class="total_increasing",
    ),
    "v32.YieldTotal": RegisterMeta(
        friendly_name="Yield Total",
        device_class="energy",
        unit="kWh",
        state_class="total_increasing",
    ),
    "v32.MinAirHumidity": RegisterMeta(
        friendly_name="Min Air Humidity",
        icon="mdi:water-percent",
        unit="%",
        entity_category="diagnostic",
    ),
    "v32.MaxAirHumidity": RegisterMeta(
        friendly_name="Max Air Humidity",
        icon="mdi:water-percent",
        unit="%",
        entity_category="diagnostic",
    ),
    # v32 gas boiler (ecoTEC plus via VR32 board, bai.308523.inc) — from the
    # community discovery dump in issue #83. Layouts follow the upstream
    # tempsensor/tempmirrorsensor/presssensor models.
    "v32.ReturnTemp": RegisterMeta(
        friendly_name="Return Temperature",
        device_class="temperature",
        unit="°C",
    ),
    "v32.StorageTemp": RegisterMeta(
        friendly_name="Storage Temperature",
        device_class="temperature",
        unit="°C",
    ),
    "v32.StorageTempDesired": RegisterMeta(
        friendly_name="Storage Temperature Desired",
        device_class="temperature",
        unit="°C",
    ),
    "v32.FlowTempDesired": RegisterMeta(
        friendly_name="Flow Temperature Desired",
        device_class="temperature",
        unit="°C",
    ),
    "v32.FlowTempMax": RegisterMeta(
        friendly_name="Maximum Flow Temperature",
        device_class="temperature",
        unit="°C",
    ),
    "v32.ReturnTempMax": RegisterMeta(
        friendly_name="Maximum Return Temperature",
        device_class="temperature",
        unit="°C",
    ),
    "v32.FanHours": RegisterMeta(
        friendly_name="Fan Hours",
        device_class="duration",
        unit="h",
        state_class="total_increasing",
    ),
    "v32.HcHours": RegisterMeta(
        friendly_name="Heating Hours",
        device_class="duration",
        unit="h",
        state_class="total_increasing",
    ),
    "v32.HwcHours": RegisterMeta(
        friendly_name="Hot Water Hours",
        device_class="duration",
        unit="h",
        state_class="total_increasing",
    ),
    "v32.PumpHours": RegisterMeta(
        friendly_name="Pump Hours",
        device_class="duration",
        unit="h",
        state_class="total_increasing",
    ),
    "v32.StorageLoadPumpHours": RegisterMeta(
        friendly_name="Storage Load Pump Hours",
        device_class="duration",
        unit="h",
        state_class="total_increasing",
    ),
    "v32.HoursTillService": RegisterMeta(
        friendly_name="Hours Until Service",
        device_class="duration",
        unit="h",
    ),
    "v32.PumpPower": RegisterMeta(
        friendly_name="Pump Power",
        device_class="power",
        unit="W",
    ),
    # Faulty-sensor registers: the physical sensors are absent on this system
    # (sensor status "circuit"/"cutoff"), so they stay disabled by default and
    # the fault values are filtered as no-data.
    "v32.HwcTemp": RegisterMeta(
        friendly_name="Hot Water Temperature",
        device_class="temperature",
        unit="°C",
        enabled=False,
    ),
    "v32.OutdoorstempSensor": RegisterMeta(
        friendly_name="Outside Temperature Sensor",
        device_class="temperature",
        unit="°C",
        enabled=False,
    ),
    "v32.Maintenancedata_HwcTempMax": RegisterMeta(
        friendly_name="Max Hot Water Temperature (Maintenance)",
        device_class="temperature",
        unit="°C",
        entity_category="diagnostic",
        enabled=False,
    ),
    # v32.Status02 fields (hcmode.inc B511). Names follow the CSV comment
    # ("Betriebsart/Maximaltemperatur/ReglerCurrentTEMP/..."); the reporter was
    # asked to confirm their meaning live (issue #83).
    "v32.Status02.hwcmode": RegisterMeta(
        friendly_name="Operating Mode",
        entity_category="diagnostic",
    ),
    "v32.Status02.temp0": RegisterMeta(
        friendly_name="Max Temperature",
        device_class="temperature",
        unit="°C",
        entity_category="diagnostic",
    ),
    "v32.Status02.temp1": RegisterMeta(
        friendly_name="Current Temperature",
        device_class="temperature",
        unit="°C",
        entity_category="diagnostic",
    ),
    "v32.Status02.temp0_1": RegisterMeta(
        friendly_name="Max Temperature 2",
        device_class="temperature",
        unit="°C",
        entity_category="diagnostic",
    ),
    "v32.Status02.temp1_1": RegisterMeta(
        friendly_name="Current Temperature 2",
        device_class="temperature",
        unit="°C",
        entity_category="diagnostic",
    ),
    "vr_71.SetActorState": RegisterMeta(
        friendly_name="Mixer Actuator State",
        icon="mdi:tune-variant",
        entity_category="diagnostic",
    ),
    "vr_71.Mc1Operation": RegisterMeta(
        friendly_name="Mixing Circuit 1",
        icon="mdi:water-pump",
        entity_category="diagnostic",
    ),
    "vr_71.Mc2Operation": RegisterMeta(
        friendly_name="Mixing Circuit 2",
        icon="mdi:water-pump",
        entity_category="diagnostic",
    ),
    "vr_71.Mc3Operation": RegisterMeta(
        friendly_name="Mixing Circuit 3",
        icon="mdi:water-pump",
        entity_category="diagnostic",
    ),
    # The combined text of the sensor messages only shows with a YAML `enabled: true`; each input is a field below.
    "vr_71.SensorData1": RegisterMeta(
        friendly_name="Mixer Sensors 1-7",
        icon="mdi:thermometer",
        entity_category="diagnostic",
    ),
    "vr_71.SensorData2": RegisterMeta(
        friendly_name="Mixer Sensors 8-12",
        icon="mdi:thermometer",
        entity_category="diagnostic",
    ),
    **_sensor_input_fields("vr_70.SensorData", range(1, 7)),
    **_sensor_input_fields("vr_71.SensorData1", range(1, 8)),
    **_sensor_input_fields("vr_71.SensorData2", range(8, 12)),
    # s12 and Sx read 0.00 and 8.00 in every capture, also without a sensor; they stay off until a user proves them.
    **_sensor_input_fields("vr_71.SensorData2", (12, "x"), enabled=False),
    "vr_71.Currenterror": RegisterMeta(
        friendly_name="Error",
        icon="mdi:alert",
        entity_category="diagnostic",
    ),
    # Issue #318: the hot water values of the geoTHERM, one per field. The names follow what the reporter reads on the
    # unit: the first value is the maximum (not shown there), the third the current temperature, the last the setpoint.
    "hwc.Status.temp": RegisterMeta(
        friendly_name="Maximum Temperature",
        enabled=False,
        entity_category="diagnostic",
        unit="°C",
        device_class="temperature",
        state_class="measurement",
        fallback_read=False,
    ),
    "hwc.Status.onoff": RegisterMeta(
        friendly_name="Status",
        icon="mdi:water-boiler",
        fallback_read=False,
    ),
    "hwc.Status.temp_1": RegisterMeta(
        friendly_name="Current Temperature",
        unit="°C",
        device_class="temperature",
        state_class="measurement",
        fallback_read=False,
    ),
    "hwc.Status.temp_2": RegisterMeta(
        friendly_name="Desired Temperature",
        unit="°C",
        device_class="temperature",
        state_class="measurement",
        fallback_read=False,
    ),
    "hwc.Mode.temp": RegisterMeta(
        friendly_name="Mode Temperature",
        unit="°C",
        device_class="temperature",
        state_class="measurement",
        fallback_read=False,
    ),
    "hwc.Mode.hwcmode": RegisterMeta(
        entity_type="sensor",
        friendly_name="Operating Mode",
        icon="mdi:water-boiler",
        fallback_read=False,
    ),
    "hwc.Mode.hwcmode_1": RegisterMeta(
        entity_type="sensor",
        friendly_name="Operating Mode 2",
        icon="mdi:water-boiler",
        enabled=False,
        entity_category="diagnostic",
        fallback_read=False,
    ),
    "hwc.Mode.mctype": RegisterMeta(
        entity_type="sensor",
        friendly_name="Circuit Type",
        icon="mdi:pipe",
        enabled=False,
        entity_category="diagnostic",
        fallback_read=False,
    ),
    "hwc.Mode.hex": RegisterMeta(
        entity_type="sensor",
        friendly_name="Mode Raw Byte",
        icon="mdi:code-braces",
        enabled=False,
        entity_category="diagnostic",
        fallback_read=False,
    ),
    "hwc.Mode.daynight": RegisterMeta(
        entity_type="sensor",
        friendly_name="Day Night Mode",
        icon="mdi:theme-light-dark",
        fallback_read=False,
    ),
    "vr_71.Errorhistory": RegisterMeta(
        friendly_name="Error History",
        icon="mdi:history",
        entity_category="diagnostic",
        # Needs a master `index` field; a parameterless `read` fails with "end of input reached" (issue #182).
        fallback_read=False,
    ),
    # The combined text repeats every field below and changes with each poll; off by default like the hydraulic
    # station status (1.10.4). The message only decodes since 1.13.1 (a misaligned define was refused before).
    "hmu.Status07": RegisterMeta(
        friendly_name="Display Status",
        icon="mdi:information",
        entity_category="diagnostic",
        enabled=False,
    ),
    # A percentage of the compressor's range, not watts, so it carries no `power` device class.
    "hmu.Status07.power": RegisterMeta(
        friendly_name="Display Compressor Power", icon="mdi:speedometer", unit="%", state_class="measurement"
    ),
    "hmu.Status07.dailyenvyield": RegisterMeta(
        friendly_name="Display Environmental Yield Today", device_class="energy", unit="kWh"
    ),
    "hmu.Status07.display_b5_noisereduction": RegisterMeta(
        friendly_name="Quiet Mode", entity_type="binary_sensor", icon="mdi:volume-off"
    ),
    "hmu.Status07.display_b0_heaterenabled": RegisterMeta(
        friendly_name="Main Heater Enabled", entity_type="binary_sensor"
    ),
    "hmu.Status07.display_b2_backupheater": RegisterMeta(
        friendly_name="Backup Heater Active", entity_type="binary_sensor"
    ),
    "hmu.Status07.display_b6_dhwecomode": RegisterMeta(friendly_name="DHW Eco Mode", entity_type="binary_sensor"),
    "hmu.Status07.heatermain_b1_error": RegisterMeta(
        friendly_name="Comfort Protection Error", entity_type="binary_sensor", entity_category="diagnostic"
    ),
    "hmu.Status07.heatermain_b3_heating": RegisterMeta(friendly_name="Heating Active", entity_type="binary_sensor"),
    "hmu.Status07.heatermain_b4_cooling": RegisterMeta(friendly_name="Cooling Active", entity_type="binary_sensor"),
    "hmu.Status07.heatermain_b5_pressureloss": RegisterMeta(
        friendly_name="Pressure Loss", entity_type="binary_sensor", entity_category="diagnostic"
    ),
    "hmu.Status07.heatermain_b7_warmwater": RegisterMeta(friendly_name="DHW Active", entity_type="binary_sensor"),
    "hmu.Status07.displaypressure": RegisterMeta(
        friendly_name="Display System Pressure", device_class="pressure", unit="bar"
    ),
    # Status07 bits whose meaning is unknown. Without an explicit type a bit without a value classified as `sensor`
    # and with a value as `binary_sensor`, so each bit appeared twice, named only "Status07". They stay off by default.
    **{
        f"hmu.Status07.{field}": RegisterMeta(
            friendly_name=f"Display Status {label}",
            entity_type="binary_sensor",
            entity_category="diagnostic",
            enabled=False,
        )
        for field, label in _STATUS07_UNKNOWN_BITS.items()
    },
}


# A temperature setting or reading of the E7C room controller: ebusd's `15.e7c.csv` types each one `temp` (degC).
def _e7c_temperature(friendly_name: str, *, measurement: bool = False, diagnostic: bool = False) -> RegisterMeta:
    return RegisterMeta(
        friendly_name=friendly_name,
        icon="mdi:thermometer",
        device_class="temperature",
        unit="°C",
        state_class="measurement" if measurement else "",
        entity_category="diagnostic" if diagnostic else "",
    )


# E7C room controller (scan `E7C00`, address 0x15) on a boiler without a system controller (issue #281).
# Without these rows every value was a plain number without unit, and `RoomTemp` (`tempsensor`: `21.75;ok`) had no
# entity at all because an unmapped multi-field value is never exposed. `RoomTemp` is the sensor's raw reading; the
# controller applies `RoomTempCorrFact` and `RoomTempCorr` and shows the result as `DisplayedRoomTemp` (0.5 steps).
E7C_ROOM_CONTROLLER_REGISTERS: dict[str, RegisterMeta] = {
    "e7c.RoomTemp": _e7c_temperature("Room Temperature (Uncorrected)", measurement=True),
    "e7c.DisplayedRoomTemp": _e7c_temperature("Room Temperature", measurement=True),
    "e7c.HeatingTempSet": _e7c_temperature("Heating Temperature Setpoint"),
    "e7c.HeatingOverrideTemp": _e7c_temperature("Heating Override Temperature"),
    "e7c.VacationTempSet": _e7c_temperature("Vacation Temperature"),
    "e7c.HeatingTemp1": _e7c_temperature("Heating Temperature 1"),
    "e7c.HeatingTemp2": _e7c_temperature("Heating Temperature 2"),
    "e7c.RoomTempMaxAllowed": _e7c_temperature("Maximum Room Temperature", diagnostic=True),
    "e7c.RoomTempCorr": _e7c_temperature("Room Temperature Correction", diagnostic=True),
    "e7c.RoomTempCorrFact": _e7c_temperature("Room Temperature Factory Correction", diagnostic=True),
    "e7c.HeatCurve": RegisterMeta(friendly_name="Heat Curve", icon="mdi:chart-bell-curve-cumulative"),
    "e7c.HeatingEnable": RegisterMeta(
        friendly_name="Heating Enabled", entity_type="binary_sensor", icon="mdi:radiator"
    ),
    "e7c.HeatingScheduleEnable": RegisterMeta(friendly_name="Heating Schedule", entity_type="binary_sensor"),
    "e7c.HeatingOverrideEnable": RegisterMeta(friendly_name="Heating Override", entity_type="binary_sensor"),
    "e7c.VacationEnable": RegisterMeta(friendly_name="Vacation", entity_type="binary_sensor"),
    "e7c.AutoHeatCurveRegulation": RegisterMeta(
        friendly_name="Automatic Heat Curve", entity_type="binary_sensor", entity_category="diagnostic"
    ),
    "e7c.RoomTempOptEnable": RegisterMeta(
        friendly_name="Room Temperature Influence", entity_type="binary_sensor", entity_category="diagnostic"
    ),
}

# Plain-`r` registers of the E7C that ebusd never polls (issue #281): without a re-read they keep their first value.
E7C_REREAD_REGISTERS = frozenset({name.partition(".")[2] for name in E7C_ROOM_CONTROLLER_REGISTERS})

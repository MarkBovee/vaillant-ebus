"""Water heater platform for domestic hot water."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.components.water_heater import WaterHeaterEntity, WaterHeaterEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_AWAY_DURATION, DEFAULT_AWAY_DURATION, DOMAIN
from .coordinator import VaillantCoordinator, dhw_heating_state, get_register_value
from .entity_naming import TranslatedNameMixin
from .temperature_compat import temperature_aliases_for

ZONE = "dhw"

# Old temperature names for Home Assistant versions before the native water heater temperature API (2026.11).
_WaterHeaterTemperatureAliases = temperature_aliases_for(WaterHeaterEntity)

EBUSD_TO_HA_OPMODE = {
    "off": "off",
    "auto": "auto",
    "day": "manual",
}

HA_TO_EBUSD_OPMODE = {v: k for k, v in EBUSD_TO_HA_OPMODE.items()}

OPERATION_MODES = ["off", "auto", "manual", "boost"]

DATE_FMT = "%d.%m.%Y"
HOLIDAY_RESET = "01.01.2015"
HOLIDAY_RESET_VALUES = frozenset(("01.01.2015", "01.01.2019"))
# Registers the water heater needs for temperature, operation and on/off. The holiday pair only adds away mode.
CORE_REGISTERS = ("HwcOpMode", "HwcStorageTemp", "HwcTempDesired", "HwcSFMode")
HOLIDAY_REGISTERS = ("HwcHolidayStartPeriod", "HwcHolidayEndPeriod")


# Look up a string value from coordinator ebusd data by register name
def _value(coordinator: VaillantCoordinator, register: str) -> str | None:
    circuit = coordinator.heating_circuit
    if circuit is None:
        return None
    return get_register_value(coordinator, circuit, register)


# Parse string value to float, return None on failure
def _float(value: str | None) -> float | None:
    try:
        return float(value) if value is not None else None
    except TypeError, ValueError:
        return None


# Create water heater entity from coordinator
async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: VaillantCoordinator = hass.data[DOMAIN][entry.entry_id]
    added = False

    # Add the water heater once the registers of its core features exist. Away mode is optional: some controller
    # configurations (the R91g community CSV, discussion #31) have system-wide holiday dates and no `HwcHoliday*`.
    def _ensure_entity() -> None:
        nonlocal added
        if added or not coordinator.discovery_ready:
            return
        if not all(coordinator.has_controller_register(register) for register in CORE_REGISTERS):
            return
        async_add_entities([EbusdWaterHeater(coordinator, entry)])
        added = True

    _ensure_entity()
    coordinator.register_post_discovery_callback(_ensure_entity)


class EbusdWaterHeater(
    TranslatedNameMixin, CoordinatorEntity[VaillantCoordinator], _WaterHeaterTemperatureAliases, WaterHeaterEntity
):
    _attr_has_entity_name = True
    # Selects the operation mode icons in `icons.json`.
    _attr_translation_key = "domestic_hot_water"
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_min_temp = 35
    _attr_max_temp = 70
    _attr_target_temperature_step = 1
    _attr_operation_list = OPERATION_MODES

    # Initialize water heater with unique ID and DHW device
    def __init__(self, coordinator: VaillantCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._set_entity_name("Domestic Hot Water", "water_heater")
        self._attr_unique_id = f"{entry.entry_id}_water_heater_dhw"
        self._attr_device_info = coordinator.get_device_info(ZONE)

    # Supported features: target temp, operation mode, on/off, and away mode only with both holiday registers
    @property
    def supported_features(self) -> WaterHeaterEntityFeature:
        features = (
            WaterHeaterEntityFeature.TARGET_TEMPERATURE
            | WaterHeaterEntityFeature.OPERATION_MODE
            | WaterHeaterEntityFeature.ON_OFF
        )
        if self._has_away_registers():
            features |= WaterHeaterEntityFeature.AWAY_MODE
        return features

    # True when the controller has both DHW holiday registers that away mode reads and writes.
    def _has_away_registers(self) -> bool:
        return all(self.coordinator.has_controller_register(register) for register in HOLIDAY_REGISTERS)

    # Refuse an away-mode change, before any write, on a controller without the DHW holiday registers.
    def _require_away_registers(self) -> None:
        if not self._has_away_registers():
            raise HomeAssistantError("Away mode is not available: the controller has no DHW holiday registers")

    # True when HwcHolidayStartPeriod/EndPeriod bracket today. A reset sentinel
    # is an explicit "not away" value, matching the DHW away switch; only
    # genuinely missing data is unknown.
    @property
    def is_away_mode_on(self) -> bool | None:
        if not self._has_away_registers():
            return None
        h_start = _value(self.coordinator, "HwcHolidayStartPeriod")
        h_end = _value(self.coordinator, "HwcHolidayEndPeriod")
        if not h_start or not h_end:
            return None
        if h_start in HOLIDAY_RESET_VALUES or h_end in HOLIDAY_RESET_VALUES:
            return False
        try:
            now = date.today()
            start = datetime.strptime(h_start, DATE_FMT).date()
            end = datetime.strptime(h_end, DATE_FMT).date()
            return start <= now <= end
        except ValueError:
            return None

    # Expose whether the heat pump is charging the cylinder as the `heating` attribute.
    # A water heater entity has no heating state of its own (issue #191); the attribute shares the derivation of
    # the "DHW Heating" binary sensor. It is left out without a usable status, because
    # "not heating" would be a claim the data does not support.
    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        heating = dhw_heating_state(self.coordinator)
        return None if heating is None else {"heating": heating}

    # Current DHW storage temperature from HwcStorageTemp
    @property
    def native_current_temperature(self) -> float | None:
        return _float(_value(self.coordinator, "HwcStorageTemp"))

    # Target temperature from HwcTempDesired, filtered to valid range
    @property
    def native_target_temperature(self) -> float | None:
        value = _float(_value(self.coordinator, "HwcTempDesired"))
        return value if value is not None and 30 <= value <= 70 else None

    # Current operation mode: off/auto/manual/boost (boost from desired DHW
    # boost state, falling back to HwcSFMode on first load)
    @property
    def current_operation(self) -> str | None:
        desired = self.coordinator.dhw_boost_desired
        if desired is True:
            return "boost"
        sf = (_value(self.coordinator, "HwcSFMode") or "").lower()
        if desired is None and sf == "load":
            return "boost"
        operation = (_value(self.coordinator, "HwcOpMode") or "").lower()
        return EBUSD_TO_HA_OPMODE.get(operation)

    # Available while the coordinator's last update succeeded.
    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success

    # Set DHW target temperature via HwcTempDesired
    async def async_set_temperature(self, **kwargs: Any) -> None:
        value = kwargs.get(ATTR_TEMPERATURE)
        if value is not None:
            await self._write("HwcTempDesired", str(value))

    # Switch DHW operation mode: auto/manual/off/boost
    async def async_set_operation_mode(self, operation_mode: str) -> None:
        if operation_mode not in OPERATION_MODES:
            raise ValueError(f"Unsupported DHW operation: {operation_mode}")
        ckt = self.coordinator.heating_circuit
        if ckt is None:
            return
        if operation_mode == "boost":
            if await self.coordinator.async_write_registers(
                [(ckt, "HwcSFMode", "load")], strict_verify=False, refresh=False
            ):
                self.coordinator.dhw_boost_desired = True
                self.coordinator.async_update_listeners()
                await self.coordinator.async_request_refresh()
        else:
            ebusd_mode = HA_TO_EBUSD_OPMODE.get(operation_mode, operation_mode)
            # The device accepts these writes independently. Record that Boost
            # stopped as soon as its own command succeeds, even if mode write fails.
            if await self.coordinator.async_write_register(
                ckt, "HwcSFMode", "auto", strict_verify=False, refresh=False
            ):
                self.coordinator.dhw_boost_desired = False
                self.coordinator.async_update_listeners()
                await self.coordinator.async_request_refresh()
                await self.coordinator.async_write_register(ckt, "HwcOpMode", ebusd_mode, strict_verify=False)

    # Turn DHW on by setting operation mode to auto
    async def async_turn_on(self) -> None:
        await self.async_set_operation_mode("auto")

    # Turn DHW off
    async def async_turn_off(self) -> None:
        await self.async_set_operation_mode("off")

    # Enable away mode by setting holiday period from today to end date
    async def async_turn_away_mode_on(self) -> None:
        self._require_away_registers()
        circuit = self.coordinator.heating_circuit
        if circuit is None:
            return
        today = date.today().strftime(DATE_FMT)
        away_duration = self.coordinator._entry.options.get(CONF_AWAY_DURATION, DEFAULT_AWAY_DURATION)
        end = (date.today() + timedelta(days=away_duration)).strftime(DATE_FMT)
        await self.coordinator.async_write_registers(
            [
                (circuit, "HwcHolidayStartPeriod", today),
                (circuit, "HwcHolidayEndPeriod", end),
            ]
        )

    # Disable away mode by resetting holiday dates to unset
    async def async_turn_away_mode_off(self) -> None:
        self._require_away_registers()
        circuit = self.coordinator.heating_circuit
        if circuit is None:
            return
        await self.coordinator.async_write_registers(
            [
                (circuit, "HwcHolidayStartPeriod", HOLIDAY_RESET),
                (circuit, "HwcHolidayEndPeriod", HOLIDAY_RESET),
            ]
        )

    # Write value to a DHW register through the central write path
    async def _write(self, name: str, value: str) -> None:
        circuit = self.coordinator.heating_circuit
        if circuit is not None:
            await self.coordinator.async_write_register(circuit, name, value)

"""Sensor platform for Vaillant eBUS."""

from __future__ import annotations

import re

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .backend.entity_factory import EntityDescription
from .backend.models import derive_operating_state, is_no_error_answer
from .const import DOMAIN
from .coordinator import VaillantCoordinator, get_register_value
from .entity_naming import TranslatedNameMixin

# A plain ASCII integer from ebusd such as `8` or `-3` (issue #205); zero-padded codes like `0407` do not match.
_INTEGER_TEXT = re.compile(r"-?(?:0|[1-9][0-9]*)")


# Create sensor entities from coordinator entity descriptions
async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: VaillantCoordinator = hass.data[DOMAIN][entry.entry_id]

    # Build the sensor entities for the matching descriptions, skipping duplicate unique ids.
    def _build(descriptions: list[EntityDescription]) -> list[SensorEntity]:
        entities: list[SensorEntity] = []
        seen: set[str] = set()
        for desc in descriptions:
            if desc.entity_type not in ("sensor", ""):
                continue
            uid = f"{entry.entry_id}_{desc.unique_id}"
            if uid not in seen:
                entities.append(EbusdSensor(coordinator, desc, uid, entry))
                seen.add(uid)
        return entities

    async_add_entities(_build(coordinator.entities))
    coordinator.register_entity_adder("sensor", lambda descriptions: async_add_entities(_build(descriptions)))

    # The Energy Manager State is derived, not a register read. Create it for a
    # discovered heat pump only, so boiler-only buses never grow a phantom
    # entity. It reports `unavailable` until a status field carries data.
    energy_added = False

    # Add the derived energy-state sensor once a heat-pump owner is discovered.
    # First refresh can finish before background discovery identifies the heat pump.
    def _ensure_energy_state() -> None:
        nonlocal energy_added
        heat_pump_circuit = coordinator.heat_pump_circuit
        if energy_added or not coordinator.discovery_ready or heat_pump_circuit is None:
            return
        async_add_entities([EbusdEnergyManagerState(coordinator, entry, heat_pump_circuit)])
        energy_added = True

    _ensure_energy_state()
    coordinator.register_post_discovery_callback(_ensure_energy_state)


class EbusdEnergyManagerState(TranslatedNameMixin, CoordinatorEntity[VaillantCoordinator], SensorEntity):
    """Derived operating state: Heating / DHW / Cooling / Standby / Defrost."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:heat-pump-outline"

    # Attach the energy manager state sensor to the heat pump device and remember its circuit as the fallback.
    def __init__(
        self,
        coordinator: VaillantCoordinator,
        entry: ConfigEntry,
        heat_pump_circuit: str,
    ) -> None:
        super().__init__(coordinator)
        self._set_entity_name("Energy Manager State", "sensor")
        self._attr_unique_id = f"{entry.entry_id}_energy_manager_state"
        self._attr_device_info = coordinator.get_device_info(heat_pump_circuit)
        self._fallback_circuit = heat_pump_circuit

    # Operating state derived from the heat pump circuit. The circuit is resolved again on every call, so late discovery
    # or a renamed circuit keeps the sensor on the device that reports the status.
    def _state(self) -> str | None:
        circuit = self.coordinator.heat_pump_circuit or self._fallback_circuit
        data = (self.coordinator.data or {}).get("ebusd", {})
        return derive_operating_state(data, circuit)

    # The derived operating state.
    @property
    def native_value(self) -> str | None:
        return self._state()

    # Available when the last update succeeded and an operating state could be derived.
    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success and self._state() is not None


class EbusdSensor(TranslatedNameMixin, CoordinatorEntity[VaillantCoordinator], SensorEntity, RestoreEntity):
    # Initialize sensor entity from entity description
    def __init__(
        self,
        coordinator: VaillantCoordinator,
        desc: EntityDescription,
        unique_id: str,
        entry: ConfigEntry,
    ) -> None:
        super().__init__(coordinator)
        self._desc = desc
        self._attr_unique_id = unique_id
        self._attr_has_entity_name = True
        self._attr_entity_registry_enabled_default = desc.enabled_by_default
        self._attr_device_info = coordinator.get_device_info(desc.device_circuit)
        self._set_entity_name(desc.meta.friendly_name or desc.name, "sensor")
        if desc.meta.device_class:
            self._attr_device_class = desc.meta.device_class
        if desc.meta.state_class:
            self._attr_state_class = desc.meta.state_class
        if desc.meta.unit:
            self._attr_native_unit_of_measurement = desc.meta.unit
        # The controller calculates this target, so ebusd shows it with many decimals (issue #260).
        if desc.name.casefold().endswith("flowtempdesired"):
            self._attr_suggested_display_precision = 1
        if desc.meta.icon:
            self._attr_icon = desc.meta.icon
        if desc.meta.entity_category:
            cat = desc.meta.entity_category
            self._attr_entity_category = EntityCategory(cat) if cat != "config" else None

    # The register value for the sensor; None (unknown) when there is no live data, so a register that stops being read
    # cannot freeze the entity on its last value.
    @property
    def native_value(self) -> float | str | None:
        raw = (
            self.coordinator.temporary_register_value(self._desc.circuit, self._desc.name)
            if self._desc.temporary
            else get_register_value(self.coordinator, self._desc.circuit, self._desc.name, self._desc.field)
        )
        # Every slot of an error register empty, in whatever form the device answers, is `none` (issue #267).
        if is_no_error_answer(self._desc.name, raw):
            return "none"
        # `-:-:-` and `-.-.-` are an empty clock and date field (`hmu.DateTime` without a radio signal).
        if raw is None or raw in ("-", "-:-:-", "-.-.-", "empty", "") or (raw and "no data stored" in raw):
            # No live register data: report unknown rather than a stale cached
            # value, so a register that stops being read (e.g. a dead circuit
            # after a resolution change) cannot freeze the entity on its last
            # value. Do not conflate this with an idle register's "no data
            # stored" sentinel, which also yields None here.
            return None
        # A raw value the metadata labels (an error code's `-1` = no error) shows as that label.
        labels = self._desc.meta.value_labels
        if labels and raw.strip() in labels:
            return labels[raw.strip()]
        # Numeric registers become floats; unitless text registers (status
        # codes) keep their raw string so the UI still shows something useful.
        val: float | str | None
        # Issue #205 - a sensor without unit or state class is shown as text, so ebusd's `8` must not become `8.0`
        # (Hydraulic Scheme). Measurements keep the float so their statistics do not change type.
        if self._shows_as_text() and _INTEGER_TEXT.fullmatch(raw):
            return str(int(raw))
        try:
            val = float(raw)
        except ValueError, TypeError:
            if getattr(self, "_attr_native_unit_of_measurement", None):
                val = None
            else:
                val = str(raw) if raw else None
        if isinstance(val, float):
            divisor = self._desc.meta.divisor
            if divisor:
                val = val / divisor
        return val

    # True when Home Assistant shows this sensor's state as plain text: no unit, state class, device class or divisor.
    def _shows_as_text(self) -> bool:
        meta = self._desc.meta
        return not (meta.unit or meta.state_class or meta.device_class or meta.divisor)

    # Available while coordinator updates succeed. A missing register key shows as unknown (native_value None) without
    # flipping availability, so idle 'no data stored' registers do not flicker.
    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success

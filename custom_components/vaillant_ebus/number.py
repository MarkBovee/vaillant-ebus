"""Number platform for Vaillant EBUS."""

from __future__ import annotations

import logging

from homeassistant.components.number import NumberEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .backend.entity_factory import EntityDescription
from .const import DOMAIN
from .coordinator import VaillantCoordinator, get_register_value
from .entity_naming import TranslatedNameMixin

_LOGGER = logging.getLogger(__name__)


# Create number entities from coordinator entity descriptions
async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: VaillantCoordinator = hass.data[DOMAIN][entry.entry_id]

    # Build the number entities for the matching descriptions, skipping duplicate unique ids.
    def _build(descriptions: list[EntityDescription]) -> list[NumberEntity]:
        entities: list[NumberEntity] = []
        seen: set[str] = set()
        for desc in descriptions:
            if desc.entity_type != "number":
                continue
            uid = f"{entry.entry_id}_{desc.unique_id}"
            if uid in seen:
                continue
            seen.add(uid)
            entities.append(EbusdNumber(coordinator, desc, uid, entry))
        return entities

    async_add_entities(_build(coordinator.entities))
    coordinator.register_entity_adder("number", lambda descriptions: async_add_entities(_build(descriptions)))


class EbusdNumber(TranslatedNameMixin, CoordinatorEntity[VaillantCoordinator], NumberEntity):
    # Initialize number entity from entity description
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
        self._set_entity_name(desc.meta.friendly_name or desc.name, "number")
        self._attr_native_min_value = desc.meta.min_value or 0
        self._attr_native_max_value = desc.meta.max_value or 100
        self._attr_native_step = desc.meta.step or 1
        if desc.meta.unit:
            self._attr_native_unit_of_measurement = desc.meta.unit
        if desc.meta.icon:
            self._attr_icon = desc.meta.icon

    # The register value as a float; None when the register is missing or not numeric.
    @property
    def native_value(self) -> float | None:
        raw = get_register_value(self.coordinator, self._desc.circuit, self._desc.name, self._desc.field)
        if raw is None:
            return None
        try:
            return float(raw)
        except ValueError, TypeError:
            return None

    # Write value to ebusd and trigger refresh
    async def async_set_native_value(self, value: float) -> None:
        if value < self._attr_native_min_value or value > self._attr_native_max_value:
            raise ValueError(f"Value {value} not in [{self._attr_native_min_value}, {self._attr_native_max_value}]")
        if not self.coordinator.ebus:
            return
        ok = await self.coordinator.async_write_register(self._desc.circuit, self._desc.name, str(value))
        if not ok:
            _LOGGER.warning("Write failed for %s", self._desc.key)

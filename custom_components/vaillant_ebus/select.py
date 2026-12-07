"""Select platform for Vaillant EBUS."""

from __future__ import annotations

import logging

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .backend.entity_factory import EntityDescription
from .backend.models import is_no_data_value
from .const import DOMAIN
from .coordinator import VaillantCoordinator, get_register_value
from .entity_naming import TranslatedNameMixin

_LOGGER = logging.getLogger(__name__)


# Create select entities from coordinator entity descriptions
async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: VaillantCoordinator = hass.data[DOMAIN][entry.entry_id]

    # Build the select entities for the matching descriptions, skipping duplicate unique ids.
    def _build(descriptions: list[EntityDescription]) -> list[SelectEntity]:
        entities: list[SelectEntity] = []
        seen: set[str] = set()
        for desc in descriptions:
            if desc.entity_type != "select":
                continue
            uid = f"{entry.entry_id}_{desc.unique_id}"
            if uid in seen:
                continue
            seen.add(uid)
            entities.append(EbusdSelect(coordinator, desc, uid, entry))
        return entities

    async_add_entities(_build(coordinator.entities))
    coordinator.register_entity_adder("select", lambda descriptions: async_add_entities(_build(descriptions)))


class EbusdSelect(TranslatedNameMixin, CoordinatorEntity[VaillantCoordinator], SelectEntity):
    # Initialize select entity from entity description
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
        self._set_entity_name(desc.meta.friendly_name or desc.name, "select")
        # Raw value to the text people see; a select without labels shows the raw values.
        self._labels = desc.meta.value_labels or {}
        self._attr_options = [self._labels.get(option, option) for option in desc.meta.options or []]
        if desc.meta.icon:
            self._attr_icon = desc.meta.icon

    # The selected option; an ebusd sentinel means unknown, because it is not a selectable option.
    @property
    def current_option(self) -> str | None:
        raw = get_register_value(self.coordinator, self._desc.circuit, self._desc.name, self._desc.field)
        if raw is None or is_no_data_value(str(raw)):
            return None
        return self._labels.get(str(raw), str(raw))

    # The value ebusd knows for a displayed option.
    def _raw_value(self, option: str) -> str:
        return next((raw for raw, label in self._labels.items() if label == option), option)

    # Write selected option to ebusd and trigger refresh
    async def async_select_option(self, option: str) -> None:
        if self._attr_options and option not in self._attr_options:
            raise ValueError(f"Option '{option}' not valid for {self._desc.key}. Valid options: {self._attr_options}")
        if not self.coordinator.ebus:
            return
        ok = await self.coordinator.async_write_register(self._desc.circuit, self._desc.name, self._raw_value(option))
        if not ok:
            _LOGGER.warning("Write failed for %s", self._desc.key)

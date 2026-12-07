"""Give an entity a translated name while its entity id stays English."""

from __future__ import annotations

import re
from typing import Any

from .backend.entity_names import translation_ref


class TranslatedNameMixin:
    """Name an entity from the translation files; list it before the Home Assistant base classes."""

    _english_name: str | None = None

    # Use the translation for a known English name of this platform. `_attr_name` must stay unset then, because it
    # wins over the translation. Any other name is shown as it is.
    def _set_entity_name(self, name: str, platform: str) -> None:
        ref = translation_ref(name, platform)
        if ref is None:
            self._attr_name = name
            return
        self._english_name = name
        self._attr_translation_key, self._attr_translation_placeholders = ref

    # Build new entity ids from the English name. Home Assistant would use the German name on a German system,
    # which breaks the `mypyllant` compatible ids and shared automations.
    @property
    def suggested_object_id(self) -> str | None:
        if self._english_name is not None:
            return self._english_name
        return super().suggested_object_id  # type: ignore[misc, no-any-return]

    # The name to show: the English text of a translated entity, or the plain name.
    @property
    def english_name(self) -> str | None:
        return self._english_name if self._english_name is not None else getattr(self, "_attr_name", None)

    # Fix the entity id before the entity is added: the English device name and the English entity name. Home Assistant
    # would take the translated names of a German system, so a new entity would get a German id. An entity that is
    # already in the registry keeps its id either way.
    def add_to_platform_start(self, hass: Any, platform: Any, parallel_updates: Any) -> None:
        super().add_to_platform_start(hass, platform, parallel_updates)  # type: ignore[misc]
        if getattr(self, "entity_id", None):
            return
        device = getattr(self, "_attr_device_info", None)
        device_name = _device_value(device, "name")
        name = self.english_name
        if device_name and name:
            self.entity_id = f"{platform.domain}.{_slug(f'{device_name} {name}')}"


# Read one value of a device info, which is a dict on older and a dataclass on newer Home Assistant versions.
def _device_value(device: Any, key: str) -> Any:
    if device is None:
        return None
    return device.get(key) if isinstance(device, dict) else getattr(device, key, None)


# Turn an English name into the object id part Home Assistant builds from it: lower case words joined by `_`.
def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")

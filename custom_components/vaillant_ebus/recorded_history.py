"""Which entities of a config entry Home Assistant keeps long-term statistics for.

The entity cleanup protects those rows. It lives apart from `cleanup`, which holds no Home Assistant imports.
"""

from __future__ import annotations

import logging
from functools import partial
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import get_metadata
from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)


# The entity ids of this entry that have long-term statistics. Empty without a recorder, because there is no history
# to protect then. None when the recorder cannot answer, so the caller refuses the cleanup instead of guessing.
async def async_history_entity_ids(hass: HomeAssistant, registry: Any, entry_id: str) -> set[str] | None:
    components = getattr(getattr(hass, "config", None), "components", ())
    if "recorder" not in components:
        return set()
    entity_ids = {entry.entity_id for entry in registry.entities.get_entries_for_config_entry_id(entry_id)}
    if not entity_ids:
        return set()
    try:
        metadata = await get_instance(hass).async_add_executor_job(
            partial(get_metadata, hass, statistic_ids=entity_ids)
        )
    except Exception:
        _LOGGER.warning("Could not read the recorder statistics; skipping the entity cleanup", exc_info=True)
        return None
    return set(metadata)

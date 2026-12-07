"""Relabel the stored unit of counters whose long-term statistics were recorded without one.

Home Assistant refuses to keep statistics when a sensor's unit changes from no unit to kWh, so the counter's
statistics stop. A one-time relabel of the recorder metadata restores them; the recorded values are not converted.
"""

from __future__ import annotations

import logging
from functools import partial

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import async_update_statistics_metadata, get_metadata
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry

from .backend.entity_factory import description_unique_id
from .const import DOMAIN
from .migration import UNIT_RELABELED_COUNTERS, statistics_needs_unit_relabel

_LOGGER = logging.getLogger(__name__)


# Look up the entity id of one counter of this config entry in the entity registry.
# Why: the statistic id is the entity id, which can differ per install, so it is resolved from the unique id.
def _counter_entity_id(hass: HomeAssistant, entry_id: str, circuit: str, name: str) -> str | None:
    unique_id = f"{entry_id}_{description_unique_id(circuit, name)}"
    return entity_registry.async_get(hass).async_get_entity_id("sensor", DOMAIN, unique_id)


# Relabel one counter when the recorder still stores its statistics without a unit.
# Why: the metadata read runs in the executor because the recorder reads its database.
async def _async_relabel_counter(
    hass: HomeAssistant, entry_id: str, circuit: str, name: str, unit: str, unit_class: str
) -> None:
    entity_id = _counter_entity_id(hass, entry_id, circuit, name)
    if entity_id is None:
        return
    metadata = await get_instance(hass).async_add_executor_job(partial(get_metadata, hass, statistic_ids={entity_id}))
    row = metadata.get(entity_id)
    if not statistics_needs_unit_relabel(row[1] if row is not None else None):
        return
    _LOGGER.info("Relabelling the stored unit of %s to %s", entity_id, unit)
    async_update_statistics_metadata(hass, entity_id, new_unit_class=unit_class, new_unit_of_measurement=unit)


# Relabel every counter in UNIT_RELABELED_COUNTERS for one config entry.
# Why: runs only when the recorder is loaded; without it there are no statistics to relabel.
async def async_relabel_unit_counters(hass: HomeAssistant, entry_id: str) -> None:
    if "recorder" not in hass.config.components:
        return
    for circuit, name, unit, unit_class in UNIT_RELABELED_COUNTERS:
        await _async_relabel_counter(hass, entry_id, circuit, name, unit, unit_class)

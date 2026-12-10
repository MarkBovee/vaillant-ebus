"""Tests for the one-time relabel of counter statistics recorded without a unit."""

from __future__ import annotations

import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from tests import _component_loader  # noqa: F401 — loads the shared modules once

MIGRATION = sys.modules["vaillant_ebus.migration"]
STATS = sys.modules["vaillant_ebus.statistics_unit"]
ENTRY_ID = "entry-1"
ENTITY_ID = "sensor.home_vaillant_sensocomfort_control_yieldtotal"
UNIQUE_ID = f"{ENTRY_ID}_ebusd_ctlv2_yieldtotal"


# Intent: a recorder row with no unit is relabelled only when the recorder wrote it.
# Why: a row from another source or one that already has a unit must never be rewritten.
@pytest.mark.parametrize(
    ("metadata", "expected"),
    [
        ({"source": "recorder", "unit_of_measurement": None}, True),
        ({"source": "recorder", "unit_of_measurement": "kWh"}, False),
        ({"source": "other", "unit_of_measurement": None}, False),
        (None, False),
    ],
)
def test_needs_relabel_only_for_recorder_rows_without_unit(metadata: dict | None, expected: bool) -> None:
    assert MIGRATION.statistics_needs_unit_relabel(metadata) is expected


# Intent: a counter whose statistics have no unit gets kWh and the energy unit class.
# Why: this is the exact state that suppressed long-term statistics for ctlv2 YieldTotal in 1.17.1 (issue #277).
async def test_relabels_counter_recorded_without_unit(monkeypatch: pytest.MonkeyPatch) -> None:
    hass, registry, get_metadata, update = _relabel_fixture(
        monkeypatch, {"source": "recorder", "unit_of_measurement": None}
    )

    await STATS.async_relabel_unit_counters(hass, ENTRY_ID)

    registry.async_get_entity_id.assert_any_call("sensor", STATS.DOMAIN, UNIQUE_ID)
    get_metadata.assert_called_once()
    update.assert_called_once_with(hass, ENTITY_ID, new_unit_class="energy", new_unit_of_measurement="kWh")


# Intent: statistics that already carry kWh are left alone on every later start.
# Why: the relabel is a one-time repair; a second write would rewrite metadata for nothing.
async def test_leaves_counter_that_already_has_kwh(monkeypatch: pytest.MonkeyPatch) -> None:
    hass, _registry, _get_metadata, update = _relabel_fixture(
        monkeypatch, {"source": "recorder", "unit_of_measurement": "kWh"}
    )

    await STATS.async_relabel_unit_counters(hass, ENTRY_ID)

    update.assert_not_called()


# Intent: a new install with no recorded statistics writes nothing.
# Why: there is nothing to relabel, and a write would create metadata the recorder does not expect.
async def test_skips_counter_without_statistics(monkeypatch: pytest.MonkeyPatch) -> None:
    hass, _registry, _get_metadata, update = _relabel_fixture(monkeypatch, None)

    await STATS.async_relabel_unit_counters(hass, ENTRY_ID)

    update.assert_not_called()


# Intent: without a registry entry for the counter, the relabel does not query the recorder.
# Why: the statistic id is the entity id, so no entity means there is no statistic to relabel.
async def test_skips_when_counter_entity_is_not_registered(monkeypatch: pytest.MonkeyPatch) -> None:
    hass, registry, get_metadata, update = _relabel_fixture(
        monkeypatch, {"source": "recorder", "unit_of_measurement": None}
    )
    registry.async_get_entity_id.side_effect = lambda *_args: None

    await STATS.async_relabel_unit_counters(hass, ENTRY_ID)

    get_metadata.assert_not_called()
    update.assert_not_called()


# Intent: with the recorder not loaded, the relabel does nothing.
# Why: without the recorder there are no statistics, and its API must not be called.
async def test_skips_without_recorder(monkeypatch: pytest.MonkeyPatch) -> None:
    hass, _registry, get_metadata, update = _relabel_fixture(
        monkeypatch, {"source": "recorder", "unit_of_measurement": None}
    )
    hass.config.components = set()

    await STATS.async_relabel_unit_counters(hass, ENTRY_ID)

    get_metadata.assert_not_called()
    update.assert_not_called()


# Intent: build a hass, a registry and recorder fakes for one counter; the metadata row is what the recorder holds.
# Why: the executor fake runs the real read function, so the relabel path is exercised, not only recorded.
def _relabel_fixture(
    monkeypatch: pytest.MonkeyPatch, metadata: dict | None, extra_entities: dict[str, str] | None = None
):
    hass = SimpleNamespace(config=SimpleNamespace(components={"recorder"}))
    rows = (
        {}
        if metadata is None
        else {entity_id: (7, metadata) for entity_id in (ENTITY_ID, *(extra_entities or {}).values())}
    )
    registry = MagicMock()
    # Only the counter under test is registered; the other relabelled counters have no entity on this install.
    registered = {UNIQUE_ID: ENTITY_ID, **(extra_entities or {})}
    registry.async_get_entity_id.side_effect = lambda _platform, _domain, unique_id: registered.get(unique_id)
    instance = MagicMock()

    async def run_in_executor(job):
        return job()

    instance.async_add_executor_job = run_in_executor
    get_metadata = MagicMock(return_value=rows)
    update = MagicMock()
    monkeypatch.setattr(STATS.entity_registry, "async_get", MagicMock(return_value=registry), raising=False)
    monkeypatch.setattr(STATS, "get_instance", MagicMock(return_value=instance))
    monkeypatch.setattr(STATS, "get_metadata", get_metadata)
    monkeypatch.setattr(STATS, "async_update_statistics_metadata", update)
    return hass, registry, get_metadata, update


# Intent: an E7C room temperature recorded without a unit gets degC and the temperature unit class.
# Why: issue #281 - on the owner-tested install the unit change suppressed the statistics of `DisplayedRoomTemp`.
async def test_relabels_e7c_temperature_recorded_without_unit(monkeypatch: pytest.MonkeyPatch) -> None:
    e7c_entity = "sensor.vaillant_e7c00_displayedroomtemp"
    hass, _registry, _get_metadata, update = _relabel_fixture(
        monkeypatch,
        {"source": "recorder", "unit_of_measurement": None},
        {f"{ENTRY_ID}_ebusd_e7c_displayedroomtemp": e7c_entity},
    )

    await STATS.async_relabel_unit_counters(hass, ENTRY_ID)

    update.assert_any_call(hass, e7c_entity, new_unit_class="temperature", new_unit_of_measurement="°C")

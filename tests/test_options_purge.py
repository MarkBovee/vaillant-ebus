"""Tests for the options-flow purge step: preview, confirmation, removal and switching off."""

from __future__ import annotations

import sys
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from tests import _component_loader
from tests.test_cleanup import (
    DOMAIN,
    DORMANT_ENTITIES,
    DORMANT_ROWS,
    DORMANT_STATES,
    ENTRY_ID,
    UNKNOWN,
    _coordinator,
    _device,
    _registry,
    _row,
    _states,
)


# Intent: load config_flow.py with the Home Assistant pieces the unit-test loader does not stub.
# Why: the options flow had no test at all; the stubs are registered only where missing and the base classes restored.
def _load_config_flow() -> ModuleType:
    for name in ("aiohttp", "homeassistant.data_entry_flow", "homeassistant.helpers.config_validation"):
        sys.modules.setdefault(name, MagicMock())
    config_entries = sys.modules["homeassistant.config_entries"]
    saved = (config_entries.OptionsFlow, config_entries.ConfigFlow)
    config_entries.OptionsFlow = object
    config_entries.ConfigFlow = type("ConfigFlow", (), {"__init_subclass__": classmethod(lambda cls, **kw: None)})
    sys.modules["homeassistant.helpers"].config_validation = sys.modules["homeassistant.helpers.config_validation"]
    real_const = _component_loader._exec_source(
        "vaillant_ebus.const_real", _component_loader.COMPONENT_PATH / "const.py"
    )
    const_stub = sys.modules["vaillant_ebus.const"]
    for key, value in vars(real_const).items():
        if key.isupper() and not hasattr(const_stub, key):
            setattr(const_stub, key, value)
    try:
        return _component_loader._exec_source(
            "vaillant_ebus.config_flow_real", _component_loader.COMPONENT_PATH / "config_flow.py"
        )
    finally:
        config_entries.OptionsFlow, config_entries.ConfigFlow = saved


CONFIG_FLOW = _load_config_flow()


# Intent: wire an options flow with the registries and the coordinator it reads, returning the flow and its registry.
# Why: the base class is a stub in the unit tests, so the form and abort calls are mocks.
def _options_flow(
    rows: list[SimpleNamespace],
    states: dict[str, tuple[str, dict[str, object]]],
    entities: list[SimpleNamespace] | None = None,
    connected: bool = True,
) -> tuple[Any, MagicMock]:
    registry = _registry(rows)
    devices = MagicMock()
    sys.modules["homeassistant.helpers.entity_registry"].async_get = MagicMock(return_value=registry)
    sys.modules["homeassistant.helpers.device_registry"].async_get = MagicMock(return_value=devices)
    sys.modules["homeassistant.helpers.device_registry"].async_entries_for_config_entry = MagicMock(return_value=[])
    flow = CONFIG_FLOW.VaillantOptionsFlow(SimpleNamespace(entry_id=ENTRY_ID))
    coordinator = _coordinator(connected=connected)
    if entities is not None:
        coordinator.entities = entities
    flow.hass = SimpleNamespace(data={DOMAIN: {ENTRY_ID: coordinator}}, states=_states(states))
    flow.async_show_form = MagicMock(return_value={"type": "form"})
    flow.async_abort = MagicMock(side_effect=lambda reason: {"type": "abort", "reason": reason})
    return flow, registry


# Intent: the purge step shows the count and names of both lists and changes nothing.
# Why: the user confirms what is true now; showing the preview must not touch the registry.
async def test_purge_step_shows_the_preview_with_both_lists() -> None:
    flow, registry = _options_flow(DORMANT_ROWS, DORMANT_STATES, DORMANT_ENTITIES)

    result = await flow.async_step_purge_entities()

    assert result == {"type": "form"}
    placeholders = flow.async_show_form.call_args.kwargs["description_placeholders"]
    assert placeholders["count"] == "1" and "sensor.gone" in placeholders["entities"]
    assert placeholders["dormant_count"] == "1" and "sensor.storage_top" in placeholders["dormant"]
    registry.async_remove.assert_not_called()
    registry.async_update_entity.assert_not_called()


# Intent: confirming removes selected orphans and switches selected dormant entities off.
# Why: a dormant row is switched off, never deleted, and nothing else is selected implicitly.
async def test_purge_step_confirm_removes_orphans_and_switches_dormant_off() -> None:
    flow, registry = _options_flow(DORMANT_ROWS, DORMANT_STATES, DORMANT_ENTITIES)

    await flow.async_step_purge_entities()
    result = await flow.async_step_purge_items({"entities": ["sensor.gone"], "dormant": ["sensor.storage_top"]})

    assert result == {"type": "abort", "reason": "entities_purged"}
    assert [call.args[0] for call in registry.async_remove.call_args_list] == ["sensor.gone"]
    registry.async_update_entity.assert_called_once_with("sensor.storage_top", disabled_by="integration")


# Intent: submitting an empty selection changes nothing.
# Why: cleanup candidates must never be selected by default.
async def test_purge_step_without_confirmation_changes_nothing() -> None:
    flow, registry = _options_flow(DORMANT_ROWS, DORMANT_STATES, DORMANT_ENTITIES)

    await flow.async_step_purge_entities()
    result = await flow.async_step_purge_entities({})

    assert result == {"type": "abort", "reason": "purge_not_confirmed"}
    registry.async_remove.assert_not_called()
    registry.async_update_entity.assert_not_called()


# Intent: an item that appeared after the preview cannot be included in the submitted selection.
# Why: an old confirmation must never authorize newly discovered candidates.
async def test_purge_step_refuses_unpreviewed_selection() -> None:
    flow, registry = _options_flow(
        [_row("sensor.gone", "ebusd_hmu_gone")], {"sensor.gone": ("unavailable", {"restored": True})}
    )
    await flow.async_step_purge_entities()

    result = await flow.async_step_purge_items({"entities": ["sensor.gone", "sensor.new"]})

    assert result == {"type": "abort", "reason": "purge_selection_changed"}
    registry.async_remove.assert_not_called()


# Intent: changed registry settings invalidate the preview even for an explicitly selected customized entity.
# Why: a new Assist choice made while the form is open must not be deleted under an earlier confirmation.
async def test_purge_step_refuses_changed_customized_entity() -> None:
    row = _row("sensor.custom", "ebusd_hmu_gone", name="My sensor", options={"conversation": {"should_expose": True}})
    flow, registry = _options_flow([row], {"sensor.custom": ("unavailable", {"restored": True})})
    await flow.async_step_purge_entities()
    row.options["conversation"]["should_expose"] = False

    result = await flow.async_step_purge_items({"customized_entities": ["sensor.custom"]})

    assert result == {"type": "abort", "reason": "purge_selection_changed"}
    registry.async_remove.assert_not_called()


# Intent: the user can explicitly remove an unchanged customized orphan after the warning.
# Why: user choices are kept by default, but an intentional cleanup should remain possible.
async def test_purge_step_removes_selected_customized_entity() -> None:
    row = _row("sensor.custom", "ebusd_hmu_gone", name="My sensor")
    flow, registry = _options_flow([row], {"sensor.custom": ("unavailable", {"restored": True})})
    await flow.async_step_purge_entities()

    result = await flow.async_step_purge_items({"customized_entities": ["sensor.custom"]})

    assert result == {"type": "abort", "reason": "entities_purged"}
    registry.async_remove.assert_called_once_with("sensor.custom")


# Intent: a bus that starts scanning again invalidates a previously shown selection.
# Why: missing devices and entities are not reliable while a new ebusd scan is in progress.
async def test_purge_step_refuses_when_scan_restarts() -> None:
    flow, registry = _options_flow(
        [_row("sensor.gone", "ebusd_hmu_gone")], {"sensor.gone": ("unavailable", {"restored": True})}
    )
    await flow.async_step_purge_entities()
    flow.hass.data[DOMAIN][ENTRY_ID]._async_bus_scan_settled.return_value = False

    result = await flow.async_step_purge_items({"entities": ["sensor.gone"]})

    assert result == {"type": "abort", "reason": "purge_unavailable"}
    registry.async_remove.assert_not_called()


# Intent: an uncertain restored zone is available for an explicit manual decision.
# Why: the absence of a controller is not enough to classify the row as automatically stale.
async def test_purge_step_offers_ambiguous_zone_for_explicit_selection() -> None:
    row = _row("climate.zone_2", "climate_z2", name="Guest room")
    flow, registry = _options_flow([row], {"climate.zone_2": ("unavailable", {"restored": True})})

    shown = await flow.async_step_purge_entities()
    result = await flow.async_step_purge_items({"zone_entities": ["climate.zone_2"]})

    assert shown == {"type": "form"}
    assert result == {"type": "abort", "reason": "entities_purged"}
    registry.async_remove.assert_called_once_with("climate.zone_2")


# Intent: the step aborts with "nothing to purge" when there are no orphans and no dormant entities.
# Why: an empty confirmation form would ask the user to confirm nothing.
async def test_purge_step_aborts_when_there_is_nothing_to_do() -> None:
    flow, registry = _options_flow([_row("sensor.fine", "ebusd_hmu_generated0")], {"sensor.fine": ("5", {})})

    result = await flow.async_step_purge_entities()

    assert result == {"type": "abort", "reason": "nothing_to_purge"}
    registry.async_remove.assert_not_called()


# Intent: the step refuses to run while ebusd is not connected.
# Why: before discovery every row looks stale; acting then would delete live entities.
async def test_purge_step_is_refused_without_a_connection() -> None:
    flow, registry = _options_flow(DORMANT_ROWS, DORMANT_STATES, DORMANT_ENTITIES, connected=False)

    result = await flow.async_step_purge_entities({"confirm": True})

    assert result == {"type": "abort", "reason": "purge_unavailable"}
    registry.async_remove.assert_not_called()
    registry.async_update_entity.assert_not_called()


# Intent: a dormant-only report still offers the step and switches off without removing a row.
# Why: after the orphans are gone the 40 legacy rows are what is left, and they must not be reported as stale.
async def test_purge_step_with_only_dormant_entities_removes_no_row() -> None:
    flow, registry = _options_flow([DORMANT_ROWS[1]], {"sensor.storage_top": UNKNOWN}, DORMANT_ENTITIES)

    shown = await flow.async_step_purge_entities()
    done = await flow.async_step_purge_items({"dormant": ["sensor.storage_top"]})

    assert shown == {"type": "form"} and done == {"type": "abort", "reason": "entities_purged"}
    registry.async_remove.assert_not_called()
    registry.async_update_entity.assert_called_once_with("sensor.storage_top", disabled_by="integration")


# Intent: a purge with no stale entity still offers and removes a leftover empty Zone 2 device, and nothing else.
# Why: owner report 2026-11-25 - empty Zone 2 and Zone 3 devices stayed, because empty devices were only removed as a
#      side effect of removing an entity and the step said "nothing to purge".
async def test_purge_step_removes_an_empty_zone_device_without_stale_entities() -> None:
    rows = [_row("sensor.fine", "ebusd_hmu_generated0", device_id="dev-hmu")]
    flow, registry = _options_flow(rows, {"sensor.fine": ("5", {})})
    devices = sys.modules["homeassistant.helpers.device_registry"].async_get.return_value
    sys.modules["homeassistant.helpers.device_registry"].async_entries_for_config_entry.return_value = [
        _device("dev-hmu", {(DOMAIN, "hmu")}, name="Heat pump", labels=set()),
        _device("dev-z2", {(DOMAIN, "z2")}, name="Zone 2", labels=set()),
    ]

    shown = await flow.async_step_purge_entities()
    placeholders = flow.async_show_form.call_args.kwargs["description_placeholders"]
    done = await flow.async_step_purge_items({"devices": ["dev-z2"]})

    assert shown == {"type": "form"} and done == {"type": "abort", "reason": "entities_purged"}
    assert (placeholders["count"], placeholders["device_count"]) == ("0", "1") and "Zone 2" in placeholders["devices"]
    registry.async_remove.assert_not_called()
    devices.async_remove_device.assert_called_once_with("dev-z2")


# Intent: one tick removes a whole group and leaves the unticked group alone.
# Why: selecting every entity by hand is what 1.19.3 replaces; "all stale" must not switch anything off.
async def test_purge_step_bulk_tick_takes_one_whole_group() -> None:
    flow, registry = _options_flow(DORMANT_ROWS, DORMANT_STATES, DORMANT_ENTITIES)

    await flow.async_step_purge_entities()
    result = await flow.async_step_purge_entities({"all_entities": True})

    assert result == {"type": "abort", "reason": "entities_purged"}
    assert [call.args[0] for call in registry.async_remove.call_args_list] == ["sensor.gone"]
    registry.async_update_entity.assert_not_called()


# Intent: choosing per item opens the second step without changing anything, and only its submit is applied.
# Why: the second step is where the user takes rows out of a ticked group, so the first submit must not act.
async def test_purge_step_choose_per_item_applies_only_the_second_submit() -> None:
    flow, registry = _options_flow(DORMANT_ROWS, DORMANT_STATES, DORMANT_ENTITIES)
    await flow.async_step_purge_entities()

    shown = await flow.async_step_purge_entities({"all_entities": True, "choose_individually": True})

    assert shown == {"type": "form"} and flow.async_show_form.call_args.kwargs["step_id"] == "purge_items"
    registry.async_remove.assert_not_called()

    result = await flow.async_step_purge_items({"dormant": ["sensor.storage_top"]})

    assert result == {"type": "abort", "reason": "entities_purged"}
    registry.async_remove.assert_not_called()
    registry.async_update_entity.assert_called_once_with("sensor.storage_top", disabled_by="integration")


# Intent: a ticked group never removes a customized entity; the item step follows so it can be picked there.
# Why: a renamed row is user data and must be an item by item choice.
async def test_purge_step_bulk_tick_never_takes_customized_entities() -> None:
    rows = [_row("sensor.gone", "ebusd_hmu_gone"), _row("sensor.custom", "ebusd_hmu_old", name="My sensor")]
    states = {row.entity_id: ("unavailable", {"restored": True}) for row in rows}
    flow, registry = _options_flow(rows, states)
    await flow.async_step_purge_entities()

    shown = await flow.async_step_purge_entities({"all_entities": True})

    assert shown == {"type": "form"} and flow.async_show_form.call_args.kwargs["step_id"] == "purge_items"
    registry.async_remove.assert_not_called()
    picks = CONFIG_FLOW.cleanup_selection.bulk_picks(flow._cleanup_preview, {"all_entities": True})
    assert picks == {"entities": ["sensor.gone"]}


# Intent: a row that changed after the preview blocks the ticked group.
# Why: one tick must not authorize removing a row the user has renamed while the form was open.
async def test_purge_step_bulk_tick_refuses_a_changed_row() -> None:
    row = _row("sensor.gone", "ebusd_hmu_gone")
    flow, registry = _options_flow([row], {"sensor.gone": ("unavailable", {"restored": True})})
    await flow.async_step_purge_entities()
    row.name = "Keep me"

    result = await flow.async_step_purge_entities({"all_entities": True})

    assert result == {"type": "abort", "reason": "purge_selection_changed"}
    registry.async_remove.assert_not_called()


# Intent: the item lists are prefilled with a suggested value while their default stays empty.
# Why: a cleared list can be left out of the submit; a prefilled default would then select everything again.
async def test_item_lists_never_default_to_the_prefill(monkeypatch) -> None:
    module = CONFIG_FLOW.cleanup_selection
    fake_vol = MagicMock()
    monkeypatch.setattr(module, "vol", fake_vol)
    flow, _registry_mock = _options_flow(DORMANT_ROWS, DORMANT_STATES, DORMANT_ENTITIES)
    await flow.async_step_purge_entities()
    fake_vol.reset_mock()

    module.form_schema(flow._cleanup_preview, {"entities": ["sensor.gone"]})

    calls = {call.args[0]: call.kwargs for call in fake_vol.Optional.call_args_list}
    assert calls["entities"] == {"default": [], "description": {"suggested_value": ["sensor.gone"]}}


# Intent: the options purge asks the recorder and does not offer to switch off a row with statistics.
# Why: the options flow is the second path to the same cleanup and must follow the same rule.
async def test_purge_step_leaves_out_a_dormant_row_with_statistics() -> None:
    flow, registry = _options_flow(DORMANT_ROWS, DORMANT_STATES, DORMANT_ENTITIES)
    flow.hass.config = SimpleNamespace(components={"recorder"})
    history = sys.modules["vaillant_ebus.recorded_history"]
    history.get_instance = MagicMock(
        return_value=SimpleNamespace(async_add_executor_job=AsyncMock(return_value={"sensor.storage_top": None}))
    )

    await flow.async_step_purge_entities()

    placeholders = flow.async_show_form.call_args.kwargs["description_placeholders"]
    assert placeholders["dormant_count"] == "0"
    registry.async_update_entity.assert_not_called()

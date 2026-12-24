"""Issue #304: the stale-entities repair is raised only while ebusd's bus scan is settled, like its fix flow."""

from __future__ import annotations

import sys
import tempfile
import types
from unittest.mock import AsyncMock, MagicMock

from tests import test_coordinator as tc

EbusService = sys.modules["vaillant_ebus.backend.ebus_service"].EbusService
VaillantCoordinator = sys.modules["vaillant_ebus.coordinator"].VaillantCoordinator


# Intent: Build a coordinator with one restored orphan row in the registry and the given ebusd `info` answer.
# Why: the tests in this file share it.
def _coordinator(tmpdir: str, info: dict[str, str]) -> VaillantCoordinator:
    from homeassistant.helpers import device_registry, entity_registry

    hass = tc._hass(tmpdir)
    entry = tc._entry()
    entry.entry_id = "entry-1"
    coordinator = VaillantCoordinator(hass, entry)
    coordinator.ebus = MagicMock(spec=EbusService)
    coordinator.ebus.is_connected = True
    coordinator.ebus.get_info = AsyncMock(return_value=info)
    coordinator._ebusd_connected = True
    coordinator._graph = types.SimpleNamespace(
        nodes={"hmu": types.SimpleNamespace(scan_address="")},
        raw_registers={},
        placeholder_registers=set(),
        error_registers=set(),
        unread_registers=set(),
        scan_identities=(),
    )
    coordinator.entities = [MagicMock(unique_id="ebusd_hmu_flowtemp")]
    row = types.SimpleNamespace(
        entity_id="sensor.gone",
        unique_id="entry-1_ebusd_hmu_gone",
        platform="vaillant_ebus",
        device_id=None,
        disabled_by=None,
        hidden_by=None,
        name=None,
        icon=None,
        area_id=None,
        labels=set(),
        aliases=[],
    )
    registry = MagicMock()
    registry.entities.get_entries_for_config_entry_id.side_effect = lambda _id: [row]
    entity_registry.async_get = MagicMock(return_value=registry)
    device_registry.async_entries_for_config_entry = MagicMock(return_value=[])
    hass.states.get = MagicMock(
        return_value=types.SimpleNamespace(state="unavailable", attributes={"restored": True, "friendly_name": "Gone"})
    )
    return coordinator


# Intent: while ebusd still scans, the issue is not raised and an open one is removed.
# Why: issue #304 - the fix flow refused with "the bus is still scanning", so the issue raised without that gate stayed
#      open for good with only a Close button.
async def test_issue304_stale_issue_is_removed_while_the_scan_is_not_settled() -> None:
    repairs_stub = sys.modules["vaillant_ebus.repairs"]
    for info in ({"scan": "running"}, {"scan": "finished", "scan_pending": "some messages pending"}, {}):
        repairs_stub.async_create_stale_entities.reset_mock()
        repairs_stub.async_dismiss_stale_entities.reset_mock()
        with tempfile.TemporaryDirectory() as tmpdir:
            coordinator = _coordinator(tmpdir, info)

            await coordinator._async_refresh_stale_entities_issue()

        repairs_stub.async_create_stale_entities.assert_not_awaited()
        repairs_stub.async_dismiss_stale_entities.assert_awaited_once()


# Intent: once the scan is settled the same orphan raises the issue again.
# Why: the gate must delay the repair, not hide real leftovers for good.
async def test_issue304_stale_issue_is_raised_after_the_scan_settles() -> None:
    repairs_stub = sys.modules["vaillant_ebus.repairs"]
    repairs_stub.async_create_stale_entities.reset_mock()
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator = _coordinator(tmpdir, {"scan": "finished"})

        await coordinator._async_refresh_stale_entities_issue()

    repairs_stub.async_create_stale_entities.assert_awaited_once()

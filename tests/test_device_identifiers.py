"""Device identifiers per config entry (#273): the migration, the cleanup and device deletion.

Two registry fakes mirror the two Home Assistant device models. Up to 2026.7 a device can belong to several config
entries, an identifier names one device, and detaching an entry removes that entry's entities still on the device.
From 2026.8 a device has one `config_entry_id`, identifiers repeat across entries and removing a device cascades.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from tests import _component_loader
from tests._component_loader import COMPONENT_PATH

DOMAIN = "vaillant_ebus"
INIT = _component_loader._exec_source("vaillant_ebus.init_identifiers", COMPONENT_PATH / "__init__.py")
CLEANUP = sys.modules["vaillant_ebus.cleanup"]

USER_FIELDS = ("area_id", "name_by_user", "labels", "disabled_by")


class _Entities(dict):
    """Entity rows by entity id, with the per-entry lookup core offers."""

    # Intent: list the rows of one config entry.
    # Why: the version 1 migration step reads the registry this way.
    def get_entries_for_config_entry_id(self, entry_id: str) -> list[SimpleNamespace]:
        return [row for row in self.values() if row.config_entry_id == entry_id]


class _EntityRegistry:
    """The parts of the entity registry the migration and the device fakes use."""

    # Intent: start without any row.
    # Why: each test adds the rows it needs.
    def __init__(self) -> None:
        self.entities = _Entities()

    # Intent: add one integration entity on a device.
    # Why: the unique id carries the entry id, like the real rows.
    def add(self, entity_id: str, entry_id: str, device_id: str, disabled_by: str | None = None) -> None:
        self.entities[entity_id] = SimpleNamespace(
            entity_id=entity_id,
            unique_id=f"{entry_id}_{entity_id}",
            platform=DOMAIN,
            config_entry_id=entry_id,
            device_id=device_id,
            disabled_by=disabled_by,
        )

    # Intent: change fields of one row.
    # Why: the migration moves entities with this call.
    def async_update_entity(self, entity_id: str, **changes: object) -> None:
        vars(self.entities[entity_id]).update(changes)

    # Intent: delete one row.
    # Why: the device fakes cascade through it, like core.
    def async_remove(self, entity_id: str) -> None:
        del self.entities[entity_id]

    # Intent: everything about a row that the migration must not change.
    # Why: entity ids and unique ids stay, and no row is deleted.
    def identity(self) -> set[tuple[str, str, str]]:
        return {(row.entity_id, row.unique_id, row.config_entry_id) for row in self.entities.values()}


class _Registry:
    """What both device registry models share."""

    # Intent: keep devices by id next to the entity rows they can cascade into.
    # Why: a wrong migration order must lose entities here, as it would in core.
    def __init__(self, entities: _EntityRegistry) -> None:
        self.entities = entities
        self.devices: dict[str, SimpleNamespace] = {}
        self.created = 0

    # Intent: build a device row with empty user fields.
    # Why: both models carry the same descriptive and user fields.
    def _row(self, identifiers: set[tuple[str, str]], **fields: object) -> SimpleNamespace:
        self.created += 1
        device = SimpleNamespace(
            id=f"new-{self.created}",
            identifiers=set(identifiers),
            area_id=None,
            name_by_user=None,
            labels=set(),
            disabled_by=None,
            via_device_id=None,
            name=None,
            manufacturer=None,
            model=None,
            sw_version=None,
            hw_version=None,
        )
        vars(device).update(fields)
        self.devices[device.id] = device
        return device

    # Intent: return a device by id.
    # Why: the migration follows `via_device_id` with it.
    def async_get(self, device_id: str) -> SimpleNamespace | None:
        return self.devices.get(device_id)

    # Intent: a copy of every device, comparable before and after.
    # Why: a rerun must change nothing.
    def snapshot(self) -> dict[str, str]:
        return {key: repr(sorted(vars(device).items())) for key, device in self.devices.items()}


class _LegacyRegistry(_Registry):
    """Home Assistant 2026.3 to 2026.7: shared devices, identifiers unique in the whole registry."""

    # Intent: add a device owned by the given entries under a fixed id.
    # Why: tests assert which ids survive.
    def add(self, device_id: str, circuit: str, entries: set[str], **fields: object) -> SimpleNamespace:
        device = self._row({(DOMAIN, circuit)}, config_entries=set(entries))
        vars(device).update(fields)
        del self.devices[device.id]
        device.id = device_id
        self.devices[device_id] = device
        return device

    # Intent: the unscoped lookup.
    # Why: an identifier names at most one device in this model.
    def async_get_device(self, identifiers: set[tuple[str, str]]) -> SimpleNamespace | None:
        return next((device for device in self.devices.values() if device.identifiers & identifiers), None)

    # Intent: link the entry to the device with the identifiers, creating it when missing.
    # Why: mirrors core, where `disabled_by` only applies to a new device.
    def async_get_or_create(
        self,
        *,
        config_entry_id: str,
        identifiers: set[tuple[str, str]],
        disabled_by: str | None = None,
        **fields: object,
    ) -> SimpleNamespace:
        device = self.async_get_device(identifiers)
        if device is None:
            device = self._row(identifiers, config_entries=set(), disabled_by=disabled_by, **fields)
        device.config_entries.add(config_entry_id)
        return device

    # Intent: change a device; detaching an entry deletes that entry's entities still on it.
    # Why: this is what makes "move before detach" matter.
    def async_update_device(self, device_id: str, **changes: object) -> None:
        device = self.devices[device_id]
        added = changes.pop("add_config_entry_id", None)
        removed = changes.pop("remove_config_entry_id", None)
        for identifier in changes.get("new_identifiers", ()):
            owner = self.async_get_device({identifier})
            if owner is not None and owner.id != device_id:
                raise ValueError("identifier collision")
        if "new_identifiers" in changes:
            device.identifiers = set(changes.pop("new_identifiers"))
        vars(device).update(changes)
        if added:
            device.config_entries.add(added)
        if removed:
            device.config_entries.discard(removed)
            for row in list(self.entities.entities.values()):
                if row.device_id == device_id and row.config_entry_id == removed:
                    self.entities.async_remove(row.entity_id)
            if not device.config_entries:
                del self.devices[device_id]

    # Intent: the devices linked to one entry.
    # Why: core's `async_entries_for_config_entry`.
    def entries_for(self, entry_id: str) -> list[SimpleNamespace]:
        return [device for device in self.devices.values() if entry_id in device.config_entries]


class _ScopedRegistry(_Registry):
    """Home Assistant 2026.8 and newer: one entry per device, identifiers unique per entry."""

    # Intent: add a device of one entry under a fixed id.
    # Why: core has already split shared devices, so two rows can carry the same identifier.
    def add(self, device_id: str, circuit: str, entry_id: str, **fields: object) -> SimpleNamespace:
        device = self._row({(DOMAIN, circuit)}, config_entry_id=entry_id)
        vars(device).update(fields)
        del self.devices[device.id]
        device.id = device_id
        self.devices[device_id] = device
        return device

    # Intent: the lookup scoped to one config entry.
    # Why: the same identifier exists once per entry.
    def async_get_device_by_identifier(self, identifier: tuple[str, str], config_entry_id: str) -> object | None:
        return next(
            (
                device
                for device in self.devices.values()
                if identifier in device.identifiers and device.config_entry_id == config_entry_id
            ),
            None,
        )

    # Intent: rename or edit a device; entry changes are refused.
    # Why: the migration must never split or detach on this model.
    def async_update_device(self, device_id: str, **changes: object) -> None:
        assert not {"add_config_entry_id", "remove_config_entry_id"} & set(changes)
        device = self.devices[device_id]
        if "new_identifiers" in changes:
            identifiers = set(changes.pop("new_identifiers"))
            for identifier in identifiers:
                owner = self.async_get_device_by_identifier(identifier, device.config_entry_id)
                assert owner is None or owner is device, "identifier collision"
            device.identifiers = identifiers
        vars(device).update(changes)

    # Intent: delete a device with its entities.
    # Why: core cascades the removal.
    def async_remove_device(self, device_id: str) -> None:
        for row in list(self.entities.entities.values()):
            if row.device_id == device_id:
                self.entities.async_remove(row.entity_id)
        del self.devices[device_id]

    # Intent: the devices of one entry.
    # Why: core's `async_entries_for_config_entry`.
    def entries_for(self, entry_id: str) -> list[SimpleNamespace]:
        return [device for device in self.devices.values() if device.config_entry_id == entry_id]


# Intent: a config entry as version and minor version store it.
# Why: the migration reads and raises both.
def _entry(entry_id: str, version: int = 2, minor_version: int = 1) -> SimpleNamespace:
    return SimpleNamespace(entry_id=entry_id, domain=DOMAIN, version=version, minor_version=minor_version)


# Intent: a Home Assistant double that knows these entries and applies entry updates.
# Why: the split depends on which other entries are of this integration.
def _hass(*entries: SimpleNamespace) -> MagicMock:
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = list(entries)
    hass.config_entries.async_update_entry.side_effect = lambda entry, **changes: vars(entry).update(changes)
    return hass


# Intent: make the loaded modules see these registries.
# Why: they call the Home Assistant stub modules.
@contextmanager
def _registries(devices: _Registry) -> Iterator[None]:
    device_module = sys.modules["homeassistant.helpers.device_registry"]
    entity_module = sys.modules["homeassistant.helpers.entity_registry"]
    with (
        patch.object(device_module, "async_get", return_value=devices),
        patch.object(device_module, "async_entries_for_config_entry", lambda registry, key: registry.entries_for(key)),
        patch.object(entity_module, "async_get", return_value=devices.entities),
    ):
        yield


# Intent: run the real migration of one entry.
# Why: every migration test goes through `async_migrate_entry`.
async def _migrate(hass: MagicMock, devices: _Registry, entry: SimpleNamespace) -> None:
    with _registries(devices):
        assert await INIT.async_migrate_entry(hass, entry) is True


# Intent: two systems sharing the `hmu` and `z1` devices on an older core, with user data on the shared ones.
# Why: the shape a two-system installation has before the upgrade.
def _shared_legacy() -> _LegacyRegistry:
    entities = _EntityRegistry()
    devices = _LegacyRegistry(entities)
    devices.add("dev-hmu", "hmu", {"A", "B"}, area_id="cellar", name_by_user="Pump", labels={"heat"}, name="aroTHERM")
    devices.add("dev-z1", "z1", {"A", "B"}, via_device_id="dev-hmu", disabled_by="user")
    devices.add("dev-own", "vwz", {"A"}, via_device_id="dev-hmu")
    for entry_id in ("A", "B"):
        entities.add(f"sensor.{entry_id.lower()}_flow", entry_id, "dev-hmu")
        entities.add(f"sensor.{entry_id.lower()}_room", entry_id, "dev-z1", disabled_by="device")
    entities.add("sensor.a_station", "A", "dev-own")
    return devices


# Intent: the device that carries this entry's identifier of a circuit.
# Why: the split creates devices with new ids.
def _device_of(devices: _Registry, entry_id: str, circuit: str) -> SimpleNamespace:
    (found,) = [
        device for device in devices.devices.values() if (DOMAIN, f"{entry_id}_{circuit}") in device.identifiers
    ]
    return found


# Intent: a single system keeps every device id; only the identifiers change, foreign links stay.
# Why: #273 - areas, automations and entity rows hang on the device id.
async def test_single_entry_renames_in_place() -> None:
    entities = _EntityRegistry()
    devices = _LegacyRegistry(entities)
    devices.add("dev-hmu", "hmu", {"A", "other-integration"}, area_id="cellar")
    devices.devices["dev-hmu"].identifiers.add(("other", "x"))
    entities.add("sensor.a_flow", "A", "dev-hmu")
    before = entities.identity()
    entry = _entry("A")

    await _migrate(_hass(entry), devices, entry)

    assert list(devices.devices) == ["dev-hmu"]
    assert devices.devices["dev-hmu"].identifiers == {(DOMAIN, "A_hmu"), ("other", "x")}
    assert devices.devices["dev-hmu"].config_entries == {"A", "other-integration"}
    assert entities.identity() == before and entry.minor_version == 2


# Intent: two systems end with separate devices, no entity lost, user data copied and parents relinked.
# Why: detaching before moving would delete the entities.
async def test_two_entries_are_split_without_losing_entities() -> None:
    devices = _shared_legacy()
    before = devices.entities.identity()
    first, second = _entry("A"), _entry("B")
    hass = _hass(first, second)

    await _migrate(hass, devices, first)
    await _migrate(hass, devices, second)

    assert devices.entities.identity() == before
    for entry_id in ("A", "B"):
        hmu, zone = _device_of(devices, entry_id, "hmu"), _device_of(devices, entry_id, "z1")
        assert hmu.config_entries == zone.config_entries == {entry_id}
        assert (hmu.area_id, hmu.name_by_user, hmu.labels) == ("cellar", "Pump", {"heat"})
        assert zone.disabled_by == "user" and zone.via_device_id == hmu.id
        assert devices.entities.entities[f"sensor.{entry_id.lower()}_flow"].device_id == hmu.id
        assert devices.entities.entities[f"sensor.{entry_id.lower()}_room"].device_id == zone.id
    assert _device_of(devices, "A", "hmu").name == "aroTHERM"
    assert _device_of(devices, "A", "vwz").via_device_id == _device_of(devices, "A", "hmu").id
    # The first entry gets the new device ids, the last one keeps the old ones.
    assert {_device_of(devices, "B", "hmu").id, _device_of(devices, "B", "z1").id} == {"dev-hmu", "dev-z1"}


# Intent: running the migration again, also after a run that stopped half way, ends in the same registry.
# Why: a restart can interrupt it after the new device was created or after the entities moved.
async def test_rerun_and_partial_runs_converge() -> None:
    for moved in (False, True):
        devices = _shared_legacy()
        before = devices.entities.identity()
        target = devices.async_get_or_create(config_entry_id="A", identifiers={(DOMAIN, "A_hmu")})
        if moved:
            devices.entities.async_update_entity("sensor.a_flow", device_id=target.id)
        first, second = _entry("A"), _entry("B")
        hass = _hass(first, second)

        await _migrate(hass, devices, first)
        first.minor_version = 1
        once = devices.snapshot()
        await _migrate(hass, devices, first)

        assert devices.snapshot() == once and devices.entities.identity() == before
        hmu = _device_of(devices, "A", "hmu")
        assert hmu.id == target.id and hmu.area_id == "cellar"
        assert devices.entities.entities["sensor.a_flow"].device_id == hmu.id
        assert devices.devices["dev-hmu"].config_entries == {"B"}


# Intent: an existing target keeps its own user data; the sole-owner bare device stays for cleanup and may be deleted.
# Why: restored storage can hold both devices, and the migration must not remove the bare one with its entities.
async def test_existing_target_is_reused_and_the_bare_device_is_left_for_cleanup() -> None:
    entities = _EntityRegistry()
    devices = _LegacyRegistry(entities)
    devices.add("dev-bare", "hmu", {"A"}, area_id="cellar", name_by_user="Old")
    devices.add("dev-target", "A_hmu", {"A"}, name_by_user="Mine")
    devices.add("dev-other", "z1", {"A"})
    entities.add("sensor.a_flow", "A", "dev-bare")
    entry = _entry("A")

    await _migrate(_hass(entry), devices, entry)

    target = devices.devices["dev-target"]
    assert (target.name_by_user, target.area_id) == ("Mine", "cellar")
    assert entities.entities["sensor.a_flow"].device_id == "dev-target"
    assert devices.devices["dev-bare"].identifiers == {(DOMAIN, "hmu")}
    vars(devices.devices["dev-bare"]).update(area_id=None, name_by_user=None)
    listed = CLEANUP.find_empty_devices(entities, devices.entries_for("A"), DOMAIN, "A", {"hmu", "z1"})
    assert [item.device_id for item in listed] == ["dev-bare"]


# Intent: from 2026.8 each split device is only renamed; ids, entities and ownership stay.
# Why: core already split the shared devices, and two of them carry the same bare identifier.
async def test_new_core_only_renames() -> None:
    entities = _EntityRegistry()
    devices = _ScopedRegistry(entities)
    devices.add("dev-a", "hmu", "A", area_id="cellar")
    devices.add("dev-b", "hmu", "B")
    entities.add("sensor.a_flow", "A", "dev-a")
    entities.add("sensor.b_flow", "B", "dev-b")
    before = entities.identity()
    first, second = _entry("A"), _entry("B")
    hass = _hass(first, second)

    await _migrate(hass, devices, first)
    await _migrate(hass, devices, second)
    once = devices.snapshot()
    first.minor_version = 1
    await _migrate(hass, devices, first)

    assert devices.snapshot() == once and entities.identity() == before
    assert devices.devices["dev-a"].identifiers == {(DOMAIN, "A_hmu")}
    assert devices.devices["dev-b"].identifiers == {(DOMAIN, "B_hmu")}
    devices.async_remove_device("dev-a")
    assert list(entities.entities) == ["sensor.b_flow"]


# Intent: one failing device does not stop the others or the entry, and the migration is tried again next start.
# Why: an exception out of the migration would leave the integration unloaded.
async def test_a_failing_device_is_retried_later() -> None:
    entities = _EntityRegistry()
    devices = _ScopedRegistry(entities)
    devices.add("dev-hmu", "hmu", "A")
    devices.add("dev-z1", "z1", "A")
    update = devices.async_update_device

    # Intent: refuse one device.
    # Why: stands in for any registry error.
    def failing(device_id: str, **changes: object) -> None:
        if device_id == "dev-hmu":
            raise ValueError("boom")
        update(device_id, **changes)

    devices.async_update_device = failing
    entry = _entry("A", version=1)

    await _migrate(_hass(entry), devices, entry)

    assert devices.devices["dev-z1"].identifiers == {(DOMAIN, "A_z1")}
    assert (entry.version, entry.minor_version) == (2, 1)


# Intent: a version 1 entry takes both steps, and a newer major version is refused.
# Why: 1.19.x entries are version 2; older ones never ran the datetime step.
async def test_version_one_takes_both_steps() -> None:
    entities = _EntityRegistry()
    devices = _ScopedRegistry(entities)
    devices.add("dev-hmu", "hmu", "A")
    entities.add("datetime.holiday", "A", "dev-hmu")
    entities.entities["datetime.holiday"].unique_id = "A_z1holidaystartperiod"
    entry = _entry("A", version=1)

    await _migrate(_hass(entry), devices, entry)

    assert (entry.version, entry.minor_version) == (2, 2) and not entities.entities
    assert devices.devices["dev-hmu"].identifiers == {(DOMAIN, "A_hmu")}
    with _registries(devices):
        assert await INIT.async_migrate_entry(_hass(entry), _entry("A", version=3)) is False


# Intent: only this entry's prefixed identifier counts as a live circuit, for cleanup and for device deletion.
# Why: a bare identifier left by a downgrade, or another entry's prefix, must be removable.
async def test_only_the_own_prefix_protects_a_device() -> None:
    coordinator = MagicMock()
    coordinator.has_discovered_circuit = lambda circuit: circuit == "hmu"
    coordinator.unused_zone_numbers = lambda: set()
    hass = SimpleNamespace(data={DOMAIN: {"A": coordinator}})
    devices = {
        name: SimpleNamespace(id=name, identifiers={(DOMAIN, name)}, config_entry_id="A")
        for name in ("A_HMU", "A_gone", "hmu", "B_hmu")
    }
    devices["foreign"] = SimpleNamespace(id="foreign", identifiers={("other", "x")}, config_entry_id="A")

    deletable = {
        name
        for name, device in devices.items()
        if await INIT.async_remove_config_entry_device(hass, SimpleNamespace(entry_id="A"), device)
    }
    listed = CLEANUP.find_empty_devices(_EntityRegistry(), devices.values(), DOMAIN, "A", {"hmu"})

    assert deletable == {"A_gone", "hmu", "B_hmu"}
    assert {item.device_id for item in listed} == {"A_gone", "hmu", "B_hmu"}

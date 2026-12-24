"""The heat pump device name before the bus scan is known (issue #310)."""

from __future__ import annotations

import tempfile
from unittest.mock import AsyncMock

from tests import test_coordinator as tc
from tests.fake_ebusd import load_find_lines

FIXTURE = "community/flexotherm_discovery.yaml"

from vaillant_ebus.coordinator import HEAT_PUMP_PRODUCT_CACHE_KEY, VaillantCoordinator  # noqa: E402


# Intent: the coordinator right after startup, holding only what the register cache gave it.
# Why: this is when Home Assistant creates new entities and fixes their entity_id.
async def _seeded(tmpdir: str, cache: dict[str, str]) -> VaillantCoordinator:
    c = VaillantCoordinator(tc._hass(tmpdir), tc._entry())
    c._async_load_cache = AsyncMock(return_value=cache)
    c._async_load_yaml_overrides = AsyncMock(return_value={})
    await c._async_seed_entities_from_cache()
    return c


# Intent: without a scan identity the device is a generic Vaillant heat pump, never an aroTHERM.
# Why: a flexoTHERM got `..._arotherm_...` entity ids that stay for good.
async def test_cache_seeded_heat_pump_is_not_guessed() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        c = await _seeded(tmpdir, {"hmu.FlowTemp": "30.0"})

        assert c.get_device_info("hmu")["name"] == "Vaillant heat pump"


# Intent: the product proven before the restart names the device from the start, and the cache keeps it.
# Why: otherwise new entities get a generic id until the first discovery.
async def test_remembered_product_names_the_seeded_heat_pump() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        live = VaillantCoordinator(tc._hass(tmpdir), tc._entry())
        live._graph = tc.DISCOVERY.DiscoveryService.build_device_graph(load_find_lines(FIXTURE))
        remembered = live._heat_pump_product_cache()
        assert remembered == {HEAT_PUMP_PRODUCT_CACHE_KEY: "Vaillant flexoTHERM heat pump"}

        c = await _seeded(tmpdir, {"hmu.FlowTemp": "30.0", **remembered})

        assert c.get_device_info("hmu")["name"] == "Vaillant flexoTHERM heat pump"
        assert not any(key.startswith("_") for key in c.registers)

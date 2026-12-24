"""Quick veto definitions after a Home Assistant restart, when ebusd still lists them (issue #319)."""

from __future__ import annotations

import tempfile
from unittest.mock import AsyncMock

from tests import test_coordinator as tc
from tests.fake_ebusd import load_find_lines

FIXTURE = "community/arotherm_basv_boost_off_discovery.yaml"
LISTED = [f"basv Z1QuickVeto{suffix} = no data stored" for suffix in ("Duration", "EndDate", "EndTime")]
KEYS = ";".join(f"basv.z1quickveto{suffix}" for suffix in ("duration", "enddate", "endtime"))
REMEMBERED = f"26.1|{KEYS}"

from vaillant_ebus.coordinator import QUICK_VETO_CACHE_KEY, VaillantCoordinator  # noqa: E402


# Intent: a freshly started coordinator whose ebusd lists the duration and end, with the given register cache.
# Why: by name alone ebusd's own registers and ours look the same; only the cache tells them apart.
async def _restarted(tmpdir: str, cache: dict[str, str], version: str = "26.1") -> VaillantCoordinator:
    c = VaillantCoordinator(tc._hass(tmpdir), tc._entry())
    c._async_load_cache = AsyncMock(return_value=cache)
    c._async_load_yaml_overrides = AsyncMock(return_value={})
    await c._async_seed_entities_from_cache()
    c._graph = tc.DISCOVERY.DiscoveryService.build_device_graph([*load_find_lines(FIXTURE), *LISTED])
    c.ebus = AsyncMock()
    c.ebus.is_connected = True
    c.ebus.version = version
    c.ebus.define_register = AsyncMock(return_value="done")
    await c._define_custom_registers()
    return c


# Intent: the zone 1 quick veto messages the integration sent.
# Why: the builder sends every definition of the bus.
def _sent(c: VaillantCoordinator) -> list[str]:
    return [call.args[0] for call in c.ebus.define_register.await_args_list if "Z1QuickVeto" in call.args[0]]


# Intent: after a restart the messages the integration defined before are defined again, and kept in the cache.
# Why: without that an ebusd restart would lose them for the rest of the Home Assistant session.
async def test_own_definitions_are_sent_again_after_a_restart() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        c = await _restarted(tmpdir, {QUICK_VETO_CACHE_KEY: REMEMBERED})

        assert len(_sent(c)) == 4
        saved = c._remembered_cache_entries()[QUICK_VETO_CACHE_KEY]
        assert saved.startswith("26.1|") and set(KEYS.split(";")) <= set(saved.partition("|")[2].split(";"))
        assert c.quick_veto_needs_values("basv", "Z1") is True


# Intent: registers ebusd lists that the integration never defined are left alone and keep their old behaviour.
# Why: `define -r` would replace ebusd's own message, and requiring values would take quick veto away from them.
async def test_registers_of_ebusd_itself_are_left_alone() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        c = await _restarted(tmpdir, {})

        assert _sent(c) == []
        assert c.quick_veto_needs_values("basv", "Z1") is False


# Intent: another ebusd version forgets the remembered messages, so names it lists are left alone.
# Why: an upgraded ebusd may bring its own registers, which `define -r` would replace.
async def test_another_ebusd_version_forgets_them() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        c = await _restarted(tmpdir, {QUICK_VETO_CACHE_KEY: REMEMBERED}, version="26.2")

        assert _sent(c) == []
        assert c.quick_veto_needs_values("basv", "Z1") is False

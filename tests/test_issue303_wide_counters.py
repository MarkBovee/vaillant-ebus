"""Issue #303: `YieldHc` and `TotalEnergyUsage` of an HMU00 are 4-byte counters that ebusd decodes as 2 bytes."""

from __future__ import annotations

import struct
import sys
import tempfile
from unittest.mock import AsyncMock, MagicMock

import pytest

from tests import test_coordinator as tc
from tests.fake_ebusd import load_find_lines

COORDINATOR = sys.modules["vaillant_ebus.coordinator"]
WIDE = sys.modules["vaillant_ebus.backend.wide_reads"]
RUNTIME = sys.modules["vaillant_ebus.backend.runtime_definitions"]

SCAN_HMU00 = "scan.08 = MF=Vaillant;ID=HMU00;SW=0308;HW=0403"
SCAN_CTLV2 = "scan.15 = MF=Vaillant;ID=CTLV2;SW=0514;HW=1104"
# The reporter's reply to `08b51a0405ff3210` (2026-12-18): 3 bytes, then the 4-byte counter, then 4 more bytes.
REPORTED_REPLY = "0aff08265b02010000000000"
VRC700_FIXTURE = "community/vrc700_issue217_2026-11-03_122414_discovery.yaml"


# Intent: The discovery graph of an HMU00 bus with the given extra find lines.
# Why: the tests in this file share it.
def _graph(*lines: str, scan: str = SCAN_HMU00):
    return tc.DISCOVERY.DiscoveryService.build_device_graph(
        [scan, SCAN_CTLV2, "hmu FlowTemp = 30", "ctlv2 HwcOpMode = auto", *lines]
    )


# Intent: the reported reply is 66139 as ULG after three ignored bytes, and 603 as ebusd's UIN.
# Why: issue #303 - this decode is the evidence for the wider type; the test pins it to the reporter's bytes.
def test_issue303_reported_reply_decodes_to_66139() -> None:
    payload = bytes.fromhex(REPORTED_REPLY)[1:]

    assert struct.unpack_from("<I", payload, 3)[0] == 66139
    assert struct.unpack_from("<H", payload, 3)[0] == 603


# Intent: an HMU00 on the exact `hmu` circuit gets ULG reads for the two counters that `find` lists.
# Why: issue #303 - the definition must match ebusd's id and ignore the same three bytes, only the type is wider.
def test_issue303_plan_on_hmu00() -> None:
    plan = WIDE.build_wide_reads(_graph("hmu YieldHc = 603", "hmu TotalEnergyUsage = 8285"))

    assert plan == {
        "hmu.YieldHc": "r,hmu,YieldHc,YieldHc,31,08,B51A,05ff3210,value,,IGN:3,,,,value,,ULG,,kWh,",
        "hmu.TotalEnergyUsage": "r,hmu,TotalEnergyUsage,TotalEnergyUsage,31,08,B51A,05ff324d"
        ",value,,IGN:3,,,,value,,ULG,,kWh,",
    }


# Intent: no plan without an HMU00 scan row, on another circuit name, or for a counter `find` does not list.
# Why: the layout is evidenced on HMU00 only; HMUX0 has its own definitions and a BAI has no such message.
@pytest.mark.parametrize(
    "lines",
    [
        ["scan.08 = MF=Vaillant;ID=HMUX0;SW=0407;HW=0504", "hmux0 YieldHc = 603"],
        ["scan.08 = MF=Vaillant;ID=BAI00;SW=0518;HW=7603", "bai FlowTemp = 30"],
        [SCAN_HMU00, "hmu FlowTemp = 30"],
    ],
)
def test_issue303_no_plan_elsewhere(lines: list[str]) -> None:
    graph = tc.DISCOVERY.DiscoveryService.build_device_graph(lines)

    assert WIDE.build_wide_reads(graph) == {}


# Intent: the VRC 700 capture (HMU00 SW0308) plans YieldHc and keeps the TotalEnergyUsage error line untouched.
# Why: on that firmware TotalEnergyUsage answers a 3-byte stub (`ERR: invalid position`); it must stay an error.
def test_issue303_capture_plan_and_error_line() -> None:
    lines = load_find_lines(VRC700_FIXTURE)
    graph = tc.DISCOVERY.DiscoveryService.build_device_graph(lines)
    plan = WIDE.build_wide_reads(graph)

    assert set(plan) == {"hmu.YieldHc", "hmu.TotalEnergyUsage"}
    rewritten = WIDE.overlay_find_lines(lines, plan, {})
    assert "hmu YieldHc = no data stored" in rewritten
    assert not any(line.startswith("hmu YieldHc = 63846") for line in rewritten)
    assert any(line.startswith("hmu TotalEnergyUsage =") and "ERR: invalid position" in line for line in rewritten)
    assert WIDE.overlay_find_lines(lines, plan, {"hmu.yieldhc": "66139"}).count("hmu YieldHc = 66139") >= 1


# Intent: the HMUX0 runtime definitions of YieldHc and YieldHwc decode 4 bytes.
# Why: issue #303 - the integration's own HMUX0 rows used UIN too and wrapped the same way.
def test_issue303_hmux0_yield_definitions_are_ulg() -> None:
    definitions = RUNTIME._hmux0_precise_and_yield_definitions("hmux0")
    yields = [definition for definition in definitions if ",YieldHc," in definition or ",YieldHwc," in definition]

    assert len(yields) == 2
    assert all(",ULG," in definition and ",UIN," not in definition for definition in yields)


# Intent: A coordinator on an HMU00 bus whose register cache held the truncated 603, with ebusd answering `read -def`.
# Why: the tests in this file share it.
def _coordinator(tmpdir: str, wide_answer: str | None, native_answer: str | None = "603"):
    coordinator = tc.VaillantCoordinator(tc._hass(tmpdir), tc._entry())
    coordinator._graph = _graph("hmu YieldHc = 603")
    coordinator._ebusd_connected = True
    coordinator._counter_guard.seed(COORDINATOR._counter_key("hmu", "YieldHc", "value"), "603")
    coordinator.registers["hmu.YieldHc"] = tc.EbusdRegister(
        circuit="hmu", name="YieldHc", fields=["value"], value={"value": "603"}, has_data=True
    )
    coordinator._define_custom_registers = AsyncMock()
    coordinator._resend_lost_definitions = AsyncMock()
    coordinator._async_save_cache = AsyncMock()
    coordinator._async_load_cache = AsyncMock(return_value={})
    ebus = MagicMock(spec=tc.EbusService)
    ebus.is_connected = True
    ebus.last_find_usable = True
    ebus.get_info = AsyncMock(return_value={"scan": "finished"})
    ebus.find_registers = AsyncMock(
        return_value=[SCAN_HMU00, SCAN_CTLV2, "ctlv2 HwcOpMode = auto", "hmu FlowTemp = 30", "hmu YieldHc = 603"]
    )
    ebus.read_register = AsyncMock(
        side_effect=lambda circuit, name, *args, **kwargs: native_answer if name == "YieldHc" else None
    )
    ebus.read_temporary_definition = AsyncMock(return_value=wide_answer)
    coordinator.ebus = ebus
    return coordinator, ebus


# Intent: from the find line `hmu YieldHc = 603` (cache 603) to the value Home Assistant gets: two polls end at 66139
#         and ebusd's 603 never comes back, while `find` keeps listing it.
# Why: issue #303 - the sensor read 603 instead of 66139 kWh; the counter guard must not revert to the native value.
async def test_issue303_two_polls_end_at_the_full_value() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator, ebus = _coordinator(tmpdir, "66139")
        seen = [(await coordinator._async_update_data())["ebusd"].get("hmu.YieldHc.value") for _ in range(3)]

    assert seen[1:] == ["66139", "66139"]
    assert "603" not in seen
    assert ebus.read_temporary_definition.await_count >= 1
    assert not any(call.args[1] == "YieldHc" for call in ebus.read_register.await_args_list)


# Intent: a graph seeded from the cache (no scan rows) still keeps ebusd's 603 out of the first discovery.
# Why: issue #303 - the cache seed carries no scan identity, so the plan from that graph was empty after a restart.
def test_issue303_cache_seeded_graph_still_rewrites_the_line() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator, _ebus = _coordinator(tmpdir, "66139")
        coordinator._graph = _graph("hmu YieldHc = 603")
        coordinator._graph.scan_identities = ()

        rewritten = coordinator._overlay_wide_find([SCAN_HMU00, "hmu YieldHc = 603"])

    assert "hmu YieldHc = no data stored" in rewritten


# Intent: when ebusd refuses `read -def`, the native message is read and shown as before.
# Why: ebusd without `--enabledefine` answers `ERR: option not enabled` to `read -def`; without the fallback the
#      counter would stay unknown for good.
@pytest.mark.parametrize("refusal", ["ERR: option not enabled", "ERR: command not enabled"])
async def test_issue303_refused_read_def_falls_back_to_native(refusal: str) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator, ebus = _coordinator(tmpdir, refusal)
        seen = [(await coordinator._async_update_data())["ebusd"].get("hmu.YieldHc.value") for _ in range(2)]

    assert seen[-1] == "603"
    assert coordinator._wide_read_plan() == {}


# Intent: a timeout of the full-width read never falls back to the native message.
# Why: a bus error says nothing about the layout; reading ebusd's UIN then would bring 603 back.
async def test_issue303_timeout_does_not_fall_back() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator, ebus = _coordinator(tmpdir, None)
        ebus.read_temporary_definition = AsyncMock(side_effect=TimeoutError("timeout"))

        with pytest.raises(TimeoutError):
            await coordinator._read_active("hmu", "YieldHc")

    ebus.read_register.assert_not_awaited()
    assert coordinator._wide_read_plan() != {}


# Intent: initial discovery builds its graph from rewritten find lines, so ebusd's 603 never seeds an entity.
# Why: the plan-check of #303 found that discovery reads `find` on its own; every find consumer needs the overlay.
async def test_issue303_discovery_sees_the_rewritten_line() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator, ebus = _coordinator(tmpdir, "66139")
        coordinator._graph = None
        discovery = tc.DISCOVERY.DiscoveryService(ebus, find_filter=coordinator._overlay_wide_find)

        graph = await discovery.discover()

    assert "hmu.YieldHc" not in graph.raw_registers
    assert "hmu.YieldHc" in graph.placeholder_registers

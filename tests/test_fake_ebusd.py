"""Tests for fake ebusd server used as test fixture."""

from __future__ import annotations

import asyncio
import sys

import pytest

# Load ebus_service module
from tests import _component_loader  # noqa: F401 — loads the shared modules once
from tests.fake_ebusd import FakeEbusdServer, load_discovery_dump, load_find_lines

EBUS = sys.modules["vaillant_ebus.backend.ebus_service"]
# Intent: fake-server integration tests use a short quiet interval for their single-burst replies.
# Why: avoid waiting one second after each fake `find` while keeping the production timeout unchanged.
EBUS.MULTILINE_RESPONSE_TIMEOUT = 0.01
EbusService = EBUS.EbusService


# Fixture loads aroTHERM data
# Intent: the default aroTHERM fixture loads a non-empty register set that includes Broadcast.Outsidetemp.
# Why: ensures the core fake-ebusd fixture backing most integration tests stays valid.
async def test_arotherm_fixture_loads() -> None:
    async with FakeEbusdServer() as server:
        assert server.register_count > 0
        assert ("Broadcast", "Outsidetemp") in server._registers


# All fixtures load without error
# Intent: every listed community fixture loads at least its minimum register count through FakeEbusdServer.
# Why: guards all community fixtures against parse or format regressions in one parametrized sweep.
@pytest.mark.parametrize(
    "fixture,min_registers",
    [
        ("arotherm_find.txt", 50),
        ("community/basv_find.txt", 50),
        ("community/v32_find.txt", 5),
        ("community/flexotherm_discovery.yaml", 50),
        ("community/arotherm_plus_2zone_discovery.yaml", 50),
        ("community/arotherm_plus_basv3_discovery.yaml", 50),
        ("community/arotherm_pro7_discovery.yaml", 5),
        ("community/flexocompact_find.txt", 50),
        ("community/arotherm_ecotec_discovery.yaml", 50),
        ("community/arotherm_plus_prenergy_discovery.yaml", 50),
        ("community/arotherm_plus_cooling_run_discovery.yaml", 50),
        ("community/arotherm_plus_hwc_run_discovery.yaml", 50),
        ("community/flexotherm_ctlv2_cooling_discovery.yaml", 50),
        ("community/geniaset_bass3_discovery.yaml", 50),
        ("community/flexotherm_133_cooling_discovery.yaml", 50),
        ("community/flexotherm_vwf1174_issue134_2026-09-15_162647.yaml", 50),
        ("community/hmux0_issue171_2026-10-03_094933_discovery.yaml", 100),
        ("community/hmu_e7000_discussion31_2026-10-04_113747_discovery.yaml", 50),
        ("community/arotherm_pro7_quiet_off_idle_discovery.yaml", 50),
        ("community/arotherm_pro7_quiet_off_heating_discovery.yaml", 50),
        ("community/arotherm_pro7_quiet_on_heating_discovery.yaml", 50),
        ("community/arotherm_pro7_issue101_2026-09-15_203102_discovery.yaml", 50),
        ("community/flexotherm_issue102_2026-09-12_161841_discovery.yaml", 50),
        ("community/flexotherm_issue102_2026-09-16_103411_discovery.yaml", 50),
        ("community/flexotherm_issue102_2026-09-17_090525_discovery.yaml", 50),
        ("community/arotherm_hmux0_dhw_holiday_discovery.yaml", 50),
        ("community/ecotec_vrt380_15700_discovery.yaml", 50),
        ("community/ecotec_vrt380_ctlv2_discovery.yaml", 50),
        ("community/hmux0_issue99_2026-09-10_233024.yaml", 50),
        ("community/hmux0_issue99_2026-09-13_173740.yaml", 50),
        ("community/arotherm_pro35_issue99_2026-09-13_162416.yaml", 50),
        ("community/eloblock_ve28_issue111_2026-09-11_193100.yaml", 20),
        ("community/ecotec_vrt380_issue109_2026-09-11_230710.yaml", 50),
        ("community/ecotec_vrt380_issue109_2026-09-13_033552.yaml", 50),
        ("community/f34_issue152_v190_before_cleanup_discovery.yaml", 100),
        ("community/f34_issue152_v190_after_cleanup_discovery.yaml", 100),
        ("community/f34_issue152_v192_before_cleanup_discovery.yaml", 100),
        ("community/f34_issue152_v192_after_cleanup_discovery.yaml", 100),
        ("community/basv3_issue31_2026-09-17_203723_discovery.yaml", 100),
        ("community/hmux0_issue161_2026-09-28_154109_discovery.yaml", 100),
        ("community/ctlv0_pr164_2026-10-02_161025_discovery.yaml", 100),
        ("community/hmux0_sw0407_issue175_2026-10-09_115534_discovery.yaml", 100),
        ("community/hmux0_sw0406_discussion185_2026-10-08_184332_discovery.yaml", 100),
        ("community/hmux0_sw0406_issue186_2026-10-11_143454_discovery.yaml", 100),
        ("community/hmux0_sw0502_issue252_2026-11-20_080932_discovery.yaml", 100),
        ("community/ctlv3_sw0808_issue256_2026-11-23_discovery.yaml", 100),
        ("community/hmu00_sw0517_issue259_2026-11-26_091330_discovery.yaml", 100),
        ("community/vrc700_issue217_2026-11-03_122414_discovery.yaml", 100),
        ("community/saunier_duval_f34_issue152_2026-11-25_v1161_discovery.yaml", 100),
    ],
)
async def test_all_fixtures_load(fixture: str, min_registers: int) -> None:
    async with FakeEbusdServer(fixture) as server:
        assert server.register_count >= min_registers, f"{fixture}: got {server.register_count} registers"


# Discovery-dump YAML fixtures expose their metadata and raw find lines
# Intent: load_find_lines on a discovery-dump YAML yields raw find lines containing ctlv3 and scan.15.
# Why: confirms discovery-dump fixtures expose their raw find lines to tests.
def test_load_discovery_dump_metadata() -> None:
    dump = load_find_lines("community/flexotherm_discovery.yaml")
    assert dump
    assert any("ctlv3" in line for line in dump)
    assert any("scan.15" in line for line in dump)


# Intent: the F34 issue #152 fixture preserves the BAI/BASS3 topology and the
# absence of ctlv2/hmu discovery records that exposed stale cache aliases.
# Why: the cache-pruning regression must use the complete community capture,
# not a hand-trimmed synthetic register list.
def test_f34_issue152_fixture_preserves_real_topology() -> None:
    lines = load_find_lines("community/f34_issue152_v192_before_cleanup_discovery.yaml")
    assert any(line.startswith("scan.08") and "BAI00;0503;9602" in line for line in lines)
    assert any(line.startswith("scan.15") and "BASS3;0708;4304" in line for line in lines)
    assert not any(line.lower().startswith("ctlv2 ") for line in lines)
    assert not any(line.lower().startswith("hmu ") for line in lines)


# dumpvalues.yaml records field names for multi-field registers
# Intent: every field listed in MULTI_FIELD_MAP for each circuit/register exists in dumpvalues.yaml.
# Why: keeps the documented multi-field reference in sync with the fake-ebusd multi-field map (case-insensitive, like
#      ebusd's field lookup; the map uses the integration's lower-case field keys of issue #306).
def test_dumpvalues_field_names_match_multi_field_map() -> None:
    from tests.fake_ebusd import MULTI_FIELD_MAP

    dump = load_discovery_dump("community/dumpvalues.yaml")
    assert "ebusd/hmux0" in dump
    for (circuit, name), fields in MULTI_FIELD_MAP.items():
        reg_fields = dump.get(f"ebusd/{circuit}", {}).get(name)
        if reg_fields is None:
            reg_fields = dump.get("ebusd/hmux0", {}).get(name)
        assert reg_fields is not None, f"{circuit}.{name} ontbreekt in dumpvalues.yaml"
        # ebusd field names are case-insensitive; the map spells them the way the integration's field keys do.
        dump_fields = {str(dump_field).casefold() for dump_field in reg_fields}
        for field in fields:
            assert field.casefold() in dump_fields, f"{circuit}.{name} field {field} ontbreekt in dumpvalues.yaml"


# state returns acquired message
# Intent: sending "state" to the fake server returns a response containing "signal acquired".
# Why: matches the ebusd handshake that EbusService relies on to treat the bus as connected.
async def test_state_command() -> None:
    async with FakeEbusdServer() as server:
        r, w = await asyncio.open_connection("127.0.0.1", server.port)
        w.write(b"state\n")
        await w.drain()
        resp = (await r.readline()).decode().strip()
        assert "signal acquired" in resp
        w.close()


# info returns version string
# Intent: sending "info" returns a response containing "ebusd".
# Why: verifies the version handshake used to detect a live ebusd connection.
async def test_info_command() -> None:
    async with FakeEbusdServer() as server:
        r, w = await asyncio.open_connection("127.0.0.1", server.port)
        w.write(b"info\n")
        await w.drain()
        resp = (await r.readline()).decode().strip()
        assert "ebusd" in resp
        w.close()


# read returns value for known register
# Intent: reading Broadcast.Outsidetemp returns a non-empty value that is not "no data stored".
# Why: ensures known registers resolve to data rather than the no-data sentinel.
async def test_read_known_register() -> None:
    async with FakeEbusdServer() as server:
        r, w = await asyncio.open_connection("127.0.0.1", server.port)
        w.write(b"read -c Broadcast Outsidetemp\n")
        await w.drain()
        resp = (await r.readline()).decode().strip()
        assert resp and resp not in ("", "no data stored")
        w.close()


# read returns empty for unknown register
# Intent: reading a non-existent register returns an empty response.
# Why: pins the not-found behavior EbusService must treat as unavailable rather than a value.
async def test_read_unknown_register() -> None:
    async with FakeEbusdServer() as server:
        r, w = await asyncio.open_connection("127.0.0.1", server.port)
        w.write(b"read -c hmu NonExistentRegister\n")
        await w.drain()
        resp = (await r.readline()).decode().strip()
        assert resp == ""
        w.close()


# write stores value, read-back returns it
# Intent: a write returns "done" and a subsequent read returns the value that was written.
# Why: guarantees the write/read-back semantics the integration's verified writes depend on.
async def test_write_then_read() -> None:
    async with FakeEbusdServer() as server:
        r, w = await asyncio.open_connection("127.0.0.1", server.port)
        w.write(b"write -c hmu SetMode test_value\n")
        await w.drain()
        assert (await r.readline()).decode().strip() == "done"
        w.write(b"read -c hmu SetMode\n")
        await w.drain()
        assert (await r.readline()).decode().strip() == "test_value"
        w.close()


# find dumps all fixture lines, subsequent commands work
# Intent: "f" streams more than 50 find lines and the server still answers a following state command.
# Why: ensures the fake server handles multi-line find output and remains usable afterward.
async def test_find_multi_line() -> None:
    async with FakeEbusdServer() as server:
        r, w = await asyncio.open_connection("127.0.0.1", server.port)
        w.write(b"f\n")
        await w.drain()
        count = 0
        while True:
            try:
                line = await asyncio.wait_for(r.readline(), timeout=0.3)
                if not line:
                    break
                count += 1
            except TimeoutError:
                break
        assert count > 50, f"Expected >50 find lines, got {count}"
        # Next command still works
        w.write(b"state\n")
        await w.drain()
        assert "signal acquired" in (await r.readline()).decode().strip()
        w.close()


# define returns done
# Intent: a define command returns "done".
# Why: supports tests that exercise runtime register definitions.
async def test_define_command() -> None:
    async with FakeEbusdServer() as server:
        r, w = await asyncio.open_connection("127.0.0.1", server.port)
        w.write(b"define -r r5,ctlv2,z1RoomHumidity,...\n")
        await w.drain()
        assert (await r.readline()).decode().strip() == "done"
        w.close()


# The fake server works with the real EbusService
# Intent: the real EbusService can connect, find registers, read
# Broadcast.Outsidetemp, and write hmu.SetMode against the fake server.
# Why: end-to-end contract test proving the fake server is compatible with production transport code.
async def test_with_real_ebus_service() -> None:
    async with FakeEbusdServer() as fake:
        ebus = EbusService(host="127.0.0.1", port=fake.port)
        await ebus.connect()

        regs = await ebus.find_registers()
        assert len(regs) > 0

        val = await ebus.read_register("Broadcast", "Outsidetemp")
        assert val is not None

        result = await ebus.write_register("hmu", "SetMode", "auto 17")
        assert result.success

        await ebus.disconnect()


# Field-level read for known multi-field register
# Intent: field-level reads of hmu.SetMode return releaseCooling "0" and hcmode,
# while an unknown field falls back to the full value string.
# Why: pins field extraction and the full-value fallback for an unrecognized field name.
async def test_field_level_read_releasecooling() -> None:
    async with FakeEbusdServer() as fake:
        ebus = EbusService(host="127.0.0.1", port=fake.port)
        await ebus.connect()
        val = await ebus.read_register("hmu", "SetMode", "releaseCooling")
        assert val == "0"
        val = await ebus.read_register("hmu", "SetMode", "hcmode")
        assert val is not None
        val = await ebus.read_register("hmu", "SetMode", "nonexistent")
        assert val == "water;-;-;132;1;1;1;1;0;0"  # falls back to full value
        await ebus.disconnect()


# Field-level read for non-existent register returns None
# Intent: a field read on the non-existent hmu.Status00.defrost returns None.
# Why: guards against fabricating a value for an absent register or field.
async def test_field_level_read_nonexistent() -> None:
    async with FakeEbusdServer() as fake:
        ebus = EbusService(host="127.0.0.1", port=fake.port)
        await ebus.connect()
        val = await ebus.read_register("hmu", "Status00", "defrost")
        assert val is None
        await ebus.disconnect()


# Field-level read of hmu.Status01 flow/return temp (issue #51)
# Intent: reading hmu.Status01 temp, temp_1, and pumpstate from the basv3 fixture returns 39.5, 40.5, and "off".
# Why: verifies field-split reads for the Status01 multi-field register (issue #51).
async def test_field_level_read_status01() -> None:
    async with FakeEbusdServer("community/arotherm_plus_basv3_discovery.yaml") as fake:
        ebus = EbusService(host="127.0.0.1", port=fake.port)
        await ebus.connect()
        flow = await ebus.read_register("hmu", "Status01", "temp")
        assert flow == "39.5"
        ret = await ebus.read_register("hmu", "Status01", "temp_1")
        assert ret == "40.5"
        pump = await ebus.read_register("hmu", "Status01", "pumpstate")
        assert pump == "off"
        await ebus.disconnect()


# Community basv system works with ebus service
# Intent: the real EbusService finds a basv circuit in the community basv fixture.
# Why: ensures the basv community capture works through the production transport.
async def test_basv_with_ebus_service() -> None:
    async with FakeEbusdServer("community/basv_find.txt") as fake:
        ebus = EbusService(host="127.0.0.1", port=fake.port)
        await ebus.connect()
        regs = await ebus.find_registers()
        # Check that basv circuit appears in find output
        has_basv = any("basv" in line for line in regs)
        assert has_basv
        await ebus.disconnect()

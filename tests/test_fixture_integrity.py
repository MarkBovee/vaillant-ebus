"""Fixture-integrity guardrails for the RC3 test suite.

Fixtures are test inputs, not unquestionable truth. These tests protect the
authoritative real-world captures from silent stripping: the issue #99 HMUX0
captures must keep the spurious ``ctlv2`` records that reproduce the DHW
routing regression, and every discovery-dump fixture must keep provenance
metadata plus at least one raw find-line set.

A stripped fixture can still be technically valid while losing the input
condition a regression test depends on. That was the RC2 lesson: a sanitized
capture made the suite pass for the wrong reason.
"""

from __future__ import annotations

import hashlib
import struct

import pytest

from tests.fake_ebusd import FIXTURES_DIR, load_discovery_dump, load_find_lines
from tests.test_entity_factory import DiscoveryService

ISSUE99_DUMPS = (
    "community/hmux0_issue99_2026-09-10_170850.yaml",
    "community/hmux0_issue99_2026-09-10_173229.yaml",
)

ISSUE129_DUMP = "community/saunier_duval_f34_issue129_discovery.yaml"
ISSUE32_DUMP = "community/ctlv3_hmux0_vwzio_issue32_2026-09-22_134029_discovery.yaml"
ISSUE161_STATE_CAPTURE_PROVENANCE = {
    "community/hmux0_issue161_2026-09-30_130640_discovery.yaml": (
        "https://github.com/user-attachments/files/32861111/discovery_dump_2026-09-30_130640.yaml",
        "4bb284505a81b71c68d2ceba590301ae550c4f1c1ba84c041893eeaafc9130fb",
    ),
    "community/hmux0_issue161_2026-09-30_132044_discovery.yaml": (
        "https://github.com/user-attachments/files/32861100/discovery_dump_2026-09-30_132044.yaml",
        "b28482a7a5a0cc07be75e032c6268a235c89ff5e5c827ba135b71c584d59d40e",
    ),
    "community/hmux0_issue161_2026-09-30_154054_discovery.yaml": (
        "https://github.com/user-attachments/files/32861120/discovery_dump_2026-09-30_154054.yaml",
        "4f58364bcf5bb82822480e99533215b2ff94c0e8b7667dd3da248ffff592720d",
    ),
    "community/hmux0_issue161_2026-09-30_161313_discovery.yaml": (
        "https://github.com/user-attachments/files/32861117/discovery_dump_2026-09-30_161313.yaml",
        "4b7da7a3cb4864f942ddfcae296d16fd8ffb1301f7ed96a6ed2335e68d099029",
    ),
}
# Release 1.11.2 captures are byte-for-byte copies of the attachments the reporters posted.
RELEASE_1112_CAPTURE_PROVENANCE = {
    "community/hmux0_sw0407_issue175_2026-10-09_115534_discovery.yaml": (
        "https://github.com/user-attachments/files/33245155/discovery_dump_2026-10-09_115534.yaml",
        "722e144c07f73096f5d390d8843b0ce9efaa18691500e7503da411fa93b9e2af",
        "MF=Vaillant;ID=HMUX0;SW=0407;HW=0504",
    ),
    "community/hmux0_sw0406_discussion185_2026-10-08_184332_discovery.yaml": (
        "https://github.com/user-attachments/files/33214639/discovery_dump_2026-10-08_184332.yaml",
        "06abd1e941f038d4e232a0c80b265e6636971c57ee443dddcd625bd0300b6058",
        "MF=Vaillant;ID=HMUX0;SW=0406;HW=0504",
    ),
    "community/hmux0_sw0406_issue186_2026-10-11_143454_discovery.yaml": (
        "https://github.com/user-attachments/files/33303149/discovery_dump_2026-10-11_143454_bereinigt.yaml",
        "9192fb99f4766bc3b85955c0601cf97807772c40e4c9c98ddb5b2d327df281d1",
        "MF=Vaillant;ID=HMUX0;SW=0406;HW=0504",
    ),
}
# Release 1.12.0 captures are byte-for-byte copies of the attachments the reporters posted.
RELEASE_1120_CAPTURE_PROVENANCE = {
    "community/hmux0_sw0406_issue188_2026-10-13_092007_discovery.yaml": (
        "https://github.com/user-attachments/files/33372709/discovery_dump_2026-10-13_092007_bereinigt.yaml",
        "fbe9d12562c57595e1077ceff5313ec3aea29b63ecf2aff1366c6843681cdd7a",
        "MF=Vaillant;ID=HMUX0;SW=0406;HW=0504",
    ),
    # Release 1.13.4: issue #102 heating start, a byte-for-byte copy of the reporter's attachment.
    "community/hmu00_issue102_heating_start_2026-10-25_090329_discovery.yaml": (
        "https://github.com/user-attachments/files/34155524/discovery_dump_2026-10-25_090329.yaml",
        "eebf8d40c225f2ac5d653317e8b3f11426818d3292cf64a85d940b6ad1c038b2",
        "MF=Vaillant;ID=HMU00;SW=0308;HW=0403",
    ),
    # Release 1.15.0: issue #205 and discussion #31, two SW0406 units on a stock ebusd configuration, byte-for-byte
    # copies of the reporters' attachments. They back the SW0406 active definitions of issue #205.
    "community/hmux0_sw0406_issue205_2026-11-17_155315_discovery.yaml": (
        "https://github.com/user-attachments/files/34977017/discovery_dump_2026-11-17_155315.yaml",
        "c8199c07ea298b12420a5c471cfc4eaa61dac4feb1581c1256d54692a6bf2099",
        "MF=Vaillant;ID=HMUX0;SW=0406;HW=0504",
    ),
    "community/hmux0_sw0406_discussion31_2026-11-17_153929_discovery.yaml": (
        "https://github.com/user-attachments/files/34976421/discovery_dump_2026-11-17_153929.yaml",
        "9501cc20eaadd60fd2b6c5f390b2cc87a10e14109b339aca79c9ee28c4c53ee5",
        "MF=Vaillant;ID=HMUX0;SW=0406;HW=0504",
    ),
    # Release 1.16.3: discussion #31, HMUX0 SW0502 + CTLV3 SW0813 on the R91g community CSV (system-wide holiday
    # dates, no HwcHoliday*), a byte-for-byte copy of the reporter's attachment. Backs the water heater without away.
    "community/hmux0_sw0502_ctlv3_r91g_discussion31_2026-11-26_201727_discovery.yaml": (
        "https://github.com/user-attachments/files/35480897/discovery_dump.txt",
        "a72cdd2255daf7c572717676132166b3e9b58773609bf5a61fae9fa59fc887eb",
        "MF=Vaillant;ID=HMUX0;SW=0502;HW=0504",
    ),
    # Release 1.16.4: issue #260, a SW0406 bus where ebusd still lists our definitions, byte-for-byte copy.
    "community/hmux0_sw0406_issue260_2026-11-28_113730_discovery.yaml": (
        "https://github.com/user-attachments/files/35545524/discovery_dump_2026-11-28_113730.yaml",
        "5e9d89ab525550b695602f3e8610847c3c8b9135e21c5fbbeb2cc85d94399af2",
        "MF=Vaillant;ID=HMUX0;SW=0406;HW=0504",
    ),
}
# Byte-exact copies of community captures taken from a zip attachment: fixture -> (zip URL, member, sha256).
ZIP_CAPTURE_PROVENANCE = {
    "community/saunier_duval_f34_issue191_2026-10-20_094755_discovery.yaml": (
        "https://github.com/user-attachments/files/33707108/f34-v1.12.2.zip",
        "f34-v1.12.2/discovery_dump_2026-10-20_094755_idle_purged_capture30.yaml",
        "8a6191fa6f65dc7e2e04e8612f2c653075aac331bd0ef9754c18bd6181a70cc0",
    ),
}
NEW_CAPTURE_PROVENANCE = {
    "community/arotherm_pro7_issue101_2026-09-15_203102_discovery.yaml": (
        "https://github.com/user-attachments/files/32255148/discovery_dump_2026-09-15_203102Whisper.switch.no.heat.yaml",
        "5a1d38d2827be6c7ae64bf10579225462b24f688b6f966aa2503678ad78092fe",
    ),
    "community/flexotherm_issue102_2026-09-12_161841_discovery.yaml": (
        "https://github.com/user-attachments/files/32144671/discovery_dump_2026-09-12_161841.yaml",
        "f9066c18ac4dd667b70742c61f3fb28703c8057bf1b97571e8fe07a7909648a2",
    ),
    "community/flexotherm_issue102_2026-09-16_103411_discovery.yaml": (
        "https://github.com/user-attachments/files/32278895/discovery_dump_2026-09-16_103411.yaml",
        "52f02d20da8af282cea92a1c346a04880b511c0340821b1a7bacefa353a18e9c",
    ),
    "community/flexotherm_issue102_2026-09-17_090525_discovery.yaml": (
        "https://github.com/user-attachments/files/32323735/discovery_dump_2026-09-17_090525.yaml",
        "f24a5d76854b6c019a72548bf44ed75a467b9931d031d2de788a9a51a881c7ea",
    ),
    "community/basv3_issue31_2026-09-17_203723_discovery.yaml": (
        "https://github.com/user-attachments/files/32352593/discovery_dump_2026-09-17_203723.txt",
        "ae16159d3d49d1b912a1fcfff27928477000df8c6643700dc57e8d3db82c260c",
    ),
    "community/hmux0_issue161_2026-09-28_154109_discovery.yaml": (
        "https://github.com/user-attachments/files/32752518/homeassistantvaillant_ebusdiscovery_dump_2026-09-28_154109.yaml",
        "fbe37286c636ff97baec883dbc25faa2d227898a830b8b921faeaed748d41b8a",
    ),
    "community/ctlv0_pr164_2026-10-02_161025_discovery.yaml": (
        "https://github.com/user-attachments/files/32965931/discovery_dump_2026-10-02_161025.yaml",
        "cfb23b3d6b4e77c6d413870db024bdceb2338c8f342103a10216db5397961a79",
    ),
}


# Intent: the real issue #99 captures keep the spurious ctlv2 records that reproduce the DHW routing bug.
# Why: a fixture stripped of the ctlv2 pollution silently loses the regression condition, so
#      the suite would pass even when logical ctlv2 wrongly resolves to ctlv3 at runtime.
@pytest.mark.parametrize("fixture", ISSUE99_DUMPS)
def test_issue99_dumps_keep_spurious_ctlv2_pollution(fixture: str) -> None:
    dump = load_discovery_dump(fixture)
    for label in ("raw_find_lines", "raw_find_lines_after"):
        lines = dump.get(label) or []
        ctlv2 = [line for line in lines if line.strip().startswith("ctlv2 ")]
        assert ctlv2, f"{fixture}: {label} lost the ctlv2 pollution records"
        # The runtime probe/cooling registers that create the bare node.
        assert any("ManualCoolingStartDate" in line for line in ctlv2)
        assert any("z1RoomHumidity" in line for line in ctlv2)
    # The post-definition probe leaves invalid-position errors on the spurious node.
    after_lines = dump.get("raw_find_lines_after") or []
    assert any("ERR: invalid position" in line for line in after_lines)


# Intent: the real issue #99 captures keep ctlv3 as the actual control/DHW register owner.
# Why: stripping ctlv3 ownership would let a wrong resolution pass for the wrong reason.
@pytest.mark.parametrize("fixture", ISSUE99_DUMPS)
def test_issue99_dumps_keep_ctlv3_control_ownership(fixture: str) -> None:
    graph = DiscoveryService.build_device_graph(load_find_lines(fixture, after=True))
    assert graph.nodes["ctlv3"].device_type.name == "HEATING_CONTROLLER"
    assert graph.raw_registers["ctlv3.HwcOpMode"] == "auto"
    assert graph.raw_registers["ctlv3.HwcSFMode"] == "auto"
    assert graph.heating_controller_result().circuit == "ctlv3"
    assert graph.resolve_circuit_result("ctlv2").circuit == "ctlv3"


# Intent: discovery exposes the bare ctlv2 node while resolution routes logical ctlv2 to ctlv3.
# Why: establishes both halves of the regression condition: the pollution exists AND the fix routes
#      DHW reads to the controller that owns the control registers.
@pytest.mark.parametrize("fixture", ISSUE99_DUMPS)
def test_issue99_dumps_expose_spurious_node_but_resolve_to_ctlv3(fixture: str) -> None:
    graph = DiscoveryService.build_device_graph(load_find_lines(fixture, after=True))
    assert "ctlv2" in graph.nodes
    assert "ctlv2.HwcOpMode" not in graph.raw_registers
    assert graph.raw_registers["ctlv3.HwcOpMode"] == "auto"
    assert graph.resolve_circuit_result("ctlv2").circuit == "ctlv3"


# Intent: the issue #99 captures retain the HMUX0 heat-pump topology that the bug depends on.
# Why: the routing regression only reproduces on the HMUX0/CTLV3 combination, so the topology
#      (scan identity and the rejected RunDataReturnTemp layout) must not be stripped.
@pytest.mark.parametrize("fixture", ISSUE99_DUMPS)
def test_issue99_dumps_keep_hmux0_topology(fixture: str) -> None:
    graph = DiscoveryService.build_device_graph(load_find_lines(fixture, after=True))
    assert graph.nodes["hmux0"].device_type.name == "HEAT_PUMP"
    assert graph.nodes["hmux0"].scan_type.upper() == "HMUX0"
    assert "hmux0.RunDataReturnTemp" in graph.placeholder_registers
    assert "hmux0.RunDataReturnTemp" not in graph.raw_registers


# Intent: the issue #129 capture keeps the BASS3 Zone 2 ownership and unavailable day setpoint evidence.
# Why: the reasonable Zone 2 0x22 assumption must not survive if the source capture is reduced.
def test_issue129_dump_keeps_zone2_evidence() -> None:
    dump = load_discovery_dump(ISSUE129_DUMP)
    lines = dump.get("raw_find_lines") or []
    assert any("scan.15" in line and "BASS3;0708;4304" in line for line in lines)
    assert any(line.startswith("bass Z2OpMode =") for line in lines)
    assert any(line.startswith("bass Z2RoomTemp = 24.6875") for line in lines)
    assert any(line.startswith("bass Z2DayTemp = no data stored") for line in lines)


# Intent: the complete discussion #32 capture retains every section and candidate row used by the release plan.
# Why: a trimmed dump could hide missing B509/B516/B524 evidence or make the
#      HMUX0 SW0302 gate pass for the wrong reason.
def test_issue32_dump_keeps_complete_candidate_evidence() -> None:
    dump = load_discovery_dump(ISSUE32_DUMP)
    metadata = dump["metadata"]
    configs = metadata["ebusd_info"]["loaded_configs"]

    assert metadata["dump_version"] == 4
    assert metadata["source"].endswith("/32515826/Discovery.dump.for.vaillant_ebus.txt")
    assert metadata["source_sha256"] == "c891b30640b4c7ba0c8eefc6dc144efd6791e1bd3ba6673cbf9e5fca091a1c24"
    assert configs["08"]["scanned"] == "MF=Vaillant;ID=HMUX0;SW=0302;HW=0504"
    assert configs["15"]["scanned"] == "MF=Vaillant;ID=CTLV3;SW=0808;HW=8004"
    assert configs["76"]["scanned"] == "MF=Vaillant;ID=VWZIO;SW=0302;HW=0504"

    assert len(dump["raw_find_lines"]) == 578
    assert len(dump["raw_find_lines_after"]) == 578
    assert len(dump["before_registers"]) == 706
    assert len(dump["after_registers"]) == 706
    assert len(dump["grab"]) == 202
    assert len(dump["unknown_telegrams"]) == 68
    assert len(dump["labeled_telegrams"]) == 131
    assert any(item["request"] == "f108b509055402005b0d" for item in dump["unknown_telegrams"])
    assert any(item["request"] == "f108b509055402000d0a" for item in dump["unknown_telegrams"])
    assert any(item["request"] == "f108b50905540200c509" for item in dump["unknown_telegrams"])


# Intent: the discussion #31 BASV3 capture retains the invalid B524 response evidence.
# Why: these short replies are the exact condition that made runtime r5 definitions poll forever.
def test_issue31_basv3_dump_keeps_b524_invalid_position_evidence() -> None:
    fixture = "community/basv3_issue31_2026-09-17_203723_discovery.yaml"
    dump = load_discovery_dump(fixture)
    configs = dump["metadata"]["ebusd_info"]["loaded_configs"]

    assert configs["15"]["scanned"] == "MF=Vaillant;ID=BASV3;SW=0708;HW=4304"
    for raw_lines in (dump["raw_find_lines"], dump["raw_find_lines_after"]):
        invalid_state_registers = [
            line for line in raw_lines if line.startswith("basv3 Hc") and "ERR: invalid position" in line
        ]
        assert len(invalid_state_registers) == 12


# Intent: the issue #161 capture retains the exact SW0407/HW0504 telemetry candidates.
# Why: the passive definitions are scoped to these request/response bytes and must not be generalized to another scan.
def test_issue161_dump_keeps_hmux0_status_and_telemetry_candidates() -> None:
    dump = load_discovery_dump("community/hmux0_issue161_2026-09-28_154109_discovery.yaml")
    configs = dump["metadata"]["ebusd_info"]["loaded_configs"]
    assert configs["08"]["scanned"] == "MF=Vaillant;ID=HMUX0;SW=0407;HW=0504"
    assert configs["76"]["scanned"] == "MF=Vaillant;ID=VWZIO;SW=0500;HW=0504"
    assert len(dump["raw_find_lines"]) == 493
    assert len(dump["raw_find_lines_after"]) == 493

    rows = {item["request"]: item for item in dump["unknown_telegrams"]}
    expected = {
        "f108b509055402008813": ("0e020188136400ffffffffffffffff", "311"),
        "f108b509055402000d0a": ("0802010d0a00000000", "311"),
        "f108b509055402005b0d": ("0802015b0d00000041", "3051"),
        "f108b50905540200c509": ("080201c50900000000", "361"),
        "f108b51a0405ff3546": ("0aff083e8e010000000000", "51"),
        "f108b51a0405ff354a": ("0aff080700000000000000", "51"),
        "f108b51a0405ff354b": ("0aff080700000000000000", "51"),
        "f108b51a0405ff3702": ("0aff083e2e020000000000", "51"),
        "f108b51a0405ff3704": ("0aff083e38030000000000", "51"),
        "f108b51a0405ff3705": ("0aff083e0b030000000000", "51"),
        "f108b51a0405ff370b": ("0aff084852000000000000", "50"),
        "f176b511021801": ("09000000000000000000", "51"),
        "f176b511021802": ("09004500000002000000", "51"),
        "f176b511021803": ("0101", "51"),
        "f176b5160114": ("09000000a04000000000", "3003"),
    }
    for request, (response, count) in expected.items():
        item = rows[request]
        assert item["resp"] == response
        assert item["count"] == count


# Intent: issue #161's four later captures remain byte-for-byte copies of the attached complete dumps.
# Why: the state-correlated power and heater-counter evidence depends on original scan, find, and grab data.
@pytest.mark.parametrize(("fixture", "source"), ISSUE161_STATE_CAPTURE_PROVENANCE.items())
def test_issue161_state_captures_match_source_digests(fixture: str, source: tuple[str, str]) -> None:
    source_url, expected_sha256 = source
    path = FIXTURES_DIR / fixture
    dump = load_discovery_dump(fixture)

    assert source_url.startswith("https://github.com/user-attachments/files/")
    assert hashlib.sha256(path.read_bytes()).hexdigest() == expected_sha256
    assert dump["metadata"]["dump_version"]
    assert dump["raw_find_lines"]
    assert dump["raw_find_lines_after"]


# Intent: the issue #161 gateway payloads decode to the expected values under the documented B509/B51A layouts.
# Why: exact addresses alone do not prove offsets, signedness, scaling, or the station-power interpretation.
def test_issue161_passive_payloads_decode_to_plausible_values() -> None:
    dump = load_discovery_dump("community/hmux0_issue161_2026-09-28_154109_discovery.yaml")
    rows = {item["request"]: item for item in dump["unknown_telegrams"]}

    status = bytes.fromhex(rows["f108b509055402008813"]["resp"])
    assert int.from_bytes(status[5:7], "little") == 100

    power = bytes.fromhex(rows["f108b509055402005b0d"]["resp"])
    assert struct.unpack("<f", power[5:9])[0] == 8.0

    d2c_values = {
        "f108b51a0405ff3546": 24.875,
        "f108b51a0405ff354a": 0.0,
        "f108b51a0405ff354b": 0.0,
        "f108b51a0405ff3702": 34.875,
        "f108b51a0405ff3704": 51.5,
        "f108b51a0405ff3705": 48.6875,
    }
    for request, expected in d2c_values.items():
        response = bytes.fromhex(rows[request]["resp"])
        assert int.from_bytes(response[4:6], "little", signed=True) / 16 == expected

    pressure = bytes.fromhex(rows["f108b51a0405ff370b"]["resp"])
    assert int.from_bytes(pressure[4:6], "little") / 10 == 8.2

    station_power = bytes.fromhex(rows["f176b5160114"]["resp"])
    assert struct.unpack("<f", station_power[2:6])[0] / 1000 == 0.005


# Intent: every discovery-dump fixture carries provenance metadata and at least one find-line set.
# Why: a dump without metadata or raw lines cannot serve as compatibility evidence, and a capture
#      that was trimmed to nothing would otherwise slip through unnoticed.
def test_discovery_dump_fixtures_carry_provenance_and_lines() -> None:
    dumps = sorted((FIXTURES_DIR / "community").glob("*_discovery.yaml"))
    assert dumps, "expected community discovery fixtures"
    for path in dumps:
        dump = load_discovery_dump(str(path))
        raw = dump.get("raw_find_lines") or dump.get("raw_find_lines_after")
        assert raw, f"{path.name} has no raw find lines"
        metadata = dump.get("metadata") or {}
        assert metadata.get("dump_version") or metadata.get("source"), (
            f"{path.name} lacks provenance metadata (dump_version/source)"
        )


# Intent: new issue captures retain their immutable attachment reference and original content digest.
# Why: dump_version describes the format, while source metadata proves which community capture justified the evidence.
@pytest.mark.parametrize(("fixture", "expected"), NEW_CAPTURE_PROVENANCE.items())
def test_new_capture_provenance_matches_downloaded_attachment(fixture: str, expected: tuple[str, str]) -> None:
    source, source_sha256 = expected
    metadata = load_discovery_dump(fixture)["metadata"]

    assert metadata["source"] == source
    assert metadata["source_sha256"] == source_sha256


# Intent: the 1.11.2 captures remain byte-for-byte copies of the attached dumps and keep their HMUX0 scan identity.
# Why: the SW0406/SW0407 evidence (config provenance, telegram rows) depends on the original scan, find and grab data.
@pytest.mark.parametrize(("fixture", "expected"), RELEASE_1112_CAPTURE_PROVENANCE.items())
def test_release_1112_captures_match_source_digests(fixture: str, expected: tuple[str, str, str]) -> None:
    source_url, expected_sha256, expected_scan = expected
    dump = load_discovery_dump(fixture)

    assert source_url.startswith("https://github.com/user-attachments/files/")
    assert hashlib.sha256((FIXTURES_DIR / fixture).read_bytes()).hexdigest() == expected_sha256
    assert dump["metadata"]["ebusd_info"]["loaded_configs"]["08"]["scanned"] == expected_scan
    assert dump["raw_find_lines"]


# Intent: the 1.12.0 captures remain byte-for-byte copies of the attached dumps and keep their HMUX0 scan identity.
# Why: the SW0406 float layout of the flow and return temperature is only proven by the original telegram rows.
@pytest.mark.parametrize(("fixture", "expected"), RELEASE_1120_CAPTURE_PROVENANCE.items())
def test_release_1120_captures_match_source_digests(fixture: str, expected: tuple[str, str, str]) -> None:
    source_url, expected_sha256, expected_scan = expected
    dump = load_discovery_dump(fixture)

    assert source_url.startswith("https://github.com/user-attachments/files/")
    assert hashlib.sha256((FIXTURES_DIR / fixture).read_bytes()).hexdigest() == expected_sha256
    assert dump["metadata"]["ebusd_info"]["loaded_configs"]["08"]["scanned"] == expected_scan
    assert dump["raw_find_lines"]


# Intent: the SW0406 stock-config capture keeps the three telegrams that prove the 4-byte float layout (issue #188).
# Why: the flow and return temperature answer `00 80 05 42` and `00 00 ec 41`; a trimmed dump would hide the evidence.
def test_issue188_capture_keeps_float_temperature_and_power_telegrams() -> None:
    dump = load_discovery_dump("community/hmux0_sw0406_issue188_2026-10-13_092007_discovery.yaml")
    rows = {item["request"]: item["resp"] for item in dump["labeled_telegrams"]}

    assert dump["metadata"]["grab_status"] == "continued"
    assert dump["metadata"]["integration_version"] == "1.11.2"
    assert "loaded" not in dump["metadata"]["ebusd_info"]["loaded_configs"]["08"]
    assert rows["3108b50905540200fc08"] == "080201fc0800800542"
    assert rows["3108b509055402000609"] == "08020106090000ec41"
    assert rows["f108b509055402005b0d"] == "0802015b0d09517044"
    assert "hmux0 RunDataFlowTemp = -" in dump["raw_find_lines"]


# Intent: the compressor-run capture keeps the raw grab rows and the exact candidate telegrams behind release 1.11.2.
# Why: Status01, Status00 and B512/030f0001 are only justified by these payloads; a trimmed copy would mislead.
def test_issue175_capture_keeps_candidate_telegrams() -> None:
    dump = load_discovery_dump("community/hmux0_sw0407_issue175_2026-10-09_115534_discovery.yaml")
    rows = {item["request"]: item["resp"] for item in dump["unknown_telegrams"]}

    assert dump["metadata"]["grab_status"] == "continued"
    assert len(dump["raw_find_lines"]) == 504 and len(dump["unknown_telegrams"]) == 26
    assert rows["1008b5110101"] == "093b38620dff5d01003a"
    assert rows["f108b5110101"] == "093b38620dff5d01003a"
    assert rows["1076b5110101"] == "093c38620dff5d00003a"
    assert rows["1008b5110100"] == "09d901140c040900000c"
    assert rows["f108b5110100"] == "09da01140c040900000c"
    assert rows["1076b512030f0001"] == "07e90200e00114ff"


# Intent: list the `hmux0` rows of a dump's raw find output.
# Why: the number of rows shows whether ebusd loaded a full 08.hmux0.csv or only the energy counters.
def _hmux0_find_rows(dump: dict) -> list[str]:
    return [line for line in dump["raw_find_lines"] if line.startswith("hmux0 ")]


# Intent: the two SW0406 captures keep the config provenance that tells a default ebusd setup from a full hmux0 CSV.
# Why: issues #185/#188 hinge on address 08 having no usable 08.hmux0.csv; the loaded_configs record is the proof.
def test_sw0406_captures_keep_hmux0_config_provenance() -> None:
    stock = load_discovery_dump("community/hmux0_sw0406_discussion185_2026-10-08_184332_discovery.yaml")
    full_csv = load_discovery_dump("community/hmux0_issue171_2026-10-03_094933_discovery.yaml")
    local = load_discovery_dump("community/hmux0_sw0406_issue186_2026-10-11_143454_discovery.yaml")

    assert "loaded" not in stock["metadata"]["ebusd_info"]["loaded_configs"]["08"]
    assert full_csv["metadata"]["ebusd_info"]["loaded_configs"]["08"]["loaded"] == ["vaillant/08.hmux0.csv"]
    assert local["metadata"]["ebusd_info"]["loaded_configs"]["08"]["loaded"] == ["vaillant/08.hmux0.csv"]
    assert len(_hmux0_find_rows(stock)) == 9
    assert len(_hmux0_find_rows(full_csv)) == 91
    assert any(line.startswith("hmu YieldHcDay = 17.7") for line in local["raw_find_lines"])


# Intent: captures taken from a zip attachment stay byte-for-byte copies of the zip member.
# Why: the issue #191 read-error evidence (`Z2RoomTemp` unreadable for one discovery) only exists in the original lines.
@pytest.mark.parametrize(("fixture", "expected"), ZIP_CAPTURE_PROVENANCE.items())
def test_zip_captures_match_source_digests(fixture: str, expected: tuple[str, str, str]) -> None:
    source_url, member, expected_sha256 = expected

    assert source_url.startswith("https://github.com/user-attachments/files/") and member.endswith(".yaml")
    assert hashlib.sha256((FIXTURES_DIR / fixture).read_bytes()).hexdigest() == expected_sha256
    assert load_discovery_dump(fixture)["raw_find_lines"]

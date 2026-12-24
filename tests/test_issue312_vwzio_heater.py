"""VWZIO HW5103 backup heater counters (issue #312, frames of upstream PR #598)."""

from __future__ import annotations

from datetime import datetime

import yaml

from tests.backend_loader import load_backend
from tests.fake_ebusd import FIXTURES_DIR

DISCOVERY = load_backend("discovery_service")
RUNTIME = load_backend("runtime_definitions")
REREAD = load_backend("reread_plan")

NOW = datetime(2026, 1, 15, 12)
NAMES = ("RunStatsImmersionHeaterHc", "RunStatsImmersionHeaterHwc", "ImmersionHeaterHours", "ImmersionHeaterPower")


# Intent: the bus of a heat pump with a VWZIO of one firmware.
# Why: the gate is the scan identity of the station.
def _graph(sw: str):
    return DISCOVERY.DiscoveryService.build_device_graph(
        [
            "scan.08  = Vaillant;HMU00;0901;5103",
            f"scan.76  = Vaillant;VWZIO;{sw};5103",
            "vwzio Status01 = 30.0;29.0;5.0;45.0;44.0;on",
        ]
    )


# Intent: SW0901 and SW0902 get the four heater reads, and they are re-read on the energy interval.
# Why: the definitions are plain `r`, which ebusd never polls.
def test_heater_counters_are_defined_and_re_read() -> None:
    for sw in ("0901", "0902"):
        graph = _graph(sw)
        definitions = {d.split(",")[2]: d for d in RUNTIME.build_runtime_defines(graph, NOW)}

        assert all(definitions[name].startswith("r,vwzio,") for name in NAMES)
        reads = REREAD.plan_rereads(graph, definitions, include_energy=True)
        assert {("vwzio", name) for name in NAMES} <= set(reads)


# Intent: SW0905 and SW0500 get none of them.
# Why: nothing shows these frames answered there.
def test_other_firmwares_get_no_heater_counters() -> None:
    for sw in ("0905", "0500"):
        definitions = {d.split(",")[2] for d in RUNTIME.build_runtime_defines(_graph(sw), NOW) if d.startswith("r,")}

        assert not definitions & set(NAMES)


# Intent: the captured replies decode to the values the pull request reports with the defined layout.
# Why: the definitions rest on these frames.
def test_captured_replies_match_the_layout() -> None:
    capture = yaml.safe_load((FIXTURES_DIR / "community/vwzio_hw5103_pr598_b511_stats.yaml").read_text())
    definitions = {d.split(",")[2]: d for d in RUNTIME.build_runtime_defines(_graph("0902"), NOW)}

    for reply in capture["b51a_replies"]:
        assert f",B51A,{reply['request'][6:]},value,,IGN:3,,,,value,,UIN," in definitions[reply["register"]]
        data = bytes.fromhex(reply["response"])[1:]
        assert int.from_bytes(data[3:5], "little") == reply["value"]

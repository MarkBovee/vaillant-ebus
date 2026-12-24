"""HMUX0 SW0303 compressor counters and run statistics (issue #313)."""

from __future__ import annotations

from datetime import datetime

from tests.backend_loader import load_backend

DISCOVERY = load_backend("discovery_service")
RUNTIME = load_backend("runtime_definitions")
REREAD = load_backend("reread_plan")

NOW = datetime(2026, 1, 15, 12)
# The reporter's bus: ebusd has no configuration for this heat pump.
LINES = (
    "scan.08  = Vaillant;HMUX0;0303;0504",
    "scan.15  = Vaillant;CTLV3;0808;8004",
    "ctlv3 Z1OpMode = auto",
)
NAMES = ("CompressorHc", "CompressorHwc", "RunStatsCompressorHours", "RunStatsCompressorStarts")


# Intent: the runtime definitions for a bus, keyed by register name.
# Why: each test asks which counters are defined.
def _definitions(*lines: str) -> dict[str, str]:
    graph = DISCOVERY.DiscoveryService.build_device_graph(list(lines))
    return {definition.split(",")[2]: definition for definition in RUNTIME.build_runtime_defines(graph, NOW)}


# Intent: a SW0303 heat pump gets the counters, read actively and re-read on the energy interval.
# Why: its ebusd configuration has none of them.
def test_sw0303_gets_counters_that_are_re_read() -> None:
    definitions = _definitions(*LINES)

    assert all(definitions[name].startswith("r,hmux0,") for name in NAMES)
    graph = DISCOVERY.DiscoveryService.build_device_graph(list(LINES))
    reads = REREAD.plan_rereads(graph, definitions, include_energy=True)
    assert {("hmux0", name) for name in NAMES} <= set(reads)


# Intent: the second discovery, which lists our own counters, builds them again; a loaded CSV and SW0302 get none.
# Why: the gate must not read our own names as ebusd's configuration, and SW0302 has no evidence.
def test_counter_gate() -> None:
    lines = LINES
    listed = [f"hmux0 {name} = no data stored" for name in NAMES]

    assert all(name in _definitions(*lines, *listed) for name in NAMES)
    assert "CompressorHc" not in _definitions(*lines, "hmux0 RunDataSomethingElse = 1")
    assert "CompressorHc" not in _definitions(*(line.replace(";0303;", ";0302;") for line in lines))

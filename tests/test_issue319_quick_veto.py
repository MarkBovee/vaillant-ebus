"""Quick veto duration and end on BASV and CTLV0 controllers whose ebusd configuration lacks them (issue #319)."""

from __future__ import annotations

from datetime import datetime

from tests.backend_loader import load_backend
from tests.fake_ebusd import load_find_lines

DISCOVERY = load_backend("discovery_service")
RUNTIME = load_backend("runtime_definitions")
REREAD = load_backend("reread_plan")

NOW = datetime(2026, 1, 15, 12)
BASV2 = "community/arotherm_basv_boost_off_discovery.yaml"


# Intent: the graph of a capture, optionally with more `find` lines.
# Why: the second discovery lists the integration's own definitions.
def _graph(fixture: str, *extra: str):
    return DISCOVERY.DiscoveryService.build_device_graph([*load_find_lines(fixture), *extra])


# Intent: the quick veto definitions of a build.
# Why: the builder returns every definition of the bus.
def _veto(definitions: list[str]) -> list[str]:
    return [definition for definition in definitions if "QuickVeto" in definition]


# Intent: a BASV2 without the duration gets it, plus the end date and time, on its own circuit.
# Why: without them the climate entity refuses a quick veto.
def test_basv_gets_the_missing_quick_veto_registers() -> None:
    definitions = _veto(RUNTIME.build_runtime_defines(_graph(BASV2), NOW))

    assert "r,basv,Z1QuickVetoDuration,Z1QuickVetoDuration,31,15,B524,020003002600,value,,IGN:4,,,,value,,EXP" in (
        definitions
    )
    assert "w,basv,Z1QuickVetoDuration,Z1QuickVetoDuration,31,15,B524,020103002600,value,,EXP" in definitions
    assert not [definition for definition in definitions if definition.startswith("w") and "Duration" not in definition]


# Intent: a second discovery that lists our own definitions builds the same set.
# Why: a gate that reads them as ebusd's own would drop the set (the 1.16.0 bug).
def test_second_discovery_builds_the_same_set() -> None:
    graph = _graph(BASV2)
    first = _veto(RUNTIME.build_runtime_defines(graph, NOW))
    names = {(parts[1], parts[2]) for parts in (definition.split(",") for definition in first)}
    listed = _graph(BASV2, *(f"{circuit} {name} = no data stored" for circuit, name in names))
    own = frozenset(f"{circuit}.{name}".casefold() for circuit, name in names)

    assert _veto(RUNTIME.build_runtime_defines(listed, NOW, runtime_defined=own)) == first


# Intent: registers ebusd's own configuration lists are not redefined, and a CTLV2 gets none.
# Why: `define -r` would replace ebusd's polled message with a plain one.
def test_native_registers_and_other_controllers_are_left_alone() -> None:
    assert _veto(RUNTIME.build_runtime_defines(_graph("community/arotherm_plus_basv3_discovery.yaml"), NOW)) == []
    assert _veto(RUNTIME.build_runtime_defines(_graph("community/arotherm_pro7_discovery.yaml"), NOW)) == []


# Intent: the listed duration and end are re-read on the energy interval.
# Why: the definitions are plain `r`, so ebusd never polls them.
def test_quick_veto_registers_are_re_read() -> None:
    graph = _graph(BASV2, "basv Z1QuickVetoDuration = 3")

    assert ("basv", "Z1QuickVetoDuration") in REREAD.plan_rereads(graph, {}, include_energy=True)

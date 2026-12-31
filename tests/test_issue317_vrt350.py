"""VRT 350 room controller (scan id `35000`, issue #317): recognition, re-reads and no writes of its DHW mode."""

from __future__ import annotations

from datetime import datetime

from tests.backend_loader import load_backend
from tests.fake_ebusd import load_find_lines

DISCOVERY = load_backend("discovery_service")
FACTORY = load_backend("entity_factory")
MODELS = load_backend("models")
REREAD = load_backend("reread_plan")
RUNTIME = load_backend("runtime_definitions")

FIXTURE = "community/vrc350_issue179_2026-10-06_082936_discovery.yaml"


# Intent: the graph of the reporter's VRT 350 bus.
# Why: the controller shares its identity over two scan addresses, which a hand-built graph would not show.
def _graph():
    return DISCOVERY.DiscoveryService.build_device_graph(load_find_lines(FIXTURE))


# Intent: scan id `35000` is the heating controller of the bus.
# Why: without it the boiler interface was taken for the controller.
def test_vrt350_is_the_heating_controller() -> None:
    controller = _graph().heating_controller_result().node

    assert controller is not None
    assert (controller.circuit, controller.scan_type) == ("350", "35000")


# Intent: the plain-`r` values are re-read on the energy interval, only for names ebusd lists on that circuit.
# Why: ebusd never polls them, so each froze at its first read.
def test_vrt350_plain_reads_are_re_read_on_the_energy_interval() -> None:
    graph = _graph()

    energy = REREAD.plan_rereads(graph, {}, include_energy=True)

    assert {("350", "HwcOPMode"), ("350", "DisplayedRoomTemp"), ("350", "Hc1OPMode")} <= set(energy)
    assert ("350", "HwcOPMode") not in REREAD.plan_rereads(graph, {}, include_energy=False)


# Intent: another controller lists no VRT 350 re-reads.
# Why: the names (`Time`, `CirPump`) also exist elsewhere.
def test_other_controllers_get_no_vrt350_reads() -> None:
    graph = DISCOVERY.DiscoveryService.build_device_graph(
        ["scan.15  = Vaillant;CTLV2;0514;1104", "ctlv2 DisplayedRoomTemp = 20.0", "ctlv2 Time = 10:00"]
    )

    assert ("ctlv2", "DisplayedRoomTemp") not in REREAD.plan_rereads(graph, {}, include_energy=True)


# Intent: the DHW mode of a VRT 350 is a read-only sensor.
# Why: its values number differently from a VRC 700 (0 off, 1 on, 2 auto) and no write is tested.
def test_vrt350_dhw_mode_is_read_only() -> None:
    entities = FACTORY.EntityFactoryService().generate(_graph())

    mode = [e for e in entities if e.circuit == "350" and e.name == "HwcOPMode"]
    assert [(e.entity_type, e.meta.writable) for e in mode] == [("sensor", False)]


# Intent: no B524 definition is sent to a VRT 350.
# Why: it answers B524 with `00`.
def test_vrt350_gets_no_b524_definitions() -> None:
    definitions = RUNTIME.build_runtime_defines(_graph(), datetime(2026, 1, 15, 12))

    assert not [d for d in definitions if ",B524," in d and d.split(",")[1] == "350"]


# Intent: names an earlier version defined on the boiler interface stay withheld there.
# Why: ebusd keeps them until it restarts, and they would show as sensors that never get a value.
def test_old_definitions_on_the_boiler_interface_stay_withheld() -> None:
    withheld: set[tuple[str, str]] = set()

    RUNTIME.build_runtime_defines(_graph(), datetime(2026, 1, 15, 12), withheld)

    assert {("350", "manualcoolingstartdate"), ("bai", "manualcoolingstartdate")} <= withheld


# Intent: a whole-day message gives its slots and day selector; unused pairs are dropped.
# Why: `-:-` and a pair with the same start and end both mean no slot.
def test_day_message_parsing() -> None:
    timer = load_backend("timer_program")

    slots, selector = timer.parse_day_message("06:00;16:20;22:00;22:00;-:-;-:-;Mo_Fr")

    assert [(slot.start.hour, slot.end.hour) for slot in slots] == [(6, 16)]
    assert selector == "Mo_Fr"
    assert timer.parse_day_message("no data stored") is None
    assert timer.parse_day_message(None) is None


# Intent: the three programs of a VRT 350 are whole-day messages, read-only, and re-read on the energy interval.
# Why: ebusd defines them as plain `r`, and no write of them is tested.
def test_vrt350_programs_are_read_only_and_re_read() -> None:
    graph = _graph()
    profiles = load_backend("hardware_profiles")

    programs = profiles.day_message_programs(graph)

    assert programs == {("350", "HcTimer"), ("350", "HwcTimer"), ("350", "CcTimer")}
    assert {("350", "hctimer"), ("350", "hwctimer"), ("350", "cctimer")} <= RUNTIME.read_only_timer_programs(graph)
    reads = REREAD.plan_rereads(graph, {}, include_energy=True)
    assert len([name for circuit, name in reads if circuit == "350" and "Timer_" in name]) == 21


# Intent: a controller with per-slot messages has no whole-day programs.
# Why: basv and bass also list the combined names; their programs are read per slot.
def test_other_controllers_have_no_whole_day_programs() -> None:
    graph = DISCOVERY.DiscoveryService.build_device_graph(
        load_find_lines("community/arotherm_plus_basv3_discovery.yaml")
    )

    assert load_backend("hardware_profiles").day_message_programs(graph) == frozenset()


# Intent: the boiler's cooling date names left over from an earlier definition get no entity; other boiler values do.
# Why: they stayed without a value until ebusd restarted.
def test_withheld_names_without_a_value_get_no_entity() -> None:
    entities = FACTORY.EntityFactoryService().generate(_graph())

    assert not [entity for entity in entities if "ManualCooling" in entity.unique_id]
    assert [entity for entity in entities if entity.circuit == "bai"]


# Intent: a leftover zone 1 definition on the boiler interface does not hide the controller's heating circuit settings.
# Why: ebusd keeps `bai.z1RoomHumidity` until it restarts; its empty zone 1 removed every `Hc1*` entity (#317).
def test_boiler_leftover_zone_line_keeps_the_heating_circuit_settings() -> None:
    lines = [
        line.replace("350 Hc1DayTemp = no data stored", "350 Hc1DayTemp = 21.0")
        for line in load_find_lines(FIXTURE)
    ]
    graph = DISCOVERY.DiscoveryService.build_device_graph(lines)

    entities = FACTORY.EntityFactoryService().generate(graph)

    assert graph.nodes["z1"].registers == ["bai.z1RoomHumidity"]
    assert [e for e in entities if e.circuit == "350" and e.name == "Hc1DayTemp"]


# Intent: an empty zone of the controller itself still hides its heating circuit.
# Why: the owner check must not bring back the entities of a zone that has no data.
def test_empty_zone_of_the_controller_hides_its_heating_circuit() -> None:
    graph = DISCOVERY.DiscoveryService.build_device_graph(
        ["scan.15  = Vaillant;CTLV2;0514;1104", "ctlv2 Z2DayTemp = 21.0", "ctlv2 Hc2FlowTempDesired = 30.0"]
    )

    entities = FACTORY.EntityFactoryService().generate(graph)

    assert not graph.nodes["z2"].has_data
    assert not [e for e in entities if e.name == "Hc2FlowTempDesired"]

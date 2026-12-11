"""Pure tests for the fallback read planner, driven by real community captures."""

from __future__ import annotations

import dataclasses
from datetime import datetime

import pytest

from tests.backend_loader import load_backend
from tests.fake_ebusd import load_find_lines

DISCOVERY = load_backend("discovery_service")
MAPPING = load_backend("mapping")
MODELS = load_backend("models")
PLANNER = load_backend("fallback_planner")
RUNTIME = load_backend("runtime_definitions")

HMUX0_SW0406 = "community/hmux0_issue171_2026-10-03_094933_discovery.yaml"
FLEXOTHERM = "community/flexotherm_discovery.yaml"


# Intent: build the device graph of a fixture from its post-define find lines.
# Why: the planner decides on the state after the integration's own define pass.
def _graph(fixture: str) -> object:
    return DISCOVERY.DiscoveryService.build_device_graph(load_find_lines(fixture, after=True))


# Intent: run the fallback planner on a graph, with a resolver that returns the circuit the graph really has.
# Why: tests need the planner's decision for a fixture without Home Assistant or a coordinator.
def _plan(graph: object, definitions: dict[str, str] | None = None, **kwargs: object) -> list[tuple[str, str]]:
    find_keys = set(graph.raw_registers) | set(graph.placeholder_registers)

    # Intent: resolve a circuit name to the node the graph actually holds.
    # Why: it mirrors the coordinator's alias resolution, so the test never assumes a literal circuit.
    def resolve(circuit: str) -> str | None:
        return next((node for node in graph.nodes if node.casefold() == circuit.casefold()), None)

    return PLANNER.plan_fallback_reads(graph, find_keys, definitions or {}, resolve, MAPPING.REGISTER_MAP, **kwargs)


# Intent: copy a graph with the HMUX0 node and its scan row set to one firmware revision.
# Why: the gate test needs one capture under several revisions without hand-editing a fixture.
def _with_hmux0_firmware(graph: object, sw: str) -> object:
    """Return a copy of the graph whose HMUX0 node and scan row both report firmware ``sw``."""
    nodes = dict(graph.nodes)
    nodes["hmux0"] = dataclasses.replace(nodes["hmux0"], scan_sw=sw)
    rows = tuple(
        dataclasses.replace(row, scan_sw=sw) if row.scan_type.casefold() == "hmux0" else row
        for row in graph.scan_identities
    )
    return dataclasses.replace(graph, nodes=nodes, scan_identities=rows)


# Intent: the HMUX0 precise temperatures are read actively only for the evidenced firmware revisions.
# Why: other revisions returned absurd values (issue #99); plain-`r` registers need an explicit read (#171).
@pytest.mark.parametrize(("sw", "expected"), [("0406", True), ("0303", True), ("0302", False), ("0407", False)])
def test_precise_temperatures_follow_the_firmware_gate(sw: str, expected: bool) -> None:
    plan = _plan(_with_hmux0_firmware(_graph(HMUX0_SW0406), sw))

    for name in ("RunDataFlowTemp", "RunDataReturnTemp"):
        assert (("hmux0", name) in plan) is expected, (sw, name)


# Intent: a passive (`u`) runtime definition is never read actively; an active (`r`) one is not blocked by it.
# Why: passive definitions decode gateway traffic and must cost no bus requests.
@pytest.mark.parametrize(("access", "planned"), [("u", False), ("r", True)])
def test_passive_definitions_are_not_polled(access: str, planned: bool) -> None:
    graph = _graph(FLEXOTHERM)
    baseline = _plan(graph)
    assert ("hmu", "SourceTempInput") in baseline  # precondition: the register is normally planned
    definition = f"{access},hmu,SourceTempInput,SourceTempInput,31,8,B51A,05ff3222,value"

    plan = _plan(graph, {f"{access}.hmu.SourceTempInput": definition})

    assert (("hmu", "SourceTempInput") in plan) is planned


# Intent: energy counters (plain-`r` B516 definitions) are re-read on request, only when active and on a known circuit.
# Why: ebusd never polls plain-`r` registers; passive or unknown-circuit definitions must not create reads.
def test_energy_counter_rereads_require_active_b516_definition_on_known_circuit() -> None:
    graph = _graph(FLEXOTHERM)
    definitions = {
        "r.hmu.ZzEnergy": "r,hmu,ZzEnergy,ZzEnergy,31,08,B516,1001ffff0205,value",
        "u.hmu.ZzPassive": "u,hmu,ZzPassive,ZzPassive,f1,08,B516,14,value",
        "r.nowhere.ZzOrphan": "r,nowhere,ZzOrphan,ZzOrphan,31,08,B516,1001ffff0305,value",
        "r.hmu.ZzStatus": "r,hmu,ZzStatus,ZzStatus,31,08,B511,07,value",
    }

    without_flag = _plan(graph, definitions)
    with_flag = _plan(graph, definitions, include_energy=True)

    # The discovered heat pump counters of issue #233 (and the SW0308 start counter of this capture) also run on the
    # energy interval; they are not definitions.
    # The slow heat pump live values of issue #259 follow the energy interval too.
    discovered = {
        ("hmu", name)
        for name in RUNTIME.HEAT_PUMP_PLAIN_READ_ENERGY_REGISTERS
        | RUNTIME.HEAT_PUMP_LIVE_ENERGY_REGISTERS
        | {"StatCompressorStarts", "StatCompressorHours", "StatBuildingPumpHours"}
        | {"StatBuildingPumpStarts", "StatEEVSteps"}
    }
    errors = {("hmu", "Currenterror"), ("ctlv3", "Currenterror")}  # issue #267, its own re-read rule
    # The plain-`r` controller values and heat pump run data have their own re-read rules on this interval.
    plain = {
        read
        for rule in load_backend("reread_plan").REREAD_RULES
        if rule.issue in ("#227 controller", "#227 run data")
        for read in rule.nominate(graph, definitions)
    }
    assert set(with_flag) - set(without_flag) - discovered - errors - plain == {("hmu", "ZzEnergy")}
    assert set(without_flag) <= set(with_flag)


# Intent: schedule the new active VWZIO B516 totals only on their witnessed HW5103 revisions.
# Why: ebusd does not poll plain-r definitions, and the SW0902 split remains an evidence-limited assumption.
@pytest.mark.parametrize(
    ("sw", "expected_names"),
    [
        ("0901", {"StatElectricEnergySum"}),
        ("0902", {"StatElectricEnergySum", "StatElectricEnergySumHc", "StatElectricEnergySumHwc"}),
        ("0905", {"StatElectricEnergySum"}),
    ],
)
def test_issue278_vwzio_b516_definitions_are_reread_on_energy_interval(sw: str, expected_names: set[str]) -> None:
    find_lines = [f"scan.76 = MF=Vaillant;ID=VWZIO;SW={sw};HW=5103"]
    graph = DISCOVERY.DiscoveryService.build_device_graph(find_lines)
    definitions = RUNTIME.build_runtime_defines(graph, datetime(2026, 12, 1, 12, 0))
    assert not any(
        definition.startswith(("r,vwz,Status01,", "r,vwzio,Status01,")) for definition in definitions
    )
    runtime = {
        f"{parts[0]}.{parts[1]}.{parts[2]}": definition
        for definition in definitions
        if len(parts := definition.split(",")) >= 3 and parts[1] == "vwzio"
    }

    planned = _plan(graph, runtime, include_energy=True)

    selectors = {
        "StatElectricEnergySum": "1000ffff03000000",
        "StatElectricEnergySumHc": "1000ffff03030000",
        "StatElectricEnergySumHwc": "1000ffff03040000",
    }
    for name in expected_names:
        parts = runtime[f"r.vwzio.{name}"].split(",")
        assert parts[:8] == ["r", "vwzio", name, name, "31", "76", "B516", selectors[name]]
        assert parts[8:11] == ["ign", "", "IGN:7"]
        assert parts[14:19] == ["value", "", "EXP", "1000", "kWh"]
    planned_energy_names = {name for circuit, name in planned if circuit == "vwzio" and name.startswith("StatElectric")}
    assert planned_energy_names == expected_names
    assert ("vwzio", "Status01") not in planned
    assert not any(name == "StatElectricEnergySumCool" for _, name in planned)
    assert all(runtime[f"r.vwzio.{name}"].split(",", 1)[0] == "r" for name in expected_names)
    assert not any(
        parts[1] == "vwzio" and "Cool" in parts[2]
        for definition in definitions
        if len(parts := definition.split(",")) >= 3
    )

    after_defines = DISCOVERY.DiscoveryService.build_device_graph(
        [*find_lines, *(f"vwzio {name} = no data stored" for name in expected_names)]
    )
    after_definitions = RUNTIME.build_runtime_defines(after_defines, datetime(2026, 12, 1, 12, 0))
    after_b516_names = {
        parts[2]
        for definition in after_definitions
        if len(parts := definition.split(",")) >= 8 and parts[1] == "vwzio" and parts[6] == "B516"
    }
    assert after_b516_names == expected_names


# Intent: leave the existing SW0500 station and VWZ00 module outside the new B516 runtime-definition gate.
# Why: only the three observed VWZIO HW5103 revisions support this counter family.
@pytest.mark.parametrize(
    "fixture",
    [
        "community/hmux0_issue171_2026-10-03_094933_discovery.yaml",
        "community/hmu00_issue102_heating_start_2026-10-25_090329_discovery.yaml",
    ],
)
def test_issue278_vwzio_b516_definitions_stay_absent_on_other_stations(fixture: str) -> None:
    graph = _graph(fixture)
    definitions = RUNTIME.build_runtime_defines(graph, datetime(2026, 12, 1, 12, 0))

    assert not any(
        definition.split(",")[2] in {"StatElectricEnergySum", "StatElectricEnergySumHc", "StatElectricEnergySumHwc"}
        and definition.split(",")[1].casefold() in {"vwzio", "vwz"}
        for definition in definitions
    )


# Intent: placeholder registers are only planned when requested, and never twice or as field keys.
# Why: placeholder polling runs on a slower interval, and a candidate may be nominated by several paths.
def test_placeholder_reads_need_the_flag_and_are_deduplicated() -> None:
    graph = _graph(FLEXOTHERM)

    default = _plan(graph)
    with_placeholders = _plan(graph, include_placeholders=True)

    assert len(with_placeholders) > len(default)
    assert len(with_placeholders) == len(set(with_placeholders))
    assert not any("." in name for _, name in with_placeholders)


# Intent: registers named in skip_reads and registers ebusd reported as errors are never planned.
# Why: a register that failed or was explicitly excluded must not be probed again by the same cycle.
def test_skip_reads_and_error_registers_are_excluded() -> None:
    graph = _graph(FLEXOTHERM)
    target = ("hmu", "SourceTempInput")
    assert target in _plan(graph)

    assert target not in _plan(graph, skip_reads={"HMU.sourcetempinput"})

    errored = dataclasses.replace(graph, error_registers={"hmu.SourceTempInput"})
    assert target not in _plan(errored)


# Intent: plan the discovered energy integral only when the existing bus-safety gates allow it.
# Why: faster rereads must not poll missing, passive, withheld, or error-marked registers.
def test_issue259_energy_integral_respects_polling_guards() -> None:
    graph = _graph("community/hmu00_sw0517_issue259_2026-11-26_091330_discovery.yaml")
    circuit = graph.heat_pump_result().node.circuit
    target = (circuit, "EnergyIntegral")
    key = f"{circuit}.EnergyIntegral"
    assert target in _plan(graph)

    absent = dataclasses.replace(
        graph,
        raw_registers={name: value for name, value in graph.raw_registers.items() if name.casefold() != key.casefold()},
        placeholder_registers={name for name in graph.placeholder_registers if name.casefold() != key.casefold()},
    )
    passive = {"u.energy": f"u,{circuit},EnergyIntegral,x,f1,08,B51A,05ff3221,value"}
    errored = dataclasses.replace(graph, error_registers={key})
    assert target not in _plan(absent)
    assert target not in _plan(graph, passive)
    assert target not in _plan(errored)
    assert target not in _plan(graph, withheld={(circuit.casefold(), "energyintegral")})


# Intent: a register whose cached ebusd value is an error is planned again when the caller asks for a retry.
# Why: issue #223 - one `ERR: read timeout` stayed in ebusd's cache, so the register was skipped on every poll and
# never read again; the placeholder interval now retries it.
def test_issue223_error_registers_are_planned_again_on_retry() -> None:
    graph = dataclasses.replace(_graph(FLEXOTHERM), error_registers={"hmu.SourceTempInput"})
    target = ("hmu", "SourceTempInput")

    assert target not in _plan(graph)
    assert target in _plan(graph, retry_reads={"HMU.sourcetempinput"})
    assert target not in _plan(graph, retry_reads={"hmu.FlowTemp"})


# Intent: the candidate circuit comes from where the register was discovered, filtered by role.
# Why: registers live under basv3/ctlv3/vwzio too; the literal map circuit must never be assumed.
def test_fallback_candidate_uses_discovered_owner_and_role() -> None:
    graph = _graph(HMUX0_SW0406)

    # Intent: resolve a circuit name to the node the graph actually holds.
    # Why: it mirrors the coordinator's alias resolution, so the test never assumes a literal circuit.
    def resolve(circuit: str) -> str | None:
        return next((node for node in graph.nodes if node.casefold() == circuit.casefold()), None)

    # `Errorhistory` is discovered under the controller; the logical `ctlv2` alias resolves to the owner.
    assert PLANNER.fallback_candidate(graph, lambda _c: "basv3", "ctlv2", "Errorhistory") == "basv3"
    # A resolver that points at a circuit not holding the register yields nothing.
    assert PLANNER.fallback_candidate(graph, lambda _c: "hmux0", "ctlv2", "Errorhistory") is None
    # A non-logical circuit with exactly one discovered owner of the name falls back to that owner.
    assert PLANNER.fallback_candidate(graph, resolve, "vwzio", "Status01") in {None, "vwzio"}
    # No graph, no candidate.
    assert PLANNER.fallback_candidate(None, resolve, "hmu", "Status00") is None


# Intent: build a small device graph from the given nodes and registers.
# Why: gate tests force one branch at a time and do not need a whole capture.
def _mini_graph(nodes: dict[str, object], raw: dict[str, str] | None = None, placeholders: set[str] | None = None):
    return MODELS.DeviceGraph(nodes=nodes, raw_registers=raw or {}, placeholder_registers=placeholders or set())


# Intent: build a device node of the given type for a mini graph.
# Why: it keeps the mini graphs in the tests short.
def _node(circuit: str, device_type: object, **kwargs: object) -> object:
    return MODELS.DeviceNode(circuit=circuit, device_type=device_type, **kwargs)


# Intent: run the planner on a mini graph; unless told otherwise the resolver knows no circuit.
# Why: it shows what the planner does when the coordinator cannot resolve an alias.
def _plan_mini(graph: object, resolve=None, **kwargs: object) -> list[tuple[str, str]]:
    find_keys = set(graph.raw_registers) | set(graph.placeholder_registers)
    return PLANNER.plan_fallback_reads(
        graph, find_keys, {}, resolve or (lambda _c: None), MAPPING.REGISTER_MAP, **kwargs
    )


# Intent: a placeholder is planned under its discovered circuit when the register map knows it through an alias,
# and only when that map entry is enabled and allows fallback reads.
# Why: ctlv3/basv3 controllers reuse ctlv2 metadata; unmapped, disabled or probe-blocked registers must stay unread.
def test_placeholder_reads_follow_alias_metadata_and_map_flags() -> None:
    ctlv3 = _node("ctlv3", MODELS.DeviceType.HEATING_CONTROLLER)
    placeholders = {
        "ctlv3.Z1ActualRoomTempDesired",  # mapped via ctlv2, enabled, fallback allowed
        "ctlv3.Hc1FlowTempCalc",  # mapped but fallback_read=False (unverified B524 state register)
        "ctlv3.NotInTheMap",  # no metadata at all
        "ctlv3.Foo.bar",  # field-shaped key
    }
    graph = _mini_graph({"ctlv3": ctlv3}, placeholders=placeholders)

    plan = _plan_mini(graph, resolve=lambda circuit: "ctlv3" if circuit == "ctlv2" else None, include_placeholders=True)

    assert ("ctlv3", "Z1ActualRoomTempDesired") in plan
    assert ("ctlv3", "Hc1FlowTempCalc") not in plan
    assert ("ctlv3", "NotInTheMap") not in plan
    assert not any("." in name for _, name in plan)
    skipped = _plan_mini(
        graph,
        resolve=lambda circuit: "ctlv3" if circuit == "ctlv2" else None,
        include_placeholders=True,
        skip_reads={"ctlv3.Z1ActualRoomTempDesired"},
    )
    assert ("ctlv3", "Z1ActualRoomTempDesired") not in skipped


# Intent: a placeholder that has since become a raw (live) register is not probed as a placeholder.
# Why: live registers are polled by ebusd; an extra active read would only add bus traffic.
def test_placeholder_that_became_live_is_not_probed() -> None:
    ctlv3 = _node("ctlv3", MODELS.DeviceType.HEATING_CONTROLLER)
    graph = _mini_graph(
        {"ctlv3": ctlv3},
        raw={"CTLV3.z1actualroomtempdesired": "21"},
        placeholders={"ctlv3.Z1ActualRoomTempDesired"},
    )

    plan = _plan_mini(graph, resolve=lambda c: "ctlv3" if c == "ctlv2" else None, include_placeholders=True)

    assert ("ctlv3", "Z1ActualRoomTempDesired") not in plan


# Intent: a non-logical circuit with one discovered owner of a register resolves to it; two owners do not.
# Why: without a role to filter by, ambiguity must fail closed instead of picking a circuit.
@pytest.mark.parametrize(("extra_owner", "expected"), [(False, "vwzio"), (True, None)])
def test_fallback_candidate_single_owner_of_unclassified_circuit(extra_owner: bool, expected: str | None) -> None:
    nodes = {"vwzio": _node("vwzio", MODELS.DeviceType.PASSIVE_COOLING)}
    raw = {"vwzio.ZzProbe": "1"}
    if extra_owner:
        nodes["vwz"] = _node("vwz", MODELS.DeviceType.PASSIVE_COOLING)
        raw["vwz.ZzProbe"] = "2"
    graph = _mini_graph(nodes, raw)

    assert PLANNER.fallback_candidate(graph, lambda _c: None, "vwzio", "ZzProbe") == expected


# Intent: the map-driven RunDataFlowTemp read follows the HMUX0 firmware gate even when `find` does not list it.
# Why: an HMUX0 alias key must not trigger an active B509 read on firmware without evidenced layout (#171).
@pytest.mark.parametrize(("sw", "expected"), [("0406", True), ("0302", False)])
def test_map_driven_flow_temp_read_is_firmware_gated(sw: str, expected: bool) -> None:
    graph = _with_hmux0_firmware(_graph(HMUX0_SW0406), sw)
    graph = dataclasses.replace(
        graph,
        raw_registers={k: v for k, v in graph.raw_registers.items() if not k.casefold().endswith(".rundataflowtemp")},
        placeholder_registers={k for k in graph.placeholder_registers if not k.casefold().endswith(".rundataflowtemp")},
    )

    # Intent: map the `hmu` alias and `hmux0` to the HMUX0 node and nothing else.
    # Why: the explicit read must follow the discovered owner, not a literal alias.
    def resolve(circuit: str) -> str | None:
        return "hmux0" if circuit.casefold() in {"hmu", "hmux0"} else None

    plan = PLANNER.plan_fallback_reads(
        graph,
        set(graph.raw_registers) | set(graph.placeholder_registers),
        {},
        resolve,
        {"hmu.RunDataFlowTemp": MODELS.RegisterMeta()},
    )

    assert (("hmux0", "RunDataFlowTemp") in plan) is expected


# Intent: interleaving visits every circuit in turn, keeps the order inside each circuit and drops nothing.
# Why: issue #193 - the bus guard needs errors from two circuits, and a plan grouped by circuit sent 77 reads to the
#      first circuit before the second one was asked.
def test_interleave_by_circuit_round_robins_and_keeps_every_read() -> None:
    reads = [("hmux0", "A"), ("hmux0", "B"), ("ctlv3", "C"), ("vwzio", "D"), ("hmux0", "E"), ("ctlv3", "F")]

    assert PLANNER.interleave_by_circuit(reads) == [
        ("hmux0", "A"),
        ("ctlv3", "C"),
        ("vwzio", "D"),
        ("hmux0", "B"),
        ("ctlv3", "F"),
        ("hmux0", "E"),
    ]
    assert PLANNER.interleave_by_circuit([]) == []


# Intent: the three controller registers that are no longer `r5` are read by the integration on the energy interval,
#         from the discovered controller, and only when their definition was accepted.
# Why: issue #193 - ebusd's own `r5` polling caused ~76k bus errors a day on a stuck adapter and ignored the bus
#      guard; as plain `r` nothing polls them, so without this read their values would freeze.
def test_controller_registers_moved_off_r5_are_reread_on_the_energy_interval() -> None:
    graph = _graph(FLEXOTHERM)
    runtime = load_backend("runtime_definitions")
    defines = runtime.build_runtime_defines(graph, __import__("datetime").datetime(2026, 1, 15, 12, 0))
    moved = [
        item
        for item in defines
        if item.split(",")[2] in runtime.INTEGRATION_POLLED_CONTROLLER_REGISTERS and item.startswith("r")
    ]
    assert len(moved) == 3 and all(item.startswith("r,") for item in moved)
    definitions = {f"r.{item.split(',')[1]}.{item.split(',')[2]}": item for item in moved}
    controller = graph.heating_controller_result().node.circuit
    expected = {(controller, name) for name in runtime.INTEGRATION_POLLED_CONTROLLER_REGISTERS}

    assert expected <= set(_plan(graph, definitions, include_energy=True))
    assert not expected & set(_plan(graph, {}, include_energy=True)) - set(_plan(graph, {}))
    assert not any(item.startswith("r5,") and item.split(",")[2] in expected for item in defines)


# Intent: a `PowerConsumptionHmu` that ebusd's own CSV lists is re-read on the energy interval under its discovered
#         circuit, not on the normal poll, and nothing is planned when the register is absent or passive.
# Why: issue #227 - on HMU00 HW5103 it is a plain `r` message in `08.hmu.HW5103.csv`; ebusd never polls it and the
#      map-driven pass skipped it because `find` lists it, so the entity stayed unknown forever.
def test_issue227_discovered_power_consumption_is_reread_on_energy_interval() -> None:
    hmu = _node("hmu", MODELS.DeviceType.HEAT_PUMP)
    graph = _mini_graph({"hmu": hmu}, raw={"hmu.PowerConsumptionHmu": "0.4508"})

    assert ("hmu", "PowerConsumptionHmu") in _plan_mini(graph, include_energy=True)
    assert ("hmu", "PowerConsumptionHmu") not in _plan_mini(graph)
    absent = _mini_graph({"hmu": hmu}, raw={"hmu.FlowTemp": "30.0"})
    assert not any(name == "PowerConsumptionHmu" for _, name in _plan_mini(absent, include_energy=True))
    passive = {"u.hmu.PowerConsumptionHmu": "u,hmu,PowerConsumptionHmu,PowerConsumptionHmu,f1,08,B516,14,ign"}
    find_keys = set(graph.raw_registers)
    planned = PLANNER.plan_fallback_reads(
        graph, find_keys, passive, lambda _c: None, MAPPING.REGISTER_MAP, include_energy=True
    )
    assert ("hmu", "PowerConsumptionHmu") not in planned


# Intent: the zone state registers of active heating circuits are read every cycle from the discovered controller,
#         and an inactive circuit or a graph without them adds no read.
# Why: issue #207 - ebusd's CSV defines `Hc<N>Status`/`Hc<N>PumpStatus` as plain `r`, so once `find` lists them nothing
#      re-reads them and `hvac_action` keeps its first value.
def test_zone_state_registers_are_reread_every_cycle_for_active_circuits() -> None:
    graph = _graph("community/flexotherm_ctlv2_cooling_discovery.yaml")
    controller = graph.heating_controller_result().node.circuit
    planned = set(_plan(graph))

    assert {(controller, "Hc1Status"), (controller, "Hc1PumpStatus")} <= planned
    inactive = {"Hc2Status", "Hc2PumpStatus", "Hc3Status", "Hc3PumpStatus"}
    assert not {name for _, name in planned} & inactive
    # Absent case: the flexotherm controller lists no Hc1Status, so no read is invented for it.
    assert not any(name == "Hc1Status" for _, name in _plan(_graph(FLEXOTHERM)))


# Intent: the heat pump's DateTime value is split into state, time, date and outside temperature.
# Why: issue #205 - the sensor showed the raw `valid;07:45:36;29.10.2026;8.184` text.
def test_hmu_datetime_is_split_into_fields() -> None:
    fields = MAPPING.split_multi_field("hmux0.DateTime", "valid;07:45:36;29.10.2026;8.184")
    assert fields["time"] == "07:45:36" and fields["date"] == "29.10.2026" and fields["outsidetemp"] == "8.184"
    assert MAPPING.get_meta("hmux0", "DateTime", "outsidetemp").unit == "°C"


# Intent: on HMU00 SW0308 the B509 `RunStatsCompressorStarts` is never read, and the B51A `StatCompressorStarts` is
#         re-read on the energy interval instead; another HMU00 keeps reading `RunStatsCompressorStarts`.
# Why: issue #233 - on SW0308 the B509 value rose while the compressor ran and fell while it was off, so the
#      `total_increasing` sensor saw a reset every hour; on SW0522 (owner) the same register counts one per start.
def test_issue233_sw0308_reads_stat_compressor_starts_instead_of_runstats() -> None:
    sw0308 = _graph("community/hmu00_issue102_heating_start_2026-10-25_090329_discovery.yaml")
    other = _graph("community/hmu_e7000_discussion31_2026-10-04_113747_discovery.yaml")

    energy = set(_plan(sw0308, include_energy=True))

    assert ("hmu", "StatCompressorStarts") in energy
    assert ("hmu", "RunStatsCompressorStarts") not in energy
    assert ("hmu", "StatCompressorStarts") not in set(_plan(sw0308))
    other_energy = set(_plan(other, include_energy=True))
    assert ("hmu", "StatCompressorStarts") not in other_energy
    assert ("hmu", "RunStatsCompressorStarts") in other_energy


# Intent: the controller's `HwcCircPumpStatus` is re-read on every poll where `find` lists it, and nothing is read
#         when the controller does not list it.
# Why: issue #233 - it is a plain `r` message; without a read it went unknown and the discovery switched it off.
def test_issue233_hwc_circulation_pump_status_is_reread_every_poll() -> None:
    listed = DISCOVERY.DiscoveryService.build_device_graph(load_find_lines("community/flexocompact_find.txt"))
    absent = _graph(FLEXOTHERM)

    assert ("ctlv2", "HwcCircPumpStatus") in _plan(listed)
    assert not any(name == "HwcCircPumpStatus" for _, name in _plan(absent, include_energy=True))


# Intent: a V32 bus that does not list `ExitAirTemp` gets no read for it from the register map.
# Why: PR #241 mapped the recoVAIR discharge temperature; without `fallback_read=False` the map-driven pass probed it
#      on every poll on boiler-only V32 couplers.
def test_pr241_exit_air_temp_is_not_probed_on_a_boiler_only_v32() -> None:
    graph = _graph("community/v32_boiler_discovery.yaml")

    assert ("v32", "ExitAirTemp") not in _plan(graph, include_energy=True)


# Intent: the brine pressure is read on every poll on a flexoTHERM capture that lists it, never on an air/water HMUX0
#         whose B51A answer is the 3-byte stub, and not on SW0407, which does not list it.
# Why: issue #251 - `SourcePressure` is a plain `r` message in ebusd's HMU CSV, so ebusd never polled it and the value
#      stayed at `no data stored`; a failed read must stop at the error registers instead of repeating every poll.
def test_issue251_source_pressure_is_read_only_where_the_heat_pump_can_answer() -> None:
    flexotherm = _graph(FLEXOTHERM)
    air_water = _graph("community/hmux0_issue99_2026-09-10_170850.yaml")
    sw0407 = _graph("community/hmux0_sw0407_issue175_2026-10-09_115534_discovery.yaml")

    assert ("hmu", "SourcePressure") in _plan(flexotherm)
    assert "hmux0.SourcePressure" in air_water.error_registers
    assert not [read for read in _plan(air_water) if read[1] == "SourcePressure"]
    assert not [read for read in _plan(sw0407) if read[1] == "SourcePressure"]
    assert "SourcePressure" in MAPPING.HMUX0_SW0407_FALLBACK_BLOCKLIST


# Intent: the brine pressure entity is a pressure measurement in bar, the unit ebusd already reports.
# Why: issue #251 - the reporter had to add the unit through entities.yaml to get a graph; ebusd's definition applies
#      the divisor of 4 itself, so the integration must not scale it again.
def test_issue251_source_pressure_metadata_is_a_bar_measurement() -> None:
    meta = MAPPING.REGISTER_MAP["hmu.SourcePressure"]

    assert (meta.unit, meta.device_class, meta.state_class, meta.divisor) == ("bar", "pressure", "measurement", None)

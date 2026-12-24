"""Tests for the re-read table of plain-`r` registers that ebusd never polls."""

from __future__ import annotations

from tests.backend_loader import load_backend

REREAD = load_backend("reread_plan")
MODELS = load_backend("models")


# Intent: build a mini graph with one heat pump that lists `PowerConsumptionHmu`, plus an empty graph.
# Why: the table tests need a graph where exactly one energy-interval rule nominates a read.
def _graphs() -> tuple[object, object]:
    hmu = MODELS.DeviceNode(circuit="hmu", device_type=MODELS.DeviceType.HEAT_PUMP)
    full = MODELS.DeviceGraph(
        nodes={"hmu": hmu}, raw_registers={"hmu.PowerConsumptionHmu": "0.45"}, placeholder_registers=set()
    )
    empty = MODELS.DeviceGraph(nodes={}, raw_registers={}, placeholder_registers=set())
    return full, empty


# The device graph of the given `find` lines.
def _graph_of(*lines: str):
    return load_backend("discovery_service").DiscoveryService.build_device_graph(list(lines))


# Intent: energy-interval rules run only when the energy poll is due, and an empty graph nominates nothing.
# Why: a re-read on every poll would cost bus time the energy counters do not need (#53/#97, #227).
def test_energy_interval_rules_run_only_on_the_energy_poll() -> None:
    full, empty = _graphs()

    assert ("hmu", "PowerConsumptionHmu") in REREAD.plan_rereads(full, {}, include_energy=True)
    assert REREAD.plan_rereads(full, {}, include_energy=False) == []
    assert REREAD.plan_rereads(empty, {}, include_energy=True) == []


# Intent: every rule names the issue that proved it, and the table keeps its planning order.
# Why: the order decides which nomination the planner keeps and the order of reads per circuit; a reordered table
#      would change the plan without any rule changing.
def test_rules_name_their_issue_and_keep_planning_order() -> None:
    issues = [rule.issue for rule in REREAD.REREAD_RULES]

    assert all(issue.startswith("#") for issue in issues)
    assert issues == [
        "#53/#97/#193/#208",
        "#227",
        "#233",
        "#233 SW0308",
        "#242",
        "#259",
        "#267",
        "#227 controller",
        "#227 run data",
        "#281",
        "#227 VRC470",
        "#317 VRT350",
        "#317 timers",
        "#319",
        "#227 BAI",
        "#171",
        "#213",
        "#205 SW0406",
        "#207",
        "#233",
        "#259",
        "#233 HWC",
        "#152 Flame",
        "#259 HMU00 power",
        "#259 counters",
        "#259 controller",
        "#267 modules",
        "#256",
        "#256 Timeframes",
        "#291",
    ]
    cadences = [rule.cadence for rule in REREAD.REREAD_RULES]
    assert cadences[:15] == [REREAD.Cadence.ENERGY_INTERVAL] * 15
    assert set(cadences[15:-6]) == {REREAD.Cadence.EVERY_POLL}
    assert cadences[-6:] == [REREAD.Cadence.PLACEHOLDER_INTERVAL] * 6


# Intent: a controller temperature is re-read on the energy interval, with or without a cached value; nothing is
#         nominated when it is absent or listed by a module that is not the controller.
# Why: ebusd's CSV defines these as plain `r` messages, so the values froze at the first read.
def test_controller_plain_reads_need_the_controller() -> None:
    read = ("ctlv2", "HwcStorageTemp")
    base = ("ctlv2 Z1OpMode = auto", "ctlv2 HwcOpMode = auto")
    graph = _graph_of(*base, "ctlv2 HwcStorageTemp = 45.5")

    assert read in REREAD.plan_rereads(graph, {}, include_energy=True)
    assert read not in REREAD.plan_rereads(graph, {}, include_energy=False)
    idle = _graph_of(*base, "ctlv2 HwcStorageTemp = no data stored")
    assert read in REREAD.plan_rereads(idle, {}, include_energy=True)
    for lines in ((), ("bai HwcStorageTemp = 45.5",)):
        reads = REREAD.plan_rereads(_graph_of(*base, *lines), {}, include_energy=True)
        assert not [item for item in reads if item[1] == "HwcStorageTemp"]


# Intent: a passive definition of the same register keeps the planner from reading it.
# Why: a re-read rule only nominates; it must never bypass the passive gate.
def test_dhw_storage_temperature_passive_definition_is_not_read() -> None:
    graph = _graph_of("ctlv2 Z1OpMode = auto", "ctlv2 HwcOpMode = auto", "ctlv2 HwcStorageTemp = 45.5")
    planner = load_backend("fallback_planner")
    passive = {"x": "u,ctlv2,HwcStorageTemp,x,f1,15,B524,020001000500,value,,EXP"}

    # Intent: plan the energy poll with the given runtime definitions.
    # Why: the assertions compare the planned reads with and without a definition.
    def plan(definitions: dict[str, str]) -> list[tuple[str, str]]:
        return planner.plan_fallback_reads(
            graph, set(graph.raw_registers), definitions, lambda circuit: "ctlv2", {}, include_energy=True
        )

    assert ("ctlv2", "HwcStorageTemp") in plan({})
    assert ("ctlv2", "HwcStorageTemp") not in plan(passive)


# Intent: only the listed B511/B524/B555 definitions are re-read; other plain-`r` definitions of the same messages and
#         every non-`r` definition are not.
# Why: the mutation check showed the name filters could be dropped without a failing test; dropping them would poll
#      every B524 controller define on the energy interval and cost bus time (#193).
def test_energy_polled_definitions_follow_the_name_filters() -> None:
    polled = REREAD._is_energy_polled_definition
    slot = "r,ctlv2,HwcTimer_Monday1,x,,15,B555,a50002000001," + REREAD.HWC_TIMER_SLOT_FIELDS

    assert polled("r", "z1RoomHumidity", "B524", "")
    assert not polled("r", "Z1DayTemp", "B524", "")
    assert polled("r", "CompressorHc", "B511", "")
    assert not polled("r", "Status01", "B511", "")
    assert polled("r", "HwcTimer_Monday1", "B555", slot)
    assert not polled("r", "HwcTimer_Monday", "B555", "r,ctlv2,HwcTimer_Monday,x,,15,B555,a500,other,,HTM")
    assert not polled("u", "PowerConsumptionHmu", "B516", "")


# Intent: the HMU00 source temperatures are re-read on every poll and its counters on the energy interval, under the
#         discovered circuit; nothing is nominated when they are absent.
# Why: issue #233 - these are plain `r` messages in ebusd's HMU CSV, so ebusd never polls them and the values froze
#      at the first read after a restart.
def test_issue233_hmu_plain_reads_follow_their_cadence() -> None:
    hmu = MODELS.DeviceNode(circuit="hmu", device_type=MODELS.DeviceType.HEAT_PUMP)
    raw = {"hmu.SourceTempOutput": "23.88", "hmu.RunStatsCompressorStarts": "499", "hmu.StatElectricEnergySum": "1"}
    graph = MODELS.DeviceGraph(nodes={"hmu": hmu}, raw_registers=raw, placeholder_registers=set())
    absent = MODELS.DeviceGraph(nodes={"hmu": hmu}, raw_registers={"hmu.Status01": "30"}, placeholder_registers=set())

    every_poll = REREAD.plan_rereads(graph, {}, include_energy=False)
    energy = REREAD.plan_rereads(graph, {}, include_energy=True)

    assert every_poll == [("hmu", "SourceTempOutput")]
    assert {("hmu", "RunStatsCompressorStarts"), ("hmu", "StatElectricEnergySum")} <= set(energy)
    assert REREAD.plan_rereads(absent, {}, include_energy=True) == []
    boiler = MODELS.DeviceNode(circuit="bai", device_type=MODELS.DeviceType.UNKNOWN)
    on_boiler = MODELS.DeviceGraph(
        nodes={"bai": boiler}, raw_registers={"bai.StatElectricEnergySum": "1"}, placeholder_registers=set()
    )
    assert REREAD.plan_rereads(on_boiler, {}, include_energy=True) == []


# Intent: the boiler fuel counters are re-read on the energy interval on the boiler of a real capture, and on no other
#         circuit that lists the same B516 names.
# Why: discussion #242 - `StatFuelSum*` are plain `r`, so the fuel energy froze for days and then jumped ~400 kWh in
#      one update; heat pumps and modules list the names too, and reading them there would only cost bus time.
def test_discussion242_boiler_fuel_counters_reread_on_energy_interval() -> None:
    from tests.fake_ebusd import load_find_lines
    from tests.test_entity_factory import DiscoveryService

    capture = "community/ecotec_vrt380_issue109_2026-09-13_033552.yaml"
    boiler = DiscoveryService.build_device_graph(load_find_lines(capture))
    energy = REREAD.plan_rereads(boiler, {}, include_energy=True)
    fuel = [read for read in energy if read[1].startswith("StatFuelSum")]

    assert fuel == [("bai", "StatFuelSum"), ("bai", "StatFuelSumHc"), ("bai", "StatFuelSumHwc")]
    assert not [read for read in REREAD.plan_rereads(boiler, {}, include_energy=False) if "StatFuel" in read[1]]
    heat_pump = DiscoveryService.build_device_graph(load_find_lines("community/arotherm_plus_basv3_discovery.yaml"))
    listed = [key for key in (*heat_pump.raw_registers, *heat_pump.placeholder_registers) if ".StatFuelSum" in key]
    assert listed and not [key for key in listed if key.startswith("bai.")]
    assert not [read for read in REREAD.plan_rereads(heat_pump, {}, include_energy=True) if "StatFuel" in read[1]]


# Intent: the brine pressure joins the every-poll source reads on the discovered heat pump and is absent elsewhere.
# Why: issue #251 - a plain `r` register nobody re-reads freezes; it belongs to the existing #233 rule, not a new pass.
def test_issue251_source_pressure_follows_the_every_poll_rule() -> None:
    hmu = MODELS.DeviceNode(circuit="hmu", device_type=MODELS.DeviceType.HEAT_PUMP)
    graph = MODELS.DeviceGraph(
        nodes={"hmu": hmu}, raw_registers={"hmu.SourcePressure": "no data stored"}, placeholder_registers=set()
    )
    boiler = MODELS.DeviceNode(circuit="bai", device_type=MODELS.DeviceType.UNKNOWN)
    on_boiler = MODELS.DeviceGraph(
        nodes={"bai": boiler}, raw_registers={"bai.SourcePressure": "1.5"}, placeholder_registers=set()
    )

    assert REREAD.plan_rereads(graph, {}, include_energy=False) == [("hmu", "SourcePressure")]
    assert REREAD.plan_rereads(on_boiler, {}, include_energy=False) == []


# Intent: the lifetime counters of the heat pump and the electricity counters of the controller are re-read on the
#         15-minute interval, on the circuit that lists them, and nowhere else.
# Why: issue #259 and the owner's unit - ebusd defines them as plain `r`; compressor hours stood still for eight days
#      and "this month" still showed November on 1 December.
def test_slow_counters_are_reread_on_the_slow_interval_only() -> None:
    graph = _graph_of(
        "scan.08 = MF=Vaillant;ID=HMU00;SW=0517;HW=5103",
        "scan.15 = MF=Vaillant;ID=CTLV2;SW=0514;HW=1104",
        "hmu RunStatsCompressorHours = 20387",
        "hmu RunStatsHcHours = no data stored",
        "ctlv2 HwcOpMode = auto",
        "ctlv2 PrEnergySumHcThisMonth = 135",
        "vwz RunStatsFan1Hours = 3",
    )
    slow = REREAD.plan_rereads(graph, {}, include_energy=True, include_placeholders=True)
    fast = REREAD.plan_rereads(graph, {}, include_energy=True, include_placeholders=False)

    for read in (("hmu", "RunStatsCompressorHours"), ("hmu", "RunStatsHcHours"), ("ctlv2", "PrEnergySumHcThisMonth")):
        assert read in slow and read not in fast
    assert ("vwz", "RunStatsFan1Hours") not in slow
    assert ("hmu", "RunStatsHwcHours") not in slow
    assert not any(name.startswith("PrEnergySumHwc") for _, name in slow)


# Intent: a lost controller or heat pump nominates no slow counters.
# Why: a re-read must only target the discovered owner.
def test_slow_counters_need_their_device() -> None:
    graph = _graph_of("vwz Status01 = 30", "vwz PrEnergySumHc = 5", "vwz RunStatsFan1Hours = 5")

    assert REREAD.plan_rereads(graph, {}, include_energy=True, include_placeholders=True) == []

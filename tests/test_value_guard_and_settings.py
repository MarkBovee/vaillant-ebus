"""Foreign-answer guard and the writable D.230 setting (owner's HMU00 SW0522, 2026-12-01)."""

from __future__ import annotations

import struct
import sys
import tempfile
from types import ModuleType
from unittest.mock import AsyncMock, MagicMock

import pytest

from tests import test_coordinator as tc

COORDINATOR = tc.COORDINATOR
_SELECT_STUB = ModuleType("homeassistant.components.select")
_SELECT_STUB.SelectEntity = type("SelectEntity", (), {})
sys.modules.setdefault("homeassistant.components.select", _SELECT_STUB)

from vaillant_ebus.backend.counter_guard import (  # noqa: E402
    CONFIRM_INTERVAL,
    HOLD_SECONDS,
    MAX_CONFIRM_READS,
    CounterGuard,
    CounterKey,
    step_limit,
)
from vaillant_ebus.backend.entity_factory import EntityFactoryService  # noqa: E402
from vaillant_ebus.backend.writable_settings import WRITABLE_SETTINGS, setting_labels, setting_write_text  # noqa: E402
from vaillant_ebus.select import EbusdSelect  # noqa: E402

SCAN_0522 = "scan.08 = MF=Vaillant;ID=HMU00;SW=0522;HW=5103"
SCAN_0902 = "scan.08 = MF=Vaillant;ID=HMU00;SW=0902;HW=5103"
SCAN_CTLV2 = "scan.15 = MF=Vaillant;ID=CTLV2;SW=0514;HW=1104"


# The discovery graph of the owner's kind of bus, with the given extra find lines.
def _graph(scan: str, *lines: str):
    return tc.DISCOVERY.DiscoveryService.build_device_graph(
        [scan, SCAN_CTLV2, "hmu FlowTemp = 30", "ctlv2 HwcOpMode = auto", *lines]
    )


# A coordinator with a live graph and an ebusd double that accepts every write.
def _coordinator(tmpdir: str, graph):
    coordinator = tc.VaillantCoordinator(tc._hass(tmpdir), tc._entry())
    coordinator._graph = graph
    coordinator._ebusd_connected = True
    ebus = MagicMock(spec=tc.EbusService)
    ebus.is_connected = True
    ebus.write_register = AsyncMock(return_value=tc.WriteResult(success=True, verified_value="-100"))
    coordinator.ebus = ebus
    return coordinator, ebus


# The counter key of a heat pump register with the default step limit.
def _key(name: str) -> CounterKey:
    return CounterKey("hmu", name, "value")


# A guard that already accepted `raw` for a counter, as after a start from the register cache.
def _seeded(name: str, raw: str) -> CounterGuard:
    guard = CounterGuard()
    guard.seed(_key(name), raw)
    return guard


# The value Home Assistant gets after the register store holds `raw`, driven through the real assembly step.
async def _published(coordinator, name: str, raw: str) -> str | None:
    coordinator.registers[f"hmu.{name}"] = tc.EbusdRegister(
        circuit="hmu", name=name, fields=["value"], value={"value": raw}, has_data=True
    )
    coordinator._async_save_cache = AsyncMock()
    return (await coordinator._async_values_from_registers()).get(f"hmu.{name}.value")


# Intent: the reply to the indoor unit's B509 2802 decodes to the wrong value seen in Home Assistant.
# Why: owner grab 2026-12-01, `7108b509022802 / 0c020005165f0100484d553031`; it proves where 7.75988e-10 came from.
def test_foreign_reply_decodes_to_the_reported_value() -> None:
    payload = bytes.fromhex("0c020005165f0100484d553031")[1:]

    assert f"{struct.unpack('<f', payload[7:11])[0]:.6g}" == "7.75988e-10"


# Intent: the three counter values of the owner's history never reach Home Assistant, and the good value returns.
# Why: they became permanent jumps in the long-term statistics; 1.16.4 published all three.
@pytest.mark.parametrize(
    ("name", "good", "bad"),
    [
        ("HcElecConsTotal", "4.341e+06", "7.75988e-10"),
        ("YieldHwc", "7084", "3145857"),
        ("RunStatsCompressorStarts", "14855", "12288"),
    ],
)
async def test_foreign_counter_values_are_held_back(name: str, good: str, bad: str) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator, _ = _coordinator(tmpdir, _graph(SCAN_0522))
        coordinator._counter_guard.seed(COORDINATOR._counter_key("hmu", name, "value"), good)

        assert await _published(coordinator, name, good) == good
        assert await _published(coordinator, name, bad) is None
        assert await _published(coordinator, name, bad) is None
        assert await _published(coordinator, name, good) == good


# Intent: a value that is no counter is never judged by the counter guard.
# Why: temperatures and settings move both ways; holding them back would freeze live values.
async def test_other_values_are_not_judged() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator, _ = _coordinator(tmpdir, _graph(SCAN_0522))

        assert await _published(coordinator, "FlowTemp", "45") == "45"
        assert await _published(coordinator, "FlowTemp", "3") == "3"


# Intent: ordinary steps pass at once, also over the rounding of a six-digit float.
# Why: ebusd prints floats with six digits, so the same counter can read back slightly lower.
@pytest.mark.parametrize(("previous", "value"), [("6970", "7069"), ("4.36605e+06", "4.36604e+06"), ("0", "0")])
def test_real_steps_pass(previous: str, value: str) -> None:
    assert _seeded("YieldHwc", previous).accept(_key("YieldHwc"), value, 30) == value


# Intent: a larger step waits for a fresh read and is shown as soon as that read agrees.
# Why: a catch-up after downtime (the owner's YieldHc rose by 552 in one read) is real and must not stay unknown.
def test_large_step_is_accepted_by_a_fresh_read() -> None:
    guard, key = _seeded("YieldHc", "22150"), _key("YieldHc")

    assert guard.accept(key, "22702", 10) is None
    assert guard.take_confirm_reads(10) == [key]
    guard.confirm(key, "22702", 11)
    assert guard.accept(key, "22703", 12) == "22703"


# Intent: a small wrong step is also caught: 14855 to 14990 starts in one read.
# Why: the first version allowed any step below 2x + 10000, so a wrong answer near the counter slipped through.
def test_small_wrong_step_is_held_until_the_fresh_read_shows_the_real_value() -> None:
    guard, key = _seeded("RunStatsCompressorStarts", "14855"), _key("RunStatsCompressorStarts")

    assert guard.accept(key, "14990", 10) is None
    guard.confirm(key, "14855", 11)
    assert guard.accept(key, "14855", 12) == "14855"
    assert guard.take_confirm_reads(1000) == []


# Intent: a wrong row that `find` keeps listing after a good fresh read does not cause a read on every poll.
# Why: the read limit must also hold when the value was accepted in between.
def test_read_limit_survives_an_accepted_value() -> None:
    guard, key = _seeded("YieldHwc", "7084"), _key("YieldHwc")
    guard.accept(key, "3145857", 0)
    assert guard.take_confirm_reads(0) == [key]
    guard.confirm(key, "7084", 1)

    assert guard.accept(key, "3145857", 30) is None
    assert guard.take_confirm_reads(30) == []


# Intent: without a starting point the first value waits for a fresh read; a wrong first value is never shown.
# Why: review finding - the first value after a start without cache was accepted as it was.
def test_first_value_needs_a_fresh_read() -> None:
    guard, key = CounterGuard(), _key("YieldHwc")

    assert guard.accept(key, "3145857", 0) is None
    guard.confirm(key, "7084", 1)
    assert guard.accept(key, "7084", 2) is None
    guard.confirm(key, "7084", 3)
    assert guard.accept(key, "7084", 4) == "7084"


# Intent: fresh reads are limited per poll and per counter.
# Why: the wrong answers come from a busy bus, so the check must not add a burst of reads.
def test_fresh_reads_are_limited() -> None:
    guard = CounterGuard()
    for number in range(MAX_CONFIRM_READS + 3):
        guard.accept(_key(f"Counter{number}"), "5", 0)

    assert len(guard.take_confirm_reads(0)) == MAX_CONFIRM_READS
    assert len(guard.take_confirm_reads(1)) == 3
    assert guard.take_confirm_reads(CONFIRM_INTERVAL - 1) == []
    assert len(guard.take_confirm_reads(CONFIRM_INTERVAL)) == MAX_CONFIRM_READS


# Intent: alternating wrong answers do not cause a fresh read each time.
# Why: each new wrong value starts a new wait; the read limit must survive that.
def test_alternating_wrong_values_keep_the_read_limit() -> None:
    guard, key = _seeded("YieldHwc", "7084"), _key("YieldHwc")
    guard.accept(key, "3145857", 0)
    assert guard.take_confirm_reads(0) == [key]

    assert guard.accept(key, "3", 10) is None
    assert guard.take_confirm_reads(10) == []


# Intent: a day counter that restarts at midnight passes at once; a lifetime counter that drops does not.
# Why: "today" would otherwise read unknown every night.
def test_periodic_counters_may_restart() -> None:
    assert _seeded("HcElecConsDay", "5000").accept(_key("HcElecConsDay"), "0", 30) == "0"
    assert _seeded("HcElecConsTotal", "5000").accept(_key("HcElecConsTotal"), "0", 30) is None


# Intent: a passive counter that breaks is accepted only after the hold time and a value that moved on.
# Why: ebusd keeps a wrong passive value until the next telegram, so time alone let a stuck wrong value through.
def test_passive_counter_needs_movement_and_time() -> None:
    guard, key = _seeded("CompressorHwc", "7084"), _key("CompressorHwc")
    guard.mark_unreadable(key)

    assert guard.accept(key, "3", 10) is None
    assert guard.accept(key, "3", 10 * HOLD_SECONDS) is None
    assert guard.accept(key, "4", 10 + HOLD_SECONDS - 1) is None
    assert guard.accept(key, "5", 10 + HOLD_SECONDS) == "5"


# Intent: a first passive value is shown, because nothing can check it.
# Why: it would otherwise stay unknown for good on a new installation.
def test_first_passive_value_is_shown() -> None:
    guard, key = CounterGuard(), _key("CompressorHwc")

    assert guard.accept(key, "3", 0) is None
    guard.mark_unreadable(key)
    assert guard.accept(key, "3", 1) == "3"


# Intent: after three fresh reads without an answer the first value is shown, and one answer resets the count.
# Why: a stuck adapter must not turn every counter unknown.
def test_unanswered_reads_fall_back_to_the_first_value() -> None:
    guard, key = CounterGuard(), _key("YieldHwc")
    guard.accept(key, "7", 0)
    for _ in range(2):
        guard.note_unanswered(key)
    assert guard.accept(key, "7", 1) is None
    guard.note_unanswered(key)
    assert guard.accept(key, "7", 2) == "7"
    assert guard.accept(key, "9000", 3) is None
    guard.note_unanswered(key)
    assert guard.take_confirm_reads(4) == [key]


# Intent: not-a-number and vanishing floats are never accepted, from the bus, the cache or a fresh read.
# Why: they are bytes of another layout, so waiting cannot make them real.
@pytest.mark.parametrize("raw", ["7.75988e-10", "nan", "inf", "text"])
def test_impossible_numbers_never_become_the_baseline(raw: str) -> None:
    guard, key = _seeded("YieldHwc", raw), _key("YieldHwc")
    guard.confirm(key, raw, 0)

    assert guard.last_accepted(key) is None
    assert guard.accept(key, raw, 0) == ("text" if raw == "text" else None)


# Intent: slow counters get the small step limit, energy in Wh and raw counters the large one.
# Why: Wh totals move by thousands per read, and an unknown unit says nothing about a normal step.
def test_step_limit_follows_the_unit_and_name() -> None:
    small = [step_limit("kWh", "YieldHwc"), step_limit("h", "X"), step_limit("", "RunStatsCompressorStarts")]
    large = [step_limit("Wh", "HcElecConsTotal"), step_limit("", "StatEEVSteps"), step_limit("", "PrEnergySumHc1")]

    assert len({*small}) == 1 and len({*large}) == 1 and small[0] < large[0]


# Intent: D.230 = 129 becomes unavailable on both read paths and the real settings stay.
# Why: owner history 2026-11-26; every device that reported limits stays inside the range.
@pytest.mark.parametrize(
    ("name", "raw", "kept"),
    [
        ("CompressorStartHeating", "129", False),
        ("CompressorStartHeating", "-100", True),
        ("CompressorStartHeating", "-119", True),
        ("CompressorHysteresisHeat", "7.00", True),
        ("MaxResidualHead", "900", True),
        ("MaxResidualHead", "12288", False),
        ("BrineFrostProtection", "-5", True),
        ("CompressorStartHeating", "text", False),
    ],
)
def test_installer_settings_outside_their_range_are_rejected(name: str, raw: str, kept: bool) -> None:
    expected = raw if kept else None

    assert tc.DISCOVERY.DiscoveryService._parse_register(f"hmu {name} = {raw}").value == expected
    assert tc.COORDINATOR._usable_register_value(f"hmu.{name}", raw) == expected


# Intent: the range check only looks at heat pumps.
# Why: a same-named register of another device has its own meaning.
def test_setting_ranges_do_not_touch_other_circuits() -> None:
    assert tc.COORDINATOR._usable_register_value("bai.MaxResidualHead", "12288") == "12288"


# Intent: the write definition exists on the tested firmware only, beside the read definition, also after a rediscovery.
# Why: no write was tested elsewhere; other firmwares report other limits (-120 in upstream PR #660).
def test_write_definition_is_gated_and_survives_rediscovery() -> None:
    for graph in (_graph(SCAN_0522), _graph(SCAN_0522, "hmu CompressorStartHeating = -60")):
        definitions = tc.RUNTIME_DEFINITIONS.build_runtime_defines(graph, tc.datetime(2026, 12, 1))
        settings = [d for d in definitions if ",CompressorStartHeating," in d]
        assert [d.split(",")[0] for d in settings] == ["r", "w"]
        assert settings[1].split(",", 8)[6:] == ["B51A", "06ff341e", "value,,SIN,,°min,"]
        assert sum(",06ff" in d for d in definitions) == 1
    other = tc.RUNTIME_DEFINITIONS.build_runtime_defines(_graph(SCAN_0902), tc.datetime(2026, 12, 1))
    assert not any(",06ff" in d for d in other)


# Intent: D.230 is a list with the device's values on the tested firmware, a plain sensor elsewhere, and the cache
#         seed (no scan rows) creates neither.
# Why: a sensor created from the cache would stay next to the list; a control must not appear without a tested write.
def test_setting_entity_follows_the_hardware() -> None:
    line = "hmu CompressorStartHeating = -100"
    found = {
        label: [e for e in EntityFactoryService().generate(graph) if e.name == "CompressorStartHeating"]
        for label, graph in {
            "owner": _graph(SCAN_0522, line),
            "other": _graph(SCAN_0902, line),
            "cache": tc.DISCOVERY.DiscoveryService.build_device_graph(["hmu FlowTemp = 30", line]),
        }.items()
    }

    (owner,) = found["owner"]
    assert owner.entity_type == "select" and owner.meta.friendly_name == "Compressor Run Length (D.230)"
    assert owner.meta.writable and owner.meta.entity_category == "config"
    (other,) = found["other"]
    assert other.entity_type == "sensor" and not other.meta.writable
    assert found["cache"] == []


# Intent: a valid value is written as integer text to the discovered circuit.
# Why: `write_parameter` may send `-100.0` and the bus field is an integer.
async def test_valid_setting_is_written_as_integer() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator, ebus = _coordinator(tmpdir, _graph(SCAN_0522, "hmu CompressorStartHeating = -60"))

        assert await coordinator.async_write_register("hmu", "CompressorStartHeating", "-100.0", refresh=False)

        ebus.write_register.assert_awaited_once()
        assert ebus.write_register.await_args.args == ("hmu", "CompressorStartHeating", "-100")


# Intent: a value the device does not accept, or a heat pump without a tested write, writes nothing at all.
# Why: the guard sits in the shared write path, so the `write_parameter` action cannot go around the limits of the list.
@pytest.mark.parametrize(
    ("scan", "value"),
    [
        (SCAN_0522, "-105"),
        (SCAN_0522, "-25"),
        (SCAN_0522, "-57"),
        (SCAN_0522, "-60.5"),
        (SCAN_0522, "nan"),
        (SCAN_0522, "-60;1"),
        (SCAN_0902, "-100"),
    ],
)
async def test_unsafe_setting_writes_nothing(scan: str, value: str) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator, ebus = _coordinator(tmpdir, _graph(scan, "hmu CompressorStartHeating = -60"))
        writes = [("ctlv2", "HwcOpMode", "auto"), ("hmu", "compressorstartheating", value)]

        assert not await coordinator.async_write_registers(writes, refresh=False)

        ebus.write_register.assert_not_awaited()
        assert coordinator._write_log[-1]["success"] is False


# Intent: both ends of the range and its step are accepted.
# Why: an off-by-one in the limits would refuse the owner's own setting (-100 is the minimum).
def test_setting_limits_are_inclusive() -> None:
    (setting,) = WRITABLE_SETTINGS

    assert [setting_write_text(setting, v) for v in ("-100", "-95", "-30")] == ["-100", "-95", "-30"]


# Intent: from the ebusd `find` line to the value Home Assistant gets, a wrong counter is replaced by a fresh read and
#         the next good poll shows the new count; the setting never shows 129.
# Why: AGENTS.md "drive the real path": a value bug test must start at the find line.
async def test_wrong_find_lines_never_reach_home_assistant() -> None:
    base = [SCAN_0522, SCAN_CTLV2, "ctlv2 HwcOpMode = auto", "hmu FlowTemp = 30"]
    polls = [("7084", "-100"), ("3145857", "129"), ("7085", "-100")]
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator, ebus = _coordinator(tmpdir, _graph(SCAN_0522, "hmu YieldHwc = 7084"))
        coordinator._counter_guard.seed(COORDINATOR._counter_key("hmu", "YieldHwc", "value"), "7084")
        coordinator._define_custom_registers = AsyncMock()
        coordinator._resend_lost_definitions = AsyncMock()
        coordinator._fallback_read = AsyncMock()
        coordinator._async_save_cache = AsyncMock()
        ebus.last_find_usable = True
        seen = []
        for counter, setting in polls:
            # A forced read reaches the device, which has the real value; `find` still lists the wrong cached one.
            ebus.read_register = AsyncMock(return_value="7084")
            lines = [*base, f"hmu YieldHwc = {counter}", f"hmu CompressorStartHeating = {setting}"]
            ebus.find_registers = AsyncMock(return_value=lines)
            values = (await coordinator._async_update_data())["ebusd"]
            seen.append((values.get("hmu.YieldHwc.value"), values.get("hmu.CompressorStartHeating.value")))

    assert seen == [("7084", "-100"), ("7084", None), ("7085", "-100")]


# Intent: while a wrong value is held back, the register cache keeps the last good value.
# Why: review finding - a restart in that window would start without a baseline and accept the wrong value.
async def test_cache_keeps_the_last_good_counter_value() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator, _ = _coordinator(tmpdir, _graph(SCAN_0522))
        coordinator._counter_guard.seed(COORDINATOR._counter_key("hmu", "YieldHwc", "value"), "7084")

        assert await _published(coordinator, "YieldHwc", "3145857") is None
        assert coordinator._async_save_cache.await_args.args[0]["hmu.YieldHwc.value"] == "7084"


# Intent: the write twin that `find -a` lists as `no data stored` does not wipe the setting, in the order ebusd uses.
# Why: ebusd lists the read row first and the `w` row after it; the twin is new with the write definition.
async def test_write_twin_row_does_not_wipe_the_setting() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator, ebus = _coordinator(tmpdir, _graph(SCAN_0522, "hmu CompressorStartHeating = -100"))
        coordinator._define_custom_registers = AsyncMock()
        coordinator._resend_lost_definitions = AsyncMock()
        coordinator._fallback_read = AsyncMock()
        coordinator._async_save_cache = AsyncMock()
        ebus.last_find_usable = True
        rows = ["hmu CompressorStartHeating = -100", "hmu CompressorStartHeating = no data stored"]
        lines = [SCAN_0522, SCAN_CTLV2, "ctlv2 HwcOpMode = auto", "hmu FlowTemp = 30", *rows]
        ebus.find_registers = AsyncMock(return_value=lines)

        values = (await coordinator._async_update_data())["ebusd"]

    assert values["hmu.CompressorStartHeating.value"] == "-100"


# Intent: a counter value that is text passes unchanged.
# Why: the guard judges numbers only; other code decides what a text value means.
def test_text_values_pass_the_counter_guard() -> None:
    assert CounterGuard().accept(_key("YieldHwc"), "text", 0) == "text"


# Intent: a forced read that ebusd cannot do, or that gets no answer, is told to the guard; a paused bus is not read.
# Why: passive counters answer `element not found`, and the bus guard (issue #193) must also cover these reads.
@pytest.mark.parametrize(
    ("answer", "allowed", "reads", "shown"),
    [
        ("ERR: element not found", True, 1, "7"),
        (None, True, 1, "7"),
        ("no data stored", True, 1, "7"),
        ("ERR: read timeout", True, 1, None),
        ("7", False, 0, None),
    ],
)
async def test_confirm_read_outcomes(answer: str | None, allowed: bool, reads: int, shown: str | None) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator, ebus = _coordinator(tmpdir, _graph(SCAN_0522))
        coordinator._bus_guard.allow = MagicMock(return_value=allowed)
        ebus.read_register = AsyncMock(return_value=answer)
        assert await _published(coordinator, "YieldHwc", "7") is None

        await coordinator._confirm_held_counters()

        assert ebus.read_register.await_count == reads
        assert await _published(coordinator, "YieldHwc", "7") == shown


# Intent: a lost connection during a fresh read reaches the poll, which reconnects.
# Why: a swallowed transport error would keep polling a dead connection.
async def test_confirm_read_passes_transport_errors_on() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator, ebus = _coordinator(tmpdir, _graph(SCAN_0522))
        ebus.read_register = AsyncMock(side_effect=ConnectionError("gone"))
        await _published(coordinator, "YieldHwc", "7")

        with pytest.raises(ConnectionError):
            await coordinator._confirm_held_counters()


# Intent: counters loaded from the register cache are the starting point, so a wrong first live value is held back.
# Why: without the seed every restart would begin without a baseline.
async def test_cache_seed_sets_the_baseline() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        coordinator, _ = _coordinator(tmpdir, None)
        coordinator._async_load_cache = AsyncMock(return_value={"hmu.YieldHwc.value": "7084"})

        await coordinator._async_seed_entities_from_cache()

        assert await _published(coordinator, "YieldHwc", "7085") == "7085"
        assert await _published(coordinator, "YieldHwc", "3145857") is None


# Intent: every value the device accepts has one unique text with its meaning and the number, and nothing else.
# Why: the owner asked for values people understand; the number must stay recognisable from the heat pump's display.
def test_setting_labels_cover_every_accepted_value() -> None:
    (setting,) = WRITABLE_SETTINGS
    labels = setting_labels(setting)

    assert list(labels) == [str(value) for value in range(-30, -101, -5)]
    assert len(set(labels.values())) == len(labels)
    assert all(setting_write_text(setting, raw) == raw for raw in labels)
    assert labels["-30"] == labels["-40"].replace("-40", "-30") == "short runs, more starts (-30 °min)"
    assert labels["-45"] == "balanced (-45 °min)" and labels["-75"] == "balanced (-75 °min)"
    assert labels["-80"] == "long runs, fewer starts (-80 °min)"
    assert labels["-100"] == "long runs, fewer starts (-100 °min)"


# Intent: the list shows the text of the live value and writes the number behind the chosen text.
# Why: the heat pump only knows the number.
async def test_setting_list_shows_text_and_writes_the_number() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        graph = _graph(SCAN_0522, "hmu CompressorStartHeating = -60")
        coordinator, ebus = _coordinator(tmpdir, graph)
        coordinator.data = {"ebusd": {"hmu.CompressorStartHeating.value": "-60"}}
        coordinator.async_request_refresh = AsyncMock()
        (desc,) = [e for e in EntityFactoryService().generate(graph) if e.name == "CompressorStartHeating"]
        entity = EbusdSelect(coordinator, desc, "uid", tc._entry())
        entity.coordinator = coordinator

        assert entity.current_option == "balanced (-60 °min)" and entity.current_option in entity._attr_options
        await entity.async_select_option("long runs, fewer starts (-100 °min)")

        assert ebus.write_register.await_args.args == ("hmu", "CompressorStartHeating", "-100")
        with pytest.raises(ValueError):
            await entity.async_select_option("-105")


# The names of the runtime definitions for a heat pump with this firmware, with their direction.
def _defined(sw: str) -> set[tuple[str, str]]:
    graph = _graph(f"scan.08 = MF=Vaillant;ID=HMU00;SW={sw};HW=5103")
    lines = tc.RUNTIME_DEFINITIONS.build_runtime_defines(graph, tc.datetime(2026, 12, 26))
    return {(parts[0], parts[2]) for line in lines if len(parts := line.split(",")) > 3}


# Intent: HMU00 SW0904 gets the installer settings, the D.230 write and the power and heat output reads.
# Why: the owner's firmware update to SW0904 silently dropped all of them; each was read live afterwards.
def test_sw0904_keeps_the_settings_and_power_reads_of_sw0522() -> None:
    wanted = {
        ("r", "CompressorStartHeating"),
        ("r", "CompressorStartCooling"),
        ("r", "CompressorHysteresisHeat"),
        ("r", "CompressorHysteresisCool"),
        ("r", "MaxResidualHead"),
        ("w", "CompressorStartHeating"),
        ("r", "RunDataElPowerConsumption"),
        ("r", "RunDataHeatOutput"),
    }

    assert wanted <= _defined("0904")


# Intent: a firmware without a capture gets none of the installer settings or the write.
# Why: the SW0904 gate must not widen to every newer firmware.
def test_unproven_firmware_gets_no_installer_settings() -> None:
    names = {name for _direction, name in _defined("0902")}

    assert "CompressorStartHeating" not in names and "MaxResidualHead" not in names


# Intent: `PowerConsumptionHmu` stays usable on SW0904 and excluded on SW0522.
# Why: SW0904 answers `B516 14` (0.67 kW on the owner's unit) where SW0522 answered empty.
def test_sw0904_keeps_power_consumption_hmu() -> None:
    from vaillant_ebus.backend.hardware_profiles import unreliable_register_keys

    keys = {
        sw: unreliable_register_keys(_graph(f"scan.08 = MF=Vaillant;ID=HMU00;SW={sw};HW=5103"))
        for sw in ("0522", "0904")
    }

    assert any("powerconsumptionhmu" in key.casefold() for key in keys["0522"])
    assert not any("powerconsumptionhmu" in key.casefold() for key in keys["0904"])

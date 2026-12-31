"""Hardware/firmware profiles that gate hardware-specific definitions and reads.

Each profile names one scan identity (device ID, firmware, hardware revision) and carries the
evidence that justifies it. Gates elsewhere ask a profile instead of repeating literal
``scan_sw == "0407"`` conditions. Adding a revision means adding one row here, with a capture,
a plausibility check and a gate test (see docs/register-discovery.md).
"""

from __future__ import annotations

from dataclasses import dataclass

from .models import DeviceGraph, DeviceNode, ScanIdentity
from .timer_program import DAY_MESSAGE_PROGRAMS, WEEKDAYS


@dataclass(frozen=True)
class HardwareProfile:
    """One scan identity a hardware-specific definition or read is allowed for."""

    name: str
    scan_type: str
    device_type: str = ""
    sw: frozenset[str] = frozenset()
    hw: frozenset[str] = frozenset()
    scan_address: str = ""
    prefix_match: bool = False
    evidence: str = ""

    # Decide whether one scan identity (type, firmware, hardware) falls under this profile.
    # Every hardware gate shares this check, so a new revision is a table entry, never a literal comparison.
    def matches_scan(self, scan_type: str, scan_sw: str, scan_hw: str) -> bool:
        """Return whether a scan identity (type, firmware, hardware) is covered by this profile."""
        kind = scan_type.casefold()
        if self.prefix_match:
            if not kind.startswith(self.scan_type):
                return False
        elif kind != self.scan_type:
            return False
        if self.sw and scan_sw not in self.sw:
            return False
        return not self.hw or scan_hw in self.hw


# The single table of firmware/hardware gates; evidence names the capture or upstream thread.
# Gates were scattered literals; one table makes the supported matrix reviewable and testable.
# SW0502 (issue #252) shares the profile: ebusd loads no hmux0 CSV for it either, and its gateway frames carry the same
# B509/B511/B516 ids with values that match the reporter's own readings (power 1267.7 W against 1232 W in the cloud,
# outside 8.95 degC against 8.9 degC, status 104 while heating).
HMUX0_SW0407 = HardwareProfile(
    name="hmux0_sw0407",
    scan_type="hmux0",
    device_type="HEAT_PUMP",
    sw=frozenset({"0405", "0407", "0502"}),
    hw=frozenset({"0504"}),
    evidence=(
        "community captures (5 SW0407 fixtures, issue #252 SW0502, discussion #31 SW0405); map probes unavailable, "
        "passive B509/B51A/B516/B511 set"
    ),
)
# The part of that set which ebusd reads itself (environmental yield, building circuit flow, installer settings).
# SW0405 is left out: its only capture answers none of these reads (discussion #31).
HMUX0_SW0407_ACTIVE_SET = HardwareProfile(
    name="hmux0_sw0407_active_set",
    scan_type="hmux0",
    device_type="HEAT_PUMP",
    sw=frozenset({"0407", "0502"}),
    hw=frozenset({"0504"}),
    evidence="community captures (5 SW0407 fixtures, issue #252 SW0502)",
)
# SW0303 needs the runtime define for RunDataFlowTemp/RunDataReturnTemp (issue #171, live-confirmed).
HMUX0_SW0303 = HardwareProfile(
    name="hmux0_sw0303", scan_type="hmux0", sw=frozenset({"0303"}), hw=frozenset({"0504"}), evidence="issue #171"
)
# SW0406 on a stock ebusd configuration needs the runtime defines of issues #185 and #188. Its flow and return
# temperature are 4-byte floats (EXP), not the 1/16 degC layout of SW0303.
HMUX0_SW0406 = HardwareProfile(
    name="hmux0_sw0406",
    scan_type="hmux0",
    sw=frozenset({"0406"}),
    hw=frozenset({"0504"}),
    evidence="issues #185 and #188 (stock-config captures, gateway frames)",
)
# SW0303 and SW0406 are read actively for the precise flow/return temperatures (SW0303 1/16 degC, SW0406 float);
# other revisions returned absurd values (#99).
HMUX0_PRECISE_TEMPERATURE = HardwareProfile(
    name="hmux0_precise_temperature",
    scan_type="hmux0",
    sw=frozenset({"0303", "0406"}),
    hw=frozenset({"0504"}),
    evidence="issue #171 (SW0303 live); issue #188 (SW0406 float layout); issue #99 for the excluded revisions",
)
# Outdoor unit status code `B503 0003` that the myVAILLANT gateway polls (community CSV R91g/arotherm-genia-ebusd,
# upstream PR john30/ebusd-configuration#707). In every capture with both frames it equals `B509 5402008813`
# (SW0302 issue #32, SW0303 issue #99, SW0405 discussion #31, SW0407 issue #161/#175, SW0502 issue #252); issue #254
# read it live on SW0406.
HMUX0_STATUS_CODE = HardwareProfile(
    name="hmux0_status_code",
    scan_type="hmux0",
    sw=frozenset({"0302", "0303", "0405", "0406", "0407", "0502"}),
    hw=frozenset({"0504"}),
    evidence="community CSV row HMUStatusCode; equals B509 8813 in issues #32/#99/#161/#175/#252; #254 live read",
)
# B509 monitoring block (compressor speed, building pump power, electrical power): evidence for 0302 and 0303.
HMUX0_B509_MONITORING = HardwareProfile(
    name="hmux0_b509_monitoring",
    scan_type="hmux0",
    sw=frozenset({"0302", "0303"}),
    hw=frozenset({"0504"}),
    evidence="upstream issue #522; community captures",
)
VWZIO_SW0500 = HardwareProfile(
    name="vwzio_sw0500",
    scan_type="vwzio",
    device_type="PASSIVE_COOLING",
    sw=frozenset({"0500"}),
    hw=frozenset({"0504"}),
    scan_address="scan.76",
    evidence="issue #161 capture; passive B516/14 and B511/1802 frames, active Status01 only documented for HW5103",
)
# Passive station power only; no capture shows the SW0500 heater counter frames on this software.
VWZIO_SW0406 = HardwareProfile(
    name="vwzio_sw0406",
    scan_type="vwzio",
    device_type="PASSIVE_COOLING",
    sw=frozenset({"0406"}),
    hw=frozenset({"0504"}),
    scan_address="scan.76",
    evidence="issue #312 and arotherm_pro7 captures; passive B516/14 frame",
)
# Electric backup heater counters of the VWZIO (issue #312, upstream PR #598): `B511 1801/1802` and `B51A 05ff32xx`
# answer on SW0901 and SW0902. SW0905 is left out: nothing shows these frames there.
VWZIO_HW5103_HEATER = HardwareProfile(
    name="vwzio_hw5103_heater",
    scan_type="vwzio",
    device_type="PASSIVE_COOLING",
    sw=frozenset({"0901", "0902"}),
    hw=frozenset({"5103"}),
    scan_address="scan.76",
    evidence="upstream PR #598 frames (vwzio_hw5103_pr598_b511_stats fixture)",
)
VWZIO_B516_ENERGY = HardwareProfile(
    name="vwzio_b516_energy",
    scan_type="vwzio",
    device_type="PASSIVE_COOLING",
    sw=frozenset({"0901", "0902", "0905"}),
    hw=frozenset({"5103"}),
    scan_address="scan.76",
    evidence=("issue #278 SW0905 reply; upstream PR #598 SW0901 counter mirror; issue #600 SW0902 heater-total check"),
)
VWZIO_B516_ENERGY_SPLIT = HardwareProfile(
    name="vwzio_b516_energy_split",
    scan_type="vwzio",
    device_type="PASSIVE_COOLING",
    sw=frozenset({"0902"}),
    hw=frozenset({"5103"}),
    scan_address="scan.76",
    evidence="issue #600 SW0902/HW5103 Hc+Hwc totals; strong assumption, entities disabled by default",
)
# Any VWZ-family station at slave 0x76: generic Status01 definitions embed that address.
VWZ_STATION_76 = HardwareProfile(
    name="vwz_station_76",
    scan_type="vwz",
    device_type="PASSIVE_COOLING",
    scan_address="scan.76",
    prefix_match=True,
    evidence="upstream PR #598",
)
# CTLV2 SW0514/HW1104 answers the per-slot hot water timer read `B555 a5 00 02 <day> <slot>` (issue #208 grab:
# status, from HH MM, to HH MM, 2 bytes). Its ebusd configuration decodes only slot 0 (`HwcTimer_Timeslots` layout).
CTLV2_SW0514 = HardwareProfile(
    name="ctlv2_sw0514",
    scan_type="ctlv2",
    device_type="HEATING_CONTROLLER",
    sw=frozenset({"0514"}),
    hw=frozenset({"1104"}),
    evidence="issue #208 raw grab (slots 0-2, Tuesday); flexocompact_find.txt (same scan, Timeslots layout)",
)
# The VRC 700 in issue #280 answered five read-only hybrid settings matching its display.
VRC700_SW0614 = HardwareProfile(
    name="vrc700_sw0614",
    scan_type="70000",
    device_type="HEATING_CONTROLLER",
    sw=frozenset({"0614"}),
    hw=frozenset({"6903"}),
    scan_address="scan.15",
    evidence="issue #217 complete scan; issue #280 reporter's B524 reads and display observations",
)
# CTLV3 SW0808/HW8004 answers the silent mode slot read `B555 a5 00 04 <day> <slot>` for slots 1 and 2 (issue #256:
# all seven days read 21:00-24:00 in slot 1, as on the display). Its ebusd configuration decodes slot 0 only. The
# community CSV (R91g, upstream PR #707) uses the same program byte 04 for the silent mode.
CTLV3_SW0808 = HardwareProfile(
    name="ctlv3_sw0808",
    scan_type="ctlv3",
    device_type="HEATING_CONTROLLER",
    sw=frozenset({"0808"}),
    hw=frozenset({"8004"}),
    evidence="issue #256 live slot-1 reads (7 days, display match); community CSV program 04",
)
# BASS3 SW0708/HW4304 answers its weekly programs only through `B555` (issue #235): the B524 timer messages of its
# ebusd configuration return an empty answer. jlrosende's reads of programs 00 (zone 1), 01 (cooling), 02 (hot water)
# and 03 (circulation) matched the remote; the community CSV (R91g, upstream PR #707) defines the same layout.
BASS3_SW0708 = HardwareProfile(
    name="bass3_sw0708",
    scan_type="bass3",
    device_type="HEATING_CONTROLLER",
    sw=frozenset({"0708"}),
    hw=frozenset({"4304"}),
    evidence=(
        "issue #235 live reads matching the remote; live `a6` writes on 2026-11-28 (heating, cooling, hot water: "
        "status 0 and read-back; 1 refused, 4 slot out of order); issue #307 twelve-slot heating and cooling writes "
        "of 2026-12-25; community CSV R91g / upstream PR #707"
    ),
)
# BASV0 SW0217/HW8803 (sensoCOMFORT VRC 720f, contributor howlettonline) loads ebusd's `15.basv.csv`, whose weekly
# programs are the B524 day messages (`Z1Timer_Monday`, ...) that this controller answers with
# `ERR: invalid position in decode`. It answers the same B555 messages as the BASS3 instead: `a3` limits, `a4` slot
# counts and `a5` slots, with up to 12 heating and cooling slots a day and 3 for hot water and circulation. The
# contributor also wrote cooling, hot water and heating days over B555 `a6` on 2026-12-21 (status 0, read back, shown
# on the controller); the integration's own write is tested against a simulated controller only.
BASV0_SW0217 = HardwareProfile(
    name="basv0_sw0217",
    scan_type="basv0",
    device_type="HEATING_CONTROLLER",
    sw=frozenset({"0217"}),
    hw=frozenset({"8803"}),
    scan_address="scan.15",
    evidence=(
        "contributor's bus 2026-12-21: read-only `a3`/`a4`/`a5` reads of all four programs "
        "(tests/fixtures/community/basv0_sw0217_b555_timer_reads.yaml), B524 day reads answer invalid position"
    ),
)
# HW5103 heat pumps answer b511/07 with the Status07 layout (upstream ebusd-configuration PR #614).
HMU00_HW5103 = HardwareProfile(
    name="hmu00_hw5103", scan_type="hmu00", hw=frozenset({"5103"}), evidence="upstream PR #614"
)
# flexoTHERM HMU00 SW0308/HW0403: B509 `RunStatsCompressorStarts` is no start counter there. Re-read on 1.14.1 it rose
# about 4 per 5 minutes while the compressor ran and fell by 2 while it was off (issue #233 timeline); three captures
# of the same unit show 624 and 560 weeks apart. The B51A `StatCompressorStarts` matches `CompressorStarts` instead.
# On HMU00 SW0522/HW5103 (owner) the B509 counter rises by exactly one per start, so the gate stays on SW0308.
HMU00_SW0308 = HardwareProfile(
    name="hmu00_sw0308",
    scan_type="hmu00",
    device_type="HEAT_PUMP",
    sw=frozenset({"0308"}),
    hw=frozenset({"0403"}),
    evidence="issue #233 timeline; flexotherm_issue102 and hmu00_issue102 captures",
)

# VRC 470 (scan id `47000`, circuit `470`). ebusd loads `15.470.csv` for every firmware, and it defines the controller's
# live values as plain `r` (`OutsideTemp`, `DisplayedRoomTemp`, `Hc1Pump`, ...): ebusd never polls them, so each froze
# at its first read (bai00_vrc470 capture, SW0128/HW6002: outside temperature held 8.94 degC for a day while a forced
# read gave 8.25 degC). Not gated on firmware because the CSV is not. ebusd lists the same identity at `scan.15` and
# `scan.26`, so `profile_owner` (unique scan address) never resolves it; the re-read rule matches the resolved
# heating controller against this profile instead.
VRC470 = HardwareProfile(
    name="vrc470",
    scan_type="47000",
    device_type="HEATING_CONTROLLER",
    evidence="bai00_vrc470_2026-12-10 capture; ebusd-configuration 15.470.csv (plain `r`, no poll priority)",
)
# VRT 350 (scan id `35000`, circuit `350`, issue #317). ebusd's `15.350.csv` defines the live values as plain `r`, so
# they stand still from the first read, as on the VRC 470. It too answers at `scan.15` and `scan.26`.
VRT350 = HardwareProfile(
    name="vrt350",
    scan_type="35000",
    device_type="HEATING_CONTROLLER",
    evidence="vrc350_issue179_2026-10-06 capture (SW0114/HW7102); ebusd-configuration 15.350.csv",
)
# The plain-`r` live values of `15.350.csv` that the energy poll re-reads on a VRT 350.
VRT350_PLAIN_READ_REGISTERS = frozenset(
    {
        "ActualRoomTempDesiredHc1",
        "CirPump",
        "DcfIsValid",
        "DisplayedHc1RoomTempDesired",
        "DisplayedHwcStorageTemp",
        "DisplayedRoomTemp",
        "GlobalSystemOff",
        "Hc1DayTemp",
        "Hc1NightTemp",
        "Hc1OPMode",
        "Hc1QuickVetoTemp",
        "Hc1SFMode",
        "HwcActualTempDesired",
        "HwcCircuitActive",
        "HwcLoadingIn430Active",
        "HwcOPMode",
        "LegioProtectActive",
        "RoomTemp",
        "StatusDcf",
        "Time",
    }
)
# Controllers whose ebusd configuration may lack the quick veto duration and end registers of a zone (issue #319):
# the BASV family and CTLV0 (frame `b524 020003002600` answering 3 h; a BASV3 reporter's end date and time reads).
BASV_QUICK_VETO = HardwareProfile(
    name="basv_quick_veto",
    scan_type="basv",
    device_type="HEATING_CONTROLLER",
    prefix_match=True,
    evidence="issue #319 reads on BASV3 SW0662; upstream 15.ctlv2.csv layout",
)
CTLV0_QUICK_VETO = HardwareProfile(
    name="ctlv0_quick_veto",
    scan_type="ctlv0",
    device_type="HEATING_CONTROLLER",
    evidence="issue #319; ecotec_vrt380_15700 capture lists Z1QuickVetoTemp without the duration",
)
QUICK_VETO_PROFILES = (BASV_QUICK_VETO, CTLV0_QUICK_VETO)
# Any BAI boiler interface (`BAI00`, ...). ebusd's `bai` CSV defines the boiler's live values and counters as plain `r`;
# the re-read rule nominates them on every node this profile matches, so a heat pump that lists the same names
# (`HcHours`, `HcStarts`) gets no extra reads.
BAI = HardwareProfile(
    name="bai",
    scan_type="bai",
    device_type="HEATING_CONTROLLER",
    prefix_match=True,
    evidence="bai00_vrc470_2026-12-10 capture; ebusd-configuration vaillant/bai.0010006101.inc (plain `r`)",
)
# The plain-`r` live values of `15.470.csv` that the energy poll re-reads on a VRC 470 controller.
VRC470_PLAIN_READ_REGISTERS = frozenset(
    {
        "ActualRoomTempDesiredHc1",
        "DcfIsValid",
        "DisplayedHc1RoomTempDesired",
        "DisplayedRoomTemp",
        "GlobalSystemOff",
        "Hc1DayTemp",
        "Hc1NightTemp",
        "Hc1OPMode",
        "Hc1PreOrContinuosHeatingActive",
        "Hc1Pump",
        "Hc1SFMode",
        "HwcOPMode",
        "OutsideTemp",
        "StatusDcf",
        "Time",
    }
)

# The owner's heat pump: HMU00 SW0522/HW5103. Its installer settings (`B51A 05ff34xx/35xx`) were read live on
# 2026-11-24 and match the display values the community CSV records (R91g): -60/60 degmin, 7.0/5.0 K, 900 mbar.
HMU00_SW0522 = HardwareProfile(
    name="hmu00_sw0522",
    scan_type="hmu00",
    device_type="HEAT_PUMP",
    sw=frozenset({"0522"}),
    hw=frozenset({"5103"}),
    evidence="owner live reads 2026-11-24 (read -def), equal to the community CSV display values",
)

# HMU00 HW5103 firmwares whose installer settings were read on the owner's unit and whose D.230 write was tested:
# SW0522, and SW0904 after its update (2026-12-26: same values and limits, -60 written unchanged and read back). Kept
# apart from `HMU00_SW0522`: SW0904 answers `B516 14`, so it has no unreliable register.
HMU00_INSTALLER = HardwareProfile(
    name="hmu00_installer",
    scan_type="hmu00",
    device_type="HEAT_PUMP",
    sw=frozenset({"0522", "0904"}),
    hw=frozenset({"5103"}),
    evidence="owner live reads and write 2026-11-24, 2026-12-01 (SW0522) and 2026-12-26 (SW0904)",
)

# aroTHERM HMU00 SW0517/HW5103 of issue #259 (2026-11-26 capture): `B516 14` (`PowerConsumptionHmu`) answers empty.
HMU00_SW0517 = HardwareProfile(
    name="hmu00_sw0517",
    scan_type="hmu00",
    device_type="HEAT_PUMP",
    sw=frozenset({"0517"}),
    hw=frozenset({"5103"}),
    evidence="issue #259 capture hmu00_sw0517_issue259_2026-11-26_091330 (B516 14: ERR invalid position)",
)

# HMU00 HW5103 firmwares where `B509 5402005b0d` (electrical power in W) was decoded: SW0901 in the
# arotherm_basv_boost_off capture (1584 W next to `PowerConsumptionHmu` 1.584 kW), SW0522 live on the owner's unit
# (752.4 W next to `CurrentConsumedPower` 0.7 kW, 2026-11-26) and SW0517 by the issue #259 reporter (892 W next to
# 0.8 kW). ebusd's HW5103 configuration does not define it.
HMU00_B509_POWER = HardwareProfile(
    name="hmu00_b509_power",
    scan_type="hmu00",
    device_type="HEAT_PUMP",
    sw=frozenset({"0517", "0522", "0901", "0904"}),
    hw=frozenset({"5103"}),
    evidence="arotherm_basv_boost_off capture (SW0901); owner live reads (SW0522, SW0904); issue #259 (SW0517)",
)

# HMU00 HW5103 firmwares where `B509 5402005e0d` (water-side heat output in W, float) was read (issue #259): SW0517
# 4571 W next to 3.7 kW yield and 0.8 kW consumption (capture) and 4234 W next to 3.4 and 0.8 kW, SW0522 on the owner's
# unit 2246.75 W next to 1.8 kW and 378.9 W (2026-11-29), SW0901 only 0 W while idle (strong assumption there).
HMU00_B509_HEAT_OUTPUT = HardwareProfile(
    name="hmu00_b509_heat_output",
    scan_type="hmu00",
    device_type="HEAT_PUMP",
    sw=frozenset({"0517", "0522", "0901", "0904"}),
    hw=frozenset({"5103"}),
    evidence="issue #259 (SW0517 frame d4d78e45, SW0901 idle frame); owner live reads (SW0522, SW0904)",
)
# Firmwares whose `RunDataHeatOutput` has no non-zero reading of its own, so its entity starts disabled.
HMU00_SW0901 = HardwareProfile(
    name="hmu00_sw0901",
    scan_type="hmu00",
    device_type="HEAT_PUMP",
    sw=frozenset({"0901"}),
    hw=frozenset({"5103"}),
    evidence="issue #262 capture: heat output 0 W while idle",
)
HMUX0_UNPROVEN_HEAT_OUTPUT = HardwareProfile(
    name="hmux0_unproven_heat_output",
    scan_type="hmux0",
    device_type="HEAT_PUMP",
    sw=frozenset({"0405", "0502"}),
    hw=frozenset({"0504"}),
    evidence="issue #252 (SW0502) and discussion #31 (SW0405): passive set only, no non-zero heat output reading",
)
# SW0407 answers the electrical power and heat output to ebusd itself (issue #259, a bus without a gateway: 428.3 W and
# 1711.6 W). SW0502 shares the passive profile above but has no such reading.
HMUX0_SW0407_ACTIVE_POWER = HardwareProfile(
    name="hmux0_sw0407_active_power",
    scan_type="hmux0",
    device_type="HEAT_PUMP",
    sw=frozenset({"0407"}),
    hw=frozenset({"0504"}),
    evidence="issue #259 live reads without a gateway",
)

# Registers a firmware reports with a layout that does not match their name. They get no entity and no active read on
# the profile's owner; a YAML `enabled: true` override still creates the entity.
UNRELIABLE_REGISTERS: tuple[tuple[HardwareProfile, frozenset[str]], ...] = (
    (HMU00_SW0308, frozenset({"RunStatsCompressorStarts"})),
    # A flexoTHERM has no fan, and its Fan 1 Starts answer (issue #272) decodes to values that match no reading.
    (HMU00_SW0308, frozenset({"RunStatsFan1Starts"})),
    # `B516 14` answers empty on these firmwares (owner live read on SW0522, issue #259 capture on SW0517); SW0901,
    # SW0902 and SW0905 decode it (issue #227 captures).
    (HMU00_SW0517, frozenset({"PowerConsumptionHmu"})),
    (HMU00_SW0522, frozenset({"PowerConsumptionHmu"})),
)
# Plain-`r` registers a firmware's owner re-reads on the energy interval instead of an unreliable one: on SW0308 the
# B51A `StatCompressorStarts` is the start counter (2982, equal to `CompressorStarts`, issue #233).
FIRMWARE_ENERGY_REREADS: tuple[tuple[HardwareProfile, frozenset[str]], ...] = (
    (
        HMU00_SW0308,
        frozenset(
            {
                "StatCompressorStarts",
                "StatCompressorHours",
                "StatBuildingPumpHours",
                "StatBuildingPumpStarts",
                "StatEEVSteps",
            }
        ),
    ),
)


# Return a node's identity check against a profile, including node type and scan address.
# A name or firmware match alone must not authorise a definition on the wrong device role.
def node_matches(profile: HardwareProfile, node: DeviceNode) -> bool:
    if profile.device_type and node.device_type.name != profile.device_type:
        return False
    if profile.scan_address and node.scan_address.casefold() != profile.scan_address:
        return False
    return profile.matches_scan(node.scan_type, node.scan_sw, node.scan_hw)


# Return the casefolded `circuit.name` keys of registers whose owner firmware reports them unreliably.
def unreliable_register_keys(graph: DeviceGraph | None) -> frozenset[str]:
    keys: set[str] = set()
    for profile, names in UNRELIABLE_REGISTERS:
        owner = profile_owner(graph, profile)
        if owner is not None:
            keys.update(f"{owner}.{name}".casefold() for name in names)
    return frozenset(keys)


# Return the one circuit that matches a profile with a current, unique scan identity.
# Ambiguous or stale scan evidence must fail closed instead of picking a circuit.
def profile_owner(graph: DeviceGraph | None, profile: HardwareProfile) -> str | None:
    if graph is None:
        return None
    matches = [
        node
        for node in graph.nodes.values()
        if node_matches(profile, node) and has_current_unique_scan_identity(graph, node)
    ]
    return matches[0].circuit if len(matches) == 1 else None


# The circuit of the resolved heating controller when it matches a profile with a complete, consistent identity. For
# controllers ebusd lists at two scan addresses (`scan.15` and `scan.26`), which `profile_owner` never resolves.
def controller_owner(graph: DeviceGraph | None, profile: HardwareProfile) -> str | None:
    controller = graph.heating_controller_result().node if graph is not None else None
    if graph is None or controller is None or not node_matches(profile, controller):
        return None
    scan_type = controller.scan_type.casefold()
    rows = [row for row in graph.scan_identities if row.scan_type.casefold() == scan_type]
    if not rows or not all(row.complete for row in rows):
        return None
    if len({(row.scan_sw.casefold(), row.scan_hw.casefold()) for row in rows}) != 1:
        return None
    if controller.scan_address and controller.scan_address.casefold() not in {row.address.casefold() for row in rows}:
        return None
    if (controller.scan_sw.casefold(), controller.scan_hw.casefold()) != (
        rows[0].scan_sw.casefold(),
        rows[0].scan_hw.casefold(),
    ):
        return None
    return controller.circuit


# Controllers whose timer programs are one message per weekday.
_DAY_MESSAGE_TIMER_PROFILES = (VRT350, VRC470)


# The day-message programs with a tested write, on the one controller firmware of that test (issue #317: cl20-ff wrote
# `HcTimer_Monday` on a VRT 350 SW0109/HW7102, read it back and saw three slots on the controller's screen).
VRT350_HC_WRITE = HardwareProfile(
    name="vrt350_hc_write",
    scan_type="35000",
    device_type="HEATING_CONTROLLER",
    sw=frozenset({"0109"}),
    hw=frozenset({"7102"}),
    evidence="issue #317: write and read-back of `HcTimer_Monday`",
)
_WRITABLE_DAY_MESSAGE_PROGRAMS = ((VRT350_HC_WRITE, frozenset({"HcTimer"})),)


# The (circuit, prefix) day-message programs that may be written on the resolved controller.
def writable_day_message_programs(graph: DeviceGraph | None) -> frozenset[tuple[str, str]]:
    writable = {
        (owner, prefix)
        for profile, prefixes in _WRITABLE_DAY_MESSAGE_PROGRAMS
        if (owner := controller_owner(graph, profile)) is not None
        for prefix in prefixes
    }
    return frozenset(writable & day_message_programs(graph))


# The (circuit, prefix) weekly programs of the resolved controller that are one message per weekday: all seven are
# listed and no per-slot message is.
def day_message_programs(graph: DeviceGraph | None) -> frozenset[tuple[str, str]]:
    owners = [owner for profile in _DAY_MESSAGE_TIMER_PROFILES if (owner := controller_owner(graph, profile))]
    if graph is None or not owners:
        return frozenset()
    keys = {key.casefold() for key in (*graph.raw_registers, *graph.placeholder_registers)}
    return frozenset(
        (owner, prefix)
        for owner in owners
        for prefix in DAY_MESSAGE_PROGRAMS
        if all(
            f"{owner}.{prefix}_{day}".casefold() in keys and f"{owner}.{prefix}_{day}0".casefold() not in keys
            for day in WEEKDAYS
        )
    )


# The resolved controller and its zone numbers whose quick veto registers the integration may define: it matches a
# quick veto profile and ebusd lists the zone's `QuickVetoTemp`.
def quick_veto_zones(graph: DeviceGraph | None) -> tuple[str, tuple[int, ...]] | None:
    owner = next((found for profile in QUICK_VETO_PROFILES if (found := controller_owner(graph, profile))), None)
    if graph is None or owner is None:
        return None
    keys = {key.casefold() for key in (*graph.raw_registers, *graph.placeholder_registers)}
    zones = tuple(number for number in (1, 2, 3) if f"{owner}.z{number}quickvetotemp".casefold() in keys)
    return (owner, zones) if zones else None


# Whether a complete scan row is covered by a profile (used where the owner comes from scan rows).
# HMUX0 ownership is resolved from scan rows, so the firmware check must share the profile table.
def scan_matches(profile: HardwareProfile, scan: ScanIdentity) -> bool:
    return scan.complete and profile.matches_scan(scan.scan_type, scan.scan_sw, scan.scan_hw)


# Verify that a device node still matches exactly one current scan identity.
# Cached node metadata cannot authorize bus traffic after scans conflict or disappear.
def has_current_unique_scan_identity(graph: DeviceGraph, node: DeviceNode) -> bool:
    address = node.scan_address.casefold()
    scan_type = node.scan_type.casefold()
    if not address or not scan_type:
        return False
    if any(
        not row.complete and (row.address.casefold() == address or row.scan_type.casefold() == scan_type)
        for row in graph.scan_identities
    ):
        return False

    grouped: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for row in graph.scan_identities:
        grouped.setdefault((row.address.casefold(), row.scan_type.casefold()), []).append(
            (row.scan_sw.casefold(), row.scan_hw.casefold())
        )

    normalized: list[tuple[str, str, str, str]] = []
    conflicting_addresses: set[str] = set()
    conflicting_types: set[str] = set()
    for (row_address, row_type), identities in grouped.items():
        software = {sw for sw, _ in identities if sw}
        hardware = {hw for _, hw in identities if hw}
        if len(software) > 1 or len(hardware) > 1:
            conflicting_addresses.add(row_address)
            conflicting_types.add(row_type)
            continue
        normalized.append((row_address, row_type, next(iter(software), ""), next(iter(hardware), "")))

    if address in conflicting_addresses or scan_type in conflicting_types:
        return False
    matching = [row for row in normalized if row[:2] == (address, scan_type)]
    if len(matching) != 1:
        return False
    if sum(row[1] == scan_type for row in normalized) != 1:
        return False
    if sum(row[0] == address for row in normalized) != 1:
        return False
    _, _, scan_sw, scan_hw = matching[0]
    return scan_sw == node.scan_sw.casefold() and scan_hw == node.scan_hw.casefold()

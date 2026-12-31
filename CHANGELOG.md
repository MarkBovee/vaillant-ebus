# Changelog

## 1.20.3 - 2026-12-31

### Added

- **Hydraulic station power on VWZIO software 0406** (hardware 0504). The integration listens for the power message
  the system already sends and reads nothing new, so the sensor stays unavailable until that message passes. A dump
  shows about 2.2 kW while the compressor is off during hot water, most likely the backup heater. Runtime and start
  counters of the heater are not available on this software yet (issue #312). Thanks Catwiesel71 for the dumps.

## 1.20.2 - 2026-12-31

### Fixed

- **Heating circuit settings could disappear** when the boiler interface still listed an old zone 1 humidity
  definition from an earlier version, for example next to a VRT 350. That empty zone 1 hid every `Hc1*` entity of the
  controller. A zone without data now counts only when it holds a register of the same controller (issue #317).

## 1.20.1 - 2026-12-31

### Changed

- **VRT 350: the zone heating program can be changed** on software 0109, hardware 7102, the firmware the write was
  tested on. A day holds up to three time slots on a 10-minute grid. Clearing a day, a slot ending at midnight and a
  day with another day selector than `selected` are refused, as are the hot water and circulation programs
  (issue #317). Thanks cl20-ff for the write tests.
- **HMUX0 SW0405: status and live values** such as the status code, compressor speed and electrical power now show
  from the messages the heat pump already sends. The integration reads nothing new on this software (discussion #31).
  The heat output entity starts disabled. Thanks heimgreg for the dump.

## 1.20.0 - 2026-12-30

### Changed

- **Each system now has its own devices.** Two ebusd systems in one Home Assistant no longer share a device when they
  use the same circuit name (issue #273). Device identifiers now include the config entry, and existing devices are
  moved once at the first start. With one system, device ids, entity ids and areas stay as they are. Make a backup
  before you update.
- With two systems on Home Assistant older than 2026.8, a shared device is split into one device per system. The new
  one gets the same area, name and labels. **Device automations of one system must be picked again.**
- Controllers that spell it `ContinuosHeating` now show it as "Continuous Heating", with `off` instead of `-26`
  (#328).
- `SFMode` entities without a zone or for one heating circuit are now called "Special Function" (#329).
- **BASS3 (SW0708): heating and cooling days of up to 12 time slots can be changed.** Cooling and hot water each
  have one target temperature for the whole program, so give every slot the same one; a new temperature applies to
  every day. Thanks @R91g for the write tests (issue #307).

### Fixed

- **Time program calendars: moving or adding a slot that overlaps on one day no longer changes another day.** A move
  onto such a day could lose the slot (issue #307).

## 1.19.4 - 2026-12-26

🎄 **MERRY CHRISTMAS!** 🎄

### Fixed

- The entity cleanup no longer switches off an entity that has had data, such as `COP Cooling` in winter. The
  integration now remembers across restarts which registers answered, and it keeps any entity Home Assistant has
  long-term statistics for.
  Right after this update, an entity without statistics counts as used once its register has answered again.
- "Remove all possible stale entities" no longer takes entities that have had data or have statistics. They are
  listed separately, so you can still remove them one by one. Zones your controller reports as unused are handled as
  before.
- aroTHERM/flexoTHERM HMU00 SW0904 (HW5103) gets the installer settings again (D.230, D.231, D.233, D.267, D.363),
  the writable D.230 and the electrical power and heat output readings, which were lost after the firmware update.

## 1.19.3 - 2026-12-25

🎄 **MERRY CHRISTMAS!** 🎄

### Fixed

- **geoTHERM hot water temperature names.** "Temperature" is now "Current Temperature", and "Setpoint Temperature" is
  now "Maximum Temperature", which new installations switch off. An existing entity keeps its entity id and stays on.
  Thanks @GitMensch (issue #318).

### Changed

- **Cleaning up stale entities no longer takes one click per entity.** The repair and **Purge Stale Entities** now
  have a tick box per group: remove all stale entities, switch off all entities without data, remove all empty devices.
  To keep a few, choose per item and remove them from the prefilled selection. Nothing is ticked by default, and
  customized or possibly active zone entities are still only removed one by one. The preview now lists every item
  instead of the first 15.

## 1.19.2 - 2026-12-24

### Fixed

- **geoTHERM hot water (`hwc`)** shows its mode and status, one sensor per value, instead of only unavailable
  entities. Thanks @GitMensch (issue #318).
- **Commands that can only be written** (such as `Load` or `Party`) no longer become sensors. If you had such a sensor,
  the stale entities repair offers to remove it (issue #318).

## 1.19.1 - 2026-12-24

### Added

- **Time programs on a BASV0 (sensoCOMFORT VRC 720f).** Calendars and `read_time_program` for heating, cooling, hot
  water and circulation, with up to 12 heating and cooling slots a day. Heating, cooling and hot water can be edited;
  circulation is read-only. The writes were tested by the contributor on their own controller, not by the maintainer.
  Thanks @howlettonline (PR #316, issue #314).
- **VRT 350 thermostat.** It is now recognised and its temperatures and states are read again every poll or every
  15 minutes. Its hot water operation mode is a read-only sensor (it was a select).
- **Time programs as read-only calendars** on the VRT 350 and the VRC 470. Thanks @cl20-ff and @ortaluis (issue #317).
- **Quick veto on BASV and CTLV0 controllers.** The integration now reads the duration and end of a quick veto and can write the
  duration. A quick veto is only offered once the controller has answered them. This still needs a test on a real controller (issue #319).
- **HMUX0 SW0303.** Compressor runtime and start counters for heating and hot water, and run statistics. Thanks
  @lebe396 (issue #313).
- **Backup heater of the VWZIO (SW0901 and SW0902).** Runtime, starts for heating and hot water, total hours and power.
  The messages come from a pull request on the ebusd configuration and still need a test on a real system.
  Thanks @Catwiesel71 (issue #312).
- **geoTHERM heat pumps.** Flow and brine temperatures, environment energy and environment power. Thanks @GitMensch
  (issue #318).
- **BASS3: all 12 heating and cooling slots a day are read.** Days with more than three slots can be viewed but not
  changed, because no longer write has been tested. Thanks @R91g for the measurements (issue #307).

### Fixed

- **Calendar slots that end at midnight** can be edited again. Thanks @howlettonline (PR #315).
- **Home Assistant 2026.3 to 2026.7:** child devices are linked to their parent again, and calls that Home Assistant
  2027 removes are replaced (issue #309). This was checked against the Home Assistant 2026.3 source, not run on it.
- **Live temperature and pressure sensors** now keep long-term statistics. Thanks @szflo (issue #311).
- **A heat pump is no longer named aroTHERM** before its model is known, so new entities don't get an aroTHERM entity id
  on another model. Thanks @szflo (issue #310).
- **The stale entities repair** no longer offers to switch off registers that ebusd has not read yet (issue #305).
- **Boiler state number** is read on every poll instead of every 15 minutes (issue #295).
- **Discovery dumps** no longer claim that read-only registers are writable (issue #318).

## 1.19.0 - 2026-12-21

### Fixed

- **Heating yield no longer wraps at 65,536 kWh.** On an HMU00 heat pump, ebusd reads `YieldHc` and
  `TotalEnergyUsage` as a 2-byte number, but the heat pump sends 4 bytes. The integration now reads both values itself
  with a temporary 4-byte definition and shows that value on the same entity; ebusd's own configuration isn't changed.
  The integration's own HMUX0 `YieldHc` and `YieldHwc` definitions were 2 bytes too and now read 4 bytes. Thanks
  @cmarqu (issue #303).

  If your total was above 65,536 kWh, the sensor jumps up once by 65,536 kWh (for example from 603 to 66,139). The
  energy statistics then show that jump as one large hour. You can correct that hour under Developer Tools >
  Statistics: search for the sensor, click the adjust icon and change the value of that hour.
- **Live entities after an ebusd restart.** After ebusd restarts, many values read `no data stored` until something
  reads them again. Entities of such registers (for example the VRC 700 controller time, `PumpAdditionalTime`,
  `GlobalSystemOff` and `PrFuelSumHc`) now stay in place instead of turning into leftovers, and the "Stale Vaillant
  eBUS entities" repair no longer offers them for removal. The `hmu.DateTime` fields (state, time, date and outside
  temperature) no longer depend on what ebusd had in its cache at startup; on a heat pump that didn't have them yet,
  they're added switched off. Without a radio signal the time and date fields show as unknown. Thanks @cmarqu
  (issue #305).
- **Stale entities repair that could not be closed.** The repair is now only shown while ebusd's bus scan is finished,
  which is the same condition its cleanup needs. While ebusd is still scanning, it's removed, and it comes back on its
  own once the scan has finished and leftovers still exist. Thanks @AlBundy00 (issue #304).
- **Preset "none" on a sensoCOMFORT (ctlv3).** Ending a quick veto now uses `Z1ManualTemp` when the controller has no
  `Z1DayTemp`, as on the ctlv3. Before, nothing was written and the veto stayed on. In auto mode the cancel holds the
  manual setpoint until the veto ends by itself. When neither value is known, Home Assistant shows an error and nothing
  is written. This is tested against a ctlv3 capture, not on a real ctlv3 controller. Thanks @face0b1101 (issue #298).
- **VRC 700 hybrid settings names.** Hybrid Manager, Backup Heater For and Alternative Point now get their names,
  diagnostic category and the `-21 = off` label also when ebusd knows these registers itself, not only through the
  integration's temporary reads. Their entity ids don't change (issue #280).
- **Controller yield and gas counters.** `YieldTotal` and the `PrFuelSum*` counters of the controller are read again every
  15 minutes. Before, they stayed at the same value for days. On a system without gas the fuel counters can now appear
  with 0. Thanks @cmarqu (issue #301).
- **Zone 1 leftovers on a system without a zone controller.** On a bus with no zone controller (for example a boiler
  with an E7C room unit), the "Stale Vaillant eBUS entities" repair now offers the old Zone 1 entities and the empty
  controller device for removal. Nothing is removed until you select it (issue #282).
- **Adding a second ebusd.** When an entry already exists, the setup no longer searches for ebusd and goes straight to
  the host and port form, so a second ebusd can be added. Two systems still share device entries, because the device
  identifiers don't include the entry yet; that part of issue #273 is still open.
- **Controller counters.** `SolarYieldTotal` is read again every 15 minutes too, and the sensoCOMFORT `YieldTotal`
  is now a `total_increasing` sensor like the VRC 700 one. Its unit and statistics stay the same.
- **Boiler pump power.** The BAI pump power (`PumpPower`) is read again on the energy interval, so it no longer stays at
  its old value after the pump stops (issue #295).

### Added

- **SetMode fields of the heat pump.** The request the controller sends to an HMU heat pump (`hmu.SetMode`) now shows
  as separate entities: the requested heating mode and temperatures, and binary sensors for heating blocked, hot water
  blocked, backup heater released and cooling released. The requested flow temperature starts disabled because it
  repeats the target flow temperature. Only the exact `hmu` circuit with the full 10-part value gets these entities.
  Thanks @cmarqu (issue #306).

### Not changed

- The Alternative Point keeps showing `off` for `-21` and therefore has no °C unit: Home Assistant can't show a text
  state on a temperature sensor.

## 1.18.4 - 2026-12-15

### Fixed

- **Boiler flow temperature and water pressure.** The BAI flow temperature and water pressure are read again on the
  energy interval. They no longer stay at the same value after a Home Assistant restart, when ebusd still has the old
  value in its cache. Thanks @dkorunic (PR #294).
- **Heat pump flow temperature.** The heat pump flow temperature (`hmu.FlowTemp`) is read again on the energy interval.
  It no longer freezes after a restart (issue #296).
- **VRC 700 hybrid settings names.** Hybrid Manager, Backup Heater For and Alternative Point have their translation
  keys again, so Home Assistant shows their translated names (issue #280). The values are unchanged.

### Not changed

- The stale Zone 1 entities and the empty controller device (issue #282) and the duplicate device identifiers with two
  ebusd instances (issue #273) are still open.

## 1.18.3 - 2026-12-11

### Fixed

- **Newest Error History entry.** Reads now request index 0 and refresh discovered history entries every 15 minutes
  instead of reusing ebusd's cached last index. Thanks @dkorunic (issue #291, PR #292).

## 1.18.2 - 2026-12-11

### Fixed

- **Wireless outdoor temperature.** A live `Broadcast.Outsidetemp` value now creates the outside-temperature sensor
  even when `basv.OutsideTemp` is unavailable; other broadcast registers stay hidden (issue #288).

## 1.18.1 - 2026-12-11

### Added

- **VWZIO electric-energy totals.** The backup-heater total is available on HW5103 firmware SW0901, SW0902 and SW0905.
  Heating and hot-water breakdowns are opt-in on SW0902 because available evidence comes from reported totals, not raw
  counter frames (discussion #278, issue #600).

### Fixed

- **Withheld entities no longer trigger repeated reloads.** Cached values no longer cause discovery to re-enable entities
  excluded by the firmware reliability gate; eligible live entities still enable normally (issue #272).

## 1.18.0 - 2026-12-10

### Added

- **VRC 700 hybrid settings.** Read-only entities for Hybrid Manager, Alternative Point, Bivalence Point,
  Backup Heater For and Emergency Flow Temperature are available on matching VRC 700 hardware. They start disabled
  and can be enabled in Home Assistant. The integration uses temporary ebusd reads without replacing native registers.
  The released integration still needs a test on the reported controller. Thanks @cmarqu for the captures and display
  comparisons (issue #280).
- **VRC 470 and BAI live values.** The VRC 470 is recognized as a heating controller, and its live values and BAI
  boiler values and counters are re-read on the energy interval. New reads require current, consistent scan evidence.
  Thanks @dkorunic for the implementation and capture (PR #285).

### Changed

- **Stale entity cleanup requires a selection.** The repair and options flow now show separate, unselected entity and
  device choices, recheck the settled scan and preview, and refuse changed or newly appearing candidates. Customized
  entities and devices stay protected by default. This does not yet resolve the Zone 1 and empty-device case in #282.
  Thanks @Bolero27 for investigating that case and testing PR #284.
- **E7C room controller measurements.** The E7C room-temperature, setpoint and related temperature registers include
  units and measurement metadata; the raw and displayed room temperatures have separate entities. Plain-`r` values
  are re-read on the energy interval, and existing temperature statistics are relabelled with the correct unit.
  Thanks @Bolero27 for the implementation and live test (issue #281, PR #283). Writable controls and a climate entity
  are not included.
- **Faster Energy Integral updates.** When available and permitted by the bus safety checks, `EnergyIntegral` is
  re-read on the normal poll interval, 30 seconds by default, rather than the energy interval. A short-lived zero can
  still fall between polls. Thanks @schurl85 for the report (issue #259).

### Fixed

- **Shared and stale device cleanup.** Device removal now requires exclusive config-entry ownership and rejects
  customized or unknown ownership. Temporary hybrid readings clear on scan loss, transport failure and bus guard pause.
- **Withheld fan entities after discovery.** Discovery now reconciles cached entities that the current hardware
  profile withholds, including the reported flexoTHERM fan counter case. Whether this resolves the reporter's
  remaining entity still needs confirmation. Thanks @szflo for checking 1.17.1 (issue #272).
- **Discovery dumps with response-less telegrams.** A grab row with a request but no response no longer makes the
  entire raw capture fail. The reporter still needs to confirm the export on their installation (issue #152;
  thanks @TheMagnificent7).

### Developer tools

- YAML validation skips ignored research files and uses the same project-file checks locally and in CI.
- Attachment downloads preserve files that share a name instead of overwriting them.

## 1.17.1 - 2026-12-07

### Added

- **German entity and device names.** A Home Assistant system set to German shows German names. English systems see no change. New entity IDs stay English, so they match existing installs. Device names need Home Assistant 2026.11 or later; older versions keep the English device name. Thanks @majestixx (PR #276).

### Changed

- **Controller Yield Total is a regular kWh sensor.** `ctlv2.YieldTotal` now has unit kWh, device class energy and state class `total_increasing`, and it is no longer a diagnostic entity. The unit is an owner decision; no capture proves it on the ctlv2 circuit yet. Thanks @majestixx (PR #277).

### Fixed

- **Controller Yield Total statistics.** Since the change to kWh in this release, Home Assistant stopped recording long-term statistics for `ctlv2.YieldTotal`, because the statistics recorded before had no unit. On start, the integration now relabels those stored statistics to kWh (issue #277 follow-up). The recorded values are not converted or removed.
- **Parent device link on older Home Assistant versions.** The child devices of a heat pump system were linked with a Home Assistant function that may be missing on the versions the integration declares (2026.3). The link now uses a function available on those versions too.
- **Maximum residual head on SW0308.** D.231 reports up to 1100 mbar on a flexoTHERM SW0308, but the plausible range stopped at 900, so the value read unavailable. The range now goes up to 1100; values above it are still rejected (issue #272).
- **Fan 1 Starts on a flexoTHERM SW0308.** A flexoTHERM has no fan, and its answer decoded to values that match no reading. The entity is no longer created on that firmware (issue #272).

- **Frozen values and empty calendars on CTLV2 and HMU00 systems.** ebusd defines these messages as plain `r` and never polls them, so the values stayed at their first read and the time programs were never read. Controller temperatures, settings and states, and heat pump run data are now re-read on the 5-minute energy interval. Time programs are read on the 15-minute interval, limited to the slots in use. Thanks @majestixx (PR #275).

## 1.17.0 - 2026-12-01

Counters that no longer jump when ebusd decodes the answer of another register, counters that no longer stand still,
editable heating and cooling calendars on a BASS3, and the compressor start setting (D.230) on one tested heat pump.

### Fixed

- **Counters that jump for a few minutes.** On the bus an answer carries no register name, and now and then ebusd takes
  an answer meant for another device. A start counter of 14855 then read 12288, and a yield of 7084 kWh read 3145857,
  which stayed in the statistics for good. A counter that drops or makes a large step is now checked with a fresh read
  first. If that can't confirm it, the sensor reads unknown until the real value is back. Jumps that are already in
  your statistics stay there.
- **Runtime, start and electricity counters that stood still** (issue #259, thanks @schurl85). ebusd only reads these
  when someone asks, and nobody did: compressor, fan, pump, valve, heating and hot water hours and starts, and the
  controller's electricity counters on a `ctlv2` controller, where "this month" could still show last month. They're now
  read every 15 minutes.
- **Heating and cooling calendars on a BASS3 couldn't be edited** (issue #235, thanks @jlrosende). 1.16.4 said they
  could, but only the hot water calendar offered it. A change that would empty a day, or fill an empty one, is refused
  before anything is written, and a new heating slot no longer takes the hot water temperature.
- **Installer settings with impossible values.** A setting outside the range the heat pumps report (for example 129 for
  D.230) is ignored.

### New

- **Choose how long the compressor runs (D.230)** from Home Assistant, with the list "Compressor Run Length (D.230)":
  from "short runs, more starts (-30 °min)" to "long runs, fewer starts (-100 °min)". Only on HMU00 SW0522, where a
  write was tested (-60 and -100); other heat pumps keep the read-only sensor. On SW0522 the list replaces the sensor,
  so the old sensor shows up as a stale entity you can remove.

## 1.16.4 - 2026-11-29

A Trouble Codes sensor that understands "no error" (1.16.3 got this wrong), live values on HMUX0 heat pumps that keep
updating after a restart, time programs you can edit on a BASS3, and the heat output in watts.

### Fixed

- **"Trouble Codes" and "Error" unknown without a fault** (issue #267, thanks @cmarqu and @szflo). The 1.16.3 change was
  wrong: it dropped the answer "no error" and showed unknown where 1.16.2 showed off. "No error" now gives off, and the
  Error entity shows `none`. The error register is read every 5 minutes, so a fault that has cleared goes away.
  The Error entity of a VR 71 is switched on for the same reason.
- **"Trouble Codes" on while "Error" says `none`** (issue #264, thanks @speedoxx007). 1.16.3 said this was fixed, but it
  wasn't. Some HMUX0 heat pumps report an empty error slot as `-1`, which counted as a fault. It no longer does. We wait
  for a confirmation that this was the cause in #264.
- **Live values updated only every 5 minutes on HMUX0 heat pumps** (issue #260, thanks @Roan-V). After a restart or
  rediscovery the integration took its own definitions in ebusd for a configuration file, and stopped defining its
  values. On SW0406 that stopped the fast reads of power, flow and energy integral. Other HMUX0 firmwares lost the status
  code in the same way. Four refrigerant temperatures on SW0406 start disabled for new installations, as intended
  since 1.16.0.
- **Definitions lost when the ebusd add-on restarts.** If ebusd no longer lists the integration's definitions, they're
  sent again once its bus scan has finished, without a reload.

### New

- **Edit the time programs on a BASS3 (SW0708)** (issue #235, thanks @jlrosende and @R91g): heating, cooling and hot
  water, from the calendars and `write_time_program`. A day is written as a whole. If the controller refuses a slot
  halfway, the old day is put back, and the error tells you what the controller holds. Circulation stays read-only, and
  a day can't be emptied or filled from empty yet.
- **Heat Output in watts** (issue #259, thanks @schurl85, @numbernine-git and @rmalbrecht) on HMU00 HW5103 with firmware
  SW0517, SW0522 and SW0901, and on HMUX0 SW0407. It starts disabled on SW0901, where we only saw 0 W so far.
- **Electrical Power Consumption on HMUX0 SW0407 without a gateway** (issue #259, thanks @numbernine-git). Restart the
  ebusd add-on once after the update, so the old definition is gone.
- **Units and statistics for four lifetime counters** (issue #268, thanks @cmarqu): compressor hours, building pump hours
  and starts, and EEV steps. They're off by default, as before, and read every 5 minutes on HMU00 SW0308.
- The hot water entity of a gas boiler shows `heating` as an attribute (issue #191, thanks @TheMagnificent7), and its
  operation modes have icons (discussion #31, thanks @jrosink).
- Flow temperature targets show one decimal (issue #260, thanks @peroni1000).

### Not changed yet

- Zone 3 and Solar devices that come back on systems without them (issue #152): a dump from that moment is needed.

## 1.16.3 - 2026-11-28

Entities that no longer drop out while a value is idle, the hot water entity back on the community CSV, "DHW
Heating" for gas boilers, a Trouble Codes sensor that ignores read errors, and the brine frost protection setting on
older flexoTHERM units.

### Fixed

- **Entities that went "unavailable" and landed in the repair** (issue #262, thanks @rmalbrecht and @jrosink; issue
  #152, thanks @TheMagnificent7). When a value read "no data stored" for a while, for example "Status Compressor
  State" while the compressor was off or a timer slot you never set, the integration switched the entity off. Home
  Assistant then called it "no longer provided", the "Stale Vaillant eBUS entities" repair offered to delete it, and
  each switch-off reloaded the integration, so other entities showed "unavailable" for a second. An entity whose value
  arrived once now stays on while the value is idle. An entity that never had a value is still switched off.
- **Hot water entity missing on the R91g community CSV** (discussion #31, thanks @jrosink). That configuration has
  system-wide holiday dates instead of the hot water ones, and the water heater was only created with all of them.
  It's now created without them; away mode is then not offered, and an away request is refused.
- **"Trouble Codes" on without a fault** (issue #264, thanks @speedoxx007). An ebusd read error or "no data stored"
  counted as an error code. They no longer do, and when neither the heat pump nor the controller answers, the sensor
  shows unknown instead of a state.

### New

- **"DHW Heating" for gas boilers** (issue #191, thanks @TheMagnificent7 and @computer1up). On a system without a heat
  pump, the sensor is on while the boiler heats the cylinder (`hwc` in `Status01`) and off while it heats the house or
  is idle. The `overrun` state stays unknown: the upstream configuration calls it pump overrun, but an ecoTEC classic
  showed it during a hot water draw.
- **"Brine Frost Protection" on flexoTHERM HMU00 SW0308** (issue #265, thanks @cmarqu): the minimum brine outlet
  temperature, read from `B51A 05ff3429`. Checked against three readings taken while the setting was changed on the
  display.
- **Statistics for the power sensors** (issue #259, thanks @schurl85 and @numbernine-git): "Electrical Power
  Consumption", "Electric Power Consumption" and "Live Power Consumption" now have the state class `measurement`, so
  Home Assistant keeps long-term statistics from this version on.

### Not changed yet

- "Electrical Power Consumption" on aroTHERM SW0406 without a gateway still follows ebusd's 5-minute memory on one
  reporter's system (issue #260); the cause isn't in the older capture, a fresh one is requested.
- Writing the BASS3 time programs (issue #235) waits for ebusd's answer to a write with a status field.
- Electrical power on HMUX0 SW0407 without a gateway (issue #259) needs one test read.

## 1.16.2 - 2026-11-26

Live values that really follow the heat pump, frozen yield and COP readings fixed, the exact electrical power on more
flexoTHERM and aroTHERM units, readable compressor states, and no more ghost zone on systems that report the zone as
unused.

### Fixed

- **"Every poll" values changed only every 5 minutes** (issue #260, thanks @Roan-V; issue #255). When the integration
  asked ebusd for a value, ebusd answered from its own memory if the value was less than 5 minutes old. So electrical
  power, flow and return temperatures, compressor power and the heating circuit state followed the heat pump only every
  5 minutes, whatever the poll interval. These live values are now read fresh on every poll. Settings and counters
  still use ebusd's memory, so they don't add bus traffic.
- **Yield, COP and compressor readings that never changed** (issue #259, thanks @schurl85). On aroTHERM and flexoTHERM
  units the yields (today, month, total, heating, hot water, cooling), the COP values, "Compressor Block Time" and the
  total energy were read once and then never again; the myVAILLANT gateway doesn't ask for them either. They're now read
  every 5 minutes, and "Compressor Utilisation" on every poll.
- **Flame sensor switching between off and unknown** (issue #152, thanks @TheMagnificent7). ebusd only reads the boiler's
  flame state when someone asks, and nobody did. It's now read on every poll.
- **Ghost Zone 3** (issue #152). A zone whose heating circuit the controller reports as inactive could still get a
  climate, a flow climate and holiday dates when the controller answered a placeholder value. Such a zone is now only
  created when it reports a room temperature. You can now also delete the device of an unused zone in Home Assistant;
  before, that was "rejected by integration".
- **"Power Consumption (HMU)" was always unavailable on flexoTHERM HMU00 SW0522 and aroTHERM SW0517** (issue #259,
  thanks @numbernine-git). These firmwares don't answer that message. The entity is no longer created there; use the
  new "Electrical Power Consumption" below.

### New

- **Electrical Power Consumption in watts on HMU00 HW5103** with firmware SW0517, SW0522 and SW0901 (issue #259). It's the
  exact power the heat pump draws, updated on every poll; "Compressor Power" is a rounded value in kW. Checked on three
  units, including a live read on a flexoTHERM SW0522 (752 W next to 0.7 kW).
- **Readable compressor states** (issue #259): `heat_overrun` shows as "Overrun (Heating)", `deicing_active` as "Deicing
  active", and so on for every status code. If an automation compares "Compressor Status" or "Heat Pump Status Code" with a raw code such as
  `heat_overrun`, change it to the new text.
- **Fan speed on aroTHERM HMUX0 SW0406** (issue #205, thanks @Zapgla): "Fan 1 Speed" and, on units with two fans, "Fan 2
  Speed".
- The calendar "Heating Program" is now called **"Circulation Program"** (issue #235, thanks @jlrosende): it's the hot
  water circulation schedule. The heating schedule is "Zone Program". Its entity id stays the same; the event title
  changes with the name.

### Not changed

- Writing the BASS3 time programs (issue #235) needs one more check: how ebusd answers the new write message. The
  calendars stay read-only until then.
- The water-side heat output (`B509 5402005e0d`, issue #259) has only one reading so far.
- The values that switch between unknown and a value in issue #262 need more information.

## 1.16.1 - 2026-11-25

Fewer bus reads on systems with one heating circuit, live heat pump values that keep updating, a complete silent mode
calendar that you can now edit, and a cleanup that also removes empty zone devices.

### Fixed

- **Heat pump values that stopped updating** (issue #259, thanks @schurl85). On an aroTHERM or flexoTHERM without a
  myVAILLANT gateway, "Compressor Power", "Thermal Output", "Supply Temperature (weighted)", "Building Circuit Flow" and
  the energy integral showed one value and then never changed. ebusd only reads these when someone asks, and nobody did.
  The integration now reads power and thermal output on every poll, and the other three every 5 minutes.
- **Too many reads on the bus** (issue #260, thanks @Roan-V). With a sensoCOMFORT (CTLV3) the integration read about
  140 controller values on every poll, 54 of them for heating circuits 2 and 3 that the controller reports as inactive.
  Inactive circuits are no longer read (their circuit type still is, so a circuit you switch on later shows up), and
  settings that only change when someone edits them (heat curves, flow limits, holiday dates, hydraulic scheme, hot
  water charging) are read every 5 minutes instead of every poll. On the reporter's capture that is 68 reads per poll
  instead of 140.
- **Silent mode calendar showed only the first time slot** (issue #256, thanks @T3le). Slots that end at midnight
  (`24:00`) were dropped, and the second and third slot were never read again after the first time. The calendar now
  reads all slots every 15 minutes, and only shows the slots the controller counts for that day.
- **Empty Zone 2 and Zone 3 devices stayed after a cleanup** (owner report). The "Stale Vaillant eBUS entities" repair
  and the purge in the options only removed a device after removing one of its entities. A device that was already
  empty was never offered. Both now list and remove empty devices too. A device you renamed or labelled stays.
- **Flow Temperature Target looked editable** (issue #205, thanks @Zapgla). The flow setpoint the controller calculates
  from the heat curve showed as a slider for heating circuits 1 to 3, but ebusd can only read it. It's now a sensor.
  The old slider entity is listed in the stale-entities repair, where you can remove it.

### New

- **Edit the silent mode program** (sensoCOMFORT VRC 720 with CTLV3 SW0808, issue #256). @T3le tested the write on
  their controller: the new times showed on the display and read back correctly. You can now add, change and delete
  silent mode slots in the calendar, like the hot water program.
- **More compressor settings on flexoTHERM HMU00 SW0308** (issue #218, thanks @cmarqu): the heating hysteresis (D.267)
  and the maximum residual pump head (D.231). The cooling settings don't answer on that firmware and stay off.
- "Continuous Heating" shows `off` instead of `-26` (issue #205), which is how the controller writes "off".

### Not changed

- The BASS3 time programs (issue #235) stay read-only. ebusd's own write message for them is one the BASS3 doesn't
  answer, so writing needs a new message that hasn't been tested yet.
- The fan speed on HMUX0 SW0406 (issue #205) needs a capture that contains it.

## 1.16.0 - 2026-11-24

A feature release: new calendars, the compressor settings of your heat pump, and many more readings for aroTHERM units
with HMUX0 firmware.

**New at a glance**

- Calendars for the silent mode (sensoCOMFORT CTLV3) and for all time programs of the Saunier Duval MiPro Sense (BASS3).
- The compressor start and hysteresis settings of the heat pump, as sensors.
- For HMUX0 heat pumps: status code, current error, compressor and fan counters, and several new readings that you can
  switch on.
- The compressor modulation of HMUX0 units no longer shows double values.

### New: calendars

- **Silent Mode Program** (sensoCOMFORT VRC 720 with CTLV3 SW0808; issue #256, thanks @T3le). ebusd only reads the
  first time slot of the silent mode; the integration now reads every slot and shows the program as a calendar. It is
  read-only for now, because writing it has not been tested.
- **All time programs on the MiPro Sense (BASS3 SW0708)** (issue #235, thanks @jlrosende): zone 1 heating, cooling,
  hot water and circulation. The BASS3 only answers its time programs through a different message (`B555`) than the
  one in ebusd's configuration, so these calendars and `read_time_program` used to find nothing. They are read-only
  for now: the calendars offer no editing, and any write to these programs, also through `write_parameter`, is refused
  before anything reaches the bus.

### New: compressor settings of the heat pump

Five installer settings appear as diagnostic sensors (issue #218, thanks @cmarqu):

| Sensor | What it means |
|---|---|
| Compressor Start Heating (D.230) | Energy integral (°min) at which the compressor starts heating |
| Compressor Start Cooling (D.233) | Energy integral (°min) at which the compressor starts cooling |
| Compressor Hysteresis Heating (D.267) | Hysteresis in K for heating |
| Compressor Hysteresis Cooling (D.363) | Hysteresis in K for cooling |
| Maximum Residual Pump Head (D.231) | Highest pump pressure the unit allows, in mbar |

They were read live on a flexoTHERM (HMU00 SW0522) and match the display values in the community configuration
(-60 °min, 60 °min, 7.0 K, 5.0 K, 900 mbar). They also appear on HMUX0 SW0407 and SW0502; on HMU00 SW0308 only D.230
is read, because that is the one value we have from that firmware. The integration reads them every 5 minutes and
cannot change them.

### New: readings for HMUX0 heat pumps (aroTHERM plus and similar)

- **Heat Pump Status Code** (SW0302, SW0303, SW0406, SW0407, SW0502), for example `heat_compressor_active` or
  `deicing_active`. The myVAILLANT gateway asks the heat pump for it, and the integration now decodes the answer. The
  Energy Manager State uses it too, so a defrost shows up there. It needs a gateway on the bus and costs no bus traffic.
  Where ebusd loads its own heat pump configuration (for example a copied `08.hmu.csv`), that configuration already
  uses this message, so the integration leaves it alone.
- **Error** (SW0407, SW0502): `none` when the outdoor unit has no error, otherwise the F-code, for example `22` for
  F.22.
- **Compressor and fan counters** (SW0407, SW0502): compressor runtime and starts, and runtime and starts of both fans.
  In a community capture the compressor counters add up exactly to the heating and hot water counters (15 h, 28
  starts), so they mean what their names say.
- **Off by default, switch on if you want them** (SW0407, SW0502): defrost runtime and starts, cooling runtime and
  starts, evaporation temperature, condenser liquid outlet temperature, and heat output. Their values look right in the
  captures, but nobody has checked them against a display yet.
- **Off by default on SW0406** (issue #205, thanks @Zapgla): air inlet, compressor inlet and outlet, and EEV outlet
  temperature, on units whose ebusd has no hmux0 configuration of its own. Read every 5 minutes. These messages use
  the same number format on other SW0406 readings and on the flexoTHERM above, but nobody has read these four on
  SW0406 yet.

### Fixed

- **Compressor modulation showed double values** on HMUX0 (for example 106 % or 200 %). The heat pump counts in steps of
  0.5 %, so "Status Compressor Modulation" and "Status Compressor Power" now show 53 % and 100 % for those cases. The
  evidence comes from SW0405, SW0406, SW0407 and SW0502 units; SW0303 uses the same field and gets the same change.
- **Pump state "venting"** now shows as `venting` instead of the number 8.

### Where the new readings come from

Most of the HMUX0 readings come from the ebusd configuration that @R91g wrote for these heat pumps
([R91g/arotherm-genia-ebusd](https://github.com/R91g/arotherm-genia-ebusd), proposed upstream as
john30/ebusd-configuration#707), with display checks by @lars077 and timer tests by @jlrosende. The integration takes
a row only when it decodes a real frame in our community captures and someone besides the author confirms it. It never
installs that configuration into ebusd.

### Not changed

- The "immersion heater" counters from that configuration (`B509 540200e50b/e60b`) are left out: one owner reports that
  they don't match the heater's real runtime, and our captures show implausible values.
- Writes from that configuration (for example the silent operation level) are not added; a write needs its own test.

## 1.15.2 - 2026-11-24

aroTHERM units with HMUX0 firmware SW0502 now show their heat pump readings, and SW0406 units show the defrost state,
the Energy Manager State and their electrical power also when there is no myVAILLANT gateway on the bus.

### Fixed

- **No heat pump readings on HMUX0 SW0502** (issue #252, thanks @didekoning). ebusd has no configuration for this
  firmware, so only the nine energy counters showed up. The capture shows that SW0502 answers the same messages as
  SW0407, so it now gets the same readings: electrical power, compressor speed, status code, flow, return and outside
  temperature, compressor state and defrost. They're decoded from what the controller and the gateway already ask the
  heat pump; the integration sends nothing extra for them. The values in the capture match what the reporter saw
  (1268 W against 1232 W in the app, outside 8.95 °C against 8.9 °C).
- **Defrost and Energy Manager State missing on HMUX0 SW0406** (issue #254, thanks @Roan-V). The controller asks the
  heat pump for its status about every 10 seconds; the integration now decodes those answers. That gives "Defrost
  Active", the compressor state, flow and return temperature, and an Energy Manager State that's no longer
  unavailable. This costs no bus traffic.
- **Electrical power always unknown on HMUX0 SW0406 without a gateway** (issue #255, thanks @Roan-V). The integration
  only listened for the power value that the myVAILLANT gateway asks for, so without a gateway it never arrived. It
  now reads the value itself on every poll; where a gateway is present, its answers are still used as well.

### Not changed

- The "no longer provided" entries in the stale-entities repair that issue #152 still reports after 1.15.1 (the boiler
  "Flame" sensor, a short-lived "Solar Controller" and "Zone 3") are not fixed in this release. Finding the cause needs
  a discovery dump taken while they show up.
- The silent mode timer calendar (issue #256) is planned for a later release.

## 1.15.1 - 2026-11-20

The brine pressure of flexoTHERM units now updates by itself, and entities no longer jump between platforms (for
example a sensor and a number) when their register reads no data for a moment.

### Fixed

- **Brine pressure never updated** (issue #251, thanks @airthusiast). `SourcePressure` is a message that ebusd only
  reads when asked, so it stayed at "no data" unless you changed the ebusd CSV. The integration now reads it on every
  poll, like the source temperatures, and shows it as "Source Pressure" in bar. Air/water heat pumps list the same
  message but can't answer it; after the first failed read it isn't read again and the entity stays unavailable.
- **Entities that exist were listed as "no longer provided"** (issue #152, thanks @TheMagnificent7). When a register
  read "no data stored", the integration created its entity on a different platform: the Zone 2 controls became
  plain sensors whenever the zone's room temperature had no value, and the boiler "Flame" moved between a sensor and
  a binary sensor. Home Assistant kept both entries, and the stale-entities repair listed the one that was left
  behind. An entity now keeps the platform a real value gave it, and a Zone 2 control stays a control. Leftover
  entries from earlier versions still show up in the repair once; remove them there. A register whose first entry
  was created while it had no data can still move once, when its first real value arrives.

### Documentation

- **Changing the unit of an existing entity** (issue #250, thanks @fevo21). Setting `unit: kWh` with `divisor: 1000`
  on an entity that already exists seems to do nothing, because Home Assistant keeps the unit the entity first had
  and converts the value back. The setup guide now explains how to pick the new display unit.

## 1.15.0 - 2026-11-18

The VR 70 and VR 71 modules now show each sensor input as its own temperature, aroTHERM units with HMUX0 firmware
SW0406 get four more readings, the boiler fuel energy no longer stands still for days, and fields without data no
longer switch themselves on after a discovery.

### Added

- **One temperature sensor per VR 70 and VR 71 input** (issue #246, discussion #232). The modules report their sensor
  inputs as one text, such as `56.00;-;-;-;56.50;25.88;c8 7c 00`, and the integration showed that text as a single
  "Mixer Sensors 1-7" entity (VR 70: no entity at all). Each input is now its own temperature sensor, "Sensor S1
  Temperature" and so on: S1–S6 on the VR 70, S1–S12 on the VR 71. An input without a sensor (`-`) starts disabled
  and shows unknown. S12 and Sx on the VR 71 read 0.00 and 8.00 in every capture we have, also without a sensor, so
  they start disabled. The old combined "Mixer Sensors" entities are gone; the stale-entities repair offers to remove
  them.
- **Four more readings on HMUX0 SW0406** (issue #205, thanks @Zapgla and @Roan-V): building circuit flow (l/h),
  desired flow temperature, condenser outlet temperature and the energy integral (°min). ebusd has no configuration
  for them on this firmware, so the integration defines and reads them itself, but only on SW0406/HW0504 with a stock
  ebusd configuration. Two units answered all four with plausible values, both while running and while idle. If you
  load your own hmux0 CSV, nothing changes. The EEV position stays out for now: its unit can't be proven yet.

### Fixed

- **Boiler fuel energy stood still for days and then jumped** (discussion #242, thanks @xavan83). "Fuel Energy",
  "Fuel Energy (Heating)" and "Fuel Energy (DHW)" (`StatFuelSum*` on the boiler) are messages that ebusd only reads
  when asked, and the integration asked once. They are now read again on the energy interval, so the energy
  dashboard spreads the use over the day instead of one big step. Other devices that list the same names get no
  extra reads.
- **Fields without data were switched on again after discovery.** When a register with several fields had live data,
  the integration enabled all of its fields, including fields without data and fields that should start disabled.
  It now only switches on the fields that would start enabled. Fields you enabled yourself stay as they are.

## 1.14.3 - 2026-11-17

Two ebusd instances in one Home Assistant no longer mix up each other's cached values, and Home Assistant 2026.11 no
longer warns about the climate and water heater temperatures.

### Fixed

- **Two config entries overwrite each other's register cache** (issue #243, PR #244, thanks @zigul). Every entry wrote
  `vaillant_ebus/register_cache.json`, so with two ebusd instances one device showed the other's cached values after
  a restart. Each entry now has its own `register_cache_<entry_id>.json`. An entry without its own file still reads
  the old shared file once, so cached values survive the update. With two entries, that first start after the update
  can briefly show the old shared values until the first poll replaces them. The old file stays in place, so a
  downgrade keeps working; you can delete it by hand.
- **Deprecation warnings for climate and water heater temperatures** in Home Assistant 2026.11. The entities used the
  old temperature names, which stop working in Home Assistant 2027.11. They now use the new `native_*` names. Older
  Home Assistant versions down to 2026.3 still get the old names through a small compatibility layer.

## 1.14.2 - 2026-11-16

Entities on Saunier Duval F34 systems no longer drop out after a day or two, flexoTHERM SW0308 gets a working
compressor start counter, and recoVAIR units keep their air temperatures.

### Fixed

- **Entities go unknown and the stale-entities repair grows over time** (issue #152, thanks @TheMagnificent7). The
  F34 boiler and BASS controller sometimes answer a read with a single byte. ebusd then keeps `ERR: invalid position
  ... / 0101` for that register, and the integration treated it as a permanent layout error: it never read the
  register again and switched its entity off. Such an answer is now read again on the placeholder interval, so the
  value comes back by itself. A layout error with a real answer length still stays skipped. This also explains the
  ghost Zone 3: its circuit type was stuck on that error.
- **Compressor Starts jumps up and down on flexoTHERM HMU00 SW0308** (issue #233, thanks @szflo). On that firmware
  `RunStatsCompressorStarts` is not a start counter. It no longer gets an entity or a read there; the integration
  reads `StatCompressorStarts` on the energy interval instead. Other firmware keeps `RunStatsCompressorStarts`. On
  SW0308 the old Compressor Starts entity stops updating; the stale-entities repair offers to remove it.
- **DHW circulation pump status goes unknown** (issue #233). `HwcCircPumpStatus` of the controller is now read on
  every poll.

### Added

- **recoVAIR air temperatures and sensor status** (PR #241, thanks @elowi). `SupplyAirTemp`, `ExhaustAirTemp`,
  `OutsideAirTemp` and `ExitAirTemp` keep their temperature entity and get a diagnostic sensor-status entity. A
  temperature whose sensor does not report `ok` is unavailable instead of a wrong number.

## 1.14.1 - 2026-11-13

Fixes for frozen flexoTHERM values, a pump sensor that never turned on, a coarse heat curve step and a missing
multi-field value.

### Fixed

- **flexoTHERM source temperatures and counters freeze** (issue #233, thanks @szflo). `SourceTempInput` and
  `SourceTempOutput` are now read on every poll, and `RunStatsCompressorStarts`, `StatElectricEnergySum` and
  `StatEnvironmentEnergySum` on the energy interval. ebusd's HMU configuration defines them as plain reads that it
  never polls, so they kept their first value until a restart.
- **Pump Status (HC) never turns on** (issue #233). On CTLV2 the controller reports the running pump as `heat`,
  `cool` or `exthwc`; the binary sensor now treats these as on.
- **Heat curve accepts 0.01 steps** (issue #234, thanks @T3le). `Hc1HeatCurve`, `Hc2HeatCurve` and `Hc3HeatCurve`
  used a 0.05 step, while the controller stores finer values such as 0.28.
- **A multi-field register loses its main value** (issue #237, thanks @elowi). A field mapping that lists `value`
  together with other fields, such as `["value", "sensor"]`, again creates the entity for `value`. Mappings without
  `value` still drop the combined text, as in 1.13.5.

## 1.14.0 - 2026-11-08

Read and write whole time programs from automations and dashboards, and the heat pump's momentary power now updates
on HMU00 units whose ebusd configuration defines it.

### Added

- **Time program actions** (PR #229, thanks @citoki). `vaillant_ebus.read_time_program` returns all seven weekdays of
  a controller program (`Z1Timer`, `HwcTimer`, `CcTimer`, ...) with start, end and target temperature per slot.
  `vaillant_ebus.write_time_program` replaces the slots of one or more weekdays, reads each day back and fails with
  the days already written when the controller did not store them. A slot that ends at midnight (`24:00`) is now kept
  instead of being read as empty.

### Fixed

- **Power Consumption (HMU) stays unknown** (issue #227). On HMU00 units whose ebusd configuration defines
  `PowerConsumptionHmu` as a plain read (for example `08.hmu.HW5103.csv`), nothing ever requested it, so the entity
  never got a value. The integration now reads it on the energy interval. The entity is still off by default.
- **Integer text sensors show `8` instead of `8.0`** (issue #205). A sensor without a unit, such as Hydraulic Scheme,
  now shows the integer ebusd reports. Measurements are unchanged. A template that compares such a sensor with
  `"8.0"` must now compare with `"8"`.

### Changed

- **One table for re-reads.** The registers the integration re-reads itself, because ebusd never polls plain reads,
  now live in one table (`backend/reread_plan.py`) instead of six separate passes. The planned reads are identical for
  every community capture.
- **Time program writes check the day themselves.** The hidden-slot check now runs inside the shared write step, so
  the calendar, the new actions and any later write path refuse a day with slots they can't read.

### Documentation

- How to export a discovery dump in current Home Assistant versions (PR #219, thanks @cmarqu).
- Room humidity is no longer listed as unique to this integration, since upstream ebusd defines it too (PR #228,
  thanks @citoki).

## 1.13.10 - 2026-11-05

After an ebusd restart, the zone settings stay switched on while ebusd is still reading them.

### Fixed

- **No more switched-off zone settings after an ebusd restart** (issue #221). 1.13.9 already kept the registers while
  ebusd scanned the bus, but a second step still switched off every entity without a value at that moment. On the
  owner's system that was 29 Zone 1 entities, such as the night temperature, the heat curve and the quick veto; most
  came back on only about 20 minutes later. That step now waits for the same settled scan, so the entities stay on
  and show their values as soon as ebusd has read them.

## 1.13.9 - 2026-11-05

The 1.13.8 fix for lost registers after an ebusd restart now also works when ebusd reports its scan as finished while
some devices still have to answer.

### Fixed

- **Registers no longer go missing while ebusd still waits for a device** (issue #221). After a pass over the bus,
  ebusd reports `scan: finished, some messages pending` when a device (for example the controller after a lost
  arbitration) hasn't answered yet. 1.13.8 only looked at `finished` and removed that device's registers, which left
  the climate entities unavailable. The integration now waits until ebusd reports a finished scan with nothing
  pending, and it no longer removes anything when ebusd reports no scan state at all.

## 1.13.8 - 2026-11-05

After ebusd restarts, the zones and the controller settings no longer disappear until you reload the integration, and
a register that failed one read is read again instead of staying unknown.

### Fixed

- **No more lost registers while ebusd is still scanning** (issue #221). When ebusd restarted (an add-on update, the
  watchdog, an adapter that reconnected), the integration often ran its discovery before ebusd had finished its first
  bus scan. Registers ebusd had not read yet were treated as gone: on the owner's system 161 controller registers were
  removed and the climate entities became unavailable until a manual reload. The integration now asks ebusd first.
  While ebusd reports `scan: running`, or when that state can't be read, nothing is removed or switched off; values
  that are not there yet still show as unavailable, and the next discovery adds them back. Once the scan is finished,
  the next discovery (about five minutes later) does the cleanup it skipped, so old leftovers don't wait for a restart.
- **A failed read no longer stops a register for good** (issue #223). When an active read failed once (for example
  `ERR: read timeout` on a busy bus), ebusd kept that error as the register's value, and the integration skipped the
  register from then on. `Z1ActualRoomTempDesired` stayed unknown until a manual `read_parameter`. A register whose
  last read failed on the bus (read timeout, arbitration lost, SYN received, wrong symbol, no signal) is now read
  again every 15 minutes, so it recovers by itself. Errors that mean the message doesn't fit the device, such as
  `invalid position`, are still not read.

## 1.13.7 - 2026-11-05

Vaillant eBUS is now in the default HACS catalog. Sensors that read 0 at startup no longer turn into on/off sensors,
and flexoTHERM units stop showing a near-zero "Return Temperature" and "Air Inlet Temperature".

### Changed

- **Install from the default HACS catalog.** Search for Vaillant eBUS in HACS; adding a custom repository is no longer
  needed. The README keeps the custom repository steps as a fallback.

### Fixed

- **Number sensors keep their type when they read 0** (issue #216). A read-only register without a unit that read `0`
  or `1` at startup became a binary sensor, and a reload while it read something else turned it back into a sensor.
  `FanSpeed` with the burner off and `RemainingBoilerblocktime` were reported; `HydraulicScheme`, the
  `Deactivations*` counters, `RunDataStatuscode` and `RunDataEEVPositionAbs` had the same problem. They are now always
  sensors. Only values that ebusd reports as words (`on`/`off`, `yes`/`no`) still make a binary sensor. The old binary
  sensor stops updating, and the stale-entities repair offers to remove it. Automations
  and dashboards that use the old `binary_sensor.*` entity need the new `sensor.*` entity instead. A YAML override with `entity_type` still
  wins.
- **No more 9.8e-42 °C on flexoTHERM** (issue #217). HMU00 SW0308, VWF 117/4 and flexoTHERM 133 units answer the
  `RunDataReturnTemp` and `RunDataAirInletTemp` reads with a shorter layout, and ebusd decoded that as a tiny number.
  Those values are now unavailable. Readings between -50 and 100 °C, 0.0 included, stay as they are.

## 1.13.6 - 2026-11-03

aroTHERM heat pumps that report themselves as HMUX0 with firmware 0407 now show the heating circuit flow rate.

### Added

- **Heating circuit flow on HMUX0 firmware 0407.** ebusd has no configuration for these units, so "Building Circuit
  Flow" never appeared. The integration now defines the message itself (`B51A 05ff323c`) and reads it on every poll.
  The value is in l/h and reads 0 while the pump is idle. A user with this firmware confirmed the message on their
  unit (discussion #213). Like the other definitions, it needs `--enabledefine` in the ebusd add-on options.

## 1.13.5 - 2026-11-02

The heat pump no longer shows each unknown status bit twice under the bare name "Status07", and registers made of
several values no longer get an extra entity with their combined text.

### Changed

- **No entity for combined multi-value text.** Registers that ebusd reports as several values in one line (such as
  `Status01`, `Status00`, `Status07` "Display Status", `DateTime`, `CompressorHc`) were also shown as one text entity,
  for example `valid;07:45:36;29.10.2026;8.184`. That entity only repeated the separate fields and changed on almost
  every poll. It is no longer created; the separate fields stay. The stale-entities repair offers to remove the old
  ones. A YAML override with `enabled: true` for the register brings it back. If you switched on such a text entity
  yourself (for example the compressor counters as text), it is listed there too; its separate fields replace it.

### Fixed

- **No more duplicate "Status07" entities.** The heat pump's `Status07` message has 15 bits without a known meaning
  (`display_b1/b3/b4/b7`, `heatermain_b0/b2/b6` and the eight `heaterbackup_*` bits). They had no metadata, so a bit
  without a value became a sensor and the same bit with a value became a binary sensor. Each bit then appeared twice,
  named only "Status07". They are now binary sensors with their own name (for example "Display Status Display Bit
  1"), off by default for new installations. The leftover sensor copies stop updating, and the stale-entities repair
  offers to remove them. The integration no longer switches those old copies back on.

## 1.13.4 - 2026-11-02

The climate action follows the heat pump again on controllers that report the circuit state as plain reads. The Energy
Manager State shows heating on HMU00 units that never reported it, and the heat pump's date and time message is split
into readable parts.

### Fixed

- **The climate action no longer sticks to its first value (issue #207).** ebusd's configuration defines
  `Hc<N>Status` and `Hc<N>PumpStatus` as plain reads, which ebusd never refreshes on its own. The integration read
  them once and then kept the first value, so a zone could show "heating" long after the pump stopped. It now reads
  them on every poll, from the controller that was discovered on the bus. Circuits that the controller reports as
  inactive are not read. A plain read can still be answered from ebusd's cache, so the action can lag by up to
  ebusd's cache age.
- **Energy Manager State shows Heating on HMU00 units (issue #102).** Some units (HMU00 firmware 0308) keep
  `RunDataStatuscode` at `0` while heating, so the sensor stayed on Standby. It now reports Heating when `SetMode`
  requests heat (heating enabled, flow target above 0 °C) and the building pump runs (`Status01.pumpstate = on`).
  This shows a heating request; it does not prove that the compressor runs.
- **The heat pump's Date/Time is split into parts (issue #205).** `hmu.DateTime` showed the raw text
  `valid;07:45:36;29.10.2026;8.184`. It now also gives separate sensors for the state, time and date, and a
  disabled-by-default outside temperature sensor.
- **Heat Curve Adaption is numeric (issue #205).** `Hc<N>HeatCurveAdaption` now has a graph and statistics instead of
  showing as text.

## 1.13.3 - 2026-10-29

The hot water calendar can hold more than one slot per day on CTLV2 controllers that only read the first slot. On a
stuck eBUS adapter, ebusd no longer polls three registers on its own, and old values no longer stay on screen.

### Fixed

- **More than one hot water slot per day on CTLV2 SW0514 (issue #208).** On a CTLV2 with firmware 0514/1104 and the
  `HwcTimer_Timeslots` layout, ebusd's configuration decodes only the first slot of a day. The integration now
  defines the reads for slots 1 and 2 itself (`B555 a5 00 02 <day> <slot>`, taken from the reporter's capture) and
  refreshes them every five minutes. The calendar can then read, write and check up to three slots on those days.
  Configurations that already read three slots are unchanged.
- **ebusd no longer polls three registers on its own (issue #193).** `z1RoomHumidity`, `ManualCoolingStartDate` and
  `ManualCoolingEndDate` were defined so that ebusd polled them itself. On a stuck adapter that caused about 76,000
  bus errors a day, and the integration's bus pause could not stop it. The integration now reads them every five
  minutes, and the pause applies to them.
- **Old values turn unavailable after ten minutes without ebusd (issue #193).** When ebusd stays unusable (no
  connection, or a scan that finds no devices, as after an ebusd restart on a stuck adapter), entities become
  unavailable after ten minutes instead of showing the last values as current. The Online sensor stays available
  and shows off. The values return with the first successful discovery.
- **The refresh after a setpoint change runs again (issue #207).** A few seconds after a setpoint or quick veto write,
  the zone reads the controller again to confirm the change. That timer ran outside Home Assistant's event loop and
  failed with `RuntimeError: ... calls hass.async_create_task from a thread other than the event loop`, so the
  confirmation never came. It now runs on the event loop.
- **A bus probe no longer runs on forever.** After a pause, a probe that only gets answers such as `no data stored`
  ends after three of them. The next pause still doubles, because nothing proved that the adapter works again.
- **Weekly repeat rules with `INTERVAL=1`.** The hot water calendar accepted `FREQ=WEEKLY` but refused the same rule
  when a calendar app wrote `INTERVAL=1` out.

## 1.13.2 - 2026-10-29

The hot water program can now be edited from the calendar. This release also fixes a false error on timer writes,
shows zone heating on CTLV2 controllers and makes the bus pause of issue #193 hold.

### Added

- **Edit the hot water program from the calendar (issue #208).** The Domestic Hot Water Program calendar accepts
  new, changed and deleted time slots. The controller only stores weekly slots, so every slot repeats each week; a
  new event with a weekly rule and several days (`BYDAY=MO,WE`) gets a slot on each of those days. A day holds at
  most three slots that must not overlap or cross midnight. After each change the integration reads the day back
  from the controller and shows an error if the controller did not store it. On a configuration that can only read
  the first slot of a day, a day keeps at most that one slot, and a day that already has more is not changed,
  because the hidden slots would be lost. If a slot
  cannot be read even after one retry, nothing is changed. The other programs stay read-only.

### Fixed

- **Timer writes no longer report a false error (issue #208).** `vaillant_ebus.write_parameter` raised an error for
  every `HwcTimer_<Day>` write since 1.13.0, although the controller stored it. ebusd answers such writes with
  `empty`, which is now accepted, and the service no longer requires a read-back for registers that have no
  readable twin. It still raises when ebusd refuses the write.
- **A CTLV2 zone shows Heating while its circuit runs (issue #207).** The zone stayed idle because `Hc1Status = on`
  and `Hc1PumpStatus = heat` were not understood as text. Now `on`, `heat` and `cool` count as active, and `off`
  and `exthwc` as idle, also when the heat pump's status code is unusable.
- **The bus pause holds on a stuck adapter (issue #193).** After a pause, ebusd could answer the first read from its
  cache. That reopened the reads and reset the pause to 60 seconds, so every pause ended in a full pass of failing
  reads. The first reads after a pause now go to the bus (`read -f`), and a read that loses the connection pauses
  again before the reconnect.
- **Status message fields of HMU00 HW5103 (1.13.1 follow-up).** The compressor power from `Status07` is a percentage
  and no longer carries the power class, which Home Assistant rejects with `%`. The combined `Display Status` text is
  off by default, because it repeats the separate sensors; an existing entity keeps its setting.

## 1.13.1 - 2026-10-28

A fix for the status message of HMU00 heat pumps with hardware 5103, found with the new define report of 1.13.0.

### Fixed

- **`Status07` is now defined on HMU00 heat pumps with hardware 5103.** One comma too many after the system pressure
  field shifted every later field of the definition by one column, so ebusd refused it with
  `ERR: invalid argument`. The status bits (heater, backup heater, warm water, pressure loss) and the system pressure
  from this message were therefore never read. A new test checks the field layout of every definition the
  integration sends, on every community capture.

## 1.13.0 - 2026-10-28

Manual mode on more VRC 720 setups, units for registers that showed as bare text, gas counters in kWh, and a repair
that no longer deletes a working zone.

### Added

- **Manual mode on controllers with the off/auto/manual layout (issue #207).** Some sensoCOMFORT VRC 720 setups
  (`ctlv2`) report `manual` instead of `day` and have `Z1ManualTemp` instead of `Z1DayTemp`. The climate entity showed
  `unknown` there, Heat failed with `ERR: invalid numeric argument`, and the target temperature stayed empty. A zone
  that has `ManualTemp` but no `DayTemp` now reads `manual` as Heat, writes `manual` for Heat and sends the target
  temperature to `ManualTemp`. Setups that have `DayTemp` keep writing `day`, as before.
- **The discovery dump records the runtime definitions.** A new `runtime_definitions` section lists the definitions
  ebusd accepted and its answer to every definition the integration sent. The log line
  `Runtime register definitions complete` now names each definition ebusd refused, with the reason. Until now a
  dump could not show why a defined register (for example the HMUX0 flow temperature) was missing.

### Changed

- **Gas counters are kWh energy sensors (discussion 31).** Upstream ebusd declares the `PrFuelSum*` counters as
  `energy4`, which is kWh, and the counters in the captured dump add up (heating 20434 + hot water 11 = 20446 in
  total). They now have the unit kWh and the energy class, so they can go on the Energy dashboard. "Last Month" gets
  no state class because it is replaced once a month and can go down. They are still switched off by default, and
  "(raw counter)" is gone from the names. Home Assistant may ask once what to do with the old statistics, because
  the unit changed.
- **Units for registers that showed as bare text (issue #205).** The units come from ebusd's own definitions:
  `°C` for the condenser outlet temperature, the desired flow temperatures of the heat pump and of HC1 to HC3, the
  heating flow minimum and maximum, the bivalence point and the emergency flow temperature; `°min` for the energy
  integral and kWh for the immersion heater energy usage. These sensors now get a graph and statistics. The EEV
  position keeps no unit: ebusd calls it `deg`, not `%`.
- **`vaillant_ebus.write_parameter` reports a failed write (issue #208).** It used to log `success=False` only. It
  now raises an error, so a script or automation can see that the write did not go through.

### Fixed

- **A zone no longer disappears after one failed read (issues #191 and #192).** The climate and flow range entities
  of a zone exist only while the zone shows a live room temperature. When `Z2RoomTemp` answered
  `ERR: invalid position` for one discovery, Zone 2 lost its climate entity until the next reload. A read error now
  keeps the zone; only `no data stored`, or the controller reporting the circuit as `inactive`, removes it. The other
  side of this choice: an unused zone whose room temperature always answers with an error, on a controller that does
  not report its circuit type, now gets a climate entity. No capture we have shows such a zone.
- **The stale entities repair no longer deletes a working zone (issue #152).** After such a failed read, the repair
  listed the zone's climate and flow range rows as left over and removed them, including Zone 1. It now offers these
  rows only for a zone whose heating circuit the controller reports as `inactive`, like an unused HC3.

## 1.12.5 - 2026-10-26

A tidy-up of the entity list, plus the gas counters of discussion 31. Several sensors that repeated each other or
carried a raw register name are cleaned up; nothing is deleted without a confirmation.

### Added

- **Gas consumption counters (`PrFuelSum*`, discussion 31).** An old rule hid every register whose name starts with
  `PrFuelSum`, so a gas boiler with a VRC 720 never got these sensors, even though ebusd showed values such as 20446
  in total and 14 this month. They are now available as raw counters on the controller circuits (`ctlv2` family) and
  on `b7v`. They are switched off by default, listed as diagnostics and have no unit: no capture shows whether the
  numbers are kWh, so they cannot go on the Energy dashboard yet. Compare one with your meter and tell us.
  On some heat pump controllers the same registers exist with the value 0; they show up there as switched-off
  counters as well.

### Changed

- **Readable names for registers that only had a raw name.** `Energy Integral`, `Flow Pressure`,
  `Compressor Block Time`, `Solar Yield Total`, `Pump Additional Time` and the DHW bank holiday dates no longer
  appear as `EnergyIntegral` and the like. No unit is added, because no capture proves one. Like other metadata-only
  registers they appear once ebusd returns a value, so a switched-off entry without data is no longer created.
- **The two flow temperatures of a heat pump have different names.** The one from the status message is now
  `Flow Temperature (Status message)`, as on the boilers, so it no longer shows up next to a second
  `Flow Temperature` with a `_2` suffix. Existing entity IDs do not change.
- **The circuit types of all heating circuits sit together.** `Circuit Type (HC1)` was listed under Zone 1, while the
  types of the unused HC2 and HC3 ended up on the controller device. All of them are now on the controller device,
  because the circuit type belongs to the controller, not to one zone. The other HC1 entities stay under Zone 1.
  Entity IDs do not change; the HC1 sensor moves to the other device after the update.

### Fixed

- **Holiday and manual cooling dates are no longer listed twice.** Every date of the heating controller existed as a
  text sensor and as a date control. The date control stays. A zone holiday keeps its sensor when no date control can
  exist for it (for example when two circuits claim the same zone), and so does a single manual cooling date. If you
  want the sensor back, set `enabled: true` for it in `entities.yaml`.
- **Command registers are no longer sensors and are no longer read.** `Clearerrorhistory` and the `EnableTest*` flags
  of the hydraulic station only stand for a button press or a test switch. The integration also stops asking ebusd
  to read `Clearerrorhistory` as a fallback.
- **A customised entity is not switched off by the first discovery.** When a register reports `no data stored` at the
  first discovery after a restart, the integration switches its entity off until data returns. That no longer happens
  to an entity you renamed, labelled or placed in an area.

### After the update

Old sensors that nothing provides any more (the duplicate dates, the command registers and some switched-off entries
without data) show up under **Repairs** as stale entities. Nothing changes until you confirm; entities you renamed or
customised are kept.

### Not changed on purpose

- Entity IDs. Several devices still carry two prefixes (for example `vaillant_ctlv2_heating_control_` and
  `vaillant_sensocomfort_control_`). Changing IDs breaks dashboards and automations, so it needs a separate,
  opt-in step.
- The Zone 2 state "Heating" follows the controller (`Hc2Status` and the circuit pump), as in mypyllant. It is not
  derived from the room temperature.

## 1.12.4 - 2026-10-20

A fix for the stuck adapter of issue #193. Version 1.12.0 added a pause for the active reads; this release makes that
pause start sooner and stay in place.

### Fixed

- **A stuck adapter now gets a handful of reads before the pause starts, not dozens (issue #193).** The pause waits
  for failed reads on two different circuits. The integration read its registers one circuit after another, so on
  a bus with a heat pump, a controller and a hydraulic station about 77 reads went to the heat pump before the
  controller was asked even once. The reads now take the circuits in turn. Nothing is added or left out, so a
  healthy bus gets the same reads as before.
- **A reconnect no longer cancels a running pause.** In the code, a read that ebusd answers too slowly drops the
  connection and reconnects, and that reconnect also reset the pause: it started again at 60 seconds and the whole
  read set went out again. The adapter hangs on ebusd, not on the integration, so a new connection tells us nothing
  about it. The pause now runs to its end. Only the active register reads stay paused; the runtime definitions are
  still sent after a reconnect. If you reset the adapter or restart ebusd while the pause runs, the integration can
  take up to ten minutes to read again; **Rediscover eBUS** ends the pause at once.

### Not solved yet

- On the reporter's hardware the adapter can still get stuck right after the first start, when the runtime
  definitions and the first request to the heat pump follow each other. Whether spacing them out helps needs a test
  on that hardware.
- ebusd polls the three `r5` definitions for the controller by itself, also while the integration pauses. The pause
  cannot stop that.

## 1.12.3 - 2026-10-20

A maintenance release without new features. It moves the last blocking file operations off the Home Assistant event
loop, which the HACS review asked for.

### Fixed

- **The register cache and the discovery dump no longer touch the disk on the event loop.** Creating the cache folder,
  replacing the cache file, publishing a discovery dump and deleting leftover staging files now all run in the
  executor. On slow storage such as an SD card, saving the cache or exporting a dump can no longer stall the rest of
  Home Assistant. The check that stops a late write after the integration is unloaded still runs right before the
  file is replaced, so an unload that starts while the write is queued still keeps the old file.

## 1.12.2 - 2026-10-19

A small fix for BASS3 controllers (for example the GeniaSet): the cooling mode can be changed from Home Assistant.

### Fixed

- **The cooling mode is a select on BASS3 controllers (issue #197).** The ebusd configuration that BASS3 controllers
  load calls this register `Z1OpModeCooling`, while the integration only knew it as `Z1CoolingOpMode`. The names never
  matched, so the cooling mode showed up as a plain read-only sensor. It is now a select with the values that
  configuration accepts: `off`, `auto`, `day` and `night`. Other controllers that load the same older configuration
  get it too. A second or third zone gets the same select, but only when that zone reports a real room temperature,
  the same rule that already applies to its other settings.
  The select for `Z1CoolingOpMode` on other controllers is unchanged and keeps `off`, `auto` and `manual`; the two
  names appear to address the same value on the bus, but each configuration only accepts its own words. The reporter
  confirmed a write of `day`; `auto` and `night` follow the configuration and were not tried on a real system.
  If you worked around this with an `entities.yaml` override, you can remove it after the update.

### Not changed on purpose

- The cooling temperature that a VRC720f remote shows is still missing on that BASS3. The register the integration
  calls "Zone Cooling Temperature" is a different one, and the configuration that BASS3 loads does not define the
  register that probably holds the remote's value. It needs a test on the real hardware first (issue #197).

## 1.12.1 - 2026-10-19

A small release that adds a hot water heating state for heat pumps and fixes two things that made evidence and units
wrong.

### New

- **"DHW Heating" binary sensor for heat pumps (issue #191).** It is on while the heat pump is in hot water mode:
  the compressor or the immersion heater charges the cylinder, including the pump pre- and overrun. It reuses the logic
  of the operating-state sensor, so units that keep the status code at 0 during hot water demand (HMU00 with CTLV3)
  report it through the valve position and the status bits. It is off in every other state, including a blocked or
  switched-off hot water heater, and `unknown` without data or with an undecoded numeric status. It appears on the hot water device only where the heat
  pump status is discovered, so a gas boiler such as a BASS3 gets no sensor; its charging state needs a register
  that nobody has captured yet. Only the compressor state has been compared with the sensor on a real system so far.
  The water heater entity carries the same state as a `heating` attribute (true or false), because Home Assistant
  gives a water heater no heating state of its own; it is left out where the sensor does not exist. The more-info
  dialog of a water heater shows no extra attributes, so read the attribute under Developer tools, in a template, or
  on a tile card (`state_content: [state, current_temperature, heating]`); the binary sensor works in any card.

### Fixed

- **The discovery dump hid more than it should.** The redaction matched short fragments inside register names, so
  `RunDataStatuscode` (the compressor mode), `Z<N>RoomZoneMapping` and `SourceTempInput` showed as `<redacted>` in
  every dump. Serial numbers, key codes, installer data, passwords and tokens are still hidden; short fragments such
  as `code` and `pin` now count only as whole words (`PinCode`).
- **Readable names for zone and clock registers.** `Z1Name1`, `Z1RoomZoneMapping`, `Z1ValveStatus`, the bank holiday
  periods and the controller `Time` showed their raw register names in the main entity list. They now have plain names
  ("Zone Name", "Room Zone Mapping", "Valve Status", "Controller Time") and sit in the diagnostic category, for every
  zone. The controller only sends its clock now and then, and ebusd shows the last value it saw, so "Controller Time"
  can be up to about half an hour behind; that is how the bus works, not a wrong clock. The controller `YieldTotal`
  gets a name and no unit, because the unit is not proven for that circuit.
- **Cleanup respects more of your own settings.** Besides name, icon, area, labels, aliases and hiding, a category,
  a device class or unit override, a display precision and an Assist exposure you set on an entity now count as your
  own choice, so the repair and the purge keep that entity.
- **The dump also hides phone numbers and contact names** (`PhoneNumber`, `ContactName`), which were never hidden.
- **EEV Position no longer claims `%`.** The register is a plain number in an unspecified scale upstream (values such
  as 195 and 250 are normal), so the unit is left out until the evidence gives one.
- **Developer tool:** `tools/fetch_attachments.py` no longer crashes on Windows when an issue contains emoji or
  umlauts.

### Not changed on purpose

- A zone climate keeps showing "heating" while the heat pump charges hot water. The heat pump interrupts the zone and
  returns to it afterwards, and the controller keeps the heating program active, so the state is correct (issue #192).

## 1.12.0 - 2026-10-19

This is a cleanup release. Home Assistant never forgets an entity on its own: after a zone, a register or a firmware
changes, the old entities stay behind as "unavailable", and older versions of this integration also created sensors for
hardware you do not have. 1.12.0 stops creating that clutter and gives you a safe way to clear what is already there.

### Fewer wrong zones, devices and sensors

- **Unused heating circuits get no entities.** When the controller itself reports a circuit as `inactive` (circuits 2
  and 3 on many systems), the integration no longer creates zone sensors, settings or controls for it. The controller
  answers fixed default values for zones that do not exist, such as a day temperature of 21.0 or holiday dates in
  2015, and those looked like real data. On one test system that was two extra zone devices with about 80 entities.
  The `Circuit Type` sensor of such a circuit now sits on the controller device, so you can still see why the zone is
  missing. Zone 1 is never hidden, a circuit whose type cannot be read is never hidden, and a zone that reports a room
  temperature is kept. To bring a hidden register back, set `enabled: true` for it in `entities.yaml`.
- **No phantom solar controller.** The controller also answers at the solar address. If none of those registers has a
  value and the firmware numbers equal those of the heating controller, the integration now treats it as an echo and
  creates nothing. A real solar module has its own numbers and answers its registers, so it keeps working.

### Clearing out what is already there

- **A new repair: "Stale Vaillant eBUS entities".** About fifteen minutes after start the integration compares Home
  Assistant's registry with what it finds on the bus. If something is left over, the repair shows the count and the
  first names. Nothing changes until you select **Submit**. It covers two kinds of leftovers:
  - Entities that nothing provides any more, for example from a zone or a register the controller no longer reports,
    or from an older release. Submit removes them, and any Vaillant eBUS device that is left without entities.
  - Enabled entities that have no data and that a new installation would not switch on, such as storage temperatures
    or solar yield on a system without them, and service or test registers. Older releases created these as enabled,
    and Home Assistant does not change an enabled entity by itself. Submit switches them off but does not delete them;
    each one switches on again when its register returns a value. Home Assistant then reloads the integration once,
    about 30 seconds after the last entity came back.
- **Your own choices are kept.** Entities you renamed, hid, labelled or put in an area are never removed or switched
  off, and neither are devices you renamed or labelled. Nothing is checked while ebusd is not connected or before the
  first discovery after a start has finished.
- **Sensors that fill slowly are left alone.** Sensors that only fill when the myVAILLANT gateway sends a frame, such
  as the compressor and heater counters, are never offered, because they stay empty for a long time. One limit
  remains: a sensor you switched on yourself that is not one of those, and that has no data, is still listed. The
  preview shows its name before you submit. To keep it, do not submit, or give it a name or an area first.
- **"Purge stale entities" in the options is safer.** It used to delete every entity whose state was `unknown`, which
  also removed live entities, for example a holiday date while no holiday is set. It now uses the same check and the
  same preview as the repair, and removes only entities that nothing provides any more.

**After you update:** restart Home Assistant. Entities of zones that are now hidden show as "unavailable" until you
confirm the repair; they are not switched off first. Open **Settings → Repairs**, read the list, and select Submit.
The same list is under **Settings → Devices & services → Vaillant eBUS → Configure → Purge Stale Entities**.

### Also new

- **Heat pump firmware SW0406:** the electrical power shows up as soon as the myVAILLANT gateway asks for it
  (issue #188). The integration only listens to that answer and sends nothing, so the value stays unavailable until
  the gateway has asked once.
- **A stuck eBUS adapter no longer gets hammered.** After four bus errors in a row (`arbitration lost` or
  `read timeout`) on at least two different circuits, the integration pauses its active reads for a minute. The next
  read is a test, and the pause doubles up to ten minutes while it keeps failing. One device that stops answering
  never pauses the others, and a reconnect or a rediscovery starts clean (issue #193). This was built from the report
  and has not been tried on a stuck adapter yet.

### Fixed

- **SW0406 flow and return temperature** were wrong or missing when ebusd has no configuration for the heat pump,
  because this firmware answers with a different number format than SW0303 (issue #188). SW0303 is not changed. If you
  ran 1.11.2 on SW0406, restart Home Assistant after the update; if the old values stay, restart ebusd once, because
  ebusd may keep the earlier definition until then.
- **Mixer movement** of the heating circuits now has the unit `%` and is recorded as a measurement, so Home Assistant
  draws a line instead of coloured bars (issue #190). The value is a signed percentage; -100 means the mixer is
  closed.

- **Cooling Electricity Today** now has a state class, like the heating and DHW counters, so you can pick it in
  the Energy dashboard (issue #194). Home Assistant starts its statistics for this sensor from the update on.

### Requirements

- The minimum Home Assistant version is now 2026.3 (the files said 2025.1 before). The integration is written for
  Python 3.14, and 2026.3 is the first Home Assistant release that runs on it. If you already run 2026.3 or newer,
  nothing changes for you.

### Under the hood

- The code is split into smaller modules (runtime definitions, fallback read planning, graph merging, a table of
  firmware gates, and the register map in themed files) with more tests around them. No change in behaviour is
  intended. Release checks now also require hassfest and HACS validation to be green before a tag publishes.

### Not changed

- The electricity totals that grow in steps of 1000 Wh (issue #194) come from the heat pump. Some units report whole
  kilowatt hours only, others report finer values; the integration passes on what ebusd gives. The "Electricity
  Today" sensors usually count finer; see the troubleshooting guide for how to use them.
- The heating state of the zone and the hot water (issues #191 and #192) is not changed in this release.
- The pause between the definitions the integration sends at startup (issue #193) is not changed yet; it needs a test
  with the reporter's setup.

## 1.11.2 - 2026-10-12

### Fixed

- Writing the HC1/HC2/HC3 auto-off mode failed with `ERR: invalid numeric argument`. The select offered `eco` and
  `comfort`, but ebusd only knows `0=eco;1=night`, and every capture so far shows `eco` or `night`. The select now
  offers `eco` and `night` (issue #187, thanks to the reporter for the log and the working override).
- The settings of the second and third zone were read-only sensors with raw names (issue #186). Zone 2 and 3 now get
  the same controls as zone 1 when ebusd reports them: operation mode, night temperature, quick veto temperature and
  duration, holiday temperature, and the holiday and quick veto dates. A zone only gets these controls while it
  reports a room temperature, so a placeholder zone (for example an unused zone 3) keeps its read-only values and
  gets no controls. The old read-only sensors of an existing installation become unavailable once the controls
  appear; remove them with "Purge stale entities" in the integration options.
- Heat pump with firmware SW0406 on a default ebusd configuration (issues #185 and #188). When ebusd has no
  `08.hmux0.csv` that lists registers for this unit, only the nine energy counters were visible. The integration now
  defines the registers that the captures show this unit answers: yield and COP (day, month, total, heating and hot
  water), the precise flow and return temperature, compressor speed, building pump speed and the compressor runtime
  and starts for heating and hot water. The compressor counters are off by default. If ebusd already lists other
  heat pump registers of its own (a full `08.hmux0.csv`), nothing is defined, so nothing is duplicated.

### Changed

- The Away Mode switch now covers every zone that reports a room temperature, not only the first zone (issue #186).
  Turning it on writes the holiday period of each of those zones and of the hot water; turning it off resets all of
  them. It reads `on` only when every such zone is on holiday, so a zone that you set to holiday in the myVAILLANT app
  alone does not make the whole system look away. Holiday dates that cannot be read keep the switch `unknown`
  (a zone with an explicit "not set" date still makes it `off`). A system with one zone behaves as before.
- HMUX0 firmware SW0407 (issue #175): the integration now decodes the controller status telegrams `B511/01`
  (flow, return, outside, hot water and storage temperature, pump state) and `B511/00` (flow temperature, compressor
  and heating state, defrost) from the bus traffic. This adds no bus traffic. In the capture, five values match the
  display of the unit (flow 29.6, return 28.3, outside 13.4, storage 46.5, setpoint 29.0).
- The hydraulic station VWZIO SW0500 gets "Station Storage Temperature (assumed)" and "Flow Temperature After Backup
  Heater (assumed)" from the telegram `B512/030f0001`. They are off by default, because the capture shows one state
  only (46.56 and 30.0 against 46.5 and 30.0 on the display).
- Documentation: override keys must use the circuit name ebusd reports (`ctlv3` or `ctlv2`), a changed `options`
  list needs a Home Assistant restart, the yield sensors are environmental yield, and the myVAILLANT app can
  overwrite settings that you wrote through this integration.

### Not changed

- E7000 and E7Z00 controllers (discussion 31): the two local CSV files load, but they define no messages, so ebusd
  gives the integration nothing to build zones from. Upstream pull request 623 is the route for that.
- `hmu` against `hmux0` energy values and `LiveMonitorCurrentConsumedPower = 0.0` in issue #188 come from a local
  ebusd configuration that copies the generic heat pump CSV. They are not integration bugs.
- The electrical power register of HMUX0 SW0406 is not defined: the value in the capture (27.0) does not match the
  846 W that the reporter compared with the cloud, so the unit is unclear.
- The status "compressor modulation" and "compressor power" that SW0407 now decodes read 12 where the display shows
  6.4 %. Both come from the shared Status00 layout and are unverified for this firmware; please compare once more.
- Zone 2 entities that became unavailable on a BASS3 system (issue #152) need a fresh discovery dump from 1.11.2.

## 1.11.1 - 2026-10-07

### Fixed

- Remove the frozen energy sensors on a gas boiler with a BASS3 (issue #152). The integration kept old cached
  `Stat*EnergySum*` values (electric, environment, solar) for the boiler interface and the controller, although the
  bus does not list them and there is no heat pump to read them from. They showed 0 or odd values. When the bus has a
  boiler scan and no heat-pump scan, these cached values are now dropped at start, and their entities are switched
  off in the registry. Registers that the bus lists, and systems with a heat pump, are not touched.
- Show the room temperature threshold (`Hc1/2/3RoomTempSwitchOn`) as text without a unit. It is an enum with the
  values `off`, `modulating` and `thermostat`, but the sensor had a temperature unit, so it stayed `unknown`.
- Stop the `prepare message part 0: ERR: end of input reached` errors on the bus (issue #182). The integration read
  `Errorhistory` about every 40 seconds, but ebusd needs an `index` for that message, so every read failed and ebusd
  logged a bus error. `Errorhistory` is no longer read. An "Error History" entity that never had a value is removed
  with this change. Thanks to the reporter for the clear trace and the test.
- The DHW away switch and the zone away switch show `off` when the holiday start date is the "not set" date, even if
  the end date cannot be read. Before, they stayed `unknown`. Missing data still gives `unknown`.

### Changed

- The boiler status message temperatures are named "Flow Temperature (Status message)" and "Storage Temperature
  (Status message)", so they are no longer confused with the separate flow and storage temperature sensors. Entity
  ids of existing installations do not change. The storage variant is off by default.
- The climate entity of extra zones is named "Climate" and the flow range "Flow Temperature Range". The zone device
  already carries the zone name, which gave ids such as `climate.zone_2_zone_2` on new installations. Existing entity
  ids do not change.
- Fix the options of the HC1 setback mode select to `eco` and `normal` (pull request #174, thanks to Alokin90).

### Not changed

- Holiday date entities stay `unknown` while no holiday is set; Home Assistant date entities cannot show "not set".
- Flow, return and outside temperature sensors that the boiler interface does not answer stay unavailable.
- VR_70 values, cooling dates on a gas boiler and the broadcast outside temperature need more evidence first.

## 1.11.0 - 2026-10-06

### Fixed

- Stop the repeated reloads of the integration on systems with a VWZIO SW0500. The hydraulic station power sensor
  (`PowerConsumptionVwz`) was removed as stale at every start, switched on again a moment later by the fallback
  read, and Home Assistant reloads the whole integration after each such change. Every entity then went unavailable
  for a few seconds, sometimes every minute or two (issues #171 and #175). Registers that the integration defines
  itself are no longer treated as stale, are no longer switched off while they have no value, and do not show an
  old value from the previous session.
- Keep the raw traffic of a discovery dump with a positive `grab_duration`. Two real dumps lost it because ebusd had
  replaced the latest payload of a message between the two snapshots, and the dump then reported `skipped_active`.
  The capture is now kept. Rows whose counts had to be estimated are listed under `grab_approximate_rows` in the
  dump metadata. A counter that goes down (an ebusd restart) still discards the capture.
- Stop the endless `ERR: invalid position` polling on a VRC350 (`35000`) system. On that bus the only circuit typed
  as a controller is the BAI boiler interface, so the CTLV2 B524 definitions (`z1RoomHumidity`,
  `ManualCoolingStartDate`, `ManualCoolingEndDate`) were defined on the boiler, which answers `00` to them, and
  ebusd kept polling them (issue #179). B524 definitions are no longer defined on a BAI boiler interface; real
  VRC700-family controllers are not affected. ebusd keeps runtime definitions until it restarts, so restart ebusd
  once after updating to stop the polling that already runs. The one-off fallback reads of these registers are
  skipped as well.

### Not changed

- The slow passive values on HMUX0 SW0407 (status code, compressor speed, building pump power and the compressor
  counters) have no code change of their own. The gateway sends them about every five minutes, and every reload
  wipes them, so the reload fix above is the expected cure. Please confirm on 1.11.0.
- A discovery dump with a very long `grab_duration` (300 seconds) that produced no file at all. The cause is not
  known yet; a Home Assistant log of the failing call would help.

## 1.10.5 - 2026-10-04

### Fixed

- Keep the precise flow and return temperature (`RunDataFlowTemp`, `RunDataReturnTemp`) up to date on HMUX0
  SW0406/HW0504 units. Since v1.10.3 the integration only asked ebusd for these values on SW0303, so on SW0406
  they stayed at whatever ebusd had cached (issue #171). SW0303 and SW0406 are now read; other firmware versions
  stay excluded because earlier captures returned impossible values.
- Fix the ids of the passive HMUX0 SW0407 definitions. The ebusd id does not include the length byte, but the four
  B509 definitions (status code, compressor speed, electrical power, building pump power) and the VWZIO backup-heater
  counters started with it, so they could never match a telegram on the bus. This is why those entities stayed
  `unknown` (issue #175, issue #161). A new test checks every passive id against the telegrams in the captures. The active B509 definitions for
  SW0302/SW0303 (electrical power, compressor speed, building pump power) had the same problem and are fixed too;
  they were unavailable before.
- Keep entities for registers that the integration defines itself. After a restart ebusd can list them as "no data"
  for a moment, and the integration then removed or disabled them, even when you had enabled them
  (issue #175, environmental yield sensors).
- Remove the `Invalid repairs platform` error at startup. The repairs module now offers the confirm step that Home
  Assistant expects (issue #161).
- Do not create entities for a heating circuit that the controller itself reports as `inactive`. The circuit type
  sensor stays. A circuit whose type cannot be read is never hidden (issue #152, the unused HC3 on a BASS3).
- Remove a stale cached zone register when the same register is live under another circuit, such as the second
  room humidity sensor on a BASS3 system (issue #152).
- The boiler stage-1 energy counters (`PrEnergySumHc1`, `PrEnergySumHwc1`) no longer claim kWh. Their values grow
  far too fast for kWh, so the unit is unknown. They are now diagnostic raw counters and disabled by default
  (issue #152). Existing entities keep their current setting.

- Let the discovery dump read a longer `grab result all` response (limit raised from 10,000 to 100,000 lines). ebusd
  2.1 and newer grabs all the time, so on a long-running system the result grew past the old limit and the dump fell
  back to a register-only file (`grab_status: skipped_active`).

### Added

- Add the electrical power of the HMUX0 SW0407/HW0504 heat pump from the gateway's `B516/14` frame, plus the
  heating and hot-water compressor runtime and start counters from `B511/1801` and `B511/1802`. The layouts match
  upstream ebusd-configuration issues #490, #522, #610 and #638 and the captures in issue #161. These are read
  passively and are disabled by default; when the gateway does not send the telegram they stay unavailable.
- Add the backup-heater hot-water heat total (`B516` source `0x49`, usage `04`) for VWZIO SW0500/HW0504. This is a
  strong assumption from the issue #161 capture: 6487 Wh against 106 minutes of heater runtime. The entity is
  disabled by default and unavailable without data.

### Notes

- Not changed: Quiet mode (the `B508/0209` direction is not proven), the BASS3 calendars, the E7000 controller
  without an ebusd configuration (discussion #31, upstream PR #623 in ebusd-configuration), and the default
  enablement of rarely used registers.

## 1.10.4 - 2026-10-03

### Added

- Add a "Flow Temperature (precise)" sensor for HMUX0 SW0303/HW0504 units
  (issue #171). It reads `RunDataFlowTemp` with the same 1/16 °C resolution as
  the existing return temperature. The existing flow sensor stays as it is.
  The layout comes from upstream ebusd-configuration PR #496 and the reporter
  confirmed values on an aroTHERM Plus. Units that do not answer, or that
  return an implausible value, keep the sensor unavailable.

### Fixed

- The combined "Status" sensor (for example `26.0;26.0;16.613;-;67.0;off`) is
  now disabled by default. It repeated values that the separate flow, return,
  outside, storage and pump entities already show, and it changed on almost
  every poll. This affects newly created entities only; existing entities keep
  their current setting (discussion #31, issue #152). The same applies to the
  other combined status sensors (`Status00`, `Status02` and `Status07`). A YAML
  override with `enabled: true` still turns any of them back on.
- Registers that count or measure something, such as `YieldTotal` and
  `PumpPower`, no longer turn into on/off sensors when their value happens to be
  `0` or `1`. They stay normal sensors (issue #152).

## 1.10.3 - 2026-10-02

### Added

- Add `Hc1SetbackMode` and `OffsetOutsideTemp` controls for the captured CTLV0
  SW0313/HW9103 controller. The reporter tested the setback-mode mapping; the
  community dump records the offset value before and after a successful
  write/read-back.
- Add passive VWZIO DHW backup-heater runtime and start-count decoding for
  B511/021802. The SW0500/HW0504 definition uses existing gateway telegrams and
  does not issue active reads; the captures show the counter advancing across
  two known heater runs. The shared field layout is also documented on
  SW0901/SW0902 HW5103 in upstream PR #598.

### Fixed

- Apply the HMUX0 SW0407 fallback blocklist when the current scan identity is
  incomplete or ambiguous, in both coordinator polling and dump map probes.
- Keep SW0303-only runtime definitions and `RunDataReturnTemp` fallback behind
  a current unique SW0303/HW0504 owner, while preserving non-HMUX0 `hmu`
  fallback behavior.
- Do not reuse retained HMUX0 scan metadata after a scan-less or ambiguous
  refresh when deciding runtime definitions or active fallback reads.

### Notes

- The separate HTTP 500 after an ebusd crash is not fixed by this release. Dump
  export still requires an authoritative discovery graph.
- BASS3 calendars remain unavailable while timer reads return
  `ERR: invalid position in decode`.
- No F34 energy-mapping changes are included.

## 1.10.2 - 2026-10-02

### Fixed

- Keep a discovery dump when another client already owns ebusd's global raw
  capture. On ebusd versions with automatic grab, the export compares before
  and after counts without stopping the daemon-wide session; if it cannot
  isolate the interval or parse a complete snapshot, it saves a marked
  register-only dump instead.
- Record requested and captured duration, capture method and status in the dump
  metadata. Continued captures retain only the last payload per message key and
  sum counts for identical visible rows. ebusd does not expose an
  epoch to detect an external stop/restart followed by a count refill during
  the interval. Do not run external grab commands or restart ebusd while the
  export runs; if ebusd accepts a start command but its acknowledgement is lost,
  the service will not send an unowned stop and grabbing may remain enabled.

## 1.10.1 - 2026-09-30

### Added

- Add heating and DHW environmental-yield sensors for HMUX0 `SW0407/HW0504`.
  The six B516 counters are exposed in Wh with energy statistics metadata.
  Other HMUX0 firmware variants are not actively probed for these registers.

## 1.10.0 - 2026-09-25

### Fixed

- Stopped actively reading the twelve B524 Hc1/Hc2 state registers through
  runtime definitions, coordinator fallbacks, and discovery-dump probes.
  BASS3, BASV3, CTLV3, and the owner's live ebusd logs showed repeated
  `invalid position` replies. Registers that ebusd discovers itself remain
  available through normal discovery, and BAS-specific setpoint definitions
  are unchanged.
- Retry failed ebusd transport reconnections through the normal setup path and
  distinguish TCP EOF, timeouts, and write failures from a valid empty `find`
  result. Rebuild the discovery graph after reconnect, and gate register
  services and dump probes until a non-empty graph is applied. Keep the
  `ebusd_unreachable` repair active until that recovery completes, so a
  temporary connection failure cannot strand the coordinator or leave a stale
  warning.
- Prevent cache fallback from restoring a previous value when the current find
  explicitly reports that register as unavailable.
- Keep invalid-position B524 placeholders unavailable without creating entities
  when ebusd reports an error row on an otherwise active controller, and retire
  cached placeholder entities from earlier versions.
- Harden discovery dumps and ebusd discovery: require exact `grab` acknowledgements,
  bound responses, reject malformed discovery rows, and skip active fallback reads
  for unusable finds, error placeholders, and parsed field keys. An incomplete `info`
  response now fails the dump instead of saving empty metadata.

### Upgrade

- When upgrading from a version that loaded the pre-#158 Hc1/Hc2 B524 runtime
  definitions, restart ebusd once after installing the integration. A Home
  Assistant restart alone does not clear those daemon-memory entries. No ebusd
  restart is needed when the fixed integration was already in use.

### Added

- Add passive HMUX0 `SW0407/HW0504` telemetry for compressor status, electrical
  power, compressor speed, building-circuit pump power, and the seven observed
  refrigerant diagnostics. The runtime definitions decode only gateway telegrams;
  unsupported B51A map probes no longer trigger active fallback reads on this scan.
- Add passive VWZIO `PowerConsumptionVwz` from B516/14 for the captured
  `SW0500/HW0504` station. The integration reports station power, not heater-only
  power, and does not poll the B511 heater-counter messages.
- Expose `Hc1RoomTempSwitchOn` as a select with `off`, `modulating`, and
  `thermostat` options on verified CTLV3 `SW0808/HW8004` hardware. The migration
  retires the old sensor registry entry and cached description, so the entity
  ID changes from `sensor.*` to `select.*`; CTLV2 and unverified CTLV3 firmware
  keep their sensor metadata. A no-data CTLV2 value remains an enabled sensor
  with an unknown state instead of disabling the existing entity.
- Added the complete BASV3 discussion #31 capture as a regression fixture for
  the invalid-position B524 responses.
- Added the full issue #161 discovery capture as a community regression fixture,
  including its original find lines, provenance, and unknown-telegram payloads.

### Changed

- Mark daily heating and DHW electricity counters as `total_increasing` and
  expose a discovered CTLV3 `YieldTotal` as energy in kWh with state class `total`.

### Deferred

- VWZIO B511 `/021801` and `/021802` remain discovery-only on `SW0500/HW0504`;
  PR #598 verifies their counter meaning on HW5103, but the issue #161 capture
  does not correlate those counters with a heater run on HW0504.

Older releases (1.9.5 and earlier) are in [docs/changelog-archive.md](docs/changelog-archive.md).

# Vaillant eBUS Project

## Scope

- This repository contains a Home Assistant custom integration for Vaillant heat pumps.
- The integration connects directly to the local ebusd TCP interface on port `8888`; it does not use MQTT or cloud services.
- Registers and devices are discovered from ebusd at runtime. The project is intended as a drop-in replacement for `mypyllant-component`.

## Agent Workflow & Skills

- Load the matching skill before working; do not rely on AGENTS.md alone. Two kinds exist:
  - Repository skills in `.agents/skills/`: `ebusd-expert` for register reverse-engineering, `define` strings and
    ebusd TCP-level debugging; `home-assistant` for deploy, entity/device registry, HA API and live HA verification;
    `community-dump-analysis` and `dump-diff` for community captures.
  - The global Agent Skills Kit skills (`ask-*`, chosen through the router): `ask-intake`, `ask-develop`,
    `ask-agent-workflows`, `ask-verification`, `ask-code-review`, `ask-debugging`, `ask-improve`,
    `ask-session-review` for the risk-based lifecycle, and `ask-gh-inbox` for the GitHub inbox (use
    `tools/gh_inbox.py` for the fetch).
  - `ask-text-writing` is mandatory before writing user-facing text, including GitHub replies,
    issue bodies, release notes, documentation, and final responses. Use simple, human
    language that non-experts can understand. Keep code, identifiers, commands, and
    technical protocol values exact; do not simplify those.
- This repository is release-sensitive. Follow the lifecycle in the global AGENTS.md "Skills & Workflow": `intake → plan → plan-check → execute → validate → review & audit → release-gate`, delegate independent research to subagents, and never self-declare release readiness.
- **The owner's scope preference:** a feature release takes every item that has evidence. Classify items as
  must/should/could for the plan, but do not offer the owner menus of items to defer; propose deferring only an item
  without evidence or with a real risk, and say why.
- For protocol research, prefer the upstream search and dump mining sections below over guessing from register names.
- **Use the repository tools instead of ad-hoc commands** (details in "Developer Helper Tools"): `tools/validate.py` for every validation run, `tools/fetch_attachments.py` for issue and discussion dumps, `tools/check_translations.py` after touching `translations/`/`strings.json`, `tools/gh_reply.py` for approved GitHub replies, `tools/deploy_ha.sh` for deploys, `tools/smoke_test.py` for the release smoke test, `tools/gh_inbox.py` for the
  inbox fetch, `tools/differential.py against <ref>` for behaviour equality, `tools/search_upstream.sh` for upstream
  searches. Write a new helper into `tools/` (with tests) when a manual step is repeated a third time.

## Home Assistant Inspection

- Use the connected HA-MCP server as the primary method for inspecting the live Home Assistant instance. Start with `ha_get_overview`, `ha_search`, `ha_get_integration`, `ha_get_device`, `ha_get_logs`, and `ha_get_system_health` as appropriate.
- Inspect the `vaillant_ebus` config entry, devices, entities, diagnostics, and logs through HA-MCP before using SSH, REST, or direct storage access.
- Treat HA-MCP reads as the default verification path after code changes and deployments. Use SSH only when HA-MCP cannot expose the required detail, or for the documented deployment and registry-maintenance workflows.
- Prefer read-only HA-MCP tools for diagnosis. Do not use HA-MCP write/delete tools unless the user explicitly requests the state or registry change.

## Architecture

- `custom_components/vaillant_ebus/coordinator.py` owns connection lifecycle, discovery, polling and caching. It sends the runtime definitions and performs fallback reads, but does not decide them.
- `backend/runtime_definitions.py` (`build_runtime_defines`) is the single pure builder of runtime `define` strings. `backend/fallback_planner.py` plans active fallback reads; `backend/reread_plan.py` holds the table of plain-`r` registers it re-reads. `backend/graph_merge.py` merges graphs and entity lists. All four are pure and testable without HA.
- `backend/hardware_profiles.py` is the one table of firmware/hardware gates (`HMUX0_SW0407`, `VWZIO_SW0500`, ...), each with evidence. Add a revision there, with a capture and a gate test, never as a literal `scan_sw ==` condition elsewhere.
- `custom_components/vaillant_ebus/backend/ebus_service.py` provides the ebusd transport and handles register reads and writes (writes are verified by read-back). `BusErrorGuard` in the same module pauses the cyclic active reads after repeated bus errors on at least two circuits (issue #193); only a rediscovery requested by the owner resets it, a transport reconnect does not. The fallback plan is interleaved by circuit (`interleave_by_circuit`) so the guard sees a second circuit within its first reads.
- `custom_components/vaillant_ebus/cleanup.py` finds and removes registry entities that no entity provides any more, and lists enabled entities without data that the discovery switches off by default (`find_dormant`; they are switched off, never deleted, and switch on again by themselves when data arrives). It holds no Home Assistant imports; the options purge and the `stale_entities` repair (`repairs.py`) share it, and nothing changes before a confirmation. Registry fakes in tests must mirror the live shape: since Home Assistant 2026.10 every row has `aliases = [COMPUTED_NAME]` and `DeviceRegistry.devices` is iterated for device entries.
- Device identifiers are `(vaillant_ebus, <entry_id>_<circuit>)` (#273). Build and read them only through
  `device_ids.py`; `device_migration.py` moves installations from the bare-circuit form and must work on both device
  models (shared devices up to 2026.7, one entry per device from 2026.8).
- `backend/entity_factory.py` maps the discovered graph to Home Assistant entity descriptions.
- `backend/register_map_*.py` hold the register metadata (names, icons, units, limits); `backend/mapping.py` assembles `REGISTER_MAP` and holds the lookup helpers.
- Platform modules in `custom_components/vaillant_ebus/` expose the generated entities to Home Assistant.
- **Services are the architecture.** Adding a service module is welcome when it has real value: its own input and
  output, a clear boundary, and tests that run without Home Assistant. Do not avoid a new module just to keep a file
  count low, and do not grow `coordinator.py` when a service fits.
  - Prefer **pure services** (no I/O, like `runtime_definitions`, `fallback_planner`, `graph_merge`): they are
    cheapest to test with a fixture and a graph.
  - Give a service with I/O (transport, cache) its own module only when it has its own lifecycle.
  - No service per register or per hardware variant. Hardware differences belong in data (`hardware_profiles`,
    `register_map_*`), not in new classes.
  - A new service gets its own tests, a fixture-driven one where it decides hardware behaviour. Check weak spots
    with `tools/mutation_check.py`.

## Discovery And Entities

- The discovery graph is the source of truth for entity existence. Do not hardcode device types, circuit lists, or register lists in entity platforms.
- `REGISTER_MAP` supplies metadata and enabled defaults. It must not cause `EntityFactoryService` to create entities that are absent from the discovery graph.
- The coordinator may explicitly read enabled `REGISTER_MAP` entries as a fallback and must regenerate entity descriptions when that adds registers.
- `CIRCUIT_NAMES` is the only place for hardcoded circuit-to-label descriptions used by the Home Assistant UI.
- Values such as `-`, `no data stored`, and `empty` represent unavailable ebusd data. They must not be exposed as normal sensor values.
- Keep filtering for unsupported circuits, secondary zones, broadcast registers, and no-data devices consistent with the existing discovery and entity-factory logic. Do not create virtual entities for unsupported hardware.
- **Discovered-circuit resolution is mandatory.** Runtime fallback reads, runtime
  definitions, dump `REGISTER_MAP` probes, writes, and entity data lookup must
  target the circuit actually discovered on the bus. Resolve logical metadata
  aliases through the `DeviceGraph` and scan identity (for example `ctlv1`,
  `ctlv3`, `basv3`, or another controller), never by assuming `ctlv2`, `hmu`,
  `bai`, or a numeric circuit. This must work for every supported controller and
  heat-pump variant.
- **Field entries are not ebusd registers.** Mapping keys such as
  `Status01.temp`, `Status01.pumpstate`, or `Status07.displaypressure` are
  parsed fields of a parent register, not independent registers to poll or
  include in discovery dumps. Strip field suffixes before fallback reads and
  dump probes; resolve and read only parent register names.
- **No hardcoded hardware workaround for circuit aliases.** A new device or
  firmware variant must be supported by scan metadata and graph-driven alias
  resolution, with fixture coverage for the discovered circuit and absent-path
  coverage. Do not add another literal `ctlvN`, `hmu`, or `bai` fallback for one
  user's hardware.
- **A discovered node is not proof of device role.** Runtime-defined fallback
  registers can leave a stale alias node (for example a bare `ctlv2`) on a bus
  whose real controller is a different variant (`ctlv3`). Resolve the controller
  from the circuit that owns the control/DHW registers, and treat an exact node
  as authoritative only when it is that owner. An exact node must never
  short-circuit a unique, control-owning controller.
- **A register's owner is its source circuit, not the node that lists it.**
  Logical sub-devices aggregate registers under a parent (the `dhw` node owns
  `ctlv3.HwcOpMode` while the `ctlv3` node lists no `Hwc*` registers). Identify
  the owning circuit from each register's source circuit in
  `DeviceGraph.raw_registers`.
- **Never collapse "unavailable" into a default.** Sentinel/`no data stored`
  means unavailable; a valid value looked up under the wrong circuit is a
  resolution bug, not a data problem. Coercing `None` to a default hides it.
  Likewise an explicit "unset" sentinel (for example holiday reset dates) is a
  legitimate absent/false state, not `unknown`; only genuinely missing data is
  unknown.

## Runtime-Defined Registers

Some supported registers are not returned by ebusd `find` and must be defined or probed at runtime. `ctlv2.z1RoomHumidity` and `hmu.SourceTempInput` are confirmed examples, not an exhaustive list. `SourceTempInput`'s layout is verified upstream on brine units (john30/ebusd-configuration PR #565); on air/water units the B51A reply is a 3-byte stub, so the read fails and the register correctly stays unavailable.

When functionality is missing, inspect the raw `find` output, discovery dump, ebusd metadata, and unmapped registers before adding a one-off implementation. Test each candidate directly against ebusd, confirm its message format and read-back value, and add only registers supported by the connected hardware.

Keep all runtime definitions in `backend/runtime_definitions.py` (`build_runtime_defines`; `VaillantCoordinator._define_custom_registers()` only sends them) and execute them after connecting to ebusd and before discovery. Use one data-driven collection for additional definitions instead of separate register-specific code paths.

The confirmed `z1RoomHumidity` definition is:

```text
r,ctlv2,z1RoomHumidity,z1RoomHumidity,31,15,B524,020003002800,value,,IGN:4,,,,value,,EXP,,%,z1 Room Humidity
```

It is plain `r`, not `r5` (issue #193): ebusd's own polling cannot be paused by the bus guard. The integration
re-reads it, `ManualCoolingStartDate` and `ManualCoolingEndDate` on the energy interval
(`INTEGRATION_POLLED_CONTROLLER_REGISTERS`).

Use `EbusService.define_register()` for runtime definitions. Do not replace them with CSV uploads or an addon `--configpath` override.

When changing `_fallback_read()`, preserve entity regeneration after newly readable registers are added.

When a hardware variant's upstream CSV is absent or only partially compatible,
define a minimal, evidence-backed runtime set instead of aliasing a generic CSV
(the `08.hmux0.csv -> 08.hmu.csv` symlink for HMUX0 is the documented example).
Keep the shared register families that the capture proves work, and drop only the
layouts the capture proves incompatible. Never blanket-drop a whole family, and
never copy a generic CSV wholesale.

## Climate Compatibility

Climate behavior must follow the corresponding `mypyllant` implementation.

- In `day` / manual mode, `async_set_temperature` writes `Z1DayTemp` directly.
- In time-controlled modes, it uses quick veto with `Z1QuickVetoTemp` and `Z1QuickVetoDuration`.
- If quick veto is already active in a time-controlled mode, update its temperature without writing a new duration.
- Preset mapping, HVAC modes, and climate services should remain aligned with `mypyllant`.

## Write Safety Guards

- A guard that protects a write (hidden timer slots, read-back, value range) belongs inside the function that writes,
  or in one shared helper that every write path calls before the first bus write. `TimerProgramAccess.write_day`
  is the example: it checks its last inspection of the day and refuses a day it never read. Never rely on each caller to
  remember it: the PR #229 write action skipped the hidden-slot check the calendar ran, and a count write would have
  dropped slots the integration could not see.
- Every write path gets a test that refuses the unsafe case and asserts that nothing was written.
- A write of several steps (a day of timer slots) must survive cancellation and a second writer: shield it, hold the
  lock, read again before the first write, and restore on a refusal. The error reports the state read back afterwards;
  never claim "nothing was changed" without that read. The 1.16.4 audit found all three mistakes in `timer_access.py`.

## Community Pull Requests

- Review a community PR with an independent reviewer before merging, even when its own tests are green; the PR #229
  author's 22 tests missed the hidden-slot case.
- Merge accepted PRs into the release branch, fix findings there as a separate commit, and credit the author in the
  changelog.
- Check that the PR's commits are linked to the author's GitHub account (the avatar shows on the commit). When the
  commit email is not linked, retarget the PR to the release branch and squash-merge it on GitHub, so the credit
  lands on the author's account and not on an unknown identity (1.14.3, PR #244).

## Home Assistant Event Loop (No Blocking I/O)

Blocking the event loop stalls all of Home Assistant, most on slow storage such as an SD card. The HACS review of 1.12.2
rejected the integration for exactly this (`os.makedirs`, `os.replace`, `os.path.exists`, `os.unlink` in
`_async_save_cache` and `_persist_dump`). These rules are hard rules for every change:

- **Nothing blocking runs directly in an `async def`.** This covers `open()`, every `os.*` and `os.path.*` file call
  (`exists`, `makedirs`, `replace`, `unlink`, `stat`, `listdir`, ...), `pathlib` reads, writes and checks, `time.sleep`,
  blocking sockets, serial, subprocess and HTTP calls, and parsing or dumping a large file. An existence check counts
  as I/O.
- **Put the work in a sync helper and run it with `await hass.async_add_executor_job(helper, ...)`.** Make the helper
  do the whole sequence (create the folder, write, replace, clean up), not one call at a time. Network traffic to
  ebusd goes through the async `EbusService`, never a blocking socket.
- **Write files with the stage-and-publish pattern already in the code.** Stage in `_write_cache_temp` /
  `_write_yaml_temp`, publish in `_publish_cache` / `_publish_dump`. The lifecycle check (`_is_active`,
  `ensure_active`) runs inside the publish job right before `os.replace`, because an unload can start while the job is
  queued. The job removes its own staging file with `remove_staged_file` in a `finally`.
- **Shield the publish job** (`asyncio.shield(asyncio.ensure_future(...))`) so cancelling the caller cannot stop a
  queued job that owns the cleanup. Done-callbacks that clean up after a cancelled write must not unlink on the loop;
  use `schedule_staged_file_removal` (it falls back to a direct delete when the executor is already closed).
- **Do not import heavy or third-party modules lazily inside a coroutine.** Import at module level; Home Assistant
  warns about blocking `import_module` calls in the loop.
- **The guard is `tests/test_no_blocking_io_in_async.py`.** It scans every module of the integration and fails on a
  blocking call directly inside an `async def` (a nested sync helper is fine). Fix the code; never add an allowlist
  entry or weaken the scanner. When you add a new blocking pattern to this list, add it to the scanner and to its
  self-check test.
- **Tests that mock `async_add_executor_job` must still run the function.** A mock that only records the call hides a
  skipped file operation. Where timing matters (a cleanup callback), wait for the effect with a short bounded poll,
  never a single `sleep(0)`.
- **Ask reviewers explicitly** to look for blocking calls on the loop in the diff, including helpers that are called
  from a coroutine without an executor.

## ebusd Safety

- Never modify, upload, or delete ebusd addon CSV files.
- Never set the ebusd addon `--configpath`.
- Before changing integration code for a register write, test the register directly against ebusd over TCP or HTTP, verify a `done` response, and read the value back.
- Treat registers that return `ERR: element not found` or `no data stored` as unsupported or temporarily unavailable; do not fabricate values or entities.
- The owner's ebusd runs without `--enablehex`: `hex` answers `ERR: command not enabled` (256 failed reads on
  2026-11-05). Probe with a temporary `define` under a `probe` circuit instead, and remove it afterwards.
- A probe `define`, a bisect or an ebusd restart changes the owner's running ebusd. Ask before restarting ebusd, and
  after a probe check `info` (the scan must be finished) and tell the owner what was left behind. A truncated define
  from a bisect stayed active until the add-on restarted (2026-10-28).
- **Never prune or disable while ebusd is still scanning.** After an ebusd restart, `find` misses registers until the
  scan settles, including the state `scan: finished, some messages pending`. Pruning in that window removed 161
  registers (#221). The guard is `bus_scan_settled`; keep every automatic prune and disable pass behind it.
- **Sending definitions again is not free.** A repeated `define` can reset values to `no data stored`: after the ebusd
  restart of 2026-11-29 this was seen twice (cause not determined). `_resend_lost_definitions` only sends for a
  definition ebusd listed before and no longer lists, on a settled scan, under `_define_lock`, at most once per 5
  minutes. Keep those guards. A loss without a seen disconnect is tested with the fake ebusd only.

## Register Discovery And Community Data

Full rules: [docs/register-discovery.md](docs/register-discovery.md). Read it before mining a dump, adding a
runtime `define`, or mapping a community register. Hard rules that always apply:

- Unknown-telegram investigation is mandatory: build a candidate row, search upstream (`tools/search_upstream.sh
  --comments --all`), classify as `confirmed`, `strong assumption`, `speculative` or `discovery-only`.
- Only the owner's own hardware can be live-tested. Community data is gated by a complete fixture under
  `tests/fixtures/community/` plus a positive and an absent-register test.
- Confirmed and strong-assumption mappings go through the existing data-driven paths and are hardware-gated,
  additive, and safe when the register is absent. Never add a one-off code path.
- Never modify or upload ebusd CSV files and never set `--configpath`.
- Community CSV files (for example `R91g/arotherm-genia-ebusd`, upstream PR `john30/ebusd-configuration#707`) are a
  register source. A row confirmed by the community may go to production without a separate owner sign-off (owner
  decision, 2026-11-24). It counts as confirmed when its id and layout decode a frame in a repository fixture (or a
  reporter's `read -def`/`hex` output) to plausible values, and at least one source independent of the CSV author
  agrees. Firmware scope is the set of firmwares where the frame was decoded. A contradiction from any source blocks the
  row. Map rows through runtime definitions and the data-driven paths; never install or copy the CSV. Full rule:
  "Community CSV files" in `docs/register-discovery.md`.

## ebusd Define And Polling Rules

Hard-won facts from the 1.10.x line. Read these before touching `_define_custom_registers()` or `_fallback_read()`.

- **An ebusd `define` id never contains the length byte.** For the telegram `f108b509 05 5402005b0d` the
  definition id is `5402005b0d` (the `05` is NN). Ids that start with NN (`055402...`, `021802`) can never match a
  telegram and the register stays `unknown`/unavailable with no error. The B51A ids (`05ff3546`) are correct because
  the `05` there is data after NN=04. Rebuild the request as `f1{zz}{pbsb}{len(id)//2:02x}{id}` and assert it is in the
  capture's `unknown_telegrams`/`labeled_telegrams` (see `test_issue161_passive_definition_ids_match_captured_requests`).
- **Plain `r` messages are not polled by ebusd.** `find -a` only lists the cached value. A register whose key is already
  in `find` is skipped by the map-driven pass of `_fallback_read` (it only reads keys not yet in the graph), so a plain-`r`
  register that must follow the device needs an explicit read. The HMUX0 precise temperatures
  (`RunDataFlowTemp`, `RunDataReturnTemp`) have that explicit block; the v1.10.3 regression (#171) was a gate that
  stopped it for SW0406. `RunDataReturnTemp` was historically read only through the `hmu.` alias map key.
- **A frozen value is almost always a plain-`r` register nobody re-reads.** This bug class came back six times
  (#171, #193, #207, #213, #223, #227). Every re-read lives in one table, `REREAD_RULES` in `backend/reread_plan.py`
  (issue, cadence, nominator). Add a register to an existing rule, or add one rule there; never add a pass to
  `fallback_planner.py`. Each nomination still goes through the planner's `_add` gate. Test a positive, an absent and a
  passive case, and prove unrelated plans unchanged with `tools/differential.py`.
- **Passive `u` definitions** decode traffic the owner's myVaillant gateway (`f1`) already generates. Prefer them for
  telegrams seen in captures; they cost no bus traffic, so they stay unavailable until the gateway sends the frame.
- **Firmware gates are explicit.** `hmux0_precise_temperature_owner` admits only a complete, unique HMUX0 scan with
  HW0504 and SW0303 or SW0406. SW0407 has its own blocklist/passive set; SW0302 and unknown revisions returned absurd
  values in #99. Add a revision only with a capture, a plausibility check and a gate test.
- **Runtime definitions vs the pruning pass.** After `define`, ebusd can list the register as `no data stored` until
  the next read or telegram. `_apply_discovery_graph` must not prune or disable entities of registers the integration
  defined itself (`runtime_defined_key_folds`); it still clears their raw value so a sentinel is never shown as data.
- **A gate must never depend on register names the integration defined itself.** After the first `define`, ebusd's
  `find` lists our own definitions as if ebusd had them, so a gate such as "ebusd has no CSV for this" turns false on
  the next rediscovery and drops the whole set. This bit three times in 1.16.0. Decide from the scan identity and
  ebusd's own messages (exclude `runtime_defined_key_folds`), and test the second discovery, not only the first.
- **Cache seeding generates entities from cached values** (`_async_seed_entities_from_cache`). A rule that hides
  entities must therefore live in `EntityFactoryService.generate`, not only in the live path.
- **Wrong-circuit labels.** A cache-only `z<N>`/`hc<N>` register whose live twin sits under another circuit is a stale
  label and is pruned (`_cache_register_is_supported`).

- **Test every gate with the bus as it looks after our own defines.** Two gates that each look right can feed each
  other: the status code was left out because ebusd listed our SW0406 names, and the SW0406 set was then dropped
  because ebusd listed our status code (#260, shipped in 1.16.0 to 1.16.3). Build twice: feed the names of the first
  build back as `find` lines and require the same set. A capture older than one of the definitions cannot show this.
- **`read -f` answering `ERR: element not found` does not mean the register is absent.** A passive `u` message answers
  exactly that to a forced read (checked live on 2026-11-29). Look at the runtime definitions and `find` before concluding (`hmux0 Currenterror` on SW0407/0502 is
  our own passive definition; its empty slot reads `-1`).

## Entity Rules Added In 1.10.5

- A heating circuit whose controller reports `Hc<N>CircuitType = inactive` creates no `Hc<N>*` entities, except the
  circuit-type sensor itself. A missing or unreadable type (the F34 `Hc1CircuitType` returns an error) never hides a
  circuit. A YAML override with `enabled: true` still wins.
- Counters of unproven unit are exposed as raw diagnostic counters without `kWh`/`energy`
  (`bai.PrEnergySumHc1/Hwc1`, #152). Do not claim a unit the evidence does not give.
- Strong-assumption passive registers ship disabled by default and unavailable without data
  (`PowerConsumptionHmu`, `CompressorHc/Hwc`, `HeaterYieldHwcTotal`).
- `repairs.py` is a Home Assistant repairs platform; it must keep `async_create_fix_flow` or HA logs
  `Invalid repairs platform`.

## Known Hardware Notes

- HMUX0 firmware seen: SW0302, SW0303, SW0405, SW0406, SW0407, SW0502 (all HW0504). SW0405 (discussion #31)
  decodes the SW0407 passive set and gets no active read (`HMUX0_SW0407_ACTIVE_SET`). SW0303 needs the runtime `define` for
  `RunDataFlowTemp`/`RunDataReturnTemp`. SW0406 loads no `08.hmux0.csv` on a stock ebusd configuration, so it gets
  runtime definitions (`HMUX0_SW0406`, #185/#188); where ebusd does load a CSV, the integration's definitions step
  aside. SW0407 and SW0502 share the passive set of `HMUX0_SW0407` (SW0502 from #252), except
  that SW0407 reads electrical power and heat output actively (`HMUX0_SW0407_ACTIVE_POWER`, #259). How ebusd treats an
  old `u` beside the new `r` of the same name until it restarts is unproven.
- Controllers seen beyond CTLV2: CTLV3 SW0808 (sensoCOMFORT VRC 720, silent mode program, #256) and BASS3 SW0708
  (Saunier Duval, B555 time programs, #235). The CTLV3 program is read-only until a write is tested. On
  BASS3 SW0708 the programs in `BASS3_WRITABLE_PROGRAMS` (zone 1 heating, cooling, DHW) are writable since 1.16.4 and
  the others read-only; clearing a day stays refused. The telegrams come from a reporter's test, but the integration's
  own write is tested against a simulated controller only.
- VWZIO SW0500/HW0504: passive `B516/14` power, `B511/1802` heater runtime/starts, `B516 1000ffff49040000` heater DHW
  heat total (strong assumption, source `0x49` is not named upstream).
- VWZIO SW0406/HW0504 (#312, arotherm_pro7 captures): passive `B516/14` power only (5 W idle, 2245 W with the
  compressor off). Heater runtime and starts are unproven there.
- HMUX0 SW0407 compressor counters: `B511` data `1801` heating and `1802` DHW; `1803` is zero in all captures
  (discovery-only).
- Quiet mode (`B508/0209`) is **not** mapped: no capture contains both `00` and `01` in order, and the 2026-09-17
  capture contradicts the quiet=01 theory. Revisit only with one timestamped grab that shows both states.
- An E7000 system manager (`scan.15`, for example Bulex MiPro) has no ebusd configuration in the `next` tree (upstream
  `john30/ebusd-configuration` PR #623), so no zone or climate entities can exist. This is not an integration bug.
- The owner's own system is HMU00/flexoTHERM (SW0522/HW5103) + CTLV2 + VWZ00. It cannot exercise HMUX0, VWZIO, CTLV3
  or BASS3 code paths; those rest on community fixtures. Check the reporter's firmware before writing that the owner
  has the same hardware: a reply on #218 claimed SW0308 and had to be corrected.

## Developer Helper Tools

| Tool | Use |
| --- | --- |
| `tools/validate.py` | CI parity in one command, with the Windows known-failure baseline. |
| `tools/check_translations.py` | hassfest translation rules (a fixable repair has `fix_flow`, never a `description`). |
| `tools/fetch_attachments.py` | Download issue/discussion attachments to a scratch directory, refuse `tests/fixtures`, flag duplicates of existing fixtures. |
| `tools/gh_reply.py` | Post a reply from a Markdown file to an issue or discussion thread and update `.gh-inbox-state.json`; `--label` adds an issue label, `--batch FILE` posts several replies after checking all of them. Only after the owner approved the text. |
| `tools/gh_inbox.py` | Inbox fetch: issues, PRs and discussions with activity the owner has not answered, against `.gh-inbox-state.json`; `--record` marks threads as seen without a reply. |
| `tools/smoke_test.py` | Release smoke test steps 3 to 5: reads the two newest discovery dumps over SSH, checks sections and grab fields, runs `grab result all`. |
| `tools/deploy_ha.sh` | Validate and deploy to the owner's Home Assistant (see below). |
| `tools/search_upstream.sh`, `tools/compare_dumps.py`, `tools/dump_projection.py` | Upstream search, dump diff, dump projection. |
| `tools/version.py` | Version consistency; `bump X.Y.Z` also puts an empty dated heading on top of `CHANGELOG.md`. |
| `tools/hardware_matrix.py` | Which hardware variants the community fixtures cover (also in the CI step summary). |
| `tools/mutation_check.py` | Mutation check of one source file against chosen tests; survivors show missing or weak tests (use on small pure modules). |
| `tools/release_gate.py` | Release-job gate: hassfest and HACS must be green on the tagged commit. |
| `tools/check_comments.py` | Functions a diff adds or changes without the required comment: `# Intent:` and `# Why:` in tests, any comment above the function in code (`validate.py` does not check this; run it before a review). |
| `tools/ast_compare.py` | Proof that a change is comment-only: compares the syntax trees of the working tree with a git ref. |
| `tools/differential.py` | Behaviour-equality harness: dumps the runtime defines, withheld set, planned reads, entities and `REGISTER_MAP` for every community fixture. Two trees decide the same when the dumps are identical (use `PYTHONHASHSEED=0`). `against <ref>` compares the working tree with a ref in one step, without a git worktree. |
| `tools/ha_snapshot.py` | Read-only snapshots of the owner's HA host: registry rows, newest discovery dump, and the deployed files against a git ref. Use it to copy the live registry shape into test fakes. |

Shell notes for agents on Linux (the owner's main machine): the login shell is fish, so run loops and `$(...)` under
`bash -c` or in a script file. `tools/deploy_ha.sh` is not executable: run `bash tools/deploy_ha.sh`. The venv has
`paramiko` for the HA tools but no `homeassistant`, so importing `custom_components` outside pytest fails; check
integration code through a test. Keep files that must survive the session (reply drafts, evidence) in the git-ignored
`.research-scratch/`, not in the session scratchpad, which was cleaned mid-session four times.

Shell notes for agents: on Windows with Git Bash, never pass multi-line Python with backslashes, quotes or `$` through an
inline heredoc. Write a script file (a scratch directory is fine) and run it. Check `git status` before and after bulk
downloads. Foreground `sleep` is blocked; wait for CI with the PR status tool, not with a polling loop.
`python -I` ignores `PYTHONUTF8`; read GitHub JSON with `python -I -X utf8`, or Windows decodes it as cp1252 and fails.
Run `git fetch --tags origin` and check `git status -sb` before an inbox pass or a release: issues quote releases that a
stale local `main` does not have.
On Windows reach the owner's ebusd over IPv4: `socket.gethostbyname("homeassistant.local")`.

More shell notes from the 1.16.3 session: a scratch script that needs the integration can do
`sys.path.insert(0, ".")` and `import tests.test_coordinator` first, then import `vaillant_ebus.*`. In a test file keep
a statement between the loader import and the `vaillant_ebus` import, or `ruff --fix` sorts them the wrong way round.
Paths in a `gh_reply.py --batch` file are relative to that file. Run `cat > "$VAR/file"` only with a heredoc attached;
without one it waits forever. The owner's ebusd log is readable with HA-MCP `ha_get_logs` (source `supervisor`, slug
from `ha_get_app`), which shows how often a register is really read.

## Git Commands The Guard Blocks

The git guard hook refuses destructive commands, about ten times in the 1.11 to 1.16 sessions. Do not retry them
through another tool. Use the safe form, or hand the command to the owner.

- `git checkout .` / `git reset --hard`: use `git stash` (keep the stash until the owner agrees).
- `git branch -D`: use `git branch -d`. A squash-merged branch needs `-D`; hand that to the owner.
- `git worktree remove --force`: avoid worktrees for comparisons; `tools/differential.py against <ref>` exports the
  ref with `git archive`. Remove a clean worktree without `--force`.
- `git push --force`, `git push --delete`: owner only. Run `git fetch --prune` first, so the list holds only branches
  that still exist; one dead branch made the owner's whole batch fail.
- Give owner-only commands in one block at the end of the turn, and never chain them with another write: a blocked
  command also drops the rest of its line (a handover note got lost that way).

## Known Limitations

- Many heat-pump registers return `no data stored` while the compressor is idle.
- Register classification is inferred from discovery and metadata; YAML overrides may be needed for uncommon registers.
- Some useful registers may require runtime definitions before they can be discovered.

## Test Fixtures

- ebusd `find` output and discovery dumps are captured as fixtures in `tests/fixtures/`. There is no `data-dump/` directory anymore; all community and local captures live in `tests/fixtures/`.
- `tests/fixtures/community/` holds third-party captures: discovery-dump YAML files (`flexotherm_discovery.yaml`, `arotherm_plus_2zone_discovery.yaml`, `arotherm_plus_basv3_discovery.yaml`, `arotherm_pro7_discovery.yaml`, `geniaset_bass3_discovery.yaml`, `saunier_duval_f34_issue129_discovery.yaml`) and plain `find` output (`basv_find.txt`, `v32_find.txt`, `flexocompact_find.txt`, `dumpvalues.yaml`).
- The fixture trust model and full inventory live in `docs/test-audit-rc3.md`. Classify every fixture as GOLDEN, REDUCED-FAITHFUL, SYNTHETIC, or LEGACY/UNKNOWN; never use a reduced or unknown-provenance fixture as the sole evidence for discovery, circuit ownership, or graph resolution.
- `tests/test_fixture_integrity.py` guards the golden captures: it fails if the issue #99 dumps lose the spurious `ctlv2` records or a discovery dump loses provenance metadata. Do not weaken it to accommodate a stripped fixture.
- `dumpvalues.yaml` records multi-field register field names and is the reference for `MULTI_FIELD_MAP` in `tests/fake_ebusd.py`. Keep the two in sync.
- Load fixtures in tests with `load_find_lines("community/<name>")` for `find` output and `load_discovery_dump("community/<name>")` for discovery-dump YAML; both live in `tests/fake_ebusd.py`. Discovery-dump YAML fixtures need `pyyaml` (installed in CI).
- Open GitHub issues may reference specific community dumps. When investigating an issue, load the matching fixture and confirm the register behavior on the discovered device graph before changing production code.
- New community captures should be added under `tests/fixtures/community/` as discovery-dump YAML (preferred, keeps metadata and `raw_find_lines`) with a fixture-load test, never as a separate `data-dump/` folder.
- **Fixtures are the correctness gate for community data.** A fixture-driven regression test replaces live ebusd verification for anything derived from user/upstream captures. Prefer this over asking for live access; only the owner's own hardware can ever be live-verified.
- **Do not hand-trim a capture to "relevant" records.** Stripping apparently
  unrelated entries can mask the bug: an issue #99 resolution regression only
  reproduces because the real dump still carries the stale alias records. Keep
  every raw `find` line the capture provides.
- A discovery dump can carry both pre- and post-definition `find` output. Use the
  post-definition lines (`load_find_lines(name, after=True)`) when a test asserts
  the effective runtime state after the integration's `define` pass, and the raw
  lines when it asserts the initial discovery state.
- A regression test for reported invalid values should assert both rejection
  (out-of-range/absurd decode becomes unavailable) and preservation (a plausible
  value stays available); reject only the specific field, never clamp or
  transform.

## Validation

`python tools/validate.py` runs everything CI runs (ruff, scoped format, `mypy --strict`, version, translation
rules, YAML, compileall, `git diff --check`, pytest) and, on Windows, compares failing tests with
`tools/known_env_failures.txt` so only new failures fail the run. Use `--quick` to skip pytest and `-k expr` to
narrow it. The individual commands below remain the reference.

Judge a run by its exit status, never by a piped `tail`: `validate.py ... | tail` returns the exit code of `tail`, and a
commit with failing tests went out that way (2026-10-29). Run `ruff check` before committing; long comment lines
(E501) failed four commits in a row.

Use the repository virtualenv: `.venv/bin/<tool>` on Linux/macOS, `.venv/Scripts/<tool>` on Windows. Create it with
`python -m venv .venv && .venv/Scripts/python -m pip install pytest pytest-asyncio pyyaml voluptuous ruff==0.16.4 mypy==1.15.0 types-cryptography paramiko`
(`paramiko` is only for `tools/deploy_ha.py`).

```bash
.venv/bin/ruff check .
.venv/bin/ruff format --check custom_components
.venv/bin/mypy --strict --follow-imports=skip custom_components/vaillant_ebus/backend
.venv/bin/pytest -q
python3 tools/version.py check
python3 -m compileall -f custom_components/vaillant_ebus/
```

- The line limit is 120 characters (`ruff` E501), comments included.
- Comments above functions follow two rules:
  - **Tests** (`tests/`): every test has an `# Intent:` and a `# Why:` comment above it.
  - **Code** (`custom_components/`, `tools/`): every function has a normal comment above it that says what it does and,
    when it is not obvious, why. Do not add `# Intent:` or `# Why:` labels to new code; existing ones may stay.
- `tools/known_env_failures.txt` is empty: the timer-resolution test that used to fail on Windows was removed in
  1.12.0. `.gitattributes` keeps `tests/fixtures/**` byte-exact (`-text`), so the fixture
  digests match without CRLF changes; `tests/test_search_upstream.py` needs `jq` and is skipped without it. A clone made
  before `.gitattributes` existed needs its fixtures re-checked out (delete the CRLF files, then `git checkout -- tests/fixtures`).
  Record the baseline before a change and compare; do not "fix" failures by editing fixtures.

## Evidence Before A Fix (lessons from 1.16.3)

1.16.3 announced a Trouble Codes fix (#264) that did not fix it and broke a working case (#267), while 1815 tests, a
review and an audit were green. These rules exist because of that.

- **Reproduce first, on the reported version and value.** The test must fail on the released code. If it passes
  before the fix, the problem is not reproduced: do not ship a guess, and do not count that test as proof.
- **Drive the real path.** A test for a value bug starts at the `find` line or the bus reply and ends at the entity
  (`find` line, discovery, `_usable_register_value`, registers, entity). A hand-filled `coordinator.data` or a mocked
  coordinator proves only the last step: the values in `test_fault_sensor.py` were dropped earlier and never arrived.
- **List every form a value can have before changing a rule.** For one register these differ per device and per
  definition: `-;-;-;-;-`, `-1`, `none`, `ERR: ...`, `no data stored`, a real code, and a code that clears. Search the
  fixtures for them. A value that means "nothing wrong" is data, not missing data.
- **Read the older behaviour too.** Compare what the last release showed for the same input. "Unknown" where it said
  "off" is a regression.
- **Search the captures you already have.** Before writing "no evidence" or asking a reporter for it, search all
  downloaded attachments and fixtures for the message id and the register name. schurl85 sent the heat output frame
  (#259) and was told it was missing.
- **Waiting for a reporter means not fixed.** Such an item is not listed under "Fixed" in the changelog and no reply
  says it is solved. Write what was changed and what is still open.
- **Mark claims in a plan** as proven (reproduced or decoded), reported, or hypothesis. Never write a cause as
  confirmed because a plan-check or a subagent agreed with it.
- **Look at every entity the release changes, before and after the deploy.** The smoke test tool checks dumps only. The
  owner's own Trouble Codes showed the 1.16.3 regression and nobody looked at it.
- **Read the whole entity diff of `tools/differential.py`** (`dump` both trees, compare the JSON: new, gone, on, off).
  The line output hid disappearing entities and lost re-reads in 1.16.4 that 1882 green tests did not show.
- **Check the inbox again right before the merge** (`tools/gh_inbox.py`); answers to questions asked earlier that day
  can change the scope.

## Release, Smoke Test And Deploy

Full procedure: [docs/release-process.md](docs/release-process.md) (release plan, versioning, HA smoke test,
deploy). Hard rules that always apply:

- One version in `pyproject.toml`, `manifest.json` and the top `CHANGELOG.md` heading (`tools/version.py`).
- Deploy only with `tools/deploy_ha.sh`; restart with HA-MCP `ha_restart`; never print or commit credentials.
- Every release candidate runs the discovery-dump smoke test on the owner's HA before it is called ready.
- Push the `vX.Y.Z` tag only after all PR checks are green. The release job also enforces this
  (`tools/release_gate.py`).
- Approvals do not carry over: deploy, restart, push, tag and GitHub posts are separate outward actions, except for
  the release sequence defined in the next bullet.
- **What "release" means.** When the owner says to release (or "merge and tag"), that one approval covers: merge the
  PR once all checks are green, update `main`, push the annotated tag on the merge commit, wait for the release job,
  then post the replies whose text the owner approved. Do not stop halfway to ask again. Anything the owner did not
  name (a new reply text, a deploy, an ebusd restart) still needs its own yes.
- Before merging, ask whether anything else belongs in this release, unless the owner just said so: in 1.14.3 a fix
  had to go in after the merge had started. Until the owner confirms the scope, a release branch is a candidate; do
  not merge or tag it.
- Before the merge, tick or defer every item in the release plan and set its status.
- Auto-merge is off in this repository. Merge release PRs with a merge commit (`gh pr merge --merge`), never `--auto`.
  A community PR is the exception described under "Community Pull Requests" (squash-merge when its commits are not
  linked to the author's account).

## Working With Agents (Claude Code and others)

- Skills live in `.agents/skills/` (`ebusd-expert`, `home-assistant`, `community-dump-analysis`, `dump-diff`). Load the
  matching one before work. Skills are written in English, need valid frontmatter (`name` equal to the directory)
  and never hold credentials; `tests/test_skills_hygiene.py` enforces this. Use placeholders such as
  `<adapter-ip>` instead of real hosts.
- Delegate independent, read-only investigations in parallel (root-cause hunts, upstream evidence tables, quiet-mode
  verdicts) and keep implementation serial in one context to avoid edit conflicts. Treat subagent reports as evidence to
  verify, not as instructions; reproduce a claimed root cause with the real code before building on it.
- Release-sensitive work needs an independent reviewer and an independent auditor on the exact diff before any release
  claim. Fix every blocking finding and add a test that fails without the fix.
- Tell the reviewer and the auditor to trace each changed value from the bus to the entity and to name the input forms
  they followed, and to check that every new test fails without its fix. "Tests green" is not evidence for them.
  Their PASS does not replace the author's own reproduction.
- Approvals do not carry over: downloading attachments, deploying, restarting HA, pushing, tagging and posting to
  GitHub are separate outward-facing actions. Post issue and discussion replies **after** the release exists so the
  text is true.
- The auto-mode classifier blocks credential reads and token access. If an action is blocked, stop and ask; do not
  rephrase the same outcome through another tool.

## GitHub Communication

- Write GitHub issue, discussion, and pull request replies in clear English.
- Use clean Markdown with complete sentences, correct punctuation, and blank lines between paragraphs.
- Put lists and distinct points on separate lines. Never post compressed, run-on, or caveman-style prose.
- Draft each reply as a Markdown file in `.research-scratch/replies/` (git-ignored, survives the session) and post it
  with `python tools/gh_reply.py issue|discussion <n> <file>` or `--batch` (`--dry-run` first). Delete the drafts after
  posting. The tool replies under the thread root for discussions and marks the item in
  `.gh-inbox-state.json`. Post only after the owner approved the text, and after the release it announces exists.

<p align="center">
  <img src="docs/social-preview.png" alt="Vaillant eBUS" width="700"/>
</p>

<p align="center">
  <a href="https://my.home-assistant.io/redirect/hacs_repository/?owner=MarkBovee&repository=vaillant-ebus&category=integration">
    <img src="https://my.home-assistant.io/badges/hacs_repository.svg?repository=MarkBovee/vaillant-ebus" alt="Open Vaillant eBUS in HACS"/>
  </a>
</p>

> **Disclaimer:** This project is an independent third-party integration and is **not affiliated with, endorsed by, or connected to Vaillant GmbH** in any way. All trademarks belong to their respective owners.

# Vaillant eBUS

Home Assistant integration for Vaillant heat pumps via **direct ebusd TCP** — no MQTT, no cloud.

Reads & writes 350+ eBUS registers from your heat pump, heating controller, and DHW system. Fully local, no internet required.

A **1-on-1 replacement for the mypyllant API integration** — climate entities (quick veto, away mode via calendar), water_heater entities (DHW boost, temp control), room humidity, and all sensors, fully local without cloud dependency.

## Architecture

```mermaid
graph LR
    HP[Vaillant Heat Pump eBUS two-wire]
    C6[C6 eBUS Adapter TCP enhanced mode 192.168.x.x:9999]
    E[ebusd Addon :8888]
    I[Vaillant eBUS Integration in Home Assistant]

    HP --- C6
    C6 -- eBUS data over TCP --> E
    E -- localhost:8888 --> I
```

The C6 adapter converts the eBUS two-wire signal to TCP. ebusd runs as a Home Assistant addon and decodes the eBUS data. The integration connects to ebusd (inside Home Assistant, port 8888) — it never connects to the C6 adapter directly.

**Important:** When adding the integration, point it to **Home Assistant's own address** (or `localhost`), not the C6 adapter's IP. Port is always `8888` (ebusd's TCP API), never `9999` (C6 adapter port).

### Service architecture

The integration separates transport, discovery, register semantics, and Home Assistant entity creation:

```mermaid
graph TD
  HA[Home Assistant]
  C[VaillantCoordinator lifecycle polling cache]
  E[EbusService TCP transport ebusd commands]
  D[DiscoveryService find output to DeviceGraph]
  F[EntityFactoryService DeviceGraph to entities]
  P[HA platform modules sensor number climate etc]
  B[ebusd TCP API port 8888]

  HA --> C
  C --> E
  C --> D
  C --> F
  E <--> B
  D --> E
  F --> P
```

| Service | Responsibility |
|---------|----------------|
| `VaillantCoordinator` | Orchestrates the connection lifecycle, runtime definitions, discovery, polling, cache, and entity refreshes. |
| `EbusService` | Maintains the asyncio TCP connection and executes raw ebusd commands such as `find`, `read`, `write`, and `define`. |
| `DiscoveryService` | Parses `find` output, filters unsupported data, and builds the discovered `DeviceGraph`. |
| `EntityFactoryService` | Converts the discovered graph plus `REGISTER_MAP` metadata into Home Assistant entity descriptions. |
| HA platform modules | Turn entity descriptions into native `sensor`, `number`, `select`, `switch`, `climate`, `water_heater`, `calendar`, and `datetime` entities. |

The normal data flow is: connect to ebusd, discover the device graph, define any runtime-only registers, rediscover their values, generate entity descriptions, and then poll/read registers through the coordinator. Entity existence comes from discovery; `REGISTER_MAP` supplies metadata and defaults rather than a hardcoded device inventory.

## Features

- Drop-in replacement for mypyllant API integration — same entities, no cloud
- Direct TCP connection to ebusd — zero MQTT setup required
- Dynamically discovers available circuits and registers on connect
- Generates native Home Assistant entities for sensors, controls, climate, water heating, calendars, and dates
- Climate entities with quick veto and away mode (calendar-based scheduling) — one thermostat and flow-temperature-range per discovered heating zone on multi-zone systems
- **Cooling control** — read and write the manual cooling period ("cool until [date]") via the climate COOL mode and dedicated datetime entities
- Water heater entities with DHW boost and temperature control
- Weekly time programs as calendars and through `vaillant_ebus.read_time_program` / `write_time_program`. On a BASS3 (SW0708) a heating or cooling day holds up to 12 slots; cooling and hot water each have one target temperature for the whole program, so changing it changes every day. A VRT 350 shows its three programs; only the heating program on software 0109 (hardware 7102) can be changed
- Read & write any register via HA services (`vaillant_ebus.read_parameter`, `vaillant_ebus.write_parameter`)
- Custom registers via `--enabledefine` (e.g. room humidity, manual cooling dates)
- YAML overrides for entity metadata (names, icons, units)

## Prerequisites

- Home Assistant 2026.3+ (the first release that runs on Python 3.14, which this integration needs)
- C6 eBUS adapter connected to your Vaillant heat pump (the C4 and C5 adapters work too; the steps below name the C6)
- ebusd running as HA addon

Known compatible heat pumps: aroTHERM, aroTHERM plus, VWL series. Other Vaillant models with eBUS should work too — the integration auto-discovers whatever registers the heat pump exposes.

## Step 1: Configure the C6 eBUS adapter

The C6 adapter bridges your heat pump's eBUS to your LAN.

1. Connect the C6 adapter to a PC using **USB-C**.
2. Configure the adapter:
   - Set it to **WiFi mode** and connect it to your home network.
   - Assign a **fixed IP address** in your router (DHCP reservation).
3. Disconnect from PC and connect the C6 adapter to the **Vaillant heat pump**.
4. Switch the adapter to **TCP enhanced mode**.

The adapter is ready when it has a fixed IP on your LAN (e.g. `192.168.86.24`).

## Step 2: Install ebusd

1. Go to **Settings → Add-ons → Add-on store**
2. Click the **three-dot menu → Repositories**, add: `https://github.com/LukasGrebe/ha-addons/` (HA wrapper for [john30/ebusd](https://github.com/john30/ebusd))
3. **Install ebusd** from the addon store
4. Go to **Configuration** and set:

```yaml
network_device: ens:192.168.x.x
seed_mqtt_cfg: false
commandline_options:
  - "--accesslevel=*"
  - "--scanconfig=full"
  - "--port=8888"
  - "--enabledefine"
```

Replace `192.168.x.x` with your C6 adapter's fixed IP.

<img width="1011" height="837" alt="image" src="https://github.com/user-attachments/assets/80729dba-77fd-4b01-bece-557959c46810" />

| Setting | Purpose |
|---------|---------|
| `network_device` | C6 adapter in TCP enhanced mode: `ens:<ip>:<port>` |
| `seed_mqtt_cfg: false` | Disable MQTT — not needed |
| `--accesslevel=*` | Full read/write access to all registers |
| `--port=8888` | Raw TCP command port — this integration connects to this |
| `--enabledefine` | Allows runtime register creation (needed for room humidity) |

It is not needed to add `--mqttjson`, `--mqttint`, or `--configpath`. Since we don't use MQTT.

5. **Start** the addon and wait until it shows **"running"** in the addon dashboard
6. **Verify** — open the addon log. You should see:

```
ebusd 26.1.26.1 started with broadcast scan on device:
192.168.x.x, TCP, enhanced

bus started with own address 31/36
signal acquired
```

This confirms ebusd is talking to the C6 adapter and has acquired the eBUS signal.

If you see `ERR: element not found` for some registers, that is normal — your hardware just doesn't support them. If you see **no signal acquired**, check:
- The C6 adapter is powered and connected to the heat pump.
- The C6 adapter is in TCP enhanced mode.
- The IP and port in `network_device` are correct.

## Step 3: Install this integration

### HACS (recommended)

Vaillant eBUS is in the default HACS catalog. You don't need to add a repository.

1. Open **HACS** and search for **Vaillant eBUS**. You can also use the button above to open it directly.
2. Select it, click **Download**, and restart Home Assistant when HACS asks.

If your HACS doesn't find it yet, add it as a custom repository instead:

1. Go to **HACS → three-dot menu → Custom repositories**.
2. Enter `https://github.com/MarkBovee/vaillant-ebus` as an **Integration**, click **Add**, then download
   **Vaillant eBUS** and restart Home Assistant.

### Manual

1. Copy `custom_components/vaillant_ebus/` to your HA `config/custom_components/vaillant_ebus/`
2. Restart HA

## Step 4: Add the integration

1. Go to **Settings → Devices & Services → Add Integration**
2. Search for **"Vaillant eBUS"**
3. The integration tries to discover ebusd automatically on `core-ebusd`, `localhost`, `127.0.0.1`, and `homeassistant.local`. If it succeeds, no further input is needed.
4. If auto-discovery fails, enter the ebusd host and port manually:
   - **Host**: Home Assistant's own IP address (or `localhost`)
   - **Port**: `8888` (ebusd TCP API, not the C6 adapter port)
   - Do **not** enter the C6 adapter's IP. The integration talks to ebusd inside HA, not to the adapter.
5. Devices appear within 30 seconds.

### Discovered devices

Devices depend on the hardware and the registers exposed by ebusd. Common logical circuits include:

| Circuit | Description |
|---------|-------------|
| `hmu` | Heat pump telemetry and energy data |
| `ctlv2` | Heating controller registers |
| `z1` | Zone 1 entities derived from controller registers |
| `dhw` | Domestic hot water entities when exposed by discovery |

### YAML entity overrides

Create `config/vaillant_ebus/entities.yaml` to override auto-detected metadata:

```yaml
ctlv2.HwcTempDesired:
  friendly_name: "DHW Target Temperature"
  icon: "mdi:water-thermometer"
  unit: "°C"
  device_class: "temperature"
```

Available override keys: `friendly_name`, `icon`, `unit`, `device_class`, `entity_category`, `entity_type`, `enabled`, `writable`, `min`, `max`, `step`, `options`, `divisor`.

`divisor` divides the reported numeric value (a report of `1.1` becomes `1.1 / divisor`).
It corrects a register whose local ebusd definition already scales a counter, e.g.
a `*ElecConsDay` counter documented in Wh but reported in kWh — use `divisor: 0.001`
so a `1.1` reading displays as `1100`. The unit stays as declared.

Things to know when you write overrides:

- Use the circuit name that ebusd reports on your bus. The same controller is `ctlv3` with the standard ebusd
  configuration and `ctlv2` when a local configuration renames it, so the key is `ctlv3.Z2OpMode` in one setup and
  `ctlv2.Z2OpMode` in the other. Changing the ebusd configuration also changes the entity unique IDs, which creates
  duplicate `_2` entities until the old ones are removed.
- A changed `options` list for an entity that already exists only takes effect after a full Home Assistant restart.
  Reloading the integration or calling `vaillant_ebus.rediscover` is not enough.
- The `Yield` sensors of the heat pump report the environmental yield (the heat taken from the air or ground). The
  heat that was produced is the yield plus the electricity used, so a COP that you calculate as yield divided by
  electricity comes out about 1 too low.
- When you change a heating circuit setting in the myVAILLANT app, the internet gateway writes all circuit settings
  from its own copy. This can silently undo values that you wrote through this integration.

## Services

| Service | Description |
|---------|-------------|
| `vaillant_ebus.read_parameter` | Read a register by circuit and name |
| `vaillant_ebus.write_parameter` | Write a value with read-after-write verification |
| `vaillant_ebus.refresh` | Force re-read all active registers |
| `vaillant_ebus.rediscover` | Re-run entity discovery (finds new registers) |
| `vaillant_ebus.export_discovery_dump` | Export full register dump to YAML for troubleshooting |

### Export Discovery Dump

Generates a complete register dump for troubleshooting hardware-specific issues (new models, unknown registers, weird values):

1. In HA, go to **Settings → Tools → Actions** (in older HA versions: **Developer Tools → Services**)
2. Select **`vaillant_ebus.export_discovery_dump`** (no fields needed)
3. Click **Perform action** (in older HA versions: **Call Service**)
4. Check the persistent notification for the file path (e.g. `/config/vaillant_ebus/discovery_dump_2026-07-26_143000.yaml`)
5. Retrieve the file via **SMB** or **HA Samba addon** from `/config/vaillant_ebus/`
6. Review the file for sensitive info before sharing, then attach to a GitHub issue or discussion

The dump includes every register from `find` plus `REGISTER_MAP` entries, sorted by circuit then name. Sensitive fields (serial numbers, installer codes) are redacted automatically. Disabled-by-default registers are included with a `disabled: true` annotation.

## Updating

HACS notifies you when a new release is available. To update:

1. Go to **HACS → Integrations → Vaillant eBUS**
2. Click **"Update"** (if available)
3. **Restart HA**

## Troubleshooting

See [docs/troubleshooting.md](docs/troubleshooting.md).

## Community & support

[GitHub Discussions](https://github.com/MarkBovee/vaillant-ebus/discussions) is the place for questions, discoveries, and feedback.

| Category | When to use |
|----------|-------------|
| Q&A | Setup help, "will this work with my model" questions |
| Data Reports | Share register dumps, telemetry exports, and data findings from any Vaillant model |
| Comparisons & Feedback | Compare with myVaillant, mypyllant, ebusd MQTT; workflow feedback |
| Ideas | Feature requests that aren't formal issues yet |
| Announcements | Release notes and breaking changes (maintainer only) |

**Bugs & crashes** → [GitHub Issues](https://github.com/MarkBovee/vaillant-ebus/issues)

## License

Apache 2.0

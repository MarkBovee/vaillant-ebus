# Troubleshooting

## Integration won't connect

Verify ebusd is running and TCP port 8888 is open:

```bash
echo 'i' | nc <ebusd-host> 8888
# Expected: "version: ebusd 26.x.x.x"
```

If that fails:

- Check ebusd addon is started in **Settings → Add-ons → ebusd**
- Verify `--port=8888` is in `commandline_options`
- Ensure no firewall blocks port 8888 on the HA server
- For addon-only setups (ebusd on same host), use `127.0.0.1` as the host

## Entities show "unavailable"

The coordinator lost connection to ebusd. Auto-reconnect retries with backoff (1s–60s).

If it persists:

- Restart the ebusd addon
- Check the eBUS adapter (network cable, power to the adapter)
- Verify ebusd logs for errors: **Settings → Add-ons → ebusd → Logs**

## Leftover entities after an update or a changed setup

Home Assistant keeps the entities of a zone or register that the integration no longer provides. They stay as
"unavailable" and the entity list can grow with entries that never get a value.

About fifteen minutes after start the integration looks for them. When it finds any, and ebusd has finished scanning the
bus, **Settings → System → Repairs** shows "Stale Vaillant eBUS entities". While ebusd is still scanning, the repair is
removed again and comes back after the scan. An entity whose register ebusd still lists, but without a value (as after
an ebusd restart), is never offered. The same list is available under **Settings → Devices & services → Vaillant eBUS →
Configure → Purge Stale Entities**. The first screen lists the stale entities, the entities without data and the empty
devices, with one tick box per group: remove all stale entities, switch off all entities without data, remove all empty
devices. Nothing is ticked by default. To keep some of a group, also tick **Let me choose per item**: the next screen
has the ticked groups already selected, so you only take out what you want to keep. A missing entity or device might
still be in use, so check the list before submitting. Devices that become empty after entity removal are not removed
automatically.

Customized entities and possibly active zone entities are never part of a tick box. When there are any, the second
screen opens so you can select them one by one; otherwise customized entities are kept. Removing an entity also removes
its registry settings, including names, labels and Assist settings. The cleanup refuses to run while the bus is
scanning, or if a selected item changes after the preview.

The same repair also lists enabled entities that have no data and that a new installation would not switch on, for
example sensors for hardware you do not have (storage temperatures, solar yield) and service or test registers. Older
releases created them as enabled, and Home Assistant never changes an enabled entity by itself. You can select which
ones to switch off; they are not deleted, and each one switches on again by itself when its register returns a value.
Home Assistant then reloads the integration once, about 30 seconds after the last entity was switched on.
Sensors that only fill when the myVAILLANT gateway sends a frame (compressor and heater counters, power consumption)
are never offered. A sensor you switched on yourself that is not one of those, and that has no data, is still listed:
select only the ones you want to switch off.

Zones that the controller reports as `inactive` (heating circuits 2 and 3 on many systems) get no entities at all. The
`Circuit Type` sensor of such a circuit is on the controller device. If your system does use that zone, set
`enabled: true` for its registers in `entities.yaml`.

## Electricity totals only grow in steps of 1 kWh

On some heat pumps the "Heating / DHW / Cooling Electricity Total" sensors move in steps of 1000 Wh. The heat pump
itself reports whole kilowatt hours there; other units report finer values. The integration shows what ebusd gives and
does not round or invent decimals.

The "Heating / DHW / Cooling Electricity Today" sensors usually count in finer steps and reset every day. All three can be
added to the Energy dashboard: pick them as the electricity source, and Home Assistant adds up the days. The totals stay
useful as a long-term check against your meter.

## All heat pump registers show "unavailable" or "no data stored"

This is normal when the compressor is idle — summer mode, no heating or DHW demand. Registers that depend on the compressor (energy counters, flow temperatures, COP) only return data during active cycles.

They become available automatically when the heat pump starts a heating, DHW, or cooling cycle.

## A register is "ERR: element not found"

The register exists in the CSV definition files but is not supported by your specific hardware. Different firmware versions support different register sets. This is expected — the integration won't create an entity for registers that error.

## Entity type is wrong (sensor vs binary_sensor vs number)

The integration auto-classifies registers based on their value format:

- Numeric values ≥ 0 → `sensor`
- "0" or "1" → `binary_sensor` (heuristic — sometimes wrong)
- Discrete options → `select`
- Known writable registers → `number`

If the classification is wrong, override it in `config/vaillant_ebus/entities.yaml`:

```yaml
hmu.SomeCounter:
  entity_type: "sensor"
```

Then reload the integration: **Settings → Devices & Services → Vaillant eBUS → Reload**.

## Duplicate entities after reconnect

If the integration is reloaded while registers are idle (value "0"), a new entity may be created with a different type than the original. After restarting HA the duplicates are cleaned up.

To clean manually:

1. Go to **Settings → Devices & Services → Entities**
2. Enable "Show disabled entities"
3. Remove the duplicate entries
4. Restart HA

## Register write fails

- Verify `--accesslevel=*` is set in ebusd commandline_options
- Some registers are read-only by hardware design (eBUS spec limitation)
- The integration returns a clear error message with the ebusd response
- The integration verifies writes against the bus, not ebusd's cache. To check
  whether the controller actually applied a value, use `ebusctl read -f -c
  <circuit> <name>` — the `-f` forces a real bus read. A plain `read` can
  return the just-written value from ebusd's cache and hide that the controller
  reverted it (see `docs/developer.md` "ebusd read-back semantics").

## HMUX0 heat pump variants (aroTHERM VWL 55/8.2 etc.)

Some aroTHERM heat pumps scan as `HMUX0` (e.g. `MF=Vaillant;ID=HMUX0;SW=0303;HW=0504`).
For `HMUX0;SW=0303;HW=0504`, version 1.8.0-rc2 recognizes the scan even when ebusd has no matching CSV and defines the community-evidenced, fixture-backed telemetry registers: `RunDataReturnTemp`, heating/DHW `Yield*`, heating/DHW `Cop*`, and the shared b516 heating/DHW/cooling electrical-consumption statistics. No `08.hmux0.csv -> 08.hmu.csv` symlink is needed for this supported set.

Remove the old symlink before restarting the ebusd addon. Then restart Home Assistant or reload the integration so it rediscovers the heat pump. Do not copy the generic `08.hmu.csv`: several of its register layouts return `(ERR: invalid position ...)` on HMUX0 HW0504 and are intentionally not enabled by the integration.

This does not provide the complete generic HMU register catalog. Additional HMUX0 registers need their own hardware-specific layout evidence before they can be added safely.

## Domestic Hot Water shows "unknown"

On a `HMUX0` + `CTLV3` installation the DHW registers live on the `ctlv3` controller while the heat-pump telemetry lives on `hmux0`. Older releases could resolve the controller to a leftover `ctlv2` probe circuit, so the water-heater entity read no value and showed "unknown" even though `ctlv3.HwcOpMode` was valid.

v1.8.0-rc2 makes controller resolution prefer the circuit that actually owns the control/DHW registers. After upgrading, the `Domestic Hot Water` entity reads its state, temperature, target, and away values from `ctlv3`. The away/holiday date fields use `01.01.2015` and `01.01.2019` as unset markers; these now show as "not away" instead of "unknown", consistent with the DHW away switch.


## Need more help

Enable debug logging in `config/configuration.yaml`:

```yaml
logger:
  default: info
  logs:
    custom_components.vaillant_ebus: debug
```

Check the logs at **Settings → System → Logs** and look for `custom_components.vaillant_ebus` entries.

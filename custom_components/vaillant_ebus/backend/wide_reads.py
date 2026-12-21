"""Counters that ebusd's own HMU configuration decodes too narrow, and the one-off reads that decode them in full.

Issue #303: ebusd's `08.hmu.csv` decodes the B51A totals `YieldHc` (`05ff3210`) and `TotalEnergyUsage` (`05ff324d`)
as `UIN` (2 bytes), while the reply carries a 4-byte `ULG`. The reporter's frame `5b020100` is 66139 kWh as ULG and
603 as UIN, so the heating yield wrapped at 65536 kWh (upstream john30/ebusd-configuration#703). The owner's HMU00
SW0522 answers the same layout (`read -def`, 2026-12-21: `96 5a 00 00` = 23190, `5d 20 00 00` for TotalEnergyUsage).

The integration never changes ebusd's message: it reads these keys with a temporary `read -def` in ULG and shows that
value under the native key (same entity, same unique id). Every `find` line of a mapped key is rewritten to the last
full value, or to `no data stored`, so ebusd's truncated number never reaches an entity.

Pure module: no I/O and no Home Assistant imports.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from .models import DeviceGraph, is_ebusd_error_value

# The exact circuit and scan type the wide layout is evidenced on: HMU00 SW0308 (#303), SW0522 (owner), SW0607 (plan).
WIDE_READ_CIRCUIT = "hmu"
WIDE_READ_SCAN_TYPE = "HMU00"
# Register name, B51A data id, unit: a 4-byte ULG after the 3 bytes the reply starts with.
WIDE_READ_ROWS: tuple[tuple[str, str, str], ...] = (
    ("YieldHc", "05ff3210", "kWh"),
    ("TotalEnergyUsage", "05ff324d", "kWh"),
)
NO_DATA = "no data stored"


# The bus address of a node from its scan row key (`scan.08` -> `08`), or None without one.
def _scan_address(scan_address: str) -> str | None:
    address = scan_address.casefold().removeprefix("scan.")
    return address if len(address) == 2 and all(character in "0123456789abcdef" for character in address) else None


# The `read -def` definitions of the mapped keys on this bus (`hmu.YieldHc` -> definition). Only the exact `hmu`
# circuit with an HMU00 scan row at its address qualifies, and only keys ebusd lists itself; the integration never
# defines these names, so `find` listing them is ebusd's own message.
def build_wide_reads(graph: DeviceGraph | None) -> dict[str, str]:
    if graph is None:
        return {}
    node = next((node for key, node in graph.nodes.items() if key.casefold() == WIDE_READ_CIRCUIT), None)
    if node is None:
        return {}
    address = _scan_address(node.scan_address)
    if address is None or not any(
        row.complete
        and row.scan_type.upper() == WIDE_READ_SCAN_TYPE
        and row.address.casefold() == node.scan_address.casefold()
        for row in graph.scan_identities
    ):
        return {}
    listed = {key.casefold() for key in (*graph.raw_registers, *graph.placeholder_registers, *graph.error_registers)}
    reads: dict[str, str] = {}
    for name, data_id, unit in WIDE_READ_ROWS:
        key = f"{node.circuit}.{name}"
        if key.casefold() in listed:
            reads[key] = (
                f"r,{node.circuit},{name},{name},31,{address},B51A,{data_id},value,,IGN:3,,,,value,,ULG,,{unit},"
            )
    return reads


# The key (`circuit.name`) of a find line, or None for a line without one.
def _line_key(line: str) -> str | None:
    left, separator, _ = line.partition("=")
    parts = left.split()
    if not separator or len(parts) != 2:
        return None
    return f"{parts[0]}.{parts[1]}"


# Rewrite the find lines of the mapped keys: the last full value, else `no data stored`. An ebusd error stays as it
# is while no full value exists, so the error gate still sees it.
def overlay_find_lines(lines: Sequence[str], mapped: Mapping[str, str], values: Mapping[str, str]) -> list[str]:
    mapped_folds = {key.casefold() for key in mapped}
    rewritten: list[str] = []
    for line in lines:
        key = _line_key(line)
        if key is None or key.casefold() not in mapped_folds:
            rewritten.append(line)
            continue
        value = values.get(key.casefold())
        native = line.partition("=")[2].strip()
        if value is None and is_ebusd_error_value(native):
            rewritten.append(line)
            continue
        circuit, name = key.split(".", 1)
        rewritten.append(f"{circuit} {name} = {value if value is not None else NO_DATA}")
    return rewritten


# True when ebusd refuses `read -def` itself, the one answer after which the native value is used instead. Without
# `--enabledefine` ebusd answers `ERR: option not enabled` to `read -def` and `ERR: command not enabled` to
# `define` (ebusd `mainloop.cpp`).
def is_command_not_enabled(raw: str | None) -> bool:
    if not isinstance(raw, str):
        return False
    answer = raw.strip().casefold()
    return answer.startswith("err:") and answer.endswith("not enabled")

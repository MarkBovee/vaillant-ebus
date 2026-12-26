"""Heat pump installer settings (display D-codes) that may be written, with their evidence and limits.

Pure: the write path, the runtime definitions and the entity factory all ask this module, so a setting is only
offered, defined and written where a write was tested.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .hardware_profiles import HMU00_INSTALLER, HardwareProfile, profile_owner
from .models import DeviceGraph


@dataclass(frozen=True)
class WritableSetting:
    """One writable setting: its write telegram, the limits the device reports, and the tested hardware."""

    name: str
    write_id: str
    field: str
    minimum: int
    maximum: int
    step: int
    profile: HardwareProfile
    label: str
    unit: str
    icon: str
    # What a value means to a person: (lowest value it applies to, text), from the highest value down.
    meanings: tuple[tuple[int, str], ...]


# D.230 is the heat shortage (degree minutes, negative) at which the compressor starts; it stops near 0. A larger
# shortage means a longer wait and a longer run. The texts only rank the values, they promise no number of starts.
D230_MEANINGS = (
    (-40, "short runs, more starts"),
    (-75, "balanced"),
    (-100, "long runs, fewer starts"),
)

# D.230, compressor start heating. The read answer carries its own limits (`ff0225 c4ff 9cff e2ff 05`: writable flag
# 02, -60, minimum -100, maximum -30, step 5). Written with `B51A 06ff341e` on the owner's unit on 2026-12-01: -60
# (unchanged) and -100, both `done` and read back. The write base is upstream PR john30/ebusd-configuration #660.
# Other firmwares report other limits (-120 on one unit in #660 research), so no other profile is listed.
WRITABLE_SETTINGS: tuple[WritableSetting, ...] = (
    WritableSetting(
        "CompressorStartHeating",
        "06ff341e",
        "value,,SIN,,°min,",
        -100,
        -30,
        5,
        HMU00_INSTALLER,
        "Compressor Run Length (D.230)",
        "°min",
        "mdi:heat-pump",
        D230_MEANINGS,
    ),
)
WRITABLE_SETTING_NAMES = frozenset(setting.name.casefold() for setting in WRITABLE_SETTINGS)


# The writable setting behind a register on a discovered circuit, or None when the hardware has no tested write.
def writable_setting(graph: DeviceGraph | None, circuit: str | None, name: str) -> WritableSetting | None:
    if circuit is None:
        return None
    for setting in WRITABLE_SETTINGS:
        if setting.name.casefold() != name.casefold():
            continue
        owner = profile_owner(graph, setting.profile)
        if owner is not None and owner.casefold() == circuit.casefold():
            return setting
    return None


# Runtime `w` definitions for the settings whose owner is on the bus. Each is the write twin of the read definition.
def writable_setting_definitions(graph: DeviceGraph | None) -> list[str]:
    definitions: list[str] = []
    for setting in WRITABLE_SETTINGS:
        owner = profile_owner(graph, setting.profile)
        if owner is not None:
            definitions.append(f"w,{owner},{setting.name},{setting.name},31,08,B51A,{setting.write_id},{setting.field}")
    return definitions


# The text to send for a requested value, or None when the device would not accept it: not a number, outside its
# limits, or off its step. Integer text, because the field is an integer on the bus.
def setting_write_text(setting: WritableSetting, raw: str) -> str | None:
    try:
        value = float(raw)
    except ValueError:
        return None
    if not math.isfinite(value) or value != int(value):
        return None
    number = int(value)
    if not setting.minimum <= number <= setting.maximum or (number - setting.minimum) % setting.step:
        return None
    return str(number)


# The choices for a setting: raw value to the text people see, in the order of the list. The raw number stays in the
# text, because it is what the heat pump's own display shows.
def setting_labels(setting: WritableSetting) -> dict[str, str]:
    labels: dict[str, str] = {}
    for value in range(setting.maximum, setting.minimum - 1, -setting.step):
        meaning = next(text for lowest, text in setting.meanings if value >= lowest)
        labels[str(value)] = f"{meaning} ({value} {setting.unit})"
    return labels

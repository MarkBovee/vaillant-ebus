"""Map the English device names to translation keys of the `device` section."""

from __future__ import annotations

import re

from .device_name_keys import DEVICE_NAMES

# The number of a zone or heating circuit device becomes the `{number}` placeholder.
_NUMBERED = re.compile(r"^(Zone|Heating Circuit) (\d+)$")


# Return the translation key and placeholders of an English device name, or None for a name without a translation.
def device_name_ref(name: str) -> tuple[str, dict[str, str]] | None:
    key = DEVICE_NAMES.get(name)
    if key is not None:
        return key, {}
    match = _NUMBERED.match(name)
    if match:
        key = DEVICE_NAMES.get(f"{match.group(1)} {{number}}")
        if key is not None:
            return key, {"number": match.group(2)}
    return None

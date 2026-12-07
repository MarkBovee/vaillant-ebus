"""Map the English entity names to translation keys.

The English `friendly_name` stays the source of truth. A name listed in `entity_name_keys` is shown through the
translation files; every other name (unmapped register, YAML override) is shown as it is.
"""

from __future__ import annotations

import re

from .entity_name_keys import ENTITY_NAMES

# A number inside a name becomes a placeholder: `(HC2)`, `(Z1)`, `Zone 3 ...` and `... Program 2`.
_NUMBERED_PARTS: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (re.compile(r"\(HC(\d+)\)"), "circuit", "(HC{circuit})"),
    (re.compile(r"\(Z(\d+)\)"), "zone", "(Z{zone})"),
    (re.compile(r"^Zone (\d+) "), "zone", "Zone {zone} "),
    (re.compile(r" Program (\d+)$"), "zone", " Program {zone}"),
)


# Return the translation key and placeholders of an English name for one platform, or None without a translation.
# An exact name wins; only then is the number of a circuit or zone turned into a placeholder.
def translation_ref(name: str, platform: str) -> tuple[str, dict[str, str]] | None:
    candidates: list[tuple[str, dict[str, str]]] = [(name, {})]
    for pattern, field, template in _NUMBERED_PARTS:
        match = pattern.search(name)
        if match:
            candidates.append((f"{name[: match.start()]}{template}{name[match.end() :]}", {field: match.group(1)}))
    for candidate, placeholders in candidates:
        entry = ENTITY_NAMES.get(candidate)
        if entry is not None and platform in entry[1]:
            return entry[0], placeholders
    return None

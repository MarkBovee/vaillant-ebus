"""Device identifiers per config entry (#273).

A device identifier is `(domain, "<entry_id>_<circuit>")`, so two ebusd systems with the same circuit names keep
separate devices. Every reader of a circuit name goes through this module. No Home Assistant imports.
"""

from __future__ import annotations

from typing import Any


# Return the identifier of a circuit's device for one config entry.
def device_identifier(domain: str, entry_id: str, circuit: str) -> tuple[str, str]:
    return (domain, f"{entry_id}_{circuit}")


# Return the circuit names a device carries for this config entry, casefolded. A bare identifier (left by a downgrade)
# or one of another entry yields nothing, so such a device counts as stale. The prefix is stripped before casefolding,
# because the entry id is compared as Home Assistant stores it.
def device_circuits(device: Any, domain: str, entry_id: str) -> set[str]:
    prefix = f"{entry_id}_"
    return {
        str(value)[len(prefix) :].casefold()
        for identifier_domain, value in device.identifiers
        if identifier_domain == domain and str(value).startswith(prefix)
    }

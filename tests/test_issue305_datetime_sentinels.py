"""Issue #305: the clock fields of `hmu.DateTime` without a radio signal are unknown, not a row of dashes."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from tests.test_sensor import _desc, _sensor


# Intent: an empty time or date field gives no sensor value, while the radio state next to it stays text.
# Why: the 1.19.0 smoke test showed `-:-:-` and `-.-.-` as values on a live HMU00.
@pytest.mark.parametrize(("raw", "expected"), [("-:-:-", None), ("-.-.-", None), ("nosignal", "nosignal")])
def test_issue305_empty_clock_fields_are_unknown(raw: str, expected: str | None) -> None:
    description = _desc()
    description.meta.unit = ""
    description.meta.device_class = ""
    description.meta.state_class = ""
    coordinator = MagicMock()
    coordinator.data = {"ebusd": {f"{description.circuit}.{description.name}.value": raw}}

    assert _sensor(coordinator, description).native_value == expected

"""Issue #273: the config flow shows the manual form when an entry exists, so a second ebusd can be added."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from tests.test_options_purge import CONFIG_FLOW


# Intent: A user-step flow whose discovery would find the first ebusd again; `entries` are the configured entries.
# Why: the tests in this file share it.
def _flow(entries: list[object]):
    flow = CONFIG_FLOW.VaillantConfigFlow()
    flow._discovered_host = None
    flow._discovered_port = None
    flow._discovered_info = None
    flow._async_current_entries = MagicMock(return_value=entries)
    flow._try_discover = AsyncMock(return_value=("127.0.0.1", 8888, "signal acquired"))
    flow.async_step_confirm = AsyncMock(return_value={"type": "form", "step_id": "confirm"})
    flow.async_show_form = MagicMock(side_effect=lambda **kwargs: {"type": "form", **kwargs})
    return flow


# Intent: with one entry configured, the user step skips discovery and shows the host/port form.
# Why: issue #273 - discovery found the configured ebusd again and aborted, so the form for a second ebusd never showed.
async def test_issue273_second_entry_gets_the_manual_form(monkeypatch) -> None:
    monkeypatch.setattr(CONFIG_FLOW, "_get_host_ip", AsyncMock(return_value="192.0.2.10"))
    flow = _flow([SimpleNamespace(entry_id="first")])

    result = await flow.async_step_user()

    flow._try_discover.assert_not_awaited()
    assert result["step_id"] == "user"


# Intent: without any entry the flow still discovers ebusd and goes to the confirm step.
# Why: the first setup keeps its automatic discovery.
async def test_issue273_first_entry_still_discovers(monkeypatch) -> None:
    monkeypatch.setattr(CONFIG_FLOW, "_get_host_ip", AsyncMock(return_value="192.0.2.10"))
    flow = _flow([])

    result = await flow.async_step_user()

    flow._try_discover.assert_awaited_once()
    assert result["step_id"] == "confirm"

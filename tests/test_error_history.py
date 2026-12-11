"""Tests for the indexed fault log `Errorhistory` (issue #291)."""

from __future__ import annotations

import asyncio
import sys
from dataclasses import replace
from unittest.mock import AsyncMock, MagicMock

from tests import _component_loader  # noqa: F401 — loads the shared modules once
from tests.fake_ebusd import load_find_lines

DISCOVERY = sys.modules["vaillant_ebus.backend.discovery_service"]
EBUS = sys.modules["vaillant_ebus.backend.ebus_service"]
REREAD = sys.modules["vaillant_ebus.backend.reread_plan"]

# BAI00 boiler + VRC 470: ebusd's cache held `bai Errorhistory = 9;1;-:-;-.-.-;76`, the oldest of ten entries.
VRC470_FIXTURE = "community/bai00_vrc470_2026-12-10_162249_discovery.yaml"


# Intent: build the real discovery graph from the captured `find` output.
# Why: the re-read tests must follow discovered hardware, not a hand-filled graph.
def _graph(fixture: str):
    return DISCOVERY.DiscoveryService.build_device_graph(load_find_lines(fixture))


# Intent: emulate one ebusd response through the real EbusService transport path.
# Why: the tests assert the forced-read command and the value formatting it returns.
def _service(answer: bytes):
    service = EBUS.EbusService(host="127.0.0.1", port=8888)
    service._reader = AsyncMock(spec=asyncio.StreamReader)
    service._reader.readline = AsyncMock(side_effect=[TimeoutError(), answer])
    service._writer = MagicMock(spec=asyncio.StreamWriter)
    return service


# Intent: the capture lists the fault log of the boiler and the controller, the boiler one at a cached old index.
# Why: the tests below rest on this capture; a stripped fixture would make them pass for the wrong reason.
def test_error_history_fixture_has_cached_oldest_entry() -> None:
    graph = _graph(VRC470_FIXTURE)

    assert graph.raw_registers["bai.Errorhistory"] == "9;1;-:-;-.-.-;76"
    assert graph.raw_registers["470.Errorhistory"] == "4;0;00:00;-.-.-;-"


# Intent: every fault-log read asks the bus for entry 0 and returns it with its index, like `find` lists it.
# Why: issue #291 - ebusd's cache ignores `-i`, so a cached read returned the last entry read (9, the oldest); the
# read answers without the index while `find` lists it in front, and two formats would make the entity flap.
async def test_error_history_read_is_forced_newest_entry() -> None:
    for kwargs in ({}, {"max_age": 15}, {"force": True}):
        service = _service(b"1;-:-;-.-.-;28\n")

        value = await service.read_register("bai", "Errorhistory", **kwargs)

        assert value == "0;1;-:-;-.-.-;28"
        assert service._writer.write.call_args.args[0] == b"read -f -c bai -i 0 Errorhistory\n"


# Intent: a no-data or error answer to the fault-log read stays a no-data answer.
# Why: a `0;` in front of `ERR: ...` or `no data stored` would turn a missing value into a fake log entry.
async def test_error_history_read_keeps_no_data_answers() -> None:
    for answer in (b"no data stored\n", b"ERR: element not found\n"):
        value = await _service(answer).read_register("bai", "Errorhistory")

        # The transport may hand an `ERR:` answer back as an error (None); either way it is never a log entry.
        assert value in (None, answer.decode().strip())


# Intent: only the exact `Errorhistory` name gets an index; ZENERION's `ErrorHistory` is read as before.
# Why: `84.zeo.csv` defines `ErrorHistory` as a plain message without a master index field.
async def test_error_history_index_only_for_exact_name() -> None:
    service = _service(b"3\n")

    value = await service.read_register("zeo", "ErrorHistory")

    assert value == "3"
    assert service._writer.write.call_args.args[0] == b"read -c zeo ErrorHistory\n"


# Intent: the fault log of each device is re-read on the 15-minute interval, not on every poll or energy poll.
# Why: issue #291 - nothing read it, so the entity never showed a new fault; it changes only when a fault happens.
def test_error_history_reread_on_placeholder_interval() -> None:
    graph = _graph(VRC470_FIXTURE)
    expected = {("bai", "Errorhistory"), ("470", "Errorhistory")}

    slow = set(REREAD.plan_rereads(graph, {}, include_energy=True, include_placeholders=True))
    fast = set(REREAD.plan_rereads(graph, {}, include_energy=True, include_placeholders=False))

    assert expected <= slow
    assert not expected & fast


# Intent: a device without the fault log, or with ZENERION's differently named message, gets no fault-log read.
# Why: the rule nominates only discovered `Errorhistory` registers and must never invent a read for absent hardware.
def test_error_history_reread_absent_without_register() -> None:
    graph = _graph(VRC470_FIXTURE)
    renamed = {
        (f"{key.partition('.')[0]}.ErrorHistory" if key.endswith(".Errorhistory") else key): value
        for key, value in graph.raw_registers.items()
    }
    graph = replace(
        graph,
        raw_registers=renamed,
        placeholder_registers={key for key in graph.placeholder_registers if not key.endswith(".Errorhistory")},
    )

    reads = REREAD.plan_rereads(graph, {}, include_energy=True, include_placeholders=True)

    assert not [read for read in reads if read[1].casefold() == "errorhistory"]

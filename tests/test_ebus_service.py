"""Unit tests for EbusService."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from tests import _component_loader  # noqa: F401 — loads the shared modules once
from tests.fake_ebusd import FakeEbusdServer, load_find_lines

EBUS = sys.modules["vaillant_ebus.backend.ebus_service"]

# Intent: fake-server integration tests use a short quiet interval because each response is sent as one burst.
# Why: a real one-second silence timeout per fake `find`/`info` call adds no coverage and needlessly slows the suite.
EBUS.MULTILINE_RESPONSE_TIMEOUT = 0.01

EbusService = EBUS.EbusService
SendResult = EBUS.SendResult
WriteResult = EBUS.WriteResult


# Build a mocked service with fake reader/writer for isolated tests
def _service() -> EbusService:
    s = EbusService(host="127.0.0.1", port=8888)
    s._reader = AsyncMock(spec=asyncio.StreamReader)
    s._writer = MagicMock(spec=asyncio.StreamWriter)
    return s


# Intent: expose the active peer address for per-daemon dump serialization.
# Why: a connected socket identifies its actual ebusd endpoint more reliably than a configured alias.
def test_connected_endpoint_uses_tcp_peername() -> None:
    service = EbusService("ebusd.local", 8888)
    writer = MagicMock()
    writer.get_extra_info = MagicMock(return_value=("192.0.2.10", 8888))
    service._writer = writer

    assert service.connected_endpoint == ("192.0.2.10", 8888)


# =============================================================================
# Approach A — Mocked TCP socket tests
# =============================================================================


# send_command: single-line response returned as SendResult
# Intent: send_command drains stale socket data, sends the command once, and returns the response line with no error.
# Why: the drain-write-read sequence is the transport contract every register operation depends on.
async def test_send_command_success() -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), b"Standby\n"])
    result = await s.send_command("state")
    assert result.data == "Standby"
    assert result.error is None
    s._writer.write.assert_called_once()
    s._writer.drain.assert_called_once()


# send_command: not connected returns not_connected error
# Intent: send_command on a service with no writer or reader returns error not_connected and empty data.
# Why: callers must get a typed failure instead of an exception when ebusd is down.
async def test_send_command_not_connected() -> None:
    s = EbusService(host="127.0.0.1", port=8888)
    result = await s.send_command("state")
    assert result.data == ""
    assert result.error == "not_connected"


# send_command: read timeout returns timeout error
# Intent: a read that times out returns a SendResult with error timeout.
# Why: distinguishes a slow ebusd from a closed connection so callers can decide to reconnect.
async def test_send_command_timeout() -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), TimeoutError()])
    result = await s.send_command("state")
    assert result.data == ""
    assert result.error == "timeout"
    assert s.is_connected is False


# send_command: empty response (connection closed) returns error
# Intent: an empty read line returns error connection_closed.
# Why: signals the peer dropped the socket so the integration can reconnect instead of hanging.
async def test_send_command_connection_closed() -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), b""])
    result = await s.send_command("state")
    assert result.data == ""
    assert result.error == "connection_closed"
    assert s.is_connected is False


# Intent: socket write/drain failures clear the stale writer and return a transport error.
# Why: a TCP peer can reset the connection before the next response line is read.
@pytest.mark.parametrize("operation", ["write", "drain"])
async def test_send_command_write_or_drain_failure_disconnects(operation: str) -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError()])
    if operation == "write":
        s._writer.write = MagicMock(side_effect=ConnectionResetError("peer closed"))
    else:
        s._writer.drain = AsyncMock(side_effect=ConnectionResetError("peer closed"))

    result = await s.send_command("state")

    assert result.error.startswith("connection_closed:")
    assert s.is_connected is False


# Intent: a TCP reset during the response read closes the service and reports transport failure.
# Why: the coordinator must retry instead of treating the missing line as register data.
async def test_send_command_connection_reset_disconnects() -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), ConnectionResetError("reset")])

    result = await s.send_command("state")

    assert result.error == "connection_closed: reset"
    assert s.is_connected is False


# read_register: returns stripped value on success
# Intent: read_register returns the value with the ebusd status suffix stripped.
# Why: raw status suffixes would corrupt sensor values.
async def test_read_register_success() -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), b"25.5;ok\n"])
    val = await s.read_register("hmu", "Status")
    assert val == "25.5"


# read_register: error response returns None
# Intent: read_register returns None when the transport reports an error.
# Why: unavailable reads must yield None so the coordinator marks the entity unavailable.
async def test_read_register_error_returns_none() -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), b""])
    val = await s.read_register("hmu", "Status")
    assert val is None


# read_register: timeout returns None
# Intent: read_register returns None on read timeout.
# Why: timeouts must not surface as values or raise into polling.
async def test_read_register_timeout_returns_none() -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), TimeoutError()])
    val = await s.read_register("hmu", "Status")
    assert val is None


# Intent: polling reads surface transport timeouts to the coordinator retry path.
# Why: a timeout is not the same as an unsupported register value.
async def test_read_register_can_raise_transport_timeout() -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), TimeoutError()])
    with pytest.raises(TimeoutError, match="read timed out"):
        await s.read_register("hmu", "Status", raise_transport_errors=True)
    assert s.is_connected is False


# read_register: with field parameter
# Intent: read_register with a field issues the field read and returns the parsed value.
# Why: multi-field registers are read per field, so the field must be included in the command.
async def test_read_register_with_field() -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), b"field_value\n"])
    val = await s.read_register("hmu", "Status", "field1")
    assert val == "field_value"


# read_register: strip suffix ";ok" from value
# Intent: read_register strips the err status suffix from the value.
# Why: suffix text is transport metadata, not part of the register value.
async def test_read_register_strips_suffix() -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), b"23.50;err\n"])
    val = await s.read_register("ctlv2", "OutdoorTemp")
    assert val == "23.50"


# read_register: empty value returns None
# Intent: a blank response line yields None.
# Why: an empty payload means no data, not an empty-string sensor state.
async def test_read_register_empty_value_returns_none() -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), b"\n"])
    val = await s.read_register("hmu", "Status")
    assert val is None


# write_register: success with read-back verification
# Intent: a done write with a matching semicolon-form read-back succeeds and returns the verified value.
# Why: write verification is the safety net that prevents silently-unapplied writes.
async def test_write_register_success() -> None:
    s = _service()
    s._reader.readline = AsyncMock(
        side_effect=[
            TimeoutError(),  # drain for write
            b"done\n",  # write response
            TimeoutError(),  # drain for read-back
            b"auto;17;-;-;1;1;1;0;0;1\n",  # read-back (semicolon form)
        ]
    )
    result = await s.write_register("hmu", "SetMode", "auto 17 - - 1 1 1 0 0 1")
    assert result.success
    assert result.verified_value == "auto;17;-;-;1;1;1;0;0;1"
    # The verification read must bypass ebusd's cache: ebusd caches the written
    # value during the write, so a cached read would always "verify" it.
    assert b"read -f -c hmu SetMode" in s._writer.write.call_args_list[1].args[0]


# read_register: force=True issues a bus read via the -f flag
# Intent: a forced read adds -f so ebusd queries the device instead of its cache.
# Why: the difference between a cached and an applied value is what makes write verification meaningful.
async def test_read_register_force_adds_f_flag() -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), b"auto\n"])
    val = await s.read_register("ctlv3", "HwcHolidayStartPeriod", force=True)
    assert val == "auto"
    assert b"read -f -c ctlv3 HwcHolidayStartPeriod" in s._writer.write.call_args.args[0]


# Intent: a read with a maximum age sends `-m`, so ebusd answers from its cache only when the value is that fresh.
# Why: issue #260 - a plain `read` returns ebusd's cache for up to 300 s, so every-poll values changed every 5 minutes.
async def test_read_register_max_age_adds_m_flag() -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), b"0.8\n"])
    val = await s.read_register("hmu", "CurrentConsumedPower", max_age=15)
    assert val == "0.8"
    assert b"read -m 15 -c hmu CurrentConsumedPower" in s._writer.write.call_args.args[0]
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), b"0.9\n"])
    await s.read_register("hmu", "CurrentConsumedPower", max_age=0)
    assert b"read -m 0 -c hmu CurrentConsumedPower" in s._writer.write.call_args.args[0]


# write_register: read-back that does not match the written value fails.
# Covers the DHW boost case where ebusd answers "done" but the controller
# keeps HwcSFMode on "load" while a boost cycle is still running.
# Intent: a done write whose read-back still reports the old value fails with a verification-mismatch error.
# Why: ebusd accepts writes it does not apply (DHW HwcSFMode stays load), so trusting done would falsely report success.
async def test_write_register_readback_mismatch_fails(monkeypatch) -> None:
    monkeypatch.setattr(EBUS, "WRITE_VERIFY_RETRY_DELAY", 0)
    s = _service()
    s._reader.readline = AsyncMock(
        side_effect=[
            TimeoutError(),  # drain for write
            b"done\n",  # write response
            TimeoutError(),  # drain for read-back
            b"load\n",  # read-back 1: value did not change
            TimeoutError(),  # drain for retry
            b"load\n",  # read-back 2: still not applied
        ]
    )
    result = await s.write_register("basv", "HwcSFMode", "auto")
    assert not result.success
    assert "Write verification mismatch" in result.error_message
    assert "load" in result.error_message


# write_register: a controller that applies the write just after the bus ack
# is not reported as a failure because the mismatch is retried once.
# Intent: first forced read returns the old value, the retry returns the new value, write succeeds.
# Why: prevents false write failures for controllers with a short apply latency.
async def test_write_register_retry_recovers_after_controller_lag(monkeypatch) -> None:
    monkeypatch.setattr(EBUS, "WRITE_VERIFY_RETRY_DELAY", 0)
    s = _service()
    s._reader.readline = AsyncMock(
        side_effect=[
            TimeoutError(),  # drain for write
            b"done\n",  # write response
            TimeoutError(),  # drain for read-back
            b"load\n",  # read-back 1: not applied yet
            TimeoutError(),  # drain for retry
            b"auto\n",  # read-back 2: applied
        ]
    )
    result = await s.write_register("basv", "HwcSFMode", "auto")
    assert result.success
    assert result.verified_value == "auto"


# write_register: with strict_verify=False a read-back mismatch is logged but
# not treated as a failure. Used for HwcSFMode, whose physical state lags the
# accepted write while the cylinder is still charging.
# Intent: with strict_verify=False a read-back mismatch is reported as success with the observed value.
# Why: HwcSFMode physical state lags the accepted write, so strict polling would fail valid boost toggles.
async def test_write_register_readback_mismatch_non_strict(monkeypatch) -> None:
    monkeypatch.setattr(EBUS, "WRITE_VERIFY_RETRY_DELAY", 0)
    s = _service()
    s._reader.readline = AsyncMock(
        side_effect=[
            TimeoutError(),  # drain for write
            b"done\n",  # write response
            TimeoutError(),  # drain for read-back
            b"load\n",  # read-back: value did not change yet
            TimeoutError(),  # drain for retry
            b"load\n",  # retry: still not changed
        ]
    )
    result = await s.write_register("basv", "HwcSFMode", "auto", strict_verify=False)
    assert result.success
    assert result.verified_value == "load"


# write_register: numeric formatting differences are tolerated
# Intent: write verification accepts numeric-format differences such as 23.5 versus 23.50.
# Why: ebusd canonical formatting must not be flagged as a write failure.
async def test_write_register_readback_numeric_tolerance() -> None:
    s = _service()
    s._reader.readline = AsyncMock(
        side_effect=[
            TimeoutError(),
            b"done\n",
            TimeoutError(),
            b"23.50\n",  # written as 23.5
        ]
    )
    result = await s.write_register("ctlv2", "Z1DayTemp", "23.5")
    assert result.success
    assert result.verified_value == "23.50"


# write_register: connection error propagates as failure
# Intent: a write on a closed connection fails with error_message connection_closed.
# Why: propagates the transport failure so the caller can reconnect.
async def test_write_register_connection_error() -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), b""])
    result = await s.write_register("hmu", "SetMode", "auto")
    assert not result.success
    assert result.error_message == "connection_closed"


# write_register: ERR response from ebusd returns failure
# Intent: an ERR response fails the write and preserves the error text.
# Why: surfaces invalid-value rejections instead of reporting success.
async def test_write_register_unexpected_response() -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), b"ERR: invalid value\n"])
    result = await s.write_register("hmu", "SetMode", "bad")
    assert not result.success
    assert "ERR: invalid value" in result.error_message


# write_register: empty write response followed by successful read-back
# Intent: an empty write response followed by a matching read-back still succeeds.
# Why: some ebusd versions return a blank line instead of done, and read-back is authoritative.
async def test_write_register_empty_response_verified() -> None:
    s = _service()
    s._reader.readline = AsyncMock(
        side_effect=[
            TimeoutError(),
            b"\n",
            TimeoutError(),
            b"auto;22.0;-;-;1;1;1;0;0;1\n",
        ]
    )
    result = await s.write_register("hmu", "SetMode", "auto;22.0;-;-;1;1;1;0;0;1")
    assert result.success
    assert result.verified_value == "auto;22.0;-;-;1;1;1;0;0;1"


# write_register: empty write + empty read-back = strict failure
# Intent: an empty write response and an empty verification read fails.
# Why: prevents a no-op write from being reported as success.
async def test_write_register_empty_both(monkeypatch) -> None:
    monkeypatch.setattr(EBUS, "WRITE_VERIFY_RETRY_DELAY", 0)
    s = _service()
    s._reader.readline = AsyncMock(
        side_effect=[
            TimeoutError(),
            b"\n",
            TimeoutError(),
            b"\n",
            TimeoutError(),
            b"\n",  # retry is empty too
        ]
    )
    result = await s.write_register("hmu", "SetMode", "auto")
    assert not result.success
    assert "Write verification failed" in result.error_message


# write_register: done response but read-back returns SYN error
# Intent: a read-back containing ERR: SYN received fails the strict write with that message.
# Why: bus synchronization errors must not be treated as a verified write.
async def test_write_register_readback_syn_error(monkeypatch) -> None:
    monkeypatch.setattr(EBUS, "WRITE_VERIFY_RETRY_DELAY", 0)
    s = _service()
    s._reader.readline = AsyncMock(
        side_effect=[
            TimeoutError(),
            b"done\n",
            TimeoutError(),
            b"ERR: SYN received\n",
            TimeoutError(),
            b"ERR: SYN received\n",  # retry errors too
        ]
    )
    result = await s.write_register("ctlv2", "Z1OpMode", "night")
    assert not result.success
    assert "Write verification failed" in result.error_message
    assert "ERR: SYN received" in result.error_message


# write_register: an unreadable verification read fails a strict write
# Intent: write acked, both forced reads return no value -> strict failure, never a false success.
# Why: the previous shape returned success with verified_value=None when the verification read failed.
async def test_write_register_unreadable_read_strict_fails(monkeypatch) -> None:
    monkeypatch.setattr(EBUS, "WRITE_VERIFY_RETRY_DELAY", 0)
    s = _service()
    s._reader.readline = AsyncMock(
        side_effect=[
            TimeoutError(),
            b"done\n",
            TimeoutError(),
            b"\n",
            TimeoutError(),
            b"\n",
        ]
    )
    result = await s.write_register("hmu", "SetMode", "auto")
    assert not result.success
    assert "Write verification failed" in result.error_message


# write_register: a write-only register (no read message) still succeeds when
# non-strict, because an unreadable read-back is not proof the write failed.
# Intent: non-strict write tolerates an ERR: read-back, e.g. bai.SetModeOverride.
# Why: ebusd exposes no read message for write-only registers, so their forced read always errors.
async def test_write_register_unreadable_read_non_strict_succeeds(monkeypatch) -> None:
    monkeypatch.setattr(EBUS, "WRITE_VERIFY_RETRY_DELAY", 0)
    s = _service()
    s._reader.readline = AsyncMock(
        side_effect=[
            TimeoutError(),
            b"done\n",
            TimeoutError(),
            b"ERR: not found\n",
            TimeoutError(),
            b"ERR: not found\n",
        ]
    )
    result = await s.write_register("bai", "SetModeOverride", "load", strict_verify=False)
    assert result.success
    assert result.verified_value is None


# find_registers: returns raw lines from _send_find
# Intent: find_registers sends f -a and collects the multi-line response until the read times out.
# Why: discovery depends on every find line, and a truncated list silently loses registers.
async def test_find_registers_returns_lines() -> None:
    s = _service()
    s._reader.readline = AsyncMock(
        side_effect=[
            TimeoutError(),  # drain
            b"hmu Status = Standby\n",  # first find line
            b"ctlv2 Temp = 25.5\n",  # second find line
            TimeoutError(),  # end
        ]
    )
    lines = await s.find_registers()
    assert lines == ["hmu Status = Standby", "ctlv2 Temp = 25.5"]
    s._writer.write.assert_called_once_with(b"f -a\n")


# find_registers: not connected raises a transport error
# Intent: find_registers reports an unavailable TCP session instead of an empty discovery graph.
# Why: coordinator setup must retry when it cannot reach ebusd.
async def test_find_registers_not_connected_raises() -> None:
    s = EbusService(host="127.0.0.1", port=8888)
    with pytest.raises(ConnectionError, match="not_connected"):
        await s.find_registers()


# Intent: find_registers raises when ebusd closes its TCP connection during a command.
# Why: a closed socket must trigger coordinator reconnect rather than look like empty discovery.
async def test_find_registers_connection_closed_raises() -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), b""])
    with pytest.raises(ConnectionError, match="connection_closed"):
        await s.find_registers()


# Intent: find_registers raises when ebusd times out before the first response line.
# Why: a stalled TCP command must enter the coordinator retry path.
async def test_find_registers_timeout_raises() -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), TimeoutError()])
    with pytest.raises(TimeoutError, match="find command timed out"):
        await s.find_registers()


# Intent: find_registers rejects EOF after a partial multi-line response.
# Why: applying a truncated graph could clear recovery state before discovery is complete.
async def test_find_registers_trailing_eof_raises() -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), b"hmu Status = Standby\n", b""])
    with pytest.raises(ConnectionError, match="closed while reading f -a"):
        await s.find_registers()
    assert s.is_connected is False
    assert s.debug_info["command_log"][-1]["error"] == "connection_closed"


# Intent: a TCP reset after one find line rejects the partial graph response.
# Why: the final EOF/reset must not be confused with the normal quiet terminator.
async def test_find_registers_trailing_reset_raises() -> None:
    s = _service()
    s._reader.readline = AsyncMock(
        side_effect=[TimeoutError(), b"scan.15 = Vaillant;CTLV2;0514;1104\n", ConnectionResetError("reset")]
    )
    with pytest.raises(ConnectionError, match="connection failed while reading f -a"):
        await s.find_registers()
    assert s.is_connected is False
    assert s.debug_info["command_log"][-1]["error"] == "connection_closed: reset"


# Intent: empty and error-only find responses remain distinct from TCP failures.
# Why: discovery can retry or retain repairs without falsely reconnecting a live socket.
@pytest.mark.parametrize(
    ("response", "expected_lines"),
    [(b"\n", []), (b"ERR: command failed\n", ["ERR: command failed"])],
)
async def test_find_registers_empty_or_error_only_response_is_not_transport_failure(
    response: bytes, expected_lines: list[str]
) -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), response, TimeoutError()])
    assert await s.find_registers() == expected_lines
    assert s._command_log[-1]["error"] == "no_usable_lines"
    assert s.last_find_usable is False
    assert s.is_connected is True


# Intent: reject malformed find rows and disconnect without accepting a partial response.
# Why: malformed external rows cannot prove a usable graph or safely feed later commands.
@pytest.mark.parametrize(
    "malformed_line",
    ["= value", "circuit = value", "scan.08 = not scan metadata"],
)
async def test_find_registers_malformed_rows_fail_closed(malformed_line: str) -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), f"{malformed_line}\n".encode(), TimeoutError()])

    with pytest.raises(ConnectionError, match="malformed find"):
        await s.find_registers()

    assert s.is_connected is False
    assert s.last_find_usable is False
    assert s.debug_info["command_log"][-1]["error"] == "malformed_find_response"


# Intent: discard valid-looking prefix rows when the same find response later contains malformed syntax.
# Why: discovery must never apply a partial graph from a protocol-invalid response.
async def test_find_registers_malformed_suffix_rejects_partial_response() -> None:
    s = _service()
    s._reader.readline = AsyncMock(
        side_effect=[TimeoutError(), b"ctlv2 Status01 = Standby\n", b"= value\n", TimeoutError()]
    )

    with pytest.raises(ConnectionError, match="malformed find"):
        await s.find_registers()

    assert s.last_find_usable is False
    assert s.is_connected is False


# Intent: treat unavailable scans as non-usable while retaining valid register placeholders and scans.
# Why: only parser-accepted bus records may authorize discovery or fallback polling.
@pytest.mark.parametrize(
    ("find_line", "expected_usable"),
    [
        ("ctlv2 Status01 = (ERR: malformed)", False),
        ("scan.08 = no data stored", False),
        ("ctlv2 Status01 = no data stored", True),
        ("scan.15 = Vaillant;CTLV2;0514;1104", True),
        ("scan.15 = MF=Vaillant;ID=CTLV2;SW=0514;HW=1104", True),
    ],
)
async def test_find_registers_usable_rows_match_discovery_parsers(find_line: str, expected_usable: bool) -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), f"{find_line}\n".encode(), TimeoutError()])

    assert await s.find_registers() == [find_line]

    assert s.last_find_usable is expected_usable
    assert s.is_connected is True


# Intent: field-shaped keys do not make a find usable bus-register discovery.
# Why: parsed fields belong to their parent telegram and cannot authorize a standalone read.
async def test_find_registers_field_only_response_is_unusable() -> None:
    s = _service()
    field_line = "hmu Status01.temp = 21.0"
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), f"{field_line}\n".encode(), TimeoutError()])

    assert await s.find_registers() == [field_line]

    assert s.last_find_usable is False
    assert s.is_connected is True


# Intent: a valid row keeps a mixed valid/error find usable without promoting its error row.
# Why: error placeholders should remain diagnostic and be excluded from active fallback reads.
async def test_find_registers_mixed_valid_and_error_rows_is_usable() -> None:
    s = _service()
    s._reader.readline = AsyncMock(
        side_effect=[
            TimeoutError(),
            b"ctlv2 Z1OpMode = auto\n",
            b"ctlv2 HwcOpMode = (ERR: invalid position)\n",
            TimeoutError(),
        ]
    )

    lines = await s.find_registers()

    assert lines == ["ctlv2 Z1OpMode = auto", "ctlv2 HwcOpMode = (ERR: invalid position)"]
    assert s.last_find_usable is True
    assert s.is_connected is True


# Intent: include the initial response line in the multiline transaction deadline.
# Why: a delayed first line must not add a second full deadline to a continuously streamed response.
@pytest.mark.parametrize("command", ["f -a", "info"])
async def test_multiline_total_deadline_includes_delayed_first_line(
    command: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(EBUS, "MULTILINE_RESPONSE_TIMEOUT", 0.05)
    monkeypatch.setattr(EBUS, "MULTILINE_RESPONSE_MAX_DURATION", 0.1)
    monkeypatch.setattr(EBUS, "READ_TIMEOUT", 1)
    s = _service()
    response_count = 0

    # Intent: delay the first line, then keep subsequent lines inside the quiet interval.
    # Why: the full command must still stop at one deadline measured from the first read.
    async def _readline() -> bytes:
        nonlocal response_count
        if response_count == 0:
            response_count += 1
            raise TimeoutError()
        if response_count == 1:
            response_count += 1
            await asyncio.sleep(0.07)
            return b"ctlv2 Status01 = Standby\n"
        await asyncio.sleep(0.04)
        response_count += 1
        return b"ctlv2 Status01 = Standby\n"

    s._reader.readline = AsyncMock(side_effect=_readline)
    started = asyncio.get_running_loop().time()

    with pytest.raises(TimeoutError, match="total response deadline"):
        await s._send_lines_locked(command)

    elapsed = asyncio.get_running_loop().time() - started
    assert elapsed < 0.15
    assert s.is_connected is False
    assert s.debug_info["command_log"][-1]["duration_ms"] < 150


# Intent: reject responses exceeding the multiline line ceiling and discard the socket.
# Why: line count must bound memory even when every line arrives promptly.
@pytest.mark.parametrize("command", ["f -a", "info"])
async def test_multiline_response_line_cap_disconnects(command: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(EBUS, "MULTILINE_RESPONSE_MAX_LINES", 2)
    s = _service()
    s._reader.readline = AsyncMock(
        side_effect=[
            TimeoutError(),
            b"ctlv2 Status01 = Standby\n",
            b"ctlv2 Status02 = Standby\n",
            b"ctlv2 Status03 = Standby\n",
        ]
    )

    with pytest.raises(ConnectionError, match="line limit"):
        await s._send_lines_locked(command)

    assert s.is_connected is False
    assert s.debug_info["command_log"][-1]["error"] == "response_too_large"


# Intent: discard a multiline socket after invalid UTF-8 or an overlong protocol line.
# Why: malformed bytes cannot safely be decoded or followed by another command on that stream.
@pytest.mark.parametrize(
    ("stage", "read_error"),
    [
        ("first", UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid")),
        ("first", ValueError("line too long")),
        ("later", b"\xff\n"),
        ("later", ValueError("line too long")),
    ],
)
async def test_find_registers_invalid_line_disconnects(stage: str, read_error: Exception | bytes) -> None:
    s = _service()
    responses = [TimeoutError()]
    if stage == "later":
        responses.append(b"ctlv2 Status01 = Standby\n")
    responses.append(read_error)
    s._reader.readline = AsyncMock(side_effect=responses)

    with pytest.raises(ConnectionError, match="invalid_response_line|invalid response line"):
        await s.find_registers()

    assert s.is_connected is False
    assert s.debug_info["command_log"][-1]["error"].startswith("invalid_response_line")


# get_info: parse info command response into dict
# Intent: get_info parses the info banner into key/value pairs.
# Why: version and signal metadata feed diagnostics and discovery dumps.
async def test_get_info_propagates_initial_transport_timeout() -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), TimeoutError()])

    with pytest.raises(TimeoutError, match="info command timed out"):
        await s.get_info()

    assert s.is_connected is False
    assert s.debug_info["command_log"][-1]["error"] == "timeout"


async def test_get_info_returns_dict() -> None:
    s = _service()
    s._reader.readline = AsyncMock(
        side_effect=[TimeoutError(), b"version: ebusd 1.0, signal: acquired\n", TimeoutError()]
    )
    info = await s.get_info()
    assert info == {"version": "ebusd 1.0", "signal": "acquired"}


# Intent: get_info propagates EOF rather than presenting an incomplete banner as success.
# Why: a closed connection cannot provide trustworthy dump metadata.
async def test_get_info_connection_closed_raises() -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), b""])

    with pytest.raises(ConnectionError, match="info command failed: connection_closed"):
        await s.get_info()

    assert s.is_connected is False


# get_info: empty response returns empty dict
# Intent: get_info returns an empty dict for a blank response.
# Why: guards the parser against an empty banner.
async def test_get_info_empty_response() -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), b"\n", TimeoutError()])
    info = await s.get_info()
    assert info == {}


# define_register: sends define command and returns response
# Intent: define_register sends a define -r command and returns done.
# Why: runtime register definitions require a confirmed define response.
async def test_define_register_returns_done() -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), b"done\n"])
    resp = await s.define_register("r5,ctlv2,z1RoomHumidity,test")
    assert resp == "done"


# Intent: an isolated definition is sent with a read command and returns the decoded value.
# Why: replacing an existing ebusd message would overwrite native configuration.
async def test_read_temporary_definition_does_not_define_a_message() -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), b"heat\n"])
    definition = "r,700,BackupBoiler,BackupBoiler,31,15,B524,020000002400,value,,UCH"
    assert await s.read_temporary_definition(definition) == "heat"
    s._writer.write.assert_called_once_with(f'read -def "{definition}"\n'.encode())


# Intent: a temporary read reports a disconnected transport instead of returning a value.
# Why: coordinator recovery must not mistake a failed read for an unsupported register.
async def test_read_temporary_definition_propagates_transport_failure() -> None:
    s = EbusService(host="127.0.0.1", port=8888)
    with pytest.raises(ConnectionError, match="not_connected"):
        await s.read_temporary_definition("r,700,BackupBoiler", raise_transport_errors=True)


# Intent: temporary definitions reject input that could escape the quoted ebusd command.
# Why: invalid command input must never result in an unrelated bus request.
@pytest.mark.parametrize("definition", ["", 'r,700,"bad"', "r,700,bad\nstate", "r,700,bad\rstate"])
async def test_read_temporary_definition_rejects_unsafe_input(definition: str) -> None:
    s = _service()
    with pytest.raises(ValueError):
        await s.read_temporary_definition(definition)
    s._writer.write.assert_not_called()


# define_register: error propagates
# Intent: define_register returns an ERR string when the transport fails.
# Why: callers can detect a failed definition instead of assuming success.
async def test_define_register_error() -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), b""])
    resp = await s.define_register("invalid")
    assert resp.startswith("ERR:")


# is_connected: True when writer is set
# Intent: is_connected is True when a writer is present.
# Why: connection state drives polling and reconnect decisions.
def test_is_connected_true() -> None:
    s = _service()
    assert s.is_connected is True


# is_connected: False when no writer
# Intent: is_connected is False on a fresh service.
# Why: prevents use of an unopened socket.
def test_is_connected_false() -> None:
    s = EbusService()
    assert s.is_connected is False


# version: returns cached version string
# Intent: version is None before connecting.
# Why: discovery-dump metadata must be null until the version is known.
def test_version_default_none() -> None:
    s = EbusService()
    assert s.version is None


# version: returns set value
# Intent: version returns the cached version string.
# Why: cached ebusd version is exposed without an extra command.
def test_version_returns_value() -> None:
    s = EbusService()
    s._version = "ebusd 1.0"
    assert s.version == "ebusd 1.0"


# stale socket data is drained before each command
# Intent: send_command discards buffered stale lines before reading the real response.
# Why: leftover data would otherwise be mistaken for the command response.
async def test_stale_data_drained_before_command() -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[b"stale\n", TimeoutError(), b"Standby\n"])
    result = await s.send_command("read -c hmu Status")
    assert result.data == "Standby"
    assert result.error is None


# command log records one entry per send_command call
# Intent: each send_command appends a command-log entry with cmd, data, error and duration.
# Why: diagnostics rely on the command log to debug bus issues.
async def test_command_log_records_entry() -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), b"Standby\n"])
    await s.send_command("state")
    assert len(s._command_log) == 1
    entry = s._command_log[0]
    assert entry["cmd"] == "state"
    assert entry["data"] == "Standby"
    assert entry["error"] is None
    assert entry["duration_ms"] >= 0


# command log ring buffer evicts oldest entries beyond maxlen 20
# Intent: the command log keeps only the most recent twenty entries.
# Why: bounds memory for long-running polling.
async def test_command_log_ring_buffer_eviction() -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), b"ok\n"])
    for i in range(25):
        await s.send_command(f"cmd{i}")
        s._reader.readline = AsyncMock(side_effect=[TimeoutError(), b"ok\n"])
    assert len(s._command_log) == 20
    assert s._command_log[0]["cmd"] == "cmd5"
    assert s._command_log[-1]["cmd"] == "cmd24"


# debug_info returns command log, connection state, and reconnect count
# Intent: debug_info reports the command log, connection state and reconnect count.
# Why: Home Assistant diagnostics consume this structure.
async def test_debug_info() -> None:
    s = _service()
    s._reader.readline = AsyncMock(side_effect=[TimeoutError(), b"Standby\n"])
    await s.send_command("state")
    info = s.debug_info
    assert "command_log" in info
    assert "connected" in info
    assert "reconnect_count" in info
    assert info["connected"] is True
    assert info["reconnect_count"] == 0


# =============================================================================
# Approach B — FakeEbusdServer integration tests
# =============================================================================


# Integration: connect to fake ebusd and verify state response
# Intent: connecting to the fake ebusd server and sending state returns a
# signal-acquired banner, and disconnect clears the connection.
# Why: end-to-end exercise of connect, command and disconnect over a real socket.
async def test_integration_connect_and_state() -> None:
    async with FakeEbusdServer() as fake:
        s = EbusService(host=fake.host, port=fake.port)
        await s.connect()
        assert s.is_connected
        result = await s.send_command("state")
        assert "signal acquired" in result.data
        await s.disconnect()
        assert not s.is_connected


# Integration: connect and read a known register
# Intent: reading ctlv2.AdaptHeatCurve through the fake server returns yes.
# Why: validates the full read path including framing over a real socket.
async def test_integration_read_register() -> None:
    async with FakeEbusdServer() as fake:
        s = EbusService(host=fake.host, port=fake.port)
        await s.connect()
        val = await s.read_register("ctlv2", "AdaptHeatCurve")
        assert val == "yes"
        await s.disconnect()


# Integration: the three #32 B509 registers can be read from the resolved hmux0 circuit.
# Why: validates positive values and the absent-register response through the real fake-ebusd socket path.
async def test_issue32_b509_registers_read_through_fake_ebusd() -> None:
    lines = load_find_lines("community/ctlv3_hmux0_vwzio_issue32_2026-09-22_134029_discovery.yaml", after=True)
    lines.extend(
        [
            "hmux0 RunDataElPowerConsumption = 9.0",
            "hmux0 RunDataCompressorSpeed = 0.0",
            "hmux0 RunDataBuildingCPumpPower = 0.0",
        ]
    )
    async with FakeEbusdServer(lines) as fake:
        s = EbusService(host=fake.host, port=fake.port)
        await s.connect()
        assert await s.read_register("hmux0", "RunDataElPowerConsumption") == "9.0"
        assert await s.read_register("hmux0", "RunDataCompressorSpeed") == "0.0"
        assert await s.read_register("hmux0", "RunDataBuildingCPumpPower") == "0.0"
        assert await s.read_register("hmux0", "RunStatsFan1Hours") in (None, "")
        await s.disconnect()


# Integration: connect and read register with timestamp data
# Intent: reading Broadcast.Vdatetime returns a semicolon-joined multi-field value.
# Why: confirms compound values pass through the wire unmangled.
async def test_integration_read_register_with_semicolons() -> None:
    async with FakeEbusdServer() as fake:
        s = EbusService(host=fake.host, port=fake.port)
        await s.connect()
        val = await s.read_register("Broadcast", "Vdatetime")
        assert val is not None
        assert ";" in val
        await s.disconnect()


# Integration: connect and run find_registers
# Intent: find_registers through the fake server returns non-empty lines containing an equals sign.
# Why: validates multi-line find framing end to end.
async def test_integration_find_registers() -> None:
    async with FakeEbusdServer() as fake:
        s = EbusService(host=fake.host, port=fake.port)
        await s.connect()
        lines = await s.find_registers()
        assert len(lines) > 0
        assert any("=" in line for line in lines)
        await s.disconnect()


# Integration: connect and get info
# Intent: get_info through the fake server returns a version containing ebusd.
# Why: validates info parsing over a real socket.
async def test_integration_get_info() -> None:
    async with FakeEbusdServer() as fake:
        s = EbusService(host=fake.host, port=fake.port)
        await s.connect()
        info = await s.get_info()
        assert "version" in info
        assert "ebusd" in info["version"]
        await s.disconnect()


# Regression: get_info must read every line of ebusd's multi-line info banner,
# not just the first. Reading one line dropped the per-address `loaded` CSV
# files, so a discovery dump on real hardware carried a bare version and no
# loaded_configs. Why: the live banner is multi-line by nature.
async def test_get_info_reads_full_multiline_banner() -> None:
    async with FakeEbusdServer() as fake:
        s = EbusService(host=fake.host, port=fake.port)
        await s.connect()
        info = await s.get_info()
        assert info["signal"] == "acquired"
        assert info["loaded_configs"]["08"]["loaded"] == ["vaillant/08.bai.csv"]
        assert info["loaded_configs"]["15"]["scanned"] == "MF=Vaillant;ID=CTLV2;SW=0514;HW=1104"
        await s.disconnect()


# Integration: connect populates the cached version from the info banner, so
# discovery-dump metadata carries the ebusd version instead of null.
# Intent: connect caches the ebusd version parsed from the info banner.
# Why: discovery-dump metadata should carry the version rather than null.
async def test_connect_populates_version() -> None:
    async with FakeEbusdServer() as fake:
        s = EbusService(host=fake.host, port=fake.port)
        await s.connect()
        assert s.version
        assert "ebusd" in s.version
        await s.disconnect()


# Integration: connect and define register
# Intent: define_register through the fake server returns done.
# Why: validates runtime definition over a real socket.
async def test_integration_define_register() -> None:
    async with FakeEbusdServer() as fake:
        s = EbusService(host=fake.host, port=fake.port)
        await s.connect()
        resp = await s.define_register("r5,ctlv2,z1RoomHumidity,test")
        assert resp == "done"
        await s.disconnect()


# Integration: a write applied by the controller verifies against the device
# value via the forced bus read, not ebusd's cache.
# Intent: write through a real socket succeeds and reports the bus read-back.
# Why: pins the end-to-end forced read against the cache/device separation.
async def test_integration_write_verifies_applied_value(monkeypatch) -> None:
    monkeypatch.setattr(EBUS, "WRITE_VERIFY_RETRY_DELAY", 0)
    async with FakeEbusdServer("arotherm_find.txt") as fake:
        s = EbusService(host=fake.host, port=fake.port)
        await s.connect()
        result = await s.write_register("ctlv2", "HwcHolidayStartPeriod", "24.09.2026")
        assert result.success
        assert result.verified_value == "24.09.2026"
        await s.disconnect()


# Integration: ebusd caches the written value even when the controller does
# not apply it (storeLastData), so a cached read can falsely verify the write.
# A forced bus read must return the device value, and a strict write must fail.
# Intent: with apply_writes=False the write is cached but the device keeps the old value, so a strict write fails.
# Why: this is the issue #99 write-verification gap: a cached read cannot tell "accepted" from "applied".
async def test_integration_write_detects_unapplied_write(monkeypatch) -> None:
    monkeypatch.setattr(EBUS, "WRITE_VERIFY_RETRY_DELAY", 0)
    async with FakeEbusdServer("arotherm_find.txt", apply_writes=False) as fake:
        s = EbusService(host=fake.host, port=fake.port)
        await s.connect()
        # ebusd accepts and caches the write without the controller applying it.
        await s.send_command("write -c ctlv2 HwcHolidayStartPeriod 24.09.2026")
        cached = await s.read_register("ctlv2", "HwcHolidayStartPeriod")
        assert cached == "24.09.2026"
        # The forced bus read bypasses the cache and returns the device value.
        bus_value = await s.read_register("ctlv2", "HwcHolidayStartPeriod", force=True)
        assert bus_value == "01.01.2015"
        # A strict write must therefore fail verification.
        result = await s.write_register("ctlv2", "HwcHolidayStartPeriod", "25.09.2026")
        assert not result.success
        assert "Write verification mismatch" in result.error_message
        await s.disconnect()


# Intent: after a transport failure the stale writer must be discarded and a
# real redial attempted — a silent no-op reconnect is a regression (the stale
# writer stays set because transport errors never clear it themselves).
# Why: a failed redial that leaves a stale writer makes is_connected lie, so the coordinator never recovers.
async def test_reconnect_clears_stale_writer_and_raises_when_dial_fails(monkeypatch) -> None:
    s = EbusService(host="127.0.0.1", port=59999)
    s._writer = MagicMock(spec=asyncio.StreamWriter)
    s._reader = AsyncMock(spec=asyncio.StreamReader)
    s._reconnect_delay = 0

    async def _refuse(*args, **kwargs):
        raise OSError("connection refused")

    monkeypatch.setattr(asyncio, "open_connection", _refuse)
    with pytest.raises(ConnectionError):
        await s._reconnect()
    assert s._writer is None
    assert s.is_connected is False
    assert s._reconnecting is False


# Intent: concurrent reconnect callers must single-flight — only one dials.
# Why: concurrent redials would stack connections and corrupt the shared socket.
async def test_reconnect_guard_single_flight(monkeypatch) -> None:
    s = EbusService(host="127.0.0.1", port=59999)
    s._reconnect_delay = 0
    calls = {"n": 0}

    async def _slow_open(*args, **kwargs):
        calls["n"] += 1
        await asyncio.sleep(0.05)
        raise OSError("connection refused")

    monkeypatch.setattr(asyncio, "open_connection", _slow_open)
    results = await asyncio.gather(s._reconnect(), s._reconnect(), return_exceptions=True)
    raised = [r for r in results if isinstance(r, ConnectionError)]
    skipped = [r for r in results if r is False]
    assert len(raised) == 1, f"expected exactly one redial attempt, got {calls['n']}"
    assert len(skipped) == 1, "concurrent caller must be told its reconnect was skipped"
    assert calls["n"] == 1
    assert s._reconnecting is False


BusErrorGuard = EBUS.BusErrorGuard


# Intent: build a guard whose clock the test advances by hand.
# Why: the pause is measured in seconds and tests must not wait for it.
def _guard() -> tuple[BusErrorGuard, list[float]]:
    now = [1000.0]
    return BusErrorGuard(clock=lambda: now[0]), now


# Intent: only the ebusd answers that prove the adapter or bus could not carry a request count as bus errors.
# Why: issue #193 - a stuck adapter answers with arbitration or timeout errors; unknown elements, bad positions and
#      no-data replies cost no bus time and say nothing about the adapter.
@pytest.mark.parametrize(
    ("response", "expected"),
    [
        ("ERR: read timeout", True),
        ("ERR: arbitration lost", True),
        ("ERR: no signal", True),
        ("err: Read Timeout", True),
        ("ERR: element not found", False),
        ("ERR: invalid position", False),
        ("no data stored", False),
        ("23.5", False),
        ("", False),
        (None, False),
    ],
)
def test_is_bus_error_matches_only_bus_level_errors(response: str | None, expected: bool) -> None:
    assert EBUS.is_bus_error(response) is expected


# Intent: four consecutive bus errors across two circuits pause active reads for the cool-down.
# Why: issue #193 - every send failed on both the pump (08) and the controller (15), and the integration kept
#      repeating its whole read set each cycle, which keeps a stuck adapter busy.
def test_guard_trips_after_consecutive_bus_errors_on_two_circuits() -> None:
    guard, now = _guard()

    assert [guard.observe(circuit, "ERR: read timeout") for circuit in ("hmux0", "hmux0", "ctlv3", "hmux0")] == [
        False,
        False,
        False,
        True,
    ]
    assert guard.allow() is False
    now[0] += EBUS.BUS_ERROR_BASE_COOLDOWN + 1
    assert guard.allow() is True


# Intent: a single circuit that stops answering never pauses reads to the other circuits.
# Why: an offline slave (for example a removed VR_71) times out on its own; the bus is fine for everything else.
def test_guard_never_trips_for_a_single_silent_circuit() -> None:
    guard, _ = _guard()

    assert not any(guard.observe("vr_71", "ERR: read timeout") for _ in range(25))
    assert guard.allow() is True


# Intent: a value breaks the error run, while local errors and missing values leave it alone.
# Why: a register that returns data proves the bus carried a request; `element not found` proves nothing either way.
def test_guard_value_resets_the_run_and_local_errors_are_neutral() -> None:
    guard, _ = _guard()

    for circuit in ("hmux0", "ctlv3", "hmux0"):
        guard.observe(circuit, "ERR: arbitration lost")
    guard.observe("ctlv3", "ERR: element not found")
    guard.observe("ctlv3", None)
    assert guard.observe("hmux0", "ERR: arbitration lost") is True

    guard.reset()
    for circuit in ("hmux0", "ctlv3", "hmux0"):
        guard.observe(circuit, "ERR: arbitration lost")
    guard.observe("ctlv3", "21.5")
    assert guard.observe("hmux0", "ERR: arbitration lost") is False
    assert guard.allow() is True


# Intent: a failed probe after the cool-down doubles the pause, a value closes the guard and restores the base pause.
# Why: a stuck adapter only clears when it is reset, so probing must get rarer; a recovered bus must resume at once.
def test_guard_probe_failure_doubles_the_cooldown_and_a_value_closes_it() -> None:
    guard, now = _guard()
    for circuit in ("hmux0", "ctlv3", "hmux0", "ctlv3"):
        guard.observe(circuit, "ERR: read timeout")
    now[0] += EBUS.BUS_ERROR_BASE_COOLDOWN + 1
    assert guard.allow() is True

    assert guard.observe("hmux0", "ERR: read timeout") is True
    now[0] += EBUS.BUS_ERROR_BASE_COOLDOWN + 1
    assert guard.allow() is False
    now[0] += EBUS.BUS_ERROR_BASE_COOLDOWN
    assert guard.allow() is True

    assert guard.observe("hmux0", "33.4") is False
    for circuit in ("hmux0", "ctlv3", "hmux0", "ctlv3"):
        guard.observe(circuit, "ERR: read timeout")
    now[0] += EBUS.BUS_ERROR_BASE_COOLDOWN + 1
    assert guard.allow() is True


# Intent: a reconnect clears the guard so a replugged adapter is used again at once.
# Why: the stuck state ends when the adapter is reset; waiting out an old cool-down would hide the recovery.
def test_guard_reset_clears_the_pause() -> None:
    guard, _ = _guard()
    for circuit in ("hmux0", "ctlv3", "hmux0", "ctlv3"):
        guard.observe(circuit, "ERR: read timeout")
    assert guard.allow() is False

    guard.reset()

    assert guard.allow() is True
    assert guard.snapshot()["paused"] is False


# Intent: ebusd's `empty` answer to a write is an acknowledgement, and a write without a decodable read twin succeeds
#         when the caller does not require a read-back.
# Why: issue #208 - every CTLV2 `HwcTimer_<Day>` write answered `empty`, the generic read failed to decode, and the
#      write_parameter service reported each accepted timer write as failed.
async def test_write_register_accepts_the_empty_acknowledgement() -> None:
    s = _service()
    s._reader.readline = AsyncMock(
        side_effect=[
            TimeoutError(),  # drain for write
            b"empty\n",  # write acknowledged without response data
            TimeoutError(),  # drain for read-back
            b"ERR: invalid position\n",  # the generic timer read does not decode
        ]
    )
    result = await s.write_register("ctlv2", "HwcTimer_Tuesday", "0;2;03:00;03:20", strict_verify=False)
    assert result.success
    assert result.verified_value is None


# Intent: a non-strict write whose message has no read twin succeeds without a warning.
# Why: every calendar slot write logged "Write verification unreadable" on the owner's HA, though nothing went wrong.
async def test_write_register_without_read_twin_logs_no_warning(caplog: pytest.LogCaptureFixture) -> None:
    s = _service()
    s._reader.readline = AsyncMock(
        side_effect=[TimeoutError(), b"empty\n", TimeoutError(), b"ERR: element not found\n"]
    )
    with caplog.at_level("WARNING"):
        result = await s.write_register("ctlv2", "HwcTimer_Thursday", "0;1;13:30;15:00;35.0", strict_verify=False)
    assert result.success
    assert "Write verification unreadable" not in caplog.text


# Intent: a probe that only gets neutral answers ends after the limit without closing the pause ladder: reads go back
#         to normal, and the next trip still doubles the pause instead of restarting at 60 s.
# Why: 1.13.2 review - neutral answers (no data, unknown message) never ended the probe, so every following read was
#      forced past ebusd's cache; ending it as "proven working" would wrongly reset the backoff on a stuck adapter.
def test_guard_probe_ends_after_neutral_answers_and_keeps_the_backoff() -> None:
    guard, now = _guard()
    for circuit in ("hmux0", "ctlv3", "hmux0", "ctlv3"):
        guard.observe(circuit, "ERR: read timeout")
    now[0] += EBUS.BUS_ERROR_BASE_COOLDOWN + 1
    assert guard.allow() is True and guard.probing is True

    for answer in ("no data stored", "ERR: element not found")[: EBUS.BUS_ERROR_PROBE_NEUTRAL_LIMIT - 1]:
        guard.observe("ctlv3", answer)
    assert guard.probing is True
    guard.observe("ctlv3", None)
    assert guard.probing is False

    for circuit in ("hmux0", "ctlv3", "hmux0", "ctlv3"):
        guard.observe(circuit, "ERR: read timeout")
    assert guard.snapshot()["pause_seconds"] == EBUS.BUS_ERROR_BASE_COOLDOWN * 2


# Intent: the unused zone 2 of the F34 capture answers `invalid position` on every read; those answers never pause the
#         reads, and a probe that keeps hitting them ends after the neutral limit instead of forcing every read.
# Why: 1.13.2 review - an unused zone that always errors must neither trip the guard on a healthy bus nor keep a probe
#      open forever (issue #129/#152 F34 capture).
def test_guard_f34_unused_zone_errors_are_neutral() -> None:
    fixture = Path(__file__).parent / "fixtures" / "community" / "saunier_duval_f34_issue129_discovery.yaml"
    answers = sorted(
        {
            line.strip(" -'")
            for line in fixture.read_text().splitlines()
            if "invalid position for 3115b524" in line and "020002012" in line
        }
    )
    assert answers
    guard, now = _guard()

    assert not any(guard.observe(circuit, answer) for answer in answers for circuit in ("ctlv2", "hmu"))
    for circuit in ("hmu", "ctlv2", "hmu", "ctlv2"):
        guard.observe(circuit, "ERR: read timeout")
    now[0] += EBUS.BUS_ERROR_BASE_COOLDOWN + 1
    assert guard.allow() is True
    for answer in answers[: EBUS.BUS_ERROR_PROBE_NEUTRAL_LIMIT]:
        assert guard.observe("ctlv2", answer) is False
    assert guard.probing is False and guard.allow() is True

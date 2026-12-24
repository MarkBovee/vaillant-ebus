"""Messages ebusd only writes get no sensor (issue #318: `hwc Load`, `hwc Party`)."""

from __future__ import annotations

from unittest.mock import AsyncMock

from tests.backend_loader import load_backend

DISCOVERY = load_backend("discovery_service")
EBUS = load_backend("ebus_service")
FACTORY = load_backend("entity_factory")
MERGE = load_backend("graph_merge")

LINES = [
    "scan.25  = Vaillant;UIH00;0370;6903",
    "hwc Load = no data stored",
    "hwc OperatingMode = no data stored",
    "hwc Status16 = 12.5",
]


# Intent: an ebus service that answers each `find` flag with its own rows.
# Why: write-only is what the write list holds and the read and passive lists do not.
def _service(answers: dict[str, list[str]]) -> object:
    service = EBUS.EbusService("localhost", 8888)

    # Intent: answer one command as ebusd would.
    # Why: the service reads the whole multi-line answer.
    async def send(command: str) -> list[str]:
        service._command_log.append({"cmd": command, "error": None})
        return answers[command]

    service._send_lines_locked = send
    return service


# Intent: only a name without a read or passive message is write-only.
# Why: a register with both must keep its sensor.
async def test_find_write_only_names() -> None:
    service = _service(
        {
            "f -a -w": ["hwc Load = no data stored", "hwc OperatingMode = no data stored"],
            "f -a -r": ["hwc OperatingMode = no data stored", "hwc Status16 = no data stored"],
            "f -a -p": [],
        }
    )

    assert await service.find_write_only() == frozenset({"hwc.load"})


# Intent: an answer that is an error marks nothing as write-only.
# Why: an ebusd that refuses a flag must not remove entities.
async def test_find_write_only_is_empty_on_an_error_answer() -> None:
    service = _service({"f -a -w": ["hwc Load = no data stored"], "f -a -r": ["ERR: argument"], "f -a -p": []})

    assert await service.find_write_only() == frozenset()


# Intent: discovery carries the write-only names into the graph, and those without a value get no sensor.
# Why: they showed as sensors that could never have a value.
async def test_write_only_message_gets_no_sensor() -> None:
    ebus = AsyncMock()
    ebus.find_registers.return_value = LINES
    ebus.find_write_only.return_value = frozenset({"hwc.load"})
    ebus.last_find_usable = True

    graph = await DISCOVERY.DiscoveryService(ebus).discover()
    names = {entity.name for entity in FACTORY.EntityFactoryService().generate(graph)}

    assert "Load" not in names
    assert {"OperatingMode", "Status16"} <= names
    assert MERGE.merge_device_graphs(graph, graph).write_only_registers == frozenset({"hwc.load"})


# Intent: a poll refresh, which builds its graph without asking ebusd, keeps the write-only names.
# Why: it dropped them, so the sensors came back on the first poll.
def test_refreshed_graph_keeps_write_only_names() -> None:
    existing = DISCOVERY.DiscoveryService.build_device_graph(LINES)
    existing.write_only_registers = frozenset({"hwc.load"})
    merged = MERGE.merge_device_graphs(existing, DISCOVERY.DiscoveryService.build_device_graph(LINES))

    assert "Load" not in {entity.name for entity in FACTORY.EntityFactoryService().generate(merged)}

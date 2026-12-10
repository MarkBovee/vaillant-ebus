"""Unit tests for grab_parser (ebusd grab telegram parsing)."""

from __future__ import annotations

import sys

from tests import _component_loader  # noqa: F401 — loads the shared modules once
from tests.fake_ebusd import load_discovery_dump

module = sys.modules["vaillant_ebus.backend.grab_parser"]

parse_grab_lines = module.parse_grab_lines
iter_grab_telegrams = module.iter_grab_telegrams
unknown_telegrams = module.unknown_telegrams
GrabTelegram = module.GrabTelegram

GRAB_LINES = [
    "[grab] grab started",
    "1008b51009000022ffffff070004 / 0101 = 19: hmu SetMode",
    "1008b5110100 / 09410111436809000016 = 3",
    "1076b5040100 / 0a0322581014080526e61b = 3",
    "10feb505025c01 = 3",
    "10feb508020900 = 1",
    "f108b503020002 / 0affffffffffffffffffff = 3",
    "[grab stop] grab stopped",
]


class TestParseGrabLines:
    # Intent: parses the labeled grab line into all GrabTelegram fields with label
    # "hmu SetMode", msgid b510, master 10, slave 08, sub, resp, and count 19.
    # Why: pins the field extraction contract for known/polled telegrams.
    def test_labeled_telegram_parsed(self) -> None:
        telegrams = parse_grab_lines(GRAB_LINES)
        assert set(telegrams[0]) == set(GrabTelegram.__annotations__)
        labeled = [t for t in telegrams if t["label"]]
        assert len(labeled) == 1
        t = labeled[0]
        assert t["label"] == "hmu SetMode"
        assert t["msgid"] == "b510"
        assert t["master"] == "10"
        assert t["slave"] == "08"
        assert t["sub"] == "09000022ffffff070004"
        assert t["resp"] == "0101"
        assert t["count"] == "19"

    # Intent: parse the reported timer row without adding its trailing slash to the request.
    # Why: a missing response must remain None while request and register label stay usable.
    def test_empty_response_after_slash(self) -> None:
        assert parse_grab_lines(["3115b55505a500010300 / = 227: bass Z1CoolingTimer_Thursday0"]) == [
            {
                "master": "31",
                "slave": "15",
                "msgid": "b555",
                "sub": "05a500010300",
                "request": "3115b55505a500010300",
                "resp": None,
                "count": "227",
                "label": "bass Z1CoolingTimer_Thursday0",
            }
        ]

    # Intent: parses the five unlabeled grab lines with label None, including a
    # response-less broadcast telegram (b505) retaining master 10 and slave fe.
    # Why: protects extraction of unknown telegrams, which are the input to register discovery.
    def test_unknown_telegrams_parsed(self) -> None:
        telegrams = parse_grab_lines(GRAB_LINES)
        unknown = [t for t in telegrams if t["label"] is None]
        assert len(unknown) == 5
        for t in unknown:
            assert t["label"] is None
        bc = [t for t in unknown if t["msgid"] == "b505"][0]
        assert bc["resp"] is None
        assert bc["master"] == "10"
        assert bc["slave"] == "fe"

    # Intent: unknown_telegrams returns exactly the five unlabeled telegrams from the grab sample.
    # Why: guards the filter that separates unknown candidates from known labeled telegrams.
    def test_unknown_telegrams_helper(self) -> None:
        unknown = unknown_telegrams(GRAB_LINES)
        assert all(t["label"] is None for t in unknown)
        assert len(unknown) == 5

    # Intent: the iterable parser yields the same telegram records as the compatibility list API.
    # Why: callers that inspect large grabs can consume records incrementally without changing existing callers.
    def test_iterable_parser_matches_list_api(self) -> None:
        assert list(iter_grab_telegrams(iter(GRAB_LINES))) == parse_grab_lines(GRAB_LINES)

    # Intent: a real ctlv2 cooling discovery fixture yields both non-empty unknown
    # and labeled telegram lists through the parser.
    # Why: ensures the parser handles real captured grab output, not only the hand-written sample.
    def test_roundtrip_real_fixture(self) -> None:
        data = load_discovery_dump("community/flexotherm_ctlv2_cooling_discovery.yaml")
        grab = data.get("grab", [])
        assert grab, "fixture should contain grab data"
        unknown = unknown_telegrams(grab)
        labeled = [t for t in parse_grab_lines(grab) if t["label"]]
        assert unknown, "fixture grab should contain unknown telegrams"
        assert labeled, "fixture grab should contain labeled telegrams"

"""Full-chain evidence tests with no external requests."""
from datetime import datetime
import json
import os
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlsplit, parse_qs

from radar.data.opra import fetch

NOW = datetime.fromisoformat("2026-11-27T17:59:00Z")  # Day after Thanksgiving
OI_DAY = "2026-11-25"
HEADERS = {"APCA-API-KEY-ID": "fixture", "APCA-API-SECRET-KEY": "fixture"}


class OpraTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.spot = dict(t=NOW.isoformat(), bp=599, ap=601)
        self.contracts = [dict(symbol=f"SPY{expiry}{cp}00600000", size="100",
                               root_symbol="SPY", underlying_symbol="SPY", open_interest="123",
                               open_interest_date=OI_DAY, status="active")
                          for expiry in ("261130", "270108") for cp in "CP"]
        self.snapshots = {r["symbol"]: {"latestQuote": dict(t=NOW.isoformat(), bp=5, ap=6)}
                          for r in self.contracts}
        self.loop = False
        self.enterContext(patch.dict(os.environ, RADAR_ALPACA_ENV="paper"))
        self.enterContext(patch("radar.data.http.get", side_effect=self.get))

    def get(self, url, headers):
        self.assertEqual(headers, HEADERS)
        loc = urlsplit(url)
        self.calls.append(loc)
        query = parse_qs(loc.query)
        second = "page_token" in query
        section = slice(2, None) if second else slice(0, 2)
        if loc.path == "/v2/stocks/quotes/latest":
            self.assertEqual(query, {"symbols":["SPY"],"feed":["sip"]})
            return json.dumps({"quotes": {"SPY": self.spot}}).encode()
        self.assertEqual(query["expiration_date_gte"], ["2026-11-27"])
        self.assertEqual(query["expiration_date_lte"], ["2027-01-11"])
        if loc.path == "/v2/options/contracts":
            self.assertEqual(query["underlying_symbols"], ["SPY"])
            result = {"option_contracts": self.contracts[section]}
        else:
            self.assertEqual(loc.path, "/v1beta1/options/snapshots/SPY")
            self.assertEqual(query["feed"], ["opra"])
            result = {"snapshots": dict(list(self.snapshots.items())[section])}
        result["next_page_token"] = "cursor+" if self.loop or not second else None
        return json.dumps(result).encode()

    def test_paginated_join_preceding_trading_session(self):
        payload, day = fetch(NOW, HEADERS)
        self.assertEqual(day, OI_DAY)
        self.assertEqual(datetime.fromisoformat(payload["timestamp"]), NOW)
        self.assertEqual(payload["data"]["current_price"],600)
        self.assertEqual(set(payload["contracts"]),set(self.snapshots))
        self.assertEqual([r["open_interest"] for r in payload["data"]["options"]], [123]*4)
        self.assertEqual(sum(loc.hostname=="paper-api.alpaca.markets" for loc in self.calls),2)
        self.assertEqual(sum(loc.hostname=="data.alpaca.markets" for loc in self.calls),3)

    def test_zero_oi_contract_remains_in_inventory(self):
        self.contracts[0]["open_interest"]="0"
        symbol = self.contracts[0]["symbol"]
        self.snapshots.pop(symbol)
        payload, _ = fetch(NOW, HEADERS)
        rows = {r["option"]:r for r in payload["data"]["options"]}
        self.assertEqual(rows[symbol]["open_interest"], 0)
        self.assertIsNone(rows[symbol]["bid"])

    def test_bad_contract_metadata(self):
        for changes in ({"open_interest":None}, {"open_interest":"-1"},
                        {"open_interest_date":"2026-11-26"}, {"size":"10"},
                        {"underlying_symbol":"QQQ"}, {"multiplier":"50"}):
            with self.subTest(changes=changes), patch.dict(self.contracts[0],changes):
                with self.assertRaises(ValueError):
                    fetch(NOW, HEADERS)

    def test_partial_chain_and_duplicates(self):
        self.contracts.append(self.contracts[0])
        with self.assertRaises(ValueError):
            fetch(NOW, HEADERS)
        self.contracts.pop()
        self.snapshots.popitem()
        with self.assertRaises(ValueError):
            fetch(NOW, HEADERS)
        self.loop = True
        with self.assertRaises(ValueError):
            fetch(NOW, HEADERS)

    def test_unsynchronized_quotes_and_early_close(self):
        for change in ({"t":"2026-11-27T17:59:00"}, {"t":"2026-11-27T15:00:30Z"},
                       {"t":"2026-11-25T17:59:00Z"}, {"t":"2026-11-27T18:00:01Z"},
                       {"bp":12}, {"ap":None}):
            with patch.dict(next(iter(self.snapshots.values()))["latestQuote"],change):
                with self.assertRaises(ValueError):
                    fetch(NOW,HEADERS)
        self.spot["t"]="2026-11-27T18:02:00Z"
        with self.assertRaises(ValueError):
            fetch(datetime.fromisoformat(self.spot["t"]),HEADERS)

    def test_entitlement_and_host_boundaries(self):
        with patch.dict(os.environ,RADAR_ALPACA_ENV="https://example.invalid"):
            with self.assertRaises(ValueError):
                fetch(NOW,HEADERS)
            self.assertEqual(self.calls,[])
        with patch.dict(os.environ,RADAR_ALPACA_ENV="live"):
            fetch(NOW, HEADERS)
            self.assertIn("api.alpaca.markets", [loc.hostname for loc in self.calls])
        with patch("radar.data.http.get", side_effect=HTTPError("https://example.invalid",403,"denied",{},None)) as get:
            with self.assertRaises(HTTPError):
                fetch(NOW, HEADERS)
            self.assertEqual(get.call_count,1)


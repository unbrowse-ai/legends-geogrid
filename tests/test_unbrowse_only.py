"""Offline unit tests for legends-geogrid Unbrowse-only internals."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import local_heatmap_poc as lhp  # noqa: E402
import unbrowse_client  # noqa: E402


class TestLegendsGeogridUnbrowse(unittest.TestCase):
    def test_parse_location_coordinate(self) -> None:
        lat, lng, zoom = unbrowse_client.parse_location_coordinate("39.9375,-75.1636,15z")
        self.assertAlmostEqual(lat, 39.9375)
        self.assertAlmostEqual(lng, -75.1636)
        self.assertEqual(zoom, 15)

    def test_normalize_maps_items(self) -> None:
        raw = [
            {
                "title": "Cosmi's Deli",
                "url": "https://www.google.com/maps/place/Cosmi's+Deli/@39.93,-75.16,17z/data=!3m1!1s0x89c6c6:0x10",
                "raw": "Cosmi's Deli 4.7 (1,234) · Deli · 1501 S 8th St",
                "rating": 4.7,
                "votes_count": 1234,
                "latitude": 39.93,
                "longitude": -75.16,
                "cid_hex": "10",
            },
            {
                "title": "Cosmi's Deli",  # duplicate skipped
                "url": "https://www.google.com/maps/place/Cosmi's+Deli/dup",
            },
        ]
        items = unbrowse_client.normalize_maps_items(raw, depth=10)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["type"], "maps_search")
        self.assertEqual(items[0]["rank_group"], 1)
        self.assertEqual(items[0]["cid"], "16")
        self.assertEqual(items[0]["category"], "Deli")
        self.assertEqual(items[0]["address"], "1501 S 8th St")
        self.assertEqual(items[0]["rating"], {"value": 4.7, "votes_count": 1234})

    def test_call_unbrowse_live_compatible_with_extract_items(self) -> None:
        fake_task = {
            "status_code": 20000,
            "status_message": "Ok.",
            "source": "unbrowse",
            "how": "browse",
            "cost": 0.0,
            "data": {"tag": "r0c0", "keyword": "coffee"},
            "result": [{"items": [{"type": "maps_search", "is_paid": False, "rank_group": 1, "title": "Bean Co"}]}],
        }
        with mock.patch.object(unbrowse_client, "maps_search_task", return_value=fake_task):
            payload = lhp.call_unbrowse_live([{"tag": "r0c0", "keyword": "coffee", "location_coordinate": "39.93,-75.16,15z"}], timeout=30)
        self.assertEqual(payload["cost"], 0.0)
        self.assertEqual(payload["source"], "unbrowse")
        items, err = lhp.extract_items(payload["tasks"][0])
        self.assertIsNone(err)
        self.assertEqual(items[0]["title"], "Bean Co")


if __name__ == "__main__":
    unittest.main()

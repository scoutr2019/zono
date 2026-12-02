import json
import unittest
from unittest.mock import patch

import watchlists


class WatchlistTests(unittest.TestCase):
    def setUp(self):
        self.lid = "f" * 24
        self.film = {"kind": "movie", "id": "https://provider.invalid/movie/username/password/100"}
        self.series = {"kind": "series", "id": self.film["id"]}

    def test_roundtrip_keeps_stable_ids_without_provider_urls(self):
        key = watchlists.title_key(self.film)
        data = watchlists.with_title({self.lid: {"name": "Weekend", "titles": []}}, self.lid, key)
        serialized = json.dumps(data)
        self.assertNotIn("provider.invalid", serialized)
        self.assertNotIn("password", serialized)
        self.assertEqual(watchlists.normalize(json.loads(serialized)), data)
        self.assertNotEqual(watchlists.title_key(self.series), key)
        self.assertIsNone(watchlists.title_key(dict(self.film, kind="live")))

    def test_toggle_is_copy_on_write_and_works_on_full_list(self):
        first, second = map(watchlists.title_key, (self.film, self.series))
        old = {self.lid: {"name": "Weekend", "titles": []}}
        new = watchlists.with_title(old, self.lid, first)
        self.assertEqual(old[self.lid]["titles"], [])
        self.assertEqual(new[self.lid]["titles"], [first])
        with patch.object(watchlists, "MAX_ITEMS", 1):
            self.assertIsNone(watchlists.with_title(new, self.lid, second))
            self.assertEqual(watchlists.with_title(new, self.lid, first), old)

    def test_ignores_invalid_duplicate_and_legacy_entries(self):
        key = watchlists.title_key(self.film)
        data = watchlists.normalize({
            self.lid: {"name": "  Mijn   lijst  ", "titles": [key, key, self.film["id"], None]},
            "a" * 24: {"name": "MIJN LIJST", "titles": [key]},
            "bad": {"name": "Fout", "titles": []},
        })
        self.assertEqual(data, {self.lid: {"name": "Mijn lijst", "titles": [key]}})
        self.assertFalse(watchlists.name_available(data, "MIJN LIJST"))
        self.assertTrue(watchlists.name_available(data, "Mijn lijst", self.lid))
        self.assertFalse(watchlists.name_available(data, "y" * 49))

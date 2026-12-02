import importlib
import unittest

importlib.import_module("tests")
import vod_filters as vf


class CatalogueFilters(unittest.TestCase):
    def test_prefers_explicit_metadata_and_uses_tagged_year_without_guessing_a_title(self):
        self.assertEqual(vf.release_year({"year": 1970, "title": "Title [2024]"}), "1970")
        self.assertEqual(vf.release_year({"releasedate": "2023-10-25"}), "2023")
        self.assertEqual(vf.release_year({"title": "Title", "raw_title": "Title (2024)"}), "2024")
        self.assertEqual(vf.release_year({"title": "1917"}), "")
        self.assertEqual(vf.release_year({"title": "2001: A Space Odyssey"}), "")

    def test_combines_year_and_watched_and_keeps_channels_in_global_search(self):
        movie = {"id": "m", "kind": "movie", "year": 2024}
        criteria = vf.normalize({"year": 2024, "unwatched": True})
        self.assertTrue(vf.matches(movie, criteria, {}))
        self.assertFalse(vf.matches(movie, criteria, {"m": 9}))
        self.assertFalse(vf.matches(dict(movie, year=2023), criteria, {}))
        self.assertTrue(vf.matches({"kind": "live"}, criteria, {}))

    def test_bad_values_and_unknown_keys_cannot_enable_filters(self):
        self.assertEqual(vf.normalize({"year": "N/A", "unwatched": "false", "ignored": True}), {})
        self.assertEqual(vf.normalize(None), {})

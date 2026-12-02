"""Card creation must not rescan big search results on the UI thread."""
import importlib
import unittest
from unittest.mock import Mock

importlib.import_module("tests")
from app import Zono


class CardActions(unittest.TestCase):
    def test_movie_and_series_never_scan_the_results(self):
        def scan():
            self.fail("a film or series does not need a live playlist")
            yield

        zono = Mock()
        for kind in ("movie", "series"):
            item = {"kind": kind, "title": "Result"}
            Zono.card_action(zono, item, scan())()
            zono.show_detail.assert_called_with(item)
        zono.open_player.assert_not_called()

    def test_live_playlist_is_filtered_only_when_opened_and_keeps_order(self):
        zono = Mock()
        first = {"kind": "live", "title": "One"}
        second = {"kind": "live", "title": "Two"}
        iterations = []

        class Results:
            def __iter__(self):
                iterations.append(True)
                return iter([first, {"kind": "movie"}, second])

        action = Zono.card_action(zono, second, Results())
        self.assertEqual(iterations, [])
        action()
        self.assertEqual(iterations, [True])
        zono.open_player.assert_called_once_with(second, [first, second])

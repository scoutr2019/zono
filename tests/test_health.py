"""How Zono is doing, sent with the daily statistics: only counts, times and kinds of errors, never anything personal."""
import importlib
import json
import shutil
import sys
import unittest

importlib.import_module("tests")  # Sets up the temporary app folder.
import health
import telemetry
from tests.test_telemetry import Capture


class Health(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(health.ROOT, ignore_errors=True)
        health._state = None

    def test_counts_times_and_sizes(self):
        health.count("starts")
        health.count("starts")
        health.count("unclean")
        health.stall(1500, "home")
        health.stall(3200, "home")
        health.stall(1100, "detail")
        for ms in (2000, 9000, 3000):
            health.timing("start_ms", ms)
        report = health.report(82000)
        self.assertEqual(report["starts"], 2)
        self.assertEqual(report["unclean"], 1)
        self.assertEqual(report["stalls"], 3)
        self.assertEqual(report["worst_stall_ms"], 3200)
        self.assertEqual(report["stall_pages"], {"home": 2, "detail": 1})
        self.assertEqual(report["start_ms"], 3000, "the middle value, not one slow start")
        self.assertEqual(report["library"], "50-100k")

    def test_errors_are_only_a_kind_and_a_place(self):
        def draw_hero():
            {}["Secret Provider Film Title"]
        try:
            draw_hero()
        except KeyError:
            kind, _, trace = sys.exc_info()
            health.error(kind, trace)
        report = health.report()
        self.assertEqual(report["errors"], 1)
        [(name, n)] = report["error_kinds"].items()
        self.assertEqual(name, "KeyError test_health.py:draw_hero")
        self.assertNotIn("Secret", json.dumps(report))

    def test_sent_starts_counting_again_but_keeps_times(self):
        health.count("starts")
        health.count("crashes")
        health.timing("start_ms", 2500)
        health.note("update", "blocked")
        health.sent()
        health._state = None  # as after a restart: read from disk
        report = health.report()
        self.assertEqual((report["starts"], report["crashes"], report["update"]), (0, 0, ""))
        self.assertEqual(report["start_ms"], 2500)

    def test_saved_counts_survive_a_restart(self):
        health.count("stalls", 4)
        health.save()
        health._state = None
        self.assertEqual(health.report()["stalls"], 4)

    def test_tables_stay_small(self):
        for n in range(50):
            health.count_in("error_kinds", f"Error{n} app.py:x")
        self.assertLessEqual(len(health.report()["error_kinds"]), 12)

    def test_library_ranges(self):
        self.assertEqual([health.library_size(n) for n in (10, 5000, 20000, 99999, 300000)],
                         ["<1k", "1-10k", "10-50k", "50-100k", "100k+"])

    def test_goes_with_the_daily_statistics(self):
        shutil.rmtree(telemetry.ROOT, ignore_errors=True)
        health.count("freezes")
        capture = Capture({"ok": True})
        self.assertTrue(telemetry.ping("2.4.5", "nl", opener=capture, now=1_800_000_000, health=health.report(500)))
        body = capture.sent[0][1]
        self.assertEqual(body["health"]["freezes"], 1)
        self.assertEqual(body["health"]["library"], "<1k")
        self.assertEqual(sorted(body), ["health", "id", "language", "version", "windows"])

    def test_nothing_is_sent_when_statistics_are_off(self):
        shutil.rmtree(telemetry.ROOT, ignore_errors=True)
        telemetry.set_sharing(False)
        capture = Capture({"ok": True})
        self.assertFalse(telemetry.ping("2.4.5", "nl", opener=capture, health=health.report()))
        self.assertEqual(capture.sent, [])
        telemetry.set_sharing(True)


if __name__ == "__main__":
    unittest.main()

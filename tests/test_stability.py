"""Stability: files that survive a crash or power cut, a close that always finishes, work handed safely to the
screen thread, and crashes/freezes that end up in the log."""
import json
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from queue import SimpleQueue

import tests as helpers  # noqa: F401  (sets up the temporary app folder)
import catalogue as data

try:
    import tkinter as tk
    _root = tk.Tk()
    _root.destroy()
    DISPLAY = True
except Exception:
    DISPLAY = False


class Files(unittest.TestCase):
    def setUp(self):
        self.folder = helpers.TEMP / "stability"
        self.folder.mkdir(parents=True, exist_ok=True)

    def test_backup_is_kept_and_used_when_the_file_is_damaged(self):
        path = self.folder / "state.json"
        data.write_json(path, {"n": 1}, backup=True)
        data.write_json(path, {"n": 2}, backup=True)
        self.assertEqual(json.loads(data.backup_path(path).read_text()), {"n": 1})
        path.write_text("{\"n\": 3", encoding="utf-8")  # half written
        self.assertEqual(data.read_json_safely(path), {"n": 1})
        path.write_text("", encoding="utf-8")  # emptied by a power cut
        self.assertEqual(data.read_json_safely(path), {"n": 1})

    def test_no_backup_means_the_error_still_shows(self):
        path = self.folder / "alone.json"
        path.write_text("{oops", encoding="utf-8")
        with self.assertRaises(ValueError):
            data.read_json_safely(path)

    def test_damaged_activity_keeps_library_and_provider(self):
        state_path, activity_path = data.STATE, data.ACTIVITY
        try:
            data.STATE = self.folder / "library.json"
            data.ACTIVITY = self.folder / "activity.json"
            source = {"type": "m3u", "url": "http://example.test/list.m3u"}
            item = {"id": "a", "kind": "live", "title": "A", "url": "http://example.test/a"}
            data.save_state({"revision": "r", "library": [item], "source": source})
            data.ACTIVITY.write_text("{broken", encoding="utf-8")
            state = data.load()
            self.assertEqual([i["id"] for i in state["library"]], ["a"])
            self.assertEqual(state["source"]["url"], source["url"])
        finally:
            data.STATE, data.ACTIVITY = state_path, activity_path

    def test_profiles_fall_back_to_backup(self):
        saved = data.PROFILES
        try:
            data.PROFILES = self.folder / "profiles.json"
            first = {"profiles": [{"id": "main", "name": "Lode", "color": 0, "folder": "", "kids": False}],
                     "last": "main"}
            data.save_profiles(first)
            data.save_profiles(dict(first, last="main"))
            data.PROFILES.write_text("", encoding="utf-8")
            self.assertEqual(data.load_profiles()["profiles"][0]["name"], "Lode")
        finally:
            data.PROFILES = saved


@unittest.skipUnless(DISPLAY, "no display (run under xvfb-run on Linux)")
class ScreenThread(unittest.TestCase):
    def test_call_soon_from_another_thread_runs_on_the_screen_thread(self):
        import app
        root = tk.Tk()
        try:
            stub = object.__new__(app.Zono)
            stub.root, stub.results = root, SimpleQueue()
            stub.report_error = lambda *a: self.fail("unexpected error")
            seen = []
            worker = threading.Thread(target=lambda: stub.call_soon(lambda: seen.append(threading.current_thread())))
            worker.start()
            worker.join()
            self.assertEqual(seen, [])  # nothing ran on the worker thread
            app.Zono.poll(stub)
            end = time.monotonic() + 1
            while not seen and time.monotonic() < end:
                root.update()
                time.sleep(0.01)
            self.assertEqual(seen, [threading.main_thread()])
        finally:
            root.destroy()

    def test_close_always_destroys_the_window(self):
        import app
        root = tk.Tk()
        destroyed = []
        root.bind("<Destroy>", lambda e: e.widget is root and destroyed.append(True))

        class Broken:
            def close(self):
                raise RuntimeError("VLC refuses to stop")

        stub = object.__new__(app.Zono)
        stub.root = root
        stub.art_fix_dirty = False
        stub.close_trailer = stub.close_multiview = lambda: None
        stub.recorders, stub.download_jobs, stub.recordings = {}, {}, []
        stub.pip_window, stub.session = None, None
        stub.engine = Broken()
        stub.close_buffer = stub.clear_live_buffers = lambda: None
        stub.remote = type("R", (), {"stop": lambda self: None})()
        stub.workers = stub.art_workers = stub.guide_workers = stub.download_workers = stub.info_workers = \
            ThreadPoolExecutor(max_workers=1)
        errors = []
        stub.report_error = lambda *a: errors.append(a[1])
        flag = data.ROOT / "running.flag"
        data.ROOT.mkdir(parents=True, exist_ok=True)
        flag.write_text("x")
        app.Zono.close(stub)
        self.assertTrue(destroyed)
        self.assertFalse(flag.exists())
        self.assertTrue(any(isinstance(e, RuntimeError) for e in errors))


class CrashWatch(unittest.TestCase):
    @unittest.skipUnless(DISPLAY, "no display (run under xvfb-run on Linux)")
    def test_previous_crash_goes_into_the_log(self):
        import app
        data.ROOT.mkdir(parents=True, exist_ok=True)
        (data.ROOT / "crash.log").write_text("Fatal Python error: Segmentation fault\nThread 0x1 (most recent call first)",
                                             encoding="utf-8")
        root = tk.Tk()
        try:
            app.start_crash_watch(root)
            root.update()
        finally:
            app.stop_crash_watch()
            root.destroy()
        log = data.LOG.read_text(encoding="utf-8", errors="replace")
        self.assertIn("Vorige keer vastgelopen of gecrasht", log)
        self.assertIn("Segmentation fault", log)
        self.assertFalse((data.ROOT / "crash.log").exists())  # nothing new this time: no empty file left behind


if __name__ == "__main__":
    unittest.main()


class Speed(unittest.TestCase):
    def test_garbage_collector_always_comes_back(self):
        import gc
        import app
        self.assertTrue(gc.isenabled())
        with self.assertRaises(ValueError):
            with app.gc_paused():
                self.assertFalse(gc.isenabled())
                raise ValueError("halfway")
        self.assertTrue(gc.isenabled())

    def test_picture_work_two_at_a_time(self):
        import app
        gate = app.PictureGate(at_once=2)
        inside, most = [0], [0]
        lock = threading.Lock()

        def work():
            with gate:
                with lock:
                    inside[0] += 1
                    most[0] = max(most[0], inside[0])
                time.sleep(0.03)
                with lock:
                    inside[0] -= 1
        threads = [threading.Thread(target=work) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(most[0], 2)

    def test_picture_work_waits_while_the_screen_is_busy_but_not_forever(self):
        import app
        gate = app.PictureGate()
        gate.screen_busy(10)  # a screen that stays busy must not stop pictures for good
        began = time.monotonic()
        with gate:
            pass
        waited = time.monotonic() - began
        self.assertGreaterEqual(waited, 0.45)
        self.assertLess(waited, 1.5)

"""Isolate sources without moving the original profile data."""
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import tests as helpers
import catalogue as data


SOURCE_ID = "a" * 32


class StorageFixture(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(folder)
        self.enterContext(patch.multiple(data, ROOT=self.root, PROFILES=self.root / "profiles.json",
                                         STATE=self.root / "library.json", ACTIVITY=self.root / "activity.json",
                                         LEGACY=self.root / "older.json", NOTICE=""))
        self.profile = {"id": "main", "folder": "", "name": "Test"}
        self.assertEqual(data.active_source(self.profile), data.PRIMARY_SOURCE)

class SourceStorage(StorageFixture):
    def test_existing_paths_no_migration_and_late_worker_isolation(self):
        old = {"revision": "old", "library": [{"id": "same", "title": "Original"}],
               "favorites": {"same": {"title": "Original"}}}
        data.save_state(old)
        old_file = data.STATE
        before = old_file.read_bytes()
        (self.root / "watchlists.json").write_text('{"legacy":true}', encoding="utf-8")
        self.profile.update(sources=[{"id": SOURCE_ID, "name": "Other"}], active_source=SOURCE_ID)
        data.use_profile(self.profile)
        self.assertEqual(data.STATE, self.root / "sources" / SOURCE_ID / "library.json")
        self.assertEqual(old_file.read_bytes(), before)
        self.assertEqual(data.load().get("library"), None)
        new = {"revision": "new", "library": [{"id": "same", "title": "Other"}]}
        data.save_state(new)
        data.save_activity(new, {}, {"same": {"time": 23}})
        data.save_state(old, old_file)  # refresh completed after switching
        current = data.load()
        self.assertEqual(current["library"][0]["title"], "Other")
        self.assertEqual(current["progress"]["same"]["time"], 23)
        self.profile["active_source"] = data.PRIMARY_SOURCE
        data.use_profile(self.profile)
        self.assertEqual(data.load()["favorites"]["same"]["title"], "Original")
        self.assertTrue(json.loads((data.STATE.with_name("watchlists.json")).read_text())["legacy"])

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI only")
    def test_windows_protects_and_restores_each_source_credentials(self):
        primary = {"kind": "xtream", "server": "http://127.0.0.1:9",
                   "user": "primary-test", "password": "primary-fixture-secret"}
        secondary = {"kind": "xtream", "server": "http://127.0.0.1:9",
                     "user": "secondary-test", "password": "secondary-fixture-secret"}
        self.profile["sources"] = [{"id": SOURCE_ID, "name": "Second"}]
        for key, source in ((data.PRIMARY_SOURCE, primary), (SOURCE_ID, secondary)):
            self.profile["active_source"] = key
            data.use_profile(self.profile)
            url = f'{source["server"]}/live/{source["user"]}/{source["password"]}/123.ts'
            data.save_state({"source": source, "revision": key, "library": [{"id": "123", "url": url}]})
            raw = data.STATE.read_text(encoding="utf-8")
            self.assertIn("password_dpapi", raw)
            self.assertNotIn(source["password"], raw)
            self.assertNotIn(url, raw)

        for key, source in ((SOURCE_ID, secondary), (data.PRIMARY_SOURCE, primary)):
            self.profile["active_source"] = key
            data.use_profile(self.profile)
            saved = data.load()
            self.assertEqual(saved["source"], source)
            self.assertIn(f'/{source["user"]}/{source["password"]}/', saved["library"][0]["url"])

    def test_bad_source_ids_are_never_paths(self):
        self.profile.update(sources=[{"id": "..", "name": "bad"}, {"id": SOURCE_ID, "name": "Good"},
                                    {"id": SOURCE_ID, "name": "Duplicate"}], active_source="..")
        self.assertEqual(data.active_source(self.profile), data.PRIMARY_SOURCE)
        self.assertEqual(len(data.profile_sources(self.profile)), 2)
        with self.assertRaises(ValueError):
            data.source_folder(self.profile, "..")


def has_display():
    try:
        import tkinter as tk
        root = tk.Tk()
        root.destroy()
    except Exception:
        return False
    return True


@unittest.skipUnless(has_display(), "needs a Tk display")
class SourcePicker(StorageFixture):
    def test_choose_another_source_and_return_through_picker(self):
        import tkinter as tk
        from app import Zono, configure_scale
        from tests.test_ui_smoke import go_offline, restore
        import ui
        import watchlists

        def film(title):
            return {"id": "identical", "kind": "movie", "title": title, "image": "", "url": "", "group": "Movies"}

        other = film("Second source")
        first = film("Original source")
        self.profile["sources"] = [{"id": SOURCE_ID, "name": "Second"}]
        data.use_profile(self.profile)
        old_state = {"revision": "old", "library": [first], "favorites": {"identical": first}}
        data.save_state(old_state)
        data.save_activity(old_state, {"identical": first}, {"identical": {"item": first, "time": 44, "duration": 120}})
        data.write_json(data.STATE.with_name("preferences.json"), {"volume": 24, "sync": False})
        legacy_lists = {"b" * 24: {"name": "Original list", "titles": [watchlists.title_key(first)]}}
        data.write_json(data.STATE.with_name("watchlists.json"), legacy_lists)
        target = data.source_folder(self.profile, SOURCE_ID) / "library.json"
        data.save_state({"revision": "new", "library": [other]}, target)
        data.write_json(target.with_name("preferences.json"), {"volume": 52, "sync_code": "DEMO-SYNC-CODE-0000"})
        helpers.fresh_ui()
        saved_proxies = go_offline()
        self.addCleanup(restore, saved_proxies)
        root = tk.Tk()
        self.addCleanup(root.destroy)
        configure_scale(root)
        app = Zono(root, {"profiles": [self.profile], "last": "main"})

        def pump(seconds=.15):
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                root.update()
                time.sleep(.005)

        def click(text):
            buttons = [w for w in ui.descendants(root) if isinstance(w, ui.Pill) and w.opts["text"] == text]
            self.assertEqual(len(buttons), 1, text)
            buttons[0].fire()
            pump()

        old_callback = []
        release, started = threading.Event(), threading.Event()

        def running():
            started.set()
            return release.wait(5)
        future = app.run(running, old_callback.append, old_callback.append)
        self.addCleanup(release.set)
        self.assertTrue(started.wait(2))
        pump()
        app.select("settings")
        pump()
        click("Bronnen beheren")
        click("Wisselen")
        self.assertEqual(app.raw_library[0]["title"], "Second source")
        self.assertEqual(app.favorites, {})
        self.assertEqual(app.progress, {})
        self.assertEqual(app.watchlists, {})
        self.assertEqual(app.volume, 52)
        self.assertEqual(data.load_profiles()["profiles"][0]["active_source"], SOURCE_ID)
        release.set()
        future.result(timeout=2)
        pump()
        self.assertEqual(old_callback, [])
        self.assertEqual(app.sync_secret(), "")
        app.toggle(other)

        app.show_sources()
        click("Wisselen")
        self.assertEqual(app.raw_library[0]["title"], "Original source")
        self.assertEqual(app.favorites["identical"]["title"], "Original source")
        self.assertEqual(app.progress["identical"]["time"], 44)
        self.assertEqual(app.volume, 24)
        self.assertEqual(app.watchlists, legacy_lists)

        app.show_sources()
        click("Bron toevoegen")
        click("M3U")
        fixture = self.root / "fixture.m3u"
        fixture.write_text("#EXTM3U\n#EXTINF:-1,New source channel\nhttp://127.0.0.1:9/channel.ts\n", encoding="utf-8")
        fields = [w for w in ui.descendants(root) if isinstance(w, tk.Entry) and w.winfo_ismapped()]
        self.assertEqual(len(fields), 4)
        fields[0].insert(0, "My new source")
        fields[2].insert(0, str(fixture))
        click("Bibliotheek laden")
        deadline = time.monotonic() + 4
        while data.active_source(self.profile) in (data.PRIMARY_SOURCE, SOURCE_ID) and time.monotonic() < deadline:
            pump()
        self.assertEqual(app.raw_library[0]["title"], "New source channel")
        self.assertEqual(app.favorites, {})
        self.assertEqual(app.progress, {})
        self.assertEqual(data.profile_sources(self.profile)[-1]["name"], "My new source")
        self.assertTrue(target.is_file())
        self.assertTrue((self.root / "library.json").is_file())

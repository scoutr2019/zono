"""First-launch source onboarding; uses throwaway app data and a local test M3U."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


def launch_case(mode, setup):
    # The script entry point bypasses tests/__init__.py; LOCALAPPDATA selects this launch's test profile.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    import tkinter as tk
    import app

    if sys.platform != "win32":
        app.claim_single_instance = lambda: True
        tk.Tk.iconbitmap = lambda *_, **__: None
    app.netfix.enable = lambda: None
    app.size_window = lambda root: root.geometry("1280x800+20+20")
    original_zono = app.Zono

    def unexpected_request(*_):
        raise AssertionError("Onboarding must not contact a provider by itself")

    app.data.catalog = app.data.fetch = unexpected_request

    class TestZono(original_zono):
        def __init__(self, root, profiles):
            super().__init__(root, profiles)
            root.after_idle(lambda: root.after(150, self.probe))
            root.after(10000, self.timeout)

        def finish(self):
            print(f"PASS {mode}", flush=True)
            self.close()

        def timeout(self):
            print("Timed out waiting for the local playlist", file=sys.stderr, flush=True)
            self.close()

        def visible(self, cls, text=None, parent=None):
            return [w for w in app.ui.descendants(parent or self.root) if isinstance(w, cls) and w.winfo_viewable()
                    and (text is None or (w.opts["text"] if cls is app.Pill else w.cget("text")) == text)]

        def click(self, text):
            matches = self.visible(app.Pill, text)
            assert len(matches) == 1, (text, len(matches))
            matches[0].fire()
            self.root.update_idletasks()

        def probe(self):
            if mode in ("skip", "connect"):
                if not self.sheet_close or not self.visible(app.Pill, "Later"):
                    self.root.after(25, self.probe)
                    return
                assert not self.visible(tk.Entry), "Credentials must not be requested before clicking"
                self.click("Later" if mode == "skip" else "Bron koppelen")
                if mode == "skip":
                    assert not self.sheet_close
                    assert not app.data.STATE.exists()
                    self.finish()
                    return
            else:
                assert not self.sheet_close, "Returning profiles shouldn't see the welcome prompt"
                if mode == "existing":
                    assert self.profile["name"] == "Existing profile"
                    assert self.preferences["volume"] == 53
                    self.finish()
                    return
                self.select("settings")
                self.root.update_idletasks()
                self.click("Bron koppelen")
            passwords = self.visible(tk.Label, "Wachtwoord")
            assert self.sheet_close and len(passwords) == 1
            form = passwords[0].master
            entries = self.visible(tk.Entry, parent=form)
            assert len(entries) == 3 and all(not entry.get() for entry in entries)
            if mode == "connect":
                self.finish()
                return
            self.click("M3U")
            fields = self.visible(tk.Entry, parent=form)
            assert len(fields) == 3
            fields[1].insert(0, setup)
            self.click("Bibliotheek laden")
            self.root.after(25, self.wait_for_library)

        def wait_for_library(self):
            if not self.raw_library:
                self.root.after(25, self.wait_for_library)
                return
            assert len(self.raw_library) == 1 and self.raw_library[0]["title"] == "Testzender"
            assert not self.sheet_close
            self.finish()

    app.Zono = TestZono
    app.main()


@unittest.skipUnless(os.name == "nt" or os.getenv("DISPLAY"), "needs a Tk display")
class FirstSource(unittest.TestCase):
    def launch(self, home, mode, setup=""):
        env = dict(os.environ, LOCALAPPDATA=str(home), APPDATA=str(home), ZONO_LANGUAGE="nl")
        result = subprocess.run([sys.executable, __file__, mode, str(setup)], env=env, text=True,
                                capture_output=True, timeout=16, check=False)
        app_log = Path(home) / "Zono" / "zono.log"
        self.assertIn(f"PASS {mode}", result.stdout, result.stderr + "\n" +
                      (app_log.read_text(encoding="utf-8") if app_log.exists() else ""))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_skip_restart_and_add_from_settings(self):
        with tempfile.TemporaryDirectory() as home:
            self.launch(home, "skip")
            playlist = Path(home) / "test.m3u"
            playlist.write_text("#EXTM3U\n#EXTINF:-1,Testzender\nhttp://127.0.0.1:9/local.ts\n", encoding="utf-8")
            self.launch(home, "manual", playlist)
            state = json.loads((Path(home) / "Zono" / "library.json").read_text(encoding="utf-8"))
            self.assertEqual(len(state["library"]), 1)

    def test_accept_opens_existing_source_form(self):
        with tempfile.TemporaryDirectory() as home:
            self.launch(home, "connect")
            self.assertFalse((Path(home) / "Zono" / "library.json").exists())

    def test_existing_profile_is_not_prompted_or_replaced(self):
        with tempfile.TemporaryDirectory() as home:
            owned = Path(home) / "Zono"
            owned.mkdir()
            profile = {"id": "test", "name": "Existing profile", "folder": "", "color": 0, "kids": False}
            (owned / "profiles.json").write_text(json.dumps({"profiles": [profile], "last": "test"}), encoding="utf-8")
            (owned / "preferences.json").write_text(json.dumps({"volume": 53}), encoding="utf-8")
            self.launch(home, "existing")
            self.assertEqual(json.loads((owned / "profiles.json").read_text(encoding="utf-8"))["profiles"], [profile])


if __name__ == "__main__":
    launch_case(*sys.argv[1:])

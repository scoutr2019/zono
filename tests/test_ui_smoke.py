"""Starts the real Zono window with a fake video engine and a fake provider, walks through every screen and
fails when anything lands in the error log. Needs a display (on Linux: run under xvfb-run)."""
import json
import os
import time
import unittest

import tests as helpers
from tests import fakes

PROXY_KEYS = ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "NO_PROXY", "no_proxy")


def go_offline():
    """Every network request must fail fast: send all traffic to a closed local port. Returns the old settings."""
    import urllib.request
    saved = {key: os.environ.get(key) for key in PROXY_KEYS}
    for key in PROXY_KEYS[:4]:
        os.environ[key] = "http://127.0.0.1:9"
    for key in PROXY_KEYS[4:]:
        os.environ.pop(key, None)
    urllib.request._opener = None  # urlopen() remembers the proxy settings of its first call
    return saved


def restore(saved):
    import urllib.request
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    urllib.request._opener = None

try:
    import tkinter as tk
    _root = tk.Tk()
    _root.destroy()
    DISPLAY = True
except Exception:
    DISPLAY = False


@unittest.skipUnless(DISPLAY, "no display (run under xvfb-run on Linux)")
class Smoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.saved_proxies = go_offline()
        folder = helpers.TEMP / "Zono"
        folder.mkdir(parents=True, exist_ok=True)
        items = fakes.library()
        (folder / "profiles.json").write_text(json.dumps(
            {"profiles": [{"id": "main", "name": "Test", "color": 0, "folder": "", "kids": False}], "last": "main"}))
        (folder / "library.json").write_text(json.dumps(
            {"revision": "t", "library": items, "source": fakes.SOURCE, "favorites": {items[0]["id"]: items[0]},
             "progress": {items[500]["id"]: {"item": items[500], "time": 1800, "duration": 5400, "updated": 1}}}))
        import catalogue as data
        import app
        data.details = fakes.details
        data.guide = data.full_guide = fakes.guide
        data.episodes = lambda source, sid: fakes.details(source, {"id": sid, "kind": "series"})[1]
        app.Player = fakes.FakePlayer
        app.webview.available = lambda: False
        cls.data, cls.app = data, app
        helpers.fresh_ui()
        cls.root = tk.Tk()
        app.configure_scale(cls.root)
        cls.root.geometry("1360x860+0+0")
        cls.zono = app.Zono(cls.root, data.load_profiles())
        cls.pump(1.0)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.zono.stop_playback()
        except Exception:
            pass
        cls.root.destroy()
        restore(cls.saved_proxies)

    @classmethod
    def pump(cls, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            cls.root.update()
            time.sleep(0.01)

    def assert_clean(self, step):
        log = self.data.LOG
        text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
        # notices ("Melding: ...", e.g. the guide could not be fetched offline) are fine; errors are not
        errors = "\n\n".join(b for b in text.split("\n\n") if b.strip() and "Melding:" not in b)
        self.assertEqual(errors, "", f"error after: {step}\n{text}")

    def test_1_every_page(self):
        for tab in ("home", "live", "guide", "movie", "series", "favorites", "downloads", "settings", "home"):
            self.zono.select(tab)
            self.pump(0.6)
            self.assert_clean(f"page {tab}")

    def test_2_details(self):
        z = self.zono
        z.show_detail(z.by_kind["movie"][0])
        self.pump(0.8)
        z.show_detail(z.by_kind["series"][0])
        self.pump(0.8)
        z.back()
        self.pump(0.4)
        self.assert_clean("details")

    def test_3_search(self):
        z = self.zono
        z.open_search()
        self.pump(0.3)
        for letter in "film 12":
            z.search_var.set(z.search_var.get() + letter)
            self.pump(0.2)
        z.show_search_page()
        self.pump(0.6)
        z.close_search()
        self.assert_clean("search")

    def test_3a_poster_info_stays_on_the_catalogue(self):
        z = self.zono
        for tab in ("movie", "series"):
            z.select(tab)
            self.pump(0.55)
            page = z.content
            button = next(w for w in self.app.ui.descendants(page)
                          if isinstance(w, self.app.Pill) and w.opts.get("icon") == "info")
            button.fire()
            self.pump(0.65)
            self.assertIs(z.content, page)
            self.assertIsNone(z.detail_item)
            labels = [str(w.cget("text")) for w in self.app.ui.descendants(z.main)
                      if isinstance(w, self.app.tk.Label)]
            self.assertTrue(any("Een verhaal over een stad aan zee." in t for t in labels))
            self.assertTrue(any("Mysterie" in t and "2024" in t for t in labels))
            self.assertTrue(any("Emma Claes" in t for t in labels))
            z.sheet_close()
            self.pump(0.15)
            self.assertIs(z.content, page)
        z.show_quick_info({"id": "no-meta", "kind": "movie", "title": "No metadata"})
        self.pump(0.15)
        labels = [str(w.cget("text")) for w in self.app.ui.descendants(z.main)
                  if isinstance(w, self.app.tk.Label)]
        self.assertIn(self.app.T("Geen beschrijving beschikbaar."), labels)
        z.sheet_close()
        self.assert_clean("quick information")

    def test_3a1_search_scope_matches_in_dropdown_and_full_results(self):
        z = self.zono
        actual_rows, actual_results, looked_in_guide = [], [], []
        real_row, real_section = z.search_row, z.section
        real_live, real_guide_view = z.live_view, z.guide_view
        filters = z.preferences.pop("vod_filters", None)

        def row(panel, item, width, lives):
            actual_rows.append(item)
            return real_row(panel, item, width, lives)

        def section(title, entries, *args, **kwargs):
            if z.query.get() and kwargs.get("grid"):
                actual_results.extend(entries)
            return real_section(title, entries, *args, **kwargs)

        def observed_live(view):
            def render(pool, entries):
                if z.query.get():
                    actual_results.extend(entries)
                return view(pool, entries)
            return render

        def guide(query):
            looked_in_guide.append(query)
            return 0

        try:
            z.search_row, z.section = row, section
            z.live_view, z.guide_view = observed_live(real_live), observed_live(real_guide_view)
            z.guide_results = guide
            for tab, expected in (("movie", {"movie"}), ("series", {"series"}), ("live", {"live"}),
                                  ("guide", {"live"}), ("home", {"movie", "series", "live"})):
                with self.subTest(tab=tab):
                    z.select(tab)
                    self.pump(.25)
                    actual_rows.clear()
                    actual_results.clear()
                    looked_in_guide.clear()
                    z.open_search()
                    self.pump(.25)
                    z.search_var.set("0")  # matches Film, Serie and Kanaal in the same catalogue
                    self.pump(.3)
                    self.assertEqual({i["kind"] for i in actual_rows}, expected)
                    self.root.focus_force()
                    z.search.focus_force()
                    self.pump(.06)
                    z.search_move(-1, absolute=True)  # real mouse can be sitting over the dropdown in CI
                    z.search.event_generate("<Return>")
                    self.pump(.5)
                    self.assertEqual(z.query.get(), "0")
                    self.assertEqual({i["kind"] for i in actual_results}, expected)
                    self.assertEqual(bool(looked_in_guide), tab == "home")
                    if tab == "movie":
                        item = actual_results[0]
                        z.card_action(item)()
                        self.pump(.2)
                        z.back()
                        self.pump(.5)
                        self.assertEqual(z.query.get(), "0")
                        self.assertEqual({i["kind"] for i in actual_results}, expected)
        finally:
            del z.search_row, z.section, z.live_view, z.guide_view, z.guide_results
            if filters is not None:
                z.preferences["vod_filters"] = filters
            z.select("home")
        self.assert_clean("scoped search")

    def test_3a1a_fast_enter_never_activates_a_stale_search_row(self):
        z = self.zono
        z.select("movie")
        try:
            z.open_search()
            z.search_var.set("film nummer")
            self.pump(.45)
            z.search_move(0, absolute=True)  # independent of the desktop pointer hovering over a result
            self.assertEqual(z.search_index, 0)
            z.search_var.set("geen-zono-trefwoorden")
            z.search_activate()
            self.pump(.35)
            self.assertIsNone(z.detail_item)
            self.assertEqual(z.query.get(), "geen-zono-trefwoorden")
            z.open_search()
            z.search_var.set("film")
            z.select("series")
            self.assertFalse(z.search_open)
            self.assertFalse(z.search_var.get())
        finally:
            z.select("home")
        self.assert_clean("stale search keyboard input")

    def test_3a2_vod_filters_from_the_real_controls(self):
        z = self.zono
        z.select("movie")
        self.pump(0.35)
        matches = [it for it in z.by_kind["movie"] if self.app.vod_filters.release_year(it) == "2024"]
        self.assertGreater(len(matches), 2)
        watched = matches[0]
        saved = z.watched.copy()
        real_section, captured = z.section, []

        def observed(title, entries, *args, **kwargs):
            if kwargs.get("grid"):
                captured.append(list(entries))
            return real_section(title, entries, *args, **kwargs)

        try:
            z.watched[watched["id"]] = 1
            z.section = observed
            button = next(w for w in self.app.ui.descendants(z.content)
                          if isinstance(w, self.app.Pill) and w.opts["text"] == self.app.T("Filters"))
            button.fire()
            self.pump(0.15)
            nodes = list(self.app.ui.descendants(z.main))
            field = next(w for w in nodes if isinstance(w, self.app.tk.Entry) and w is not z.search
                         and w.winfo_ismapped())
            field.insert(0, "2024")
            next(w for w in nodes if isinstance(w, self.app.Switch)).toggle()
            next(w for w in nodes if isinstance(w, self.app.Pill)
                 and w.opts["text"] == self.app.T("Toepassen")).fire()
            self.pump(0.35)
            self.assertEqual(z.preferences["vod_filters"], {"year": "2024", "unwatched": True})
            self.assertTrue(captured[-1])
            self.assertNotIn(watched["id"], {it["id"] for it in captured[-1]})
            self.assertEqual({self.app.vod_filters.release_year(it) for it in captured[-1]}, {"2024"})
            shown = []
            real_row = z.search_row
            def record_row(panel, item, width, lives):
                shown.append(item)
                return real_row(panel, item, width, lives)
            z.search_row = record_row
            try:
                z.open_search()
                z.search_var.set("film")
                self.pump(.4)
                self.assertTrue(shown)
                self.assertEqual({self.app.vod_filters.release_year(it) for it in shown}, {"2024"})
                self.assertNotIn(watched["id"], {it["id"] for it in shown})
            finally:
                z.close_search()
                del z.search_row
            z.query.set("film")
            self.pump(0.5)
            self.assertTrue(captured[-1])
            self.assertEqual({self.app.vod_filters.release_year(it) for it in captured[-1]}, {"2024"})
        finally:
            del z.section
            z.watched = saved
            z.remember_preference("vod_filters", {})
            z.select("home")
        self.assert_clean("catalogue filters")

    def test_3a3_watchlists_from_poster_to_saved_list(self):
        from unittest.mock import patch

        z, app = self.zono, self.app
        path = self.data.STATE.with_name("watchlists.json")
        initial = z.watchlists
        z.watchlists = {}

        def click(text, icon=None, parent=None):
            nodes = app.ui.descendants(parent or z.main)
            next(w for w in nodes if isinstance(w, app.Pill) and w.winfo_ismapped()
                 and (text is None or w.opts["text"] == app.T(text))
                 and (icon is None or w.opts.get("icon") == icon)).fire()
            self.pump(0.35)

        def name(value):
            field = next(w for w in app.ui.descendants(z.main) if type(w) is tk.Entry
                         and w is not z.search and w.winfo_ismapped())
            field.delete(0, "end")
            field.insert(0, value)
            click("Opslaan")

        try:
            z.select("movie")
            self.pump(0.35)
            catalogue = z.content
            click(None, "info", catalogue)
            click("Kijklijst")
            name("Weekend")
            self.assertIs(z.content, catalogue)
            lid, = z.watchlists
            saved, = z.watchlists[lid]["titles"]
            self.assertEqual(app.watchlists.normalize(json.loads(path.read_text(encoding="utf-8"))), z.watchlists)
            self.assertIsNone(z.watchlist_index)
            z.nav["watchlists"].fire()
            self.pump(0.4)
            self.assertEqual(z.watchlist_index[saved]["kind"], "movie")
            click("Naam wijzigen", parent=z.content)
            name("Weekendfilms")
            self.assertEqual(z.watchlists[lid]["name"], "Weekendfilms")
            click(None, "info", z.content)
            click("Kijklijst")
            click("Uit lijst halen")
            self.assertEqual(z.watchlists[lid]["titles"], [])
            z.select("series")
            self.pump(0.35)
            click(None, "info", z.content)
            click("Kijklijst")
            click("Aan lijst toevoegen")
            series_key, = z.watchlists[lid]["titles"]
            z.select("watchlists")
            self.pump(0.4)
            self.assertEqual(z.watchlist_index[series_key]["kind"], "series")
            with patch.object(app.messagebox, "askyesno", return_value=True):
                click("Verwijderen", parent=z.content)
            self.assertEqual(z.watchlists, {})
            self.assert_clean("watchlist create, rename, add, remove and delete")
        finally:
            if z.sheet_close:
                z.sheet_close()
            z.watchlists = initial
            z.watchlist_id = None
            path.unlink(missing_ok=True)
            self.data.backup_path(path).unlink(missing_ok=True)
            z.select("home")

    def test_3b_search_pictures_do_not_wait_for_the_page(self):
        """The little posters in the search box have their own workers: a page full of slow posters underneath
        made them wait (the search seemed not to load)."""
        import threading
        z = self.zono
        z.select("home")
        self.pump(0.5)
        gate = threading.Event()
        blocked = [z.art_workers.submit(gate.wait, 30) for _ in range(12)]  # every page poster worker stuck
        try:
            z.logo_cache.clear()  # not from an earlier search: they must really load now
            z.open_search()
            self.pump(0.3)
            z.search_var.set("film")
            z.update_suggestions()
            self.assertTrue(z.search_rows)
            placeholder = {str(r.winfo_children()[0].cget("image")) for r in z.search_rows}

            def waiting():
                return [r for r in z.search_rows if str(r.winfo_children()[0].cget("image")) in placeholder]
            end = time.monotonic() + 6
            while time.monotonic() < end and waiting():
                self.pump(0.05)
            self.assertEqual(waiting(), [], "the search posters loaded while the page's workers were busy")
        finally:
            gate.set()
            for job in blocked:
                job.result(timeout=5)
            z.close_search()
        self.pump(0.3)
        self.assert_clean("search pictures")

    def test_4_play_episode_and_player(self):
        z = self.zono
        _, episodes = fakes.details(None, {"id": "s0", "kind": "series"})
        self.assertTrue(z.play(episodes[0], episodes), "the episode should start")
        self.assertIsNotNone(z.session)
        z.expand_player()
        self.pump(2.5)  # several player clock ticks: progress, up-next and intro cards
        z.stop_playback()
        self.pump(0.5)
        self.assert_clean("player")

    def test_4a_series_track_choices_follow_the_next_episode(self):
        from unittest.mock import patch

        class EpisodePlayer(fakes.FakePlayer):
            def open(self, url, options=()):
                self.base = 30 if url.endswith("/12.mp4") else 10
                self.selected = {"audio": self.base, "subtitles": self.base + 2}

            def tracks(self, kind):
                if kind == "audio":
                    return [(self.base, "Nederlands"), (self.base + 1, "English")]
                return [(-1, "Disable"), (self.base + 2, "Nederlands")]

            def current_track(self, kind):
                return self.selected[kind]

            def set_track(self, kind, track):
                self.selected[kind] = track

        z, app = self.zono, self.app
        _, episodes = fakes.details(None, {"id": "series-test", "kind": "series"})
        episodes = [dict(episode, series="Series test", series_sid="test") for episode in episodes]
        old = z.series_track_choices
        z.series_track_choices = {}
        z.stop_playback()
        old_engine, z.engine = z.engine, None
        path = self.data.STATE.with_name("series-tracks.json")
        old_contents = path.read_bytes() if path.exists() else None
        try:
            with patch.object(app, "Player", EpisodePlayer):
                z.open_player(episodes[0], episodes)
                self.pump(0.5)

                def choose(label):
                    event = type("Event", (), {"keysym": "s", "char": "s", "widget": self.root, "state": 0})()
                    if not any(w.winfo_ismapped() and str(w.cget("text")) == app.T("Ondertitels en audio")
                               for w in app.ui.descendants(z.player_view) if isinstance(w, tk.Label)):
                        z.player_keys(event)
                        self.pump(0.2)
                    row = next(w for w in app.ui.descendants(z.player_view)
                               if isinstance(w, tk.Label) and w.winfo_ismapped() and str(w.cget("text")) == label)
                    row.event_generate("<ButtonRelease-1>")
                    self.pump(0.6)

                choose("English")
                choose(app.T("Uit"))
                key = app.series_tracks.series_key(z.source, episodes[0])
                z.series_track_choices = app.series_tracks.normalize(json.loads(path.read_text(encoding="utf-8")))
                self.assertEqual(z.series_track_choices[key]["subtitles"], app.series_tracks.OFF)
                z.open_player(episodes[1], episodes)
                self.pump(1.3)
                self.assertEqual(z.engine.current_track("audio"), 31)
                self.assertEqual(z.engine.current_track("subtitles"), -1)
                z.open_player(dict(episodes[2], series_sid="other"), episodes)
                self.pump(0.9)
                self.assertEqual(z.engine.current_track("audio"), 10)
                self.assertEqual(z.engine.current_track("subtitles"), 12)
                self.assert_clean("series track preferences")
        finally:
            z.stop_playback()
            if z.engine:
                z.engine.close()
            z.engine = old_engine
            z.series_track_choices = old
            if old_contents is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(old_contents)

    def test_4b_escape_from_full_screen_after_controls_hid(self):
        """Bug from a user (2.2.1): Esc in full screen, after the controls had hidden themselves, crashed with
        'window isn't packed'."""
        z = self.zono
        _, episodes = fakes.details(None, {"id": "s0", "kind": "series"})
        z.play(episodes[0], episodes)
        z.expand_player(fullscreen=True)
        self.pump(3.2)  # the controls hide after 2.6 s in full screen
        z.player_keys(type("Event", (), {"keysym": "Escape", "char": "", "widget": self.root, "state": 0})())
        self.pump(0.5)
        z.stop_playback()
        self.pump(0.3)
        self.assert_clean("escape from full screen")

    def test_5_live_channel(self):
        z = self.zono
        z.select("live")
        self.pump(0.5)
        z.live_jump(3)
        self.pump(1.5)
        self.assertTrue(z.session and z.session["live"], "the channel should play")
        z.live_nav(1)
        self.pump(1.0)
        z.stop_playback()
        self.pump(0.3)
        self.assert_clean("live tv")

    def test_4_sleep_timer_uses_player_controls_and_blocks_autonext(self):
        from unittest.mock import patch

        z, app = self.zono, self.app
        _, episodes = fakes.details(None, {"id": "sleep-test", "kind": "series"})
        episodes = [dict(e, series="Sleep timer test", series_sid="sleep-test") for e in episodes[:2]]

        def button(root, **opts):
            return next(w for w in app.ui.descendants(root) if isinstance(w, app.Pill)
                        and all(w.opts.get(key) == value for key, value in opts.items()))

        def tick():
            if z.tick_job:
                z.root.after_cancel(z.tick_job)
                z.tick_job = None
            z.session_tick()

        z.stop_playback()
        try:
            z.open_player(episodes[0], episodes)
            timer = button(z.player_view, icon="clock")
            timer.fire()
            with patch.object(app, "monotonic", return_value=100):
                button(z.player_view, text="30 min").fire()
            self.assertEqual(z.sleep_deadline, 1900)
            self.assertEqual(timer.opts["kind"], "accent")

            timer.fire()
            button(z.player_view, text="Slaaptimer annuleren").fire()
            self.assertIsNone(z.sleep_deadline)
            self.assertEqual(timer.opts["kind"], "bare")

            timer.fire()
            button(z.player_view, text="Na deze aflevering").fire()
            self.assertIs(z.sleep_episode, z.session)
            z.session["count_until"] = app.monotonic() - 1
            with patch.object(z.engine, "media_player_get_time", return_value=6_710_000):
                tick()
            self.assertIs(z.sleep_episode, z.session)
            self.assertNotIn("count_until", z.session)
            self.assertEqual(z.session["item"]["id"], episodes[0]["id"])

            with patch.object(z.engine, "media_player_get_state", return_value=6):
                tick()
            self.assertIsNone(z.session)
            self.assertIsNone(z.sleep_episode)
            self.assertIn(episodes[0]["id"], z.watched)

            z.open_player(episodes[1], episodes)
            timer = button(z.player_view, icon="clock")
            timer.fire()
            button(z.player_view, text="15 min").fire()
            with patch.object(app, "monotonic", return_value=z.sleep_deadline):
                tick()
            self.assertIsNone(z.session)
            self.assertIsNone(z.sleep_deadline)
        finally:
            z.stop_playback()
        self.assert_clean("sleep timer")

    def test_6_sheets(self):
        z = self.zono
        z.select("home")
        self.pump(0.4)
        z.edit_home()
        self.pump(0.5)
        z.edit_countries()
        self.pump(0.5)
        z.show_log()
        self.pump(0.5)
        self.assert_clean("sheets")

    def test_7_scrolling(self):
        z = self.zono
        z.select("movie")
        self.pump(0.4)
        for _ in range(6):
            z.smooth_scroll(self.app.S(400))
            self.pump(0.25)
        self.assert_clean("scrolling")

    def test_7a_show_more_adds_to_the_page(self):
        z = self.zono
        for tab in ("movie", "series"):
            with self.subTest(tab=tab):
                z.select(tab)
                self.pump(0.7)
                page = z.content
                grid = [w for block in page.winfo_children() for w in block.winfo_children()
                        if isinstance(w, self.app.tk.Frame)]
                button = next(w for block in page.winfo_children() for w in block.winfo_children()
                              if isinstance(w, self.app.Pill) and w.opts["text"].startswith("Meer tonen"))

                def cards(frames=grid):
                    return sum(len(frame.grid_slaves()) for frame in frames if frame.winfo_exists())

                self.assertEqual(button.pack_info()["anchor"], "center")
                self.assertEqual(cards(), self.app.CATALOGUE_PAGE_SIZE)
                self.assertIsNone(z.grow_page)
                z.canvas.yview_moveto(1.0)
                for _ in range(10):
                    z.canvas.event_generate("<MouseWheel>", delta=-240)
                    self.pump(0.025)
                self.pump(0.4)
                self.assertEqual(cards(), self.app.CATALOGUE_PAGE_SIZE, "scrolling must not load posters")
                top = z.canvas.canvasy(0)
                button.fire()
                button.fire()
                self.pump(0.7)
                self.assertIs(z.content, page)
                self.assertEqual(cards(), 2 * self.app.CATALOGUE_PAGE_SIZE)
                self.assertAlmostEqual(z.canvas.canvasy(0), top, delta=2)
                self.assert_clean(f"manual {tab} pagination")

    def test_7aa_detail_back_restores_catalogue(self):
        z = self.zono
        original_filters = z.preferences.get("vod_filters")
        try:
            z.preferences["vod_filters"] = {"unwatched": True}
            for tab in ("movie", "series", "search"):
                with self.subTest(tab=tab):
                    z.select("home" if tab == "search" else tab)
                    if tab == "search":
                        z.open_search()
                        z.search_var.set("film nummer")
                        z.show_search_page()
                        self.pump(.9)
                        pool = z.by_kind["movie"]
                    else:
                        pool = z.by_kind[tab]
                        z.category = pool[0]["group"]
                        z.reset_view()
                        self.pump(.7)
                    more = next(w for w in self.app.ui.descendants(z.content)
                                if isinstance(w, self.app.Pill) and w.opts["text"].startswith("Meer tonen"))
                    more.fire()
                    self.pump(.8)
                    query, category, limit = z.query.get(), z.category, z.limit
                    self.assertGreater(limit, 30)
                    z.canvas.yview_moveto(.41)
                    self.pump(.15)
                    top = z.canvas.canvasy(0)
                    self.assertGreater(top, 0)
                    z.card_action(pool[0])()
                    self.pump(.2)
                    self.assertIsNotNone(z.detail_item)
                    z.escape(type("Event", (), {"widget": z.content})())
                    self.pump(.9)
                    self.assertIsNone(z.detail_item)
                    self.assertEqual((z.query.get(), z.category, z.limit), (query, category, limit))
                    self.assertEqual(z.preferences["vod_filters"], {"unwatched": True})
                    restored, = [w for w in self.app.ui.descendants(z.content)
                                 if isinstance(w, self.app.Pill) and w.opts["text"] == "Filters  ·  1"]
                    self.assertTrue(restored.winfo_exists())
                    self.assertAlmostEqual(z.canvas.canvasy(0), top, delta=1)
                    self.assert_clean(f"return to {tab} catalogue")
        finally:
            if original_filters is None:
                z.preferences.pop("vod_filters", None)
            else:
                z.preferences["vod_filters"] = original_filters
            z.select("home")

    def test_7b_scrolling_glides_and_stops(self):
        """Scrolling moves by the pixel (a 24 px step made it jump) and the animation ends on its target."""
        z = self.zono
        z.select("home")
        self.pump(1.5)
        z.canvas.yview_moveto(0)
        self.pump(0.2)
        z.smooth_scroll(137)  # not a multiple of any step
        self.pump(1.2)
        total = z.canvas.bbox("all")[3]
        self.assertIsNone(z.scroll_job, "the scroll animation should have stopped")
        self.assertAlmostEqual(z.canvas.yview()[0] * total, 137, delta=1.5)
        self.assertFalse(z.scrolling())

    def test_7c_home_rows_are_light(self):
        """Rows draw their cards on one canvas: hundreds of widgets made scrolling stutter on Windows."""
        z = self.zono
        z.select("home")
        self.pump(1.5)

        def count(widget):
            return 1 + sum(count(child) for child in widget.winfo_children())
        self.assertLess(count(z.content), 200)

    def test_7ca_resume_is_built_before_secondary_home_rows(self):
        z = self.zono
        z.select("home")
        texts = lambda: {w.cget("text") for w in self.app.ui.descendants(z.content)
                         if isinstance(w, self.app.tk.Label)}
        self.assertIn("Verder kijken", texts())
        self.assertNotIn("Nieuw toegevoegd", texts())
        self.pump(1.0)
        self.assertIn("Nieuw toegevoegd", texts())
        z.select("home")
        z.select("movie")  # queued work from the old home must not draw into Films
        self.pump(0.7)
        self.assertNotIn("Verder kijken", texts())
        self.assertNotIn("Nieuw toegevoegd", texts())

    def test_7cb_background_refresh_targets_the_same_cached_profile(self):
        z = self.zono
        profile, state = z.profile, z.state
        original_refresh = z.refresh_library
        remembered = z.refreshed_profiles.copy()
        calls = []
        z.refresh_library = lambda **options: calls.append(options)
        try:
            z.refreshed_profiles.discard((profile["id"], self.data.active_source(profile)))
            z.refresh_cached_profile(profile, {})
            z.refresh_cached_profile(dict(profile), state)
            self.assertEqual(calls, [])
            z.refresh_cached_profile(profile, state)
            z.refresh_cached_profile(profile, state)
            self.assertEqual(calls, [{"silent": True, "quiet_toast": True}])
        finally:
            z.refreshed_profiles = remembered
            z.refresh_library = original_refresh

    def test_7d_measure_catalogue(self):
        z = self.zono
        run_step = z.scroll_step
        stamps = []

        def observed():
            stamps.append(time.perf_counter())
            run_step()

        z.scroll_step = observed
        try:
            for tab in ("movie", "series"):
                for _ in range(3):
                    opened = time.perf_counter()
                    z.select(tab)
                    self.root.update()
                    while z.deferred or z.defer_job:
                        self.root.update()
                        time.sleep(.001)
                    opened_ms = (time.perf_counter() - opened) * 1000
                    stamps.clear()
                    for _ in range(65):
                        z.canvas.event_generate("<MouseWheel>", delta=-240)
                        until = time.perf_counter() + .018
                        while time.perf_counter() < until:
                            self.root.update()
                            time.sleep(.001)
                    gaps = sorted((b - a) * 1000 for a, b in zip(stamps, stamps[1:]))
                    self.assertGreater(len(gaps), 15)
                    print(f"CATALOGUE_PAGE {tab} open_ms={opened_ms:.1f} "
                          f"p95_ms={gaps[int(len(gaps)*.95)]:.1f} max_ms={gaps[-1]:.1f} "
                          f"loaded={z.limit}", flush=True)
                    self.pump(.55)
        finally:
            del z.scroll_step

    def test_8b_updates_button(self):
        """Sidebar button under Settings: shows it is searching, and opens the restart panel when an update is ready."""
        z = self.zono
        button = z.nav["updates"]
        z.update_state = "checking"
        z.refresh_update_status()
        self.assertFalse(button.enabled)
        z.update_info, z.update_state = {"version": "9.9.9", "notes": "- Test"}, "ready"
        z.refresh_update_status()
        self.assertTrue(button.enabled)
        os.environ["ZONO_TEST_UPDATER"] = "1"  # from source Zono normally skips updates
        try:
            button.fire()
        finally:
            os.environ.pop("ZONO_TEST_UPDATER", None)
        self.pump(0.4)
        self.assertTrue(z.sheet_close, "the update panel should open")
        z.sheet_close()
        z.update_info, z.update_state = None, "idle"
        z.refresh_update_status()
        self.pump(0.3)
        self.assert_clean("updates button")

    def test_8b2_update_while_watching_is_offered_afterwards(self):
        """An update that arrives during a film: a short note, and the panel once the film stops."""
        z = self.zono
        _, episodes = fakes.details(None, {"id": "s0", "kind": "series"})
        z.play(episodes[0], episodes)
        self.pump(0.5)
        z.update_info, z.update_state = {"version": "9.9.9", "notes": "- Test"}, "ready"
        z.show_update_ready()
        self.assertFalse(z.sheet_close, "never a panel in the middle of watching")
        self.assertTrue(z.update_waiting)
        z.stop_playback()
        self.pump(0.3)
        z.offer_waiting_update()
        self.pump(0.3)
        self.assertTrue(z.sheet_close, "the update panel comes once the film stopped")
        z.sheet_close()
        z.update_info, z.update_state, z.update_waiting = None, "idle", False
        z.refresh_update_status()
        self.pump(0.3)
        self.assert_clean("update while watching")

    def test_8b3_download_progress_on_the_button(self):
        z = self.zono
        z.show_update_progress(45)
        self.assertIn("45", z.nav["updates"].opts["text"])
        z.update_state = "idle"
        z.refresh_update_status()

    def test_8b4_search_button_follows_every_slide(self):
        """The round search button is drawn onto the slide behind it: after every slide change (and after the page
        was rebuilt) it must use that slide, not an earlier one (it kept a previous slide's colour)."""
        z = self.zono
        for _ in range(2):
            z.select("home")
            self.pump(0.8)
            canvas = z.hero_canvas
            for index in range(min(4, len(canvas.items))):
                z.feature(canvas, index)
                self.pump(0.5)
                self.assertEqual(z.search_look_key[-1], canvas.look_token, f"slide {index}")

    def test_8b5_store_edition_leaves_updates_to_the_store(self):
        """Zono from the Microsoft Store: no own updater (the Store updates it), and Settings says so."""
        import webbrowser
        z, app = self.zono, self.app
        opened = []
        saved_store, saved_open = app.STORE, webbrowser.open
        app.STORE, webbrowser.open = "Zono.Zono_2.4.8.0_x64__f4syxyhpen8np", opened.append
        try:
            z.update_state = "idle"
            z.check_update(quiet=True)
            self.assertEqual(z.update_state, "idle", "no own update check in the Store edition")
            z.check_update(quiet=False)
            self.assertEqual(opened, [app.STORE_PAGE], "asked for updates: the Store page opens")
            z.select("settings")
            self.pump(0.6)
            self.assertIsNone(z.update_status)
            self.assert_clean("store settings")
        finally:
            app.STORE, webbrowser.open = saved_store, saved_open
            z.select("home")
            self.pump(0.4)

    def test_8c_sidebar_fits_a_low_window(self):
        """Smallest window Zono allows: Settings, Updates and the profile stay on screen."""
        self.root.minsize(1, 1)
        self.root.geometry(f"1280x{self.app.S(640)}")
        self.pump(0.6)
        bottom = self.root.winfo_rooty() + self.root.winfo_height()
        for key in ("settings", "updates"):
            widget = self.zono.nav[key]
            self.assertLessEqual(widget.winfo_rooty() + widget.winfo_height(), bottom, key)
        self.root.geometry("1360x860")
        self.pump(0.4)

    def test_8d_library_refresh_works_off_the_screen_thread(self):
        """Refreshing a big library 6 s after start froze the screen for seconds: the heavy part runs on a worker."""
        import threading
        z, data = self.zono, self.data
        threads = []
        original_prepare, original_catalog = z.prepare_library, data.catalog

        def prepare(library):
            threads.append(threading.current_thread())
            return original_prepare(library)
        z.prepare_library = prepare
        data.catalog = lambda source: fakes.library()
        try:
            z.refresh_library(silent=True)
            end = time.monotonic() + 10
            while z.refreshing and time.monotonic() < end:
                self.pump(0.1)
        finally:
            del z.prepare_library
            data.catalog = original_catalog
        self.assertFalse(z.refreshing)
        self.assertTrue(threads, "the library should have been prepared")
        self.assertNotIn(threading.main_thread(), threads)
        self.assertEqual(len(z.raw_library), len(fakes.library()))
        self.assert_clean("library refresh")

    def test_9_errors_are_caught(self):
        """The check itself works: an error inside a Tk callback is written to the log."""
        self.root.after(1, lambda: 1 / 0)
        self.pump(0.3)
        log = self.data.LOG
        self.assertIn("ZeroDivisionError", log.read_text(encoding="utf-8") if log.exists() else "")
        log.unlink()

    def test_8_timers_stay_bounded(self):
        """A runaway timer once froze PCs: the number of pending Tk callbacks must stay small while idle."""
        self.zono.select("home")
        self.pump(3)
        before = len(self.root.tk.call("after", "info"))
        self.pump(4)
        after = len(self.root.tk.call("after", "info"))
        self.assertLess(after, 60)
        self.assertLessEqual(after, before + 10)


if __name__ == "__main__":
    unittest.main()

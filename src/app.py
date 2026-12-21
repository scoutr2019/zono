import ctypes
import faulthandler
import gc
import heapq
import itertools
import math
import os
import re
import traceback
from collections import OrderedDict
from contextlib import contextmanager
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime
from io import BytesIO
from pathlib import Path
from queue import SimpleQueue
from time import monotonic, perf_counter, sleep, time
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener, urlopen
from uuid import uuid4
from weakref import WeakSet
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from urllib.parse import urlsplit, urlunsplit

from PIL import Image, ImageOps, ImageTk
import catalogue as data
import health
import shutil
import socket
import subprocess
import sys
import player as engine_module
from player import Player
import cast
import qr
import remote
import countries
import tmdb
import sync
import ui
import webview
import webbrowser
import threading
from ui import (BG, SIDE, PANEL, RAISED, LINE, TEXT, SOFT, MUTED, DIM, ACCENT, ACCENT_SOFT, LIVE_RED, FONT,
                Pill, Slider, Switch, S, label, elide)
import i18n
import slot_controls
import epg
import netfix
import subtitles
import telemetry
import updater
import vod_filters
import watchlists
import series_tracks
import windows_media_keys
from i18n import T

VERSION = "2.7.1"
TABS = {"home": T("Ontdekken"), "live": T("Live TV"), "guide": T("TV-gids"), "movie": T("Films"), "series": T("Series"),
        "favorites": T("Favorieten"), "watchlists": T("Kijklijsten"), "downloads": T("Downloads"), "settings": T("Instellingen")}
SAFE_MODE = False
STARTED = perf_counter()
_TRACE_START = monotonic()


def trace(step):
    """Short diary of the first minute after starting (start.log), to find out where a start gets stuck."""
    if monotonic() - _TRACE_START > 90:
        return
    try:
        with (data.ROOT / "start.log").open("a", encoding="utf-8") as out:
            out.write(f"{monotonic() - _TRACE_START:7.2f}s  {step}\n")
    except OSError:
        pass

HOME_SECTIONS = (
    ("welcome", T("Begroeting en ‘Kijk verder naar’"), T("Goedemorgen + wat je net keek, met één klik verder")),
    ("resume", T("Verder kijken"), T("Films en afleveringen die je nog niet uitkeek")),
    ("channels", T("Mijn zenders"), T("Je favoriete zenders, met wat er nu speelt")),
    ("mylist", T("Mijn lijst"), T("Films en series met een hartje")),
    ("groups", T("Mijn categorieën"), T("Een rij per categorie die je volgt")),
    ("because", T("Omdat je … keek"), T("Meer uit het genre van wat je laatst keek")),
    ("country", T("Uit jouw landen"), T("Zenders en titels uit de landen die je koos")),
    ("top", T("Top 10 films"), T("De best beoordeelde films die je provider onlangs toevoegde")),
    ("movies", T("Beste films"), T("Meer goed beoordeelde films")),
    ("series", T("Series"), T("De best beoordeelde series")),
    ("live", T("Live TV"), T("Zenders, met je laatste zender vooraan")),
    ("newest", T("Nieuw toegevoegd"), T("Wat je provider onlangs toevoegde")),
    ("genres", T("Populaire genres"), T("Rijen voor de grootste filmcategorieën")),
)
WEEKDAYS = ("Maandag", "Dinsdag", "Woensdag", "Donderdag", "Vrijdag", "Zaterdag", "Zondag")  # T() when shown
KIND_LABEL = {"movie": T("Film"), "series": T("Serie"), "live": T("Live TV"), "catchup": T("Terugkijken")}
HERO_H = 480
SIDEBAR_W = 236
CARD = (156, 234)
WIDE = (232, 130)
GUIDE_TTL = 900
CATALOGUE_PAGE_SIZE = 24
KIDS_WORDS = ("adult", "xxx", "18+", "+18", "porn", "erotic", "erotik", "sex", "playboy", "hustler", "nsfw",
              "brazzers", "redlight", "for adults", "volwassen", "hot girls")


def error_text(error):
    if isinstance(error, HTTPError):
        return T('De IPTV-server geeft HTTP {}. Controleer je bron en inloggegevens.').format(error.code)
    if isinstance(error, (URLError, TimeoutError)):
        return T("De IPTV-server is niet bereikbaar. Controleer je verbinding en serveradres.")
    if type(error) is ValueError:
        return str(error)
    return T('Deze actie is mislukt ({}).').format(type(error).__name__)


def number(value):
    return f"{value:,}".replace(",", ".")


def clock(seconds):
    seconds = max(0, int(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def minutes_left(seconds):
    return T('nog {} min').format(max(1, round(max(0, seconds) / 60)))


def hhmm(stamp):
    return datetime.fromtimestamp(stamp).strftime("%H:%M") if 0 < stamp < 4102444800 else ""


IMAGE_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                                "Chrome/130.0 Safari/537.36", "Accept": "image/avif,image/webp,image/*,*/*;q=0.8"}
_DIRECT = build_opener(ProxyHandler({}))
_image_route = {}  # host -> the way that worked last time (0 = normal, 1 = without proxy, 2 = other scheme)
_image_failures = {}  # host -> how often it failed, reported once in the log


def _image_attempts(url):
    parts = urlsplit(url)
    other = urlunsplit(parts._replace(scheme="http" if parts.scheme == "https" else "https"))
    attempts = [(0, urlopen, url), (1, _DIRECT.open, url), (2, urlopen, other)]
    first = _image_route.get(parts.hostname, 0)
    return sorted(attempts, key=lambda a: a[0] != first)


_dead_hosts = {}  # host -> until when it is skipped: a picture server that does not exist at all


_slow_hosts = {}  # host -> pictures in a row that timed out


def _timed_out(error):
    reason = getattr(error, "reason", error)
    return isinstance(reason, (TimeoutError, socket.timeout)) or "timed out" in str(reason).lower()


def _unknown_host(error):
    reason = getattr(error, "reason", error)
    return isinstance(reason, socket.gaierror)


@contextmanager
def gc_paused():
    """Python's garbage collector walks every object now and then; while 80 000 titles are read or sorted that
    happens many times over and cost about a quarter of the time. Paused just for that, always switched on again."""
    was_on = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if was_on:
            gc.enable()


class PictureGate:
    """Picture work (decoding, resizing, rounding corners) two pictures at a time, and not while the screen is busy.

    Downloading stays parallel (waiting for the network costs nothing). But Python runs only one thread at a time:
    five threads working on pictures kept the screen thread waiting after every Tk call, which made starting and
    opening pages about a third slower with big libraries. The screen thread marks itself busy (building a page,
    scrolling); picture work then waits a moment, at most half a second."""

    def __init__(self, at_once=2):
        self.lock = threading.Semaphore(at_once)
        self.busy_until = 0.0

    def screen_busy(self, seconds=0.12):
        self.busy_until = max(self.busy_until, monotonic() + seconds)

    def __enter__(self):
        give_up = monotonic() + 0.5
        while monotonic() < min(self.busy_until, give_up):
            sleep(0.015)
        self.lock.acquire()
        return self

    def __exit__(self, *args):
        self.lock.release()


PICTURES = PictureGate()


def download_image(url, limit=5 * 1024 * 1024):
    """Posters and backdrops. Some providers' picture servers refuse unknown programs, only answer over the other
    scheme, or are blocked by a system proxy: try those ways too and remember what worked per server."""
    data.check_url(url)
    host = urlsplit(url).hostname
    if _dead_hosts.get(host, 0) > monotonic():
        raise OSError(f"{host} bestaat niet")
    raw, last_error, unknown = None, None, False
    give_up = monotonic() + 10  # all ways together: a server that does not answer once took up to 24 s a picture
    for route, open_url, link in _image_attempts(url):
        left = give_up - monotonic()
        if left < 1:
            break
        try:
            with open_url(Request(link, headers=IMAGE_HEADERS), timeout=min(8, left)) as response:
                raw = response.read(limit + 1)
            _image_route[host] = route
            _slow_hosts.pop(host, None)
            break
        except HTTPError as error:
            last_error = error
            if error.code in (404, 410):
                break  # the picture does not exist: other ways will not help
        except (OSError, ValueError) as error:
            last_error = error
            unknown = unknown or _unknown_host(error)
    if raw is None:
        if isinstance(last_error, HTTPError) and last_error.code in (404, 410):
            raise last_error  # one missing picture is normal: not worth a note in the log
        if unknown:
            _dead_hosts[host] = monotonic() + 600  # do not wait for this server for every poster
        elif _timed_out(last_error):
            # a server that keeps not answering: skip it for two minutes (the drawn poster shows at once), instead
            # of keeping every picture worker waiting for it and nothing else loading
            misses = _slow_hosts[host] = _slow_hosts.get(host, 0) + 1
            if misses >= 3:
                _dead_hosts[host] = monotonic() + 120
                _slow_hosts.pop(host, None)
        count = _image_failures[host] = _image_failures.get(host, 0) + 1
        if count == 3:  # one note per server, after a few misses, so a dead link does not flood the log
            trace(f"afbeeldingen van {host} laden niet: {type(last_error).__name__}: {last_error}")
            data.log_note(f"Afbeeldingen van {host} laden niet ({type(last_error).__name__}: {last_error})")
        raise last_error or OSError("geen afbeelding")
    if len(raw) > limit:
        return None
    with PICTURES:
        image = Image.open(BytesIO(raw))
        if image.width * image.height > 30_000_000:
            return None
        image.load()
    return image


def cover(url, size, contain=False):
    image = download_image(url)
    if image is None:
        return None
    with PICTURES:
        if contain:
            image = image.convert("RGBA")
            image.thumbnail(size, ui.LANCZOS)
            return image
        return ImageOps.fit(image.convert("RGB"), size)


def backdrop(url):
    image = download_image(url, 8 * 1024 * 1024)
    if image is None:
        return None
    with PICTURES:
        image = image.convert("RGB")
        image.thumbnail((2200, 1400), ui.LANCZOS)
    return image


def safe(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except Exception:
        return None


def is_url(value):
    return isinstance(value, str) and value.startswith(("http://", "https://"))


def art_url(item, *keys):
    for key in keys:
        if is_url(item.get(key)):
            return item[key]
    return None


def first_url(value):
    if isinstance(value, (list, tuple)):
        value = next((v for v in value if is_url(v)), None)
    return value if is_url(value) else None


_UHD = re.compile(r"(?<![A-Z0-9])(4K|8K|16K|UHD|2160P?)(?![A-Z0-9])|ᵁᴴᴰ", re.I)


def is_uhd(item):
    """A 4K (or better) channel, from the provider's own name or group: "4K | VRT 1", "NPO 1 UHD", "NPO 2ᵁᴴᴰ"."""
    return bool(_UHD.search(f"{item.get('raw_title') or item.get('title', '')} {item.get('group', '')}"))


def score(item):
    try:
        return float(item.get("rating") or 0)
    except (TypeError, ValueError):
        return 0.0


def added_of(item):
    try:
        return int(item.get("added") or 0)
    except (TypeError, ValueError):
        return 0


def recent_top(best, now=None):
    """Top 10: the best-rated titles the provider added in the last 60 days, so the row changes with what is new.
    Few new titles: look further back (120 days, a year); no dates or ratings at all: the best-rated overall.
    Returns (titles, days looked back; 0 = not limited to new titles)."""
    now = now or time()
    for days in (60, 120, 365):
        since = now - days * 86400
        recent = []
        for item in best:  # `best` is sorted by rating: stop at 10 instead of looking at all 80 000 titles
            if score(item) > 0 and added_of(item) >= since:
                recent.append(item)
                if len(recent) == 10:
                    break
        if len(recent) >= 5:
            return recent, days
    return [item for item in best if score(item) > 0][:10], 0


def summarize(info):
    year = str(info.get("releasedate") or info.get("releaseDate") or info.get("year") or "")[:4]
    parts = [year if year.strip("0") else "", info.get("genre"), info.get("duration")]
    rating = str(info.get("rating") or "")
    if rating and rating not in ("0", "0.0", "N/A"):
        parts.append(f"★ {rating}")
    plot = str(info.get("plot") or info.get("description") or "").strip()
    if len(plot) > 330:
        plot = plot[:329].rsplit(" ", 1)[0] + "…"
    genres = [g.strip() for g in re.split(r"[,/|&]", str(info.get("genre") or "")) if g.strip()]
    trailer = str(info.get("youtube_trailer") or "").strip()
    return {"meta": "  ·  ".join(str(p) for p in parts if p), "plot": plot, "genres": genres,
            "trailer": trailer if re.fullmatch(r"[\w-]{6,20}", trailer) else "", "year": year if year.strip("0") else ""}


_FIELD_PHOTOS = {}


def ui_field_photo(width, height):
    key = (width, height)
    if key not in _FIELD_PHOTOS:
        _FIELD_PHOTOS[key] = ImageTk.PhotoImage(ui.render_field(width, height, "search"))
    return _FIELD_PHOTOS[key]


def current_program(rows, moment=None):
    moment = moment or time()
    return next((r for r in rows if r["start"] <= moment < r["end"]), None)


class Zono:
    def __init__(self, root, profiles):
        self.root = root
        self.profiles = profiles
        self.profile = None
        self.source_generation = 0
        self.source_jobs = WeakSet()
        self.worker_scope = threading.local()
        self.state = {}
        self.source = None
        self.preferences = {}
        self.series_track_choices = {}
        self.set_library([])
        self.favorites, self.progress, self.downloaded = {}, {}, []
        self.sync_state, self.sync_job, self.sync_busy, self.sync_again = {}, None, False, False
        self.volume = 75
        self.tab, self.limit = "home", 30
        self.category = None
        self.engine = None
        self.recordings, self.recorders = [], {}
        self.refreshed_profiles = set()
        self.watched = {}
        self.buffer_failed = False
        self.session = None
        self.listeners = {}
        self.tick_job = self.place_job = None
        self.stage_mode, self.stage_target = "hidden", None
        self.muted = False
        self.detail_item = self.detail_origin = None
        self.catalogue_return_scroll = None
        self.feature_index = 0
        self.results = SimpleQueue()
        # Quick work someone waits for (film info, episodes, subtitles) never queues behind slow background work:
        # fetching a library of 80 000 titles or a 90 MB update used to take both workers for minutes.
        self.workers = ThreadPoolExecutor(max_workers=3)
        self.background_workers = ThreadPoolExecutor(max_workers=2)  # library, saving, sync, statistics
        self.update_workers = ThreadPoolExecutor(max_workers=1)  # looking for and downloading updates
        # pictures in the search box: never behind the hundreds of posters of the page underneath
        self.search_art_workers = ThreadPoolExecutor(max_workers=3)
        self.art_workers = ThreadPoolExecutor(max_workers=5)
        self.art_lock = threading.BoundedSemaphore(3)
        self.art_fix, self.art_fix_saved, self.art_fix_dirty = {}, monotonic(), False
        self.reminders, self.series_rules, self.series_checked = [], [], 0
        self.guide_workers = ThreadPoolExecutor(max_workers=4)
        self.download_workers = ThreadPoolExecutor(max_workers=1)
        self.art_jobs = []
        self.generation = 0
        self.search_job = self.rotate_job = self.resize_job = self.layout_job = None
        self.hero_canvas = None
        self.hero_art = {}
        self.hero_ready = {}  # hero slide backgrounds made ahead (see prepare_next_slide)
        self.guide_cache = {}
        self.epg, self.epg_generation = None, 0
        self.live_nav = self.live_layout = None
        self.episode_anchor = None
        self.toast_widget = None
        self.player_view = self.player_keys = self.player_close = self.sheet_close = None
        self.player_show = self.player_full_toggle = None
        self.player_full = False
        self.live_slot = None
        self.sleep_deadline = None
        self.sleep_episode = None
        self.autoplayed = False
        self.refreshing = False
        self.has_grid = False
        self.grow_page = self.grow_job = None
        self.last_width = 0
        self.art_cache = OrderedDict()
        self.logo_cache = OrderedDict()
        self.scroll_target = None
        self.scroll_job = self.defer_job = None
        self.deferred = []
        self.overlay_keys = None
        self.picker = None
        self.trailer_view = None
        self.multiview = None
        self.search_open = False
        self.search_rows, self.search_index = [], -1
        self.reconnect_job = None
        self.guide_day = 0
        self.zap_digits, self.zap_job, self.zap_overlay = "", None, None
        self.remote = remote.RemoteServer(lambda: (self.profile.get("name", "") if self.profile else "",
                                                   self.library, self.source), lambda: self.share_token,
                                          lambda: self.call_soon(self.stop_playback))
        self.share_token = ""
        self.casting = None
        self.genre_cache, self.genre_save_job, self.enriching = {}, None, {}
        self.tmdb_cache = {}
        self.info_workers = ThreadPoolExecutor(max_workers=3)
        self.download_jobs = OrderedDict()
        self.pip_window = None
        self.media_keys = windows_media_keys.MediaKeys(self.call_soon, self.toggle_media_key)

        root.title(f"Zono  ·  Desktop {VERSION}")
        size_window(root)
        root.configure(bg=BG)
        style = ttk.Style(root)
        style.theme_use("clam")
        for name, orient in (("Zono.Vertical.TScrollbar", "Vertical"), ("Zono.Horizontal.TScrollbar", "Horizontal")):
            style.layout(name, [(f"{orient}.Scrollbar.trough", {"sticky": "nswe", "children": [
                (f"{orient}.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})])
            style.configure(name, background="#2a2a33", troughcolor=BG, bordercolor=BG, lightcolor="#2a2a33",
                            darkcolor="#2a2a33", gripcount=0, width=S(9), arrowsize=S(9), relief="flat")
            style.map(name, background=[("active", "#3a3a45")])
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.protocol("WM_SAVE_YOURSELF", self.session_ending)  # Windows logs off or shuts down

        self.build_sidebar()
        main = tk.Frame(root, bg=BG)
        main.pack(side="left", fill="both", expand=True)
        self.main = main
        # yscrollincrement=1: Tk rounds every scroll position to this step, so anything bigger makes smooth scrolling
        # jump (it was 24 px) and could keep the scroll animation from ever reaching its end
        self.canvas = tk.Canvas(main, bg=BG, highlightthickness=0, yscrollincrement=1)
        scrollbar = ttk.Scrollbar(main, orient="vertical", command=self.canvas.yview, style="Zono.Vertical.TScrollbar")
        scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.configure(yscrollcommand=lambda *a: (scrollbar.set(*a), self.queue_place()))
        self.content = tk.Frame(self.canvas, bg=BG)
        self.viewport = self.canvas.create_window(0, 0, window=self.content, anchor="nw")
        self.content.bind("<Configure>", self.content_resized)
        self.canvas.bind("<Configure>", self.canvas_resized)
        main.bind("<Configure>", lambda _: self.queue_place(), add="+")
        self.build_stage()
        self.build_search()
        root.bind("<MouseWheel>", self.wheel)
        root.bind("<Shift-MouseWheel>", self.hwheel)
        root.bind("<Button-4>", lambda e: self.wheel(e, 120))
        root.bind("<Button-5>", lambda e: self.wheel(e, -120))
        root.bind("<Key>", self.route_key)
        root.bind("<Up>", lambda e: self.arrow(e, -1))
        root.bind("<Down>", lambda e: self.arrow(e, 1))
        root.bind("<Escape>", self.escape)
        root.bind("<slash>", self.slash)
        root.bind("<Control-f>", lambda _: self.open_search())
        root.bind("<Button-1>", self.click_outside, add="+")
        root.report_callback_exception = self.report_error
        root.bind("<Unmap>", self.root_state_changed, add="+")
        root.bind("<Map>", self.root_state_changed, add="+")
        root.after(50, self.poll)
        root.after(2000, self.watch_stalls)
        root.after(300000, self.save_health)
        root.after(5000, self.recording_tick)
        self.update_info, self.update_state = None, "idle"
        self.update_waiting, self.update_progress = False, 0
        root.after(12000, lambda: self.check_update(quiet=True))
        root.after(4 * 3600 * 1000, self.update_every)
        root.after(20000, self.send_ping)
        root.after(300000, self.sync_every)
        root.after(4000, self.after_update)
        everyone = profiles["profiles"]
        last = next((p for p in everyone if p["id"] == profiles.get("last")), everyone[0])
        if len(everyone) == 1 and not last.get("pin"):
            self.enter_profile(last, verified=True)
        else:
            self.show_profiles()

    # ------------------------------------------------------------ profiles

    def profile_by_id(self, profile_id):
        return next((p for p in self.profiles["profiles"] if p["id"] == profile_id), None)

    def enter_profile(self, profile, verified=False):
        if profile.get("pin") and not verified:
            self.ask_pin(profile, lambda: self.enter_profile(profile, True))
            return
        if self.picker is not None and self.picker.winfo_exists():
            # show at once that the click landed; loading a big library can take a moment
            busy = tk.Frame(self.picker, bg=BG)
            busy.place(relx=.5, rely=.86, anchor="center")
            label(busy, T('{} wordt geladen…').format(profile.get('name', '')), 12, SOFT, BG, True).pack()
            self.root.config(cursor="watch")
            self.root.update_idletasks()
            self.root.update()
            self.root.config(cursor="")
        if self.session:
            self.stop_playback()
        if self.player_close:
            self.player_close(minimize=False)
        # Stop callbacks originating from the former active source before any global path changes.
        self.source_generation += 1
        for future in tuple(self.source_jobs):
            future.cancel()
        self.source_jobs.clear()
        if self.genre_save_job:
            self.root.after_cancel(self.genre_save_job)
            self.save_genres()
        if self.art_fix_dirty:
            self.save_art_fix(force=True)
        if self.remote.running:
            self.remote.stop()
        self.refreshing = False
        self.sync_busy = self.sync_again = False
        if self.sync_job:
            self.root.after_cancel(self.sync_job)
            self.sync_job = None
        self.close_search()
        data.use_profile(profile)
        trace(f"profiel {profile.get('name')} laden")
        try:
            with gc_paused():
                state = data.load()
            trace(f"bibliotheek gelezen: {len(state.get('library', []))} titels")
        except (OSError, ValueError) as error:
            data.log_error(f"Profiel {profile.get('name')} kon niet worden geladen: {error!r}")
            state = {}
        self.profile = profile
        self.state = state
        self.source = state.get("source")
        self.preferences = data.read_json(data.STATE.with_name("preferences.json"), {})
        self.series_track_choices = series_tracks.normalize(
            data.read_json(data.STATE.with_name("series-tracks.json"), {}))
        self.volume = int(self.preferences.get("volume", 75))
        self.favorites = state.get("favorites", {})
        try:
            self.watchlists = watchlists.normalize(data.read_json_safely(data.STATE.with_name("watchlists.json")))
        except (OSError, ValueError):
            self.watchlists = {}
        self.watchlist_id = None
        self.watchlist_index = None
        self.progress = state.get("progress", {})
        self.downloaded = data.unseal(data.read_json(data.STATE.with_name("downloads.json"), []), self.source)
        reminders = data.unseal(data.read_json(data.STATE.with_name("reminders.json"), {}), self.source)
        reminders = reminders if isinstance(reminders, dict) else {}
        self.reminders = [r for r in reminders.get("reminders", []) if isinstance(r, dict)]
        self.series_rules = [r for r in reminders.get("series", []) if isinstance(r, dict)]
        self.series_checked = 0
        recordings = data.unseal(data.read_json(data.STATE.with_name("recordings.json"), []), self.source)
        running = [r for r in getattr(self, "recordings", []) if r.get("id") in getattr(self, "recorders", {})]
        loaded = [r for r in recordings if isinstance(r, dict)] if isinstance(recordings, list) else []
        self.recordings = loaded + [r for r in running if r["id"] not in {x.get("id") for x in loaded}]
        watched = data.read_json(data.STATE.with_name("watched.json"), {})
        self.watched = watched if isinstance(watched, dict) else {}
        linked = data.read_json(data.STATE.with_name("sync.json"), {})
        self.sync_state = linked if isinstance(linked, dict) else {}
        self.genre_cache = data.read_json(data.STATE.with_name("genres.json"), {})
        if not isinstance(self.genre_cache, dict):
            self.genre_cache = {}
        self.tmdb_cache, self.enriching = {}, {}
        art_fix = data.read_json(data.STATE.with_name("art.json"), {})
        self.art_fix = art_fix if isinstance(art_fix, dict) else {}
        self.art_fix_saved = monotonic()
        self.purge_downloads()
        self.set_library(state.get("library", []))
        trace("bibliotheek klaargezet")
        self.hero_art.clear()
        self.hero_ready.clear()
        self.art_cache.clear()
        self.logo_cache.clear()
        self.guide_cache.clear()
        self.epg, self.epg_loading = None, False
        self.epg_generation += 1
        self.root.after(3000, self.load_epg)
        self.autoplayed = False
        self.feature_index = 0
        self.profiles["last"] = profile["id"]
        try:
            data.save_profiles(self.profiles)
        except OSError:
            pass
        self.update_profile_chip()
        self.close_profiles()
        self.root.title(f"Zono  ·  {profile.get('name', '')}")
        startup = self.preferences.get("startup")
        trace(f"startpagina {startup or 'home'} tekenen")
        self.select(startup if startup in ("home", "live", "guide", "movie", "series") else "home")
        trace("startpagina getekend")
        if data.NOTICE:
            self.root.after(500, lambda: self.toast(elide(data.NOTICE, 10, S(560), True), "close"))
        if SAFE_MODE and not getattr(self, "safe_told", False):
            self.safe_told = True
            data.log_error(f"{datetime.now():%Y-%m-%d %H:%M:%S}  Zono {VERSION} werd vorige keer niet normaal afgesloten · "
                           "veilige start (geen automatisch afspelen, live pauzeren tijdelijk uit)")
            self.root.after(900, lambda: self.toast(T("Zono werd vorige keer niet goed afgesloten · veilige start: live pauzeren staat even uit"),
                                                    "info"))
        if data.needs_protection(state):
            state_path = data.STATE
            self.run(lambda: data.save_state(state, state_path), lambda _: None, lambda _: None, executor=self.background_workers)
        self.share_token = self.preferences.get("share_token") or ""
        if not self.share_token:
            self.share_token = uuid4().hex[:12]
            self.remember_preference("share_token", self.share_token)
        if self.preferences.get("share_enabled") and not self.remote.running:
            try:
                self.remote.start()
            except OSError:
                pass
        # once every time Zono opens: fetch the provider's latest channels, films and series in the background
        key = (profile["id"], data.active_source(profile))
        if self.source and key not in self.refreshed_profiles:
            generation = self.source_generation
            self.root.after(6000, lambda: generation == self.source_generation
                            and self.refresh_cached_profile(profile, state))
        self.sync_soon(4000)  # continue watching from your other devices

    def refresh_cached_profile(self, profile, state):
        key = (profile["id"], data.active_source(profile))
        if self.profile is not profile or self.state is not state or not self.source \
                or self.refreshing or key in self.refreshed_profiles:
            return
        self.refreshed_profiles.add(key)
        self.refresh_library(silent=True, quiet_toast=True)

    def blocked_words(self):
        words = [w.strip().casefold() for w in str(self.preferences.get("hidden_words", "")).split(",") if w.strip()]
        if self.profile and self.profile.get("kids"):
            words += list(KIDS_WORDS)
        return tuple(words)

    def update_profile_chip(self):
        profile = self.profile
        if not profile:
            return
        self.chip_avatar.configure(image=ui.avatar_photo(profile.get("color", 0), S(34), profile.get("kids", False)))
        self.chip_name.configure(text=elide(profile.get("name", ""), 11, S(110), True))
        self.chip_sub.configure(text=T("Kinderprofiel") if profile.get("kids") else T("Profiel wisselen"))
        kids = bool(profile.get("kids"))
        source = self.nav.get("source")
        if source is not None:
            if kids:
                source.pack_forget()
            elif not source.winfo_ismapped():
                source.pack(anchor="w", padx=S(16), pady=1, before=self.nav["settings"])

    def close_profiles(self):
        if self.picker is not None and self.picker.winfo_exists():
            self.picker.destroy()
        self.picker = None
        self.overlay_keys = None
        self.queue_place()

    def show_profiles(self, manage=False):
        """Full-window "Wie kijkt er?" screen."""
        if self.sheet_close:
            self.sheet_close()
        self.close_search()
        if self.picker is not None and self.picker.winfo_exists():
            self.picker.destroy()
        picker = tk.Frame(self.root, bg=BG)
        picker.place(x=0, y=0, relwidth=1, relheight=1)
        picker.lift()
        self.picker = picker
        self.stage.place_forget()
        self.mini.place_forget()
        center = tk.Frame(picker, bg=BG)
        center.place(relx=.5, rely=.46, anchor="center")
        logo = tk.Label(picker, image=self.logo_photo, bg=BG)
        logo.place(x=S(40), y=S(32))
        label(center, T("Profielen beheren") if manage else T("Wie kijkt er?"), 30, TEXT, BG, True).pack(pady=(0, S(36)))
        tiles = tk.Frame(center, bg=BG)
        tiles.pack()
        size = S(132)

        def tile(profile=None):
            box = tk.Frame(tiles, bg=BG, padx=S(14))
            box.pack(side="left", anchor="n")
            if profile is None:
                normal, hover = ui.add_tile_photo(size), ui.add_tile_photo(size, True)
                name, sub = T("Toevoegen"), ""
                action = lambda: self.edit_profile(None)
            else:
                color, kids = profile.get("color", 0), profile.get("kids", False)
                icon = "pencil" if manage else None
                normal = ui.avatar_photo(color, size, kids, False, manage, icon)
                hover = ui.avatar_photo(color, size, kids, True, manage, icon)
                name = profile.get("name", "")
                sub = T("Kinderprofiel") if kids else ""
                if manage:
                    action = (lambda p=profile: self.ask_pin(p, lambda: self.edit_profile(p))
                              if p.get("pin") else self.edit_profile(p))
                else:
                    action = lambda p=profile: self.enter_profile(p)
            art = tk.Label(box, image=normal, bg=BG, bd=0, cursor="hand2")
            art.pack()
            caption = tk.Frame(box, bg=BG)
            caption.pack(pady=(S(12), 0))
            title = label(caption, elide(name, 12, size, False), 12, MUTED, BG)
            title.pack(side="left")
            if profile is not None and profile.get("pin"):
                tk.Label(caption, image=ui.pill_photo(icon="lock", kind="quiet", h=22, hover=False, disabled=False),
                         bg=BG).pack(side="left", padx=(S(4), 0))
            if sub:
                label(box, sub, 9, ACCENT_SOFT, BG).pack()

            def enter(_=None):
                art.configure(image=hover)
                title.configure(fg=TEXT)

            def leave(_=None):
                art.configure(image=normal)
                title.configure(fg=MUTED)
            for widget in (art, title):
                widget.bind("<Enter>", enter)
                widget.bind("<Leave>", leave)
                widget.bind("<ButtonRelease-1>", lambda _: action())
                widget.configure(cursor="hand2")
        for profile in self.profiles["profiles"]:
            tile(profile)
        if len(self.profiles["profiles"]) < 6:
            tile(None)
        actions = tk.Frame(center, bg=BG)
        actions.pack(pady=(S(44), 0))
        if manage:
            Pill(actions, T("Klaar"), lambda: self.show_profiles(False), kind="primary", h=44, padx=30).pack(side="left")
        else:
            Pill(actions, T("Profielen beheren"), lambda: self.show_profiles(True), kind="ghost", icon="pencil",
                 h=44, padx=22).pack(side="left")
            if self.profile is not None:
                Pill(actions, T("Terug"), self.close_profiles, kind="quiet", h=44, padx=20).pack(side="left", padx=S(10))

        def keys(event):
            if event.keysym == "Escape":
                if manage:
                    self.show_profiles(False)
                elif self.profile is not None:
                    self.close_profiles()
            return "break"
        self.overlay_keys = keys

    def ask_pin(self, profile, success):
        """Four-digit PIN pad shown on top of the profile screen."""
        if self.picker is None or not self.picker.winfo_exists():
            self.show_profiles()
        layer = tk.Frame(self.picker, bg=BG)
        layer.place(x=0, y=0, relwidth=1, relheight=1)
        layer.lift()
        center = tk.Frame(layer, bg=BG)
        center.place(relx=.5, rely=.47, anchor="center")
        tk.Label(center, image=ui.avatar_photo(profile.get("color", 0), S(88), profile.get("kids", False)),
                 bg=BG).pack()
        label(center, profile.get("name", ""), 14, TEXT, BG, True).pack(pady=(S(12), S(2)))
        hint = label(center, T("Voer je pincode in"), 11, MUTED, BG)
        hint.pack(pady=(0, S(22)))
        dots = tk.Label(center, bg=BG, bd=0)
        dots.pack(pady=(0, S(26)))
        entered = []
        previous_keys = self.overlay_keys

        def draw(error=False):
            dots.photo = ImageTk.PhotoImage(ui.render_dots(4, len(entered), error=error))
            dots.configure(image=dots.photo)

        def close():
            layer.destroy()
            self.overlay_keys = previous_keys

        def shake(step=0):
            offsets = (14, -12, 10, -8, 6, -4, 2, 0)
            if not dots.winfo_exists():
                return
            dots.pack_configure(padx=(max(0, offsets[step]) * 2, max(0, -offsets[step]) * 2))
            if step < len(offsets) - 1:
                dots.after(28, lambda: shake(step + 1))
            else:
                entered.clear()
                draw()

        def press(digit):
            if len(entered) >= 4:
                return
            entered.append(digit)
            draw()
            if len(entered) == 4:
                if data.check_pin(profile.get("pin"), "".join(entered)):
                    layer.after(120, lambda: (close(), success()))
                else:
                    hint.configure(text=T("Onjuiste pincode, probeer opnieuw"), fg="#fda4af")
                    draw(error=True)
                    layer.after(260, shake)

        def erase():
            if entered:
                entered.pop()
                draw()
        pad = tk.Frame(center, bg=BG)
        pad.pack()
        layout = (("1", "2", "3"), ("4", "5", "6"), ("7", "8", "9"), (None, "0", "back"))
        for r, row in enumerate(layout):
            for c, key in enumerate(row):
                if key is None:
                    continue
                if key == "back":
                    button = Pill(pad, "", erase, kind="quiet", icon="back", h=60)
                else:
                    button = Pill(pad, key, lambda k=key: press(k), kind="ghost", h=60, px=17, weight="bold")
                button.grid(row=r, column=c, padx=S(8), pady=S(6))
        Pill(center, T("Annuleren"), close, kind="quiet", h=40, padx=18).pack(pady=(S(18), 0))
        draw()

        def keys(event):
            if event.char and event.char.isdigit():
                press(event.char)
            elif event.keysym == "BackSpace":
                erase()
            elif event.keysym == "Escape":
                close()
            return "break"
        self.overlay_keys = keys

    def edit_profile(self, profile):
        creating = profile is None
        layer = tk.Frame(self.picker, bg=BG)
        layer.place(x=0, y=0, relwidth=1, relheight=1)
        layer.lift()
        card = tk.Frame(layer, bg=SIDE, padx=S(34), pady=S(28), highlightthickness=1, highlightbackground=LINE)
        card.place(relx=.5, rely=.5, anchor="center")
        tk.Frame(card, bg=SIDE, width=S(500), height=0).pack()
        label(card, T("Profiel toevoegen") if creating else T("Profiel bewerken"), 20, TEXT, SIDE, True).pack(anchor="w")
        previous_keys = self.overlay_keys
        values = dict(profile or {"name": "", "color": len(self.profiles["profiles"]) % len(ui.AVATARS), "kids": False})
        top = tk.Frame(card, bg=SIDE)
        top.pack(fill="x", pady=(S(18), 0))
        preview = tk.Label(top, bg=SIDE, bd=0)
        preview.pack(side="left", anchor="n")
        fields = tk.Frame(top, bg=SIDE)
        fields.pack(side="left", fill="x", expand=True, padx=(S(22), 0))
        name = tk.StringVar(value=values.get("name", ""))
        entry = self.field(fields, T("Naam"), name)
        label(fields, T("Kleur"), 10, SOFT, SIDE).pack(anchor="w", pady=(S(12), S(6)))
        swatches = tk.Frame(fields, bg=SIDE)
        swatches.pack(anchor="w")

        def refresh_preview():
            preview.configure(image=ui.avatar_photo(values["color"], S(96), values.get("kids", False)))
            for index, swatch in enumerate(swatch_widgets):
                swatch.configure(image=ui.avatar_photo(index, S(34), False, index == values["color"]))
        swatch_widgets = []
        for index in range(len(ui.AVATARS)):
            swatch = tk.Label(swatches, bg=SIDE, bd=0, cursor="hand2")
            swatch.pack(side="left", padx=(0, S(8)))
            swatch.bind("<Button-1>", lambda _, i=index: (values.update(color=i), refresh_preview()))
            swatch_widgets.append(swatch)
        refresh_preview()

        kids_row = tk.Frame(card, bg=SIDE)
        kids_row.pack(fill="x", pady=(S(22), 0))
        Switch(kids_row, values.get("kids", False),
               lambda v: (values.update(kids=v), refresh_preview())).pack(side="left", anchor="n")
        texts = tk.Frame(kids_row, bg=SIDE)
        texts.pack(side="left", padx=S(14))
        label(texts, T("Kinderprofiel"), 11, TEXT, SIDE, True).pack(anchor="w")
        label(texts, T("Verbergt zenders en titels voor volwassenen. Provider en instellingen zijn afgeschermd."),
              9, MUTED, SIDE, wraplength=S(400), justify="left").pack(anchor="w")

        pin = tk.StringVar()
        has_pin = bool(profile and profile.get("pin"))
        pin_box = tk.Frame(card, bg=SIDE)
        pin_box.pack(fill="x", pady=(S(8), 0))
        self.field(pin_box, T("Nieuwe pincode (4 cijfers)") if has_pin else T("Pincode (4 cijfers, optioneel)"), pin, True)
        remove_pin = {"value": False}
        if has_pin:
            row = tk.Frame(pin_box, bg=SIDE)
            row.pack(anchor="w", pady=(S(10), 0))
            Switch(row, False, lambda v: remove_pin.update(value=v)).pack(side="left")
            label(row, T("Pincode verwijderen"), 10, SOFT, SIDE).pack(side="left", padx=S(12))
        copy = {"value": bool(creating and self.profile and self.source)}
        if creating and self.profile and self.source:
            row = tk.Frame(card, bg=SIDE)
            row.pack(anchor="w", pady=(S(14), 0))
            Switch(row, True, lambda v: copy.update(value=v)).pack(side="left")
            label(row, T('Zelfde provider als {}').format(self.profile.get('name', '')), 10, SOFT, SIDE).pack(side="left", padx=S(12))
        status = label(card, "", 10, "#fda4af", SIDE)
        status.pack(anchor="w", pady=(S(12), 0))
        buttons = tk.Frame(card, bg=SIDE)
        buttons.pack(fill="x", pady=(S(8), 0))

        def close():
            layer.destroy()
            self.overlay_keys = previous_keys

        def save():
            text = name.get().strip()
            code = pin.get().strip()
            if not text:
                status.configure(text=T("Geef het profiel een naam."))
                return
            if code and (len(code) != 4 or not code.isdigit()):
                status.configure(text=T("Een pincode bestaat uit precies 4 cijfers."))
                return
            target = profile if profile is not None else {"id": uuid4().hex[:8]}
            if creating:
                target["folder"] = target["id"]
                self.profiles["profiles"].append(target)
            target.update(name=text[:24], color=values["color"], kids=bool(values.get("kids")))
            if code:
                target["pin"] = data.hash_pin(code)
            elif remove_pin["value"]:
                target.pop("pin", None)
            try:
                if creating and copy["value"]:
                    data.copy_provider(self.profile, target)
                data.save_profiles(self.profiles)
            except OSError as error:
                status.configure(text=error_text(error))
                return
            if target is self.profile:
                self.update_profile_chip()
                self.set_library(self.state.get("library", []))
            self.show_profiles(True)
            self.toast(T("Profiel aangemaakt") if creating else T("Profiel opgeslagen"))

        def delete():
            if delete_button.opts["text"] != T("Zeker? Klik nogmaals"):
                delete_button.update_pill(text=T("Zeker? Klik nogmaals"))
                return
            self.profiles["profiles"] = [p for p in self.profiles["profiles"] if p is not profile]
            data.delete_profile(profile)
            try:
                data.save_profiles(self.profiles)
            except OSError:
                pass
            if profile is self.profile:
                self.stop_playback()
                self.profile = None
            self.show_profiles(True)
            self.toast(T("Profiel verwijderd"), "trash")
        Pill(buttons, T("Opslaan"), save, kind="primary", h=42, padx=24).pack(side="left")
        Pill(buttons, T("Annuleren"), close, kind="ghost", h=42, padx=18).pack(side="left", padx=S(10))
        if not creating and len(self.profiles["profiles"]) > 1:
            delete_button = Pill(buttons, T("Verwijderen"), delete, kind="danger", icon="trash", h=42, padx=18)
            delete_button.pack(side="right")

        def keys(event):
            if event.keysym == "Escape":
                close()
                return "break"
            if event.keysym == "Return":
                save()
                return "break"
            return None
        self.overlay_keys = keys
        entry.focus_set()

    def report_error(self, kind, value, trace):
        health.error(kind, trace)
        text = "".join(traceback.format_exception(kind, value, trace))
        data.log_error(f"{datetime.now():%Y-%m-%d %H:%M:%S}  Zono {VERSION}\n{text}")
        try:
            self.toast(T("Er ging iets mis · opgeslagen in het logboek"), "close")
        except tk.TclError:
            pass

    def preferred_countries(self):
        chosen = self.preferences.get("countries") or []
        return [c for c in chosen if c in countries.COUNTRIES] if isinstance(chosen, list) else []

    def country_rank(self, item):
        chosen = self.preferred_countries()
        code = countries.detect(item)
        return chosen.index(code) if code in chosen else len(chosen)

    def apply_countries(self, library):
        """Put the viewer's countries first (and optionally hide channels and titles of other countries)."""
        chosen = self.preferred_countries()
        if not chosen:
            return library
        hide = self.preferences.get("other_countries") == "hide"
        result = []
        for item in library:
            code = countries.detect(item)
            if hide and code and code not in chosen:
                continue
            result.append(item)
        live = sorted((i for i in result if i.get("kind") == "live"), key=self.country_rank)
        return live + [i for i in result if i.get("kind") != "live"]

    def present_channels(self, library):
        """Hidden channels out, own names in, and (optionally) tidy names: "4K | VRT 1 HD" becomes "VRT 1"."""
        hidden = set(self.preferences.get("hidden_channels") or [])
        names = self.preferences.get("channel_names") or {}
        names = names if isinstance(names, dict) else {}
        clean = self.preferences.get("clean_names", True)
        result = []
        for item in library:
            if item.get("kind") == "live":
                if item.get("id") in hidden:
                    continue
                raw = str(item.get("title", ""))
                if clean and countries.is_separator(raw):
                    continue
                title = names.get(item.get("id")) or (countries.clean_name(raw) if clean else raw)
                item = dict(item, title=title, raw_title=raw, cc=countries.detect(item))
            elif clean and item.get("kind") in ("movie", "series"):
                raw = str(item.get("title", ""))
                title = countries.clean_title(raw)
                if title != raw:
                    item = dict(item, title=title, raw_title=raw, cc=countries.detect(item))
            result.append(item)
        if self.preferences.get("uhd_first", True):
            # 4K versions of a channel first: with many providers the plain versions often do not play
            chosen = self.preferred_countries()

            def rank(item):
                code = item.get("cc") or countries.detect(item)
                return (chosen.index(code) if code in chosen else len(chosen), 0 if is_uhd(item) else 1)
            live = sorted((i for i in result if i.get("kind") == "live"), key=rank)
            result = live + [i for i in result if i.get("kind") != "live"]
        return result

    def sync_titles(self, result):
        """Favourites and "Verder kijken" show the same (tidied) names as the library. Screen thread only."""
        clean = self.preferences.get("clean_names", True)
        shown = {i["id"]: i for i in result}
        for key, favorite in list(getattr(self, "favorites", {}).items()):
            if key in shown and favorite.get("title") != shown[key]["title"]:
                self.favorites[key] = dict(favorite, title=shown[key]["title"])
        for key, entry in list(getattr(self, "progress", {}).items()):
            item = entry.get("item") if isinstance(entry, dict) else None
            if item and key in shown and item.get("title") != shown[key]["title"]:
                self.progress[key] = dict(entry, item=dict(item, title=shown[key]["title"]))
            elif item and clean and item.get("kind") in ("movie", "series"):
                title = (countries.clean_episode(str(item.get("title", ""))) if item.get("series")
                         else countries.clean_title(str(item.get("title", ""))))
                if title != item.get("title"):
                    self.progress[key] = dict(entry, item=dict(item, title=title))

    def prepare_library(self, library):
        """Everything set_library() needs, worked out from a provider list. Touches no widgets, so it can run on a
        worker thread: with 80 000 titles this takes seconds on a slow PC, and the screen must not freeze."""
        with gc_paused():
            return self._prepare_library(library)

    def _prepare_library(self, library):
        shown = self.present_channels(self.apply_countries(library))
        words = self.blocked_words() if self.profile else ()
        if words:
            shown = [i for i in shown
                     if not any(w in f"{i.get('group', '')} {i.get('title', '')}".casefold() for w in words)]
        by_kind = {"live": [], "movie": [], "series": []}
        for item in shown:
            by_kind.setdefault(item.get("kind"), []).append(item)
        best, rated, newest = {}, {}, {}
        for kind in ("movie", "series"):
            pool = by_kind.get(kind, [])
            scores = [score(i) for i in pool]  # once per title, not once per comparison
            rated[kind] = any(value > 0 for value in scores)
            order = sorted(range(len(pool)), key=lambda n: (-scores[n], not is_url(pool[n].get("image"))))
            best[kind] = [pool[n] for n in order]
            stamped = [(added_of(i), i) for i in pool]
            newest[kind] = [i for added, i in sorted((p for p in stamped if p[0]), key=lambda p: -p[0])]
        return {"raw": library, "library": shown, "by_kind": by_kind, "best": best, "rated": rated, "newest": newest,
                "top": {kind: recent_top(best[kind]) for kind in ("movie", "series")},
                "search_pool": [(str(i.get("title", "")).casefold(), i) for i in shown]}

    def set_library(self, library, prepared=None):
        view = prepared if prepared is not None and prepared["raw"] is library else self.prepare_library(library)
        self.raw_library = library
        self.library = view["library"]
        self.watchlist_index = None
        self.search_pool = view["search_pool"]
        self.search_cache = (None, "", ())
        self.search_suggestion_key = None
        self.by_kind, self.best, self.rated = view["by_kind"], view["best"], view["rated"]
        self.newest, self.top = view["newest"], view["top"]
        self.sync_titles(self.library)

    def refresh_library(self, silent=False, quiet_toast=False):
        if not self.source or self.refreshing:
            return
        self.refreshing = True
        source, state_path = self.source, data.STATE
        revision = self.state.get("revision")
        began = monotonic()
        if not silent:
            self.toast(T("Bibliotheek vernieuwen…"), "wifi")

        def failed(error):
            self.refreshing = False
            if not silent:
                self.toast(elide(error_text(error), 10, S(520), True), "close")

        def loaded(entries):
            if not entries or source != self.source:
                self.refreshing = False
                return
            # The activity file must remain readable even if we switch sources between the
            # worker's cache save and the callback. Refreshing does not change source identity.
            new_state = {"revision": revision, "library": entries, "source": source,
                         "favorites": dict(self.favorites), "progress": dict(self.progress)}

            def saved(prepared):
                health.timing("refresh_ms", (monotonic() - began) * 1000)
                self.refreshing = False
                self.state = new_state
                self.set_library(entries, prepared)
                self.hero_art.clear()
                try:
                    self.save_activity()
                except OSError:
                    pass
                self.remember_preference("last_refresh", int(time()))
                if not silent and self.tab == "home" and not self.detail_item and not self.query.get() and not self.player_view:
                    self.render()  # a background refresh does not rebuild the page you are looking at
                if not silent or quiet_toast:
                    self.toast(T('Bibliotheek bijgewerkt  ·  {} titels').format(number(len(entries))), "refresh")
            def save_and_prepare():
                data.save_state(new_state, state_path)
                return self.prepare_library(entries)  # the heavy part, here instead of on the screen thread
            self.run(save_and_prepare, saved, failed, executor=self.background_workers)
        self.run(lambda: data.catalog(source), loaded, failed, executor=self.background_workers)

    # ------------------------------------------------------------ chrome

    def build_sidebar(self):
        side = tk.Frame(self.root, bg=SIDE, width=S(SIDEBAR_W))
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        tk.Frame(self.root, bg=LINE, width=1).pack(side="left", fill="y")
        self.logo_photo = ImageTk.PhotoImage(ui.render_logo())
        logo = tk.Label(side, image=self.logo_photo, bg=SIDE, cursor="hand2")
        logo.pack(anchor="w", padx=S(22), pady=(S(26), S(22)))
        logo.bind("<Button-1>", lambda _: self.select("home"))

        self.query = tk.StringVar()
        self.query.trace_add("write", self.schedule_search)
        self.nav = {}

        def item(parent, key, icon, text=None, command=None):
            pill = Pill(parent, text or TABS[key], command or (lambda: self.select(key)), kind="nav", icon=icon,
                        h=40, width=SIDEBAR_W - 32, align="left", radius=10, px=12.5, padx=14)
            pill.pack(anchor="w", padx=S(16), pady=1)
            self.nav[key] = pill

        separators = []

        def separator(parent):
            line = tk.Frame(parent, bg=LINE, height=1)
            line.pack(fill="x", padx=S(26), pady=S(10))
            separators.append(line)

        item(side, "home", "home")
        item(side, "live", "live")
        item(side, "guide", "guide")
        separator(side)
        item(side, "movie", "film")
        item(side, "series", "series")
        separator(side)
        item(side, "favorites", "heart")
        item(side, "watchlists", "folder")
        item(side, "downloads", "download")
        item(side, "phone", "phone", T("Op je telefoon"), lambda: self.open_share())

        bottom = tk.Frame(side, bg=SIDE)
        # packed before the logo: in a low window the top list gives way, never Settings or the profile
        bottom.pack(side="bottom", fill="x", pady=(0, S(14)), before=logo)
        self.update_slot = tk.Frame(bottom, bg=SIDE)  # "Update klaar · Herstarten" appears here
        self.update_slot.pack(fill="x")
        separator(bottom)
        item(bottom, "source", "wifi", T("Provider koppelen"), self.configure_source)
        item(bottom, "settings", "gear")
        if not STORE:  # the Microsoft Store updates the Store edition itself
            item(bottom, "updates", "refresh", T("Updates zoeken"), lambda: self.check_update(quiet=False))
        separator(bottom)
        chip = tk.Frame(bottom, bg=SIDE, padx=S(12), pady=S(6), cursor="hand2")
        chip.pack(fill="x", padx=S(16))
        self.chip_avatar = tk.Label(chip, bg=SIDE, bd=0)
        self.chip_avatar.pack(side="left")
        names = tk.Frame(chip, bg=SIDE)
        names.pack(side="left", padx=S(12))
        self.chip_name = label(names, "", 11, TEXT, SIDE, True, anchor="w")
        self.chip_name.pack(anchor="w")
        self.chip_sub = label(names, T("Profiel wisselen"), 8, DIM, SIDE, anchor="w")
        self.chip_sub.pack(anchor="w")
        tk.Label(chip, image=ui.pill_photo(icon="swap", kind="quiet", h=28, hover=False, disabled=False),
                 bg=SIDE).pack(side="right")
        ui.bind_hover(chip, lambda: ui.set_bg(chip, "#1a1a21"), lambda: ui.set_bg(chip, SIDE))
        ui.bind_click(chip, lambda: self.show_profiles())
        self.sidebar = side

        def fit(event=None):
            """Low window (small laptop, 125 % scaling): tighter spacing so every button still fits."""
            if event is not None and event.widget is not side:
                return
            compact = side.winfo_height() < S(800)
            if getattr(self, "sidebar_compact", None) == compact:
                return
            self.sidebar_compact = compact
            logo.pack_configure(pady=(S(14), S(10)) if compact else (S(26), S(22)))
            for line in separators:
                line.pack_configure(pady=S(4) if compact else S(10))
        side.bind("<Configure>", fit, add="+")

    def wheel(self, event, delta=None):
        delta = event.delta if delta is None else delta
        scroller = getattr(self, "panel_scroller", None)
        if scroller is not None and scroller.winfo_exists() and scroller.winfo_ismapped():
            x, y = self.root.winfo_pointerxy()
            if scroller.winfo_rootx() <= x < scroller.winfo_rootx() + scroller.winfo_width() and \
                    scroller.winfo_rooty() <= y < scroller.winfo_rooty() + scroller.winfo_height():
                scroller.yview_scroll(int(-delta / 120 * 3) or (-1 if delta > 0 else 1), "units")
                return
        if self.player_view or self.sheet_close or self.picker is not None or isinstance(event.widget, (tk.Listbox, str)):
            return
        if self.search_open:
            widget = event.widget
            while widget is not None and widget is not self.results_panel:
                widget = getattr(widget, "master", None)
            if widget is not None:
                return
        self.smooth_scroll(-delta / 120 * S(120))

    def hwheel(self, event):
        if self.player_view or self.picker is not None:
            return
        widget = event.widget
        while widget is not None and not getattr(widget, "hscroll", False):
            widget = getattr(widget, "master", None)
        if widget is not None:
            self.glide(widget, -event.delta / 120 * S(220))
        else:
            self.wheel(event)

    def route_key(self, event):
        if self.overlay_keys:
            return self.overlay_keys(event)
        if self.player_keys:
            return self.player_keys(event)
        char = getattr(event, "char", "")
        if char and char.isdigit() and not isinstance(event.widget, tk.Entry) and not self.sheet_close \
                and self.tab == "live" and getattr(self, "live_jump", None) and not self.search_open:
            self.zap_input(char, self.live_items, self.live_jump)
            return "break"
        return None

    def slash(self, event):
        if self.overlay_keys or self.player_keys or self.sheet_close or isinstance(event.widget, tk.Entry):
            return None
        self.open_search()
        return "break"

    def arrow(self, event, delta):
        if self.overlay_keys:
            return self.overlay_keys(event)
        if self.player_keys:
            return self.player_keys(event)
        if self.search_open:
            self.search_move(delta)
            return "break"
        if self.sheet_close:
            return None
        try:
            focused = self.root.focus_get()
        except (KeyError, tk.TclError):
            focused = None
        if self.live_nav and not isinstance(focused, (tk.Entry, tk.Listbox)):
            self.live_nav(delta)
            return "break"
        return None

    def escape(self, event):
        if self.trailer_view is not None:
            self.close_trailer()
            return "break"
        if self.overlay_keys:
            return self.overlay_keys(event)
        if self.search_open:
            self.close_search()
            return "break"
        if self.player_keys:
            return self.player_keys(event)
        if self.sheet_close:
            self.sheet_close()
            return "break"
        if isinstance(event.widget, tk.Entry):
            return None
        if self.detail_item:
            self.back()
        return None

    def sheet(self, w, h):
        """A panel that opens inside the app, on top of the current page."""
        if self.sheet_close:
            self.sheet_close()
        if self.stage_mode == "slot":
            self.set_stage("mini")
        overlay = tk.Frame(self.main, bg="#060609")
        overlay.place(x=0, y=0, relwidth=1, relheight=1)
        overlay.lift()
        card = tk.Frame(overlay, bg=SIDE, highlightthickness=1, highlightbackground=LINE)
        card.place(relx=.5, rely=.5, anchor="center")
        tk.Frame(card, bg=SIDE, width=S(w), height=0).pack()
        card.closable = True

        def close():
            if overlay.winfo_exists():
                overlay.destroy()
            if self.sheet_close is request:
                self.sheet_close = None
            self.queue_place()

        def request():
            if card.closable:
                close()
        card.close = close
        closer = Pill(card, "", request, kind="ghost", icon="close", h=34)
        closer.place(relx=1, x=-S(16), y=S(16), anchor="ne")
        self.root.after_idle(lambda: closer.winfo_exists() and closer.lift())
        overlay.bind("<Button-1>", lambda e: request() if e.widget is overlay else None)
        self.sheet_close = request
        self.queue_place()
        return card

    def show_log(self):
        """The error log, inside the app."""
        try:
            text = data.LOG.read_text(encoding="utf-8", errors="replace") if data.LOG.exists() else ""
        except OSError as error:
            text = T('Het logboek kon niet worden gelezen: {}').format(error_text(error))
        text = text.strip()
        try:
            started = (data.ROOT / "start.log").read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            started = ""
        if started:
            text = (text + "\n\n" if text else "") + "--- Laatste start ---\n" + started
        lines = text.splitlines()
        if len(lines) > 600:
            text = "…\n" + "\n".join(lines[-600:])
        card = self.sheet(760, 0)
        body = tk.Frame(card, bg=SIDE, padx=S(30), pady=S(26))
        body.pack(fill="both", expand=True)
        label(body, T("Logboek"), 18, TEXT, SIDE, True).pack(anchor="w")
        if not text:
            box = tk.Frame(body, bg=SIDE)
            box.pack(fill="x", pady=(S(30), S(20)))
            Pill(box, "", None, kind="ghost", icon="check", h=64).pack()
            label(box, T("Alles werkt naar behoren"), 15, TEXT, SIDE, True).pack(pady=(S(14), S(4)))
            label(box, T("Er staan geen fouten in het logboek. Gaat er ooit iets mis, dan zie je het hier."), 10, MUTED,
                  SIDE).pack()
            return
        label(body, T("Wat Zono onlangs niet lukte. Stuur dit mee als je hulp vraagt."), 10, MUTED, SIDE).pack(
            anchor="w", pady=(S(4), S(14)))
        holder = tk.Frame(body, bg=PANEL, highlightthickness=1, highlightbackground=LINE)
        holder.pack(fill="both", expand=True)
        view = tk.Text(holder, bg=PANEL, fg=SOFT, insertbackground=TEXT, relief="flat", bd=0, wrap="word",
                       font=("Consolas", 9), padx=S(14), pady=S(12), height=22, width=96, highlightthickness=0)
        bar = ttk.Scrollbar(holder, orient="vertical", command=view.yview, style="Zono.Vertical.TScrollbar")
        view.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        view.pack(side="left", fill="both", expand=True)
        view.insert("1.0", text)
        view.configure(state="disabled")
        view.see("end")
        view.bind("<MouseWheel>", lambda e: (view.yview_scroll(-int(e.delta / 120) * 3, "units"), "break")[1])
        tools = tk.Frame(body, bg=SIDE)
        tools.pack(fill="x", pady=(S(16), 0))

        def copy():
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.toast(T("Logboek gekopieerd"))

        def clear():
            try:
                data.LOG.unlink(missing_ok=True)
            except OSError as error:
                self.toast(elide(error_text(error), 10, S(420), True), "close")
                return
            if self.sheet_close:
                self.sheet_close()
            self.toast(T("Logboek gewist"), "trash")
        Pill(tools, T("Kopiëren"), copy, kind="primary", icon="check", h=40, padx=16).pack(side="left")
        Pill(tools, T("Wissen"), clear, kind="ghost", icon="trash", h=40, padx=16).pack(side="left", padx=S(10))
        Pill(tools, T("Probleem melden"), lambda: self.report_problem(), kind="ghost", icon="send", h=40,
             padx=16).pack(side="left")

    def content_resized(self, _=None):
        if _ is not None and getattr(_, "widget", None) is not self.content:
            return
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def canvas_resized(self, event):
        self.canvas.itemconfigure(self.viewport, width=event.width)
        if self.live_layout:
            if self.layout_job:
                self.root.after_cancel(self.layout_job)
            self.layout_job = self.root.after(120, lambda w=event.width: self.live_layout and self.live_layout(w))
        if self.last_width and abs(event.width - self.last_width) > S(90) and self.has_grid:
            if self.resize_job:
                self.root.after_cancel(self.resize_job)
            self.resize_job = self.root.after(350, self.render)
        if not self.last_width or abs(event.width - self.last_width) > S(90):
            self.last_width = event.width

    def page_width(self):
        width = self.canvas.winfo_width()
        return width if width > 1 else self.root.winfo_width() - S(SIDEBAR_W) - S(12)

    def toast(self, text, icon="check"):
        if self.toast_widget is not None and self.toast_widget.winfo_exists():
            self.toast_widget.destroy()
        photo = ui.pill_photo(text=text, icon=icon, kind="toast", h=46, px=12.5, padx=22, hover=False, disabled=False)
        key = "#010102"
        widget = None
        if os.name == "nt":
            # A tiny see-through window, so the rounded corners show the page instead of dark squares.
            try:
                widget = tk.Toplevel(self.root, bg=key)
                widget.overrideredirect(True)
                widget.attributes("-transparentcolor", key)
                inner = tk.Label(widget, image=photo, bg=key, bd=0)
                inner.pack()
                widget.update_idletasks()
                width, height = photo.width(), photo.height()
                left = self.root.winfo_rootx() + S(SIDEBAR_W) + (self.root.winfo_width() - S(SIDEBAR_W) - width) // 2
                if self.player_view is not None:
                    left = self.root.winfo_rootx() + (self.root.winfo_width() - width) // 2
                top = self.root.winfo_rooty() + self.root.winfo_height() - height - S(30)
                widget.geometry(f"{width}x{height}+{left}+{top}")
                ui.window_style(widget, no_activate=True)
                widget.lift()
            except tk.TclError:
                if widget is not None:
                    widget.destroy()
                widget = None
        if widget is None:
            widget = tk.Label(self.root, image=photo, bg=BG, bd=0)
            widget.place(relx=.5, x=S(SIDEBAR_W) // 2, rely=1, y=-S(30), anchor="s")
            widget.lift()
        widget.photo = photo
        self.toast_widget = widget
        widget.after(2600, lambda: widget.winfo_exists() and widget.destroy())

    # ------------------------------------------------------------ jobs

    def watch_stalls(self, expected=None):
        """Count moments the screen did not respond for over a second, and on which page (for the statistics)."""
        now = monotonic()
        if expected is not None:
            late = (now - expected) * 1000
            if health.STALL_MS <= late < 60000:  # longer: the PC slept, that is not Zono
                page = "player" if self.player_view is not None else "detail" if self.detail_item else self.tab
                health.stall(late, page)
        self.root.after(250, lambda: self.watch_stalls(monotonic() + 0.25))

    def save_health(self):
        self.root.after(300000, self.save_health)
        self.run(health.save, lambda _: None, lambda _: None,
                 executor=self.background_workers, source_scoped=False)

    def call_soon(self, action):
        """Run action on the screen thread. Safe to call from any thread (Tk itself is not)."""
        future = Future()
        future.set_result(None)
        self.results.put((future, lambda _: action(), lambda _: None))

    def run(self, action, done, failed, artwork=False, executor=None, source_scoped=True):
        executor = executor or (self.art_workers if artwork else self.workers)
        generation = getattr(self, "source_generation", 0)

        def guarded(handler):
            def deliver(value):
                if not source_scoped or generation == getattr(self, "source_generation", 0):
                    handler(value)
            return deliver

        scope = getattr(self, "worker_scope", None)

        def work():
            if not source_scoped or scope is None:
                return action()
            scope.generation = generation
            try:
                if generation == self.source_generation:
                    return action()
            finally:
                del scope.generation

        job = executor.submit(work)
        if source_scoped and hasattr(self, "source_jobs"):
            self.source_jobs.add(job)
        job.add_done_callback(lambda future: self.results.put((future, guarded(done), guarded(failed))))
        return job

    def poll(self):
        """Hand finished background work to the screen. Always keeps itself going, whatever a handler does."""
        try:
            # a time budget instead of a count: pictures arrive in bursts and each one costs the screen thread a
            # little, so hand over what fits in ~12 ms and keep the rest for the next round (smooth scrolling)
            budget = perf_counter() + (0.004 if self.scrolling() else 0.012)  # while scrolling, frames come first
            for _ in range(32):
                if self.results.empty() or perf_counter() > budget:
                    break
                future, done, failed = self.results.get()
                if future.cancelled():
                    continue
                try:
                    value = future.result()
                except Exception as error:
                    handler, argument = failed, error
                else:
                    handler, argument = done, value
                try:
                    handler(argument)
                except tk.TclError:
                    pass
                except Exception:
                    self.report_error(*sys.exc_info())
        finally:
            self.root.after(40 if self.results.empty() else 15, self.poll)

    # ------------------------------------------------------------ navigation

    def select(self, tab):
        self.close_search()
        if tab != self.tab:
            self.guide_day = 0
        self.tab = tab
        self.detail_item = self.detail_origin = None
        self.category = None
        if self.query.get():
            self.query.set("")
        for key, widget in self.nav.items():
            if key in TABS:
                widget.update_pill(kind="nav_on" if key == tab else "nav")
        self.reset_view()

    def schedule_search(self, *_):
        if self.search_job:
            self.root.after_cancel(self.search_job)
        self.search_job = self.root.after(220, self.reset_view)

    def cancel_search_reset(self):
        if self.search_job:
            self.root.after_cancel(self.search_job)
            self.search_job = None

    def reset_view(self):
        self.cancel_search_reset()
        manual_catalogue = self.tab in ("movie", "series", "watchlists") and not self.query.get().strip()
        self.limit = CATALOGUE_PAGE_SIZE if manual_catalogue else 30
        self.render()
        self.canvas.yview_moveto(0)

    def in_category(self, item):
        return self.category is None or str(item.get("group") or "Overige") == self.category

    def render(self):
        PICTURES.screen_busy(0.3)
        if self.sheet_close:
            self.sheet_close()
        if self.search_open and not self.search_var.get():
            self.close_search()
        self.generation += 1
        self.catalogue_return_scroll = None
        self.deferred.clear()
        if self.scroll_job:
            self.root.after_cancel(self.scroll_job)
            self.scroll_job, self.scroll_target = None, None
            fine_timer("scroll", False)
        self.listeners.pop("slot", None)
        if self.stage_mode == "slot":
            self.stage_mode, self.stage_target = "mini", None
        for job in self.art_jobs:
            job.cancel()
        self.art_jobs.clear()
        for job in (self.rotate_job, self.resize_job, self.layout_job):
            if job:
                self.root.after_cancel(job)
        self.rotate_job = self.resize_job = self.layout_job = None
        self.live_nav = self.live_layout = self.hero_canvas = self.episode_anchor = None
        self.live_jump, self.live_items = None, []
        self.has_grid = False
        self.grow_page = None  # "show more" belongs to the page that is being replaced
        old = self.content
        fresh = tk.Frame(self.canvas, bg=BG)
        fresh.bind("<Configure>", self.content_resized)
        self.canvas.itemconfigure(self.viewport, window=fresh, width=max(1, self.canvas.winfo_width()))
        self.content = fresh
        # removing hundreds of posters takes a moment: do it after the new page is on screen
        self.root.after(120, lambda: old.destroy() if old.winfo_exists() else None)
        self.queue_place()
        query = self.query.get().strip().casefold()
        if self.detail_item and not query:
            self.detail(self.detail_item)
            return
        if self.tab == "downloads" and not query:
            self.downloads_view()
            return
        if self.tab == "settings" and not query:
            self.settings_view()
            return
        if self.tab in ("live", "guide"):
            pool = self.by_kind.get("live", [])
            entries = self.search_items(query) if query else [i for i in pool if self.in_category(i)]
            if self.tab == "live":
                head = self.page_header(T("Live TV"), T('{} zenders').format(number(len(pool))) if pool else T("Nog geen zenders"))
                if len(pool) > 1:
                    Pill(head, T("Multiview"), lambda: self.open_multiview(), kind="ghost", icon="grid", h=38,
                         padx=14).place(relx=1, x=-S(64), rely=0, anchor="ne")
                    Pill(head, T("Zenders beheren"), self.manage_channels, kind="ghost", icon="pencil", h=38,
                         padx=14).place(relx=1, x=-S(210), rely=0, anchor="ne")
                self.live_view(pool, entries)
            else:
                self.guide_view(pool, entries)
            return
        if query:
            filters = vod_filters.normalize(self.preferences.get("vod_filters"))
            results = self.search_items(query, filters)
            self.page_header(T("Zoekresultaten"), T('{} titels voor “{}”').format(number(len(results)), self.query.get().strip()))
            self.vod_filter_button(filters)
            programmes = self.guide_results(query) if self.search_kind() is None else 0
            if results or not programmes:
                self.section(None, results, grid=True)
            return
        if self.tab == "home":
            self.build_home()
            return
        if self.tab == "watchlists":
            self.watchlists_view()
            return
        if self.tab == "favorites":
            entries = list(self.favorites.values())
            self.page_header(T("Favorieten"), T('{} bewaarde titels en zenders').format(number(len(entries))))
            self.section(None, entries, grid=True,
                         empty=T("Klik op het hartje bij een titel of zender om hem hier te bewaren."))
            return
        pool = self.by_kind.get(self.tab, [])
        count_text = T('{} films in je bibliotheek') if self.tab == "movie" else T('{} series in je bibliotheek')
        self.page_header(TABS[self.tab], count_text.format(number(len(pool))))
        self.category_chips(pool)
        entries = pool if self.category is None else [i for i in pool if self.in_category(i)]
        filters = vod_filters.normalize(self.preferences.get("vod_filters"))
        self.vod_filter_button(filters)
        if filters:
            entries = [item for item in entries if vod_filters.matches(item, filters, self.watched)]
        self.section(None, entries, grid=True, manual_grid=True)

    def commit_watchlists(self, updated):
        try:
            data.write_json(data.STATE.with_name("watchlists.json"), updated, backup=True)
        except OSError as error:
            messagebox.showerror("Zono", error_text(error), parent=self.root)
            return False
        self.watchlists = updated
        return True

    def watchlists_view(self):
        head = self.page_header(T("Kijklijsten"), T("Bewaar films en series in je eigen lijsten."))
        Pill(head, T("Nieuwe kijklijst"), self.edit_watchlist, icon="folder", kind="ghost", h=36).pack(
            anchor="w", pady=(S(10), 0))
        choices = list(self.watchlists)
        if not choices:
            return
        if self.watchlist_id not in self.watchlists:
            self.watchlist_id = choices[0]
        lid = self.watchlist_id
        row = self.watchlists[lid]
        bar = tk.Frame(self.content, bg=BG)
        bar.pack(fill="x", padx=S(44), pady=(0, S(16)))
        pick = ttk.Combobox(bar, values=[self.watchlists[i]["name"] for i in choices], state="readonly", width=26)
        pick.current(choices.index(lid))
        pick.pack(side="left")

        def select_list(_):
            if pick.current() >= 0:
                self.watchlist_id = choices[pick.current()]
                self.reset_view()

        def delete():
            if messagebox.askyesno(T("Kijklijst verwijderen"), T('Kijklijst “{}” verwijderen?').format(row["name"]),
                                   parent=self.root):
                updated = {key: value for key, value in self.watchlists.items() if key != lid}
                if self.commit_watchlists(updated):
                    self.reset_view()

        pick.bind("<<ComboboxSelected>>", select_list)
        Pill(bar, T("Naam wijzigen"), lambda: self.edit_watchlist(lid), kind="ghost", icon="pencil", h=32).pack(
            side="left", padx=S(8))
        Pill(bar, T("Verwijderen"), delete, kind="ghost", icon="trash", h=32).pack(side="left")
        if row["titles"] and self.watchlist_index is None:
            # Only index the active, filtered catalogue, and only on first visiting a populated list.
            self.watchlist_index = {watchlists.title_key(item): item
                                    for kind in watchlists.KINDS for item in self.by_kind.get(kind, ())}
        index = self.watchlist_index or {}
        entries = [index[key] for key in row["titles"] if key in index]
        if len(entries) < len(row["titles"]):
            label(self.content, T("Sommige bewaarde titels zijn niet beschikbaar in je huidige bibliotheek."),
                  10, MUTED, wraplength=S(430), justify="left").pack(anchor="w", padx=S(44), pady=(0, S(12)))
        self.section(None, entries, grid=True, manual_grid=True,
                     empty=T("Gebruik ‘Kijklijst’ bij een film of serie om die hier te bewaren."))

    def edit_watchlist(self, lid=None, item=None):
        if lid is None and len(self.watchlists) >= watchlists.MAX_LISTS:
            self.toast(T("Je hebt het maximum aantal kijklijsten bereikt."), "close")
            return
        panel = self.sheet(420, 230)
        box = tk.Frame(panel, bg=SIDE, padx=S(24), pady=S(22))
        box.pack(fill="both", expand=True)
        title = T("Naam wijzigen") if lid else T("Nieuwe kijklijst")
        label(box, title, 18, TEXT, SIDE, True).pack(anchor="w")
        name = tk.StringVar(value=self.watchlists[lid]["name"] if lid else "")
        field = self.field(box, T("Naam"), name)
        status = label(box, "", 10, ACCENT_SOFT, SIDE, wraplength=S(360), justify="left")
        status.pack(anchor="w", pady=S(6))

        def save(_=None):
            value = " ".join(name.get().split())
            if not watchlists.name_available(self.watchlists, value, lid):
                status.configure(text=T("Kies een unieke naam met 1 tot 48 tekens."))
                return
            identity = lid or watchlists.new_id()
            keys = self.watchlists[lid]["titles"] if lid else []
            key = watchlists.title_key(item) if item else None
            if key:
                keys = [key]
            if self.commit_watchlists(dict(self.watchlists, **{identity: {"name": value, "titles": keys}})):
                panel.close()
                if self.tab == "watchlists" and self.detail_item is None:
                    self.watchlist_id = identity
                    self.reset_view()
                if item:
                    self.toast(T("Kijklijst bijgewerkt"))

        field.bind("<Return>", save)
        field.focus_set()
        Pill(box, T("Opslaan"), save, kind="primary", h=38).pack(anchor="w")

    def choose_watchlist(self, item):
        key = watchlists.title_key(item)
        if not key:
            return
        if not self.watchlists:
            self.edit_watchlist(item=item)
            return
        panel = self.sheet(420, 230)
        box = tk.Frame(panel, bg=SIDE, padx=S(24), pady=S(22))
        box.pack(fill="both", expand=True)
        label(box, T("Kijklijst"), 18, TEXT, SIDE, True).pack(anchor="w")
        label(box, item["title"], 11, SOFT, SIDE, wraplength=S(360), justify="left").pack(anchor="w", pady=S(8))
        choices = list(self.watchlists)
        pick = ttk.Combobox(box, values=[self.watchlists[lid]["name"] for lid in choices], state="readonly", width=30)
        current = self.watchlist_id if self.tab == "watchlists" else next(
            (lid for lid in choices if key in self.watchlists[lid]["titles"]), None)
        pick.current(choices.index(current) if current in choices else 0)
        pick.pack(anchor="w", pady=(0, S(10)))

        def caption():
            selected = choices[pick.current()]
            return T("Uit lijst halen") if key in self.watchlists[selected]["titles"] else T("Aan lijst toevoegen")

        def toggle():
            updated = watchlists.with_title(self.watchlists, choices[pick.current()], key)
            if updated is None:
                self.toast(T("Deze kijklijst is vol."), "close")
            elif self.commit_watchlists(updated):
                panel.close()
                if self.tab == "watchlists" and self.detail_item is None:
                    self.reset_view()
                self.toast(T("Kijklijst bijgewerkt"))

        actions = tk.Frame(box, bg=SIDE)
        actions.pack(anchor="w")
        action = Pill(actions, caption(), toggle, kind="primary", h=36)
        action.pack(side="left", padx=(0, S(8)))
        pick.bind("<<ComboboxSelected>>", lambda _: action.update_pill(text=caption()))
        Pill(actions, T("Nieuwe kijklijst"), lambda: self.edit_watchlist(item=item), kind="ghost", h=36).pack(side="left")

    def vod_filter_button(self, filters):
        caption = T("Filters") + (f"  ·  {len(filters)}" if filters else "")
        Pill(self.content, caption, self.show_vod_filters, kind="chip", h=34).pack(
            anchor="w", padx=S(44), pady=(0, S(10)))

    def show_vod_filters(self):
        filters = vod_filters.normalize(self.preferences.get("vod_filters"))
        panel = self.sheet(420, 290)
        box = tk.Frame(panel, bg=SIDE, padx=S(22), pady=S(22))
        box.pack(fill="both", expand=True)
        label(box, T("Filters"), 19, TEXT, SIDE, True).pack(anchor="w", pady=(0, S(14)))
        year = tk.StringVar(value=filters.get("year", ""))
        entry = self.field(box, T("Jaar"), year)
        line = tk.Frame(box, bg=SIDE)
        line.pack(fill="x")
        label(line, T("Nog niet gezien"), 11, TEXT, SIDE).pack(side="left")
        choice = Switch(line, filters.get("unwatched", False))
        choice.pack(side="right")
        error = label(box, "", 10, ACCENT_SOFT, SIDE, wraplength=S(355), justify="left")
        error.pack(anchor="w", pady=(S(7), 0))

        def apply(value=None):
            raw = year.get().strip()
            if value is None and raw and not vod_filters.valid_year(raw):
                error.configure(text=T("Vul een jaartal met vier cijfers in."))
                return
            selected = value if value is not None else {"year": raw, "unwatched": choice.value}
            self.remember_preference("vod_filters", vod_filters.normalize(selected))
            panel.close()
            self.reset_view()

        buttons = tk.Frame(box, bg=SIDE)
        buttons.pack(fill="x", pady=(S(12), 0))
        Pill(buttons, T("Wissen"), lambda: apply({}), kind="ghost", h=36).pack(side="left")
        Pill(buttons, T("Toepassen"), apply, kind="primary", h=36).pack(side="right")
        entry.bind("<Return>", lambda _: apply())

    def page_header(self, title, subtitle=None, parent=None):
        head = tk.Frame(parent or self.content, bg=BG)
        head.pack(fill="x", padx=S(44), pady=(S(36), S(16)))
        label(head, title, 26, TEXT, BG, True).pack(anchor="w")
        if subtitle:
            label(head, subtitle, 11, MUTED).pack(anchor="w", pady=(2, 0))
        return head

    def chip_strip(self, parent, options, active, pick, padx=44, pady=(0, 20), extra=None, heart=None, loved=()):
        holder = tk.Frame(parent, bg=BG)
        holder.pack(fill="x", padx=S(padx), pady=(S(pady[0]), S(pady[1])))
        arrows = tk.Frame(holder, bg=BG)
        if heart:
            Pill(holder, heart[0], heart[2], kind="chip_on" if heart[1] == "heart_fill" else "ghost", icon=heart[1],
                 h=34, px=11.5).pack(side="right", padx=(S(10), 0))
        if extra:
            Pill(holder, extra[0], extra[2], kind="ghost", icon="search", h=34, px=11.5,
                 badge=number(extra[1])).pack(side="right", padx=(S(10), 0))
        strip = tk.Canvas(holder, bg=BG, height=S(34), highlightthickness=0, xscrollincrement=1)
        strip.hscroll = True
        strip.pack(side="left", fill="x", expand=True)
        inner = tk.Frame(strip, bg=BG)
        strip.create_window(0, 0, window=inner, anchor="nw")
        pills = {}
        for value, text, count in options:
            pill = Pill(inner, elide(text, 10, S(220), True), lambda v=value: pick(v),
                        kind="chip_on" if value == active else "chip", h=34, px=11.5,
                        badge=number(count) if count is not None else "",
                        icon="heart_fill" if value in loved and value is not None else None)
            pill.pack(side="left", padx=(0, S(8)))
            pills[value] = pill
        Pill(arrows, "", lambda: self.glide(strip, -strip.winfo_width() * 0.7), kind="ghost", icon="back", h=32).pack(side="left", padx=(S(8), S(4)))
        Pill(arrows, "", lambda: self.glide(strip, strip.winfo_width() * 0.7), kind="ghost", icon="next", h=32).pack(side="left")

        def sync(_=None):
            strip.configure(scrollregion=(0, 0, inner.winfo_reqwidth(), S(34)))
            if inner.winfo_reqwidth() > strip.winfo_width() > 1:
                if not arrows.winfo_ismapped():
                    arrows.pack(side="right", before=strip)
            else:
                arrows.pack_forget()
        inner.bind("<Configure>", sync)
        strip.bind("<Configure>", sync)
        return pills

    def category_chips(self, pool, pady=(0, 22)):
        counts = {}
        for item in pool:
            group = str(item.get("group") or "Overige")
            counts[group] = counts.get(group, 0) + 1
        if len(counts) < 2:
            return

        def pick(value):
            self.category = value
            self.reset_view()
        kind = next((str(i.get("kind")) for i in pool if i.get("kind")), "movie")
        followed = {g for k, g in self.favorite_groups() if k == kind}
        extra = None
        if len(counts) <= 16:
            groups = sorted(counts, key=str.casefold)
        else:
            groups = sorted(counts, key=lambda g: (-counts[g], g.casefold()))[:10]
            if self.category in counts and self.category not in groups:
                groups.insert(0, self.category)
            extra = (T("Alle categorieën"), len(counts), lambda: self.category_picker(counts, pick))
        chosen = self.preferred_countries()
        if chosen:
            rank = lambda g: (chosen.index(c) if (c := countries.detect_text(g)) in chosen else len(chosen))
            groups = sorted(groups, key=rank)
        groups = [g for g in groups if g in followed] + [g for g in groups if g not in followed]
        for g in followed:
            if g in counts and g not in groups:
                groups.insert(0, g)
        options = [(None, T("Alle"), len(pool))] + [(g, g, counts[g]) for g in groups]
        heart = None
        if self.category is not None and self.category in counts:
            on = self.category in followed
            heart = (T("Bij Ontdekken") if on else T("Volgen"), "heart_fill" if on else "heart",
                     lambda: self.toggle_favorite_group(kind, self.category))
        self.chip_strip(self.content, options, self.category, pick, pady=pady, extra=extra, heart=heart,
                        loved=followed)

    def category_picker(self, counts, pick):
        window = self.sheet(480, 600)
        frame = tk.Frame(window, bg=SIDE, padx=S(28), pady=S(24))
        frame.pack(fill="both", expand=True)
        label(frame, T("Categorieën"), 18, TEXT, SIDE, True).pack(anchor="w")
        label(frame, T('{} categorieën').format(number(len(counts))), 10, MUTED, SIDE).pack(anchor="w", pady=(2, S(10)))
        query = tk.StringVar()
        entry = self.field(frame, T("Zoek een categorie"), query)
        holder, listing = self.styled_list(frame)
        listing.configure(height=14)
        holder.pack(fill="both", expand=True, pady=(S(14), 0))
        shown = []

        def refresh(*_):
            text = query.get().strip().casefold()
            shown[:] = [g for g in sorted(counts, key=str.casefold) if text in g.casefold()]
            listing.delete(0, "end")
            for group in shown:
                listing.insert("end", f"  {group}   ·   {number(counts[group])}")
            if shown:
                listing.selection_set(0)

        def choose(_=None):
            selection = listing.curselection()
            if selection:
                value = shown[selection[0]]
                window.close()
                pick(value)
        query.trace_add("write", refresh)
        listing.bind("<Double-Button-1>", choose)
        listing.bind("<Return>", choose)
        entry.bind("<Return>", choose)
        entry.bind("<Down>", lambda _: listing.focus_set())
        refresh()
        entry.focus_set()

    # ------------------------------------------------------------ home + hero

    def home_layout(self):
        """[(key, shown)] in the order the viewer chose; new sections are added at the end."""
        saved = self.preferences.get("home_layout")
        known = {key for key, _, _ in HOME_SECTIONS}
        layout = []
        if isinstance(saved, list):
            for entry in saved:
                if isinstance(entry, (list, tuple)) and len(entry) == 2 and entry[0] in known \
                        and entry[0] not in {k for k, _ in layout}:
                    layout.append((entry[0], bool(entry[1])))
        for key, _, _ in HOME_SECTIONS:
            if key not in {k for k, _ in layout}:
                layout.append((key, True))
        return layout

    def build_home(self):
        movies, series = self.best.get("movie", []), self.best.get("series", [])
        with_art = lambda items: [i for i in items if art_url(i, "backdrop", "image")]
        size = int(self.preferences.get("home_row_size", 20) or 20)
        hero_mode = self.preferences.get("home_hero", "mix")
        if hero_mode == "movie":
            featured = with_art(movies[:20])[:8] or movies[:8]
        elif hero_mode == "series":
            featured = with_art(series[:20])[:8] or series[:8]
        elif hero_mode == "mine":
            featured = [i for i in self.favorites.values() if i["kind"] != "live"][:8] or with_art(movies[:14])[:5]
        else:
            top_movies = self.top["movie"][0] if self.top["movie"][1] else []  # new and good first
            pool = top_movies + [i for i in movies[:14] if i not in top_movies]
            featured = (with_art(pool)[:5] + with_art(series[:10])[:3]) or (movies[:5] + series[:3])
        featured = featured or self.library[:1]
        if hero_mode != "off" or not self.library:
            visible = self.canvas.winfo_height() if self.canvas.winfo_height() > 1 else S(800)
            canvas = self.hero(featured, height=max(S(460), min(S(700), int(visible * .74))))
            for kind, noun in (("movie", T("Nr. {} in films")), ("series", T("Nr. {} in series"))):
                top = self.top[kind][0] if kind == "movie" else self.best[kind][:10] if self.rated.get(kind) else []
                for rank, item in enumerate(top, 1):
                    canvas.ranks[item["id"]] = (rank, noun)
        else:
            tk.Frame(self.content, bg=BG, height=S(40)).pack(fill="x")
        if not self.library:
            self.welcome_rows()
            return
        resume = sorted(self.progress.values(), key=lambda p: p.get("updated", 0), reverse=True)
        my_channels = [i for i in self.favorites.values() if i["kind"] == "live"]
        shown = {key for key, on in self.home_layout() if on}

        def now_playing(tile, item):
            if self.has_guide(item):
                self.fetch_guide(item, lambda rows, t=tile: t.set_now(rows) if t.winfo_exists() else None)

        def welcome():
            self.welcome_block()

        def resume_row():
            if resume:
                self.section(T("Verder kijken"), [p["item"] for p in resume][:size])

        def channels_row():
            if my_channels:
                self.section(T("Mijn zenders"), my_channels[:size], more="favorites", on_card=now_playing)

        def mylist_row():
            mine = [i for i in self.favorites.values() if i["kind"] != "live"]
            if mine:
                self.section(T("Mijn lijst"), mine[:size], more="favorites")

        def groups_rows():
            for kind, group in self.favorite_groups():
                pool = [i for i in self.by_kind.get(kind, []) if str(i.get("group") or "Overige") == group]
                if pool:
                    if kind != "live":
                        pool.sort(key=lambda i: -score(i))
                    self.section(group, pool[:size], more=kind, on_card=now_playing if kind == "live" else None)

        def because_row():
            because = next((p["item"] for p in resume if p["item"].get("kind") in ("movie", "series")), None)
            if because:
                group = str(because.get("group") or "")
                similar = [i for i in self.by_kind.get(because["kind"], []) if str(i.get("group") or "") == group
                           and i["id"] != because["id"] and i["id"] not in self.progress]
                similar.sort(key=lambda i: -score(i))
                if group and group != "Overige" and len(similar) >= 4:
                    self.section(T('Omdat je {} keek').format(elide(str(because['title']), 16, S(420), True)), similar[:size])

        def by_country(name, source):
            def build():
                found = {}
                for item in source:
                    code = countries.detect(item)
                    if code:
                        found.setdefault(code, []).append(item)
                return found
            return self.memo(name, source, build)

        def country_rows():
            live_by_country = by_country("live_countries", self.by_kind.get("live", []))
            for code in self.preferred_countries()[:3]:
                lives = live_by_country.get(code, [])
                if lives:
                    self.section(T('Zenders · {}').format(countries.name(code)), lives[:size], more="live", on_card=now_playing)
                titles = by_country("movie_countries", movies).get(code, []) + by_country("series_countries", series).get(code, [])
                titles.sort(key=lambda i: -score(i))
                if len(titles) >= 4:
                    self.section(T('Films en series · {}').format(countries.name(code)), titles[:size])

        top_movies, top_days = self.top["movie"]

        def top_row():
            if len(top_movies) >= 3:
                self.section(T("Top 10 nieuwe films") if top_days else T("Top 10 films"), top_movies, more="movie",
                             ranked=True)

        def movies_row():
            if movies:
                shown = {i["id"] for i in top_movies}
                rest = [i for i in movies if i["id"] not in shown][:size] if self.rated.get("movie") else movies[:size]
                self.section(T("Beste films") if self.rated.get("movie") else T("Films"), rest, more="movie")

        def series_row():
            if series:
                if self.rated.get("series") and len(series) >= 3:
                    self.section(T("Beste series"), series[:10], more="series", ranked=True)
                    if len(series) > 14:
                        self.section(T("Meer series"), series[10:10 + size], more="series")
                else:
                    self.section(T("Series"), series[:size], more="series")

        def live_row():
            lives = self.by_kind.get("live", [])
            if lives:
                last = self.preferences.get("last_channel")
                first = [i for i in lives if i["id"] == last]
                seen = {i["id"] for i in my_channels} if "channels" in shown else set()
                row = []
                for item in first + lives:
                    if item["id"] not in seen:
                        seen.add(item["id"])
                        row.append(item)
                    if len(row) == size:
                        break
                self.section(T("Meer zenders") if my_channels and "channels" in shown else T("Live TV"), row, more="live",
                             on_card=now_playing)

        def newest_row():
            # Each kind is already newest-first. Merge just enough for this row, retaining movie-first ties.
            ordered = heapq.merge(self.newest.get("movie", ()), self.newest.get("series", ()),
                                  key=lambda i: -added_of(i))
            newest = list(itertools.islice(ordered, max(0, size)))
            if len(newest) >= 4:
                self.section(T("Nieuw toegevoegd"), newest)

        def genre_rows():
            def build():
                counts, members = {}, {}
                for item in movies:
                    group = str(item.get("group") or "Overige")
                    if group != "Overige":
                        counts[group] = counts.get(group, 0) + 1
                        if len(members.setdefault(group, [])) < 40:
                            members[group].append(item)
                return counts, members
            counts, members = self.memo("genres", movies, build)
            followed = {g for k, g in self.favorite_groups() if k == "movie"}
            for group in [g for g in sorted(counts, key=lambda g: -counts[g]) if g not in followed][:4]:
                if counts[group] >= 4:
                    self.section(group, members[group][:size], more="movie")
        builders = {"welcome": welcome, "resume": resume_row, "channels": channels_row, "mylist": mylist_row,
                    "groups": groups_rows, "because": because_row, "country": country_rows, "top": top_row,
                    "movies": movies_row, "series": series_row, "live": live_row, "newest": newest_row,
                    "genres": genre_rows}
        rows = iter(key for key, on in self.home_layout() if on)

        def finish():
            tools = tk.Frame(self.content, bg=BG)
            Pill(tools, T("Ontdekken aanpassen"), self.edit_home, kind="ghost", icon="pencil", h=40, padx=16).pack(side="left")
            tools.pack(anchor="w", padx=S(44), pady=(S(10), S(40)))

        def later(key):
            builders[key]()
            following = next(rows, None)
            self.defer(finish if following is None else lambda: later(following))

        # Build the leading welcome/continue cards immediately. For a custom layout, never reorder its rows.
        # Row selection itself (genres, recommendations, regional groupings) used to run synchronously
        # even though its widgets were deferred. Yield before doing any of that scanning.
        for key in rows:
            if key not in ("welcome", "resume"):
                self.defer(lambda first=key: later(first))
                break
            builders[key]()
        else:
            self.defer(finish)

    def edit_home(self):
        """Choose which rows Ontdekken shows, in which order, and what the big banner shows."""
        card = self.sheet(620, 0)
        body = tk.Frame(card, bg=SIDE, padx=S(30), pady=S(24))
        body.pack(fill="both", expand=True)
        label(body, T("Ontdekken aanpassen"), 18, TEXT, SIDE, True).pack(anchor="w")
        label(body, T("Zet rijen aan of uit en verschuif ze met de pijltjes. Wijzigingen worden meteen bewaard."), 10,
              MUTED, SIDE).pack(anchor="w", pady=(S(2), S(10)))
        options = tk.Frame(body, bg=SIDE)
        options.pack(fill="x")
        self.choice_row(options, T("Grote banner bovenaan"), [("mix", T("Films en series")), ("movie", T("Films")),
                        ("series", T("Series")), ("mine", T("Mijn lijst")), ("off", T("Uit"))],
                        self.preferences.get("home_hero", "mix"), "home_hero", bg=SIDE, note=None)
        self.choice_row(options, T("Titels per rij"), [(10, "10"), (20, "20"), (40, "40")],
                        int(self.preferences.get("home_row_size", 20) or 20), "home_row_size", bg=SIDE, note=None)
        label(body, T("RIJEN"), 8, DIM, SIDE, True).pack(anchor="w", pady=(S(18), S(6)))
        visible = max(S(220), min(S(470), self.root.winfo_height() - S(470)))
        scroller = tk.Canvas(body, bg=SIDE, highlightthickness=0, bd=0, height=visible, yscrollincrement=S(12))
        scroller.pack(fill="x")
        holder = tk.Frame(scroller, bg=SIDE)
        holder_id = scroller.create_window(0, 0, window=holder, anchor="nw")
        holder.bind("<Configure>", lambda _: scroller.configure(scrollregion=(0, 0, holder.winfo_reqwidth(), holder.winfo_reqheight())))
        scroller.bind("<Configure>", lambda e: scroller.itemconfigure(holder_id, width=e.width))
        self.panel_scroller = scroller
        names = {key: (title, text) for key, title, text in HOME_SECTIONS}

        def save(layout):
            self.remember_preference("home_layout", [[k, on] for k, on in layout])

        def draw():
            for child in holder.winfo_children():
                child.destroy()
            layout = self.home_layout()
            for index, (key, on) in enumerate(layout):
                row = tk.Frame(holder, bg=PANEL if on else SIDE, padx=S(12), pady=S(7))
                row.pack(fill="x", pady=1)

                def toggle(value, k=key):
                    current = self.home_layout()
                    save([(x, value if x == k else v) for x, v in current])
                    draw()
                Switch(row, on, toggle).pack(side="left")
                texts = tk.Frame(row, bg=row.cget("bg"))
                texts.pack(side="left", padx=S(12))
                title, text = names[key]
                label(texts, title, 10, TEXT if on else MUTED, row.cget("bg"), True).pack(anchor="w")
                label(texts, text, 8, MUTED if on else DIM, row.cget("bg")).pack(anchor="w")

                def move(delta, i=index):
                    current = self.home_layout()
                    j = i + delta
                    if 0 <= j < len(current):
                        current[i], current[j] = current[j], current[i]
                        save(current)
                        draw()
                Pill(row, "", lambda: move(1), kind="quiet", icon="next", h=30, bg=row.cget("bg")).pack(side="right")
                Pill(row, "", lambda: move(-1), kind="quiet", icon="back", h=30, bg=row.cget("bg")).pack(side="right")
        draw()
        bottom = tk.Frame(body, bg=SIDE)
        bottom.pack(fill="x", pady=(S(16), 0))

        def finish():
            if self.sheet_close:
                self.sheet_close()
            self.render()

        def reset():
            for key, value in (("home_layout", None), ("home_hero", "mix"), ("home_row_size", 20)):
                self.remember_preference(key, value)
            draw()
        Pill(bottom, T("Klaar"), finish, kind="primary", icon="check", h=40, padx=18).pack(side="left")
        Pill(bottom, T("Standaard herstellen"), reset, kind="ghost", icon="refresh", h=40, padx=16).pack(side="left", padx=S(10))
        Pill(bottom, T("Landen kiezen"), lambda: (self.sheet_close and self.sheet_close(), self.edit_countries()),
             kind="ghost", icon="live", h=40, padx=16).pack(side="right")

    def manage_channels(self):
        """Hide channels you never watch and give channels your own name."""
        card = self.sheet(700, 0)
        body = tk.Frame(card, bg=SIDE, padx=S(30), pady=S(24))
        body.pack(fill="both", expand=True)
        label(body, T("Zenders beheren"), 18, TEXT, SIDE, True).pack(anchor="w")
        label(body, T("Verberg zenders die je nooit kijkt, of geef een zender je eigen naam. Verborgen zenders verdwijnen uit "
                    "Live TV, de gids, zoeken en Ontdekken."), 10, MUTED, SIDE, wraplength=S(620), justify="left").pack(
            anchor="w", pady=(S(2), S(10)))
        top = tk.Frame(body, bg=SIDE)
        top.pack(fill="x")
        query = tk.StringVar()
        entry = tk.Entry(top, textvariable=query, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat", font=(FONT, 11),
                         highlightthickness=1, highlightbackground=LINE, highlightcolor=ACCENT)
        entry.pack(side="left", fill="x", expand=True, ipady=S(6))
        mode = {"value": "all"}
        chips = {}

        def set_mode(value):
            mode["value"] = value
            for key, pill in chips.items():
                pill.update_pill(kind="chip_on" if key == value else "chip")
            draw()
        for value, text in (("all", T("Alle")), ("hidden", T("Verborgen")), ("renamed", T("Eigen naam"))):
            chips[value] = Pill(top, text, lambda v=value: set_mode(v), kind="chip_on" if value == "all" else "chip",
                                h=34, px=11.5, bg=SIDE)
            chips[value].pack(side="left", padx=(S(8), 0))
        visible = max(S(240), min(S(460), self.root.winfo_height() - S(420)))
        scroller = tk.Canvas(body, bg=SIDE, highlightthickness=0, bd=0, height=visible, yscrollincrement=S(12))
        scroller.pack(fill="x", pady=(S(12), 0))
        holder = tk.Frame(scroller, bg=SIDE)
        holder_id = scroller.create_window(0, 0, window=holder, anchor="nw")
        holder.bind("<Configure>", lambda _: scroller.configure(scrollregion=(0, 0, holder.winfo_reqwidth(), holder.winfo_reqheight())))
        scroller.bind("<Configure>", lambda e: scroller.itemconfigure(holder_id, width=e.width))
        self.panel_scroller = scroller
        status = label(body, "", 9, MUTED, SIDE)
        status.pack(anchor="w", pady=(S(8), 0))
        changed = {"any": False}

        def prefs():
            hidden = list(self.preferences.get("hidden_channels") or [])
            names = dict(self.preferences.get("channel_names") or {})
            return hidden, names

        def save(hidden, names):
            self.remember_preference("hidden_channels", hidden)
            self.remember_preference("channel_names", names)
            changed["any"] = True

        def draw(*_):
            for child in holder.winfo_children():
                child.destroy()
            hidden, names = prefs()
            clean = self.preferences.get("clean_names", True)
            text = query.get().strip().casefold()
            pool = [i for i in getattr(self, "raw_library", self.library) if i.get("kind") == "live"]
            rows = []
            for item in pool:
                raw = str(item.get("title", ""))
                shown = names.get(item["id"]) or (countries.clean_name(raw) if clean else raw)
                if text and text not in raw.casefold() and text not in shown.casefold():
                    continue
                if mode["value"] == "hidden" and item["id"] not in hidden:
                    continue
                if mode["value"] == "renamed" and item["id"] not in names:
                    continue
                rows.append((item, raw, shown))
            status.configure(text=T('{} zenders').format(number(len(rows))) + (T("  ·  de eerste 150 worden getoond, zoek om te verfijnen")
                                                                    if len(rows) > 150 else "")
                             + (T('  ·  {} verborgen').format(number(len(hidden))) if hidden else ""))
            for item, raw, shown in rows[:150]:
                off = item["id"] in hidden
                row = tk.Frame(holder, bg=SIDE, padx=S(10), pady=S(6))
                row.pack(fill="x", pady=1)
                texts = tk.Frame(row, bg=SIDE)
                texts.pack(side="left", fill="x", expand=True)
                name = label(texts, elide(shown, 11, S(420), True), 11, DIM if off else TEXT, SIDE, True)
                name.pack(anchor="w")
                if clean and countries.is_separator(raw):
                    label(texts, T("Scheidingslijn van je provider  ·  wordt automatisch verborgen"), 8, DIM, SIDE).pack(anchor="w")
                elif shown != raw:
                    label(texts, elide(raw, 8, S(420)), 8, DIM, SIDE).pack(anchor="w")

                def toggle(i=item):
                    h, n = prefs()
                    if i["id"] in h:
                        h.remove(i["id"])
                    else:
                        h.append(i["id"])
                    save(h, n)
                    draw()

                def rename(i=item, r=row, t=texts, current=shown):
                    for child in t.winfo_children():
                        child.destroy()
                    value = tk.StringVar(value=current)
                    field = tk.Entry(t, textvariable=value, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat",
                                     font=(FONT, 11), highlightthickness=1, highlightbackground=ACCENT)
                    field.pack(fill="x", ipady=S(4))
                    field.focus_set()
                    field.select_range(0, "end")

                    saved = {"done": False}

                    def store(_=None):
                        if saved["done"]:
                            return "break"
                        saved["done"] = True
                        h, n = prefs()
                        new = value.get().strip()
                        if new and new != str(i.get("title", "")):
                            n[i["id"]] = new
                        else:
                            n.pop(i["id"], None)
                        save(h, n)
                        draw()
                        return "break"
                    field.bind("<Return>", store)
                    field.bind("<Escape>", lambda _: (draw(), "break")[1])
                    field.bind("<FocusOut>", store)
                Pill(row, "", toggle, kind="ghost", icon="eye_off" if off else "eye", h=32, bg=SIDE).pack(side="right")
                Pill(row, "", rename, kind="quiet", icon="pencil", h=32, bg=SIDE).pack(side="right", padx=(0, S(6)))
                if item["id"] in names:
                    def reset(i=item):
                        h, n = prefs()
                        n.pop(i["id"], None)
                        save(h, n)
                        draw()
                    Pill(row, T("Oorspronkelijk"), reset, kind="quiet", h=30, bg=SIDE, padx=10).pack(side="right", padx=(0, S(6)))
            scroller.yview_moveto(0)
        query.trace_add("write", lambda *_: draw())
        draw()
        bottom = tk.Frame(body, bg=SIDE)
        bottom.pack(fill="x", pady=(S(16), 0))

        def finish():
            if self.sheet_close:
                self.sheet_close()
            if changed["any"]:
                self.set_library(self.raw_library)
                self.render()
        Pill(bottom, T("Klaar"), finish, kind="primary", icon="check", h=40, padx=18).pack(side="left")
        switch = tk.Frame(bottom, bg=SIDE)
        switch.pack(side="left", padx=S(18))

        def set_clean(value):
            self.remember_preference("clean_names", value)
            changed["any"] = True
            draw()
        Switch(switch, self.preferences.get("clean_names", True), set_clean).pack(side="left")
        label(switch, T("Namen opschonen (“4K | VRT 1 HD” → “VRT 1”)"), 10, SOFT, SIDE).pack(side="left", padx=S(10))
        entry.focus_set()

    def memo(self, name, source, build):
        """Cache a value computed from a list; refreshing the library replaces the list, which resets it."""
        cache = self.__dict__.setdefault("memo_cache", {})
        key = (name, id(source), len(source))
        if key not in cache:
            if len(cache) > 64:
                cache.clear()
            cache[key] = build()
        return cache[key]

    def detected_countries(self):
        source = getattr(self, "raw_library", self.library)

        def build():
            counts = {}
            for item in source:
                code = countries.detect(item)
                if code:
                    counts[code] = counts.get(code, 0) + 1
            return counts
        return dict(self.memo("countries", source, build))

    def country_picker(self, parent, bg, after=None):
        """Chips for the countries in this library: click in the order you want them."""
        holder = tk.Frame(parent, bg=bg)
        holder.pack(fill="x")

        def draw():
            for child in holder.winfo_children():
                child.destroy()
            counts = self.detected_countries()
            chosen = self.preferred_countries()
            if not counts:
                label(holder, T("Zono herkent nog geen landen in je zenders. Koppel eerst je provider."), 10, MUTED, bg).pack(anchor="w")
                return
            codes = chosen + sorted((c for c in counts if c not in chosen), key=lambda c: -counts[c])
            row = None
            for index, code in enumerate(codes):
                if index % 4 == 0:
                    row = tk.Frame(holder, bg=bg)
                    row.pack(anchor="w", pady=(0, S(8)))
                on = code in chosen
                text = (f"{chosen.index(code) + 1}.  " if on else "") + countries.name(code)

                def flip(c=code):
                    current = self.preferred_countries()
                    if c in current:
                        current.remove(c)
                    else:
                        current.append(c)
                    self.remember_preference("countries", current)
                    self.set_library(self.raw_library)
                    draw()
                    if after:
                        after()
                Pill(row, text, flip, kind="chip_on" if on else "chip", h=34, px=11.5,
                     badge=number(counts.get(code, 0))).pack(side="left", padx=(0, S(8)))
        draw()
        return holder

    def edit_countries(self):
        card = self.sheet(640, 0)
        body = tk.Frame(card, bg=SIDE, padx=S(30), pady=S(24))
        body.pack(fill="both", expand=True)
        label(body, T("Landen en talen"), 18, TEXT, SIDE, True).pack(anchor="w")
        label(body, T("Klik je landen aan in de volgorde die je wilt. Hun zenders komen vooraan in Live TV en de gids, "
                    "hun categorieën eerst, en Ontdekken krijgt rijen ‘Uit jouw landen’."), 10, MUTED, SIDE,
              wraplength=S(560), justify="left").pack(anchor="w", pady=(S(2), S(16)))
        self.country_picker(body, SIDE)
        self.choice_row(body, T("Zenders en titels van andere landen"),
                        [("last", T("Achteraan tonen")), ("hide", T("Verbergen"))],
                        self.preferences.get("other_countries", "last"), "other_countries", bg=SIDE, note=None,
                        after=lambda _: self.set_library(self.raw_library))

        def finish():
            if self.sheet_close:
                self.sheet_close()
            self.render()
        Pill(body, T("Klaar"), finish, kind="primary", icon="check", h=40, padx=18).pack(anchor="w", pady=(S(20), 0))

    def favorite_groups(self):
        """Categories the profile follows, as (kind, group) pairs."""
        groups = self.preferences.get("fav_groups") or []
        return [(str(k), str(g)) for k, g in groups if isinstance(g, str)] if isinstance(groups, list) else []

    def toggle_favorite_group(self, kind, group):
        groups = self.favorite_groups()
        if (kind, group) in groups:
            groups.remove((kind, group))
            self.toast(T('{} niet meer bij Ontdekken').format(group), "heart")
        else:
            groups.append((kind, group))
            self.toast(T('{} staat nu bij Ontdekken').format(group), "heart_fill")
        self.remember_preference("fav_groups", [list(g) for g in groups])
        self.render()

    def welcome_block(self):
        """A personal start: a greeting and whatever you were watching, one click away."""
        name = str((self.profile or {}).get("name") or "").strip()
        hour = datetime.now().hour
        hello = T("Goedemorgen") if 5 <= hour < 12 else T("Goedemiddag") if hour < 18 else T("Goedenavond") if hour < 23 else T("Hallo nachtuil")
        block = tk.Frame(self.content, bg=BG)
        block.pack(fill="x", padx=S(44), pady=(S(26), S(4)))
        label(block, f"{hello}{', ' + name if name else ''}", 20, TEXT, BG, True).pack(anchor="w")
        count = len(self.favorites) + len(self.favorite_groups())
        tip = (T('Jouw Ontdekken · {} favorieten staan hier bovenaan') if count != 1 else T('Jouw Ontdekken · 1 favoriet staat hier bovenaan')).format(count) if count else \
            T("Tik op het hartje bij een zender, film, serie of categorie: dan komt hij hier bovenaan.")
        label(block, tip, 10, MUTED, BG).pack(anchor="w", pady=(S(2), 0))
        if not self.preferred_countries() and len(self.detected_countries()) >= 2 \
                and not self.preferences.get("countries_asked"):
            ask = tk.Frame(block, bg=PANEL, padx=S(16), pady=S(12))
            ask.pack(anchor="w", pady=(S(14), 0))
            label(ask, T("Welke landen wil je eerst zien?"), 11, TEXT, PANEL, True).pack(side="left")
            Pill(ask, T("Landen kiezen"), lambda: (self.remember_preference("countries_asked", True), self.edit_countries()),
                 kind="primary", icon="live", h=36, padx=14).pack(side="left", padx=(S(16), S(8)))
            Pill(ask, T("Later"), lambda: (self.remember_preference("countries_asked", True), self.render()),
                 kind="ghost", h=36, padx=14).pack(side="left")
        current = self.session["item"] if self.session else None
        playing = bool(current)
        if not current:
            last = self.preferences.get("last_channel")
            current = next((i for i in self.by_kind.get("live", []) if i["id"] == last), None)
        if not current:
            return
        card = tk.Frame(block, bg=PANEL, padx=S(16), pady=S(14), cursor="hand2")
        card.pack(anchor="w", pady=(S(16), S(6)))
        live = current.get("kind") == "live"
        thumb = tk.Label(card, bg=PANEL, bd=0, image=ui.placeholder_photo(S(56) if live else S(46), S(56) if live else S(66), RAISED, 10))
        thumb.pack(side="left")
        if live:
            self.load_logo(thumb, current, S(56))
        else:
            self.load_thumb(thumb, current, (S(46), S(66)))
        texts = tk.Frame(card, bg=PANEL)
        texts.pack(side="left", padx=(S(16), S(28)))
        label(texts, T("NU AAN HET KIJKEN") if playing else T("KIJK VERDER NAAR"), 8, ACCENT_SOFT, PANEL, True).pack(anchor="w")
        label(texts, elide(str(current.get("title", "")), 15, S(420), True), 15, TEXT, PANEL, True).pack(anchor="w")
        detail = label(texts, T("Live TV") if live else KIND_LABEL.get(current.get("kind"), ""), 10, MUTED, PANEL)
        detail.pack(anchor="w")
        if live and self.has_guide(current):
            def show_now(rows, widget=detail):
                program = current_program(rows)
                if program and widget.winfo_exists():
                    widget.configure(text=T('Nu: {}').format(elide(program['title'], 10, S(380))))
            self.fetch_guide(current, show_now)
        elif current["id"] in self.progress:
            entry = self.progress[current["id"]]
            left = max(1, round((entry.get("duration", 0) - entry.get("time", 0)) / 60))
            detail.configure(text=T('Nog {} min').format(left))

        def go():
            if playing and self.session:
                self.expand_player()
            else:
                self.open_item(current)
        Pill(card, T("Verder kijken") if not playing else T("Openen"), go, kind="primary", icon="play", h=42, padx=18).pack(side="left")
        ui.bind_hover(card, lambda: ui.set_bg(card, RAISED), lambda: ui.set_bg(card, PANEL))
        ui.bind_click(card, go)

    def hero(self, items, detail=False, height=None):
        height = height or S(HERO_H)
        canvas = tk.Canvas(self.content, bg=BG, height=height, highlightthickness=0)
        canvas.pack(fill="x")
        canvas.items = items
        canvas.index = self.feature_index % len(items) if items else 0
        canvas.detail = detail
        canvas.info = {}
        canvas.keep = []
        canvas.ranks = {}
        canvas.hero_h = height
        canvas.button_id = 0
        canvas.elapsed = 0
        canvas.preparing = None
        self.hero_canvas = canvas
        canvas.bind("<Configure>", lambda _: self.draw_hero(canvas))
        for item in items:
            self.load_hero_art(canvas, item)
        if not detail and len(items) > 1 and self.slide_ms():
            self.schedule_rotate(canvas)
        return canvas

    def slide_ms(self):
        try:
            return max(0, int(self.preferences.get("slide_seconds", 7))) * 1000
        except (TypeError, ValueError):
            return 7000

    def load_hero_art(self, canvas, item):
        if item["id"] in self.hero_art:
            return
        self.hero_art[item["id"]] = None
        source = self.source
        wants_info = bool(item.get("sid") and source and item["kind"] in ("movie", "series") and "plot" not in item)
        if not wants_info and not art_url(item, "backdrop", "image") and item.get("kind") not in ("movie", "series"):
            return

        def fetch():
            info = {}
            if wants_info:
                result = safe(data.details, source, item)
                info = result[0] if result else {}
            wide = art_url(item, "backdrop") or first_url(info.get("backdrop_path")) or first_url(info.get("backdrop"))
            image = self.picture(item, backdrop, wide=True, first=wide)
            return info, wide, image, wants_info

        def done(result):
            info, wide, image, asked = result
            if asked:
                item.update(summarize(info))
            if wide:
                item["backdrop"] = wide
            if image is not None:
                self.hero_art[item["id"]] = image
                while len(self.hero_art) > 24:
                    self.hero_art.pop(next(iter(self.hero_art)))
            if canvas.winfo_exists() and canvas.items and canvas.items[canvas.index] is item:
                self.draw_hero(canvas)
        self.art_jobs.append(self.run(fetch, done, lambda _: None, artwork=True))

    def schedule_rotate(self, canvas):
        if self.rotate_job:
            self.root.after_cancel(self.rotate_job)

        def tick():
            self.rotate_job = None
            if not canvas.winfo_exists() or self.hero_canvas is not canvas:
                return
            try:
                x, y = canvas.winfo_pointerxy()
                hovered = canvas.winfo_containing(x, y) is canvas
            except (tk.TclError, KeyError):
                hovered = False
            if not hovered and not self.player_view and not self.sheet_close:
                canvas.elapsed += 100
            if canvas.elapsed >= self.slide_ms() - 2000:
                self.prepare_next_slide(canvas)
            if canvas.elapsed >= self.slide_ms():
                canvas.elapsed = 0
                canvas.index = (canvas.index + 1) % len(canvas.items)
                self.feature_index = canvas.index
                self.draw_hero(canvas, fade=True)
            elif getattr(canvas, "dot", None):
                x0, x1, y = canvas.dot
                canvas.coords("dotfill", x0, y, x0 + (x1 - x0) * canvas.elapsed / max(1, self.slide_ms()), y)
            self.rotate_job = self.root.after(100, tick)
        self.rotate_job = self.root.after(100, tick)

    def hero_picture(self, item, size):
        """Background of a hero slide: ready-made when the next slide was prepared in the background."""
        art = self.hero_art.get(item["id"]) if item else None
        key = (item["id"] if item else None, size, id(art))
        ready = self.hero_ready.get(key)
        if ready is None:
            ready = ui.hero_background(art, item, size)
            self.keep_hero_picture(key, ready)
        return ready

    def keep_hero_picture(self, key, picture):
        self.hero_ready[key] = picture
        while len(self.hero_ready) > 6:
            self.hero_ready.pop(next(iter(self.hero_ready)))

    def prepare_next_slide(self, canvas):
        """Make the next slide's background on a worker thread, so changing slides does not stutter."""
        if not canvas.items or len(canvas.items) < 2:
            return
        item = canvas.items[(canvas.index + 1) % len(canvas.items)]
        size = (max(1, canvas.winfo_width()), canvas.hero_h)
        art = self.hero_art.get(item["id"])
        key = (item["id"], size, id(art))
        if key in self.hero_ready or canvas.preparing == key:
            return
        canvas.preparing = key
        self.run(lambda: ui.hero_background(art, item, size), lambda picture: self.keep_hero_picture(key, picture),
                 lambda _: None, artwork=True)

    def feature(self, canvas, index):
        canvas.index = index
        canvas.elapsed = 0
        self.feature_index = index
        self.draw_hero(canvas, fade=True)

    def canvas_button(self, canvas, x, y, command, anchor="nw", group="content", **options):
        options.setdefault("kind", "glass")
        normal = ui.pill_photo(hover=False, disabled=False, **options)
        hover = ui.pill_photo(hover=True, disabled=False, **options)
        canvas.button_id += 1
        tag = 'button{}'.format(canvas.button_id)
        item = canvas.create_image(x, y, image=normal, anchor=anchor, tags=(group, tag))
        canvas.tag_bind(tag, "<Enter>", lambda _: (canvas.itemconfigure(item, image=hover), canvas.configure(cursor="hand2")))
        canvas.tag_bind(tag, "<Leave>", lambda _: (canvas.itemconfigure(item, image=normal), canvas.configure(cursor="")))
        canvas.tag_bind(tag, "<ButtonRelease-1>", lambda _: command())
        canvas.keep.extend((normal, hover))
        return canvas.bbox(item)

    def hero_favorite(self, canvas, item):
        self.toggle(item)
        self.draw_hero(canvas)

    def draw_hero(self, canvas, fade=False):
        if not canvas.winfo_exists():
            return
        width = max(1, canvas.winfo_width())
        height = canvas.hero_h
        item = canvas.items[canvas.index] if canvas.items else None
        canvas.delete("all")
        canvas.keep = []
        canvas.dot = None
        canvas.configure(cursor="")
        background = self.hero_picture(item, (width, height))
        canvas.token = getattr(canvas, "token", 0) + 1
        token = canvas.token
        old = getattr(canvas, "bg_pil", None)
        start = old if fade and old is not None and old.size == background.size else background
        canvas.bg_pil = background
        # a number that only goes up: the search button redraws itself onto this picture. id() was used before,
        # but Python gives a freed picture's id to the next one, so the button kept the previous slide's colour.
        canvas.look_token = next(LOOK_TOKENS)
        canvas.visible_bg, canvas.look_frame = start, 0
        self.queue_search_look()
        canvas.photo = ImageTk.PhotoImage(start)
        canvas.create_image(0, 0, image=canvas.photo, anchor="nw")
        if start is not background:
            began = monotonic()
            fine_timer("fade", True)

            def frame():
                if not canvas.winfo_exists() or canvas.token != token:
                    fine_timer("fade", False)
                    return
                # by the clock, not by steps: a slow PC shows fewer frames but the fade still takes 0.4 s
                amount = min(1.0, (monotonic() - began) / 0.4)
                amount = amount * amount * (3 - 2 * amount)  # ease in and out
                # paint into the same image instead of swapping images: no flash between frames
                canvas.visible_bg = background if amount >= 1 else Image.blend(old, background, amount)
                canvas.photo.paste(canvas.visible_bg)
                canvas.look_frame += 1
                self.queue_search_look()
                if amount < 1:
                    canvas.after(16, frame)
                else:
                    fine_timer("fade", False)
            canvas.after(16, frame)
        x = S(56)
        if canvas.detail:
            self.canvas_button(canvas, S(32), S(28), self.back, group="fixed", icon="back", h=42, kind="glass")
        rank = canvas.ranks.get(item["id"]) if item else None
        if item:
            eyebrow = KIND_LABEL.get(item["kind"], "").upper()
            group = str(item.get("group") or "")
            if group and group != "Overige":
                eyebrow += "  ·  " + group.upper()
            title = str(item["title"])
            caption = canvas.info.get("meta") or item.get("meta", "")
            description = canvas.info.get("desc") or item.get("plot", "")
            if not canvas.detail and len(description) > 210:
                description = description[:209].rsplit(" ", 1)[0] + "…"
        else:
            eyebrow = T("ZONO  ·  JOUW IPTV")
            title = T("Al je tv op één plek.")
            caption = ""
            description = T("Koppel je IPTV-provider en ontdek live tv, films en series in één rustige, overzichtelijke app.")
        if len(title) > 90:
            title = title[:89] + "…"
        text_width = min(S(700), max(S(320), int(width * 0.55)))
        y = 0
        if rank:
            badge = self.canvas_button(canvas, x, y, lambda: None, text="TOP 10", kind="accent", h=24, px=10,
                                       radius=6, weight="bold", padx=9)
            canvas.create_text(badge[2] + S(10), (badge[1] + badge[3]) / 2, text=rank[1].format(rank[0]),
                               fill=TEXT, anchor="w", font=(FONT, 12, "bold"), tags="content")
            y = badge[3] + S(12)
        else:
            mark = canvas.create_text(x + S(2), y, text=eyebrow[:80], fill=MUTED, anchor="nw", font=(FONT, 9, "bold"), tags="content")
            y = canvas.bbox(mark)[3] + S(8)
        size = 44 if len(title) < 26 else 34 if len(title) < 48 else 28
        mark = canvas.create_text(x, y, text=title, fill=TEXT, anchor="nw", font=(FONT, size, "bold"),
                                  width=text_width, tags="content")
        y = canvas.bbox(mark)[3] + S(8)
        if caption:
            mark = canvas.create_text(x + S(2), y, text=caption, fill=SOFT, anchor="nw", font=(FONT, 11, "bold"), tags="content")
            y = canvas.bbox(mark)[3] + S(8)
        if description:
            mark = canvas.create_text(x + S(2), y + S(4), text=description, fill="#c6c6d0", anchor="nw", font=(FONT, 11),
                                      width=min(S(600), text_width), tags="content")
            y = canvas.bbox(mark)[3] + S(6)
        y += S(20)
        if item:
            if canvas.detail and item["kind"] == "series":
                primary = (T("Afleveringen"), "series", self.scroll_to_episodes)
            elif item["kind"] == "series":
                primary = (T("Bekijken"), "play", lambda: self.show_detail(item))
            else:
                primary = (T("Hervatten") if item["id"] in self.progress else T("Afspelen"), "play", lambda: self.open_item(item))
            box = self.canvas_button(canvas, x, y, primary[2], text=primary[0], icon=primary[1], kind="primary",
                                     h=48, px=13.5, padx=24)
            bx = box[2] + S(28)
            favorite = item["id"] in self.favorites
            actions = []
            if not canvas.detail:
                info = self.show_quick_info if item["kind"] in ("movie", "series") else self.show_detail
                actions.append(("info", T("Meer info"), lambda: info(item)))
            actions.append(("heart_fill" if favorite else "heart", T("Favoriet"), lambda: self.hero_favorite(canvas, item)))
            if canvas.detail and item["kind"] in watchlists.KINDS:
                actions.append(("folder", T("Kijklijst"), lambda: self.choose_watchlist(item)))
            if canvas.detail and item.get("trailer"):
                actions.append(("trailer", "Trailer", lambda: self.open_trailer(item)))
            if canvas.detail and item["kind"] == "movie":
                if self.downloaded_file(item["id"]):
                    actions.append(("check", T("Gedownload"), lambda: self.select("downloads")))
                else:
                    actions.append(("download", T("Download"), lambda: (self.download(item), self.draw_hero(canvas))))
            for icon, text, command in actions:
                self.canvas_button(canvas, bx, y + S(1), command, icon=icon, h=46)
                canvas.create_text(bx + S(23), y + S(56), text=text, fill=SOFT, anchor="n", font=(FONT, 9), tags="content")
                bx += S(46 + 34)
            y += S(48 + (32 if actions else 0))
            watched = self.progress.get(item["id"], {})
            if watched.get("duration"):
                ratio = max(0, min(1, watched["time"] / watched["duration"]))
                y += S(22)
                bar = S(300)
                canvas.create_line(x + S(2), y, x + S(2) + bar, y, width=S(4), fill="#4a4a55", capstyle="round", tags="content")
                canvas.create_line(x + S(2), y, x + S(2) + bar * ratio, y, width=S(4), fill=TEXT, capstyle="round", tags="content")
                canvas.create_text(x + bar + S(18), y, text=minutes_left(watched["duration"] - watched["time"]), fill=SOFT,
                                   anchor="w", font=(FONT, 10), tags="content")
        else:
            self.canvas_button(canvas, x, y, self.configure_source, text=T("Provider koppelen"), icon="wifi",
                               kind="primary", h=48, px=13.5, padx=24)
        box = canvas.bbox("content")
        if box:
            shift = (height - S(70 if not canvas.detail else 58)) - box[3]
            shift = max(shift, S(96 if canvas.detail else 60) - box[1])
            canvas.move("content", 0, shift)
        if not canvas.detail and len(canvas.items) > 1 and self.slide_ms():
            dx = width - S(56)
            y = height - S(52)
            half = S(3)
            for index in reversed(range(len(canvas.items))):
                active = index == canvas.index
                w = S(34 if active else 6)
                tag = 'dot{}'.format(index)
                canvas.create_line(dx - w + half, y, dx - half, y, width=S(6), capstyle="round",
                                   fill="#4d4d58" if active else "#3a3a44", tags=tag)
                if active:
                    canvas.dot = (dx - w + half, dx - half, y)
                    canvas.create_line(dx - w + half, y, dx - w + half, y, width=S(6), capstyle="round",
                                       fill=TEXT, tags=(tag, "dotfill"))
                canvas.tag_bind(tag, "<ButtonRelease-1>", lambda _, i=index: self.feature(canvas, i))
                canvas.tag_bind(tag, "<Enter>", lambda _: canvas.configure(cursor="hand2"))
                canvas.tag_bind(tag, "<Leave>", lambda _: canvas.configure(cursor=""))
                dx -= w + S(8)
            if canvas.dot:
                x0, x1, yy = canvas.dot
                canvas.coords("dotfill", x0, yy, x0 + (x1 - x0) * canvas.elapsed / max(1, self.slide_ms()), yy)

    def welcome_rows(self):
        block = tk.Frame(self.content, bg=BG)
        block.pack(fill="x", padx=S(44), pady=(S(14), S(30)))
        label(block, T("Zo begin je"), 16, TEXT, BG, True).pack(anchor="w", pady=(0, S(14)))
        tiles = tk.Frame(block, bg=BG)
        tiles.pack(fill="x")
        for column, (icon, title, caption, command) in enumerate((
                ("wifi", T("Provider koppelen"), T("Voeg je Xtream Codes-gegevens of een M3U-afspeellijst toe."), self.configure_source),
                ("live", T("Live TV"), T("Zap door je zenders, met programmagids erbij."), lambda: self.select("live")),
                ("film", T("Films en series"), T("Blader door je hele catalogus, per categorie."), lambda: self.select("movie")))):
            tiles.columnconfigure(column, weight=1, uniform="tile")
            box = tk.Frame(tiles, bg=PANEL, padx=S(22), pady=S(20))
            box.grid(row=0, column=column, sticky="nsew", padx=(0, S(14)))
            Pill(box, "", None, kind="accent", icon=icon, h=44).pack(anchor="w")
            label(box, title, 13, TEXT, PANEL, True).pack(anchor="w", pady=(S(14), 2))
            label(box, caption, 10, MUTED, PANEL, wraplength=S(230), justify="left").pack(anchor="w")
            ui.bind_hover(box, lambda b=box: ui.set_bg(b, RAISED), lambda b=box: ui.set_bg(b, PANEL))
            ui.bind_click(box, command)

    # ------------------------------------------------------------ detail

    def show_quick_info(self, item):
        """Show available metadata without leaving the current page or loading other cards."""
        panel = self.sheet(510, 420)
        block = tk.Frame(panel, bg=SIDE, padx=S(24), pady=S(22))
        block.pack(fill="both", expand=True)
        label(block, T("Meer info"), 10, MUTED, SIDE).pack(anchor="w", pady=(0, S(7)))
        label(block, item["title"], 19, TEXT, SIDE, True, wraplength=S(390), justify="left").pack(anchor="w")
        facts = label(block, "", 10, MUTED, SIDE, wraplength=S(445), justify="left")
        facts.pack(anchor="w", pady=(S(7), S(10)))
        plot = label(block, "", 11, TEXT, SIDE, wraplength=S(445), justify="left")
        plot.pack(anchor="w")
        cast = label(block, "", 10, MUTED, SIDE, wraplength=S(445), justify="left")
        cast.pack(anchor="w", pady=(S(10), 0))

        def full_details():
            panel.close()
            self.show_detail(item)
        actions = tk.Frame(block, bg=SIDE)
        actions.pack(anchor="w", pady=(S(16), 0))
        Pill(actions, T("Alle details"), full_details, kind="ghost", h=38).pack(side="left")
        if item.get("kind") in watchlists.KINDS:
            Pill(actions, T("Kijklijst"), lambda: self.choose_watchlist(item), icon="folder", kind="ghost", h=38).pack(
                side="left", padx=S(8))

        extra = self.tmdb_cache.get(item["id"], {})
        item_plot = item.get("plot") or item.get("description") or extra.get("overview")
        source = self.source

        def draw(info, loading=False):
            if not panel.winfo_exists():
                return
            fields = {
                "year": tmdb.year_of(item.get("raw_title") or item["title"], item.get("year", "")),
                "genre": item.get("genre") or ", ".join(extra.get("genres") or []),
                "duration": item.get("duration"),
                "rating": score(item),
                "plot": item_plot,
            }
            fields.update((key, value) for key, value in info.items() if value)
            synopsis = summarize(fields)
            metadata = synopsis["meta"] or item.get("meta")
            facts.configure(text="  ·  ".join(filter(None, (KIND_LABEL.get(item["kind"]), metadata))))
            plot.configure(text=synopsis["plot"] or (T("Details laden…") if loading else T("Geen beschrijving beschikbaar.")))
            names = str(info.get("cast") or "").strip()
            cast.configure(text=f"{T('Cast')}: {names[:175]}" if names else "")

        fetch = bool(item.get("sid") and source)
        draw({}, loading=fetch)
        if fetch:
            future = self.run(lambda: data.details(source, item), lambda result: draw(result[0]),
                              lambda _: draw({}), executor=self.info_workers)
            panel.bind("<Destroy>", lambda event: future.cancel() if event.widget is panel else None, add="+")

    def show_detail(self, item):
        # A related title can lead to another detail page: keep the original catalogue, not the detail.
        query = self.query.get()
        if self.detail_item is None and (query.strip() or self.tab in ("movie", "series")):
            profile = self.profile or {}
            self.detail_origin = (profile.get("id"), data.active_source(profile), self.tab, self.category,
                                  query, self.limit, self.canvas.canvasy(0))
        self.detail_item = item
        if self.query.get():
            self.query.set("")
        self.reset_view()

    def back(self):
        origin, self.detail_origin = self.detail_origin, None
        self.detail_item = None
        profile = self.profile or {}
        if not origin or origin[:3] != (profile.get("id"), data.active_source(profile), self.tab):
            self.reset_view()
            return
        _, _, _, self.category, query, self.limit, top = origin
        if self.query.get() != query:
            self.query.set(query)
        self.cancel_search_reset()  # restoring the query is not a new search
        self.render()
        page = self.content
        self.catalogue_return_scroll = (None,)  # no auto-pagination during the initial restore

        def restore():
            if self.content is not page:
                return
            if self.deferred:
                self.defer(restore)  # all previously loaded rows need to exist before setting the offset
                return
            self.root.update_idletasks()
            if self.content is not page:
                return
            self.content_resized()
            box = self.canvas.bbox(self.viewport)
            if box and box[3] > box[1]:
                self.canvas.yview_moveto((top - box[1]) / (box[3] - box[1]))
            self.catalogue_return_scroll = (self.canvas.canvasy(0),)

        self.defer(restore)

    def scroll_to_episodes(self):
        if self.episode_anchor and self.episode_anchor.winfo_exists():
            self.root.update_idletasks()
            top = self.episode_anchor.winfo_rooty() - self.content.winfo_rooty()
            self.canvas.yview_moveto(max(0, top - S(20)) / max(1, self.content.winfo_height()))

    def detail(self, item):
        canvas = self.hero([item], detail=True)
        block = tk.Frame(self.content, bg=BG)
        block.pack(fill="x", padx=S(56), pady=(S(4), 0))
        status = label(block, "", 10, MUTED, wraplength=S(760), justify="left")
        status.pack(anchor="w")
        facts = tk.Frame(block, bg=BG)
        facts.pack(fill="x")
        episodes = tk.Frame(block, bg=BG)
        episodes.pack(fill="x")
        cast_holder = tk.Frame(self.content, bg=BG)
        cast_holder.pack(fill="x")
        similar_holder = tk.Frame(self.content, bg=BG)
        similar_holder.pack(fill="x")
        details_holder = tk.Frame(self.content, bg=BG)
        details_holder.pack(fill="x", padx=S(56), pady=(0, S(30)))
        state = {"info": {}, "extra": self.tmdb_cache.get(item["id"], {}),
                 "genres": list(self.genre_cache.get(item["id"], []))}

        def draw_similar():
            if not similar_holder.winfo_exists():
                return
            for child in similar_holder.winfo_children():
                child.destroy()
            entries = self.similar_items(item, state["genres"], state["extra"].get("similar", []))
            title = T("Meer zoals dit")
            if not entries:
                group = item.get("group")
                entries = [i for i in self.by_kind.get(item["kind"], [])
                           if i["id"] != item["id"] and i.get("group") == group][:20]
                title = T('Meer uit {}').format(group) if group and group != "Overige" else title
            if entries:
                self.section(title, entries, padx=56, parent=similar_holder)

        def draw_cast():
            if not cast_holder.winfo_exists():
                return
            for child in cast_holder.winfo_children():
                child.destroy()
            people = state["extra"].get("cast") or [
                {"name": name.strip(), "role": "", "photo": ""}
                for name in str(state["info"].get("cast") or "").split(",") if name.strip()][:12]
            if not people:
                return
            box = tk.Frame(cast_holder, bg=BG)
            box.pack(fill="x", padx=S(56), pady=(S(14), S(18)))
            label(box, T("Cast"), 16, TEXT, BG, True).pack(anchor="w", pady=(0, S(12)))
            rail = tk.Canvas(box, bg=BG, highlightthickness=0, height=S(150), xscrollincrement=1)
            rail.hscroll = True
            rail.pack(fill="x")
            strip = tk.Frame(rail, bg=BG)
            rail.create_window(0, 0, window=strip, anchor="nw")
            strip.bind("<Configure>", lambda _: rail.configure(
                scrollregion=(0, 0, strip.winfo_reqwidth(), strip.winfo_reqheight()), height=strip.winfo_reqheight()))
            size = S(92)
            for person in people:
                cell = tk.Frame(strip, bg=BG)
                cell.pack(side="left", anchor="n", padx=(0, S(14)))
                face = tk.Label(cell, bg=BG, bd=0, image=self.person_photo(person["name"], size))
                face.pack()
                label(cell, elide(person["name"], 10, S(110), True), 10, TEXT, BG, True).pack(pady=(S(8), 0))
                if person.get("role"):
                    label(cell, elide(person["role"], 9, S(110)), 9, MUTED, BG).pack()
                if person.get("photo"):
                    self.load_person(face, person, size)

        def draw_facts():
            if not facts.winfo_exists():
                return
            for child in facts.winfo_children():
                child.destroy()
            genres = state["genres"]
            if genres:
                row = tk.Frame(facts, bg=BG)
                row.pack(anchor="w", pady=(S(6), S(4)))
                for genre in genres[:6]:
                    Pill(row, genre, None, kind="chip", h=30, px=10.5).pack(side="left", padx=(0, S(8)))
            info = state["info"]
            for child in details_holder.winfo_children():
                child.destroy()
            rating = info.get("rating")
            rows = [(T("Regie"), info.get("director")), (T("Cast"), info.get("cast")), (T("Genres"), ", ".join(genres)),
                    (T("Uitgebracht"), info.get("releasedate") or info.get("releaseDate")), (T("Duur"), info.get("duration")),
                    (T("Land"), info.get("country")),
                    (T("Beoordeling"), f"★ {rating}" if rating not in (None, "", "0", 0, "0.0") else "")]
            rows = [(name, str(value).strip()) for name, value in rows if value and str(value).strip()]
            if rows:
                label(details_holder, T("Details"), 16, TEXT, BG, True).pack(anchor="w", pady=(S(12), S(10)))
                table = tk.Frame(details_holder, bg=BG)
                table.pack(anchor="w")
                for index, (name, value) in enumerate(rows):
                    label(table, name, 10, MUTED, BG, anchor="w").grid(row=index, column=0, sticky="nw", pady=S(3))
                    label(table, value[:300], 10, SOFT, BG, anchor="w", wraplength=S(760), justify="left").grid(
                        row=index, column=1, sticky="w", padx=(S(24), 0), pady=S(3))

        def apply_extra(extra):
            if not extra or not similar_holder.winfo_exists():
                return
            self.tmdb_cache[item["id"]] = extra
            state["extra"] = extra
            if extra.get("genres") and not state["genres"]:
                state["genres"] = extra["genres"]
                self.remember_genres(item, extra["genres"])
            if extra.get("trailer") and not item.get("trailer"):
                item["trailer"] = extra["trailer"]
                self.draw_hero(canvas)
            if extra.get("backdrop") and not item.get("backdrop"):
                item["backdrop"] = extra["backdrop"]
                self.hero_art.pop(item["id"], None)
                self.load_hero_art(canvas, item)
            draw_cast()
            draw_similar()
            draw_facts()

        draw_similar()
        if not item.get("sid") or not self.source:
            return
        status.configure(text=T("Details laden…"))
        source = self.source

        def done(result):
            if not block.winfo_exists():
                return
            info, entries = result
            status.configure(text="")
            status.pack_forget()
            summary = summarize(info)
            item.update(summary)
            state["info"] = info
            if summary["genres"]:
                state["genres"] = summary["genres"]
                self.remember_genres(item, summary["genres"])
            canvas.info = {"meta": summary["meta"], "desc": summary["plot"]}
            wide = first_url(info.get("backdrop_path")) or first_url(info.get("backdrop"))
            if wide and wide != item.get("backdrop"):
                item["backdrop"] = wide
                self.hero_art.pop(item["id"], None)
                self.load_hero_art(canvas, item)
            self.draw_hero(canvas)
            draw_facts()
            draw_cast()
            draw_similar()
            if item["kind"] == "series":
                self.episodes_block(episodes, entries, item)
            key = str(self.preferences.get("tmdb_key") or "").strip()
            if key and item["id"] not in self.tmdb_cache:
                original = item.get("raw_title") or item["title"]
                year = tmdb.year_of(original, summary["year"])
                self.run(lambda: tmdb.extras(key, original, item["kind"], year, info.get("tmdb_id") or info.get("tmdb")),
                         apply_extra, lambda _: None, executor=self.info_workers)
            elif item["id"] in self.tmdb_cache:
                apply_extra(self.tmdb_cache[item["id"]])
            self.enrich_genres(item["kind"], lambda: draw_similar() if state["genres"] else None)
        self.run(lambda: data.details(source, item), done,
                 lambda error: status.configure(text=error_text(error)) if status.winfo_exists() else None)

    def person_photo(self, name, size):
        key = ("person", name, size)
        if key not in self.logo_cache:
            self.remember_photo(self.logo_cache, key, ImageTk.PhotoImage(ui.person_avatar(name, size)), 600)
        return self.logo_cache[key]

    def load_person(self, widget, person, size):
        key = ("person-photo", person["photo"], size)
        if key in self.logo_cache:
            widget.configure(image=self.logo_cache[key])
            return

        def done(image):
            if image is None:
                return
            photo = ImageTk.PhotoImage(image)
            self.remember_photo(self.logo_cache, key, photo, 600)
            if widget.winfo_exists():
                widget.configure(image=photo)
        name = person["name"]
        self.art_jobs.append(self.run(
            lambda: (lambda picture: ui.person_avatar(name, size, picture) if picture is not None else None)(
                safe(download_image, person["photo"])), done, lambda _: None, artwork=True))

    def remember_genres(self, item, genres):
        if not genres or self.genre_cache.get(item["id"]) == genres:
            return
        self.genre_cache[item["id"]] = list(genres)
        if not self.genre_save_job:
            self.genre_save_job = self.root.after(3000, self.save_genres)

    # ------------------------------------------------------------ automatic updates

    def check_update(self, quiet=False):
        """Ask GitHub for a newer Zono, download it in the background and offer a restart."""
        if STORE:
            if not quiet:  # the Store edition is updated by the Store
                webbrowser.open(STORE_PAGE)
            return
        if updater.running_folder() is None and not os.environ.get("ZONO_TEST_UPDATER"):
            return  # running from source (developers): nothing to update
        if quiet and not self.preferences.get("auto_update", True):
            return
        if self.update_state in ("checking", "downloading", "ready"):
            if self.update_state == "ready" and not quiet:
                self.update_sheet()  # asked for it: show what the update brings, with "Nu herstarten"
            return
        self.update_state = "checking"
        self.update_progress = 0
        self.refresh_update_status()
        reported = [-1]

        def progress(received, total):
            percent = int(received * 100 / total) if total else 0
            if percent >= reported[0] + 5:  # at most 20 updates of the button, from the download thread
                reported[0] = percent
                self.call_soon(lambda: self.show_update_progress(percent))

        def work():
            info = updater.latest()
            if not info or not updater.newer(info["version"], VERSION):
                data.log_note(f"Update: Zono {VERSION} is de nieuwste" + (f" (GitHub: {info['version']})" if info else ""))
                return info, False
            if updater.installed_version() != info["version"]:
                data.log_note(f"Update: Zono {info['version']} gevonden, wordt gedownload (nu {VERSION})")
                self.call_soon(lambda: self.show_update_progress(0))
                updater.download(info, progress)
            return info, True

        def done(result):
            info, ready = result
            self.update_info = info
            self.update_state = "ready" if ready else "current"
            self.update_failures = 0
            if ready:
                health.note("update", "ok")
            self.refresh_update_status()
            if ready:
                self.show_update_ready()
            elif not quiet:
                self.toast(T("Je hebt de nieuwste versie ({})").format(VERSION))

        def failed(error):
            self.update_state = "failed"
            self.refresh_update_status(error)
            blocked = isinstance(error, updater.Blocked)
            health.note("update", "blocked" if blocked else f"failed {type(error).__name__}")
            data.log_note(f"Update lukte niet: {type(error).__name__}: {error}")
            self.update_failures = getattr(self, "update_failures", 0) + 1
            if blocked:
                # said every time: nothing changes until the user does something (or Zono is signed)
                self.toast(T("De update werd tegengehouden door je virusscanner (vals alarm). "
                             "Download Zono opnieuw via zono.be."), "close")
            elif not quiet:
                self.toast(T("Zoeken naar updates lukte niet: {}").format(error_text(error)), "close")
        self.run(work, done, failed, executor=self.update_workers, source_scoped=False)

    def show_update_progress(self, percent):
        self.update_state = "downloading"
        self.update_progress = percent
        self.refresh_update_status()

    def update_every(self):
        """Look for a new Zono every 4 hours as well: some people leave Zono open for days."""
        self.root.after(4 * 3600 * 1000, self.update_every)
        if self.update_state in ("idle", "current", "failed"):
            self.check_update(quiet=True)

    def offer_waiting_update(self):
        """An update arrived while you were watching: show it once you stop (never in the middle of a film)."""
        if not self.update_waiting or self.update_state != "ready":
            self.update_waiting = False
            return
        if self.session or self.sheet_close or self.player_view is not None:
            self.root.after(20000, self.offer_waiting_update)
            return
        self.update_waiting = False
        self.update_sheet()

    # ---------------------------------------------------------------- linking with Zono on a TV (src/sync.py)
    def sync_secret(self):
        if (not self.preferences.get("sync", True)
                or data.active_source(getattr(self, "profile", None) or {}) != data.PRIMARY_SOURCE):
            return ""
        code = self.preferences.get("sync_code", "")
        return sync.link_secret(code) if code else sync.secret_for(self.source)

    def save_sync_state(self):
        try:
            data.write_json(data.STATE.with_name("sync.json"), self.sync_state)
        except OSError:
            pass

    @staticmethod
    def sync_key(item):
        """The same title in every Zono app: "m123" (film), "e456" (episode), "l7" (channel), "s9" (series)."""
        found = re.search(r"\|(live|movie|series|episode)\|([^|]+)$", str(item.get("id", "")))
        if found:
            return sync.item_key(found.group(1), found.group(2))
        return sync.item_key("", "", item.get("url", "")) if item.get("url") else ""

    def sync_profile(self):
        profile = self.profile or {}
        return "main" if profile.get("id", "main") == "main" else sync.profile_name(profile.get("name"))

    def sync_note_favorite(self, item, on):
        key = self.sync_key(item)
        if key:
            log = self.sync_state.setdefault("fav", {})
            log[key] = {"t": int(time() * 1000), "on": on, "kind": item.get("kind", ""), "title": item.get("title", ""),
                        "sid": str(item.get("sid", ""))}
            self.save_sync_state()
            self.sync_soon()

    def sync_local(self):
        part = {"progress": {}, "fav": {}, "last": None}
        recent = time() - 60 * 86400
        for item_id, moment in self.watched.items():  # finished here: off the other devices' lists too
            if isinstance(moment, (int, float)) and moment > recent:
                key = self.sync_key({"id": item_id})
                if key:
                    part["progress"][key] = {"t": int(moment * 1000), "done": 1}
        for entry in self.progress.values():
            item = entry.get("item") or {}
            key = self.sync_key(item)
            if not key or item.get("kind") == "catchup":
                continue
            stamp = int(entry.get("updated") or 0)
            if key in part["progress"] and part["progress"][key]["t"] >= stamp:
                continue
            episode = "|episode|" in str(item.get("id", ""))
            season = re.search(r"\d+", str(item.get("group", "")))
            extension = re.search(r"\.([A-Za-z0-9]{2,4})(?:[?#]|$)", str(item.get("url", "")))
            part["progress"][key] = {
                "t": stamp, "pos": round(entry.get("time", 0)), "dur": round(entry.get("duration", 0)),
                "from": entry.get("from", "pc"), "kind": "episode" if episode else item.get("kind", ""),
                "title": item.get("title", ""), "image": item.get("image", ""), "sid": key[1:] if key[0] in "lmse" else "",
                "ext": extension.group(1).lower() if extension else "", "season": season.group(0) if season else "",
                "number": 0, "series": str(item.get("series_id", "") or ""), "seriesTitle": item.get("series", "") or ""}
        log = self.sync_state.get("fav", {})
        for item in self.favorites.values():
            key = self.sync_key(item)
            if key and key not in log:
                part["fav"][key] = {"t": 0, "on": True, "kind": item.get("kind", ""), "title": item.get("title", ""),
                                    "sid": str(item.get("sid", ""))}
        part["fav"].update(log)
        last = self.preferences.get("last_channel")
        if last:
            part["last"] = {"key": self.sync_key({"id": last}), "t": int(self.sync_state.get("last_t", 0)), "title": ""}
        return {"v": sync.VERSION, "profiles": {self.sync_profile(): part}}

    def sync_apply(self, package):
        """Takes over what the other devices did. True when something changed here."""
        part = (package.get("profiles") or {}).get(self.sync_profile())
        if not isinstance(part, dict):
            return False
        library = {}
        for item in self.library or []:
            key = self.sync_key(item)
            if key:
                library[key] = item
        mine = {self.sync_key(entry.get("item") or {}): item_id for item_id, entry in self.progress.items()}
        changed = False
        for key, entry in (part.get("progress") or {}).items():
            if not isinstance(entry, dict):
                continue
            here = mine.get(key)
            if here and int(self.progress[here].get("updated") or 0) >= int(entry.get("t") or 0):
                continue
            if entry.get("done"):
                if here:
                    self.progress.pop(here, None)
                    self.watched[here] = int(entry.get("t", 0) / 1000)
                    changed = True
                continue
            item = library.get(key)
            if item is None and entry.get("kind") == "episode" and entry.get("sid") and self.source:
                base = data.server_base(self.source)
                season = entry.get("season")
                title = entry.get("title", "")
                item = {"id": f"{base}|episode|{entry['sid']}", "kind": "movie", "image": entry.get("image", ""),
                        "title": f"{entry['seriesTitle']} · {title}" if entry.get("seriesTitle") else title,
                        "group": f"Seizoen {season}" if season else "", "series": entry.get("seriesTitle", ""),
                        "url": data.stream_url(self.source, "series", entry["sid"], entry.get("ext") or "mp4")}
            if item is None:
                continue  # a title this pc's library does not have
            if here and here != item["id"]:
                self.progress.pop(here, None)
            self.progress[item["id"]] = {"item": item, "time": float(entry.get("pos", 0)), "duration": float(entry.get("dur", 0)),
                                         "updated": int(entry.get("t") or 0), "from": entry.get("from", "")}
            changed = True
        log = self.sync_state.setdefault("fav", {})
        for key, entry in (part.get("fav") or {}).items():
            if not isinstance(entry, dict) or int((log.get(key) or {}).get("t", -1)) >= int(entry.get("t") or 0):
                continue
            log[key] = entry
            item = library.get(key)
            if item is None:
                continue
            if entry.get("on") and item["id"] not in self.favorites:
                self.favorites[item["id"]] = item
                changed = True
            elif not entry.get("on") and item["id"] in self.favorites:
                del self.favorites[item["id"]]
                changed = True
        last = part.get("last")
        if isinstance(last, dict) and int(last.get("t") or 0) > int(self.sync_state.get("last_t", 0)):
            channel = library.get(last.get("key"))
            if channel:
                self.sync_state["last_t"] = int(last["t"])
                self.remember_preference("last_channel", channel["id"])
                changed = True
        self.save_sync_state()
        if changed:
            try:
                self.save_activity()
            except OSError:
                pass
            self.save_watched()
        return changed

    def sync_now(self):
        secret = self.sync_secret()
        if not secret or not self.library:
            return
        if self.sync_busy:
            self.sync_again = True
            return
        self.sync_busy = True
        local, profile = self.sync_local(), (self.profile or {}).get("id")

        def done(package):
            self.sync_busy = False
            if (self.profile or {}).get("id") == profile and self.sync_apply(package) and self.tab == "home" \
                    and not self.session:
                self.render()
            if self.sync_again:
                self.sync_again = False
                self.sync_soon()

        def failed(error):
            self.sync_busy = False
            trace(f"koppelen lukte niet: {type(error).__name__}: {error}")
        self.run(lambda: sync.exchange(secret, local), done, failed, executor=self.background_workers)

    def sync_soon(self, wait=6000):
        if self.sync_job:
            self.root.after_cancel(self.sync_job)
        self.sync_job = self.root.after(wait, self.sync_tick)

    def sync_tick(self):
        self.sync_job = None
        self.sync_now()

    def sync_every(self):
        self.root.after(300000, self.sync_every)  # first: an error below must not stop syncing for good
        if not self.session:
            self.sync_now()

    def send_ping(self):
        """Anonymous daily statistics (off in Instellingen › Opslag en hulp). Never bothers the user."""
        if updater.running_folder() is None and not STORE and not os.environ.get("ZONO_TEST_UPDATER"):
            return  # a developer running the source
        report = health.report(len(getattr(self, "raw_library", []) or []))
        self.run(lambda: telemetry.ping(VERSION, i18n.CODE, health=report),
                 lambda sent: sent and health.sent(),
                 lambda error: trace(f"statistiek niet verstuurd: {type(error).__name__}"),
                 executor=self.background_workers, source_scoped=False)

    def report_problem(self, prefill=""):
        """Send a message and (if the user agrees) the log to support@zono.be, from inside the app."""
        card = self.sheet(560, 0)
        body = tk.Frame(card, bg=SIDE, padx=S(32), pady=S(28))
        body.pack(fill="both", expand=True)
        label(body, T("Probleem melden"), 20, TEXT, SIDE, True).pack(anchor="w")
        label(body, T("Vertel kort wat er misging. We lezen elke melding."), 10, MUTED, SIDE).pack(anchor="w", pady=(S(2), S(14)))
        box = tk.Frame(body, bg=PANEL, highlightthickness=1, highlightbackground=LINE)
        box.pack(fill="x")
        message = tk.Text(box, height=6, wrap="word", bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat",
                          font=(FONT, 11), padx=S(12), pady=S(10), highlightthickness=0)
        message.pack(fill="x")
        if prefill:
            message.insert("1.0", prefill)
        message.focus_set()
        contact = tk.StringVar()
        self.field(body, T("Je e-mailadres (optioneel, als je een antwoord wilt)"), contact)
        include = {"value": True}
        row = tk.Frame(body, bg=SIDE)
        row.pack(anchor="w", fill="x", pady=(S(14), 0))
        Switch(row, True, lambda on: include.update(value=on)).pack(side="left", anchor="n")
        texts = tk.Frame(row, bg=SIDE)
        texts.pack(side="left", padx=S(12))
        label(texts, T("Logboek meesturen"), 10, TEXT, SIDE, True).pack(anchor="w")
        label(texts, T("Foutmeldingen van Zono, zonder je wachtwoord of providerlogin. Met de versie, taal en "
                       "Windows-versie."), 9, MUTED, SIDE, wraplength=S(440), justify="left").pack(anchor="w")
        status = label(body, "", 10, ACCENT_SOFT, SIDE, wraplength=S(480), justify="left")
        status.pack(anchor="w", pady=(S(12), 0))
        buttons = tk.Frame(body, bg=SIDE)
        buttons.pack(anchor="w", pady=(S(12), 0))

        def send():
            text = message.get("1.0", "end").strip()
            email = contact.get().strip()
            if not text and not include["value"]:
                status.configure(text=T("Schrijf een bericht of stuur het logboek mee."))
                return
            if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
                status.configure(text=T("Dit e-mailadres klopt niet."))
                return
            try:
                log = data.LOG.read_text(encoding="utf-8", errors="replace") if include["value"] and data.LOG.exists() else ""
            except OSError:
                log = ""
            start_log = data.ROOT / "start.log"
            if include["value"] and start_log.exists():
                try:
                    log += "\n--- Laatste start ---\n" + start_log.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    pass
            send_button.set_enabled(False)
            status.configure(text=T("Versturen…"))

            def sent(number):
                if card.winfo_exists():
                    card.close()
                self.toast(T("Bedankt! Je melding is verstuurd (#{})").format(number), "check")

            def failed(error):
                if status.winfo_exists():
                    send_button.set_enabled(True)
                    status.configure(text=T("Versturen lukte niet: {}. Mail ons gerust op support@zono.be.").format(
                        error_text(error)))
            self.run(lambda: telemetry.report(VERSION, i18n.CODE, text, email, log), sent, failed)
        send_button = Pill(buttons, T("Versturen"), send, kind="primary", icon="send", h=42, padx=20)
        send_button.pack(side="left")
        Pill(buttons, T("Annuleren"), lambda: card.close(), kind="ghost", h=42, padx=18).pack(side="left", padx=S(10))

    def show_update_ready(self):
        slot = getattr(self, "update_slot", None)
        if slot is None or not slot.winfo_exists():
            return
        for child in slot.winfo_children():
            child.destroy()
        Pill(slot, T("Update {} · Herstarten").format(self.update_info["version"]), self.update_sheet,
             kind="primary", icon="refresh", h=38, px=11.5, width=SIDEBAR_W - 32).pack(anchor="w", padx=S(16),
                                                                                     pady=(S(6), 0))
        if self.session or self.sheet_close or self.player_view is not None:
            # never in the middle of watching or of another panel: a short note now, the panel when you stop
            self.toast(T("Zono {} staat klaar · klik op Herstarten wanneer het jou past").format(
                self.update_info["version"]), "refresh")
            if not self.update_waiting:
                self.update_waiting = True
                self.root.after(20000, self.offer_waiting_update)
        else:
            self.update_sheet()

    def notes_panel(self, title, subtitle, notes, buttons):
        """In-app panel with what is new: title, a short line, the bullets of the release and buttons."""
        card = self.sheet(560, 0)
        body = tk.Frame(card, bg=SIDE, padx=S(34), pady=S(30))
        body.pack(fill="both", expand=True)
        badge = tk.Frame(body, bg=SIDE)
        badge.pack(anchor="w")
        Pill(badge, "", None, kind="primary", icon="refresh", h=44).pack(side="left")
        label(body, title, 20, TEXT, SIDE, True, wraplength=S(470), justify="left").pack(anchor="w", pady=(S(16), S(4)))
        label(body, subtitle, 10, MUTED, SIDE, wraplength=S(480), justify="left").pack(anchor="w")
        if notes:
            box = tk.Frame(body, bg=PANEL, padx=S(20), pady=S(16))
            box.pack(fill="x", pady=(S(18), 0))
            label(box, T("WAT IS ER NIEUW"), 8, ACCENT_SOFT, PANEL, True).pack(anchor="w", pady=(0, S(8)))
            for note in notes:
                line = tk.Frame(box, bg=PANEL)
                line.pack(fill="x", pady=S(3))
                label(line, "✓", 10, ACCENT_SOFT, PANEL, True).pack(side="left", anchor="n")
                label(line, note, 10, SOFT, PANEL, wraplength=S(430), justify="left").pack(side="left", padx=(S(10), 0))
        row = tk.Frame(body, bg=SIDE)
        row.pack(anchor="w", pady=(S(22), 0))
        for text, command, kind, *icon in buttons:
            Pill(row, text, command, kind=kind, icon=icon[0] if icon else None,
                 h=42, padx=20).pack(side="left", padx=(0, S(10)))
        return card

    def update_sheet(self):
        """Update ready: what it brings, restart now or later."""
        info = self.update_info or {}
        notes = updater.release_notes(info.get("notes", ""), i18n.CODE)
        card = None

        def later():
            if card is not None:
                card.close()
        card = self.notes_panel(T("Zono {} staat klaar").format(info.get("version", "")),
                                T("De nieuwe versie is al gedownload. Herstarten duurt een paar seconden; "
                                  "je instellingen, favorieten en voortgang blijven bewaard."), notes,
                                [(T("Nu herstarten"), self.restart_for_update, "primary", "refresh"),
                                 (T("Later"), later, "ghost")])

    def restart_for_update(self):
        if self.recorders or self.download_jobs:
            self.toast(T("Even geduld: er loopt nog een opname of download"), "close")
            return
        global RESTART_EXE
        RESTART_EXE = True
        self.toast(T("Zono wordt bijgewerkt…"), "refresh")
        self.root.after(500, self.close)

    def after_update(self):
        """First start of a new version: shortcuts to the installed Zono and old versions cleaned up."""
        folder = updater.running_folder()
        previous = updater.read_state().get("settled", "")
        if folder is None or previous == VERSION:
            return
        # also when Zono was simply opened again after an update in the background (most people never press
        # "Herstarten"): then the update came without a word, and people thought it never came
        updated = os.environ.get("ZONO_UPDATED") == "1" or bool(previous and updater.newer(VERSION, previous))

        def work():
            first = not updater.INSTALLED.is_file()
            if LAUNCHER is not None and not updater.newer(updater.installed_version(), VERSION) \
                    and updater.installed_version() != VERSION:
                updater.adopt(LAUNCHER, VERSION)  # first start: Zono installs itself (Start menu "Zono")
            updater.make_shortcuts(desktop=first and updater.INSTALLED.is_file())
            return updater.cleanup(folder)

        def done(_):
            state = updater.read_state()
            updater.write_state(settled=VERSION)
            if not updated:
                return
            notes = updater.release_notes(state.get("notes", ""), i18n.CODE) \
                if state.get("notes_version") == VERSION else []
            if self.sheet_close or self.session:
                self.toast(T("Bijgewerkt naar Zono {}").format(VERSION))
                return
            card = None

            def close():
                if card is not None:
                    card.close()
            card = self.notes_panel(T("Bijgewerkt naar Zono {}").format(VERSION),
                                    T("Dit is er nieuw of opgelost in deze versie."), notes,
                                    [(T("Verder kijken"), close, "primary", "check")])
        self.run(work, done, lambda _: None, source_scoped=False)

    def refresh_update_status(self, error=None):
        button = getattr(self, "nav", {}).get("updates")
        if button is not None and button.winfo_exists():
            checking = self.update_state in ("checking", "downloading")
            if self.update_state == "downloading":
                text = T("Downloaden… {}%").format(self.update_progress)
            elif self.update_state == "checking":
                text = T("Zoeken…")
            else:
                text = T("Updates zoeken")
            button.update_pill(text=text)
            button.set_enabled(not checking)
        holder = getattr(self, "update_status", None)
        if holder is None or not holder.winfo_exists():
            return
        state = self.update_state
        text = {"checking": T("Zoeken naar updates…"),
                "downloading": T("Update downloaden… {}%").format(getattr(self, "update_progress", 0)),
                "ready": T("Update {} staat klaar").format(self.update_info["version"]) if self.update_info else "",
                "current": T("Je hebt de nieuwste versie ({})").format(VERSION),
                "failed": T("Zoeken naar updates lukte niet: {}").format(error_text(error)) if error else ""}.get(state, "")
        holder.configure(text=text or T("Versie {}").format(VERSION))

    # ------------------------------------------------------------ pictures when the provider's own links fail

    def spare_pictures(self, item, wide=False):
        """Other picture links for a title whose own poster does not load: what worked before, the provider's
        detail info (often TMDB pictures) and, with a TMDB key, TMDB itself. Runs in a worker thread; the answer is
        kept in art.json so the provider is asked only once per title."""
        if item.get("kind") not in ("movie", "series"):
            return []
        key = str(item.get("id"))
        def stale(entry):  # links are checked again after a month, "nothing found" after three days
            return not isinstance(entry, dict) or \
                time() - entry.get("checked", 0) > (30 if entry.get("links") else 3) * 86400
        entry = self.art_fix.get(key)
        if stale(entry):
            with self.art_lock:  # at most a few questions to the provider at the same time
                entry = self.art_fix.get(key)
                if stale(entry):
                    entry = {"checked": int(time()), "links": self.find_pictures(item)}
                    self.art_fix[key] = entry
                    self.save_art_fix()
        links = [link for link in entry.get("links", []) if isinstance(link, list) and len(link) == 2]
        wanted = [url for kind, url in links if kind == ("wide" if wide else "tall")]
        others = [url for kind, url in links if kind != ("wide" if wide else "tall")]
        return [url for url in wanted + others if url != item.get("image")]

    def find_pictures(self, item):
        links = []

        def add(kind, value):
            for url in (value if isinstance(value, (list, tuple)) else [value]):
                if is_url(url) and [kind, url] not in links:
                    links.append([kind, url])
        source = self.source
        if source and item.get("sid"):
            result = safe(data.details, source, item)
            info = result[0] if result else {}
            for name in ("movie_image", "cover_big", "cover"):
                add("tall", info.get(name))
            add("wide", info.get("backdrop_path"))
            add("wide", info.get("backdrop"))
            tmdb_id = info.get("tmdb_id") or info.get("tmdb")
        else:
            tmdb_id = None
        key = str(self.preferences.get("tmdb_key") or "").strip()
        if key:
            original = str(item.get("raw_title") or item.get("title") or "")
            found = safe(tmdb.art, key, original, item["kind"], tmdb.year_of(original), tmdb_id)
            if found:
                add("tall", found[0])
                add("wide", found[1])
        return links

    def remember_picture(self, item, url):
        """Put the link that worked first, so next time it is tried straight away."""
        entry = self.art_fix.get(str(item.get("id")))
        if isinstance(entry, dict):
            links = entry.get("links", [])
            for index, link in enumerate(links):
                if isinstance(link, list) and link[1:] == [url] and index:
                    links.insert(0, links.pop(index))
                    self.save_art_fix()
                    break

    def save_art_fix(self, force=False):
        if not force and monotonic() - self.art_fix_saved < 15:
            self.art_fix_dirty = True
            return
        self.art_fix_saved, self.art_fix_dirty = monotonic(), False
        try:
            data.write_json(data.STATE.with_name("art.json"), dict(self.art_fix))
        except OSError:
            pass

    def picture(self, item, loader, wide=False, first=None):
        """`loader(url)` for the title's own picture, then for its spare pictures, until one loads."""
        # A caller on the UI thread needs no queue hop; scoped workers must never
        # remember old artwork under a newly active source.
        generation = getattr(getattr(self, "worker_scope", None), "generation", None)
        if generation is not None and generation != self.source_generation:
            return None
        tried = []
        for url in [first, art_url(item, "image")] if first else [art_url(item, "image")]:
            if url and url not in tried:
                tried.append(url)
                image = safe(loader, url)
                if image is not None:
                    return image
        if generation is not None and generation != self.source_generation:
            return None
        for url in self.spare_pictures(item, wide):
            if url not in tried:
                tried.append(url)
                image = safe(loader, url)
                if image is not None:
                    if generation is None:
                        self.remember_picture(item, url)
                    else:
                        self.call_soon(lambda u=url: generation == self.source_generation
                                       and self.remember_picture(item, u))
                    return image
        return None

    def save_genres(self):
        self.genre_save_job = None
        try:
            data.write_json(data.STATE.with_name("genres.json"), self.genre_cache)
        except OSError:
            pass

    def similar_items(self, item, genres, titles=()):
        pool = [i for i in self.by_kind.get(item["kind"], []) if i["id"] != item["id"]]
        picked, seen = [], set()
        if titles:
            wanted = {tmdb.clean_title(t).casefold() for t in titles if t}
            for candidate in pool:
                if tmdb.clean_title(candidate["title"]).casefold() in wanted and candidate["id"] not in seen:
                    picked.append(candidate)
                    seen.add(candidate["id"])
        if genres:
            wanted = {g.casefold() for g in genres}
            scored = []
            for candidate in pool:
                theirs = {g.casefold() for g in self.genre_cache.get(candidate["id"], [])}
                overlap = len(wanted & theirs)
                if overlap and candidate["id"] not in seen:
                    scored.append((-overlap, -score(candidate), candidate))
            scored.sort(key=lambda entry: entry[:2])
            picked += [entry[2] for entry in scored]
        return picked[:20] if len(picked) >= 3 else []

    def enrich_genres(self, kind, update):
        """Fetch genres of the best titles in the background, so "Meer zoals dit" can match on genre."""
        if not self.source or self.enriching.get(kind):
            return
        candidates = [i for i in self.best.get(kind, [])[:160] if i.get("sid") and i["id"] not in self.genre_cache][:40]
        if not candidates:
            return
        self.enriching[kind] = True
        source = self.source
        remaining = {"count": len(candidates)}

        def finished(item, result):
            remaining["count"] -= 1
            if result:
                genres = summarize(result[0])["genres"]
                if genres:
                    self.remember_genres(item, genres)
            if remaining["count"] % 8 == 0 or remaining["count"] <= 0:
                try:
                    update()
                except tk.TclError:
                    pass
            if remaining["count"] <= 0:
                self.enriching[kind] = False
        for candidate in candidates:
            self.run(lambda c=candidate: safe(data.details, source, c), lambda result, c=candidate: finished(c, result),
                     lambda _, c=candidate: finished(c, None), executor=self.info_workers)

    def episodes_block(self, block, entries, series=None):
        self.episode_anchor = label(block, T("Afleveringen"), 16, TEXT, BG, True)
        self.episode_anchor.pack(anchor="w", pady=(S(18), S(12)))
        seasons = list(dict.fromkeys(entry["group"] for entry in entries))
        if not seasons:
            label(block, T("Geen afleveringen gevonden."), 10, MUTED).pack(anchor="w")
            return
        name = (series or {}).get("title", "")
        for entry in entries:
            entry.setdefault("series", name)
            entry.setdefault("series_sid", (series or {}).get("sid", ""))
            entry.setdefault("image", (series or {}).get("image", ""))
        counts = {s: sum(1 for e in entries if e["group"] == s) for s in seasons}
        tools = tk.Frame(block, bg=BG)
        rows = tk.Frame(block, bg=BG)
        ids = {e["id"] for e in entries}
        latest = max((p for p in self.progress.values() if p["item"].get("id") in ids),
                     key=lambda p: p.get("updated", 0), default=None)
        start = latest["item"].get("group") if latest and latest["item"].get("group") in seasons else seasons[0]
        current = {"season": start}

        def show(season):
            current["season"] = season
            for value, pill in pills.items():
                pill.update_pill(kind="chip_on" if value == season else "chip")
            for child in rows.winfo_children():
                child.destroy()
            for index, entry in enumerate([e for e in entries if e["group"] == season], 1):
                watched = self.progress.get(entry["id"], {})
                seen = entry["id"] in self.watched
                saved = self.downloaded_file(entry["id"])
                job = self.download_jobs.get(entry["id"])
                if seen and not job:
                    subtitle = T("✓ Gezien") + (T("  ·  gedownload") if saved else "")
                elif saved:
                    subtitle = T("✓ Gedownload, ook offline te bekijken")
                elif job:
                    subtitle = T("Downloaden…")
                elif watched.get("duration"):
                    subtitle = minutes_left(watched["duration"] - watched["time"])
                else:
                    subtitle = season
                actions = [] if saved or job else [
                    ("download", lambda e=entry: (self.download(e, quiet=True), show(current["season"])))]
                actions.insert(0, ("check", lambda e=entry, v=seen: (self.set_watched(e["id"], not v), show(current["season"])),
                                   "accent" if seen else "ghost"))
                actions.append(("play", lambda e=entry: self.open_player(e, entries)))
                self.list_row(rows, "✓" if seen else str(index), entry["title"], subtitle,
                              lambda e=entry: self.open_player(e, entries), actions,
                              highlight=bool(watched) or bool(saved) or seen, dim=seen)

        def download_season():
            chosen = [e for e in entries if e["group"] == current["season"]
                      and not self.downloaded_file(e["id"]) and e["id"] not in self.download_jobs]
            for entry in chosen:
                self.download(entry, quiet=True)
            self.toast(T('{} afleveringen toegevoegd aan Downloads').format(len(chosen)) if chosen else T("Dit seizoen staat al op je pc"),
                       "download")
            show(current["season"])
        pills = self.chip_strip(block, [(s, s, counts[s]) for s in seasons], start, show, padx=0, pady=(0, 10))
        tools.pack(fill="x", pady=(0, S(8)))
        Pill(tools, T("Seizoen downloaden"), download_season, kind="ghost", icon="download", h=36, padx=16).pack(side="left")
        label(tools, T("Voor onderweg of op het vliegtuig"), 9, DIM, BG).pack(side="left", padx=S(12))
        rows.pack(fill="x")
        show(start)

    def list_row(self, parent, index, title, subtitle, command, actions=(), highlight=False, dim=False):
        row = tk.Frame(parent, bg=BG, padx=S(14), pady=S(10))
        row.pack(fill="x", pady=1)
        label(row, index, 12, ACCENT_SOFT if highlight else DIM, BG, True, width=3, anchor="w").pack(side="left")
        texts = tk.Frame(row, bg=BG)
        texts.pack(side="left", fill="x", expand=True, padx=(S(8), 0))
        label(texts, elide(title, 11, S(640), True), 11, MUTED if dim else TEXT, BG, True).pack(anchor="w")
        if subtitle:
            label(texts, elide(subtitle, 9, S(640)), 9, ACCENT_SOFT if highlight else MUTED).pack(anchor="w")
        for action_item in reversed(actions):
            icon, action = action_item[0], action_item[1]
            kind = action_item[2] if len(action_item) > 2 else ("primary" if icon == "play" else "ghost")
            Pill(row, "", action, kind=kind, icon=icon, h=36).pack(side="right", padx=(S(8), 0))
        ui.bind_hover(row, lambda: ui.set_bg(row, PANEL), lambda: ui.set_bg(row, BG))
        ui.bind_click(row, command)
        return row

    # ------------------------------------------------------------ rows of cards

    def section(self, title, entries, grid=False, more=None, padx=44, empty=None, ranked=False, on_card=None, parent=None,
                *, manual_grid=False):
        if not entries and not grid:
            return
        block = tk.Frame(parent or self.content, bg=BG)
        block.pack(fill="x", padx=S(padx), pady=(S(10) if title else 0, S(24)))
        bar = None
        if title:
            bar = tk.Frame(block, bg=BG)
            bar.pack(fill="x", pady=(0, S(12)))
            head = label(bar, title, 16, TEXT, BG, True)
            head.pack(side="left")
            if more:
                head.configure(cursor="hand2")
                head.bind("<Button-1>", lambda _: self.select(more))
                Pill(bar, "", lambda: self.select(more), kind="quiet", icon="next", h=30).pack(side="left", padx=S(4))
        if not entries:
            box = tk.Frame(block, bg=BG)
            box.pack(fill="x", pady=S(40))
            icon = "search" if self.query.get() else "heart" if self.tab == "favorites" else "film"
            Pill(box, "", None, kind="ghost", icon=icon, h=64).pack()
            label(box, T("Niets gevonden"), 15, TEXT, BG, True).pack(pady=(S(14), S(4)))
            label(box, empty or T("Probeer een andere zoekterm of categorie."), 10, MUTED).pack()
            return
        if grid:
            self.has_grid = True
            landscape = all(i["kind"] == "live" for i in entries)
            card_w, gap = S(WIDE[0] if landscape else CARD[0]), S(20)
            columns = max(2, (self.page_width() - 2 * S(padx) + gap) // (card_w + gap))
            cards = tk.Frame(block, bg=BG)
            cards.pack(anchor="w")
            chunk = columns * 2
            shown = [0]  # cards built so far (or on their way)
            built = [0]

            def build(start, end):
                if not cards.winfo_exists():
                    return
                for index in range(start, min(start + chunk, end)):
                    self.card(cards, entries[index], landscape, entries).grid(
                        row=index // columns, column=index % columns, padx=(0, gap), pady=(0, S(26)), sticky="nw")
                stop = min(start + chunk, end)
                built[0] = stop
                if stop < end:
                    self.defer(lambda: build(stop, end))

            def show_until(end):
                end = min(end, len(entries))
                if end > shown[0]:
                    start, shown[0] = shown[0], end
                    build(start, end)
            show_until(self.limit)
            if len(entries) > self.limit:
                more = None

                def show_more():
                    # the next cards join the ones on screen: the page is not rebuilt (that showed a black page
                    # for a moment and lost your place)
                    if manual_grid and built[0] < shown[0]:
                        return  # do not queue another batch during a rapid double-click
                    self.limit += CATALOGUE_PAGE_SIZE if manual_grid else 30
                    show_until(self.limit)
                    left = len(entries) - shown[0]
                    if left <= 0:
                        more.destroy()
                        self.grow_page = None
                    else:
                        more.update_pill(text=T('Meer tonen  ·  nog {}').format(number(left)))
                more = Pill(block, T('Meer tonen  ·  nog {}').format(number(len(entries) - self.limit)), show_more,
                            kind="ghost")
                more.pack(side="bottom", anchor="center" if manual_grid else "w")
                if not manual_grid:
                    self.grow_page = show_more  # search and other grids still load near the end
            return
        # The whole row is one canvas with the cards drawn on it, not 4 widgets per card: a page of rows has a
        # few dozen widgets instead of hundreds, and Tk scrolls that much more smoothly (on Windows above all).
        rail = tk.Canvas(block, bg=BG, highlightthickness=0, height=S(40), xscrollincrement=1)
        rail.hscroll = True
        rail.pack(fill="x")
        rail.cards, rail.right, rail.bottom = [], 0, 0
        rail.button_id, rail.keep = 0, []
        shown = list(enumerate(entries[:20], 1))

        def add(start):
            if not rail.winfo_exists():
                return
            for position, item in shown[start:start + 6]:
                tile = self.rail_card(rail, rail.right, item, entries, rank=position if ranked else None)
                rail.right = tile.right + S(18)
                rail.bottom = max(rail.bottom, tile.bottom)
                if on_card:
                    on_card(tile, item)
            rail.configure(scrollregion=(0, 0, rail.right, rail.bottom), height=rail.bottom)
            if start + 6 < len(shown):
                self.defer(lambda: add(start + 6))
        add(0)
        if bar is not None and len(entries) > 4:
            Pill(bar, "", lambda: self.glide(rail, rail.winfo_width() * 0.8), kind="ghost", icon="next", h=32).pack(side="right")
            Pill(bar, "", lambda: self.glide(rail, -rail.winfo_width() * 0.8), kind="ghost", icon="back", h=32).pack(side="right", padx=S(8))

    def more(self):
        self.limit += 30
        self.render()

    def card_action(self, item, playlist=None):
        # A search grid can contain thousands of titles. Don't scan it for
        # every card built on the UI thread; only a clicked live card needs it.
        if item["kind"] != "live":
            return lambda: self.show_detail(item)
        return lambda: self.open_player(item, [entry for entry in (playlist or []) if entry["kind"] == "live"])

    def card(self, parent, item, landscape=None, playlist=None, rank=None):
        live = item["kind"] == "live"
        landscape = live if landscape is None else landscape
        w, h = (S(WIDE[0]), S(WIDE[1])) if landscape else (S(CARD[0]), S(CARD[1]))
        watched = self.progress.get(item["id"], {})
        ratio = max(0, min(1, watched["time"] / watched["duration"])) if watched.get("duration") else None
        tile = tk.Frame(parent, bg=BG)
        offset = 0
        if rank:
            number_w, overlap = ui.rank_geometry(rank, h)
            offset = number_w - overlap
            first = ui.rank_placeholder(rank, w, h)
        else:
            first = ui.placeholder_photo(w, h)
        art = tk.Label(tile, bg=BG, bd=0, cursor="hand2", image=first)
        art.photos = (first, first)
        art.hovered = False
        art.pack(anchor="w")
        if item["kind"] in ("movie", "series"):
            info = Pill(tile, "", lambda: self.show_quick_info(item), icon="info", kind="glass", h=28)
            info.place(relx=1, x=-S(6), y=S(6), anchor="ne")
        title = label(tile, elide(item["title"], 10, w, True), 10, TEXT, BG, True, cursor="hand2")
        title.pack(anchor="w", pady=(S(9), 0), padx=(offset, 0))
        sub = label(tile, elide(self.card_subtitle(item, watched, ratio), 9, w), 9, MUTED)
        sub.pack(anchor="w", pady=(1, 0), padx=(offset, 0))

        def set_now(rows):
            current = current_program(rows)
            if current and current["title"] and sub.winfo_exists():
                sub.configure(text=elide(T('Nu: {}').format(current['title']), 9, w), fg=SOFT)
        tile.set_now = set_now

        def hover(flag):
            art.hovered = flag
            if art.winfo_exists():
                art.configure(image=art.photos[1 if flag else 0])
                title.configure(fg=ACCENT_SOFT if flag else TEXT)
        action = self.card_action(item, playlist)
        for widget in (art, title):
            # Tk can call these without a Python event when event fields are unavailable.
            widget.bind("<Enter>", lambda _event=None: hover(True))
            widget.bind("<Leave>", lambda _event=None: hover(False))
            widget.bind("<ButtonRelease-1>", lambda _event=None: action())
        self.load_art(art, item, (w, h), ratio, rank)
        return tile

    def card_subtitle(self, item, watched, ratio):
        if item["id"] in self.watched and ratio is None:
            return T("✓ Gezien  ·  ") + KIND_LABEL.get(item["kind"], "")
        if ratio is not None:
            return minutes_left(watched["duration"] - watched["time"])
        if item["kind"] == "live":
            cached = self.guide_cache.get(item.get("sid"))
            now = current_program(cached[1]) if cached else None
            return T('Nu: {}').format(now['title']) if now and now["title"] else str(item.get("group") or T("Live TV"))
        group = str(item.get("group") or "")
        subtitle = KIND_LABEL.get(item["kind"], "") + (f"  ·  {group}" if group and group != "Overige" else "")
        return f"★ {score(item):.1f}  ·  " + subtitle if score(item) > 0 else subtitle

    def rail_card(self, rail, x, item, playlist=None, rank=None):
        """One card drawn on a row canvas: poster (with rank number), title and a line under it. Looks and works
        like card(), without its four widgets."""
        live = item["kind"] == "live"
        w, h = (S(WIDE[0]), S(WIDE[1])) if live else (S(CARD[0]), S(CARD[1]))
        watched = self.progress.get(item["id"], {})
        ratio = max(0, min(1, watched["time"] / watched["duration"])) if watched.get("duration") else None
        offset = 0
        if rank:
            number_w, overlap = ui.rank_geometry(rank, h)
            offset = number_w - overlap
            first = ui.rank_placeholder(rank, w, h)
        else:
            first = ui.placeholder_photo(w, h)
        tag = f"card{len(rail.cards)}"
        picture = CanvasPicture(rail, rail.create_image(x, 0, image=first, anchor="nw", tags=(tag,)), first)
        top = h + S(9)
        title = rail.create_text(x + offset, top, text=elide(item["title"], 10, w, True), fill=TEXT, anchor="nw",
                                 font=(FONT, 10, "bold"), tags=(tag,))
        top += ui.tk_font(10, True).metrics("linespace") + 1
        sub = rail.create_text(x + offset, top, text=elide(self.card_subtitle(item, watched, ratio), 9, w), fill=MUTED,
                               anchor="nw", font=(FONT, 9))
        picture.right = x + first.width()
        picture.bottom = top + ui.tk_font(9).metrics("linespace") + S(2)
        if item["kind"] in ("movie", "series"):
            self.canvas_button(rail, picture.right - S(6), S(6), lambda: self.show_quick_info(item),
                               anchor="ne", group="quick-info", icon="info", h=28)

        def set_now(rows):
            current = current_program(rows)
            if current and current["title"] and rail.winfo_exists():
                rail.itemconfigure(sub, text=elide(T('Nu: {}').format(current['title']), 9, w), fill=SOFT)
        picture.set_now = set_now

        def hover(flag):
            picture.hovered = flag
            if rail.winfo_exists():
                picture.configure(image=picture.photos[1 if flag else 0])
                rail.itemconfigure(title, fill=ACCENT_SOFT if flag else TEXT)
                rail.configure(cursor="hand2" if flag else "")
        action = self.card_action(item, playlist)
        rail.tag_bind(tag, "<Enter>", lambda _: hover(True))
        rail.tag_bind(tag, "<Leave>", lambda _: hover(False))
        rail.tag_bind(tag, "<ButtonRelease-1>", lambda _: action())
        rail.cards.append(picture)
        self.load_art(picture, item, (w, h), ratio, rank)
        return picture

    def load_art(self, widget, item, size, ratio=None, rank=None):
        url = art_url(item, "image")
        title, kind = str(item["title"]), item["kind"]
        w, h = size
        key = (url or title, kind, w, h, None if ratio is None else round(ratio, 2), rank)
        if key in self.art_cache:
            self.art_cache.move_to_end(key)
            widget.photos = self.art_cache[key]
            widget.configure(image=widget.photos[1 if widget.hovered else 0])
            return

        def build():
            if kind == "live":
                logo = safe(cover, url, (S(240), S(240)), True) if url else None
                base = ui.channel_tile(title, w, h, logo)
            else:
                base = self.picture(item, lambda link: cover(link, size))
                if base is None:
                    with PICTURES:
                        base = ui.poster_art(title, kind, w, h)
            with PICTURES:
                images = ui.card_images(base, ratio)
                return ui.rank_images(images, rank, h) if rank else images
        generation = self.generation

        def done(images):
            photos = ui.LazyPhotos(images)  # the hover picture is only made when the mouse comes by
            self.remember_photo(self.art_cache, key, photos, 260)
            if generation != self.generation or not widget.winfo_exists():
                return
            widget.photos = photos
            widget.configure(image=widget.photos[1 if widget.hovered else 0])
        self.art_jobs.append(self.run(build, done, lambda _: None, artwork=True))

    def load_logo(self, widget, item, size, executor=None):
        url = art_url(item, "image")
        title = str(item["title"])
        key = ("logo", url or title, title, size)
        if key in self.logo_cache:
            widget.photo = self.logo_cache[key]
            widget.configure(image=widget.photo)
            return

        def done(image):
            photo = ImageTk.PhotoImage(image)
            self.remember_photo(self.logo_cache, key, photo, 600)
            if widget.winfo_exists():
                widget.photo = photo
                widget.configure(image=photo)
        self.art_jobs.append(self.run(lambda: ui.logo_badge(title, size, safe(cover, url, (S(160), S(160)), True) if url else None),
                                      done, lambda _: None, artwork=True, executor=executor))

    # ------------------------------------------------------------ programme guide data

    def epg_url(self):
        """Where the XMLTV guide comes from: the playlist's own link or one typed in, else the Xtream provider's."""
        link = str((self.state or {}).get("epg_url") or "").strip()
        if link:
            return link
        if self.source and self.source.get("server"):
            from urllib.parse import urlencode
            base = data.server_base(self.source)
            return f"{base}/xmltv.php?" + urlencode({"username": self.source.get("user", ""),
                                                      "password": self.source.get("password", "")})
        return ""

    def load_epg(self, force=False, for_search=False, then=None):
        """Download (at most every 6 hours) and read the XMLTV guide in the background.

        M3U playlists: at start (they have no other guide). Xtream providers have their own guide per channel, so
        their (often very big) XMLTV file is only fetched when someone searches the guide."""
        url = self.epg_url()
        if not url or (self.source and not for_search and not (self.state or {}).get("epg_url")):
            return
        if self.epg is not None and not force:
            if then:
                then()
            return
        if getattr(self, "epg_loading", False) and not force:
            return  # already on its way; the screen is refreshed when it arrives
        self.epg_loading = True
        keep = None
        if self.source:  # only the channels in the library
            keep = {i["epg"] for i in self.by_kind.get("live", []) if i.get("epg")} or None
        self.epg_generation += 1
        generation, folder = self.epg_generation, data.STATE.parent / "guide"

        def work():
            path = epg.download(url, folder, max_age=0 if force else epg.MAX_AGE)
            return epg.Guide.load(path, keep=keep)

        def done(guide):
            if generation != self.epg_generation:
                return
            self.epg_loading = False
            self.epg = guide if len(guide) else None
            if self.epg is None:
                self.epg_failed = monotonic()
            self.guide_cache.clear()
            trace(f"gids geladen: {len(guide)} programma's")
            if then:
                then()
            elif self.epg is not None and self.tab in ("guide", "live") and not self.query.get().strip():
                self.render()

        def failed(error):
            if generation == self.epg_generation:
                self.epg_loading = False
                self.epg_failed = monotonic()
                data.log_note(f"De TV-gids (XMLTV) laden lukte niet: {type(error).__name__}: {error}")
                if then:
                    then()
        self.run(work, done, failed, executor=self.guide_workers)

    def guide_results(self, query):
        """Programmes on the user's channels whose title matches the search, now and in the next two days."""
        holder = tk.Frame(self.content, bg=BG)
        holder.pack(fill="x", padx=S(44), pady=(0, S(10)))
        if not self.by_kind.get("live") or not self.epg_url():
            holder.destroy()
            return
        if self.epg is None and monotonic() - getattr(self, "epg_failed", -1e9) < 600:
            holder.destroy()  # the guide could not be read a moment ago: do not try again on every search
            return
        if self.epg is None:
            label(holder, T("TV-gids doorzoeken…"), 10, MUTED).pack(anchor="w")
            generation = self.generation
            self.load_epg(for_search=True, then=lambda: generation == self.generation and self.render())
            return
        matches = self.epg.search(query, self.by_kind["live"])
        if not matches:
            holder.destroy()
            return 0
        label(holder, T("IN DE TV-GIDS"), 8, DIM, BG, True).pack(anchor="w", pady=(0, S(8)))
        moment = time()
        for channel, program in matches[:12]:
            row = tk.Frame(holder, bg=PANEL, padx=S(16), pady=S(10), cursor="hand2")
            row.pack(fill="x", pady=(0, S(6)))
            live_now = program["start"] <= moment < program["end"]
            day = datetime.fromtimestamp(program["start"])
            when = T("Nu") if live_now else (T("Vandaag") if day.date() == datetime.now().date()
                                              else T(WEEKDAYS[day.weekday()]))
            label(row, f"{when}  {hhmm(program['start'])}", 10, LIVE_RED if live_now else ACCENT_SOFT, PANEL,
                  True, width=14, anchor="w").pack(side="left")
            texts = tk.Frame(row, bg=PANEL)
            texts.pack(side="left", fill="x", expand=True)
            label(texts, elide(program["title"] or T("Programma"), 11, S(620), True), 11, TEXT, PANEL, True).pack(anchor="w")
            label(texts, elide(str(channel.get("title", "")), 9, S(620)), 9, MUTED, PANEL).pack(anchor="w")
            open_it = lambda _=None, c=channel, p=program: self.program_sheet(c, p, self.by_kind.get("live"))
            for widget in (row, texts, *row.winfo_children(), *texts.winfo_children()):
                widget.bind("<ButtonRelease-1>", open_it)
        return len(matches)

    def has_guide(self, item):
        """Guide data for this channel: from the Xtream provider, or from an XMLTV guide (M3U playlists)."""
        return bool((item.get("sid") and self.source) or (self.epg is not None and self.epg.channel_for(item)))

    def fetch_guide(self, item, done, failed=lambda _: None, full=False):
        sid = item.get("sid")
        if not sid or not self.source:
            if self.epg is None:
                done([])
                return
            shift = int(float(self.preferences.get("epg_offset", 0) or 0) * 3600)
            done([dict(r, start=r["start"] + shift, end=r["end"] + shift) for r in self.epg.rows(item)])
            return
        key = ("full", sid) if full else sid
        cached = self.guide_cache.get(key)
        if cached and monotonic() - cached[0] < GUIDE_TTL:
            done(cached[1])
            return
        source = self.source
        shift = int(float(self.preferences.get("epg_offset", 0) or 0) * 3600)
        loader = data.full_guide if full else data.guide

        def store(rows):
            rows = sorted((dict(r, start=r["start"] + shift, end=r["end"] + shift)
                           for r in rows if r.get("start") and r.get("end")), key=lambda r: r["start"])
            self.guide_cache[key] = (monotonic(), rows)
            if full:
                self.guide_cache[sid] = (monotonic(), rows)
            done(rows)
        self.art_jobs.append(self.run(lambda: loader(source, sid), store, failed, executor=self.guide_workers))

    def archivable(self, channel, program):
        if not channel.get("archive") or not self.source:
            return False
        moment = time()
        if program["start"] >= moment:
            return False
        if program.get("archive") is not None:
            return bool(program["archive"])
        days = int(channel.get("archive_days") or 0)
        return days <= 0 or moment - program["start"] <= days * 86400

    def play_catchup(self, channel, program):
        if not self.source or not program.get("label"):
            self.toast(T("Dit programma kan niet worden teruggekeken"), "close")
            return
        minutes = max(1, round((program["end"] - program["start"]) / 60))
        item = {"id": '{}|catchup|{}'.format(channel['id'], program['label']), "kind": "catchup",
                "title": program.get("title") or T("Programma"), "group": channel.get("title", ""),
                "image": channel.get("image", ""), "channel": channel.get("title", ""),
                "url": data.timeshift_url(self.source, channel["sid"], program["label"], minutes),
                "when": f"{hhmm(program['start'])} – {hhmm(program['end'])}"}
        self.open_player(item)

    # ------------------------------------------------------------ recordings

    # ------------------------------------------------------------ reminders and series recordings

    def save_reminders(self):
        try:
            data.write_json(data.STATE.with_name("reminders.json"),
                            data.seal({"reminders": self.reminders, "series": self.series_rules}, self.source))
        except OSError as error:
            self.toast(elide(error_text(error), 10, S(480), True), "close")

    def reminder_for(self, channel, program):
        return next((r for r in self.reminders if r.get("channel_id") == channel["id"]
                     and int(r.get("start", 0)) == int(program["start"])), None)

    def toggle_reminder(self, channel, program):
        found = self.reminder_for(channel, program)
        if found:
            self.reminders.remove(found)
            self.toast(T("Herinnering verwijderd"), "close")
        else:
            self.reminders.append({"channel_id": channel["id"], "channel": channel.get("title", ""),
                                   "title": program.get("title") or T("Programma"), "start": int(program["start"]),
                                   "end": int(program["end"]), "notified": False})
            self.toast(T("Zono herinnert je om {}").format(hhmm(program["start"])), "check")
        self.save_reminders()

    @staticmethod
    def series_key(title):
        """ "Thuis (S30E12)", "THUIS - aflevering 5" and "Thuis" all count as the series "thuis"."""
        text = re.sub(r"\s*[\(\[].*$|\s+[-–]\s+.*$|\s*[:|]\s+.*$|\s+S\d+\s*E\d+.*$|\s+(?:afl|aflevering|episode|ep)\.?\s*\d+.*$",
                      "", str(title or ""), flags=re.I)
        return re.sub(r"[^\w]+", " ", text).strip().casefold()

    def series_rule_for(self, channel, program):
        key = self.series_key(program.get("title"))
        return next((r for r in self.series_rules if r.get("channel_id") == channel["id"] and r.get("key") == key), None)

    def toggle_series(self, channel, program):
        found = self.series_rule_for(channel, program)
        if found:
            self.series_rules.remove(found)
            self.toast(T("Serie-opname gestopt"), "close")
        else:
            self.series_rules.append({"channel_id": channel["id"], "channel": channel.get("title", ""),
                                      "title": program.get("title") or T("Programma"),
                                      "key": self.series_key(program.get("title"))})
            self.toast(T("Zono neemt elke aflevering van {} op").format(elide(program.get("title") or "", 10, S(240), True)),
                       "record")
            self.series_checked = 0
        self.save_reminders()
        self.check_series()

    def check_series(self):
        """Plan recordings for the next episodes of every series rule (from the guide data)."""
        self.series_checked = monotonic()
        channels = {i["id"]: i for i in self.by_kind.get("live", [])}
        for rule in list(self.series_rules):
            channel = channels.get(rule.get("channel_id"))
            if channel is None or not self.has_guide(channel):
                continue

            def plan(rows, channel=channel, rule=rule):
                moment = time()
                for row in rows:
                    if row["end"] > moment and row["start"] < moment + 2 * 86400 \
                            and self.series_key(row.get("title")) == rule.get("key") \
                            and not self.recording_for(channel, row):
                        self.plan_recording(channel, row, quiet=True)
            self.fetch_guide(channel, plan)

    def check_reminders(self, now):
        changed = False
        for reminder in list(self.reminders):
            if now >= reminder["end"]:
                self.reminders.remove(reminder)
                changed = True
            elif not reminder.get("notified") and now >= reminder["start"] - 60:
                reminder["notified"] = True
                changed = True
                self.remind(reminder)
        if changed:
            self.save_reminders()

    def remind(self, reminder):
        """The programme starts: a panel with "Watch now" (or a short message while watching), and a blinking
        taskbar button when Zono is in the background."""
        channel = next((i for i in self.by_kind.get("live", []) if i["id"] == reminder["channel_id"]), None)
        text = T("Begint nu: {} op {}").format(reminder["title"], reminder["channel"])
        try:
            if os.name == "nt" and self.root.focus_displayof() is None:
                ctypes.windll.user32.FlashWindow(ctypes.c_void_p(int(self.root.wm_frame(), 16)), True)
        except (tk.TclError, ValueError, AttributeError, OSError):
            pass
        if self.session or self.sheet_close or channel is None:
            self.toast(elide(text, 10, S(520), True), "guide")
            return
        card = None

        def watch():
            if card is not None:
                card.close()
            self.open_player(channel, self.by_kind.get("live") or [channel])

        def later():
            if card is not None:
                card.close()
        card = self.notes_panel(reminder["title"], T("Begint nu op {}").format(reminder["channel"]), [],
                                [(T("Nu kijken"), watch, "primary", "play"), (T("Sluiten"), later, "ghost")])

    def save_recordings(self):
        try:
            data.write_json(data.STATE.with_name("recordings.json"), data.seal(self.recordings, self.source))
        except OSError as error:
            self.toast(elide(error_text(error), 10, S(480), True), "close")

    def recording_for(self, channel, program):
        return next((r for r in self.recordings if r.get("channel_id") == channel["id"]
                     and int(r.get("start", 0)) == int(program["start"]) and r.get("status") in ("planned", "recording")), None)

    def plan_recording(self, channel, program, quiet=False):
        if self.recording_for(channel, program):
            return
        title = program.get("title") or T("Programma")
        self.recordings.append({
            "id": uuid4().hex[:12], "channel_id": channel["id"], "channel": channel.get("title", ""),
            "image": channel.get("image", ""), "url": channel.get("url", ""), "title": title,
            "start": int(program["start"]), "end": int(program["end"]), "status": "planned",
            "store": str(data.STATE.with_name("downloads.json"))})
        self.save_recordings()
        when = "nu" if program["start"] <= time() else T('om {}').format(hhmm(program['start']))
        if not quiet:
            self.toast(T('Opname gepland: {} · start {}').format(elide(title, 10, S(260), True), when), "record")
        self.recording_tick(reschedule=False)

    def cancel_recording(self, entry):
        recorder = self.recorders.pop(entry["id"], None)
        if recorder:
            finish = lambda _=None: self.finish_recording(entry, stopped=True)
            self.run(recorder.close, finish, finish, source_scoped=False)  # VLC may need a moment to stop: not on the screen
        else:
            self.recordings = [r for r in self.recordings if r is not entry]
            self.save_recordings()
            self.toast(T("Opname geannuleerd"), "close")
        if self.tab == "downloads":
            self.render()

    def finish_recording(self, entry, stopped=False):
        path = Path(entry.get("file", ""))
        for extra in entry.get("extra", []):  # parts recorded after switching channel: glue them on
            try:
                with path.open("ab") as output, open(extra, "rb") as piece:
                    shutil.copyfileobj(piece, output, 1024 * 1024)
                Path(extra).unlink(missing_ok=True)
            except OSError:
                pass
        size = path.stat().st_size if path.is_file() else 0
        self.recordings = [r for r in self.recordings if r is not entry]
        self.save_recordings()
        if size < 256 * 1024:
            path.unlink(missing_ok=True)
            self.toast(T('Opname mislukt: {}').format(elide(entry['title'], 10, S(260), True)), "close")
            return
        day = datetime.fromtimestamp(entry["start"]).strftime("%d/%m")
        done = {"id": 'rec|{}'.format(entry['id']), "kind": "movie", "title": f"{entry['title']}  ·  {entry['channel']} {day}",
                "group": T("Opname"), "image": entry.get("image", ""), "file": str(path), "saved": time(), "size": size,
                "url": ""}
        if entry.get("store") == str(data.STATE.with_name("downloads.json")):
            self.downloaded = [e for e in self.downloaded if e.get("id") != done["id"]] + [done]
            self.save_downloads()
        else:  # recorded for another profile
            store = Path(entry["store"])
            try:
                existing = data.read_json(store, [])
                data.write_json(store, (existing if isinstance(existing, list) else []) + [done])
            except OSError:
                pass
        self.toast((T('Opname gestopt: {} · bij Downloads') if stopped else T('Opname klaar: {} · bij Downloads')).format(elide(entry['title'], 10, S(260), True)),
                   "check")
        if self.tab == "downloads":
            self.render()

    def recording_path(self, title, channel, start):
        folder = Path(self.preferences.get("download_folder", data.STATE.parent / "Downloads")) / "Opnames"
        name = re.sub(r'[^\w -]', "_", f"{title} - {channel}")[:80].strip() or T("Opname")
        stamp = datetime.fromtimestamp(start).strftime("%Y-%m-%d %H.%M")
        return folder / '{} {}.ts'.format(name, stamp)

    def active_recording(self, channel_id):
        return next((r for r in self.recordings if r.get("channel_id") == channel_id and r.get("status") == "recording"
                     and r.get("id") in self.recorders), None)

    def record_now(self, channel, end, title=None):
        """Start recording the channel right away (the red R in the player). While you watch that channel, the
        recording is taken from what Zono already receives: no extra connection to your provider."""
        if self.active_recording(channel["id"]):
            return
        start = int(time())
        title = title or channel.get("title", T("Opname"))
        path = self.recording_path(title, channel.get("title", ""), start)
        session = self.session
        buffer = session.get("buffer") if session and session["live"] and session["item"].get("id") == channel["id"] else None
        try:
            recorder = engine_module.BufferTap(buffer, path) if buffer is not None else \
                engine_module.Recorder(data.check_url(channel["url"]), path)
        except (OSError, ValueError, AttributeError) as error:
            self.toast(T('Opnemen lukt niet: {}').format(elide(error_text(error), 10, S(320), True)), "close")
            return
        entry = {"id": uuid4().hex[:12], "channel_id": channel["id"], "channel": channel.get("title", ""),
                 "image": channel.get("image", ""), "url": channel.get("url", ""), "title": title, "start": start,
                 "end": int(end), "status": "recording", "file": str(path), "mode": "buffer" if buffer is not None else "direct",
                 "store": str(data.STATE.with_name("downloads.json"))}
        self.recordings.append(entry)
        self.recorders[entry["id"]] = recorder
        self.save_recordings()
        self.toast(T('Opname gestart · tot {}').format(hhmm(end)), "record")

    def hand_over_recordings(self, buffer):
        """You switch channel while recording from the live buffer: continue with a direct recording."""
        for entry in self.recordings:
            recorder = self.recorders.get(entry.get("id"))
            if isinstance(recorder, engine_module.BufferTap) and recorder.buffer is buffer:
                recorder.close()
                extra = Path(entry["file"]).with_name(Path(entry["file"]).stem + f" deel {len(entry.get('extra', [])) + 2}.ts")
                try:
                    self.recorders[entry["id"]] = engine_module.Recorder(data.check_url(entry["url"]), extra)
                    entry.setdefault("extra", []).append(str(extra))
                    entry["mode"] = "direct"
                except (OSError, ValueError, AttributeError):
                    self.recorders.pop(entry["id"], None)
                    self.finish_recording(entry, stopped=True)
        self.save_recordings()

    def recording_tick(self, reschedule=True):
        """Start and stop planned recordings. Zono has to be open (it may be minimised)."""
        try:
            self._recording_tick()
        except Exception:
            self.report_error(*sys.exc_info())
        if reschedule:
            self.root.after(10000, self.recording_tick)

    def _recording_tick(self):
        if self.art_fix_dirty and monotonic() - self.art_fix_saved > 15:
            self.save_art_fix(True)
        now = time()
        self.check_reminders(now)
        if self.series_rules and monotonic() - self.series_checked > 900:
            self.check_series()
        changed = False
        for entry in list(self.recordings):
            status = entry.get("status")
            if status == "planned" and now >= entry["end"]:
                entry["status"] = "missed"
                changed = True
            elif status == "planned" and now >= entry["start"] - 60:
                folder = Path(self.preferences.get("download_folder", data.STATE.parent / "Downloads")) / "Opnames"
                name = re.sub(r'[^\w -]', "_", f"{entry['title']} - {entry['channel']}")[:80].strip() or T("Opname")
                stamp = datetime.fromtimestamp(entry["start"]).strftime("%Y-%m-%d %H.%M")
                path = folder / '{} {}.ts'.format(name, stamp)
                session = self.session
                buffer = session.get("buffer") if session and session["live"] and \
                    session["item"].get("id") == entry["channel_id"] else None
                try:
                    self.recorders[entry["id"]] = engine_module.BufferTap(buffer, path) if buffer is not None else \
                        engine_module.Recorder(data.check_url(entry["url"]), path)
                except (OSError, ValueError, AttributeError) as error:
                    entry["status"] = "failed"
                    entry["error"] = error_text(error)
                    self.toast(T('Opname kon niet starten: {}').format(elide(entry['title'], 10, S(240), True)), "close")
                else:
                    entry.update(status="recording", file=str(path))
                    self.toast(T('Opname gestart: {}').format(elide(entry['title'], 10, S(260), True)), "record")
                changed = True
            elif status == "recording":
                recorder = self.recorders.get(entry["id"])
                if recorder is None:  # Zono was closed during the recording
                    entry["status"] = "failed"
                    changed = True
                elif now >= entry["end"] + 120 or recorder.state() in (6, 7):
                    self.recorders.pop(entry["id"], None)
                    finish = lambda _=None, e=entry: self.finish_recording(e)
                    self.run(recorder.close, finish, finish, source_scoped=False)
        if changed:
            self.save_recordings()
            if self.tab == "downloads":
                self.render()

    def program_sheet(self, channel, program, playlist=None):
        """What you can do with one programme from the guide: watch, watch again, record."""
        card = self.sheet(520, 0)
        body = tk.Frame(card, bg=SIDE, padx=S(30), pady=S(26))
        body.pack(fill="both", expand=True)
        moment = time()
        current = program["start"] <= moment < program["end"]
        past = program["end"] <= moment
        label(body, (T("NU OP ") if current else "") + str(channel.get("title", "")).upper(), 8, ACCENT_SOFT, SIDE, True).pack(anchor="w")
        label(body, program.get("title") or T("Programma"), 18, TEXT, SIDE, True, wraplength=S(440), justify="left").pack(
            anchor="w", pady=(S(4), S(2)))
        day = datetime.fromtimestamp(program["start"])
        when = (T("Vandaag") if day.date() == datetime.now().date() else T(WEEKDAYS[day.weekday()]) + day.strftime(" %d/%m"))
        label(body, f"{when}  ·  {hhmm(program['start'])} – {hhmm(program['end'])}", 10, MUTED, SIDE).pack(anchor="w")
        if program.get("description"):
            label(body, str(program["description"])[:420], 10, SOFT, SIDE, wraplength=S(440), justify="left").pack(
                anchor="w", pady=(S(12), 0))
        buttons = tk.Frame(body, bg=SIDE)
        buttons.pack(anchor="w", pady=(S(20), 0))

        def done(action):
            if self.sheet_close:
                self.sheet_close()
            action()
        if current:
            Pill(buttons, T("Kijken"), lambda: done(lambda: self.open_player(channel, playlist or [channel])),
                 kind="primary", icon="play", h=42, padx=18).pack(side="left", padx=(0, S(8)))
        if past and self.archivable(channel, program):
            Pill(buttons, T("Terugkijken"), lambda: done(lambda: self.play_catchup(channel, program)),
                 kind="primary", icon="refresh", h=42, padx=18).pack(side="left", padx=(0, S(8)))
        if not past and channel.get("url"):
            planned = self.recording_for(channel, program)
            if planned:
                Pill(buttons, T("Opname annuleren"), lambda: done(lambda: (self.cancel_recording(planned), self.render())),
                     kind="ghost", icon="close", h=42, padx=18).pack(side="left")
            else:
                Pill(buttons, T("Opnemen"), lambda: done(lambda: (self.plan_recording(channel, program), self.render())),
                     kind="ghost", icon="record", h=42, padx=18).pack(side="left")
        if not past:
            more = tk.Frame(body, bg=SIDE)
            more.pack(anchor="w", pady=(S(10), 0))
            if not current:
                reminded = self.reminder_for(channel, program)
                Pill(more, T("Herinnering wissen") if reminded else T("Herinner me"),
                     lambda: done(lambda: (self.toggle_reminder(channel, program), self.render())),
                     kind="ghost", icon="check" if reminded else "guide", h=38, padx=14).pack(side="left", padx=(0, S(8)))
            if channel.get("url") and self.series_key(program.get("title")):
                rule = self.series_rule_for(channel, program)
                Pill(more, T("Serie-opname stoppen") if rule else T("Elke aflevering opnemen"),
                     lambda: done(lambda: (self.toggle_series(channel, program), self.render())),
                     kind="ghost", icon="close" if rule else "record", h=38, padx=14).pack(side="left")
            label(body, T("Opnames lopen zolang Zono open staat (geminimaliseerd mag). Ze verschijnen daarna bij Downloads. "
                        "Kijk je tegelijk naar iets anders, dan gebruikt dat een tweede verbinding met je provider."),
                  9, MUTED, SIDE, wraplength=S(440), justify="left").pack(anchor="w", pady=(S(16), 0))
        elif not self.archivable(channel, program):
            label(body, T("Deze zender biedt dit programma niet aan om terug te kijken."), 9, MUTED, SIDE).pack(
                anchor="w", pady=(S(16), 0))

    def zap_input(self, digit, items, jump):
        """Type a channel number like on a remote control."""
        if not items:
            return
        self.zap_digits = (getattr(self, "zap_digits", "") + digit)[-4:]
        if getattr(self, "zap_job", None):
            self.root.after_cancel(self.zap_job)
        overlay = getattr(self, "zap_overlay", None)
        if overlay is None or not overlay.winfo_exists():
            overlay = tk.Frame(self.root, bg="#0b0b0f", padx=S(26), pady=S(14), highlightthickness=1,
                               highlightbackground=LINE)
            overlay.number = label(overlay, "", 40, TEXT, "#0b0b0f", True)
            overlay.number.pack(anchor="e")
            overlay.name = label(overlay, "", 11, SOFT, "#0b0b0f")
            overlay.name.pack(anchor="e")
            self.zap_overlay = overlay
        overlay.place(relx=1, x=-S(40), y=S(40), anchor="ne")
        overlay.lift()
        index = int(self.zap_digits) - 1
        overlay.number.configure(text=self.zap_digits)
        overlay.name.configure(text=elide(items[index]["title"], 11, S(260)) if 0 <= index < len(items) else T("Geen zender"))

        def commit():
            self.zap_job = None
            digits, self.zap_digits = self.zap_digits, ""
            target = int(digits) - 1
            if 0 <= target < len(items):
                jump(target)
            if overlay.winfo_exists():
                overlay.after(900, lambda: overlay.winfo_exists() and overlay.place_forget())
        self.zap_job = self.root.after(1300, commit)

    # ------------------------------------------------------------ live tv

    def live_view(self, pool, entries):
        top = tk.Frame(self.content, bg=BG)
        top.pack(fill="x", padx=S(44))
        frame = tk.Frame(top, bg="#000000")
        frame.pack(side="left", anchor="n")
        frame.pack_propagate(False)
        bar = tk.Frame(frame, bg=SIDE, height=S(50), padx=S(12))
        bar.pack(side="bottom", fill="x")
        bar.pack_propagate(False)
        surface = tk.Frame(frame, bg="#000000")
        surface.pack(fill="both", expand=True)
        self.live_slot = surface
        idle = tk.Frame(surface, bg="#000000")
        idle.place(relx=.5, rely=.5, anchor="center")
        Pill(idle, "", None, kind="ghost", icon="tv", h=56, bg="#000000").pack()
        idle_text = label(idle, T("Kies een zender om te kijken") if entries else T("Geen zenders gevonden"), 12, MUTED, "#000000")
        idle_text.pack(pady=(S(12), 0))

        info = tk.Frame(top, bg=BG)
        info.pack(side="left", fill="both", expand=True, padx=(S(34), 0))
        label(info, T("NU LIVE"), 9, MUTED, BG, True).pack(anchor="w")
        badge_row = tk.Frame(info, bg=BG)
        badge_row.pack(anchor="w", pady=(S(10), 0))
        badge = Pill(badge_row, "LIVE", None, kind="live", h=22, px=9.5, radius=5, weight="bold")
        channel = label(badge_row, "", 11, SOFT)
        now = label(info, T("Kies een zender"), 24, TEXT, BG, True, justify="left")
        now.pack(anchor="w", pady=(S(8), 0))
        when = label(info, T("Klik op een zender hieronder, of zap met ↑ en ↓."), 10, MUTED, BG, justify="left")
        when.pack(anchor="w", pady=(S(4), 0))
        meter = tk.Canvas(info, bg=BG, height=S(14), width=S(340), highlightthickness=0)
        meter.pack(anchor="w", pady=(S(14), 0))
        upcoming = label(info, "", 10, MUTED, BG, justify="left")
        upcoming.pack(anchor="w", pady=(S(4), 0))
        actions = tk.Frame(info, bg=BG)
        actions.pack(anchor="w", pady=(S(18), 0))
        selected = {"item": None, "index": -1}
        shown = entries[:self.limit * 2]

        def fullscreen(_=None):
            if selected["item"] and self.session:
                self.open_player(self.session["item"], self.session["playlist"], fullscreen=True)

        def set_volume(value):
            self.set_volume(value)
            mute.update_pill(icon="volume")

        def toggle_mute():
            self.toggle_mute()
            mute.update_pill(icon="mute" if self.muted else "volume")
        mute = Pill(bar, "", toggle_mute, kind="quiet", icon="mute" if self.muted else "volume", h=34)
        mute.pack(side="left")
        Slider(bar, 110, self.volume, 100, command=set_volume, bg=SIDE).pack(side="left", padx=(S(4), 0))
        big = Pill(bar, "", fullscreen, kind="quiet", icon="expand", h=34)
        big.pack(side="right")
        idle.bind("<Double-Button-1>", fullscreen)
        surface.bind("<Configure>", lambda _: self.queue_place())

        def favorite():
            if selected["item"]:
                on = self.toggle(selected["item"])
                fav.update_pill(icon="heart_fill" if on else "heart")
        fav = Pill(actions, T("Favoriet"), favorite, kind="ghost", icon="heart", h=42, padx=18)
        fav.pack(side="left", padx=(0, S(10)))
        Pill(actions, T("TV-gids"), lambda: self.select("guide"), kind="ghost", icon="guide", h=42, padx=18).pack(side="left")
        big.set_enabled(False)
        fav.set_enabled(False)
        recovery = tk.Frame(info, bg=BG)
        connection_status = label(recovery, "", 10, ACCENT_SOFT, BG)
        connection_status.pack(side="left")
        retry_button = Pill(recovery, T("Nu opnieuw proberen"), lambda: self.retry_now(self.session),
                            kind="ghost", icon="refresh", h=34)

        def layout(width=None):
            if not frame.winfo_exists():
                return
            width = width or self.page_width()
            video_w = max(S(420), min(S(820), int((width - S(88)) * 0.56)))
            frame.configure(width=video_w, height=int(video_w * 9 / 16) + S(50))
            wrap = max(S(240), width - S(88) - video_w - S(40))
            for widget in (now, when, upcoming):
                widget.configure(wraplength=wrap)
            meter.configure(width=min(S(340), wrap))
        layout()
        self.live_layout = layout

        self.category_chips(pool, pady=(28, 16))
        lower = tk.Frame(self.content, bg=BG)
        lower.pack(fill="x", padx=S(44), pady=(0, S(34)))
        listing = tk.Frame(lower, bg=BG)
        listing.pack(side="left", fill="both", expand=True, anchor="n")
        guide = tk.Frame(lower, bg=PANEL, padx=S(20), pady=S(18))
        guide.pack(side="left", anchor="n", padx=(S(24), 0))
        label(guide, T("Nu en straks"), 13, TEXT, PANEL, True).pack(anchor="w")
        programs = tk.Frame(guide, bg=PANEL)
        programs.pack(fill="x", pady=(S(10), 0))
        label(programs, T("Kies een zender om de\nprogrammagids te zien."), 10, MUTED, PANEL, justify="left").pack(anchor="w")
        tk.Frame(guide, bg=PANEL, width=S(300), height=1).pack()

        rows = []
        first = tk.Frame(listing, bg=BG)
        first.pack(fill="x")
        later_rows = tk.Frame(listing, bg=BG)
        later_rows.pack(fill="x")

        def build_rows(upto):
            """Build channel rows up to `upto`: the first screenful at once, the rest in small deferred batches."""
            while len(rows) < min(upto, len(shown)) and later_rows.winfo_exists():
                index = len(rows)
                rows.append(self.channel_row(first if index < 14 else later_rows, index, shown[index],
                                             lambda i=index: choose(i)))
            if len(rows) < len(shown):
                self.defer(lambda: build_rows(len(rows) + 8))
        build_rows(14)
        if len(entries) > len(shown):
            Pill(listing, T('Meer zenders  ·  nog {}').format(number(len(entries) - len(shown))), self.more, kind="ghost").pack(anchor="w", pady=S(12))
        if not entries:
            label(listing, T("Geen zenders in deze selectie."), 11, MUTED).pack(anchor="w", pady=S(20))
        for index, item in enumerate(shown[:14]):
            if self.has_guide(item):
                self.fetch_guide(item, lambda r, i=index: rows[i].set_now(r) if rows[i].winfo_exists() else None)

        def draw_meter(current, moment):
            meter.delete("all")
            length = int(meter.cget("width")) - S(90)
            ratio = (moment - current["start"]) / max(1, current["end"] - current["start"])
            y = S(7)
            meter.create_line(S(2), y, length, y, width=S(4), fill=RAISED, capstyle="round")
            meter.create_line(S(2), y, S(2) + (length - S(2)) * ratio, y, width=S(4), fill=TEXT, capstyle="round")
            meter.create_text(length + S(12), y, text=minutes_left(current["end"] - moment), fill=SOFT, anchor="w", font=(FONT, 9))

        def fill_programs(rows_data):
            for child in programs.winfo_children():
                child.destroy()
            moment = time()
            current = current_program(rows_data, moment)
            later = [r for r in rows_data if r["start"] >= (current["end"] if current else moment)]
            if current:
                now.configure(text=current["title"] or T("Programma"))
                when.configure(text=f'{hhmm(current["start"])} – {hhmm(current["end"])}')
                draw_meter(current, moment)
            if later:
                upcoming.configure(text=T('Straks  {}  {}').format(hhmm(later[0]["start"]), later[0]["title"] or T("Programma")))
            for row in [r for r in rows_data if r["end"] > moment][:10]:
                active = row is current
                line = tk.Frame(programs, bg=PANEL)
                line.pack(fill="x", pady=S(4))
                label(line, hhmm(row["start"]) or "--:--", 10, ACCENT_SOFT if active else MUTED, PANEL, active,
                      width=6, anchor="w").pack(side="left", anchor="n")
                label(line, elide(row["title"] or T("Programma"), 10, S(230), active), 10, TEXT if active else SOFT,
                      PANEL, active).pack(side="left", anchor="n")
            if not programs.winfo_children():
                label(programs, T("Geen programma’s beschikbaar."), 10, MUTED, PANEL).pack(anchor="w")

        def choose(index):
            if not shown or not 0 <= index < len(shown):
                return
            item = shown[index]
            playing = bool(self.session and self.session["item"].get("id") == item["id"])
            if item is selected["item"] and playing:
                return
            build_rows(index + 1)
            if 0 <= selected["index"] < len(rows):
                rows[selected["index"]].mark(False)
            rows[index].mark(True)
            selected.update(item=item, index=index)
            badge.pack(side="left")
            channel.pack(side="left", padx=S(10))
            channel.configure(text=f"{index + 1}  ·  {elide(item['title'], 11, S(300))}")
            now.configure(text=str(item["title"]))
            when.configure(text=str(item.get("group") or T("Live TV")))
            meter.delete("all")
            upcoming.configure(text="")
            big.set_enabled(True)
            fav.set_enabled(True)
            fav.update_pill(icon="heart_fill" if item["id"] in self.favorites else "heart")
            if playing or self.play(item, shown):
                self.set_stage("slot", surface)
                idle_text.configure(text=T("Zender laden…"))
            else:
                idle_text.configure(text=T("Deze zender kan niet worden geopend."))

            def watch(session):
                if not recovery.winfo_exists():
                    return False
                active = session is not None and session["item"] is item
                message = self.reconnect_status(session) if active else ""
                if message:
                    if connection_status.cget("text") != message:
                        connection_status.configure(text=message)
                    if session.get("failed"):
                        if not retry_button.winfo_manager():
                            retry_button.pack(side="left", padx=(S(10), 0))
                    else:
                        retry_button.pack_forget()
                    if not recovery.winfo_manager():
                        recovery.pack(anchor="w", pady=(S(10), 0))
                else:
                    recovery.pack_forget()
                return True
            recovery.pack_forget()
            self.listeners["slot"] = watch
            for child in programs.winfo_children():
                child.destroy()
            if not self.has_guide(item):
                label(programs, T("Geen programmagegevens\nvoor deze bron."), 10, MUTED, PANEL, justify="left").pack(anchor="w")
                return
            label(programs, T("Programma’s laden…"), 10, MUTED, PANEL).pack(anchor="w")

            def show(rows_data):
                if rows[index].winfo_exists():
                    rows[index].set_now(rows_data)
                if selected["item"] is item and programs.winfo_exists():
                    fill_programs(rows_data)

            def failed(error):
                if selected["item"] is item and programs.winfo_exists():
                    for child in programs.winfo_children():
                        child.destroy()
                    label(programs, error_text(error), 10, MUTED, PANEL, wraplength=S(280), justify="left").pack(anchor="w")
            self.fetch_guide(item, show, failed)

        self.live_nav = lambda delta: choose(max(0, min(len(shown) - 1, selected["index"] + delta)) if selected["index"] >= 0 else 0)
        self.live_jump, self.live_items = choose, shown
        generation = self.generation
        if self.session and self.session["live"]:
            index = next((i for i, e in enumerate(shown) if e["id"] == self.session["item"].get("id")), None)
            if index is not None:
                self.root.after(60, lambda: generation == self.generation and choose(index))
            return
        last = self.preferences.get("last_channel")
        if not self.session and not self.autoplayed and self.preferences.get("autoplay_live", True) and last \
                and not SAFE_MODE:
            index = next((i for i, e in enumerate(shown) if e["id"] == last), None)
            if index is not None:
                self.root.after(300, lambda: generation == self.generation and choose(index))

    def channel_row(self, parent, index, item, command):
        row = tk.Frame(parent, bg=BG)
        row.pack(fill="x", pady=1)
        bar = tk.Frame(row, bg=BG, width=S(3))
        bar.pack(side="left", fill="y")
        inner = tk.Frame(row, bg=BG, padx=S(12), pady=S(7))
        inner.pack(side="left", fill="x", expand=True)
        label(inner, str(index + 1), 10, DIM, BG, True, width=3, anchor="e").pack(side="left")
        logo = tk.Label(inner, bg=BG, bd=0, image=ui.placeholder_photo(S(40), S(40), RAISED, 10))
        logo.pack(side="left", padx=(S(12), S(14)))
        texts = tk.Frame(inner, bg=BG)
        texts.pack(side="left", fill="x", expand=True)
        label(texts, elide(item["title"], 11, S(420), True), 11, TEXT, BG, True).pack(anchor="w")
        group = str(item.get("group") or T("Live TV"))
        sub = label(texts, elide(group, 9, S(420)), 9, MUTED)
        sub.pack(anchor="w")
        if item["id"] in self.favorites:
            label(inner, "♥", 12, ACCENT_SOFT, BG).pack(side="right", padx=S(6))
        state = {"selected": False, "hover": False}

        def paint():
            ui.set_bg(inner, RAISED if state["selected"] else PANEL if state["hover"] else BG)
            bar.configure(bg=ACCENT if state["selected"] else row.cget("bg"))

        def hover(flag):
            state["hover"] = flag
            paint()

        def set_now(rows_data):
            current = current_program(rows_data)
            if current and current["title"] and sub.winfo_exists():
                sub.configure(text=elide(T('Nu: {}').format(current['title']), 9, S(420)), fg=SOFT)
        row.mark = lambda flag: (state.update(selected=flag), paint())
        row.set_now = set_now
        cached = self.guide_cache.get(item.get("sid"))
        if cached:
            set_now(cached[1])
        ui.bind_hover(row, lambda: hover(True), lambda: hover(False))
        ui.bind_click(row, command)
        self.load_logo(logo, item, S(40))
        return row

    # ------------------------------------------------------------ tv guide

    def guide_view(self, pool, entries):
        archive = any(i.get("archive") for i in pool)
        self.page_header(T("TV-gids"), T("Wat er speelt, wat er komt en wat je kunt terugkijken.") if archive
                         else T("Wat er nu en straks op je zenders speelt."))
        if not pool or not self.source:
            box = tk.Frame(self.content, bg=BG)
            box.pack(fill="x", pady=S(50))
            Pill(box, "", None, kind="ghost", icon="guide", h=72).pack()
            label(box, T("Nog geen programmagids"), 17, TEXT, BG, True).pack(pady=(S(16), S(4)))
            label(box, T("De gids werkt met een Xtream Codes-provider. M3U-lijsten bevatten meestal geen gids."),
                  10, MUTED).pack()
            Pill(box, T("Provider koppelen"), self.configure_source, kind="primary", icon="wifi", h=42).pack(pady=S(18))
            return
        self.category_chips(pool, pady=(0, 16))
        with_guide = [i for i in entries if self.has_guide(i)]
        shown = with_guide[:self.limit]
        moment = time()
        midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        start = int(midnight + self.guide_day * 86400)
        end = start + 86400
        pps = 4.6 * ui.SCALE / 60
        row_h, head_h, left_w = S(62), S(42), S(250)
        total_w = int((end - start) * pps)
        height = head_h + row_h * len(shown)

        tools = tk.Frame(self.content, bg=BG)
        tools.pack(fill="x", padx=S(44), pady=(0, S(12)))
        days = [(-2, T("Eergisteren")), (-1, T("Gisteren"))] if archive else []
        days += [(0, T("Vandaag")), (1, T("Morgen"))]
        for offset, text in days:
            Pill(tools, text, lambda o=offset: (setattr(self, "guide_day", o), self.render()),
                 kind="chip_on" if offset == self.guide_day else "chip", h=34, px=11.5,
                 icon="refresh" if offset < 0 else None).pack(side="left", padx=(0, S(8)))
        wrap = tk.Frame(self.content, bg=BG)
        wrap.pack(fill="x", padx=S(44), pady=(0, S(30)))
        left = tk.Frame(wrap, bg=BG, width=left_w)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)
        timeline = tk.Canvas(wrap, bg=BG, height=height, highlightthickness=0, xscrollincrement=1)
        timeline.hscroll = True
        timeline.pack(side="left", fill="x", expand=True)
        timeline.configure(scrollregion=(0, 0, total_w, height))
        now_x = (moment - start) * pps

        def scroll_to(x):
            timeline.xview_moveto(max(0, x) / total_w)
        Pill(tools, "", lambda: self.glide(timeline, S(300)), kind="ghost", icon="next", h=34).pack(side="right")
        Pill(tools, "", lambda: self.glide(timeline, -S(300)), kind="ghost", icon="back", h=34).pack(side="right", padx=S(8))
        if self.guide_day == 0:
            Pill(tools, T("Nu"), lambda: scroll_to(now_x - S(160)), kind="chip", icon="clock", h=34, px=11.5).pack(side="right")
        if archive:
            label(tools, T("↺  = terugkijken"), 9, DIM, BG).pack(side="right", padx=S(14))

        tk.Frame(left, bg=BG, height=head_h).pack(fill="x")
        for t in range(start, end + 1, 1800):
            x = (t - start) * pps
            timeline.create_line(x, head_h - S(10), x, height, fill="#1c1c24")
            if self.guide_day != 0 or abs(x + S(24) - now_x) > S(44):
                timeline.create_text(x + S(8), head_h / 2, text=hhmm(t), fill=MUTED, anchor="w", font=(FONT, 9, "bold"))
        for index in range(len(shown) + 1):
            y = head_h + index * row_h
            timeline.create_line(0, y, total_w, y, fill="#1c1c24")

        def open_program(channel, program):
            self.program_sheet(channel, program, shown)

        def draw_row(index, channel, rows_data):
            if not timeline.winfo_exists():
                return
            timeline.delete(f"row{index}")
            y0 = head_h + index * row_h + S(5)
            y1 = y0 + row_h - S(10)
            drawn = 0
            for position, program in enumerate(rows_data):
                if program["end"] <= start or program["start"] >= end:
                    continue
                x0 = max(0, (program["start"] - start) * pps) + S(2)
                x1 = min(total_w, (program["end"] - start) * pps) - S(2)
                if x1 - x0 < S(10):
                    continue
                current = program["start"] <= moment < program["end"]
                past = program["end"] <= moment
                replay = past and self.archivable(channel, program)
                tag = f"p{index}_{position}"
                fill = "#2b2342" if current else ("#1b1a26" if replay else PANEL)
                ui.round_rect(timeline, x0, y0, x1, y1, S(10), fill=fill,
                              outline=ACCENT if current else ("#3a3354" if replay else ""),
                              width=S(1.5) if current else (1 if replay else 0), tags=(f"row{index}", tag, tag + "box"))
                room = int(x1 - x0 - S(22))
                recorded = self.recording_for(channel, program) is not None
                if recorded:
                    timeline.create_oval(x1 - S(16), y0 + S(9), x1 - S(8), y0 + S(17), fill=LIVE_RED, outline="",
                                         tags=(f"row{index}", tag))
                    room -= S(14)
                if room > S(24):
                    timeline.create_text(x0 + S(11), y0 + S(9), text=elide(program["title"] or T("Programma"), 10, room, current),
                                         fill=(SOFT if replay else MUTED) if past else TEXT, anchor="nw",
                                         font=(FONT, 10, "bold" if current else "normal"), tags=(f"row{index}", tag))
                    when = f'{hhmm(program["start"])} – {hhmm(program["end"])}'
                    timeline.create_text(x0 + S(11), y1 - S(8), text=("↺  " + when) if replay else when,
                                         fill=ACCENT_SOFT if current or replay else DIM, anchor="sw", font=(FONT, 8),
                                         tags=(f"row{index}", tag))
                hover_fill = "#352c52" if current else ("#272338" if replay else RAISED)
                clickable = True
                timeline.tag_bind(tag, "<Enter>", lambda _, t=tag, h=hover_fill, c=clickable: (
                    timeline.itemconfigure(t + "box", fill=h), timeline.configure(cursor="hand2" if c else "")))
                timeline.tag_bind(tag, "<Leave>", lambda _, t=tag, f=fill: (
                    timeline.itemconfigure(t + "box", fill=f), timeline.configure(cursor="")))
                timeline.tag_bind(tag, "<ButtonRelease-1>", lambda _, c=channel, p=program: open_program(c, p))
                drawn += 1
            if not drawn:
                timeline.create_text(S(12), (y0 + y1) / 2, text=T("Geen programma’s op deze dag"), fill=DIM, anchor="w",
                                     font=(FONT, 9), tags=f"row{index}")
            timeline.tag_raise("now")

        def no_guide(index):
            if timeline.winfo_exists():
                timeline.itemconfigure(f"row{index}", text=T("Geen gidsgegevens"))

        for index, item in enumerate(shown):
            row = tk.Frame(left, bg=BG, height=row_h)
            row.pack(fill="x")
            row.pack_propagate(False)
            inner = tk.Frame(row, bg=BG)
            inner.place(x=0, rely=.5, anchor="w")
            label(inner, str(index + 1), 9, DIM, BG, True, width=3, anchor="e").pack(side="left")
            logo = tk.Label(inner, bg=BG, bd=0, image=ui.placeholder_photo(S(36), S(36), RAISED, 9))
            logo.pack(side="left", padx=(S(10), S(10)))
            names = tk.Frame(inner, bg=BG)
            names.pack(side="left")
            label(names, elide(item["title"], 10, left_w - S(100), True), 10, TEXT, BG, True).pack(anchor="w")
            if item.get("archive"):
                label(names, T("↺ terugkijken"), 8, ACCENT_SOFT, BG).pack(anchor="w")
            ui.bind_hover(row, lambda r=row: ui.set_bg(r, PANEL), lambda r=row: ui.set_bg(r, BG))
            ui.bind_click(row, lambda i=item: self.open_player(i, shown))
            self.load_logo(logo, item, S(36))
            y0 = head_h + index * row_h + S(5)
            timeline.create_text(S(12), y0 + row_h / 2 - S(5), text=T("Gids laden…"), fill=DIM, anchor="w",
                                 font=(FONT, 9), tags=f"row{index}")
            self.fetch_guide(item, lambda rows_data, i=index, it=item: draw_row(i, it, rows_data),
                             lambda _, i=index: no_guide(i), full=bool(item.get("archive")) or self.guide_day != 0)
        if not shown:
            label(self.content, T("Geen zenders met gidsgegevens in deze selectie."), 11, MUTED).pack(anchor="w", padx=S(44))
        if self.guide_day == 0:
            timeline.create_line(now_x, head_h - S(6), now_x, height, fill=LIVE_RED, width=S(2), tags="now")
            ui.round_rect(timeline, now_x - S(24), S(4), now_x + S(24), S(24), S(9), fill=LIVE_RED, outline="", tags="now")
            timeline.create_text(now_x, S(14), text=hhmm(moment) or "NU", fill="#ffffff", font=(FONT, 8, "bold"), tags="now")
            timeline.after(80, lambda: timeline.winfo_exists() and scroll_to(now_x - S(160)))
        elif self.guide_day < 0:
            timeline.after(80, lambda: timeline.winfo_exists() and scroll_to(18 * 3600 * pps))
        if len(with_guide) > len(shown):
            Pill(self.content, T('Meer zenders  ·  nog {}').format(number(len(with_guide) - len(shown))), self.more,
                 kind="ghost").pack(anchor="w", padx=S(44), pady=(0, S(30)))

    # ------------------------------------------------------------ downloads + settings

    def downloaded_file(self, item_id):
        for entry in self.downloaded:
            if entry.get("id") == item_id and entry.get("file") and Path(entry["file"]).is_file():
                return entry["file"]
        return None

    def save_downloads(self):
        try:
            data.write_json(data.STATE.with_name("downloads.json"), data.seal(self.downloaded, self.source))
        except OSError as error:
            self.toast(elide(error_text(error), 10, S(480), True), "close")

    def purge_downloads(self):
        """Remove downloads that passed their keep-until date, and entries whose file is gone."""
        days = int(self.preferences.get("download_days", 30) or 0)
        now = time()
        kept, changed = [], False
        for entry in self.downloaded:
            path = Path(entry.get("file", ""))
            expired = days and entry.get("saved") and now - entry["saved"] > days * 86400
            if expired:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
            if expired or not path.is_file():
                changed = True
                continue
            kept.append(entry)
        if changed:
            self.downloaded = kept
            self.save_downloads()

    def delete_download(self, entry):
        try:
            Path(entry["file"]).unlink(missing_ok=True)
        except OSError as error:
            self.toast(elide(error_text(error), 10, S(480), True), "close")
            return
        self.downloaded = [e for e in self.downloaded if e is not entry]
        self.save_downloads()
        self.toast(T("Download verwijderd"), "trash")
        if self.tab == "downloads":
            self.render()

    def download(self, item, quiet=False):
        key = item["id"]
        if key in self.download_jobs:
            self.toast(T("Deze download is al bezig"), "download")
            return
        if self.downloaded_file(key):
            if not quiet:
                self.toast(T("Staat al op je pc · te vinden bij Downloads"), "check")
            return
        url = item.get("url", "")
        extension = Path(urlsplit(url).path).suffix.lower()
        if extension not in (".mp4", ".mkv", ".avi", ".webm", ".mov", ".m4v", ".ts"):
            self.toast(T("Deze titel kan niet gedownload worden"), "close")
            return
        folder = Path(self.preferences.get("download_folder", data.STATE.parent / "Downloads"))
        title = f"{item['series']} - {item['title']}" if item.get("series") else str(item["title"])
        name = re.sub(r'[^\w -]', "_", title)[:90].strip() or "Zono"
        path = folder / f"{name}-{uuid4().hex[:6]}{extension}"
        job = {"item": item, "title": title, "path": path, "done": 0, "total": 0, "started": None,
               "cancel": threading.Event(), "speed": 0.0}
        self.download_jobs[key] = job
        if not quiet:
            self.toast(T("Toegevoegd aan Downloads"), "download")

        def progress(done, total):
            if job["started"] is None:
                job["started"] = monotonic()
            job["done"], job["total"] = done, total
            elapsed = monotonic() - job["started"]
            job["speed"] = done / elapsed if elapsed > 0.5 else 0.0

        def finished(_):
            self.download_jobs.pop(key, None)
            size = path.stat().st_size if path.exists() else 0
            entry = dict(item, file=str(path), saved=time(), size=size, title=item["title"])
            self.downloaded = [e for e in self.downloaded if e.get("id") != key] + [entry]
            self.save_downloads()
            self.toast(T('Klaar: {}').format(elide(title, 10, S(300), True)), "check")
            if self.tab == "downloads":
                self.render()

        def failed(error):
            self.download_jobs.pop(key, None)
            if isinstance(error, data.Cancelled):
                self.toast(T("Download geannuleerd"), "close")
            else:
                self.toast(T('Download mislukt: {}').format(elide(error_text(error), 10, S(380), True)), "close")
            if self.tab == "downloads":
                self.render()
        job["future"] = self.run(lambda: data.download(url, path, progress, job["cancel"]), finished, failed,
                                 executor=self.download_workers)

    def cancel_download(self, key):
        job = self.download_jobs.get(key)
        if not job:
            return
        job["cancel"].set()
        if job.get("future") and job["future"].cancel():
            self.download_jobs.pop(key, None)
            self.toast(T("Download geannuleerd"), "close")
            if self.tab == "downloads":
                self.render()

    @staticmethod
    def size_text(size):
        if size >= 1024 ** 3:
            return T('{:.1f} GB').format(size / 1024 ** 3).replace(".", ",")
        return T('{} MB').format(max(1, round(size / 1024 ** 2)))

    def downloads_view(self):
        folder = self.preferences.get("download_folder", str(data.STATE.parent / "Downloads"))
        days = int(self.preferences.get("download_days", 30) or 0)
        total = sum(int(e.get("size") or 0) for e in self.downloaded)
        summary = T('{} titels op deze pc  ·  {}').format(len(self.downloaded), self.size_text(total)) if self.downloaded else \
            T("Download films en afleveringen om ze zonder internet te bekijken, bijvoorbeeld op het vliegtuig.")
        self.page_header(T("Downloads"), summary)
        area = tk.Frame(self.content, bg=BG)
        area.pack(fill="x", padx=S(44))
        tools = tk.Frame(area, bg=BG)
        tools.pack(fill="x", pady=(0, S(6)))
        Pill(tools, T("Map wijzigen"), self.change_folder, kind="ghost", icon="folder").pack(side="left")
        label(tools, elide(folder, 9, S(520)), 9, DIM, BG).pack(side="left", padx=S(12))
        keep = tk.Frame(area, bg=BG)
        keep.pack(fill="x", pady=(S(4), S(18)))
        label(keep, T("Automatisch verwijderen na"), 10, SOFT, BG).pack(side="left", padx=(0, S(12)))
        for value, text in ((7, T("7 dagen")), (14, T("14 dagen")), (30, T("30 dagen")), (0, T("Nooit"))):
            Pill(keep, text, lambda v=value: (self.set_pref("download_days", v), self.render()),
                 kind="chip_on" if value == days else "chip", h=32, px=11).pack(side="left", padx=(0, S(8)))

        active = [r for r in self.recordings if r.get("status") in ("planned", "recording")]
        if active:
            label(area, T("Opnames"), 14, TEXT, BG, True).pack(anchor="w", pady=(S(8), S(8)))
            for entry in sorted(active, key=lambda r: r["start"]):
                row = tk.Frame(area, bg=PANEL, padx=S(16), pady=S(12))
                row.pack(fill="x", pady=(0, S(6)))
                recording = entry["status"] == "recording"
                Pill(row, "REC" if recording else "", None, kind="live" if recording else "ghost",
                     icon=None if recording else "record", h=26 if recording else 34, px=9.5, radius=6 if recording else None,
                     weight="bold").pack(side="left")
                texts = tk.Frame(row, bg=PANEL)
                texts.pack(side="left", padx=S(14))
                label(texts, elide(entry["title"], 11, S(520), True), 11, TEXT, PANEL, True).pack(anchor="w")
                day = datetime.fromtimestamp(entry["start"])
                when = T("vandaag") if day.date() == datetime.now().date() else day.strftime("%d/%m")
                state_text = T("Wordt nu opgenomen") if recording else T('Gepland {}').format(when)
                label(texts, f"{entry['channel']}  ·  {hhmm(entry['start'])} – {hhmm(entry['end'])}  ·  {state_text}",
                      9, MUTED, PANEL).pack(anchor="w")
                Pill(row, T("Stoppen") if recording else T("Annuleren"), lambda e=entry: self.cancel_recording(e),
                     kind="ghost", icon="close", h=34, padx=12).pack(side="right")
        if self.series_rules:
            label(area, T("Serie-opnames"), 14, TEXT, BG, True).pack(anchor="w", pady=(S(8), S(8)))
            for rule in list(self.series_rules):
                row = tk.Frame(area, bg=PANEL, padx=S(16), pady=S(12))
                row.pack(fill="x", pady=(0, S(6)))
                texts = tk.Frame(row, bg=PANEL)
                texts.pack(side="left")
                label(texts, elide(rule["title"], 11, S(520), True), 11, TEXT, PANEL, True).pack(anchor="w")
                label(texts, T("Elke aflevering op {}").format(rule.get("channel", "")), 9, MUTED, PANEL).pack(anchor="w")

                def stop(rule=rule):
                    self.series_rules.remove(rule)
                    self.save_reminders()
                    self.toast(T("Serie-opname gestopt"), "close")
                    self.render()
                Pill(row, T("Stoppen"), stop, kind="ghost", icon="close", h=34, padx=12).pack(side="right")
        if self.download_jobs:
            label(area, T("Bezig"), 14, TEXT, BG, True).pack(anchor="w", pady=(S(8), S(8)))
            bars = []
            for key, job in list(self.download_jobs.items()):
                row = tk.Frame(area, bg=PANEL, padx=S(16), pady=S(12))
                row.pack(fill="x", pady=(0, S(6)))
                top = tk.Frame(row, bg=PANEL)
                top.pack(fill="x")
                label(top, elide(job["title"], 11, S(560), True), 11, TEXT, PANEL, True).pack(side="left")
                Pill(top, "", lambda k=key: self.cancel_download(k), kind="ghost", icon="close", h=32).pack(side="right")
                meter = tk.Canvas(row, bg=PANEL, height=S(8), highlightthickness=0)
                meter.pack(fill="x", pady=(S(8), S(4)))
                info = label(row, T("Wachten…"), 9, MUTED, PANEL)
                info.pack(anchor="w")
                bars.append((job, meter, info))

            def refresh():
                if not bars or not bars[0][1].winfo_exists():
                    return
                for job, meter, info in bars:
                    width = max(1, meter.winfo_width())
                    meter.delete("all")
                    meter.create_line(S(4), S(4), width - S(4), S(4), width=S(6), fill=RAISED, capstyle="round")
                    if job["total"]:
                        ratio = job["done"] / job["total"]
                        meter.create_line(S(4), S(4), S(4) + (width - S(8)) * ratio, S(4), width=S(6), fill=ACCENT_SOFT,
                                          capstyle="round")
                        left = (job["total"] - job["done"]) / job["speed"] if job["speed"] else 0
                        text = T("{}%  ·  {} van {}").format(round(ratio * 100), self.size_text(job['done']), self.size_text(job['total']))
                        if job["speed"]:
                            text += T('  ·  {:.1f} MB/s').format(job['speed'] / 1024 ** 2).replace(".", ",")
                            text += T('  ·  nog {} min').format(max(1, round(left / 60)))
                        info.configure(text=text)
                    elif job["done"]:
                        info.configure(text=T('{} binnen').format(self.size_text(job['done'])))
                if self.download_jobs:
                    bars[0][1].after(500, refresh)
                else:
                    self.render()
            refresh()

        if not self.downloaded and not self.download_jobs and not active:
            box = tk.Frame(area, bg=BG)
            box.pack(fill="x", pady=S(50))
            Pill(box, "", None, kind="ghost", icon="download", h=72).pack()
            label(box, T("Nog geen downloads"), 17, TEXT, BG, True).pack(pady=(S(16), S(4)))
            label(box, T("Open een film en kies Download, of kies bij een serie ‘Seizoen downloaden’."), 10, MUTED).pack()
            return
        if self.downloaded:
            label(area, T("Op deze pc"), 14, TEXT, BG, True).pack(anchor="w", pady=(S(14), S(8)))
        for entry in sorted(self.downloaded, key=lambda e: -(e.get("saved") or 0)):
            row = tk.Frame(area, bg=BG, padx=S(12), pady=S(8))
            row.pack(fill="x", pady=1)
            thumb = tk.Label(row, bg=BG, bd=0, image=ui.placeholder_photo(S(40), S(58), RAISED, 6))
            thumb.pack(side="left")
            self.load_thumb(thumb, entry, (S(40), S(58)))
            texts = tk.Frame(row, bg=BG)
            texts.pack(side="left", fill="x", expand=True, padx=S(14))
            title = f"{entry['series']} · {entry['title']}" if entry.get("series") else entry["title"]
            label(texts, elide(title, 11, S(560), True), 11, TEXT, BG, True).pack(anchor="w")
            details = [self.size_text(int(entry.get("size") or 0))] if entry.get("size") else []
            if days and entry.get("saved"):
                left = max(0, days - int((time() - entry["saved"]) / 86400))
                details.append((T('nog {} dagen beschikbaar') if left != 1 else T('nog 1 dag beschikbaar')).format(left))
            details.append(T("speelt offline"))
            label(texts, "  ·  ".join(details), 9, MUTED, BG).pack(anchor="w")
            Pill(row, "", lambda e=entry: self.delete_download(e), kind="ghost", icon="trash", h=36).pack(side="right")
            Pill(row, "", lambda e=entry: self.open_player(e), kind="primary", icon="play", h=36).pack(side="right", padx=S(8))
            ui.bind_hover(row, lambda r=row: ui.set_bg(r, PANEL), lambda r=row: ui.set_bg(r, BG))
            ui.bind_click(row, lambda e=entry: self.open_player(e))

    def change_folder(self):
        folder = filedialog.askdirectory(parent=self.root)
        if folder:
            self.update_preferences(dict(self.preferences, download_folder=folder))
            self.render()

    def update_preferences(self, preferences):
        try:
            data.write_json(data.STATE.with_name("preferences.json"), preferences)
        except OSError as error:
            messagebox.showerror("Zono", error_text(error), parent=self.root)
            return False
        self.preferences = preferences
        return True

    def remember_preference(self, key, value):
        if self.preferences.get(key) == value:
            return
        self.preferences = dict(self.preferences, **{key: value})
        try:
            data.write_json(data.STATE.with_name("preferences.json"), self.preferences)
        except OSError:
            pass

    def panel(self, parent, title, subtitle=None):
        box = tk.Frame(parent, bg=PANEL, padx=S(26), pady=S(22))
        box.pack(fill="x", pady=(0, S(16)))
        label(box, title, 14, TEXT, PANEL, True).pack(anchor="w")
        if subtitle:
            label(box, subtitle, 10, MUTED, PANEL).pack(anchor="w", pady=(2, 0))
        return box

    def set_pref(self, key, value, note=T("Opgeslagen")):
        self.remember_preference(key, value)
        if note:
            self.toast(note)

    def choice_row(self, parent, title, options, current, key, bg=PANEL, note=T("Opgeslagen"), after=None):
        label(parent, title, 10, SOFT, bg).pack(anchor="w", pady=(S(18), S(8)))
        row = tk.Frame(parent, bg=bg)
        row.pack(anchor="w")
        pills = {}

        def pick(value):
            for option, pill in pills.items():
                pill.update_pill(kind="chip_on" if option == value else "chip")
            self.set_pref(key, value, note)
            if after:
                after(value)
        for value, text in options:
            pills[value] = Pill(row, text, lambda v=value: pick(v), kind="chip_on" if value == current else "chip",
                                h=34, px=11.5)
            pills[value].pack(side="left", padx=(0, S(8)))

    def language_row(self, parent, bg=PANEL):
        """Nederlands, Français, English, Deutsch: for the whole app (all profiles). Zono restarts in the new language."""
        label(parent, T("Taal"), 10, SOFT, bg).pack(anchor="w", pady=(S(18), S(8)))
        row = tk.Frame(parent, bg=bg)
        row.pack(anchor="w")

        def pick(code):
            if code == i18n.CODE:
                return
            try:
                i18n.save_language(code)
            except OSError as error:
                self.toast(error_text(error), "close")
                return
            if self.recorders or self.download_jobs:
                self.toast(T("De nieuwe taal komt er bij de volgende start van Zono"), "check")
                return
            global RESTART
            RESTART = True
            self.toast(T("Zono herstart in de nieuwe taal…"), "refresh")
            self.root.after(700, self.close)
        for code, name in i18n.LANGUAGES.items():
            Pill(row, name, lambda c=code: pick(c), kind="chip_on" if code == i18n.CODE else "chip",
                 h=34, px=11.5).pack(side="left", padx=(0, S(8)))

    def switch_row(self, parent, title, text, key, default=True, bg=PANEL, after=None):
        row = tk.Frame(parent, bg=bg)
        row.pack(anchor="w", fill="x", pady=(S(18), 0))

        def changed(value):
            self.set_pref(key, value)
            if after:
                after(value)
        Switch(row, self.preferences.get(key, default), changed).pack(side="left", anchor="n")
        texts = tk.Frame(row, bg=bg)
        texts.pack(side="left", padx=S(14))
        label(texts, title, 10, TEXT, bg, True).pack(anchor="w")
        label(texts, text, 9, MUTED, bg, wraplength=S(620), justify="left").pack(anchor="w")

    def settings_view(self):
        kids = bool(self.profile and self.profile.get("kids"))
        self.page_header(T("Instellingen"), T("Wijzigingen worden meteen bewaard."))
        area = tk.Frame(self.content, bg=BG)
        area.pack(fill="x", padx=S(44))

        profile = self.panel(area, T("Profiel"))
        row = tk.Frame(profile, bg=PANEL)
        row.pack(anchor="w", fill="x", pady=(S(14), 0))
        if self.profile:
            tk.Label(row, image=ui.avatar_photo(self.profile.get("color", 0), S(56), kids), bg=PANEL).pack(side="left")
            texts = tk.Frame(row, bg=PANEL)
            texts.pack(side="left", padx=S(16))
            label(texts, self.profile.get("name", ""), 13, TEXT, PANEL, True).pack(anchor="w")
            label(texts, (T("Kinderprofiel") if kids else T("Profiel")) + (T("  ·  beveiligd met pincode") if self.profile.get("pin") else ""),
                  9, MUTED, PANEL).pack(anchor="w")
        buttons = tk.Frame(row, bg=PANEL)
        buttons.pack(side="right")
        Pill(buttons, T("Profiel wisselen"), lambda: self.show_profiles(), kind="ghost", icon="swap", h=40, padx=16).pack(side="left")
        if not kids:
            Pill(buttons, T("Profielen beheren"), lambda: self.show_profiles(True), kind="ghost", icon="pencil",
                 h=40, padx=16).pack(side="left", padx=(S(10), 0))

        general = self.panel(area, T("Algemeen"))
        self.language_row(general)
        views = ("home", "live", "guide", "movie", "series")
        startup = self.preferences.get("startup", "home")
        self.choice_row(general, T("Startscherm"), [(v, TABS[v]) for v in views], startup if startup in views else "home", "startup")
        self.choice_row(general, T("Uitgelichte titels op Ontdekken wisselen"), [(0, T("Uit")), (5, T("5 sec")), (7, T("7 sec")), (10, T("10 sec"))],
                        self.preferences.get("slide_seconds", 7), "slide_seconds")

        playback = self.panel(area, T("Afspelen||instellingen"))
        label(playback, T("Standaardvolume"), 10, SOFT, PANEL).pack(anchor="w", pady=(S(18), S(6)))
        volume_row = tk.Frame(playback, bg=PANEL)
        volume_row.pack(anchor="w")
        tk.Label(volume_row, image=ui.pill_photo(icon="volume", kind="quiet", h=28, hover=False, disabled=False),
                 bg=PANEL).pack(side="left")
        value = label(volume_row, f"{self.volume}%", 10, MUTED, PANEL, width=5)

        def volume_done(level):
            self.set_volume(level)
            self.set_pref("volume", int(level))
        Slider(volume_row, 280, self.preferences.get("volume", 75), 100,
               command=lambda v: value.configure(text=f"{int(v)}%"), release=volume_done).pack(side="left", padx=S(8))
        value.pack(side="left")
        self.choice_row(playback, T("Buffer (hoeveel video vooraf geladen wordt)"),
                        [(1000, T("Snel  ·  1 sec")), (3000, T("Normaal  ·  3 sec")), (8000, T("Stabiel  ·  8 sec"))],
                        int(self.preferences.get("buffer_ms", 3000)), "buffer_ms",
                        note=T("Opgeslagen · geldt vanaf de volgende stream"))
        label(playback, T("Hapert je stream? Kies Stabiel. Zappen gaat dan iets trager."), 9, MUTED, PANEL).pack(anchor="w", pady=(S(6), 0))
        self.switch_row(playback, T("Hardwareversnelling"), T("Gebruikt je grafische kaart voor vloeiender beeld. Zet uit als je beeldfouten ziet."),
                        "hw_decode")
        self.switch_row(playback, T("Automatisch opnieuw verbinden"), T("Probeert tot 3 keer opnieuw als een stream wegvalt."), "reconnect")
        self.switch_row(playback, T("Volgende aflevering automatisch afspelen"),
                        T("Tijdens de aftiteling telt Zono af en start daarna de volgende aflevering, zoals bij Netflix."),
                        "autonext")
        self.switch_row(playback, T("Knop ‘Intro overslaan’"), T("In de eerste minuten van een aflevering: één klik spoelt de "
                        "intro door (ongeveer anderhalve minuut)."), "intro_button")
        if SAFE_MODE:
            notice = tk.Frame(playback, bg="#2a1f12", padx=S(14), pady=S(10))
            notice.pack(anchor="w", fill="x", pady=(S(18), 0))
            label(notice, T("Veilige start: Zono werd vorige keer niet goed afgesloten, daarom staat live pauzeren even uit."),
                  10, "#ffd9a8", "#2a1f12").pack(side="left")
            Pill(notice, T("Weer aanzetten"), self.leave_safe_mode, kind="primary", h=34, padx=12).pack(side="right")
        self.choice_row(playback, T("Live tv pauzeren en terugspoelen · experimenteel (Zono bewaart de laatste minuten op je pc)"),
                        [(0, T("Uit")), (15, T("15 min")), (30, T("30 min")), (60, T("60 min"))], self.buffer_minutes(),
                        "live_buffer_min_v2", note=T("Geldt vanaf de volgende zender die je opent"))
        label(playback, T("Gebruikt tijdelijk schijfruimte: ongeveer 1 tot 4 GB per uur, afhankelijk van de zender. "
                        "Wordt automatisch gewist."), 9, MUTED, PANEL).pack(anchor="w", pady=(S(6), 0))
        self.switch_row(playback, T("Laatste zender automatisch afspelen"), T("Live TV start bij het openen met de zender die je het laatst keek."),
                        "autoplay_live")
        self.switch_row(playback, T("4K-zenders eerst"),
                        T("In Live TV en de gids staan de 4K-versies van je zenders bovenaan."), "uhd_first",
                        after=lambda _: self.set_library(self.raw_library))
        self.switch_row(playback, T("Beeld-in-beeld als je Zono minimaliseert"),
                        T("Het beeld speelt verder in een klein venster dat bovenop je andere programma's blijft."), "auto_pip")

        personal = self.panel(area, T("Ontdekken en landen"))
        label(personal, T("Kies zelf wat Ontdekken toont en in welke volgorde, en welke landen eerst komen."), 10, MUTED,
              PANEL).pack(anchor="w", pady=(S(4), S(12)))
        chosen = self.preferred_countries()
        tools = tk.Frame(personal, bg=PANEL)
        tools.pack(anchor="w")
        Pill(tools, T("Ontdekken aanpassen"), self.edit_home, kind="ghost", icon="pencil", h=40, padx=16).pack(side="left")
        Pill(tools, T("Zenders beheren"), self.manage_channels, kind="ghost", icon="eye", h=40, padx=16).pack(side="left", padx=(S(10), 0))
        Pill(tools, T("Landen en talen") + (f"  ·  {', '.join(countries.name(c).split(' /')[0] for c in chosen[:3])}" if chosen else ""),
             self.edit_countries, kind="ghost", icon="live", h=40, padx=16).pack(side="left", padx=S(10))

        guide = self.panel(area, T("TV-gids"))
        self.choice_row(guide, T("Tijdcorrectie (als de gids niet gelijk loopt met de zender)"),
                        [(-2, T("−2 uur")), (-1, T("−1 uur")), (0, T("Geen")), (1, T("+1 uur")), (2, T("+2 uur"))],
                        self.preferences.get("epg_offset", 0), "epg_offset", after=lambda _: self.guide_cache.clear())

        if not kids:
            content = self.panel(area, T("Inhoud"), T("Verberg categorieën en titels die een van deze woorden bevatten (gescheiden door komma's)."))
            words = tk.StringVar(value=self.preferences.get("hidden_words", ""))
            entry = self.field(content, T("Verborgen woorden"), words)

            def store_words(_=None):
                if words.get().strip() != self.preferences.get("hidden_words", ""):
                    self.set_pref("hidden_words", words.get().strip(), T("Opgeslagen · filter toegepast"))
                    self.set_library(self.state.get("library", []))
            entry.bind("<Return>", store_words)
            entry.bind("<FocusOut>", store_words, add="+")
            label(content, T("Bijvoorbeeld: adult, xxx, sport"), 9, DIM, PANEL).pack(anchor="w", pady=(S(6), 0))

            if self.source:
                summary = T('Xtream Codes  ·  {}').format(urlsplit(self.source.get('server', '')).hostname or self.source.get('server', ''))
                if self.state.get("protected") or data.needs_protection(self.state):
                    summary += T("  ·  wachtwoord versleuteld opgeslagen")
            elif self.library:
                summary = T('M3U-afspeellijst  ·  {} titels').format(number(len(self.library)))
            else:
                summary = T("Nog geen provider gekoppeld.")
            provider = self.panel(area, T("Bronnen"), summary)
            buttons = tk.Frame(provider, bg=PANEL)
            buttons.pack(anchor="w", pady=(S(16), 0))
            if not self.source and not self.raw_library and len(data.profile_sources(self.profile)) == 1:
                Pill(buttons, T("Bron koppelen"), self.configure_source, kind="primary", icon="wifi", h=40).pack(side="left")
            else:
                Pill(buttons, T("Bronnen beheren"), self.show_sources, kind="ghost", icon="wifi", h=40).pack(side="left")
            if self.source:
                Pill(buttons, T("Bibliotheek vernieuwen"), lambda: self.refresh_library(False), kind="ghost", icon="refresh",
                     h=40).pack(side="left", padx=S(10))

        if not kids:
            extra = self.panel(area, T("Castfoto's en trailers (optioneel)"),
                               T("Met een gratis sleutel van themoviedb.org toont Zono foto's van acteurs, trailers en betere aanraders."))
            key_var = tk.StringVar(value=self.preferences.get("tmdb_key", ""))
            self.field(extra, T("TMDB API-sleutel (v3)"), key_var, True)
            buttons = tk.Frame(extra, bg=PANEL)
            buttons.pack(anchor="w", pady=(S(12), 0))
            result = label(buttons, "", 9, MUTED, PANEL)

            def save_key():
                key = key_var.get().strip()
                if not key:
                    self.set_pref("tmdb_key", "", T("Sleutel verwijderd"))
                    return
                result.configure(text=T("Controleren…"), fg=MUTED)

                def ok(_):
                    self.tmdb_cache.clear()
                    self.set_pref("tmdb_key", key, T("Sleutel bewaard · castfoto's staan aan"))
                    if result.winfo_exists():
                        result.configure(text=T("✓ Sleutel werkt"), fg=ACCENT_SOFT)

                def bad(_):
                    if result.winfo_exists():
                        result.configure(text=T("Deze sleutel werkt niet. Kopieer de ‘API Key (v3)’."), fg="#fda4af")
                self.run(lambda: tmdb.check_key(key), ok, bad)
            Pill(buttons, T("Opslaan"), save_key, kind="ghost", icon="check", h=38, padx=16).pack(side="left")
            Pill(buttons, T("Gratis sleutel aanvragen"), lambda: webbrowser.open("https://www.themoviedb.org/settings/api"),
                 kind="quiet", icon="next", h=38, padx=14).pack(side="left", padx=S(10))
            result.pack(side="left", padx=S(8))

        if not kids:
            subs = self.panel(area, T("Ondertitels zoeken (optioneel)"),
                              T("Met een gratis sleutel van opensubtitles.com zoekt Zono in de speler ondertitels voor films en "
                                "afleveringen. Zonder account kan je er ongeveer 5 per dag downloaden."))
            subs_var = tk.StringVar(value=self.preferences.get("opensubtitles_key", ""))
            self.field(subs, T("OpenSubtitles API-sleutel"), subs_var, True)
            languages = [("nl", "Nederlands"), ("fr", "Français"), ("en", "English"), ("de", "Deutsch")]
            self.choice_row(subs, T("Taal van de ondertitels"), languages,
                            self.preferences.get("subtitle_language", i18n.CODE), "subtitle_language")
            row = tk.Frame(subs, bg=PANEL)
            row.pack(anchor="w", pady=(S(12), 0))

            def save_subs_key():
                value = subs_var.get().strip()
                self.set_pref("opensubtitles_key", value, T("Sleutel bewaard") if value else T("Sleutel verwijderd"))
            Pill(row, T("Opslaan"), save_subs_key, kind="ghost", icon="check", h=38, padx=16).pack(side="left")
            Pill(row, T("Gratis sleutel aanvragen"),
                 lambda: webbrowser.open("https://www.opensubtitles.com/en/consumers"),
                 kind="quiet", icon="next", h=38, padx=14).pack(side="left", padx=S(10))

        linked = self.panel(area, T("Je andere toestellen"))
        if data.active_source(self.profile or {}) != data.PRIMARY_SOURCE:
            label(linked, T("Synchronisatie met andere toestellen is alleen beschikbaar voor de oorspronkelijke bron."),
                  10, MUTED, PANEL, wraplength=S(620), justify="left").pack(anchor="w", pady=(S(10), 0))
        else:
            self.switch_row(linked, T("Verder kijken op al je toestellen"),
                            T("Waar je was, je favorieten en je laatste zender, op je pc, LG en Android TV met hetzelfde "
                              "abonnement. Versleuteld: zono.be kan het niet lezen."),
                            "sync", True, after=lambda on: self.sync_now() if on else None)
            code_var = tk.StringVar(value=self.preferences.get("sync_code", ""))
            self.field(linked, T("Koppelcode (leeg: automatisch via je abonnement)"), code_var, False)
            label(linked, T("Deel je je abonnement met anderen, of gebruik je een afspeellijst? Maak dan een koppelcode en vul "
                            "dezelfde code in op je tv (Instellingen › Koppelcode)."), 9, MUTED, PANEL, wraplength=S(640),
                  justify="left").pack(anchor="w", pady=(S(6), 0))
            row = tk.Frame(linked, bg=PANEL)
            row.pack(anchor="w", pady=(S(12), 0))

            def save_code(value=None):
                value = (code_var.get() if value is None else value).upper()
                clean = "".join(ch for ch in value if ch.isalnum())
                if clean and len(clean) != 16:
                    self.toast(T("Een koppelcode heeft 16 tekens."), "close")
                    return
                code = "-".join(clean[i:i + 4] for i in range(0, 16, 4)) if clean else ""
                code_var.set(code)
                self.set_pref("sync_code", code, T("Koppelcode bewaard") if code else T("Weer automatisch gekoppeld"))
                self.sync_now()
            Pill(row, T("Opslaan"), save_code, kind="ghost", icon="check", h=38, padx=16).pack(side="left")
            Pill(row, T("Nieuwe koppelcode"), lambda: save_code(sync.new_link_code()), kind="quiet", icon="refresh", h=38,
                 padx=14).pack(side="left", padx=S(10))

        updates = self.panel(area, T("Updates"))
        if STORE:
            label(updates, T("Je hebt Zono uit de Microsoft Store: de Store houdt Zono automatisch bij."), 10, MUTED, PANEL,
                  wraplength=S(600), justify="left").pack(anchor="w", pady=(S(10), 0))
            Pill(updates, T("Openen in de Microsoft Store"), lambda: webbrowser.open(STORE_PAGE), kind="ghost",
                 icon="refresh", h=40, padx=16).pack(anchor="w", pady=(S(14), 0))
            self.update_status = None
        else:
            self.switch_row(updates, T("Automatisch bijwerken"),
                            T("Zono zoekt bij het starten naar een nieuwe versie, haalt die op de achtergrond binnen en vraagt "
                              "dan om te herstarten. Je hoeft niets te verwijderen of opnieuw te installeren."),
                            "auto_update", True)
            row = tk.Frame(updates, bg=PANEL)
            row.pack(anchor="w", fill="x", pady=(S(16), 0))
            Pill(row, T("Nu zoeken naar updates"), lambda: self.check_update(quiet=False), kind="ghost", icon="refresh",
                 h=40, padx=16).pack(side="left")
            self.update_status = label(row, "", 10, MUTED, PANEL)
            self.update_status.pack(side="left", padx=S(14))
            self.refresh_update_status()
            if self.update_state == "ready":
                Pill(row, T("Herstarten"), self.restart_for_update, kind="primary", icon="refresh", h=40,
                     padx=16).pack(side="left")

        storage = self.panel(area, T("Opslag en hulp"))
        buttons = tk.Frame(storage, bg=PANEL)
        buttons.pack(anchor="w", pady=(S(16), 0))

        def clear_cache():
            self.art_cache.clear()
            self.logo_cache.clear()
            self.hero_art.clear()
            self.guide_cache.clear()
            ui.poster_art.cache_clear()
            self.toast(T("Cache gewist"))
        Pill(buttons, T("Cache wissen"), clear_cache, kind="ghost", icon="trash", h=40).pack(side="left")

        Pill(buttons, T("Logboek openen"), self.show_log, kind="ghost", icon="info", h=40).pack(side="left", padx=S(10))
        Pill(buttons, T("Probleem melden"), self.report_problem, kind="ghost", icon="send", h=40).pack(side="left")
        label(storage, T("Gaat er iets mis? Met ‘Probleem melden’ stuur je ons je bericht en het logboek, zodat we het "
                         "kunnen oplossen."), 9, MUTED, PANEL, wraplength=S(640), justify="left").pack(anchor="w", pady=(S(8), 0))
        share = tk.Frame(storage, bg=PANEL)
        share.pack(anchor="w", fill="x", pady=(S(18), 0))
        Switch(share, telemetry.sharing(), lambda on: (telemetry.set_sharing(on),
                                                        self.toast(T("Opgeslagen")))).pack(side="left", anchor="n")
        texts = tk.Frame(share, bg=PANEL)
        texts.pack(side="left", padx=S(14))
        label(texts, T("Anonieme gebruiksstatistieken delen"), 10, TEXT, PANEL, True).pack(anchor="w")
        label(texts, T("Eén keer per dag: een willekeurig nummer, de versie, de taal, de Windows-versie en hoe Zono het "
                       "doet (crashes, haperingen, opstarttijd, soort fouten). Nooit wat je kijkt, je provider of je "
                       "naam. Zo weten we hoeveel mensen Zono gebruiken en wat we moeten verbeteren."),
              9, MUTED, PANEL, wraplength=S(600), justify="left").pack(anchor="w")
        privacy = label(texts, T("Privacyverklaring op zono.be"), 9, ACCENT_SOFT, PANEL, cursor="hand2")
        privacy.pack(anchor="w", pady=(S(4), 0))
        privacy.bind("<ButtonRelease-1>", lambda _: webbrowser.open(f"https://zono.be/privacy.html?lang={i18n.CODE}"))

        keys = self.panel(area, T("Sneltoetsen"))
        table = tk.Frame(keys, bg=PANEL)
        table.pack(anchor="w", pady=(S(12), 0))
        shortcuts = ((T("Ctrl + F  of  /"), T("Zoeken")), ("↑  ↓", T("Zappen in Live TV en in de speler")),
                     (T("Spatie"), T("Pauze / verder")), ("←  →", T("10 seconden terug / vooruit")),
                     (T("F  of dubbelklik"), T("Volledig scherm")), ("M", T("Geluid aan / uit")),
                     ("S", T("Ondertitels en audio")), ("G", T("TV-gids in de speler")), ("T", T("Terugkijken in de speler")),
                     ("C", T("Casten naar je tv")), ("P", T("Beeld-in-beeld")), ("0 – 9", T("Zender kiezen met zijn nummer")),
                     ("N", T("Volgende aflevering")), (T("Esc"), T("Terug / volledig scherm verlaten")))
        for index, (key, meaning) in enumerate(shortcuts):
            label(table, key, 10, TEXT, PANEL, True, anchor="w").grid(row=index, column=0, sticky="w", pady=S(3))
            label(table, meaning, 10, MUTED, PANEL, anchor="w").grid(row=index, column=1, sticky="w", padx=(S(30), 0))
        label(area, T('Zono Desktop {}  ·  Ingebouwde VideoLAN-videomotor').format(VERSION), 9, DIM).pack(anchor="w", pady=(S(8), S(30)))

    # ------------------------------------------------------------ dialogs

    def fit(self, window, w, h):
        W = min(S(w), int(window.winfo_screenwidth() * .92))
        H = min(S(h), int(window.winfo_screenheight() * .88))
        window.geometry(f"{W}x{H}")

    def dialog(self, title, bg=SIDE):
        window = tk.Toplevel(self.root, bg=bg)
        window.title(title)
        window.transient(self.root)
        window.grab_set()
        return window

    def field(self, parent, name, variable, masked=False):
        bg = parent.cget("bg")
        label(parent, name, 10, SOFT, bg).pack(anchor="w", pady=(S(10), S(4)))
        border = tk.Frame(parent, bg=PANEL, highlightthickness=1, highlightbackground=LINE)
        border.pack(fill="x")
        entry = tk.Entry(border, textvariable=variable, show="•" if masked else "", bg=PANEL, fg=TEXT,
                         insertbackground=TEXT, relief="flat", bd=0, highlightthickness=0, font=(FONT, 11))
        entry.pack(fill="x", padx=S(12), ipady=S(8))
        entry.bind("<FocusIn>", lambda _: border.configure(highlightbackground=ACCENT))
        entry.bind("<FocusOut>", lambda _: border.configure(highlightbackground=LINE))
        return entry

    def offer_first_source(self):
        """One invitation, not a setup requirement or the credential form itself."""
        if not self.profile or self.profile.get("kids") or self.source or self.raw_library or self.sheet_close:
            return
        window = self.sheet(470, 0)
        frame = tk.Frame(window, bg=SIDE, padx=S(32), pady=S(28))
        frame.pack(fill="both", expand=True)
        label(frame, T("Welkom bij Zono"), 20, TEXT, SIDE, True).pack(anchor="w")
        label(frame, T("Heb je een IPTV-abonnement? Koppel je bron nu, of doe het later via Instellingen › Bronnen."),
              10, MUTED, SIDE, wraplength=S(380), justify="left").pack(anchor="w", pady=(S(6), S(18)))
        buttons = tk.Frame(frame, bg=SIDE)
        buttons.pack(anchor="w")

        def connect():
            window.close()
            self.configure_source()

        Pill(buttons, T("Bron koppelen"), connect, kind="primary", icon="wifi", h=42).pack(side="left")
        Pill(buttons, T("Later"), window.close, kind="ghost", h=42).pack(side="left", padx=(S(10), 0))
        trace("uitnodiging bron koppelen getoond")

    def show_sources(self):
        if not self.profile or self.profile.get("kids"):
            self.toast(T("Niet beschikbaar in een kinderprofiel"), "lock")
            return
        profile = self.profile
        rows = data.profile_sources(profile)
        window = self.sheet(540, 0)
        frame = tk.Frame(window, bg=SIDE, padx=S(32), pady=S(28))
        frame.pack(fill="both", expand=True)
        label(frame, T("Bronnen"), 20, TEXT, SIDE, True).pack(anchor="w")
        label(frame, T("Elke bron houdt eigen favorieten, kijkvoortgang en lijsten bij."), 10, MUTED, SIDE,
              wraplength=S(456), justify="left").pack(anchor="w", pady=(S(4), S(10)))
        active = data.active_source(profile)

        def activate(key):
            if self.profile is not profile or self.recorders or self.download_jobs:
                self.toast(T("Even geduld: er loopt nog een opname of download"), "close")
                return
            previous = profile.get("active_source")
            profile["active_source"] = key
            try:
                data.save_profiles(self.profiles)
            except OSError as error:
                if previous is None:
                    profile.pop("active_source", None)
                else:
                    profile["active_source"] = previous
                self.toast(error_text(error), "close")
                return
            window.close()
            self.enter_profile(profile, verified=True)

        for entry in rows:
            key = entry["id"]
            name = entry["name"] or T("Oorspronkelijke bron")
            row = tk.Frame(frame, bg=SIDE)
            row.pack(fill="x", pady=S(3))
            label(row, name, 11, TEXT, SIDE, True, wraplength=S(270), justify="left").pack(side="left")
            if key == active:
                label(row, T("Actief"), 10, SOFT, SIDE).pack(side="right")
            else:
                Pill(row, T("Wisselen"), lambda k=key: activate(k), icon="swap", h=32,
                     kind="ghost").pack(side="right")
        if self.source:
            Pill(frame, T("Wachtwoord wijzigen"), lambda: self.configure_source(current=True), kind="ghost",
                 icon="pencil", h=36).pack(anchor="w", pady=(S(10), 0))
        if not self.raw_library:
            Pill(frame, T("Provider koppelen"), lambda: self.configure_source(current=True), kind="ghost",
                 icon="wifi", h=40).pack(anchor="w", pady=(S(12), 0))
        elif len(rows) < data.MAX_SOURCES:
            Pill(frame, T("Bron toevoegen"), lambda: self.configure_source(add=True), kind="primary",
                 icon="wifi", h=40).pack(anchor="w", pady=(S(12), 0))

    def configure_source(self, add=False, current=False):
        if not self.profile or self.profile.get("kids"):
            self.toast(T("Niet beschikbaar in een kinderprofiel"), "lock")
            return
        profile = self.profile
        rows = data.profile_sources(profile)
        if not (add or current) and (self.raw_library or len(rows) > 1):
            self.show_sources()
            return
        if add and len(rows) >= data.MAX_SOURCES:
            return
        state_path = data.STATE
        update_password = bool(current and self.source)
        window = self.sheet(560, 640)
        frame = tk.Frame(window, bg=SIDE, padx=S(34), pady=S(30))
        frame.pack(fill="both", expand=True)
        label(frame, T("Provider koppelen"), 20, TEXT, SIDE, True).pack(anchor="w")
        label(frame, T("Koppel je IPTV-abonnement via Xtream Codes of een M3U-afspeellijst. "
                     "Je wachtwoord wordt versleuteld bewaard op deze computer."), 10, MUTED, SIDE,
              wraplength=S(480), justify="left").pack(anchor="w", pady=(S(4), S(18)))
        name = tk.StringVar()
        if add:
            self.field(frame, T("Naam van de bron"), name)
        mode = {"value": 0 if add or self.source or not self.library else 1}
        segment = tk.Frame(frame, bg=SIDE)
        segment.pack(anchor="w", pady=(0, S(6)))
        tabs = {}
        fields = tk.Frame(frame, bg=SIDE)
        fields.pack(fill="x")
        values = [tk.StringVar(value="" if add else (self.source or {}).get(key, ""))
                  for key in ("server", "user", "password")]
        link, path = tk.StringVar(), tk.StringVar()
        guide_link = tk.StringVar(value=str((self.state or {}).get("epg_url") or "") if not add and not self.source else "")

        def switch(value=None):
            if value is not None:
                mode["value"] = value
            for key, pill in tabs.items():
                pill.update_pill(kind="chip_on" if key == mode["value"] else "chip")
            for child in fields.winfo_children():
                child.destroy()
            if mode["value"] == 0:
                for index, name in enumerate((T("Serveradres"), T("Gebruikersnaam"), T("Wachtwoord"))):
                    entry = self.field(fields, name, values[index], index == 2)
                    if update_password and index < 2:
                        entry.configure(state="readonly", readonlybackground=PANEL)
            else:
                self.field(fields, "M3U-link", link)
                self.field(fields, T("Of een lokaal bestand"), path)

                def browse():
                    chosen = filedialog.askopenfilename(parent=self.root, filetypes=[("M3U", "*.m3u *.m3u8"), (T("Alle bestanden"), "*.*")])
                    if chosen:
                        path.set(chosen)
                Pill(fields, T("Bestand kiezen"), browse, kind="ghost", icon="folder", h=36).pack(anchor="w", pady=(S(10), 0))
                self.field(fields, T("TV-gids: XMLTV-link (optioneel, staat soms al in de afspeellijst)"), guide_link)
        if not update_password:
            for value, text in ((0, T("Xtream Codes")), (1, "M3U")):
                tabs[value] = Pill(segment, text, lambda v=value: switch(v), kind="chip", h=34, px=11.5)
                tabs[value].pack(side="left", padx=(0, S(8)))
        switch()
        status = label(frame, "", 10, ACCENT_SOFT, SIDE, wraplength=S(480), justify="left")
        status.pack(anchor="w", pady=(S(16), S(10)))
        actions = tk.Frame(frame, bg=SIDE)
        actions.pack(anchor="w")

        def fail(error):
            if window.winfo_exists():
                status.configure(text=error_text(error))
                start.set_enabled(True)
                clear.set_enabled(True)

        def commit(entries, source, preserve=False, guide=""):
            if not window.winfo_exists():
                return
            if self.recorders or self.download_jobs:
                fail(ValueError(T("Even geduld: er loopt nog een opname of download")))
                return
            if not add and self.refreshing:
                fail(ValueError(T("Wacht tot de bibliotheek bijgewerkt is.")))
                return
            revision = self.state.get("revision") if preserve else uuid4().hex
            new_state = {"revision": revision, "library": entries, "source": source}
            if guide:
                new_state["epg_url"] = guide
            if preserve:
                new_state.update(favorites=dict(self.favorites), progress=dict(self.progress))
            new_id = uuid4().hex if add else None
            target = data.source_folder(profile, new_id) / "library.json" if add else state_path
            new_name = name.get().strip()[:48]
            # Do not let a new source bypass an existing content restriction.
            hidden = self.preferences.get("hidden_words", "")

            def done(_):
                if add:
                    old_rows, old_active = profile.get("sources"), profile.get("active_source")
                    profile.update(sources=rows[1:] + [{"id": new_id, "name": new_name}], active_source=new_id)
                    try:
                        data.save_profiles(self.profiles)
                    except OSError as error:
                        for key, old in (("sources", old_rows), ("active_source", old_active)):
                            if old is None:
                                profile.pop(key, None)
                            else:
                                profile[key] = old
                        save_failed(error)
                        return
                window.close()
                self.enter_profile(profile, verified=True)
                self.toast(T('Bibliotheek geladen  ·  {} titels').format(number(len(entries))) if entries else T("Provider gewist"))

            def save():
                if add and hidden:
                    data.write_json(target.with_name("preferences.json"), {"hidden_words": hidden})
                data.save_state(new_state, target)

            def save_failed(error):
                window.closable = True
                fail(error)
            window.closable = False
            self.run(save, done, save_failed, executor=self.background_workers)

        def submit():
            if add and not name.get().strip():
                fail(ValueError(T("Geef de bron een naam.")))
                return
            source = dict(zip(("server", "user", "password"), (v.get().strip() for v in values))) if mode["value"] == 0 else None
            local, remote = path.get().strip(), link.get().strip()
            start.set_enabled(False)
            clear.set_enabled(False)
            status.configure(text=T("Bibliotheek laden… dit kan bij grote providers even duren."))

            typed_guide = guide_link.get().strip()
            if typed_guide and source is None:
                try:
                    data.check_url(typed_guide)
                except ValueError as error:
                    fail(error)
                    return

            def load():
                if source is not None:
                    if not all(source.values()):
                        raise ValueError(T("Vul alle Xtream-velden in."))
                    return data.catalog(source), ""
                if local:
                    with Path(local).open("rb") as handle:
                        raw = handle.read(data.SOURCE_LIMIT + 1)
                    if len(raw) > data.SOURCE_LIMIT:
                        raise ValueError(T("Dit M3U-bestand is groter dan 256 MiB."))
                    text = raw.decode("utf-8-sig", errors="replace")
                else:
                    if not remote:
                        raise ValueError(T("Vul een M3U-link in of kies een bestand."))
                    text = data.fetch(remote)
                return data.parse_m3u(text), typed_guide or epg.m3u_guide_url(text)

            def loaded(result):
                entries, guide = result
                if not entries:
                    fail(ValueError(T("De bron bevat geen herkenbare titels.")))
                else:
                    commit(entries, source, update_password, guide)
            self.run(load, loaded, fail)

        def erase():
            if messagebox.askyesno(T("Bron wissen"), T("Bron, favorieten en kijkvoortgang wissen?"), parent=self.root):
                start.set_enabled(False)
                clear.set_enabled(False)
                commit([], None)
        start = Pill(actions, T("Bibliotheek laden"), submit, kind="primary", h=42, padx=22)
        clear = Pill(actions, T("Bron wissen"), erase, kind="danger", h=42, padx=20)
        start.pack(side="left", padx=(0, S(10)))
        if not (add or update_password or len(rows) > 1):
            clear.pack(side="left")

    def save_activity(self):
        data.save_activity(self.state, self.favorites, self.progress)

    def toggle(self, item, parent=None):
        key = item["id"]
        previous = self.favorites.get(key)
        if previous:
            del self.favorites[key]
        else:
            self.favorites[key] = item
        self.sync_note_favorite(item, not previous)
        try:
            self.save_activity()
        except OSError as error:
            if previous:
                self.favorites[key] = previous
            else:
                del self.favorites[key]
            messagebox.showerror("Zono", error_text(error), parent=parent or self.root)
            return key in self.favorites
        if parent is None:
            self.toast(T("Bewaard in je favorieten") if key in self.favorites else T("Verwijderd uit je favorieten"),
                       "heart_fill" if key in self.favorites else "heart")
        return key in self.favorites

    def open_item(self, item):
        if item["kind"] == "series":
            self.show_detail(item)
        else:
            self.open_player(item)

    def styled_list(self, parent, bg=PANEL):
        holder = tk.Frame(parent, bg=bg)
        scroll = ttk.Scrollbar(holder, style="Zono.Vertical.TScrollbar")
        scroll.pack(side="right", fill="y")
        listing = tk.Listbox(holder, bg=bg, fg=TEXT, selectbackground=ACCENT, selectforeground="#ffffff",
                             font=(FONT, 11), relief="flat", bd=0, highlightthickness=0, activestyle="none",
                             yscrollcommand=scroll.set)
        listing.pack(side="left", fill="both", expand=True, padx=S(10), pady=S(8))
        scroll.configure(command=listing.yview)
        return holder, listing

    # ------------------------------------------------------------ phone / AirPlay sharing

    def share_qr(self, parent, bg=SIDE, size=200):
        url = self.remote.url()
        picture = qr.image(url, scale=max(3, round(S(size) / 40)), border=3)
        picture = picture.resize((S(size), S(size)), Image.Resampling.NEAREST)
        holder = tk.Frame(parent, bg=bg)
        art = tk.Label(holder, bg=bg, bd=0)
        art.photo = ImageTk.PhotoImage(ui.round_corners(picture, S(12)))
        art.configure(image=art.photo)
        art.pack(anchor="w")
        label(holder, url, 9, MUTED, bg).pack(anchor="w", pady=(S(8), 0))
        return holder

    def set_sharing(self, enabled):
        self.remember_preference("share_enabled", bool(enabled))
        if enabled and not self.remote.running:
            try:
                self.remote.start()
            except OSError as error:
                self.toast(elide(error_text(error), 10, S(480), True), "close")
                return False
        elif not enabled and self.remote.running:
            self.remote.stop()
        return True

    def open_share(self):
        window = self.sheet(620, 640)
        frame = tk.Frame(window, bg=SIDE, padx=S(34), pady=S(30))
        frame.pack(fill="both", expand=True)
        label(frame, T("Kijken op je telefoon"), 20, TEXT, SIDE, True).pack(anchor="w")
        label(frame, T("Kijk je zenders, films en series op je iPhone, iPad, tv-box of in de browser van je smart-tv. "
                     "Met AirPlay stuur je het beeld vanaf je iPhone naar je Apple TV."), 10, MUTED, SIDE,
              wraplength=S(540), justify="left").pack(anchor="w", pady=(S(4), S(16)))
        row = tk.Frame(frame, bg=SIDE)
        row.pack(anchor="w", fill="x")
        body = tk.Frame(frame, bg=SIDE)
        body.pack(fill="x", pady=(S(18), 0))

        def show():
            for child in body.winfo_children():
                child.destroy()
            if not self.remote.running:
                label(body, T("Zet delen aan om een QR-code te krijgen."), 10, DIM, SIDE).pack(anchor="w")
                return
            columns = tk.Frame(body, bg=SIDE)
            columns.pack(anchor="w")
            self.share_qr(columns).pack(side="left", anchor="n")
            steps = tk.Frame(columns, bg=SIDE)
            steps.pack(side="left", anchor="n", padx=(S(26), 0))
            for number_, text in enumerate((
                    T("Verbind je telefoon met hetzelfde wifi als deze pc."),
                    T("Open de camera en scan de QR-code."),
                    T("Tik op een zender, film of aflevering."),
                    T("Apple TV: tik in de speler op het AirPlay-icoon en kies je Apple TV.")), 1):
                line = tk.Frame(steps, bg=SIDE)
                line.pack(anchor="w", pady=(0, S(10)))
                Pill(line, str(number_), None, kind="accent", h=24, px=10, weight="bold").pack(side="left", anchor="n")
                label(line, text, 10, SOFT, SIDE, wraplength=S(250), justify="left").pack(side="left", padx=(S(10), 0))
            label(body, T("Vraagt Windows om toegang voor Zono in je netwerk? Kies dan ‘Toegang toestaan’ voor privénetwerken."),
                  9, DIM, SIDE, wraplength=S(540), justify="left").pack(anchor="w", pady=(S(14), 0))

        def changed(value):
            if self.set_sharing(value):
                show()
        Switch(row, self.remote.running, changed).pack(side="left")
        texts = tk.Frame(row, bg=SIDE)
        texts.pack(side="left", padx=S(14))
        label(texts, T("Delen in mijn wifi"), 11, TEXT, SIDE, True).pack(anchor="w")
        label(texts, T("Alleen toestellen met de QR-code kunnen meekijken. Zono moet hiervoor open staan."),
              9, MUTED, SIDE).pack(anchor="w")
        show()

    # ------------------------------------------------------------ search (top right)

    def build_search(self):
        holder = tk.Frame(self.main, bg=BG)
        holder.place(relx=1, x=-S(34), y=S(22), anchor="ne")
        self.search_holder = holder
        self.search_button = tk.Label(holder, bg=BG, bd=0, padx=0, pady=0, highlightthickness=0, cursor="hand2")
        self.search_button.pack()
        self.search_button.hover = False
        self.search_button.bind("<Button-1>", lambda _: self.open_search())
        self.search_button.bind("<Enter>", lambda _: self.hover_search(True))
        self.search_button.bind("<Leave>", lambda _: self.hover_search(False))
        self.search_look_job = None
        self.search_field = tk.Label(holder, bg=BG, bd=0, padx=0, pady=0, highlightthickness=0)
        self.search_var = tk.StringVar()
        self.search = tk.Entry(self.search_field, textvariable=self.search_var, bg=PANEL, fg=TEXT,
                               insertbackground=TEXT, relief="flat", bd=0, highlightthickness=0, font=(FONT, 11))
        self.search_hint = label(self.search_field, T("Films, series of zenders"), 11, DIM, PANEL, cursor="xterm")
        self.search_hint.bind("<Button-1>", lambda _: self.search.focus_set())
        self.search_x = Pill(self.search_field, "", self.close_search, kind="quiet", icon="close", h=30, bg=PANEL)
        self.search_field.configure(cursor="xterm")
        self.search_field.bind("<Button-1>", lambda _: self.search.focus_set())
        self.results_panel = tk.Label(self.main, bg=BG, bd=0, padx=0, pady=0, highlightthickness=0)
        self.results_inner = tk.Frame(self.results_panel, bg=SIDE)
        self.results_inner.pack(padx=S(2), pady=S(10))
        self.search_var.trace_add("write", lambda *_: self.schedule_suggest())
        self.search.bind("<Return>", lambda _: (self.search_activate(), "break")[1])
        self.search.bind("<Escape>", lambda _: (self.close_search(), "break")[1])
        self.suggest_job = None

    @staticmethod
    def field_width():
        return S(380)

    def backdrop_geometry(self):
        """Map the banner through the outer canvas instead of querying the clipped Tk child window."""
        hero, scroller = getattr(self, "hero_canvas", None), self.canvas
        try:
            if hero is None or not hero.winfo_exists() or not hero.winfo_ismapped():
                return None
            picture = getattr(hero, "visible_bg", None)
            if picture is None:
                return None
            vx, vy = scroller.winfo_x(), scroller.winfo_y()
            cx, cy = scroller.coords(self.viewport)
            origin = (vx + round(cx - scroller.canvasx(0)) + hero.winfo_x(),
                      vy + round(cy - scroller.canvasy(0)) + hero.winfo_y())
            clip = (vx, vy, vx + scroller.winfo_width(), vy + scroller.winfo_height())
            return picture, origin, clip, getattr(hero, "look_frame", 0), hero.look_token
        except (tk.TclError, ValueError):
            return None

    def backdrop_under(self, x, y, w, h, backdrop):
        if backdrop is None:
            return Image.new("RGB", (max(1, w), max(1, h)), BG)
        picture, origin, clip, _, _ = backdrop
        return ui.floating_backdrop((x, y, w, h), picture, origin, clip)

    def hover_search(self, on):
        self.search_button.hover = on
        self.refresh_search_look()

    def queue_search_look(self):
        if not getattr(self, "search_look_job", None):
            self.search_look_job = self.root.after(16, self.paint_queued_search)

    def paint_queued_search(self):
        self.search_look_job = None
        self.refresh_search_look()

    def refresh_search_look(self, field_width=None):
        """Redraw the search button / field / results onto whatever is behind them."""
        if not hasattr(self, "search_button"):
            return
        right = self.main.winfo_width() - S(34)
        if right <= S(100):
            right = max(S(400), self.root.winfo_width() - S(SIDEBAR_W) - S(34))
        top, size = S(22), S(44)
        backdrop = self.backdrop_geometry()
        if backdrop is not None and not self.search_open:
            picture, (hx, hy), (left, upper, edge, bottom), _, _ = backdrop
            if (max(right - size, left, hx) >= min(right, edge, hx + picture.width)
                    or max(top, upper, hy) >= min(top + size, bottom, hy + picture.height)):
                backdrop = None  # below the banner, scrolling does not change the search button
        # The picture object itself is mutable during a fade; compare its visible frame and actual geometry.
        under = backdrop[1:] if backdrop is not None else None
        key = (under, self.search_open, self.search_button.hover, field_width, right,
               self.results_panel.winfo_manager() if self.search_open else None, under[-1] if under else None)
        if key == getattr(self, "search_look_key", None) and not self.search_open:
            return
        self.search_look_key = key
        if not self.search_open:
            base = self.backdrop_under(right - size, top, size, size, backdrop)
            photo = ImageTk.PhotoImage(ui.render_round_button(base, "search", self.search_button.hover))
            self.search_button.configure(image=photo, width=size, height=size)
            self.search_button.photo = photo
            return
        width = field_width or self.field_width()
        hero_key = key[0], key[-1]
        # typing only changes the results: the field and an equally big panel keep the picture they have
        if getattr(self.search_field, "look", None) != (width, right, hero_key):
            base = self.backdrop_under(right - width, top, width, size, backdrop)
            photo = ImageTk.PhotoImage(ui.render_card(base, size // 2, PANEL, LINE, "search", S(22)))
            self.search_field.configure(image=photo, width=width, height=size)
            self.search_field.photo, self.search_field.look = photo, (width, right, hero_key)
        panel = self.results_panel
        if panel.winfo_manager():
            panel.update_idletasks()
            w, h = panel.winfo_reqwidth(), panel.winfo_reqheight()
            if getattr(panel, "look", None) != (w, h, right, hero_key):
                base = self.backdrop_under(right - w, S(74), w, h, backdrop)
                photo = ImageTk.PhotoImage(ui.render_card(base, S(16), SIDE, LINE))
                panel.configure(image=photo)
                panel.photo, panel.look = photo, (w, h, right, hero_key)

    def open_search(self):
        if self.player_view or self.picker is not None:
            return
        if self.search_open:
            self.search.focus_set()
            return
        self.search_open = True
        if self.stage_mode == "slot":
            self.set_stage("mini")
        self.search_button.pack_forget()
        self.search_field.pack()
        self.search_holder.lift()
        end = self.field_width()

        def grow(step=1):
            if not self.search_open:
                return
            width = int(S(44) + (end - S(44)) * min(1, step / 7) ** 0.7)
            self.refresh_search_look(width)
            if step < 7:
                self.root.after(14, lambda: grow(step + 1))
            else:
                self.search.place(x=S(44), rely=.5, anchor="w", width=end - S(92), height=S(26))
                self.search_x.place(relx=1, x=-S(8), rely=.5, anchor="e")
                self.update_search_hint()
                self.search.focus_set()
                self.update_suggestions()
        grow()

    def update_search_hint(self):
        if self.search_open and not self.search_var.get():
            self.search_hint.place(x=S(46), rely=.5, anchor="w")
        else:
            self.search_hint.place_forget()

    def close_search(self):
        if not getattr(self, "search_open", False):
            return
        self.search_open = False
        self.results_panel.place_forget()
        self.search.place_forget()
        self.search_x.place_forget()
        self.search_hint.place_forget()
        self.search_field.pack_forget()
        self.search_button.hover = False
        self.refresh_search_look()
        self.search_button.pack()
        if self.search_var.get():
            self.search_var.set("")
        self.canvas.focus_set()
        if self.session and self.session["live"] and self.tab == "live" and not self.detail_item \
                and self.live_slot is not None and self.live_slot.winfo_exists():
            self.set_stage("slot", self.live_slot)

    def click_outside(self, event):
        if not self.search_open:
            return
        widget = event.widget
        inside = False
        while widget is not None:
            if widget in (self.search_holder, self.results_panel):
                inside = True
                break
            widget = getattr(widget, "master", None)
        if not inside:
            self.close_search()

    def search_kind(self):
        if self.tab in ("live", "guide"):
            return "live"
        return self.tab if self.tab in ("movie", "series") else None

    def search_items(self, text, filters=None):
        """Use one catalogue scope for the dropdown and the full results page."""
        kind = self.search_kind()
        old_kind, previous, cached = self.search_cache
        if kind == old_kind and previous and text.startswith(previous):
            pool = cached
        else:
            pool = self.search_pool
        with gc_paused():  # a very broad query can match tens of thousands of cached titles
            matches = [(title, item) for title, item in pool
                       if text in title and (kind is None or item.get("kind") == kind)]
        self.search_cache = (kind, text, matches)
        if kind == "live":
            return [item for _, item in matches if self.in_category(item)]
        filters = vod_filters.normalize(self.preferences.get("vod_filters")) if filters is None else filters
        return [item for _, item in matches if not filters or vod_filters.matches(item, filters, self.watched)]

    def suggestion_key(self):
        return self.tab, self.category, self.search_var.get().strip().casefold()

    def schedule_suggest(self):
        self.update_search_hint()
        if self.suggest_job:
            self.root.after_cancel(self.suggest_job)
        self.suggest_job = self.root.after(140, self.update_suggestions)

    def update_suggestions(self):
        if self.suggest_job:
            self.root.after_cancel(self.suggest_job)
            self.suggest_job = None
        card, panel = self.results_panel, self.results_inner
        for child in panel.winfo_children():
            child.destroy()
        self.search_rows, self.search_index = [], -1
        self.search_suggestion_key = self.suggestion_key()
        text = self.search_suggestion_key[-1]
        if not self.search_open or not text:
            card.place_forget()
            return
        groups = {"movie": [], "series": [], "live": []}
        matches = self.search_items(text)
        total = len(matches)
        for item in matches:
            bucket = groups.get(item.get("kind"))
            if bucket is not None and len(bucket) < 12:
                bucket.append(item)
        for kind in groups:
            groups[kind].sort(key=lambda i: (not str(i.get("title", "")).casefold().startswith(text), -score(i)))
            del groups[kind][4:]
        width = self.field_width() + S(80)
        tk.Frame(panel, bg=SIDE, width=width, height=S(2)).pack()
        if not total:
            label(panel, T('Niets gevonden voor “{}”').format(self.search_var.get().strip()), 10, MUTED, SIDE).pack(
                anchor="w", padx=S(18), pady=S(16))
        lives = groups["live"]
        for kind, heading in (("movie", T("FILMS")), ("series", T("SERIES")), ("live", T("ZENDERS"))):
            if not groups[kind]:
                continue
            label(panel, heading, 8, DIM, SIDE, True).pack(anchor="w", padx=S(18), pady=(S(10), S(4)))
            for item in groups[kind]:
                self.search_row(panel, item, width, lives)
        if total:
            footer = tk.Frame(panel, bg=SIDE, padx=S(18), pady=S(12), cursor="hand2")
            footer.pack(fill="x", pady=(S(6), 0))
            label(footer, T('Alle {} resultaten bekijken').format(number(total)), 10, ACCENT_SOFT, SIDE, True).pack(side="left")
            label(footer, T("Enter"), 9, DIM, SIDE).pack(side="right")
            ui.bind_hover(footer, lambda: ui.set_bg(footer, RAISED), lambda: ui.set_bg(footer, SIDE))
            ui.bind_click(footer, self.show_search_page)
        card.place(relx=1, x=-S(34), y=S(74), anchor="ne")
        card.lift()
        self.refresh_search_look()

    def search_row(self, panel, item, width, lives):
        row = tk.Frame(panel, bg=SIDE, padx=S(14), pady=S(6), cursor="hand2")
        row.pack(fill="x")
        live = item["kind"] == "live"
        thumb = tk.Label(row, bg=SIDE, bd=0, image=ui.placeholder_photo(S(40) if live else S(34), S(40) if live else S(50), RAISED, 6))
        thumb.pack(side="left")
        texts = tk.Frame(row, bg=SIDE)
        texts.pack(side="left", padx=S(12))
        label(texts, elide(item["title"], 11, width - S(120), True), 11, TEXT, SIDE, True).pack(anchor="w")
        group = str(item.get("group") or "")
        sub = KIND_LABEL.get(item["kind"], "") + (f"  ·  {group}" if group and group != "Overige" else "")
        if score(item) > 0:
            sub = f"★ {score(item):.1f}  ·  " + sub
        label(texts, elide(sub, 9, width - S(120)), 9, MUTED, SIDE).pack(anchor="w")
        if live:
            self.load_logo(thumb, item, S(40), executor=self.search_art_workers)
        else:
            self.load_thumb(thumb, item, (S(34), S(50)), executor=self.search_art_workers)
        index = len(self.search_rows)
        row.activate = (lambda: self.open_player(item, lives)) if live else (lambda: self.show_detail(item))
        row.paint = lambda flag: ui.set_bg(row, RAISED if flag else SIDE)
        self.search_rows.append(row)
        ui.bind_hover(row, lambda: self.search_move(index, absolute=True), lambda: row.paint(False))
        ui.bind_click(row, lambda: self.search_activate(index))

    def search_move(self, delta, absolute=False):
        if self.search_suggestion_key != self.suggestion_key():
            if absolute:  # an old hovered row must not select a new result
                return
            self.update_suggestions()
        if not self.search_rows:
            return
        if 0 <= self.search_index < len(self.search_rows) and self.search_rows[self.search_index].winfo_exists():
            self.search_rows[self.search_index].paint(False)
        self.search_index = delta if absolute else max(-1, min(len(self.search_rows) - 1, self.search_index + delta))
        if 0 <= self.search_index < len(self.search_rows):
            self.search_rows[self.search_index].paint(True)

    def search_activate(self, index=None):
        if not self.search_open:
            return
        if self.search_suggestion_key != self.suggestion_key():
            self.update_suggestions()
            if index is not None:  # the click targeted a stale row, not a row in the new query
                return
        index = self.search_index if index is None else index
        if 0 <= index < len(self.search_rows):
            action = self.search_rows[index].activate
            self.close_search()
            action()
        elif self.search_var.get().strip():
            self.show_search_page()

    def show_search_page(self):
        text = self.search_var.get().strip()
        self.close_search()
        if text:
            self.detail_item = self.detail_origin = None
            self.query.set(text)

    def load_thumb(self, widget, item, size, executor=None):
        url = art_url(item, "image")
        key = ("thumb", url or item.get("title"), size)
        if key in self.logo_cache:
            widget.configure(image=self.logo_cache[key])
            return
        title, kind = str(item["title"]), item["kind"]

        def build():
            base = (safe(cover, url, size) if url else None) or ui.poster_art(title, kind, *size)
            return ui.round_corners(base, S(6))

        def done(image):
            photo = ImageTk.PhotoImage(image)
            self.remember_photo(self.logo_cache, key, photo, 600)
            if widget.winfo_exists():
                widget.configure(image=photo)
        self.run(build, done, lambda _: None, artwork=True, executor=executor)

    @staticmethod
    def remember_photo(cache, key, photo, limit):
        cache[key] = photo
        cache.move_to_end(key)
        while len(cache) > limit:
            cache.popitem(last=False)

    # ------------------------------------------------------------ smooth scrolling and staged building

    def smooth_scroll(self, pixels):
        box = self.canvas.bbox("all")
        if not box:
            return
        total, view = box[3], self.canvas.winfo_height()
        if total <= view:
            return
        top = self.canvas.yview()[0] * total
        base = self.scroll_target if self.scroll_job and self.scroll_target is not None else top
        self.scroll_target = max(0, min(total - view, base + pixels))
        self.scrolling_until = monotonic() + 0.3
        if not self.scroll_job:
            self.scroll_last = monotonic()
            fine_timer("scroll", True)
            self.scroll_job = self.root.after(0, self.scroll_step)

    def scroll_step(self):
        """One frame of smooth scrolling, by the clock: a late frame moves further instead of slowing it all down."""
        self.scroll_job = None
        box = self.canvas.bbox("all")
        if not box or self.scroll_target is None:
            self.scroll_target = None
            fine_timer("scroll", False)
            return
        now = monotonic()
        elapsed, self.scroll_last = min(0.05, now - self.scroll_last), now
        self.scrolling_until = now + 0.3
        PICTURES.screen_busy()
        total = box[3]
        top = self.canvas.yview()[0] * total
        difference = self.scroll_target - top
        if abs(difference) < 1.5:
            self.canvas.yview_moveto(self.scroll_target / total)
            self.scroll_target = None
            fine_timer("scroll", False)
            return
        follow = 1 - math.exp(-elapsed / 0.07)  # covers ~63 % of the way every 70 ms, whatever the frame rate
        self.canvas.yview_moveto((top + difference * max(follow, 0.08)) / total)
        if self.canvas.yview()[0] * total == top and elapsed > 0:  # the last pixel or the end of the page: done
            self.canvas.yview_moveto(self.scroll_target / total)
            self.scroll_target = None
            fine_timer("scroll", False)
            return
        self.scroll_job = self.root.after(8, self.scroll_step)

    def scrolling(self):
        """True while the page moves (and just after): heavy screen work can wait a moment."""
        return monotonic() < getattr(self, "scrolling_until", 0)

    def defer(self, function):
        self.deferred.append((self.generation, function))
        if not self.defer_job:
            self.defer_job = self.root.after(1, self.run_deferred)

    def run_deferred(self):
        self.defer_job = None
        PICTURES.screen_busy()
        while self.deferred:
            generation, function = self.deferred.pop(0)
            if generation == self.generation:
                try:
                    function()
                except tk.TclError:
                    pass
                except Exception:
                    self.report_error(*sys.exc_info())
                break
        if self.deferred:
            self.defer_job = self.root.after(6, self.run_deferred)

    # ------------------------------------------------------------ playback (one shared video engine)

    def build_stage(self):
        self.stage = tk.Frame(self.root, bg="#000000", cursor="hand2")
        self.stage.bind("<Button-1>", self.stage_click)
        self.stage.bind("<Double-Button-1>", self.stage_double)
        self.stage.bind("<ButtonRelease-1>", self.slot_video_release)
        self.stage.bind("<Unmap>", lambda _: self.stop_slot_controls())
        self.slot_poll = self.slot_click_job = self.slot_overlay = self.slot_button = None
        self.slot_click_point = self.slot_click_session = self.slot_overlay_geometry = None
        self.slot_overlay_shown = False
        self.slot_press = slot_controls.SlotPress()
        try:
            self.slot_native = slot_controls.NativePointer()
        except (AttributeError, OSError):
            self.slot_native = None
        mini = tk.Frame(self.root, bg=SIDE, highlightthickness=1, highlightbackground=LINE, padx=S(10))
        self.mini = mini
        texts = tk.Frame(mini, bg=SIDE)
        texts.pack(side="left", fill="both", expand=True)
        self.mini_title = label(texts, "", 10, TEXT, SIDE, True, anchor="w", cursor="hand2")
        self.mini_title.pack(anchor="w", pady=(S(6), 0), fill="x")
        self.mini_sub = label(texts, "", 9, MUTED, SIDE, anchor="w")
        self.mini_sub.pack(anchor="w", fill="x")
        self.mini_title.bind("<Button-1>", lambda _: self.expand_player())
        Pill(mini, "", self.stop_playback, kind="quiet", icon="close", h=34).pack(side="right")
        Pill(mini, "", self.expand_player, kind="quiet", icon="expand", h=34).pack(side="right")
        Pill(mini, "", self.open_pip, kind="quiet", icon="pip", h=34).pack(side="right")
        self.mini_play = Pill(mini, "", self.toggle_pause, kind="quiet", icon="pause", h=34)
        self.mini_play.pack(side="right")

        def update(session):
            if not session:
                return True
            title = session["item"].get("title", "")
            self.mini_title.configure(text=elide(title, 10, S(220), True))
            if session["live"]:
                position = session["position"]
                behind = self.live_offset()
                sub = (("LIVE" if behind < 5 else T('−{} achter live').format(clock(behind))) + (f"  ·  {position + 1}" if position >= 0 else ""))
            else:
                length = self.engine.media_player_get_length(self.engine.player)
                moment = self.engine.media_player_get_time(self.engine.player)
                sub = f"{clock(moment / 1000)} / {clock(length / 1000)}" if length > 0 and moment >= 0 else T("Laden…")
            if session.get("count_until"):
                sub = T('Volgende aflevering over {} s').format(max(0, int(session['count_until'] - monotonic()) + 1))
            self.mini_sub.configure(text=sub)
            icon = "pause" if session.get("view_state", session.get("state")) == 3 else "play"
            if self.mini_play.opts["icon"] != icon:
                self.mini_play.update_pill(icon=icon)
            return True
        self.listeners["mini"] = update

    def ensure_engine(self):
        if self.engine:
            return True
        self.root.update_idletasks()
        try:
            trace("videomotor starten")
            self.engine = Player(self.stage.winfo_id())
            trace("videomotor klaar")
        except (OSError, ValueError, AttributeError):
            self.engine = None
            return False
        return True

    def play(self, item, playlist=None):
        if not self.ensure_engine():
            self.toast(T("De ingebouwde videospeler kon niet starten"), "close")
            return False
        if self.session and not self.session["live"]:
            self.remember_progress()
        try:
            offline = item.get("file") or self.downloaded_file(item.get("id"))
            url = Path(offline).as_uri() if offline and Path(offline).is_file() else data.check_url(item["url"])
            options = self.play_options()
            self.cancel_reconnect()
            self.close_buffer()
            if self.sleep_episode is not None:
                self.cancel_sleep_timer()  # a manually selected title is not the episode that was armed
            self.session = None
            self.media_keys.set_playback(None)
            self.clear_live_buffers()
            buffer = None
            seconds = self.buffer_minutes() * 60
            heavy = re.search(r"(?<![A-Z0-9])(4K|8K|16K|UHD|2160P?|HEVC|H265)(?![A-Z0-9])|[ᵁ]ᴴᴰ",
                              str(item.get("raw_title") or item.get("title", "")), re.I)
            waiting = False
            if item["kind"] == "live" and seconds and not offline:
                buffer = engine_module.LiveBuffer(url, data.STATE.parent / "buffer" / uuid4().hex[:10], seconds)
                if heavy:
                    # 4K: a light background recorder saves the stream (no picture work), and the player shows the
                    # saved pieces with the graphics card. Starts a few seconds later, but rewinding works too.
                    buffer.start_recorder()
                    waiting = True
                else:
                    options = options + [":sout=" + buffer.display_chain(), ":sout-keep"]
            trace(f"afspelen: {item.get('title', '')} ({item.get('kind')}, buffer {'aan' if buffer is not None else 'uit'}"
                  f"{', 4K' if heavy else ''})")
            if waiting:
                self.engine.stop()
            else:
                self.engine.open(url, options)
            trace("afspelen gestart")
        except (ValueError, OSError, KeyError):
            self.toast(T("Deze titel kan niet worden geopend"), "close")
            return False
        playlist = [e for e in (playlist or []) if e.get("url") or e.get("file")]
        position = next((i for i, e in enumerate(playlist) if e.get("id") == item.get("id")), -1)
        live = item["kind"] == "live"
        self.session = {
            "item": item, "playlist": playlist, "live": live, "position": position,
            "previous": playlist[position - 1] if position > 0 else None,
            "next": playlist[position + 1] if 0 <= position < len(playlist) - 1 else None,
            "resume": 0 if live else self.progress.get(item["id"], {}).get("time", 0),
            "saved": monotonic(), "state": None, "ended": False, "failed": False, "count_until": None,
            "url": url, "options": options, "retries": 0, "buffer": buffer, "heavy": bool(live and heavy),
            "await_buffer": monotonic() if waiting else None, "direct_url": url,
            "intro": bool(item.get("series")) and self.preferences.get("intro_button", True),
        }
        if not live and (item.get("series") or item.get("series_sid")):
            self.session["series_tracks"] = series_tracks.Playback()
            self.arm_series_tracks(self.session)
        self.apply_volume()
        self.autoplayed = True
        if live:
            if self.preferences.get("last_channel") != item["id"]:
                self.sync_state["last_t"] = int(time() * 1000)
                self.save_sync_state()
                self.sync_soon(30000)
            self.remember_preference("last_channel", item["id"])
        if not self.tick_job:
            self.tick_job = self.root.after(400, self.session_tick)
        self.queue_place()
        return True

    def arm_series_tracks(self, session, reopened=False):
        playback = session.get("series_tracks")
        if playback is not None:
            if reopened:
                playback = session["series_tracks"] = series_tracks.Playback()
            key = series_tracks.series_key(self.source, session["item"])
            playback.arm(self.series_track_choices.get(key, {}))

    def choose_playback_track(self, kind, track_id, on_result):
        engine, session = self.engine, self.session
        if not engine or not session:
            return
        playback = session.get("series_tracks")
        token = playback.choose(kind) if playback is not None else None
        tracks = engine.tracks(kind) if playback is not None else []
        engine.set_track(kind, track_id)

        def confirm():
            if self.session is not session or self.engine is not engine:
                return
            if playback is not None and (session.get("series_tracks") is not playback or playback.manual[kind] is not token):
                return
            succeeded = engine.current_track(kind) == track_id
            key = series_tracks.series_key(self.source, session["item"]) if playback is not None else None
            if succeeded and key and not (kind == "subtitles" and playback.external_subtitle and track_id >= 0):
                value = series_tracks.identify(kind, tracks, track_id)
                updated = series_tracks.remember(self.series_track_choices, key, kind, value)
                if updated != self.series_track_choices:
                    try:
                        data.write_json(data.STATE.with_name("series-tracks.json"), updated)
                    except OSError:
                        self.toast(T("De spoorkeuze kon niet worden bewaard."), "close")
                    else:
                        self.series_track_choices = updated
            on_result(succeeded)

        self.root.after(400, confirm)

    def play_options(self):
        buffer = int(self.preferences.get("buffer_ms", 3000) or 3000)
        options = [':network-caching={}'.format(buffer), f":live-caching={buffer}", ":http-reconnect"]
        options.append(":avcodec-hw=any" if self.preferences.get("hw_decode", True) else ":avcodec-hw=none")
        return options

    def cancel_reconnect(self):
        if self.reconnect_job is not None:
            self.root.after_cancel(self.reconnect_job)
            self.reconnect_job = None

    def reconnect_status(self, session):
        """Keep status visible until playback resumes or the viewer changes channels."""
        if session.get("reconnecting"):
            return T('Verbinding weggevallen · opnieuw verbinden ({}/3)').format(session["retries"])
        if session.get("recovering"):
            return T("Verbinding herstellen…")
        if session.get("failed"):
            return T("Verbinding weggevallen.")
        return ""

    def schedule_reconnect(self, session):
        if self.session is not session:
            return
        self.cancel_reconnect()
        session["recovering"] = False
        if self.preferences.get("reconnect", True) and session["retries"] < 3:
            session["retries"] += 1
            session["reconnecting"] = True
            if not session["live"]:
                self.toast(self.reconnect_status(session), "refresh")

            def auto_retry():
                if self.session is session:
                    self.reconnect_job = None
                    self.retry(session)

            self.reconnect_job = self.root.after(1500, auto_retry)
            return
        session["reconnecting"] = False
        busy = bool(self.recorders) or (self.remote.running and self.remote.converter)
        self.toast(T("Deze stream start niet · ") + (T("er loopt nog een opname of een stream naar je telefoon")
                                                  if busy else T("probeer een andere zender of herstart Zono")), "close")

    def retry_now(self, session):
        if session is None or self.session is not session or not self.engine or not session.get("failed"):
            return
        self.cancel_reconnect()
        if session["retries"] >= 3:
            session["retries"] = 0  # one explicit request starts a new retry budget
        self.retry(session)

    def retry(self, session):
        if self.session is not session:
            return
        self.reconnect_job = None
        if not self.engine:
            session["reconnecting"] = False
            return
        buffer = session.get("buffer")
        if buffer is not None:
            # Safety first: when a live stream with the pause buffer fails, play it the plain way (as before the
            # buffer existed) and leave the buffer off until Zono restarts.
            session["buffer"] = None
            self.close_quietly(buffer)
            session["url"] = session.get("direct_url") or session["url"]
            session["options"] = self.play_options()
            if not self.buffer_failed:
                self.buffer_failed = True
                data.log_error(f"{datetime.now():%Y-%m-%d %H:%M:%S}  Live pauzeren uitgeschakeld: "
                               f"{session['item'].get('title', '')} speelde niet met de buffer")
        try:
            self.engine.open(session["url"], session["options"])
        except (ValueError, OSError):
            # VLC can reject a restart immediately. Without another timer,
            # failed=True leaves the UI stuck on "reconnecting" indefinitely.
            self.schedule_reconnect(session)
            return
        self.arm_series_tracks(session, reopened=True)
        session.update(failed=False, ended=False, state=None, reconnecting=False, recovering=session["live"])
        session.pop("playing_since", None)
        session.pop("live_opening_since", None)

    def cancel_sleep_timer(self):
        self.sleep_deadline = self.sleep_episode = None

    def set_sleep_timer(self, minutes=None):
        if not self.session:
            return False
        if minutes is None:
            if self.session["live"] or not (self.session["item"].get("series")
                                            or self.session["item"].get("series_sid")):
                return False
            self.sleep_episode = self.session
            self.sleep_deadline = None
        else:
            if minutes not in (15, 30, 60, 90):
                raise ValueError("Unsupported sleep timer duration")
            self.sleep_deadline = monotonic() + minutes * 60
            self.sleep_episode = None
        return True

    def finish_sleep_timer(self, ended=False):
        self.stop_playback(ended=ended)
        self.toast(T("Slaaptimer: afspelen gestopt"), "clock")

    def stop_playback(self, *, ended=False):
        self.cancel_sleep_timer()
        self.cancel_reconnect()
        self.media_keys.set_playback(None)
        if self.pip_window is not None:
            window, self.pip_window = self.pip_window, None
            self.listeners.pop("pip", None)
            try:
                window.destroy()
            except tk.TclError:
                pass
        if self.session and not self.session["live"]:
            self.remember_progress(ended=ended)
        if self.engine:
            self.engine.stop()
        self.close_buffer()
        self.session = None
        self.clear_live_buffers()
        if self.player_close:
            self.player_close(minimize=False)
        self.stage_mode, self.stage_target = "hidden", None
        self.place_stage()
        if self.tab == "live" and not self.detail_item:
            self.render()

    def toggle_media_key(self):
        if self.session and self.engine and self.engine.media_player_get_state(self.engine.player) in (3, 4):
            self.toggle_pause()

    def toggle_pause(self):
        session = self.session
        if self.engine and session and session["live"] and session.get("buffer") is not None \
                and not session["buffer"].local:
            self.go_local(8, paused=True)
            return
        if self.engine and session:
            self.engine.media_player_pause(self.engine.player)

    # ------------------------------------------------------------ live pause / rewind

    def buffer_minutes(self):
        if SAFE_MODE or self.buffer_failed:
            return 0
        try:
            return max(0, int(self.preferences.get("live_buffer_min_v2", 0)))
        except (TypeError, ValueError):
            return 30

    def explain_rewind(self, session):
        if SAFE_MODE:
            text = T("Terugspoelen staat even uit: veilige start. Zet het weer aan bij Instellingen › Afspelen")
        elif self.buffer_failed:
            text = T("Terugspoelen is uitgeschakeld omdat de zender er niet goed mee speelde · herstart Zono om opnieuw te proberen")
        elif not self.buffer_minutes():
            text = T("Terugspoelen is een proefoptie · zet ‘Live tv pauzeren’ aan bij Instellingen › Afspelen")
        else:
            text = T("Terugspoelen lukt niet bij deze zender")
        self.toast(text, "info")

    def leave_safe_mode(self):
        global SAFE_MODE
        SAFE_MODE = False
        self.toast(T("Live pauzeren staat weer aan · geldt vanaf de volgende zender"), "check")
        if self.tab == "settings":
            self.render()

    @staticmethod
    def close_quietly(thing):
        """Stopping a network stream can take VLC a few seconds: do it in the background, never on the screen."""
        def run():
            try:
                thing.close()
            except Exception:
                pass
        threading.Thread(target=run, daemon=True).start()

    def close_buffer(self):
        session = self.session
        if session and session.get("buffer") is not None:
            self.hand_over_recordings(session["buffer"])
            self.close_quietly(session["buffer"])
            session["buffer"] = None

    def stop_shift(self, resume_live=True):
        """Kept for older call sites: rewinding now uses the one and only player."""

    def clear_live_buffers(self):
        """Remove the files of earlier live buffers (the running one is kept)."""
        root = data.STATE.parent / "buffer"
        current = self.session.get("buffer") if self.session else None
        keep = current.root if current is not None else None
        if not root.is_dir():
            return
        for folder in root.iterdir():
            if keep is None or folder != keep:
                shutil.rmtree(folder, ignore_errors=True)

    def live_buffer(self):
        """Seconds of the current live channel that Zono kept (0 when there is no buffer)."""
        session = self.session
        buffer = session.get("buffer") if session else None
        if buffer is None:
            return 0
        try:
            return buffer.seconds_kept()
        except OSError:
            return 0

    def live_offset(self):
        """How many seconds behind live the picture is."""
        session = self.session
        buffer = session.get("buffer") if session else None
        if buffer is None or not buffer.local or not self.engine:
            return 0
        engine = self.engine
        length = engine.media_player_get_length(engine.player)
        moment = engine.media_player_get_time(engine.player)
        if length > 0 and moment >= 0:
            session["offset"] = max(0.0, (length - moment) / 1000)
        return session.get("offset", 0)

    def go_local(self, offset, paused=False):
        """From now on play the saved pieces from disk, `offset` seconds behind live. A small recorder keeps the
        provider stream coming in, so this still uses one connection."""
        session = self.session
        buffer = session.get("buffer") if session else None
        if buffer is None or not self.engine:
            return False
        kept = buffer.seconds_kept()
        if kept < 10:
            self.toast(T("Zono bouwt nog een buffer op · probeer het over een paar seconden"), "clock")
            return False
        offset = max(6, min(offset, kept - 4))
        try:
            buffer.keep_parts()
            self.engine.stop()
            buffer.start_recorder()
            options = [f":adaptive-livedelay={int(offset * 1000)}", ":network-caching=500",
                       ":avcodec-hw=any" if self.preferences.get("hw_decode", True) else ":avcodec-hw=none"]
            self.engine.open(buffer.index_uri(), options)
        except (OSError, ValueError, AttributeError) as error:
            data.log_error(f"Terugspoelen: {error!r}")
            self.toast(T("Terugspoelen lukt nu niet"), "close")
            return False
        session.update(url=buffer.index_uri(), state=None, failed=False, ended=False, offset=offset,
                       options=[":adaptive-livedelay=6000", ":network-caching=500", options[-1]],
                       pause_when_ready=paused)
        self.apply_volume()
        return True

    def live_to(self, offset):
        """Show the live channel `offset` seconds in the past (0 = live)."""
        session = self.session
        buffer = session.get("buffer") if session else None
        if buffer is None or not self.engine:
            return
        if not buffer.local:
            if offset >= 5:
                self.go_local(offset)
            return
        engine = self.engine
        length = engine.media_player_get_length(engine.player)
        if length > 0 and engine.media_player_is_seekable(engine.player):
            target = max(4.0, offset)  # "live" stays a few seconds behind, so the picture never runs dry
            engine.media_player_set_time(engine.player, int(max(0, length - target * 1000)))
            session["offset"] = target
            if engine.media_player_get_state(engine.player) == 4:
                engine.media_player_pause(engine.player)

    def live_seek(self, seconds):
        if not self.session or self.session.get("buffer") is None:
            return
        self.live_to(max(0, min(self.live_buffer() - 4, self.live_offset() - seconds)))

    def apply_volume(self):
        level = 0 if self.muted else self.volume
        if self.engine:
            self.engine.audio_set_volume(self.engine.player, level)

    def set_volume(self, value):
        self.volume, self.muted = int(value), False
        self.apply_volume()

    def toggle_mute(self):
        self.muted = not self.muted
        self.apply_volume()

    def jump(self, seconds):
        if self.engine and self.session and self.session["live"]:
            self.live_seek(seconds)
            return
        if not self.engine or not self.session:
            return
        length = self.engine.media_player_get_length(self.engine.player)
        moment = self.engine.media_player_get_time(self.engine.player)
        if length > 0 and moment >= 0:
            self.engine.media_player_set_time(self.engine.player, max(0, min(length - 1, moment + seconds * 1000)))

    def save_watched(self):
        try:
            data.write_json(data.STATE.with_name("watched.json"), self.watched)
        except OSError:
            pass

    def set_watched(self, item_id, seen=True):
        if seen:
            self.watched[item_id] = int(time())
            self.progress.pop(item_id, None)
        else:
            self.watched.pop(item_id, None)
        self.save_watched()

    def glide(self, canvas, pixels):
        """Scroll a row of cards sideways smoothly instead of jumping."""
        if not canvas.winfo_exists():
            return
        region = canvas.cget("scrollregion").split()
        total = float(region[2]) if len(region) == 4 else 0
        view = canvas.winfo_width()
        if total <= view:
            return
        start = canvas.canvasx(0)
        base = getattr(canvas, "glide_target", start) if getattr(canvas, "glide_job", None) else start
        target = max(0.0, min(total - view, base + pixels))
        canvas.glide_target = target
        if getattr(canvas, "glide_job", None):
            canvas.after_cancel(canvas.glide_job)
        began = monotonic()
        fine_timer(("glide", id(canvas)), True)

        def step():
            if not canvas.winfo_exists():
                fine_timer(("glide", id(canvas)), False)
                return
            self.scrolling_until = monotonic() + 0.3
            progress = min(1.0, (monotonic() - began) / 0.38)  # by the clock: 0.38 s on every PC
            amount = 1 - (1 - progress) ** 3  # ease out
            canvas.xview_moveto((start + (target - start) * amount) / total)
            if progress < 1:
                canvas.glide_job = canvas.after(8, step)
            else:
                canvas.glide_job = None
                canvas.glide_target = target
                fine_timer(("glide", id(canvas)), False)
        step()

    def remember_progress(self, ended=False):
        session = self.session
        if not session or session["live"] or not self.engine or session["item"].get("kind") == "catchup":
            return
        item = session["item"]
        length = self.engine.media_player_get_length(self.engine.player) / 1000
        moment = self.engine.media_player_get_time(self.engine.player) / 1000
        if ended or (length > 0 and (moment >= length - 3 or (length > 300 and moment >= length * 0.93))):
            # finished (the credits count as finished, like Netflix): tick it off and take it out of "Verder kijken"
            self.progress.pop(item["id"], None)
            self.watched[item["id"]] = int(time())
            self.save_watched()
        elif length > 0 and moment >= 3:
            self.progress[item["id"]] = {"item": item, "time": moment, "duration": length,
                                         "updated": int(datetime.now().timestamp() * 1000), "from": "pc"}
        else:
            return
        try:
            self.save_activity()
        except OSError:
            pass
        self.sync_soon()

    def session_tick(self):
        self.tick_job = None
        try:
            self._session_tick()
        except Exception:
            self.report_error(*sys.exc_info())
            if self.session and not self.tick_job:
                self.tick_job = self.root.after(1000, self.session_tick)

    def _session_tick(self):
        session = self.session
        if not session or not self.engine:
            return
        sleep_after_episode = self.sleep_episode is session
        if sleep_after_episode:
            session.pop("count_until", None)
        if self.sleep_deadline is not None and monotonic() >= self.sleep_deadline:
            self.finish_sleep_timer()
            return
        engine = self.engine
        if session.get("await_buffer"):
            buffer = session.get("buffer")
            kept = buffer.seconds_kept() if buffer is not None else 0
            if buffer is not None and kept >= 8:
                hw = ":avcodec-hw=any" if self.preferences.get("hw_decode", True) else ":avcodec-hw=none"
                options = [":adaptive-livedelay=5000", ":network-caching=800", hw]
                engine.open(buffer.index_uri(), options)
                session.update(url=buffer.index_uri(), options=options, await_buffer=None, state=None)
                trace("4K: afspelen vanaf buffer")
            elif buffer is None or buffer.recorder_failed() or monotonic() - session["await_buffer"] > 25:
                # could not build a buffer: just play the channel directly
                session["await_buffer"] = None
                if buffer is not None:
                    self.close_quietly(buffer)
                session["buffer"] = None
                session["options"] = self.play_options()
                session["url"] = session["direct_url"]
                engine.open(session["url"], session["options"])
                trace("4K: buffer lukte niet, rechtstreeks afspelen")
            else:
                session["state"] = session["view_state"] = 1  # "Stream openen…"
                for name, listener in list(self.listeners.items()):
                    try:
                        if listener(self.session) is False:
                            self.listeners.pop(name, None)
                    except tk.TclError:
                        self.listeners.pop(name, None)
                self.tick_job = self.root.after(500, self.session_tick)
                return
        state = engine.media_player_get_state(engine.player)
        if state == 6 and sleep_after_episode:
            self.finish_sleep_timer(ended=True)
            return
        session["state"] = state
        session["view_state"] = state
        self.media_keys.set_playback(session if state in (3, 4) else None)
        buffer = session.get("buffer")
        if buffer is not None and buffer.local:
            if state == 3 and session.get("pause_when_ready"):
                engine.media_player_pause(engine.player)
                session["pause_when_ready"] = False
            if buffer.recorder_failed() and monotonic() - session.get("recorder_retry", 0) > 15 \
                    and session.get("recorder_retries", 0) < 5:  # the provider dropped: reconnect, but calmly
                session["recorder_retry"] = monotonic()
                session["recorder_retries"] = session.get("recorder_retries", 0) + 1
                try:
                    buffer.start_recorder()
                except (OSError, ValueError):
                    pass
        opening_timed_out = False
        # VLC can stay at Opening/Buffering without returning Ended or Error.
        # Leave on-demand playback and the local pause buffer to their own logic.
        if session["live"] and state in (1, 2) and not (buffer is not None and buffer.local):
            now = monotonic()
            opening_timed_out = now - session.setdefault("live_opening_since", now) >= 45
        else:
            session.pop("live_opening_since", None)
        if state == 3:
            if session["live"] and session.get("failed"):
                # If VLC recovers on its own, do not restart a working picture.
                self.cancel_reconnect()
                session.update(failed=False, reconnecting=False)
            session.pop("recovering", None)
            if playback := session.get("series_tracks"):
                playback.apply(engine)
            if session["resume"] and engine.media_player_get_length(engine.player) > 0:
                engine.media_player_set_time(engine.player, int(session["resume"] * 1000))
                session["resume"] = 0
            if monotonic() - session["saved"] > 10:
                session["saved"] = monotonic()
                self.remember_progress()
            session.setdefault("playing_since", monotonic())
            if monotonic() - session["playing_since"] > 30:
                session["retries"] = 0
        elif (state == 7 or (state == 6 and session["live"]) or opening_timed_out) and not session["failed"]:
            session["failed"] = True
            session.pop("playing_since", None)
            trace(f"stream gestopt (status {state}, buffer {'aan' if session.get('buffer') is not None else 'uit'}): "
                  f"{session['item'].get('title', '')}")
            if session["retries"] == 2 and session["live"]:
                data.log_error(f"{datetime.now():%Y-%m-%d %H:%M:%S}  Zender valt telkens weg: {session['item'].get('title', '')} "
                               f"(VLC-status {state}). Speelt er nog iets op een ander toestel? Veel abonnementen laten "
                               f"maar één stream tegelijk toe.")
            self.schedule_reconnect(session)
        elif state == 6 and not session["ended"]:
            session["ended"] = True
            self.remember_progress(ended=True)
            if session["next"] and not session["live"] and self.preferences.get("autonext", True) \
                    and not session.get("count_until"):
                session["count_until"] = monotonic() + 8
        if state in (3, 4) and session["next"] and not session["live"] and not session.get("upnext_dismissed"):
            length = engine.media_player_get_length(engine.player) / 1000
            moment = engine.media_player_get_time(engine.player) / 1000
            left = length - moment
            # the credits, like Netflix: from the last minute (or last 3 %) a "Volgende aflevering" button on the
            # picture; in the last 15 seconds it counts down and starts the next episode by itself
            session["upnext_show"] = length > 300 and 0 < left <= max(60, length * 0.03)
            if session["upnext_show"] and state == 3 and left <= 15 and not sleep_after_episode \
                    and not session.get("count_until") \
                    and self.preferences.get("autonext", True):
                session["count_until"] = monotonic() + max(3, left)
        if session.get("count_until") and monotonic() >= session["count_until"]:
            following, playlist = session["next"], session["playlist"]
            if self.player_view is not None:
                self.open_player(following, playlist, fullscreen=bool(self.player_full))
            else:
                self.play(following, playlist)
                self.toast(T('Volgende: {}').format(elide(following.get('title', ''), 10, S(300), True)), "play")
        for name, listener in list(self.listeners.items()):
            try:
                if listener(self.session) is False:
                    self.listeners.pop(name, None)
            except tk.TclError:
                self.listeners.pop(name, None)
        if self.session:
            self.tick_job = self.root.after(500, self.session_tick)

    # ------------------------------------------------------------ picture-in-picture (separate always-on-top window)

    def move_video(self, hwnd):
        """Re-attach the running video to another window and continue where it was."""
        session, engine = self.session, self.engine
        if not session or not engine:
            return
        moment = engine.media_player_get_time(engine.player) if not session["live"] else -1
        buffer = session.get("buffer")
        if buffer is not None and not buffer.local:
            buffer.keep_parts()
            session["options"] = self.play_options() + [":sout=" + buffer.display_chain(), ":sout-keep"]
        engine.stop()
        engine.set_window(hwnd)
        try:
            engine.open(session["url"], session["options"])
        except (ValueError, OSError):
            return
        if moment and moment > 0:
            session["resume"] = moment / 1000
        self.arm_series_tracks(session, reopened=True)
        session.update(state=None, ended=False, failed=False)
        session.pop("live_opening_since", None)
        self.apply_volume()

    def open_pip(self, automatic=False):
        if not self.session or self.pip_window is not None:
            return
        self.pip_auto = automatic
        if self.player_close:
            self.player_close(minimize=False, keep_mode=True)
        window = tk.Toplevel(self.root, bg="#000000")
        self.pip_window = window
        window.title(f"Zono  ·  {self.session['item'].get('title', '')}")
        width = S(480)
        height = int(width * 9 / 16) + S(44)
        x = window.winfo_screenwidth() - width - S(28)
        y = window.winfo_screenheight() - height - S(80)
        window.geometry(f"{width}x{height}+{x}+{y}")
        window.minsize(S(280), S(200))
        try:
            window.attributes("-topmost", True)
        except tk.TclError:
            pass
        icon = Path(__file__).with_name("Zono.ico")
        if icon.exists():
            try:
                window.iconbitmap(str(icon))
            except tk.TclError:
                pass
        bar = tk.Frame(window, bg=SIDE, height=S(44), padx=S(8))
        bar.pack(side="bottom", fill="x")
        bar.pack_propagate(False)
        surface = tk.Frame(window, bg="#000000", cursor="hand2")
        surface.pack(fill="both", expand=True)
        title = label(bar, elide(self.session["item"].get("title", ""), 10, S(220), True), 10, TEXT, SIDE, True)
        Pill(bar, "", lambda: self.close_pip(stop=True), kind="quiet", icon="close", h=32).pack(side="right")
        Pill(bar, "", lambda: self.close_pip(expand=True), kind="quiet", icon="expand", h=32).pack(side="right")
        play = Pill(bar, "", self.toggle_pause, kind="quiet", icon="pause", h=32)
        play.pack(side="left")
        title.pack(side="left", padx=S(6))

        def update(session):
            if not window.winfo_exists():
                return False
            if session:
                icon_name = "pause" if session.get("state") == 3 else "play"
                if play.opts["icon"] != icon_name:
                    play.update_pill(icon=icon_name)
                title.configure(text=elide(session["item"].get("title", ""), 10, S(220), True))
            return True
        self.listeners["pip"] = update
        window.protocol("WM_DELETE_WINDOW", lambda: self.close_pip())
        window.bind("<space>", lambda _: self.toggle_pause())
        window.bind("<Escape>", lambda _: self.close_pip())
        surface.bind("<Double-Button-1>", lambda _: self.close_pip(expand=True))
        window.update_idletasks()
        self.stage_mode, self.stage_target = "pip", None
        self.place_stage()
        self.move_video(surface.winfo_id())

    def close_pip(self, expand=False, stop=False, mode="mini", target=None):
        window = self.pip_window
        if window is None:
            return
        self.pip_window = None
        self.listeners.pop("pip", None)
        if stop:
            try:
                window.destroy()
            except tk.TclError:
                pass
            self.stop_playback()
            return
        self.root.update_idletasks()
        self.move_video(self.stage.winfo_id())
        try:
            window.destroy()
        except tk.TclError:
            pass
        if self.root.state() == "iconic":
            self.root.deiconify()
        if expand and self.session:
            self.expand_player()
        else:
            self.set_stage(mode, target)

    def root_state_changed(self, event):
        if event.widget is not self.root:
            return
        if self.root.state() == "iconic":
            if self.session and self.pip_window is None and self.preferences.get("auto_pip", True) \
                    and self.session.get("state") == 3:
                self.root.after(150, lambda: self.open_pip(automatic=True))
        elif self.pip_window is not None and self.preferences.get("auto_pip", True) and getattr(self, "pip_auto", False):
            self.close_pip()

    def set_stage(self, mode, target=None):
        if self.pip_window is not None and mode in ("slot", "full"):
            self.close_pip(mode=mode, target=target)
            return
        self.stage_mode, self.stage_target = mode, target
        self.place_stage()
        for delay in (150, 450):
            self.root.after(delay, self.queue_place)

    def queue_place(self):
        self.queue_search_look()
        self.near_the_end()
        if not self.place_job:
            self.place_job = self.root.after(30, self.place_stage)

    def near_the_end(self):
        """Scrolled close to the bottom of a grid with more titles: add the next ones (no button press needed)."""
        grow = getattr(self, "grow_page", None)
        if grow is None or getattr(self, "grow_job", None) or self.deferred:
            return  # still building the page: it is short for a moment, that is not "scrolled to the end"
        try:
            if self.catalogue_return_scroll is not None:
                saved, = self.catalogue_return_scroll
                if saved is None or saved == self.canvas.canvasy(0):
                    return  # restoring the old position must not load a new page by itself
                self.catalogue_return_scroll = None  # normal auto-pagination resumes once the user scrolls
            bottom = self.canvas.yview()[1]
            box = self.canvas.bbox("all")
        except tk.TclError:
            return
        if box and box[3] > self.canvas.winfo_height() * 1.2 and bottom >= 0.9:
            def run():
                self.grow_job = None
                if self.grow_page is grow:
                    grow()
            self.grow_job = self.root.after(120, run)

    def place_stage(self):
        self.place_job = None
        if not hasattr(self, "stage"):
            return
        if not self.slot_controls_active():
            self.stop_slot_controls()
        if (self.picker is not None and self.picker.winfo_exists()) or (self.sheet_close and not self.player_view) \
                or self.trailer_view is not None or self.multiview is not None:
            self.stage.place_forget()
            self.mini.place_forget()
            return
        if not self.session or self.stage_mode in ("hidden", "pip"):
            self.stage.place_forget()
            self.mini.place_forget()
            return
        target = self.stage_target
        if self.stage_mode in ("slot", "full"):
            if target is None or not target.winfo_exists():
                self.stage_mode, self.stage_target = "mini", None
            elif not target.winfo_ismapped() or target.winfo_width() <= 1:
                self.stage.place_forget()
                self.mini.place_forget()
                self.root.after(60, self.queue_place)
                return
            else:
                x = target.winfo_rootx() - self.root.winfo_rootx()
                y = target.winfo_rooty() - self.root.winfo_rooty()
                w, h = target.winfo_width(), target.winfo_height()
                visible = True
                if self.stage_mode == "slot":
                    top = self.main.winfo_rooty() - self.root.winfo_rooty()
                    visible = y >= top - S(4) and y + h <= top + self.main.winfo_height() + S(4) and not self.sheet_close
                if visible:
                    self.mini.place_forget()
                    self.stage.place(x=x, y=y, relx=0, rely=0, width=w, height=h, anchor="nw")
                    self.stage.lift()
                    if self.slot_controls_active() and self.slot_poll is None:
                        self.slot_poll = self.root.after(16, self.poll_slot_controls)
                    return
        self.stop_slot_controls()
        width = S(384)
        height = int(width * 9 / 16)
        margin, bar = S(20), S(50)
        self.stage.place(relx=1, rely=1, x=-margin, y=-(margin + bar), width=width, height=height, anchor="se")
        self.mini.place(relx=1, rely=1, x=-margin, y=-margin, width=width, height=bar, anchor="se")
        self.stage.lift()
        self.mini.lift()

    def stage_click(self, _=None):
        if self.stage_mode == "full" and self.player_show:
            self.player_show()
        elif self.stage_mode not in ("full", "slot"):
            self.expand_player()

    def stage_double(self, _=None):
        if self.stage_mode == "full" and self.player_full_toggle:
            self.player_full_toggle()
        elif self.stage_mode == "slot" and not self.slot_controls_active():
            self.expand_player(fullscreen=True)

    def slot_controls_active(self):
        return bool(self.stage_mode == "slot" and self.session and self.session["live"]
                    and self.stage_target is not None and not self.picker and not self.sheet_close
                    and self.trailer_view is None and self.multiview is None)

    def slot_video_release(self, event):
        # With Win32 VLC the native child can receive the event instead of Tk.
        # Let the native pointer handle both windows, never count a click twice.
        if self.slot_native is None and self.slot_controls_active():
            self.slot_click_at((event.x_root, event.y_root))

    def slot_click_at(self, point):
        session = self.session
        if not self.slot_controls_active():
            return
        previous = self.slot_click_point
        delay, radius = (self.slot_native.double_ms, self.slot_native.double_dist) if self.slot_native else (500, (4, 4))
        if self.slot_click_job is not None:
            self.root.after_cancel(self.slot_click_job)
            same_session = self.slot_click_session is session
            self.slot_click_job = self.slot_click_point = self.slot_click_session = None
            if same_session:
                if previous is not None and all(abs(a - b) <= n for a, b, n in zip(point, previous, radius)):
                    self.expand_player(fullscreen=True)
                    return
                self.toggle_pause()

        def pause():
            self.slot_click_job = self.slot_click_point = self.slot_click_session = None
            if self.session is session and self.slot_controls_active():
                self.toggle_pause()

        self.slot_click_point, self.slot_click_session = point, session
        self.slot_click_job = self.root.after(delay, pause)

    def stop_slot_controls(self):
        if self.slot_poll is not None:
            self.root.after_cancel(self.slot_poll)
            self.slot_poll = None
        if self.slot_click_job is not None:
            self.root.after_cancel(self.slot_click_job)
            self.slot_click_job = self.slot_click_point = self.slot_click_session = None
        if self.slot_overlay_shown:
            self.slot_overlay.withdraw()
            self.slot_overlay_shown = False
        self.slot_press.down = self.slot_press.origin = None

    def poll_slot_controls(self):
        self.slot_poll = None
        if not self.slot_controls_active() or not self.stage.winfo_ismapped():
            self.stop_slot_controls()
            return
        if self.slot_native:
            overlay = self.slot_overlay.winfo_id() if self.slot_overlay_shown else 0
            down, over, point = self.slot_native.sample(self.stage.winfo_id(), overlay)
            if self.slot_press.sample(down, over, point, self.slot_native.drag):
                self.slot_click_at(point)
                if not self.slot_controls_active():
                    self.stop_slot_controls()
                    return
        else:
            hit = self.root.winfo_containing(*self.stage.winfo_pointerxy())
            over = hit is self.stage or (self.slot_overlay_shown and hit in (self.slot_overlay, self.slot_button))
        if over:
            self.show_slot_control()
        elif self.slot_overlay_shown:
            self.slot_overlay.withdraw()
            self.slot_overlay_shown = False
        self.slot_poll = self.root.after(16 if self.slot_native else 40, self.poll_slot_controls)

    def show_slot_control(self):
        """A separate non-activating popup stays above VLC's native child window."""
        if self.slot_overlay is None:
            self.slot_overlay = shell = tk.Toplevel(self.root, bg="#111116")
            shell.withdraw()
            shell.overrideredirect(True)
            shell.transient(self.root)
            shell.attributes("-alpha", 0.88)
            self.slot_button = Pill(shell, "", kind="bare", icon="pause", bg="#111116", h=60, width=60)
            self.slot_button.configure(cursor="hand2")
            self.slot_button.pack(fill="both", expand=True)
            self.slot_button.bind("<ButtonRelease-1>", self.slot_video_release)
        shell = self.slot_overlay
        state = self.session.get("view_state", self.session.get("state"))
        icon = "pause" if state == 3 else "play"
        if self.slot_button.opts["icon"] != icon:
            self.slot_button.update_pill(icon=icon)
        w, h = self.slot_button.winfo_reqwidth(), self.slot_button.winfo_reqheight()
        x = self.stage.winfo_rootx() + (self.stage.winfo_width() - w) // 2
        y = self.stage.winfo_rooty() + (self.stage.winfo_height() - h) // 2
        geometry = f"{w}x{h}+{x}+{y}"
        if self.slot_overlay_geometry != geometry:
            shell.geometry(geometry)
            self.slot_overlay_geometry = geometry
        if not self.slot_overlay_shown:
            shell.deiconify()
            ui.window_style(shell, rounded=True, no_activate=True)
            shell.lift()
            self.slot_overlay_shown = True

    def expand_player(self, fullscreen=False):
        if self.session:
            self.open_player(self.session["item"], self.session["playlist"], fullscreen=fullscreen)

    def find_episodes(self, session):
        """An episode started from "Verder kijken", Downloads or search has no episode list yet: fetch the series,
        so "Volgende aflevering" works like on Netflix."""
        session["looked_up"] = True
        item = session["item"]
        if not self.source:
            return
        sid = item.get("series_sid")
        if not sid:
            name = str(item.get("series", "")).casefold()
            match = next((s for s in self.by_kind.get("series", [])
                          if name and name in (str(s.get("title", "")).casefold(), str(s.get("raw_title", "")).casefold())), None)
            sid = match.get("sid") if match else None
            image = match.get("image", "") if match else ""
        else:
            image = item.get("image", "")
        if not sid:
            return
        source = self.source

        def done(rows):
            if self.session is not session or not rows:
                return
            for row in rows:
                row.setdefault("series", item.get("series", ""))
                row.setdefault("series_sid", sid)
                row.setdefault("image", image or item.get("image", ""))
            position = next((i for i, r in enumerate(rows) if r.get("id") == item.get("id")), -1)
            if position < 0:  # same episode, other link: match on title within the season
                position = next((i for i, r in enumerate(rows) if r.get("title") == item.get("title")
                                 and r.get("group") == item.get("group")), -1)
            if position < 0:
                return
            if not item.get("series_sid"):
                session["item"] = dict(item, series_sid=sid)
                if "series_tracks" not in session:
                    session["series_tracks"] = series_tracks.Playback()
                self.arm_series_tracks(session)
            session.update(playlist=rows, position=position,
                           previous=rows[position - 1] if position > 0 else None,
                           next=rows[position + 1] if position < len(rows) - 1 else None)
            if session["next"] and self.player_view is not None and self.session is session:
                self.open_player(item, rows, fullscreen=bool(self.player_full))  # rebuild the buttons, video keeps going
        self.run(lambda: data.episodes(source, sid), done, lambda _: None)

    def open_player(self, item, playlist=None, fullscreen=False):
        """Full-window player inside the app. Leaving it keeps the video playing in the mini player."""
        if self.sheet_close:
            self.sheet_close()
        if self.player_close:
            self.player_close(minimize=False, keep_mode=True)
        same = bool(self.session and self.session["item"].get("id") == item.get("id"))
        if not same and not self.play(item, playlist):
            return
        session = self.session
        if item.get("series") and not session["next"] and not session.get("looked_up"):
            self.find_episodes(session)
        live = session["live"]
        window = tk.Frame(self.root, bg=BG)
        window.place(x=0, y=0, relwidth=1, relheight=1)
        window.lift()
        self.player_view = window
        state = {"full": False, "hide": None, "closing": False, "guide": None}
        window.configure(bg="#000000")
        header = tk.Frame(window, bg="#000000", padx=S(14), pady=S(10))
        header.pack(fill="x")
        controls = tk.Frame(window, bg="#000000", padx=S(14), pady=S(6))
        controls.pack(side="bottom", fill="x")
        video = tk.Frame(window, bg="#000000")
        video.pack(fill="both", expand=True)
        video.bind("<Configure>", lambda _: self.queue_place())
        Pill(header, "", lambda: close(), kind="bare", icon="back", h=46, bg="#000000").pack(side="left")
        Pill(header, "", lambda: self.stop_playback(), kind="bare", icon="close", h=46, bg="#000000").pack(side="right")
        status = label(header, "", 10, ACCENT_SOFT, "#000000", wraplength=S(420), justify="right")
        retry_button = Pill(header, T("Nu opnieuw proberen"), lambda: self.retry_now(session),
                            kind="ghost", icon="refresh", h=32, bg="#000000")
        status.pack(side="right", padx=S(12))

        def switch_to(other):
            if other:
                self.open_player(other, session["playlist"], fullscreen=state["full"])

        def set_full(flag):
            state["full"] = flag
            self.player_full = flag
            try:
                self.root.attributes("-fullscreen", flag)
            except tk.TclError:
                pass
            if flag:
                if not live or not self.reconnect_status(session):
                    header.pack_forget()
                schedule_hide()
            else:
                # in full screen the controls may be hidden (unpacked): put them back first, then the header above them
                show_controls()
                anchor = controls if controls.winfo_manager() == "pack" else video
                header.pack(side="top", fill="x", before=anchor)
            self.queue_place()

        def show_controls(_=None):
            if not window.winfo_exists():
                return
            if not controls.winfo_ismapped():
                controls.pack(side="bottom", fill="x", before=video)
                self.queue_place()
            for widget in (window, self.stage):
                try:
                    widget.configure(cursor="")
                except tk.TclError:
                    pass
            schedule_hide()

        def schedule_hide():
            if state["hide"]:
                window.after_cancel(state["hide"])
                state["hide"] = None
            if state["full"]:
                state["hide"] = window.after(2600, hide)

        def hide():
            state["hide"] = None
            if state["full"] and window.winfo_exists():
                controls.pack_forget()
                self.queue_place()
                for widget in (window, self.stage):
                    try:
                        widget.configure(cursor="none")
                    except tk.TclError:
                        pass

        def floating_panel(width, corner="right", alpha=0.86):
            """A see-through panel that floats over the video, so the picture keeps its size."""
            shell = tk.Toplevel(window, bg=SIDE)
            shell.withdraw()
            shell.overrideredirect(True)
            try:
                shell.attributes("-alpha", alpha)
            except tk.TclError:
                pass
            panel = tk.Frame(shell, bg=SIDE, padx=S(20), pady=S(18))
            panel.pack(fill="both", expand=True)
            panel.shell = shell
            shell.bind("<MouseWheel>", self.wheel)
            shell.bind("<Button-4>", lambda e: self.wheel(e, 120))
            shell.bind("<Button-5>", lambda e: self.wheel(e, -120))
            last = {"geometry": None, "shown": False}

            def follow():
                if not shell.winfo_exists():
                    return
                visible = video.winfo_ismapped() and self.root.state() != "iconic" and window.winfo_exists()
                if not visible:
                    if last["shown"]:
                        shell.withdraw()
                        last["shown"] = False
                else:
                    margin = S(14)
                    if corner == "card":
                        w, h = shell.winfo_reqwidth(), shell.winfo_reqheight()
                        x = video.winfo_rootx() + video.winfo_width() - w - S(28)
                        y = video.winfo_rooty() + video.winfo_height() - h - S(28)
                    else:
                        w = min(S(width), max(S(200), video.winfo_width() - 2 * margin))
                        h = max(S(160), video.winfo_height() - 2 * margin)
                        x = video.winfo_rootx() + video.winfo_width() - w - margin
                        y = video.winfo_rooty() + margin
                    geometry = f"{w}x{h}+{x}+{y}"
                    if geometry != last["geometry"]:
                        shell.geometry(geometry)
                        last["geometry"] = geometry
                    if not last["shown"]:
                        shell.deiconify()
                        ui.window_style(shell, rounded=True, no_activate=True)
                        last["shown"] = True
                    shell.lift()
                shell.after(150, follow)
            shell.after(10, follow)
            return panel

        def close_panel():
            if state["guide"] is not None and state["guide"].winfo_exists():
                shell = getattr(state["guide"], "shell", None)
                state["guide"].destroy()
                if shell is not None and shell.winfo_exists():
                    shell.destroy()
            state["guide"] = None
            state["panel"] = None
            self.queue_place()

        def toggle_cast():
            if state.get("panel") == "cast":
                close_panel()
                return
            close_panel()
            panel = floating_panel(380)
            state["guide"], state["panel"] = panel, "cast"
            self.queue_place()
            top = tk.Frame(panel, bg=SIDE)
            top.pack(fill="x")
            label(top, T("Casten"), 14, TEXT, SIDE, True).pack(side="left")
            Pill(top, "", close_panel, kind="ghost", icon="close", h=32).pack(side="right")
            body = tk.Frame(panel, bg=SIDE)
            body.pack(fill="both", expand=True, pady=(S(10), 0))

            def section(title):
                label(body, title, 8, DIM, SIDE, True).pack(anchor="w", pady=(S(12), S(6)))

            def render_panel(devices=None, searching=False):
                if not body.winfo_exists():
                    return
                for child in body.winfo_children():
                    child.destroy()
                if self.casting:
                    device = self.casting["device"]
                    box = tk.Frame(body, bg=RAISED, padx=S(14), pady=S(12))
                    box.pack(fill="x", pady=(S(6), 0))
                    label(box, T("SPEELT AF OP"), 8, ACCENT_SOFT, RAISED, True).pack(anchor="w")
                    label(box, elide(device["name"], 12, S(300), True), 12, TEXT, RAISED, True).pack(anchor="w")
                    label(box, elide(self.casting["title"], 10, S(300)), 10, MUTED, RAISED).pack(anchor="w")
                    buttons = tk.Frame(box, bg=RAISED)
                    buttons.pack(anchor="w", pady=(S(10), 0))
                    Pill(buttons, "", lambda: self.run(lambda: cast.pause(device), lambda _: None, lambda _: None),
                         kind="ghost", icon="pause", h=36).pack(side="left")
                    Pill(buttons, "", lambda: self.run(lambda: cast.resume(device), lambda _: None, lambda _: None),
                         kind="ghost", icon="play", h=36).pack(side="left", padx=S(8))
                    Pill(buttons, T("Stoppen op tv"), lambda: stop_cast(device), kind="danger", icon="close", h=36).pack(side="left")
                section(T("TV'S IN JE NETWERK"))
                if searching:
                    label(body, T("Zoeken naar tv's…"), 10, MUTED, SIDE).pack(anchor="w")
                elif not devices:
                    label(body, T("Geen tv gevonden. Staat je tv aan en zit hij op hetzelfde wifi? Bij een LG-tv: zet in Instellingen › "
                          "Algemeen › Apparaten de optie ‘LG Connect Apps’ (of ‘Scherm delen’) aan."), 10, MUTED, SIDE,
                          wraplength=S(320), justify="left").pack(anchor="w")
                for device in devices or []:
                    line = tk.Frame(body, bg=SIDE, padx=S(10), pady=S(9), cursor="hand2")
                    line.pack(fill="x", pady=1)
                    tk.Label(line, image=ui.pill_photo(icon="tv", kind="ghost", h=34, hover=False, disabled=False),
                             bg=SIDE).pack(side="left")
                    texts = tk.Frame(line, bg=SIDE)
                    texts.pack(side="left", padx=S(10))
                    label(texts, elide(device["name"], 11, S(250), True), 11, TEXT, SIDE, True).pack(anchor="w")
                    if device.get("model"):
                        label(texts, elide(device["model"], 9, S(250)), 9, MUTED, SIDE).pack(anchor="w")
                    ui.bind_hover(line, lambda l=line: ui.set_bg(l, RAISED), lambda l=line: ui.set_bg(l, SIDE))
                    ui.bind_click(line, lambda d=device: start_cast(d))
                if not searching:
                    Pill(body, T("Opnieuw zoeken"), search, kind="quiet", icon="refresh", h=34, padx=12).pack(anchor="w", pady=(S(6), 0))
                section("APPLE TV")
                label(body, T("Open Zono op je iPhone en tik in de speler op het AirPlay-icoon."), 10, SOFT, SIDE,
                      wraplength=S(320), justify="left").pack(anchor="w")
                if self.remote.running:
                    self.share_qr(body, SIDE, 150).pack(anchor="w", pady=(S(10), 0))
                else:
                    Pill(body, T("QR-code voor iPhone tonen"), lambda: (self.set_sharing(True), render_panel(devices)),
                         kind="ghost", icon="phone", h=38, padx=14).pack(anchor="w", pady=(S(10), 0))

            def search():
                render_panel(searching=True)
                self.run(lambda: cast.discover(), lambda found: render_panel(found),
                         lambda _: render_panel([]))

            def start_cast(device):
                current = self.session
                if not current:
                    return
                title = current["item"].get("title", "Zono")
                self.toast(T('Verbinden met {}…').format(elide(device['name'], 10, S(240), True)), "cast")

                def done(_):
                    self.casting = {"device": device, "title": title}
                    if self.engine and current.get("state") == 3:
                        self.toggle_pause()
                    self.toast(T('Speelt af op {}').format(elide(device['name'], 10, S(260), True)), "cast")
                    render_panel(state.get("devices"))

                def failed(error):
                    self.toast(T("De tv weigerde deze stream. Probeer een andere zender of film."), "close")
                self.run(lambda: cast.play(device, current["url"], title), done, failed)

            def stop_cast(device):
                self.casting = None
                self.run(lambda: cast.stop(device), lambda _: None, lambda _: None)
                render_panel(state.get("devices"))
                self.toast(T("Casten gestopt"), "cast")

            original_render = render_panel

            def render_panel(devices=None, searching=False):
                if devices is not None:
                    state["devices"] = devices
                original_render(devices if devices is not None else state.get("devices"), searching)
            search()

        def toggle_sleep_timer():
            if state.get("panel") == "sleep":
                close_panel()
                return
            close_panel()
            panel = floating_panel(390)
            state["guide"], state["panel"] = panel, "sleep"
            self.queue_place()
            top = tk.Frame(panel, bg=SIDE)
            top.pack(fill="x")
            label(top, T("Slaaptimer"), 14, TEXT, SIDE, True).pack(side="left")
            Pill(top, "", close_panel, kind="ghost", icon="close", h=32).pack(side="right")
            description = T("Niet ingesteld")
            if self.sleep_episode is session:
                description = T("Stopt na deze aflevering")
            elif self.sleep_deadline is not None:
                remaining = max(1, int((self.sleep_deadline - monotonic() + 59) // 60))
                description = T("Stopt over ongeveer {} min").format(remaining)
            label(panel, description, 10, MUTED, SIDE).pack(anchor="w", pady=(S(4), S(10)))

            def select_timer(minutes):
                if self.set_sleep_timer(minutes):
                    sleep_button.update_pill(kind="accent")
                    close_panel()
                    self.toast(T("Slaaptimer ingesteld"), "clock")

            row = tk.Frame(panel, bg=SIDE)
            row.pack(fill="x")
            for minutes in (15, 30, 60, 90):
                Pill(row, f"{minutes} min", lambda m=minutes: select_timer(m),
                     kind="ghost", h=34, padx=8).pack(side="left", padx=(0, S(4)))
            if not live and (item.get("series") or item.get("series_sid")):
                Pill(panel, T("Na deze aflevering"), lambda: select_timer(None),
                     kind="ghost", h=34).pack(anchor="w", pady=(S(6), 0))
            if self.sleep_deadline is not None or self.sleep_episode is session:
                def cancel():
                    self.cancel_sleep_timer()
                    sleep_button.update_pill(kind="bare")
                    close_panel()
                    self.toast(T("Slaaptimer geannuleerd"), "clock")
                Pill(panel, T("Slaaptimer annuleren"), cancel,
                     kind="ghost", h=34).pack(anchor="w", pady=(S(6), 0))

        def toggle_tracks():
            if state.get("panel") == "tracks":
                close_panel()
                return
            close_panel()
            panel = floating_panel(360)
            state["guide"], state["panel"] = panel, "tracks"
            self.queue_place()
            top = tk.Frame(panel, bg=SIDE)
            top.pack(fill="x")
            label(top, T("Ondertitels en audio"), 14, TEXT, SIDE, True).pack(side="left")
            Pill(top, "", close_panel, kind="ghost", icon="close", h=32).pack(side="right")
            scroller = tk.Canvas(panel, bg=SIDE, highlightthickness=0, bd=0, yscrollincrement=S(12))
            scroller.pack(fill="both", expand=True, pady=(S(12), 0))
            body = tk.Frame(scroller, bg=SIDE)
            body_id = scroller.create_window(0, 0, window=body, anchor="nw")
            body.bind("<Configure>", lambda _: scroller.configure(scrollregion=(0, 0, body.winfo_reqwidth(), body.winfo_reqheight())))
            scroller.bind("<Configure>", lambda e: scroller.itemconfigure(body_id, width=e.width))
            self.panel_scroller = scroller
            note = {"text": ""}

            def choose(kind, track_id):
                def checked(succeeded):
                    if body.winfo_exists():
                        note["text"] = "" if succeeded else T("Dit spoor kon niet worden ingeschakeld. Probeer een ander spoor.")
                        fill(99)
                self.choose_playback_track(kind, track_id, checked)

            def add_external(engine, path):
                if not engine.add_subtitle(path):
                    return False
                if self.session and (playback := self.session.get("series_tracks")):
                    playback.add_external()
                return True

            def load_file():
                engine = self.engine
                if not engine:
                    return
                chosen = filedialog.askopenfilename(parent=self.root, title=T("Ondertitelbestand kiezen"),
                                                    filetypes=[(T("Ondertitels"), "*.srt *.ass *.ssa *.vtt *.sub"),
                                                               (T("Alle bestanden"), "*.*")])
                if not chosen:
                    return
                if add_external(engine, chosen):
                    note["text"] = ""
                    self.toast(T("Ondertitels geladen"), "cc")
                    body.after(800, lambda: fill(99))
                else:
                    note["text"] = T("Dit bestand kon niet als ondertitel worden geladen.")
                    fill(99)

            online = {"results": None, "status": "", "busy": False}

            def online_part():
                """Search OpenSubtitles for the title that is playing (when a key is set)."""
                key = str(self.preferences.get("opensubtitles_key") or "").strip()
                label(body, T("ONLINE ZOEKEN"), 8, DIM, SIDE, True).pack(anchor="w", pady=(S(18), S(4)))
                if not key:
                    label(body, T("Zet een gratis OpenSubtitles-sleutel bij Instellingen om hier ondertitels te zoeken."),
                          9, MUTED, SIDE, wraplength=S(300), justify="left").pack(anchor="w")
                    return
                Pill(body, T("Zoeken op OpenSubtitles"), online_search, kind="ghost", icon="search", h=36,
                     padx=12).pack(anchor="w")
                if online["status"]:
                    label(body, online["status"], 9, MUTED, SIDE, wraplength=S(300), justify="left").pack(
                        anchor="w", pady=(S(6), 0))
                for result in online["results"] or []:
                    line = tk.Frame(body, bg=SIDE, padx=S(10), pady=S(7), cursor="hand2")
                    line.pack(fill="x", pady=1)
                    label(line, result["language"].upper(), 8, ACCENT_SOFT, SIDE, True, width=3).pack(side="left")
                    label(line, elide(result["name"] or T("Ondertitels"), 9, S(230)), 9, SOFT, SIDE).pack(side="left")
                    ui.bind_hover(line, lambda l=line: ui.set_bg(l, "#1c1c24"), lambda l=line: ui.set_bg(l, SIDE))
                    ui.bind_click(line, lambda r=result: online_fetch(r))

            def online_search():
                if online["busy"]:
                    return
                key = str(self.preferences.get("opensubtitles_key") or "").strip()
                current = self.session["item"] if self.session else item
                raw = str(current.get("raw_title") or current.get("title") or "")
                season, episode = subtitles.episode_numbers(raw)
                name = str(current.get("series") or raw) if season else raw
                language = self.preferences.get("subtitle_language") or i18n.CODE
                online.update(busy=True, results=None, status=T("Zoeken…"))
                fill(99)

                def found(results):
                    online.update(busy=False, results=results,
                                  status="" if results else T("Geen ondertitels gevonden in deze taal."))
                    fill(99)
                self.run(lambda: subtitles.search(key, name, language, year=tmdb.year_of(raw), season=season,
                                                  episode=episode), found, online_failed)

            def online_fetch(result):
                if online["busy"]:
                    return
                key = str(self.preferences.get("opensubtitles_key") or "").strip()
                online.update(busy=True, status=T("Downloaden…"))
                fill(99)

                session = self.session

                def loaded(path):
                    if self.session is not session or not body.winfo_exists():
                        return
                    online.update(busy=False, status="")
                    engine = self.engine
                    if engine and add_external(engine, str(path)):
                        self.toast(T("Ondertitels geladen"), "cc")
                        body.after(800, lambda: fill(99))
                    else:
                        online_failed(ValueError(T("Dit bestand kon niet als ondertitel worden geladen.")))
                folder = data.STATE.parent / "subtitles"
                self.run(lambda: subtitles.download(key, result, folder), loaded, online_failed)

            def online_failed(error):
                limit = isinstance(error, subtitles.LimitReached)
                online.update(busy=False, status=T("Je hebt het maximum aantal downloads voor vandaag bereikt.")
                              if limit else T("OpenSubtitles antwoordde niet: {}").format(error_text(error)))
                if body.winfo_exists():
                    fill(99)

            def fill(attempt=0):
                if not body.winfo_exists():
                    return
                for child in body.winfo_children():
                    child.destroy()
                engine = self.engine
                found = False
                if note["text"]:
                    label(body, note["text"], 10, "#ff8a95", SIDE, wraplength=S(300), justify="left").pack(anchor="w", pady=(0, S(6)))
                for kind, heading in (("audio", T("AUDIO")), ("subtitles", T("ONDERTITELS"))):
                    tracks = engine.tracks(kind) if engine else []
                    if not tracks:
                        continue
                    found = True
                    current = engine.current_track(kind)
                    label(body, heading, 8, DIM, SIDE, True).pack(anchor="w", pady=(S(10), S(4)))
                    for track_id, name in tracks:
                        name = T("Uit") if name.casefold() in ("disable", "disabled") else name
                        active = track_id == current
                        line = tk.Frame(body, bg=RAISED if active else SIDE, padx=S(10), pady=S(8), cursor="hand2")
                        line.pack(fill="x", pady=1)
                        label(line, "✓" if active else "", 10, ACCENT_SOFT, line.cget("bg"), True, width=2).pack(side="left")
                        label(line, elide(name, 10, S(260), active), 10, TEXT if active else SOFT,
                              line.cget("bg"), active).pack(side="left")
                        ui.bind_hover(line, lambda l=line, a=active: ui.set_bg(l, RAISED if a else "#1c1c24"),
                                      lambda l=line, a=active: ui.set_bg(l, RAISED if a else SIDE))
                        ui.bind_click(line, lambda k=kind, t=track_id: choose(k, t))
                waiting = attempt < 12
                if not found:
                    label(body, T("Sporen laden…") if waiting else T("Deze stream heeft geen extra audio of ingebouwde ondertitels."),
                          10, MUTED, SIDE, wraplength=S(300), justify="left").pack(anchor="w")
                session = self.session
                if session and not session["live"]:
                    label(body, T("EIGEN ONDERTITELS"), 8, DIM, SIDE, True).pack(anchor="w", pady=(S(18), S(4)))
                    label(body, T("Heb je een .srt-bestand voor deze film of aflevering? Laad het hier."), 9, MUTED, SIDE,
                          wraplength=S(300), justify="left").pack(anchor="w", pady=(0, S(8)))
                    Pill(body, T("Ondertitelbestand openen"), load_file, kind="ghost", icon="cc", h=36, padx=12).pack(anchor="w")
                    online_part()
                scroller.yview_moveto(0) if attempt == 0 else None
                if not found and waiting:
                    body.after(1000, lambda: fill(attempt + 1))
            fill()

        def toggle_replay():
            if state.get("panel") == "replay":
                close_panel()
                return
            close_panel()
            panel = floating_panel(380)
            state["guide"], state["panel"] = panel, "replay"
            self.queue_place()
            top = tk.Frame(panel, bg=SIDE)
            top.pack(fill="x")
            label(top, T("Terugkijken"), 14, TEXT, SIDE, True).pack(side="left")
            Pill(top, "", close_panel, kind="ghost", icon="close", h=32).pack(side="right")
            label(panel, elide(item["title"], 10, S(300)), 10, MUTED, SIDE).pack(anchor="w", pady=(S(2), S(10)))
            holder = tk.Frame(panel, bg=SIDE)
            holder.pack(fill="both", expand=True)
            listing = tk.Canvas(holder, bg=SIDE, highlightthickness=0)
            scroll = ttk.Scrollbar(holder, orient="vertical", command=listing.yview, style="Zono.Vertical.TScrollbar")
            scroll.pack(side="right", fill="y")
            listing.pack(side="left", fill="both", expand=True)
            listing.configure(yscrollcommand=scroll.set)
            rows = tk.Frame(listing, bg=SIDE)
            listing.create_window(0, 0, window=rows, anchor="nw", width=S(320))
            rows.bind("<Configure>", lambda _: listing.configure(scrollregion=listing.bbox("all")))
            listing.bind("<MouseWheel>", lambda e: listing.yview_scroll(-int(e.delta / 120) * 2, "units"))
            label(rows, T("Programma’s laden…"), 10, MUTED, SIDE).pack(anchor="w")

            def fill(entries):
                if not rows.winfo_exists():
                    return
                for child in rows.winfo_children():
                    child.destroy()
                past = [e for e in entries if self.archivable(item, e)]
                past.sort(key=lambda e: -e["start"])
                today = datetime.now().date()
                heading = None
                for entry in past[:80]:
                    day = datetime.fromtimestamp(entry["start"]).date()
                    name = T("Vandaag") if day == today else T("Gisteren") if (today - day).days == 1 else day.strftime("%d/%m")
                    if name != heading:
                        heading = name
                        label(rows, name.upper(), 8, DIM, SIDE, True).pack(anchor="w", pady=(S(10), S(4)))
                    line = tk.Frame(rows, bg=SIDE, padx=S(10), pady=S(8), cursor="hand2")
                    line.pack(fill="x", pady=1)
                    label(line, hhmm(entry["start"]), 10, ACCENT_SOFT, SIDE, True, width=6, anchor="w").pack(side="left", anchor="n")
                    label(line, elide(entry["title"] or T("Programma"), 10, S(220)), 10, TEXT, SIDE).pack(side="left", anchor="n")
                    ui.bind_hover(line, lambda l=line: ui.set_bg(l, RAISED), lambda l=line: ui.set_bg(l, SIDE))
                    ui.bind_click(line, lambda e=entry: self.play_catchup(item, e))
                    for widget in (line, *line.winfo_children()):
                        widget.bind("<MouseWheel>", lambda e: listing.yview_scroll(-int(e.delta / 120) * 2, "units"))
                if not past:
                    label(rows, T("Er zijn (nog) geen programma’s om terug te kijken."), 10, MUTED, SIDE,
                          wraplength=S(300), justify="left").pack(anchor="w")

            def failed(error):
                if rows.winfo_exists():
                    for child in rows.winfo_children():
                        child.destroy()
                    label(rows, error_text(error), 10, MUTED, SIDE, wraplength=S(300), justify="left").pack(anchor="w")
            self.fetch_guide(item, fill, failed, full=True)

        def toggle_guide():
            if state.get("panel") == "guide":
                close_panel()
                return
            close_panel()
            panel = floating_panel(360)
            state["guide"], state["panel"] = panel, "guide"
            self.queue_place()
            top = tk.Frame(panel, bg=SIDE)
            top.pack(fill="x")
            label(top, T("TV-gids"), 14, TEXT, SIDE, True).pack(side="left")
            Pill(top, "", close_panel, kind="ghost", icon="close", h=32).pack(side="right")
            label(panel, elide(item["title"], 10, S(300)), 10, MUTED, SIDE).pack(anchor="w", pady=(S(2), S(12)))
            rows = tk.Frame(panel, bg=SIDE)
            rows.pack(fill="both", expand=True)
            label(rows, T("Programma’s laden…"), 10, MUTED, SIDE).pack(anchor="w")

            def fill(entries):
                if not rows.winfo_exists():
                    return
                for child in rows.winfo_children():
                    child.destroy()
                moment = time()
                upcoming = [e for e in entries if not e["end"] or e["end"] > moment][:12]
                for entry in upcoming:
                    active = entry["start"] <= moment < entry["end"]
                    line = tk.Frame(rows, bg=RAISED if active else SIDE, padx=S(10), pady=S(8))
                    line.pack(fill="x", pady=1)
                    label(line, hhmm(entry["start"]) or "--:--", 10, ACCENT_SOFT if active else MUTED,
                          line.cget("bg"), active, width=6, anchor="w").pack(side="left", anchor="n")
                    label(line, elide(entry["title"] or T("Programma"), 10, S(230), active), 10,
                          TEXT if active else SOFT, line.cget("bg"), active).pack(side="left", anchor="n")
                if not upcoming:
                    label(rows, T("Geen gidsgegevens van deze provider."), 10, MUTED, SIDE).pack(anchor="w")

            def failed(error):
                if rows.winfo_exists():
                    for child in rows.winfo_children():
                        child.destroy()
                    label(rows, error_text(error), 10, MUTED, SIDE, wraplength=S(300), justify="left").pack(anchor="w")
            self.fetch_guide(item, fill, failed)

        # Netflix-style: a thin full-width time bar, below it plain white icons, the title in the middle
        black = "#000000"
        track = tk.Frame(controls, bg=black)
        track.pack(fill="x")
        buttons = tk.Frame(controls, bg=black)
        buttons.pack(fill="x", pady=(S(2), 0))
        left = tk.Frame(buttons, bg=black)
        left.pack(side="left")
        right = tk.Frame(buttons, bg=black)
        right.pack(side="right")
        middle = tk.Frame(buttons, bg=black)
        middle.pack(side="left", fill="x", expand=True)
        bare = dict(kind="bare", h=48, bg=black)

        play = Pill(left, "", self.toggle_pause, icon="pause", **bare)
        play.pack(side="left")
        buffered = live and bool(session.get("buffer"))
        if live:
            back = (lambda: (self.jump(-30), show_controls())) if buffered else (lambda: self.explain_rewind(session))
            ahead = (lambda: (self.jump(30), show_controls())) if buffered else (lambda: self.explain_rewind(session))
            Pill(left, "", back, icon="skip_back", **bare).pack(side="left", padx=(S(8), 0))
            Pill(left, "", ahead, icon="skip_fwd", **bare).pack(side="left", padx=(S(4), 0))
        else:
            Pill(left, "", lambda: (self.jump(-10), show_controls()), icon="skip_back", **bare).pack(side="left", padx=(S(8), 0))
            Pill(left, "", lambda: (self.jump(10), show_controls()), icon="skip_fwd", **bare).pack(side="left", padx=(S(4), 0))

        def set_volume(value):
            self.set_volume(value)
            mute.update_pill(icon="volume")

        def toggle_mute():
            self.toggle_mute()
            mute.update_pill(icon="mute" if self.muted else "volume")
            show_controls()
        mute = Pill(left, "", toggle_mute, icon="mute" if self.muted else "volume", **bare)
        mute.pack(side="left", padx=(S(8), 0))
        volume = Slider(left, 96, self.volume, 100, command=set_volume, bg=black, fill="#e8e8ee", track="#3a3a42")
        volume.pack(side="left", padx=(0, S(10)))

        # title in the middle: "Serie  S1:E3  Titel" / "LIVE  1  Zender"
        heading = tk.Frame(middle, bg=black)
        heading.pack(anchor="center", pady=(S(12), 0))
        if live:
            Pill(heading, "LIVE", None, kind="live", h=22, px=9.5, radius=5, weight="bold", bg=black).pack(side="left", padx=(0, S(10)))
            if session["position"] >= 0:
                label(heading, str(session["position"] + 1), 12, MUTED, black, True).pack(side="left", padx=(0, S(8)))
            label(heading, elide(item["title"], 12, S(420), True), 12, TEXT, black, True).pack(side="left")
        elif item.get("series"):
            label(heading, elide(str(item["series"]), 12, S(300), True), 12, TEXT, black, True).pack(side="left")
            if session["position"] >= 0 and item.get("group"):
                season = re.sub(r"\D", "", str(item["group"])) or "1"
                number_in = sum(1 for e in session["playlist"][:session["position"] + 1] if e.get("group") == item.get("group"))
                label(heading, f"S{season}:A{number_in}", 12, MUTED, black, True).pack(side="left", padx=(S(10), S(8)))
            label(heading, elide(str(item["title"]), 12, S(320)), 12, SOFT, black).pack(side="left", padx=(S(4), 0))
        elif item.get("kind") == "catchup":
            Pill(heading, T("TERUGKIJKEN"), None, kind="accent", h=22, px=9.5, radius=5, weight="bold", bg=black).pack(side="left", padx=(0, S(10)))
            label(heading, elide(item["title"], 12, S(380), True), 12, TEXT, black, True).pack(side="left")
            label(heading, f"   {item.get('channel', '')}  ·  {item.get('when', '')}", 10, MUTED, black).pack(side="left")
        else:
            label(heading, elide(item["title"], 12, S(520), True), 12, TEXT, black, True).pack(side="left")

        # the time bar
        elapsed = label(track, "LIVE" if live else "", 9, SOFT, black, width=7)
        seek = total = live_button = None
        if buffered:
            def seek_live(value):
                kept = self.live_buffer()
                self.live_to(max(0, kept - value))
            elapsed.pack(side="left")
            seek = Slider(track, 300, 1, 1, release=seek_live, bg=black, fill=ACCENT, thumb=ACCENT, track="#3a3a42")
            seek.pack(side="left", fill="x", expand=True)
            live_button = Pill(track, "LIVE", lambda: (self.live_to(0), show_controls()), kind="live", h=24, px=9,
                               radius=6, weight="bold", bg=black)
            live_button.pack(side="left", padx=(S(8), 0))
        elif not live:
            def seek_to(value):
                if self.engine and self.engine.media_player_get_length(self.engine.player) > 0:
                    self.engine.media_player_set_time(self.engine.player, int(value))
            seek = Slider(track, 300, 0, 1, release=seek_to, bg=black, fill=ACCENT, thumb=ACCENT, track="#3a3a42")
            seek.pack(side="left", fill="x", expand=True)
            total = label(track, "", 10, SOFT, black, width=7)
            total.pack(side="left", padx=(S(8), 0))

        # right: what you need while watching
        Pill(right, "", lambda: set_full(not state["full"]), icon="expand", **bare).pack(side="right", padx=(S(6), 0))
        if not live and self.engine and getattr(self.engine, "extras", {}).get("media_player_set_rate"):
            Pill(right, "", lambda: speed_menu(), icon="speed", **bare).pack(side="right", padx=(S(6), 0))
        sleep_active = self.sleep_deadline is not None or self.sleep_episode is session
        sleep_button = Pill(right, "", toggle_sleep_timer, icon="clock", h=48, bg=black,
                            kind="accent" if sleep_active else "bare")
        sleep_button.pack(side="right", padx=(S(6), 0))
        Pill(right, "", toggle_tracks, icon="cc", **bare).pack(side="right", padx=(S(6), 0))
        if not live and item.get("series") and len(session["playlist"]) > 1:
            Pill(right, "", lambda: toggle_episodes(), icon="series", **bare).pack(side="right", padx=(S(6), 0))
        if session["next"] and not live:
            Pill(right, "", lambda: switch_to(session["next"]), icon="next", **bare).pack(side="right", padx=(S(6), 0))
        Pill(right, "", toggle_cast, icon="cast", **bare).pack(side="right", padx=(S(6), 0))
        Pill(right, "", lambda: self.open_pip(), icon="pip", **bare).pack(side="right", padx=(S(6), 0))
        favorite = Pill(right, "", lambda: favorite.update_pill(icon="heart_fill" if self.toggle(item) else "heart"),
                        icon="heart_fill" if item["id"] in self.favorites else "heart", **bare)
        favorite.pack(side="right", padx=(S(6), 0))
        rec_button = None
        if live and item.get("url"):
            def record_click():
                entry = self.active_recording(item["id"])
                if entry:
                    self.cancel_recording(entry)
                    return
                record_menu()
            rec_button = Pill(right, "R", record_click, kind="rec", h=40, width=40, weight="bold", bg=black)
            rec_button.pack(side="right", padx=(S(6), S(4)))
        if live and len(session["playlist"]) > 1:
            Pill(right, "", lambda: self.open_multiview(item), icon="grid", **bare).pack(side="right", padx=(S(6), 0))
        if live and item.get("archive") and item.get("sid") and self.source:
            Pill(right, "", toggle_replay, icon="refresh", **bare).pack(side="right", padx=(S(6), 0))
        if live and self.has_guide(item):
            Pill(right, "", toggle_guide, icon="guide", **bare).pack(side="right", padx=(S(6), 0))

        def speed_menu():
            if state.get("card") is not None and state["card"].winfo_exists():
                state["card"].shell.destroy()
            card = floating_panel(0, corner="card", alpha=0.96)
            card.kind = "speed"
            state["card"] = card
            card.configure(padx=S(16), pady=S(14))
            label(card, T("AFSPEELSNELHEID"), 8, ACCENT_SOFT, SIDE, True).pack(anchor="w", pady=(0, S(8)))
            row = tk.Frame(card, bg=SIDE)
            row.pack()
            for rate in (0.5, 0.75, 1.0, 1.25, 1.5):
                text = (T("Normaal") if rate == 1 else f"{rate:g}×".replace(".", ","))
                Pill(row, text, lambda r=rate: (self.engine.set_rate(r), session.update(rate=r), card.shell.destroy(),
                                                state.update(card=None)),
                     kind="chip_on" if session.get("rate", 1.0) == rate else "chip", h=34, px=11.5, bg=SIDE).pack(side="left", padx=(0, S(6)))

        def toggle_episodes():
            if state.get("panel") == "episodes":
                close_panel()
                return
            close_panel()
            panel = floating_panel(380)
            state["guide"], state["panel"] = panel, "episodes"
            top = tk.Frame(panel, bg=SIDE)
            top.pack(fill="x")
            label(top, elide(str(item.get("series", T("Afleveringen"))), 14, S(280), True), 14, TEXT, SIDE, True).pack(side="left")
            Pill(top, "", close_panel, kind="ghost", icon="close", h=32).pack(side="right")
            scroller = tk.Canvas(panel, bg=SIDE, highlightthickness=0, bd=0, yscrollincrement=S(12))
            scroller.pack(fill="both", expand=True, pady=(S(12), 0))
            body = tk.Frame(scroller, bg=SIDE)
            body_id = scroller.create_window(0, 0, window=body, anchor="nw")
            body.bind("<Configure>", lambda _: scroller.configure(scrollregion=(0, 0, body.winfo_reqwidth(), body.winfo_reqheight())))
            scroller.bind("<Configure>", lambda e: scroller.itemconfigure(body_id, width=e.width))
            self.panel_scroller = scroller
            group, current_row = None, None
            for entry in session["playlist"]:
                if entry.get("group") != group:
                    group = entry.get("group")
                    label(body, str(group or "").upper(), 8, DIM, SIDE, True).pack(anchor="w", pady=(S(10), S(4)))
                on = entry.get("id") == item.get("id")
                seen = entry.get("id") in self.watched
                line = tk.Frame(body, bg=RAISED if on else SIDE, padx=S(10), pady=S(8), cursor="hand2")
                line.pack(fill="x", pady=1)
                label(line, "▶" if on else ("✓" if seen else ""), 10, ACCENT_SOFT, line.cget("bg"), True, width=2).pack(side="left")
                label(line, elide(str(entry.get("title", "")), 10, S(260), on), 10, TEXT if on else (MUTED if seen else SOFT),
                      line.cget("bg"), on).pack(side="left")
                if not on:
                    ui.bind_hover(line, lambda l=line: ui.set_bg(l, "#1c1c24"), lambda l=line: ui.set_bg(l, SIDE))
                    ui.bind_click(line, lambda e=entry: (close_panel(), switch_to(e)))
                else:
                    current_row = line
            if current_row is not None:
                panel.after(200, lambda: scroller.winfo_exists() and scroller.yview_moveto(
                    max(0, current_row.winfo_y() - S(80)) / max(1, body.winfo_height())))

        def nudge_volume(delta):
            value = max(0, min(100, self.volume + delta))
            volume.set(value)
            set_volume(value)
            show_controls()

        rec_label = label(header, "", 11, "#ff5a6b", BG, True)

        def record_menu():
            if state.get("card") is not None and state["card"].winfo_exists():
                state["card"].shell.destroy()
            card = floating_panel(0, corner="card", alpha=0.96)
            card.kind = "record"
            state["card"] = card
            card.configure(padx=S(18), pady=S(16))
            label(card, T("OPNEMEN"), 8, "#ff5a6b", SIDE, True).pack(anchor="w")
            label(card, elide(str(item.get("title", "")), 13, S(320), True), 13, TEXT, SIDE, True).pack(anchor="w", pady=(S(2), S(10)))
            cached = self.guide_cache.get(item.get("sid"))
            program = current_program(cached[1]) if cached else None

            def go(end, title=None):
                card.shell.destroy()
                state["card"] = None
                self.record_now(item, end, title)
            now = time()
            if program and program.get("end", 0) > now + 60:
                Pill(card, T('Dit programma  ·  tot {}').format(hhmm(program['end'])),
                     lambda: go(program["end"] + 120, program.get("title")), kind="primary", icon="record", h=40,
                     padx=16).pack(fill="x", pady=(0, S(6)))
            for minutes, text in ((30, T("30 minuten")), (60, T("1 uur")), (120, T("2 uur"))):
                Pill(card, text, lambda m=minutes: go(now + m * 60), kind="ghost", icon="clock", h=38, padx=14).pack(
                    fill="x", pady=(0, S(6)))
            Pill(card, T("Annuleren"), lambda: (card.shell.destroy(), state.update(card=None)), kind="quiet", h=36).pack(fill="x")

        def show_card(current):
            """Netflix-style helpers: "Intro overslaan" early in an episode, "Volgende aflevering" near the end."""
            wanted = None
            if current.get("next") and (current.get("count_until") or current.get("upnext_show")):
                wanted = "next"
            elif not live and current.get("intro") and self.engine:
                moment = self.engine.media_player_get_time(self.engine.player) / 1000
                if 5 <= moment <= 240 and not current.get("intro_done"):
                    wanted = "intro"
            card = state.get("card")
            if card is not None and card.winfo_exists() and card.kind in ("record", "speed"):
                return
            if card is not None and (not card.winfo_exists() or card.kind != wanted):
                if card.winfo_exists():
                    card.shell.destroy()
                state["card"] = card = None
            if wanted and card is None:
                card = floating_panel(0, corner="card", alpha=0.94)
                card.kind = wanted
                card.configure(padx=S(18), pady=S(16))
                if wanted == "intro":
                    def skip_intro():
                        current["intro_done"] = True
                        self.jump(85)
                        show_controls()
                    card.configure(padx=S(4), pady=S(4))
                    Pill(card, T("Intro overslaan"), skip_intro, kind="primary", icon="skip_fwd", h=46, padx=22, radius=8).pack()
                else:
                    following = current["next"]
                    label(card, T("VOLGENDE AFLEVERING"), 8, ACCENT_SOFT, SIDE, True).pack(anchor="w")
                    label(card, elide(str(following.get("title", "")), 13, S(320), True), 13, TEXT, SIDE, True).pack(
                        anchor="w", pady=(S(2), S(2)))
                    card.counter = label(card, "", 10, MUTED, SIDE)
                    card.counter.pack(anchor="w")
                    buttons = tk.Frame(card, bg=SIDE)
                    buttons.pack(anchor="w", pady=(S(12), 0))

                    def now():
                        current["count_until"] = monotonic()
                    def cancel():
                        current["count_until"] = None
                        current["upnext_dismissed"] = True
                        current["upnext_show"] = False
                    Pill(buttons, T("Nu afspelen"), now, kind="primary", icon="play", h=40, padx=16).pack(side="left")
                    Pill(buttons, T("Annuleren"), cancel, kind="ghost", h=40, padx=16).pack(side="left", padx=(S(8), 0))
                state["card"] = card
            if card is not None and wanted == "next":
                if current.get("count_until"):
                    left = max(0, int(current["count_until"] - monotonic()) + 1)
                    card.counter.configure(text=(T('Begint over {} seconden') if left != 1 else T('Begint over 1 seconde')).format(left))
                else:
                    card.counter.configure(text=T("Begint automatisch na de aftiteling") if self.preferences.get("autonext", True)
                                           else T("Klik om meteen verder te kijken"))

        def update(current):
            if not window.winfo_exists() or current is not session:
                return window.winfo_exists()
            icon = "pause" if current.get("view_state", current.get("state")) == 3 else "play"
            if play.opts["icon"] != icon:
                play.update_pill(icon=icon)
            show_card(current)
            if rec_button is not None:
                entry = self.active_recording(item["id"])
                if entry:
                    took = int(time() - entry["start"])
                    text = T('●  REC  {}:{:02d}').format(took // 60, took % 60)
                    if rec_label.cget("text")[:1] != "●" or not rec_label.winfo_ismapped():
                        rec_label.pack(side="right", padx=S(12))
                    rec_label.configure(text=text)
                    if rec_button.opts["text"] != "■":
                        rec_button.update_pill(text="■")
                elif rec_label.winfo_ismapped():
                    rec_label.pack_forget()
                    rec_button.update_pill(text="R")
                elif rec_button.opts["text"] != "R":
                    rec_button.update_pill(text="R")
            if buffered:
                kept = self.live_buffer()
                behind = self.live_offset()
                seek.set(max(0, kept - behind), max(kept, 1))
                elapsed.configure(text="LIVE" if behind < 5 else "−" + clock(behind))
                wanted = "live" if behind < 5 else "ghost"
                if live_button.opts["kind"] != wanted:
                    live_button.update_pill(kind=wanted, text="LIVE" if behind < 5 else T("Naar live"))
            connection = self.reconnect_status(current) if live else ""
            if live and current.get("failed"):
                if not retry_button.winfo_manager():
                    retry_button.pack(side="right", padx=(S(10), 0))
            else:
                retry_button.pack_forget()
            if state["full"]:
                if connection and not header.winfo_manager():
                    anchor = controls if controls.winfo_manager() == "pack" else video
                    header.pack(side="top", fill="x", before=anchor)
                    self.queue_place()
                elif not connection and header.winfo_manager():
                    header.pack_forget()
                    self.queue_place()
            if connection:
                status.configure(text=connection)
            elif current.get("count_until"):
                status.configure(text=T('Volgende aflevering over {} s').format(max(0, int(current['count_until'] - monotonic()) + 1)))
            elif current.get("failed"):
                status.configure(text=T("Deze stream kan niet worden afgespeeld. Probeer een andere titel."))
            elif current.get("state") in (1, 2):
                status.configure(text=T("Stream openen…"))
            elif current.get("ended"):
                status.configure(text=T("Afspelen beëindigd."))
            else:
                status.configure(text="")
            if seek is not None and not live and self.engine:
                length = self.engine.media_player_get_length(self.engine.player)
                moment = self.engine.media_player_get_time(self.engine.player)
                if length > 0 and moment >= 0:
                    seek.set(moment, length)
                    total.configure(text=clock(max(0, length - moment) / 1000))
            return True
        self.listeners["full"] = update

        def key(event):
            name = event.keysym.lower()
            char = getattr(event, "char", "")
            if live and char and char.isdigit():
                playlist = session["playlist"]
                self.zap_input(char, playlist, lambda index: switch_to(playlist[index]))
                return "break"
            if name == "escape":
                if state["full"]:
                    set_full(False)
                else:
                    close()
            elif name == "space":
                self.toggle_pause()
                show_controls()
            elif name in ("f", "f11"):
                set_full(not state["full"])
            elif name == "m":
                toggle_mute()
            elif name == "n" and session["next"]:
                switch_to(session["next"])
            elif name == "left" and live and not buffered:
                self.explain_rewind(session)
            elif name == "left" and (not live or buffered):
                self.jump(-10)
                show_controls()
            elif name == "right" and (not live or buffered):
                self.jump(10)
                show_controls()
            elif name == "end" and buffered:
                self.live_to(0)
            elif name in ("up", "prior") and live:
                switch_to(session["previous"])
            elif name in ("down", "next") and live:
                switch_to(session["next"])
            elif name == "up":
                nudge_volume(5)
            elif name == "down":
                nudge_volume(-5)
            elif name == "g" and live and self.has_guide(item):
                toggle_guide()
            elif name == "s":
                toggle_tracks()
            elif name == "c":
                toggle_cast()
            elif name == "p":
                self.root.after(10, self.open_pip)
            elif name == "t" and live and item.get("archive"):
                toggle_replay()
            return "break"
        self.player_keys = key
        for widget in (window, header, controls, self.stage, video):
            widget.bind("<Motion>", show_controls, add="+")

        def close(minimize=True, keep_mode=False):
            close_panel()
            if state.get("card") is not None and state["card"].winfo_exists():
                state["card"].shell.destroy()
                state["card"] = None
            if state["closing"]:
                return
            state["closing"] = True
            if state["hide"]:
                window.after_cancel(state["hide"])
            if state["full"]:
                try:
                    self.root.attributes("-fullscreen", False)
                except tk.TclError:
                    pass
            try:
                self.stage.configure(cursor="hand2")
            except tk.TclError:
                pass
            self.listeners.pop("full", None)
            window.destroy()
            if self.player_view is window:
                self.player_view = self.player_keys = self.player_close = None
                self.player_show = self.player_full_toggle = None
                self.player_full = False
            if keep_mode:
                return
            if minimize and self.session:
                self.set_stage("mini")
                if self.tab == "live" and not self.detail_item:
                    self.render()
        self.player_close = close
        self.player_show = show_controls
        self.player_full_toggle = lambda: set_full(not state["full"])
        self.player_full = False
        self.set_stage("full", video)
        update(session)
        window.focus_set()
        if fullscreen:
            window.after(80, lambda: window.winfo_exists() and set_full(True))

    def open_trailer(self, item):
        """Play the YouTube trailer inside Zono, like Netflix. Falls back to the browser when that cannot work."""
        key = item.get("trailer")
        if not key:
            return
        if self.trailer_view is not None:
            self.close_trailer()
        if self.search_open:
            self.close_search()
        watch = f"https://www.youtube.com/watch?v={key}"
        if not webview.available():
            webbrowser.open(watch)
            self.toast(T("Trailer geopend in je browser"), "trailer")
            return
        paused = False
        if self.engine and self.session and self.session.get("state") == 3 and not self.casting:
            self.toggle_pause()
            paused = True
        view = tk.Frame(self.root, bg="#000000")
        view.place(x=0, y=0, relwidth=1, relheight=1)
        view.lift()
        bar = tk.Frame(view, bg="#000000", height=S(64))
        bar.pack(fill="x")
        bar.pack_propagate(False)
        Pill(bar, T("Terug"), self.close_trailer, kind="ghost", icon="back", h=40, bg="#000000").pack(side="left", padx=S(20))
        label(bar, elide(T('Trailer  ·  {}').format(item.get('title', '')), 12, S(700), True), 12, TEXT, "#000000", True).pack(side="left")
        frame = tk.Frame(view, bg="#000000")
        frame.pack(fill="both", expand=True)
        loading = label(frame, T("Trailer laden…"), 11, MUTED, "#000000")
        loading.place(relx=.5, rely=.45, anchor="center")
        page = webview.EmbeddedPage(self.root, frame, data.STATE.parent / "webview")
        self.trailer_view = {"view": view, "page": page, "paused": paused}
        self.queue_place()

        def ready():
            if loading.winfo_exists():
                loading.place_forget()

        def failed(_):
            if self.trailer_view and self.trailer_view["page"] is page:
                self.close_trailer()
                webbrowser.open(watch)
                self.toast(T("Trailer geopend in je browser"), "trailer")

        def start():
            if self.trailer_view and self.trailer_view["page"] is page:
                try:
                    token = uuid4().hex[:12]
                    page.open(webview.page_url(key, token), ready, failed, title=token)
                except Exception as error:
                    failed(error)
        self.root.after(60, start)

    def close_trailer(self):
        trailer, self.trailer_view = self.trailer_view, None
        if not trailer:
            return
        trailer["page"].close()
        try:
            trailer["view"].destroy()
        except tk.TclError:
            pass
        if trailer["paused"] and self.engine and self.session and self.session.get("state") != 3:
            self.toggle_pause()
        self.queue_place()

    # ------------------------------------------------------------ multiview: 2 or 4 channels at once

    def open_multiview(self, first=None):
        channels = self.by_kind.get("live", [])
        if not channels:
            return
        if first is None and self.session and self.session["live"]:
            first = self.session["item"]
        if self.player_close:
            self.player_close(minimize=False)
        self.stop_playback()
        if self.search_open:
            self.close_search()
        view = tk.Frame(self.root, bg="#000000")
        view.place(x=0, y=0, relwidth=1, relheight=1)
        view.lift()
        state = {"view": view, "tiles": [], "layout": 2 if first is None else 2, "audio": 0}
        self.multiview = state
        self.queue_place()
        header = tk.Frame(view, bg=BG, padx=S(18), pady=S(12))
        header.pack(fill="x")
        Pill(header, "", self.close_multiview, kind="ghost", icon="back", h=38).pack(side="left")
        label(header, T("Multiview"), 14, TEXT, BG, True).pack(side="left", padx=S(12))
        label(header, T("Klik op een beeld voor het geluid  ·  dubbelklik om groot te kijken"), 10, MUTED, BG).pack(side="left")
        chips = {}
        grid = tk.Frame(view, bg="#000000")
        grid.pack(fill="both", expand=True, padx=S(6), pady=S(6))

        def set_layout(count):
            if count == state["layout"] and state["tiles"]:
                return
            state["layout"] = count
            for value, pill in chips.items():
                pill.update_pill(kind="chip_on" if value == count else "chip")
            build(count)
        for value, text in ((4, T("4 zenders")), (2, T("2 zenders"))):
            chips[value] = Pill(header, text, lambda v=value: set_layout(v), kind="chip", h=34, px=11.5)
            chips[value].pack(side="right", padx=(S(8), 0))
        note = label(view, T("Elke zender gebruikt een eigen verbinding met je provider. Start een beeld niet? Dan staat je "
                           "abonnement waarschijnlijk minder verbindingen tegelijk toe."), 9, DIM, "#000000")
        note.pack(side="bottom", pady=(0, S(8)), before=grid)

        def tile_player(tile):
            if tile.get("player") is None:
                tile["video"].update_idletasks()
                tile["player"] = Player(tile["video"].winfo_id())
            return tile["player"]

        def apply_audio():
            for index, tile in enumerate(state["tiles"]):
                on = index == state["audio"]
                tile["frame"].configure(highlightbackground=ACCENT if on else "#1a1a22")
                tile["sound"].configure(text="🔊" if on and tile.get("channel") else "")
                if tile.get("player"):
                    try:
                        tile["player"].audio_set_volume(tile["player"].player, 0 if (not on or self.muted) else self.volume)
                    except Exception:
                        pass

        def play_in(tile, channel):
            tile["channel"] = channel
            close_picker(tile)
            tile["name"].configure(text=elide(str(channel.get("title", "")), 11, S(380), True))
            tile["video"].pack(fill="both", expand=True)
            tile["empty"].pack_forget()
            try:
                tile_player(tile).open(data.check_url(channel["url"]), self.play_options())
            except (OSError, ValueError, AttributeError, KeyError):
                tile["name"].configure(text=T("Deze zender kan niet starten"))
            apply_audio()

        def stop_tile(tile):
            if tile.get("player"):
                try:
                    tile["player"].stop()
                except Exception:
                    pass

        def close_picker(tile):
            if tile.get("picker") is not None and tile["picker"].winfo_exists():
                tile["picker"].destroy()
            tile["picker"] = None

        def pick(tile):
            stop_tile(tile)
            tile["video"].pack_forget()
            tile["empty"].pack_forget()
            close_picker(tile)
            box = tk.Frame(tile["body"], bg=SIDE, padx=S(14), pady=S(12))
            box.pack(fill="both", expand=True)
            tile["picker"] = box
            top = tk.Frame(box, bg=SIDE)
            top.pack(fill="x")
            label(top, T("Kies een zender"), 12, TEXT, SIDE, True).pack(side="left")
            Pill(top, "", lambda: (close_picker(tile), restore(tile)), kind="ghost", icon="close", h=30).pack(side="right")
            query = tk.StringVar()
            entry = tk.Entry(box, textvariable=query, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat",
                             font=(FONT, 11), highlightthickness=1, highlightbackground=LINE, highlightcolor=ACCENT)
            entry.pack(fill="x", pady=(S(10), S(8)), ipady=S(6))
            holder, listing = self.styled_list(box, bg=SIDE)
            holder.pack(fill="both", expand=True)
            shown = []

            def refresh(*_):
                text = query.get().strip().casefold()
                shown[:] = [c for c in channels if text in str(c.get("title", "")).casefold()][:400]
                listing.delete(0, "end")
                for number_, channel in enumerate(shown, 1):
                    listing.insert("end", f"  {channel.get('title', '')}")

            def choose(_=None):
                selection = listing.curselection()
                index = selection[0] if selection else (0 if shown else None)
                if index is not None and index < len(shown):
                    play_in(tile, shown[index])
                return "break"
            query.trace_add("write", refresh)
            listing.bind("<Double-Button-1>", choose)
            listing.bind("<Return>", choose)
            entry.bind("<Return>", choose)
            entry.bind("<Down>", lambda _: (listing.focus_set(), listing.selection_set(0)))
            refresh()
            entry.focus_set()

        def restore(tile):
            if tile.get("channel"):
                play_in(tile, tile["channel"])
            else:
                tile["empty"].pack(expand=True)

        def make_tile(parent, index):
            frame = tk.Frame(parent, bg="#000000", highlightthickness=S(2), highlightbackground="#1a1a22")
            bar = tk.Frame(frame, bg=BG, padx=S(10), pady=S(6))
            bar.pack(fill="x")
            name = label(bar, T("Leeg"), 11, TEXT, BG, True)
            name.pack(side="left")
            sound = label(bar, "", 10, ACCENT_SOFT, BG)
            sound.pack(side="left", padx=S(8))
            tile = {"frame": frame, "name": name, "sound": sound, "player": None, "channel": None, "picker": None}
            Pill(bar, "", lambda: open_big(tile), kind="quiet", icon="expand", h=28, bg=BG).pack(side="right")
            Pill(bar, T("Wissel"), lambda: pick(tile), kind="quiet", icon="swap", h=28, bg=BG, padx=10).pack(side="right")
            body = tk.Frame(frame, bg="#000000")
            body.pack(fill="both", expand=True)
            video = tk.Frame(body, bg="#000000", cursor="hand2")
            empty = tk.Frame(body, bg="#000000")
            Pill(empty, T("Zender kiezen"), lambda: pick(tile), kind="ghost", icon="plus", h=44, padx=18).pack()
            empty.pack(expand=True)
            tile.update(body=body, video=video, empty=empty)

            def focus(_=None):
                state["audio"] = state["tiles"].index(tile)
                apply_audio()
            for widget in (frame, bar, name, video):
                widget.bind("<Button-1>", focus, add="+")
            video.bind("<Double-Button-1>", lambda _: open_big(tile))
            return tile

        def open_big(tile):
            channel = tile.get("channel")
            if channel:
                self.close_multiview()
                self.open_player(channel, channels)

        def build(count):
            previous = [t.get("channel") for t in state["tiles"]]
            for tile in state["tiles"]:
                if tile.get("player"):
                    try:
                        tile["player"].close()
                    except Exception:
                        pass
            for child in grid.winfo_children():
                child.destroy()
            state["tiles"] = []
            columns = 2
            rows = 1 if count == 2 else 2
            for r in range(rows):
                grid.rowconfigure(r, weight=1, uniform="rows")
            for c in range(columns):
                grid.columnconfigure(c, weight=1, uniform="cols")
            for index in range(count):
                tile = make_tile(grid, index)
                tile["frame"].grid(row=index // columns, column=index % columns, sticky="nsew", padx=S(4), pady=S(4))
                state["tiles"].append(tile)
            state["audio"] = min(state["audio"], count - 1)
            self.root.update_idletasks()
            for tile, channel in zip(state["tiles"], previous):
                if channel:
                    play_in(tile, channel)
            apply_audio()
        state["apply_audio"] = apply_audio
        set_layout(2)
        if first is not None:
            play_in(state["tiles"][0], first)

        def keys(event):
            if event.keysym.lower() == "escape":
                self.close_multiview()
                return "break"
            return None
        self.overlay_keys = keys

    def close_multiview(self):
        state, self.multiview = self.multiview, None
        if not state:
            return
        self.overlay_keys = None
        for tile in state["tiles"]:
            if tile.get("player"):
                try:
                    tile["player"].close()
                except Exception:
                    pass
        try:
            state["view"].destroy()
        except tk.TclError:
            pass
        self.queue_place()

    def session_ending(self):
        """Windows is shutting down or logging off: keep what matters and do not count it as a crash next time."""
        self.media_keys.close()
        health.save()
        try:
            if self.session and not self.session["live"]:
                self.remember_progress()
        except Exception:
            pass
        clear_running_flag()

    def close(self):
        try:
            if self.art_fix_dirty:
                self.save_art_fix(True)
            self.close_trailer()
            self.close_multiview()
        except Exception:
            self.report_error(*sys.exc_info())
        if self.recorders and not messagebox.askyesno(
                "Zono", T("Er loopt een opname. Als je Zono sluit, stopt de opname (wat al is opgenomen blijft bewaard). Toch sluiten?"),
                parent=self.root):
            return
        if self.download_jobs:
            if not messagebox.askyesno("Zono", T("Er lopen nog downloads. Als je Zono sluit, worden ze gestopt. Toch sluiten?"),
                                       parent=self.root):
                return
            for job in self.download_jobs.values():
                job["cancel"].set()
        clear_running_flag()  # only now: answering "no" above keeps Zono open (and watched)
        try:
            self._close_everything()
        except Exception:  # whatever goes wrong while stopping, the window must still go away
            self.report_error(*sys.exc_info())
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def _close_everything(self):
        self.cancel_sleep_timer()
        try:
            self.root.withdraw()  # disappear at once, even if a stream takes a moment to stop
        except tk.TclError:
            pass
        if self.pip_window is not None:
            try:
                self.pip_window.destroy()
            except tk.TclError:
                pass
        # each step on its own: one that fails (a stream that will not stop) must not skip the ones after it
        def step(action):
            try:
                action()
            except Exception:
                self.report_error(*sys.exc_info())
        step(self.cancel_reconnect)
        if self.session and not self.session["live"]:
            step(self.remember_progress)
        if self.engine:
            step(self.engine.close)
            self.engine = None
        step(self.close_buffer)
        self.session = None
        step(self.clear_live_buffers)
        for key, recorder in list(self.recorders.items()):
            step(recorder.close)
            entry = next((r for r in self.recordings if r.get("id") == key), None)
            if entry:
                step(lambda entry=entry: self.finish_recording(entry, stopped=True))
        step(self.remote.stop)
        step(health.save)
        for name in ("workers", "art_workers", "guide_workers", "download_workers", "info_workers",
                     "background_workers", "update_workers", "search_art_workers"):
            executor = getattr(self, name, None)
            if executor is not None:
                executor.shutdown(wait=False, cancel_futures=True)


FREEZE_SECONDS = 45  # the screen thread did not answer this long: write down where every thread was
_CRASH_FILE = None


def store_package():
    """The full name of the Microsoft Store package Zono runs in, or "" (installed with Zono-Setup or Zono.exe).
    In the Store edition the Store installs and updates Zono: its own updater stays off."""
    if os.name != "nt":
        return os.environ.get("ZONO_TEST_STORE", "")
    try:
        kernel32 = ctypes.windll.kernel32
        length = ctypes.c_uint32(0)
        if kernel32.GetCurrentPackageFullName(ctypes.byref(length), None) != 122:  # 122: in a package, buffer needed
            return ""  # 15700 APPMODEL_ERROR_NO_PACKAGE: a normal Windows program
        name = ctypes.create_unicode_buffer(length.value)
        if kernel32.GetCurrentPackageFullName(ctypes.byref(length), name) == 0:
            return name.value
    except (AttributeError, OSError):
        pass
    return ""


STORE = store_package()
telemetry.EDITION = "Store" if STORE else ""  # the statistics tell the two editions apart
STORE_PAGE = "ms-windows-store://pdp/?productid=9NPW66VRNKTP"

_FINE_TIMER = set()
LOOK_TOKENS = itertools.count(1)


def fine_timer(reason, on):
    """Windows runs timers every 15.6 ms: after(16) really waits 31 ms, so scrolling and fades stutter at about
    32 frames a second. While something moves, ask Windows for 1 ms timers; back to normal when all is still."""
    if os.name != "nt":
        return
    before = bool(_FINE_TIMER)
    (_FINE_TIMER.add if on else _FINE_TIMER.discard)(reason)
    if before == bool(_FINE_TIMER):
        return
    try:
        winmm = ctypes.windll.winmm
        (winmm.timeBeginPeriod if _FINE_TIMER else winmm.timeEndPeriod)(1)
    except (AttributeError, OSError):
        pass


class CanvasPicture:
    """A picture drawn on a canvas that load_art() can treat like a Label: configure(image=...), winfo_exists()."""

    def __init__(self, canvas, item, first):
        self.canvas, self.item = canvas, item
        self.photos, self.hovered = (first, first), False
        self.right = self.bottom = 0
        self.set_now = lambda rows: None

    def configure(self, image):
        self.canvas.itemconfigure(self.item, image=image)
        self.shown = image  # the canvas keeps no reference of its own

    def winfo_exists(self):
        try:
            return bool(self.canvas.winfo_exists())
        except tk.TclError:
            return False


def clear_running_flag():
    try:
        (data.ROOT / "running.flag").unlink(missing_ok=True)
    except OSError:
        pass


def start_crash_watch(root):
    """Write down what Python cannot report itself: a hard crash (in VLC or Tk) or a screen that froze.

    What the previous run left in crash.log goes into the normal log first, so "Probleem melden" carries it."""
    global _CRASH_FILE
    path = data.ROOT / "crash.log"
    try:
        previous = path.read_text(encoding="utf-8", errors="replace").strip() if path.exists() else ""
        if previous:
            # faulthandler writes "Timeout" for a screen that froze, "Fatal Python error" for a hard crash
            health.count("freezes" if "Timeout (" in previous else "crashes")
            data.log_error(f"{datetime.now():%Y-%m-%d %H:%M:%S}  Vorige keer vastgelopen of gecrasht "
                           f"(Zono {VERSION}):\n{previous[-12000:]}")
        _CRASH_FILE = path.open("w", encoding="utf-8")
        faulthandler.enable(file=_CRASH_FILE, all_threads=True)
    except (OSError, RuntimeError, ValueError):
        _CRASH_FILE = None
        return

    def heartbeat():
        try:
            faulthandler.dump_traceback_later(FREEZE_SECONDS, repeat=False, file=_CRASH_FILE)
        except (OSError, RuntimeError, ValueError):
            return
        root.after(5000, heartbeat)
    heartbeat()


def stop_crash_watch():
    try:
        faulthandler.cancel_dump_traceback_later()
        faulthandler.disable()
        if _CRASH_FILE is not None:
            _CRASH_FILE.close()
            if (data.ROOT / "crash.log").stat().st_size == 0:
                (data.ROOT / "crash.log").unlink(missing_ok=True)
    except (OSError, RuntimeError, ValueError):
        pass


def log_uncaught(kind, value, trace_back, where="Zono"):
    if issubclass(kind, (KeyboardInterrupt, SystemExit)):
        return
    health.error(kind, trace_back)
    text = "".join(traceback.format_exception(kind, value, trace_back))
    data.log_error(f"{datetime.now():%Y-%m-%d %H:%M:%S}  Zono {VERSION} ({where})\n{text}")


def install_error_hooks():
    """Errors in background threads used to vanish silently: write them to the log."""
    sys.excepthook = log_uncaught
    threading.excepthook = lambda args: args.exc_type is not SystemExit and log_uncaught(
        args.exc_type, args.exc_value, args.exc_traceback, f"thread {getattr(args.thread, 'name', '?')}")


def enable_dpi_awareness():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass


def configure_scale(root):
    override = os.environ.get("ZONO_SCALE")
    if override:
        scale = float(override)
        root.tk.call("tk", "scaling", scale * 96 / 72)
    else:
        scale = root.winfo_fpixels("1i") / 96
    ui.SCALE = max(1.0, min(3.0, scale))


class _ProcessEntry(ctypes.Structure):
    _fields_ = [("dwSize", ctypes.c_uint32), ("cntUsage", ctypes.c_uint32), ("th32ProcessID", ctypes.c_uint32),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", ctypes.c_uint32),
                ("cntThreads", ctypes.c_uint32), ("th32ParentProcessID", ctypes.c_uint32),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", ctypes.c_uint32), ("szExeFile", ctypes.c_wchar * 260)]


def launcher_path():
    """The Zono.exe that started this copy (the parent process), so Zono can install itself on the first start.
    None when it cannot be found (the launcher may already have closed)."""
    try:
        kernel = ctypes.windll.kernel32
        kernel.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
        kernel.OpenProcess.restype = ctypes.c_void_p
        snapshot = kernel.CreateToolhelp32Snapshot(0x2, 0)
        if not snapshot or snapshot == ctypes.c_void_p(-1).value:
            return None
        parent = None
        try:
            entry = _ProcessEntry()
            entry.dwSize = ctypes.sizeof(_ProcessEntry)
            more = kernel.Process32FirstW(ctypes.c_void_p(snapshot), ctypes.byref(entry))
            while more:
                if entry.th32ProcessID == os.getpid():
                    parent = entry.th32ParentProcessID
                    break
                more = kernel.Process32NextW(ctypes.c_void_p(snapshot), ctypes.byref(entry))
        finally:
            kernel.CloseHandle(ctypes.c_void_p(snapshot))
        if not parent:
            return None
        handle = kernel.OpenProcess(0x1000, False, parent)
        if not handle:
            return None
        try:
            buffer = ctypes.create_unicode_buffer(1024)
            size = ctypes.c_uint32(1024)
            if not kernel.QueryFullProcessImageNameW(ctypes.c_void_p(handle), 0, buffer, ctypes.byref(size)):
                return None
        finally:
            kernel.CloseHandle(ctypes.c_void_p(handle))
        path = Path(buffer.value)
        # our launcher: a big .exe (it carries the whole app), not Explorer, a shell or a Python runtime
        if path.suffix.lower() != ".exe" or path.name.lower() in ("explorer.exe", "cmd.exe", "pythonw.exe",
                                                                   "python.exe", "powershell.exe"):
            return None
        return path if path.is_file() and path.stat().st_size > 40_000_000 else None
    except (AttributeError, OSError):
        return None


LAUNCHER = None


def other_zono_processes():
    """Process ids of other running Zono copies (any version), found by the runtime they run from."""
    kernel = ctypes.windll.kernel32
    kernel.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    kernel.OpenProcess.restype = ctypes.c_void_p
    snapshot = kernel.CreateToolhelp32Snapshot(0x2, 0)
    found = []
    if not snapshot or snapshot == ctypes.c_void_p(-1).value:
        return found
    try:
        entry = _ProcessEntry()
        entry.dwSize = ctypes.sizeof(_ProcessEntry)
        more = kernel.Process32FirstW(ctypes.c_void_p(snapshot), ctypes.byref(entry))
        while more:
            pid = entry.th32ProcessID
            if entry.szExeFile.lower() in ("pythonw.exe", "python.exe") and pid != os.getpid():
                handle = kernel.OpenProcess(0x1000, False, pid)
                if handle:
                    buffer = ctypes.create_unicode_buffer(1024)
                    size = ctypes.c_uint32(1024)
                    if kernel.QueryFullProcessImageNameW(ctypes.c_void_p(handle), 0, buffer, ctypes.byref(size)):
                        path = Path(buffer.value)
                        if path.parent.name.lower() == "runtime" and "zono" in str(path).lower():
                            found.append(pid)
                    kernel.CloseHandle(ctypes.c_void_p(handle))
            more = kernel.Process32NextW(ctypes.c_void_p(snapshot), ctypes.byref(entry))
    finally:
        kernel.CloseHandle(ctypes.c_void_p(snapshot))
    return found


def show_existing_window(pids):
    """Bring a visible Zono window of one of `pids` to the front. Returns False when none is visible."""
    user32 = ctypes.windll.user32
    hits = []
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def visit(hwnd, _):
        owner = ctypes.c_uint32()
        user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(owner))
        if owner.value in pids and user32.IsWindowVisible(ctypes.c_void_p(hwnd)) and \
                user32.GetWindowTextLengthW(ctypes.c_void_p(hwnd)) > 0:
            hits.append(hwnd)
            return False
        return True
    user32.EnumWindows(callback_type(visit), None)
    if not hits:
        return False
    user32.ShowWindow(ctypes.c_void_p(hits[0]), 9)  # restore when minimised
    user32.SetForegroundWindow(ctypes.c_void_p(hits[0]))
    return True


RESTART = False
RESTART_EXE = False


def claim_single_instance():
    """Make sure only one Zono runs. An existing window is brought to the front; a copy that is still running
    without a window (left over after closing) is stopped, so Zono simply starts."""
    kernel = ctypes.windll.kernel32
    kernel.CreateMutexW.restype = ctypes.c_void_p
    kernel.OpenProcess.restype = ctypes.c_void_p
    for attempt in range(2):
        mutex = kernel.CreateMutexW(None, False, "Local\\ZonoIPTVDesktop")
        if mutex and kernel.GetLastError() != 183:
            return mutex
        if mutex:
            kernel.CloseHandle(ctypes.c_void_p(mutex))
        others = other_zono_processes()
        if others and show_existing_window(set(others)):
            return None
        if attempt:
            break
        for pid in others:
            handle = kernel.OpenProcess(0x0001 | 0x00100000, False, pid)  # terminate + synchronize
            if handle:
                kernel.TerminateProcess(ctypes.c_void_p(handle), 1)
                kernel.WaitForSingleObject(ctypes.c_void_p(handle), 4000)
                kernel.CloseHandle(ctypes.c_void_p(handle))
        for _ in range(20):  # the mutex disappears once the old copy is gone
            mutex = kernel.CreateMutexW(None, False, "Local\\ZonoIPTVDesktop")
            if mutex and kernel.GetLastError() != 183:
                return mutex
            if mutex:
                kernel.CloseHandle(ctypes.c_void_p(mutex))
            kernel.Sleep(200)
    ctypes.windll.user32.MessageBoxW(None, T("Zono draait nog op de achtergrond en kon niet worden gestopt.\n\n"
                                     "Open Taakbeheer (Ctrl+Shift+Esc), beëindig ‘pythonw’ of ‘Zono’ en probeer "
                                     "opnieuw, of start je pc opnieuw op."), "Zono", 0x40)
    return None


def size_window(root):
    screen_w, screen_h = root.winfo_screenwidth(), root.winfo_screenheight()
    root.geometry(f"{min(S(1360), int(screen_w * .92))}x{min(S(860), int(screen_h * .88))}")
    root.minsize(min(S(1000), int(screen_w * .8)), min(S(640), int(screen_h * .7)))


def splash(root):
    """The logo, right away: building the app and reading a big library can take a second or two."""
    cover = tk.Frame(root, bg=BG)
    cover.place(x=0, y=0, relwidth=1, relheight=1)
    try:
        words = ImageTk.PhotoImage(ui.render_logo(64))
        name = tk.Label(cover, image=words, bg=BG)
        name.image = words
        name.place(relx=.5, rely=.46, anchor="center")
    except Exception:
        pass
    note = tk.Label(cover, text=T("Laden…"), bg=BG, fg=MUTED, font=(FONT, 10))
    note.place(relx=.5, rely=.46, y=S(70), anchor="center")
    root.update()
    return cover


def first_source_offer(root, legacy):
    """Recognize pristine app data before this launch creates logs or a default profile."""
    previous = ("start.log", "running.flag", "profiles.json", "profiles.json.bak", "profiles",
                "library.json", "library.json.bak", "preferences.json", "health.json", "install.json")
    try:
        local = (root / name for name in previous)
        return not any(path.exists() for path in itertools.chain(local, (legacy, data.backup_path(legacy))))
    except OSError:
        return False  # If we cannot inspect the install, don't surprise a returning user.


def main():
    global LAUNCHER, STARTED
    STARTED = perf_counter()
    LAUNCHER = launcher_path()  # right away: the launcher may close soon after starting Zono
    # An old Zono.exe (a shortcut or download from before) while a newer one is installed: start that one instead.
    if updater.running_folder() is not None and os.environ.get("ZONO_UPDATED") != "1" \
            and updater.newer(updater.installed_version(), VERSION):
        try:
            updater.start_installed()
            return
        except OSError:
            pass
    mutex = claim_single_instance()
    if not mutex:
        return
    offer_source = first_source_offer(data.ROOT, data.LEGACY)
    try:
        data.ROOT.mkdir(parents=True, exist_ok=True)
        (data.ROOT / "start.log").write_text(f"Zono {VERSION} start {datetime.now():%Y-%m-%d %H:%M:%S}\n", encoding="utf-8")
    except OSError:
        pass
    flag = data.ROOT / "running.flag"
    global SAFE_MODE
    SAFE_MODE = flag.exists()  # the last start never reached a normal close: freeze, crash or power cut
    health.count("starts")
    if SAFE_MODE:
        health.count("unclean")
    try:
        data.ROOT.mkdir(parents=True, exist_ok=True)
        flag.write_text(datetime.now().isoformat(), encoding="utf-8")
    except OSError:
        pass
    install_error_hooks()
    netfix.enable()  # servers that the computer's DNS cannot find (blocked picture servers)
    enable_dpi_awareness()
    root = tk.Tk()
    start_crash_watch(root)
    root.configure(bg=BG)
    configure_scale(root)
    icon = Path(__file__).with_name("Zono.ico")
    if icon.exists():
        root.iconbitmap(str(icon))
    root.title("Zono")
    size_window(root)
    cover = splash(root)
    trace("startscherm getoond")
    app = Zono(root, data.load_profiles())
    # Reveal the initial interactive screen at the first idle, without a fixed splash delay.
    def reveal():
        cover.destroy()
        health.timing("start_ms", (perf_counter() - STARTED) * 1000)
        if offer_source:
            app.offer_first_source()
        trace("eerste startcontrole afgerond")
    cover.lift()
    root.after_idle(reveal)
    root.mainloop()
    stop_crash_watch()
    if RESTART_EXE:  # an update: the newly installed Zono.exe takes over
        try:
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(mutex))
            updater.start_installed()
        except OSError:
            pass
    elif RESTART:  # a new language: start a fresh Zono once this one has let go of the single-instance lock
        try:
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(mutex))
            subprocess.Popen([sys.executable, "-E", "-s", "-B", str(Path(__file__).resolve())],
                             cwd=str(Path(__file__).resolve().parent))
        except OSError:
            pass
    # Never linger without a window: background work (a stuck download, a stream to the phone) must not keep an
    # invisible Zono alive that blocks the next start.
    os._exit(0)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        data.log_error(f"{datetime.now():%Y-%m-%d %H:%M:%S}  Zono {VERSION} kon niet starten\n{traceback.format_exc()}")
        ctypes.windll.user32.MessageBoxW(None, T('Zono kon niet starten ({}). Details staan in {}.').format(type(error).__name__, data.LOG), "Zono", 0x10)

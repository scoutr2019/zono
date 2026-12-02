from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import series_tracks as prefs
from app import Zono
import catalogue as data


class SeriesTrackTests(unittest.TestCase):
    def setUp(self):
        self.source = {"server": "http://example.invalid", "user": "name"}
        self.item = {"kind": "movie", "series_sid": "42", "id": "episode1"}
        self.key = prefs.series_key(self.source, self.item)
        self.english = prefs.fingerprint("audio", 7, "Track 7 - [English]")

    def test_isolated_series_and_provider_accounts(self):
        self.assertEqual(self.key, prefs.series_key(self.source, dict(self.item, id="episode2")))
        self.assertNotEqual(self.key, prefs.series_key(self.source, dict(self.item, series_sid="7")))
        self.assertNotEqual(self.key, prefs.series_key(dict(self.source, user="different"), self.item))
        self.assertIsNone(prefs.series_key(self.source, {"kind": "movie", "id": "film"}))

    def test_match_rejects_number_only_ambiguous_or_unknown_tracks(self):
        self.assertEqual(prefs.match("audio", [(3, "Piste 3 - [English]"), (7, "Dutch")], self.english), 3)
        self.assertIsNone(prefs.match("audio", [(1, "English"), (2, "Track 2 - [English]")], self.english))
        self.assertIsNone(prefs.identify("audio", [(2, "Track 2")], 2))
        self.assertIsNone(prefs.identify("subtitles", [(3, "C:/private/file.srt")], 3))
        self.assertEqual(prefs.identify("subtitles", [(-1, "Désactiver")], -1), prefs.OFF)

    def test_automatic_restore_waits_and_respects_manual_selection(self):
        state, engine = prefs.Playback(), Mock()
        state.arm({"audio": self.english, "subtitles": prefs.OFF})
        engine.tracks.side_effect = lambda kind: [] if kind == "audio" else [(-1, "Disable"), (4, "French")]
        engine.current_track.return_value = 4
        state.apply(engine)
        engine.set_track.assert_called_once_with("subtitles", -1)
        state.choose("audio")
        engine.tracks.side_effect = None
        engine.tracks.return_value = [(8, "English"), (-1, "Disable")]
        engine.current_track.return_value = -1
        state.apply(engine)
        engine.set_track.assert_called_once_with("subtitles", -1)
        self.assertEqual(state.pending, {})

    def test_missing_track_leaves_vlc_default_and_stops_polling(self):
        state, engine = prefs.Playback(), Mock()
        state.arm({"audio": self.english})
        engine.tracks.return_value = [(7, "Deutsch")]
        for _ in range(prefs.MAX_ATTEMPTS + 3):
            state.apply(engine)
        self.assertEqual(engine.tracks.call_count, prefs.MAX_ATTEMPTS)
        engine.set_track.assert_not_called()

    def test_confirmed_choice_saved_but_not_after_switching_episodes(self):
        zono = Zono.__new__(Zono)
        zono.engine, zono.root = Mock(), Mock()
        zono.source, zono.series_track_choices = self.source, {}
        zono.session = {"item": self.item, "series_tracks": prefs.Playback()}
        zono.engine.tracks.return_value = [(7, "English")]
        zono.engine.current_track.return_value = 7
        with patch("app.data.write_json") as save:
            zono.choose_playback_track("audio", 7, Mock())
            callback = zono.root.after.call_args.args[1]
            original = zono.session
            zono.session = dict(original)
            callback()
            save.assert_not_called()
            zono.session = original
            zono.choose_playback_track("audio", 7, Mock())
            zono.root.after.call_args.args[1]()
            save.assert_called_once()
            self.assertEqual(zono.series_track_choices, {self.key: {"audio": self.english}})

    def test_external_subtitle_is_not_remembered_or_replaced(self):
        zono = Zono.__new__(Zono)
        zono.engine, zono.root = Mock(), Mock()
        zono.source, zono.series_track_choices = self.source, {}
        playback = prefs.Playback()
        playback.arm({"subtitles": prefs.OFF})
        playback.add_external()
        self.assertEqual(playback.pending, {})
        zono.session = {"item": self.item, "series_tracks": playback}
        zono.engine.tracks.return_value = [(9, "English")]
        zono.engine.current_track.return_value = 9
        with patch("app.data.write_json") as save:
            zono.choose_playback_track("subtitles", 9, Mock())
            zono.root.after.call_args.args[1]()
            save.assert_not_called()

    def test_removing_main_profile_also_erases_its_new_local_data(self):
        with TemporaryDirectory() as folder, patch.object(data, "ROOT", Path(folder)):
            for name in ("watchlists.json", "series-tracks.json"):
                path = Path(folder) / name
                path.touch()
                data.backup_path(path).touch()
            other = Path(folder) / "profiles" / "other" / "series-tracks.json"
            other.parent.mkdir(parents=True)
            other.touch()
            data.delete_profile({"folder": ""})
            self.assertTrue(other.is_file())
            self.assertEqual(list(Path(folder).glob("*.json*")), [])

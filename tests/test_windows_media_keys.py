import queue
import unittest
from unittest.mock import Mock

from app import Zono
from windows_media_keys import MediaKeys


class FakeHotkey:
    def __init__(self):
        self.events = queue.Queue()
        self.pending = queue.Queue()
        self.available = True

    def acquire(self):
        self.events.put("register")
        return self.available

    def release(self):
        self.events.put("unregister")

    def pressed(self):
        try:
            self.pending.get_nowait()
            return True
        except queue.Empty:
            return False


class MediaKeyTests(unittest.TestCase):
    def setUp(self):
        self.native = FakeHotkey()
        self.dispatch = queue.Queue()
        self.toggle = Mock()
        self.keys = MediaKeys(self.dispatch.put, self.toggle, native_factory=lambda: self.native)
        self.addCleanup(self.keys.close)

    def test_hotkey_registered_only_during_playback(self):
        self.keys.set_playback(None)
        self.assertTrue(self.native.events.empty())
        playing = {}
        self.keys.set_playback(playing)
        self.assertEqual(self.native.events.get(timeout=2), "register")
        self.native.pending.put(True)
        action = self.dispatch.get(timeout=2)
        self.toggle.assert_not_called()
        action()
        self.toggle.assert_called_once()

        self.native.pending.put(True)
        late_action = self.dispatch.get(timeout=2)
        self.keys.set_playback(None)
        self.assertEqual(self.native.events.get(timeout=2), "unregister")
        late_action()
        self.toggle.assert_called_once()

    def test_registration_conflict_is_nonfatal_until_next_session(self):
        self.native.available = False
        playing = {}
        self.keys.set_playback(playing)
        self.assertEqual(self.native.events.get(timeout=2), "register")
        self.keys.set_playback(playing)
        with self.assertRaises(queue.Empty):
            self.native.events.get(timeout=0.15)
        self.native.available = True
        self.keys.set_playback({})
        self.assertEqual(self.native.events.get(timeout=2), "register")
        self.keys.close()
        self.assertEqual(self.native.events.get(timeout=2), "unregister")

    def test_queued_key_does_not_apply_to_replaced_session(self):
        self.keys.set_playback({})
        self.assertEqual(self.native.events.get(timeout=2), "register")
        self.native.pending.put(True)
        late_action = self.dispatch.get(timeout=2)
        self.keys.set_playback({})
        late_action()
        self.toggle.assert_not_called()

    def test_app_only_toggles_playing_or_paused(self):
        app = Zono.__new__(Zono)
        app.session = {"item": {}}
        app.engine = Mock()
        app.toggle_pause = Mock()
        for state in (0, 1, 2, 5, 6, 7):
            app.engine.media_player_get_state.return_value = state
            app.toggle_media_key()
        app.toggle_pause.assert_not_called()
        for state in (3, 4):
            app.engine.media_player_get_state.return_value = state
            app.toggle_media_key()
        self.assertEqual(app.toggle_pause.call_count, 2)
        app.session = None
        app.toggle_media_key()
        self.assertEqual(app.toggle_pause.call_count, 2)

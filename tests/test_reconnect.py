import importlib
import unittest
from unittest.mock import Mock

importlib.import_module("tests")
from app import Zono


class Reconnect(unittest.TestCase):
    def setUp(self):
        self.zono = Zono.__new__(Zono)
        self.zono.preferences = {}
        self.zono.engine = Mock()
        self.zono.toast = Mock()
        self.zono.recorders = {}
        self.zono.remote = Mock(running=False)
        self.zono.root = Mock()
        self.callbacks = []

        def after(delay, callback):
            self.assertEqual(delay, 1500)
            self.callbacks.append(callback)
            return "next"

        self.zono.root.after.side_effect = after
        self.session = {
            "url": "http://127.0.0.1:9/test", "options": [], "retries": 1,
            "reconnecting": True, "failed": True, "ended": True, "state": 7,
        }
        self.zono.session = self.session
        self.zono.reconnect_job = "first"

    def test_synchronous_failures_are_retried_and_success_clears_the_state(self):
        self.zono.engine.open.side_effect = [OSError(), ValueError(), None]
        self.zono.retry(self.session)
        self.assertTrue(self.session["reconnecting"])
        self.assertEqual(self.session["retries"], 2)
        self.callbacks.pop(0)()
        self.assertEqual(self.session["retries"], 3)
        self.callbacks.pop(0)()
        self.assertEqual(self.zono.engine.open.call_count, 3)
        self.assertFalse(self.session["reconnecting"])
        self.assertFalse(self.session["failed"])
        self.assertIsNone(self.zono.reconnect_job)

    def test_last_failure_stops_retrying_and_shows_terminal_message(self):
        self.session["retries"] = 3
        self.zono.engine.open.side_effect = OSError()
        self.zono.retry(self.session)
        self.assertFalse(self.session["reconnecting"])
        self.assertIsNone(self.zono.reconnect_job)
        self.assertFalse(self.callbacks)
        self.assertEqual(self.zono.toast.call_args.args[1], "close")

    def test_old_channel_callback_does_not_clear_new_channel_timer(self):
        self.zono.session = dict(self.session)
        self.zono.reconnect_job = "new channel retry"
        self.zono.retry(self.session)
        self.assertEqual(self.zono.reconnect_job, "new channel retry")
        self.zono.engine.open.assert_not_called()

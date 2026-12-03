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
            "reconnecting": True, "failed": True, "ended": True, "state": 7, "live": True,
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

    def test_manual_retry_replaces_waiting_timer_and_prevents_double_restart(self):
        self.zono.retry_now(self.session)
        self.zono.root.after_cancel.assert_called_once_with("first")
        self.zono.engine.open.assert_called_once_with(self.session["url"], [])
        self.assertIn("herstellen", self.zono.reconnect_status(self.session))
        self.zono.retry_now(self.session)
        self.zono.engine.open.assert_called_once()

    def test_manual_retry_after_exhaustion_starts_a_fresh_budget(self):
        self.session.update(retries=3, reconnecting=False)
        self.zono.reconnect_job = None
        self.zono.engine.open.side_effect = OSError()
        self.zono.retry_now(self.session)
        self.assertEqual(self.session["retries"], 1)
        self.assertTrue(self.session["reconnecting"])

    def test_disabled_automatic_retry_keeps_manual_retry_available(self):
        self.zono.preferences["reconnect"] = False
        self.zono.schedule_reconnect(self.session)
        self.assertEqual(self.zono.reconnect_status(self.session), "Verbinding weggevallen.")
        self.assertFalse(self.callbacks)
        self.zono.retry_now(self.session)
        self.zono.engine.open.assert_called_once()

    def test_new_channel_cannot_trigger_retry_for_old_channel(self):
        self.zono.session = dict(self.session)
        self.zono.retry_now(self.session)
        self.zono.engine.open.assert_not_called()
        self.zono.root.after_cancel.assert_not_called()

    def test_scheduling_again_replaces_existing_timer(self):
        self.zono.schedule_reconnect(self.session)
        self.zono.root.after_cancel.assert_called_once_with("first")
        self.assertEqual(len(self.callbacks), 1)

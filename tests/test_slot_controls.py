"""Inline live video pointer, pause and fullscreen routing."""
import importlib
import unittest
from unittest.mock import Mock, call

importlib.import_module("tests")
from app import Zono
from slot_controls import NativePointer, SlotPress


class SlotPressTests(unittest.TestCase):
    def test_press_and_release_over_video(self):
        press = SlotPress()
        self.assertFalse(press.sample(False, True, (7, 8), (4, 4)))
        self.assertFalse(press.sample(True, True, (7, 8), (4, 4)))
        self.assertTrue(press.sample(False, True, (8, 8), (4, 4)))
        self.assertFalse(press.sample(False, True, (8, 8), (4, 4)))

    def test_preexisting_press_drag_and_press_outside_do_not_toggle(self):
        press = SlotPress()
        self.assertFalse(press.sample(True, True, (7, 8), (4, 4)))
        self.assertFalse(press.sample(False, True, (7, 8), (4, 4)))
        self.assertFalse(press.sample(True, False, (7, 8), (4, 4)))
        self.assertFalse(press.sample(False, True, (7, 8), (4, 4)))
        self.assertFalse(press.sample(True, True, (7, 8), (4, 4)))
        self.assertFalse(press.sample(True, True, (13, 8), (4, 4)))
        self.assertFalse(press.sample(False, True, (7, 8), (4, 4)))

    def test_native_hover_includes_vlc_children_but_not_other_windows(self):
        native = NativePointer.__new__(NativePointer)
        native.get_cursor = Mock(return_value=True)
        native.foreground = Mock(return_value=100)
        native.ancestor = Mock(side_effect=lambda _, role: 100 if role == 3 else 400)
        native.is_child = Mock(side_effect=lambda parent, hit: (parent, hit) in {(200, 201), (400, 401)})
        native.key = Mock(return_value=0x8000)
        native.metric = Mock(return_value=0)
        for hit, expected in ((200, True), (201, True), (400, True), (401, True), (500, False)):
            native.hit = Mock(return_value=hit)
            self.assertEqual(native.sample(200, 300)[:2], (True, expected))
        native.key.reset_mock()
        native.foreground.return_value = 500
        self.assertEqual(native.sample(200, 300)[:2], (False, False))
        native.key.assert_not_called()


class SlotControlRoutingTests(unittest.TestCase):
    def setUp(self):
        self.zono = zono = Mock()
        zono.slot_native = zono.slot_click_job = zono.slot_click_point = zono.slot_click_session = None
        zono.slot_controls_active.return_value = True
        zono.root.after.side_effect = ("first", "second")
        zono.session = {"live": True}

    def test_single_click_uses_existing_pause_handler(self):
        Zono.slot_click_at(self.zono, (7, 8))
        callback = self.zono.root.after.call_args.args[1]
        callback()
        self.zono.toggle_pause.assert_called_once_with()
        self.zono.expand_player.assert_not_called()

    def test_double_click_opens_fullscreen_without_pausing(self):
        Zono.slot_click_at(self.zono, (7, 8))
        Zono.slot_click_at(self.zono, (8, 9))
        self.zono.root.after_cancel.assert_called_once_with("first")
        self.zono.expand_player.assert_called_once_with(fullscreen=True)
        self.zono.toggle_pause.assert_not_called()

    def test_switching_channel_cancels_the_old_delayed_click(self):
        Zono.slot_click_at(self.zono, (7, 8))
        callback = self.zono.root.after.call_args.args[1]
        self.zono.session = {"live": True}
        callback()
        self.zono.toggle_pause.assert_not_called()

    def test_two_separated_clicks_are_two_pause_toggles(self):
        Zono.slot_click_at(self.zono, (7, 8))
        Zono.slot_click_at(self.zono, (99, 99))
        callback = self.zono.root.after.call_args.args[1]
        callback()
        self.assertEqual(self.zono.toggle_pause.call_args_list, [call(), call()])
        self.zono.expand_player.assert_not_called()

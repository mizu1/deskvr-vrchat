from __future__ import annotations

import math
import os
import sys
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock, patch

from vdvr.app import App
from vdvr.body import BodyInput, SLOT_RIGHT_ELBOW
from vdvr.config import DEFAULTS
from vdvr.math3d import q_from_euler_deg, qrotate, vadd, vlen, vnorm, vsub


class PointerTests(unittest.TestCase):
    def make_app(self, profile="standard", menu_via="controller"):
        inp = Mock()
        backend = SimpleNamespace(WinInput=Mock(return_value=inp), focus_window=Mock())
        config = deepcopy(DEFAULTS)
        config["body"]["profile"] = profile
        config["input"]["menu_via"] = menu_via
        with patch.dict(sys.modules, {"vdvr.input_win": backend}):
            app = App(config, dry_run=True)
        self.addCleanup(app.glass.close)
        self.addCleanup(app.osc.close)
        return app

    def test_esc_opens_left_menu_and_b_opens_right_menu(self):
        for mode in ("controller", "osc"):
            with self.subTest(mode=mode):
                app = self.make_app(menu_via=mode)
                inp = app.input
                frames = iter(("ESC", "B", None))
                key = None

                def snapshot():
                    nonlocal key
                    key = next(frames)
                    if key is None:
                        app.running_flag = False

                inp.snapshot.side_effect = snapshot
                inp.foreground_matches.side_effect = (True, True, False)
                inp.just_pressed.side_effect = lambda name: key == name
                inp.down.side_effect = lambda name: key == "ESC" and name == "LMB"
                inp.mouse_look.return_value = (0, 0)
                with (
                    patch.object(app.glass, "left_hand") as left_hand,
                    patch.object(app.glass, "right_hand") as right_hand,
                    patch.object(app.osc, "tap") as tap,
                    patch("vdvr.app.time.sleep"),
                ):
                    app.run()

                left = [call.args[2] for call in left_hand.call_args_list]
                right = [call.args[2] for call in right_hand.call_args_list]
                self.assertEqual(right[0].trigger, 1.0)
                if mode == "controller":
                    self.assertEqual([(l.b, r.b) for l, r in zip(left, right)], [
                        (True, False), (False, True), (False, False)
                    ])
                    tap.assert_not_called()
                else:
                    self.assertFalse(any(state.b for state in left + right))
                    self.assertEqual([call.args[0] for call in tap.call_args_list], [
                        "QuickMenuToggleLeft", "QuickMenuToggleRight"
                    ])

    def test_alt_uses_absolute_cursor_and_reclaims_mouse_without_turning(self):
        app = self.make_app()
        inp = app.input
        app.yaw = 32.0
        app.pitch = -35.0

        frame = -1

        def snapshot():
            nonlocal frame
            frame += 1
            if frame == 5:
                app.running_flag = False

        inp.snapshot.side_effect = snapshot
        inp.foreground_matches.return_value = True
        inp.down.side_effect = lambda key: key == "ALT" and frame < 4
        inp.just_pressed.side_effect = lambda key: key == "F9" and frame == 5
        samples = [(0, 0, 16 / 9), (1, 1, 16 / 9), (-1, -1, 16 / 9), (0, 1, 16 / 9)]
        inp.pointer_position.side_effect = samples
        inp.mouse_look.side_effect = [(300, -200), (0, 0)]

        with (
            patch.object(app.glass, "right_hand") as send_hand,
            patch.object(app.glass, "hmd") as send_head,
            patch("vdvr.app.time.sleep"),
        ):
            app.run()

        head_poses = [call.args for call in send_head.call_args_list]
        hand_poses = [call.args[:2] for call in send_hand.call_args_list]
        view = q_from_euler_deg(-35.0, 32.0, 0.0)
        half_height = math.tan(math.radians(30.0))
        for index, (x, y, aspect) in enumerate(samples):
            head_pos, head_rotation = head_poses[index]
            wrist, rotation = hand_poses[index]
            self.assertEqual(head_rotation, view)
            point = vadd(head_pos, qrotate(view, (x * aspect * half_height, y * half_height, 1.0)))
            ray = qrotate(rotation, (0.0, 0.0, 1.0))
            for actual, expected in zip(ray, vnorm(vsub(point, wrist))):
                self.assertAlmostEqual(actual, expected)

        self.assertEqual(inp.pointer_position.call_count, 4)
        self.assertEqual(inp.mouse_look.call_count, 2)
        self.assertEqual(head_poses[4][1], view)
        self.assertEqual(hand_poses[4][1], hand_poses[3][1])
        self.assertEqual(hand_poses[5][1], q_from_euler_deg(-5.0, 0.0, 0.0))
        inp.reset_cursor_center.assert_called_with(recenter=True)

    def test_full_profile_moves_forearm_along_laser_at_top_corner(self):
        app = self.make_app("full")
        app._aim_pointer(1.0, 1.0, 16 / 9)
        head = (0.0, 1.57, 0.0)
        _, wrist, _, rotation = app._hands(head, 0.0, False, 0.0)
        trackers = app.body.update(0.0, BodyInput(head_pos=head, right_wrist=wrist, right_arm_aim=True))
        elbow, _ = trackers[SLOT_RIGHT_ELBOW]
        shoulder = vadd(head, app.body.shoulder_offset)
        self.assertAlmostEqual(vlen(vsub(wrist, shoulder)), 0.38)
        ray = qrotate(rotation, (0.0, 0.0, 1.0))
        for actual, expected in zip(ray, vnorm(vsub(wrist, elbow))):
            self.assertAlmostEqual(actual, expected)

    @unittest.skipUnless(os.name == "nt", "Windows client coordinates")
    def test_windows_pointer_reads_client_pixels_without_warping(self):
        from vdvr.input_win import WinInput, user32

        def cursor_pos(point):
            point._obj.x, point._obj.y = 1060, 200
            return True

        def screen_to_client(hwnd, point):
            self.assertEqual(hwnd, 123)
            point._obj.x -= 100
            point._obj.y -= 200
            return True

        inp = WinInput()
        inp._fg_hwnd = 123
        with (
            patch.object(inp, "_client_size", return_value=(1280, 720)),
            patch.object(user32, "GetCursorPos", side_effect=cursor_pos),
            patch.object(user32, "ScreenToClient", side_effect=screen_to_client),
            patch.object(user32, "SetCursorPos") as warp,
        ):
            self.assertEqual(inp.pointer_position(), (0.5, 1.0, 16 / 9))
            warp.assert_not_called()

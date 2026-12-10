import io
import json
import socket
import sys
import threading
import time
import unittest
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import numpy as np

from tests.test_skeleton import make_fk_motion
from vdvr.app import App
from vdvr.ardy import NAME_TO_SLOT
from vdvr.config import DEFAULTS
from vdvr.desktop_motion import DesktopMotion, MotionServer, PROTOCOL, load_clip
from vdvr.math3d import q_from_euler_deg, q_from_yaw, qrotate
from vdvr.osc import decode


def motion_bytes():
    clip, _ = make_fk_motion(frames=30)
    buffer = io.BytesIO()
    np.savez(buffer, posed_joints=clip.joints, global_rot_mats=clip.rotations, fps=30)
    return buffer.getvalue()


class DesktopMotionTests(unittest.TestCase):
    def setUp(self):
        self.control = DesktopMotion()
        self.head = (0.0, 1.6, 0.0)
        self.left = ((-0.4, 1.2, 0.0), (1.0, 0.0, 0.0, 0.0))
        self.right = ((0.4, 1.2, 0.0), (1.0, 0.0, 0.0, 0.0))
        self.trackers = {slot: ((0.0, 0.8, 0.0), (0.0, 0.0, 0.0)) for slot in (1, 2, 3, 4)}

    def tick(self, now):
        return self.control.overlay(now, 35.0, self.head, self.left, self.right, self.trackers)

    def test_load_and_blend_back_to_desktop(self):
        source = load_clip(motion_bytes(), 1.7, "standard")
        job = self.control.submit(source)
        self.assertIsNone(self.control.submit(source))
        desktop = (self.head, self.left, self.right, self.trackers)
        self.assertEqual(self.tick(0.0), desktop)
        head, left, right, trackers = self.tick(0.5)
        self.assertFalse(np.allclose(head, self.head))
        self.assertFalse(np.allclose(left[0], self.left[0]))
        self.assertFalse(np.allclose(right[0], self.right[0]))
        frame = source.frame_at(0.5)
        rotation = q_from_yaw(35.0 - job.rest_yaw)
        for name, position in frame.body_pos.items():
            with self.subTest(tracker=name):
                tracker_pos, tracker_euler = trackers[NAME_TO_SLOT[name]]
                np.testing.assert_allclose(np.subtract(tracker_pos, head), qrotate(rotation, position - frame.head_pos))
                self.assertTrue(np.isfinite(tracker_euler).all())
        self.assertEqual(self.tick(2.0), desktop)
        self.assertTrue(job.completed)
        self.assertTrue(job.done.is_set())

    def test_http_uses_the_desktop_timeline(self):
        server = MotionServer(self.control, 1.7, "standard", port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with urlopen(base + "/health", timeout=2) as response:
            self.assertEqual(json.load(response)["protocol"], PROTOCOL)

        def play(data):
            req = Request(base + "/play", data=data, headers={"Content-Type": "application/octet-stream"})
            with urlopen(req, timeout=5) as response:
                return json.load(response)

        with self.assertRaises(HTTPError) as invalid:
            play(b"invalid")
        self.assertEqual(invalid.exception.code, 400)
        with ThreadPoolExecutor() as pool:
            pending = pool.submit(play, motion_bytes())
            deadline = time.monotonic() + 2
            while self.control.job is None and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertIsNotNone(self.control.job)
            self.assertFalse(pending.done())
            self.tick(0.0)
            self.tick(2.0)
            self.assertEqual(pending.result()["frames"], 30)

    def test_app_sends_animated_head_and_body_and_releases_them_for_calibration(self):
        inp = Mock()
        inp.foreground_matches.return_value = False
        inp.down.return_value = False
        inp.just_pressed.return_value = False
        backend = SimpleNamespace(WinInput=Mock(return_value=inp), focus_window=Mock())
        config = deepcopy(DEFAULTS)
        with patch.dict(sys.modules, {"vdvr.input_win": backend}):
            app = App(config, dry_run=True)
        app.pitch, app.yaw = 17.0, 22.0
        source = load_clip(motion_bytes(), app.height, app.body.profile)
        job = app.motion.submit(source)

        def snapshot():
            if inp.snapshot.call_count == 3:
                app.running_flag = False
                inp.just_pressed.side_effect = lambda key: key == "F7"

        inp.snapshot.side_effect = snapshot
        receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(receiver.close)
        receiver.bind(("127.0.0.1", 0))
        receiver.settimeout(0.1)
        app.osc.address = receiver.getsockname()
        app.osc.enabled = True
        times = [0.0, 0.05, 0.06, 0.55, 0.56, 0.60, 0.61]
        clock = SimpleNamespace(perf_counter=iter(times).__next__, sleep=Mock(), strftime=time.strftime)
        with (patch("vdvr.app.time", clock),
              patch.object(app.glass, "hmd") as hmd):
            app.run()

        packets = defaultdict(list)
        while True:
            try:
                payload, _ = receiver.recvfrom(1024)
            except TimeoutError:
                break
            address, values = decode(payload)
            packets[address].append(values)

        self.assertEqual(hmd.call_count, 3)
        self.assertTrue(job.done.is_set())
        self.assertFalse(job.completed)
        self.assertIsNone(app.motion.job)
        hmd_positions = [call.args[0] for call in hmd.call_args_list]
        np.testing.assert_allclose(packets["/tracking/trackers/head/position"], hmd_positions, atol=1e-6)
        self.assertGreater(abs(hmd_positions[0][1] - hmd_positions[1][1]), 0.001)
        self.assertAlmostEqual(hmd_positions[0][2], hmd_positions[2][2])
        for call in hmd.call_args_list:
            self.assertEqual(call.args[1], q_from_euler_deg(17.0, 22.0, 0.0))
        for slot in (1, 2, 3, 4):
            with self.subTest(slot=slot):
                path = f"/tracking/trackers/{slot}"
                positions = packets[path + "/position"]
                rotations = packets[path + "/rotation"]
                self.assertEqual(len(positions), 3)
                self.assertEqual(len(rotations), 3)
                self.assertFalse(np.allclose(positions[0], positions[1]))

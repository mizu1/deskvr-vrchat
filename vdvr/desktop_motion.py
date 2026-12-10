"""Accept one ARDY clip and layer it into the desktop simulator's pose loop."""

from __future__ import annotations

import io
from importlib.util import find_spec
import json
import math
import threading
import zipfile
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .math3d import q_from_euler_deg, q_from_yaw, q_slerp, qmul, qrotate, vadd, vlerp, vsub

PORT = 7879
PROTOCOL = "vdvr-desktop-motion/1"
MAX_BYTES = 8 * 1024 * 1024
FADE = 0.35
ARRAYS = {
    "posed_joints": (77, 3), "global_rot_mats": (77, 3, 3), "local_rot_mats": (77, 3, 3),
    "root_positions": (3,), "smooth_root_pos": (3,), "foot_contacts": (6,), "global_root_heading": (2,),
}


def load_clip(data, height, profile):
    import numpy as np
    from numpy.lib import format as npy
    from .ardy import ArdySource

    stream = io.BytesIO(data)
    with zipfile.ZipFile(stream) as archive:
        members = archive.infolist()
        names = {entry.filename for entry in members}
        if len(names) != len(members) or sum(x.file_size for x in members) > 2 * MAX_BYTES:
            raise ValueError("oversized motion archive")
        if not {"posed_joints.npy", "global_rot_mats.npy"} <= names:
            raise ValueError("expected SOMA77 positions and rotations")
        frames = set()
        for entry in members:
            key = entry.filename.removesuffix(".npy")
            if entry.filename != key + ".npy" or key not in {*ARRAYS, "fps", "text"}:
                raise ValueError("unknown motion array")
            with archive.open(entry) as member:
                version = npy.read_magic(member)
                if version == (1, 0):
                    shape, _, dtype = npy.read_array_header_1_0(member)
                elif version == (2, 0):
                    shape, _, dtype = npy.read_array_header_2_0(member)
                else:
                    raise ValueError("unknown NPY version")
                kinds = "US" if key == "text" else "biuf"
                if dtype.kind not in kinds or math.prod(shape) * dtype.itemsize != entry.file_size - member.tell():
                    raise ValueError("invalid motion dtype or size")
                if key not in ARRAYS:
                    if math.prod(shape) != 1:
                        raise ValueError("expected scalar metadata")
                    continue
                tail = ARRAYS[key]
                if len(shape) == len(tail) + 2 and shape[0] == 1:
                    shape = shape[1:]
                if not shape or shape[1:] != tail or not 1 <= shape[0] <= 1200:
                    raise ValueError("invalid SOMA77 shape")
                frames.add(shape[0])
        if len(frames) != 1:
            raise ValueError("inconsistent motion arrays")
    stream.seek(0)
    with np.load(stream, allow_pickle=False) as arrays:
        fps = float(arrays["fps"].item()) if "fps" in arrays else 30.0
        if not 1 <= fps <= 120 or next(iter(frames)) / fps > 12:
            raise ValueError("invalid motion duration")
        if any(not np.isfinite(arrays[key]).all() for key in ARRAYS if key in arrays):
            raise ValueError("non-finite motion")
    stream.seek(0)
    return ArdySource(stream, height=height, profile=profile, allow_pickle=False)


@dataclass
class Job:
    source: object
    rest: object
    rest_yaw: float
    done: threading.Event = field(default_factory=threading.Event)
    started: float | None = None
    completed: bool = False


class DesktopMotion:
    def __init__(self):
        self.lock = threading.Lock()
        self.job = None

    def submit(self, source):
        with self.lock:
            if self.job is not None:
                return None
            rest = source.rest
            self.job = Job(source, rest, float(source.euler(rest.head_quat)[1]))
            return self.job

    def finish(self, job=None, completed=False):
        with self.lock:
            if self.job is not None and (job is None or self.job is job):
                self.job.completed = completed
                self.job.done.set()
                self.job = None

    def overlay(self, now, yaw, head, left, right, trackers):
        """Return the blended head position, hand poses and body trackers."""
        with self.lock:
            job = self.job
        if job is None:
            return head, left, right, trackers
        if job.started is None:
            job.started = now
        source = job.source
        t = now - job.started
        if t >= source.duration + FADE:
            self.finish(job, completed=True)
            return head, left, right, trackers

        from .ardy import NAME_TO_SLOT

        frame = source.frame_at(t)
        rest = job.rest
        weight = max(0.0, min(1.0, t / FADE, (source.duration + FADE - t) / FADE))
        weight = weight * weight * (3 - 2 * weight)
        rotation = q_from_yaw(yaw - job.rest_yaw)

        def blend_position(base, position):
            offset = qrotate(rotation, vsub(position, rest.head_pos))
            return vlerp(base, vadd(head, offset), weight)

        def blend(base, position, orientation):
            return blend_position(base[0], position), q_slerp(base[1], qmul(rotation, orientation), weight)

        blended = dict(trackers)
        for name, position in frame.body_pos.items():
            slot = NAME_TO_SLOT[name]
            if slot not in trackers:
                continue
            default_pos, default_euler = trackers[slot]
            pos, quat = blend((default_pos, q_from_euler_deg(*default_euler)), position, frame.body_quat[name])
            blended[slot] = (pos, tuple(source.euler(quat)))
        return (
            blend_position(head, frame.head_pos),
            blend(left, frame.left_pos, frame.left_quat),
            blend(right, frame.right_pos, frame.right_quat),
            blended,
        )


class MotionHandler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def reply(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def local(self):
        port = self.server.server_port
        return not self.headers.get("Origin") and self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def do_GET(self):
        if not self.local() or self.path != "/health":
            return self.reply(404, {"ok": False})
        if find_spec("numpy") is None:
            return self.reply(503, {"ok": False, "code": "dependencies"})
        self.reply(200, {"ok": True, "protocol": PROTOCOL})

    def do_POST(self):
        if not self.local() or self.path != "/play":
            return self.reply(404, {"ok": False})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= MAX_BYTES or self.headers.get_content_type() != "application/octet-stream":
                return self.reply(400, {"ok": False, "code": "bad-motion"})
            self.connection.settimeout(5)
            data = self.rfile.read(size)
            if len(data) != size:
                return self.reply(400, {"ok": False, "code": "bad-motion"})
            source = load_clip(data, self.server.height, self.server.profile)
        except ImportError:
            return self.reply(503, {"ok": False, "code": "dependencies"})
        except (ValueError, TypeError, IndexError, OverflowError, OSError, zipfile.BadZipFile):
            return self.reply(400, {"ok": False, "code": "bad-motion"})
        job = self.server.motion.submit(source)
        if job is None:
            return self.reply(409, {"ok": False, "code": "busy"})
        if not job.done.wait(16):
            self.server.motion.finish(job)
        if not job.completed:
            return self.reply(503, {"ok": False, "code": "not-playing"})
        self.reply(200, {"ok": True, "frames": source.frames, "seconds": round(source.duration, 2)})


class MotionServer(ThreadingHTTPServer):
    def __init__(self, motion, height, profile, port=PORT):
        super().__init__(("127.0.0.1", port), MotionHandler)
        self.motion = motion
        self.height = height
        self.profile = profile

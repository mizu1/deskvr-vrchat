"""HTTP client for an ARDY motion service running separately from vdvr."""

from __future__ import annotations

import io
import json
import tempfile
import zipfile
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

MAX_DOWNLOAD = 8 * 1024 * 1024
MAX_UNPACKED = 16 * 1024 * 1024


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class RemoteMotionWorker:
    def __init__(self, url: str, token: str = "") -> None:
        parsed = urlsplit(url)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname or parsed.username is not None or parsed.query or parsed.fragment
        ):
            raise ValueError("motion service URL must be an HTTP(S) base URL")
        _ = parsed.port  # Reject malformed ports before starting the controller.
        self.url = url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}
        self.opener = build_opener(_NoRedirect())
        self.work: tempfile.TemporaryDirectory | None = None
        self.motion: Path | None = None

    def start(self) -> None:
        self.work = tempfile.TemporaryDirectory(prefix="vdvr-motion-")

    def wait_ready(self) -> None:
        request = Request(self.url + "/health", headers=self.headers)
        with self.opener.open(request, timeout=10) as response:
            data = json.loads(response.read(4096))
        if data.get("protocol") != "ardy-motion/1" or data.get("ready") is not True:
            raise RuntimeError("expected a ready ARDY motion service (ardy-motion/1)")
        print(f"[live] remote motion service ready: {self.url}", flush=True)

    def request(self, text: str, duration: float, seed: int, steps: int) -> dict:
        work = self.work
        if work is None:
            raise RuntimeError("remote motion worker has not started")
        payload = {"text": text, "duration": duration, "seed": seed, "steps": steps}
        request = Request(
            self.url + "/generate",
            data=json.dumps(payload).encode("utf-8"),
            headers={**self.headers, "Content-Type": "application/json"},
        )
        try:
            with self.opener.open(request, timeout=240) as response:
                if response.headers.get_content_type() != "application/octet-stream":
                    raise ValueError("motion service did not return an NPZ file")
                metadata = json.loads(response.headers.get("X-ARDY-Metadata", "{}"))
                data = response.read(MAX_DOWNLOAD + 1)
        except HTTPError as exc:
            with exc:
                try:
                    details = json.loads(exc.read(4096))
                    error = details.get("error", exc.reason)
                except (ValueError, AttributeError, OSError):
                    error = exc.reason
            return {"error": f"motion service HTTP {exc.code}: {error}"}
        if len(data) > MAX_DOWNLOAD or not isinstance(metadata, dict):
            raise ValueError("invalid or oversized motion response")
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > 32 or sum(entry.file_size for entry in entries) > MAX_UNPACKED:
                raise ValueError("motion archive exceeds the supported size")

        with tempfile.NamedTemporaryFile(dir=work.name, suffix=".npz", delete=False) as file:
            file.write(data)
            path = Path(file.name)
        if self.motion is not None:
            self.motion.unlink(missing_ok=True)
        self.motion = path
        return {**metadata, "motion": str(path), "allow_pickle": False}

    def close(self) -> None:
        if self.work is not None:
            self.work.cleanup()
            self.work = None
        self.motion = None

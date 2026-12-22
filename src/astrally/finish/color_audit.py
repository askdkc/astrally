"""Read-only color checks on stored RGB8 artwork and decoded 8-bit deliverables."""

import subprocess

from astrally.production.color_quality import counts, frame_counts, inspect_png

from .composite import read


class SourceAudit:
    """Keep one result per shot, source frame and node, including cache hits."""

    def __init__(self, device):
        self.device = device
        self.sources = []
        self.checked = {}

    def register(self, path, shot, frame, node):
        if path.suffix.lower() != ".png":
            raise ValueError("Source color checks require RGB8 or RGBA8 PNGs")
        self.sources.append((path, shot, frame, node))

    def load(self, path):
        return read(path, observe=self._observe)

    def _observe(self, path, pixels):
        self.checked[path] = inspect_png(path, device=self.device, decoded=pixels)

    def report(self):
        rows = []
        for path, shot, frame, node in self.sources:
            if path not in self.checked:
                # A cache hit does not imply a previous color inspection.
                self.checked[path] = inspect_png(path, device=self.device)
            rows.append(dict(shot=shot, frame=frame, node=node, **self.checked[path]))
        return dict(domain="source-png8", frames=rows, human_approval="pending")


class DisplayAudit:
    def __init__(self, job, profile, device):
        if profile.pixel not in ("yuv420p", "gbrp"):
            raise ValueError(
                "RGB8 color checks require an 8-bit delivery. Use --quality for 10/12/16-bit"
            )
        self.width, self.height = job["size"]
        if not 0 < self.width * self.height <= 4096 * 2160:
            raise ValueError("Use up to 8,847,360 display pixels")
        self.device = device
        self.frames = job["frames"]
        self.rows = []

    def add(self, data):
        if len(data) != self.width * self.height * 4:
            raise ValueError(f"Incomplete color frame {len(self.rows)}")
        row = frame_counts(self.width, self.height, counts(data, device=self.device))
        self.rows.append(dict(frame=len(self.rows), **row))

    def report(self):
        if len(self.rows) != self.frames:
            raise ValueError("Missing or extra color samples")
        return dict(domain="decoded-rgba8", frames=self.rows, human_approval="pending")


def decoded_video(path, audit):
    """Decode to RGBA8 directly. Never truncate the 16-bit verification stream."""
    args = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-xerror",
        "-i",
        str(path),
        "-map",
        "0:v:0",
        "-fps_mode",
        "passthrough",
        "-pix_fmt",
        "rgba",
        "-f",
        "rawvideo",
        "pipe:1",
    ]
    with subprocess.Popen(args, stdout=subprocess.PIPE) as proc:
        try:
            for _ in range(audit.frames):
                audit.add(proc.stdout.read(audit.width * audit.height * 4))
            if proc.stdout.read(1) or proc.wait():
                raise ValueError("Color decode failed or produced extra frames")
        finally:
            if proc.poll() is None:
                proc.kill()

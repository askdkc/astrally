"""Speech alignment and Live Link Face v6 transport for the Gaussian rig."""

from __future__ import annotations

import base64
import io
import json
import math
import socket
import struct
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np

# Wire order of Apple's ARKit coefficients followed by the nine pose channels.
WIRE = [
    "eyeBlinkLeft",
    "eyeLookDownLeft",
    "eyeLookInLeft",
    "eyeLookOutLeft",
    "eyeLookUpLeft",
    "eyeSquintLeft",
    "eyeWideLeft",
    "eyeBlinkRight",
    "eyeLookDownRight",
    "eyeLookInRight",
    "eyeLookOutRight",
    "eyeLookUpRight",
    "eyeSquintRight",
    "eyeWideRight",
    "jawForward",
    "jawLeft",
    "jawRight",
    "jawOpen",
    "mouthClose",
    "mouthFunnel",
    "mouthPucker",
    "mouthLeft",
    "mouthRight",
    "mouthSmileLeft",
    "mouthSmileRight",
    "mouthFrownLeft",
    "mouthFrownRight",
    "mouthDimpleLeft",
    "mouthDimpleRight",
    "mouthStretchLeft",
    "mouthStretchRight",
    "mouthRollLower",
    "mouthRollUpper",
    "mouthShrugLower",
    "mouthShrugUpper",
    "mouthPressLeft",
    "mouthPressRight",
    "mouthLowerDownLeft",
    "mouthLowerDownRight",
    "mouthUpperUpLeft",
    "mouthUpperUpRight",
    "browDownLeft",
    "browDownRight",
    "browInnerUp",
    "browOuterUpLeft",
    "browOuterUpRight",
    "cheekPuff",
    "cheekSquintLeft",
    "cheekSquintRight",
    "noseSneerLeft",
    "noseSneerRight",
    "tongueOut",
    "headYaw",
    "headPitch",
    "headRoll",
    "leftEyeYaw",
    "leftEyePitch",
    "leftEyeRoll",
    "rightEyeYaw",
    "rightEyePitch",
    "rightEyeRoll",
]
NAMES = sorted(WIRE[:52])


def decode_packet(packet):
    """Read a v6 datagram. The sequence time is in the sender's frame domain."""
    if len(packet) < 62 or struct.unpack_from("<I", packet)[0] != 6 or packet[4] != 36:
        raise ValueError("Expected Live Link Face v6")
    size = struct.unpack_from("!I", packet, 41)[0]
    if not 1 <= size <= 256 or len(packet) < 62 + size:
        raise ValueError("Invalid subject length")
    subject = packet[45 : 45 + size].decode("utf-8").rstrip("\0")
    frame, subframe, rate, den, count = struct.unpack_from("!IfIIB", packet, 45 + size)
    if (
        not subject
        or count != 61
        or len(packet) != 62 + size + 4 * count
        or not rate
        or not math.isfinite(subframe)
    ):
        raise ValueError("Invalid Live Link Face payload")
    values = struct.unpack_from("!61f", packet, 62 + size)
    if any(not math.isfinite(x) for x in values):
        raise ValueError("Non-finite pose")
    pose = {
        key: max(-math.pi if i >= 52 else 0, min(math.pi if i >= 52 else 1, value))
        for i, (key, value) in enumerate(zip(WIRE, values, strict=True))
    }
    return dict(
        subject=subject, frame=frame, subframe=subframe, rate=rate, denominator=den, pose=pose
    )


def serve(folder: Path, bind: str, port: int, http_port: int, subject: str | None, cancel=None):
    """Bind the viewer to loopback. Expose only an explicit UDP interface to a phone."""
    viewer = (folder / "viewer.html").read_bytes()
    if b"Gaussian performance" not in viewer:
        raise ValueError("Expected a face-actor viewer")
    stop = cancel if cancel is not None else threading.Event()
    lock = threading.Condition()
    latest = None
    received = 0.0
    revision = 0

    def receive():
        nonlocal latest, revision, received
        while not stop.is_set():
            try:
                message = decode_packet(udp.recv(2048))
            except (TimeoutError, ValueError):
                continue
            if subject and message["subject"] != subject:
                continue
            now = time.monotonic()
            if latest and now - received < 0.4:
                if latest["subject"] != message["subject"]:
                    continue
                if (message["frame"], message["subframe"]) <= (latest["frame"], latest["subframe"]):
                    continue
            with lock:
                received = now
                latest = message
                revision += 1
                lock.notify_all()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path not in ("/", "/events"):
                self.send_error(404)
                return
            live = self.path == "/events"
            self.send_response(200)
            self.send_header("Cache-Control", "no-store")
            self.send_header(
                "Content-Type", "text/event-stream" if live else "text/html; charset=utf-8"
            )
            self.end_headers()
            if not live:
                self.wfile.write(viewer)
                return
            seen = 0
            while not stop.is_set():
                with lock:
                    lock.wait_for(lambda seen=seen: revision != seen or stop.is_set(), timeout=1)
                    current = (
                        latest if revision != seen and time.monotonic() - received < 0.4 else None
                    )
                    seen = revision
                line = "data: " + json.dumps(current) if current else ": heartbeat"
                try:
                    self.wfile.write((line + "\n\n").encode())
                    self.wfile.flush()
                except OSError:
                    return

    with (
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp,
        ThreadingHTTPServer(("127.0.0.1", http_port), Handler) as server,
    ):
        udp.bind((bind, port))
        udp.settimeout(0.25)
        worker = threading.Thread(target=receive, daemon=True)
        worker.start()
        print(
            json.dumps(
                dict(viewer=f"http://127.0.0.1:{server.server_port}/", udp=list(udp.getsockname()))
            ),
            flush=True,
        )
        try:
            server.timeout = 0.25
            while not stop.is_set():
                server.handle_request()
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            with lock:
                lock.notify_all()
            worker.join(timeout=1)


# Targets in the LAM ARKit basis. Use phoneme identity, including bilabial
# closures and labiodentals, rather than estimating jaw motion from loudness.
def viseme(symbol):
    phone = symbol.rstrip("012")
    if phone in {"SIL", "+SPN+", "+NSN+", "<sil>", "<s>", "</s>"}:
        return {}
    if phone in {"M", "B", "P"}:
        return dict(mouthPressLeft=0.46, mouthPressRight=0.46)
    if phone in {"F", "V"}:
        return dict(
            jawOpen=0.09, mouthRollLower=0.57, mouthUpperUpLeft=0.14, mouthUpperUpRight=0.14
        )
    if phone in {"W", "UW", "UH"}:
        return dict(jawOpen=0.14, mouthPucker=0.58, mouthFunnel=0.18)
    if phone in {"OW", "OY", "AO", "AW"}:
        return dict(jawOpen=0.34, mouthFunnel=0.58, mouthPucker=0.22)
    if phone in {"AA", "AE", "AH", "AY"}:
        return dict(jawOpen=0.51, mouthLowerDownLeft=0.12, mouthLowerDownRight=0.12)
    if phone in {"IH", "IY", "EY", "EH", "Y"}:
        return dict(jawOpen=0.22, mouthStretchLeft=0.27, mouthStretchRight=0.27)
    if phone in {"R", "ER", "CH", "SH", "JH", "ZH"}:
        return dict(jawOpen=0.13, mouthFunnel=0.24)
    return dict(jawOpen=0.11, mouthStretchLeft=0.075, mouthStretchRight=0.075)


def speech_track(path):
    from pocketsphinx import Decoder, get_model_path

    with wave.open(str(path), "rb") as stream:
        rate = stream.getframerate()
        count = stream.getnframes()
        if (
            stream.getsampwidth() != 2
            or stream.getnchannels() not in (1, 2)
            or not 8000 <= rate <= 96000
            or count < rate // 10
            or count > rate * 120
            or path.stat().st_size > 48_000_000
        ):
            raise ValueError("Use up to two minutes of mono or stereo 16-bit PCM WAV")
        raw = stream.readframes(count)
        if len(raw) != count * 2 * stream.getnchannels():
            raise ValueError("Truncated WAV")
        samples = np.frombuffer(raw, dtype="<i2").reshape(count, -1).mean(axis=1)
        clean = io.BytesIO()
        with wave.open(clean, "wb") as output:
            output.setparams(stream.getparams())
            output.writeframes(raw)
    if rate != 16000:
        import cv2

        samples = cv2.resize(
            samples[:, None], (1, round(count * 16000 / rate)), interpolation=cv2.INTER_AREA
        )
    phones = Path(get_model_path()) / "en-us/en-us-phone.lm.bin"
    decoder = Decoder(
        allphone=str(phones),
        lm=None,
        samprate=16000,
        beam=1e-20,
        pbeam=1e-20,
        lw=2.0,
        loglevel="ERROR",
    )
    decoder.start_utt()
    decoder.process_raw(samples.astype("<i2").tobytes(), False, True)
    decoder.end_utt()
    duration = count / rate
    cues = []
    for part in decoder.seg() or ():
        start = part.start_frame / 100
        end = min(duration, (part.end_frame + 1) / 100)
        if end > start:
            cues.append(dict(start=start, end=end, phone=part.word, weights=viseme(part.word)))
    if not any(c["weights"] for c in cues):
        raise ValueError("No phonemes detected in WAV")
    return dict(
        duration=duration, cues=cues, audio=base64.b64encode(clean.getvalue()).decode("ascii")
    )

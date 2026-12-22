"""Offline protocol, Gaussian binding, camera and audio checks."""

import base64
import io
import json
import struct
import wave

import numpy as np
import pytest

from astrally.face import actor
from astrally.face.performance import NAMES, WIRE, decode_packet, speech_track, viseme


def packet(name="Actor", frame=4, **pose):
    text = name.encode()
    values = [pose.get(k, 0) for k in WIRE]
    return (
        b"\x06\0\0\0$"
        + b"00000000-0000-0000-0000-000000000000"
        + struct.pack("!I", len(text))
        + text
        + struct.pack("!IfIIB61f", frame, 0.25, 60, 1, 61, *values)
    )


def test_protocol():
    message = decode_packet(packet(name="対象", eyeBlinkLeft=1, jawOpen=0.8, headYaw=-0.45))
    assert len(WIRE) == 61 and len(NAMES) == 52
    assert WIRE[17] == "jawOpen" and WIRE[52] == "headYaw"
    assert message["subject"] == "対象" and message["frame"] == 4
    assert message["pose"]["eyeBlinkLeft"] == 1 and message["pose"]["eyeBlinkRight"] == 0
    assert message["pose"]["jawOpen"] == pytest.approx(0.8)
    assert message["pose"]["headYaw"] == pytest.approx(-0.45)


@pytest.mark.parametrize(
    "value",
    [
        b"",
        packet()[:-1],
        packet() + b"x",
        packet(""),
        packet(jawOpen=float("nan")),
        b"\x05" + packet()[1:],
    ],
)
def test_packet_reject(value):
    with pytest.raises(ValueError):
        decode_packet(value)


def test_phones_are_distinct():
    assert not viseme("SIL")
    assert viseme("M") == viseme("P") and "jawOpen" not in viseme("B")
    assert viseme("AH1")["jawOpen"] > viseme("IY")["jawOpen"]
    assert "mouthPucker" in viseme("UW")
    for phone in ("TH", "AA", "P", "SH", "OW", "AO", "V", "UW", "IH"):
        assert set(viseme(phone)) <= set(NAMES)


def test_render_covariance_and_yaw():
    pytest.importorskip("cv2")
    values = np.zeros((20018, 14), "f")
    values[:, 7:10] = [0.003, 0.001, 0.0001]
    values[:, [10, 13]] = 2**-0.5
    model = actor.gaussian_model(values)
    b = model[0, 3:12].reshape(3, 3)
    np.testing.assert_allclose((b @ b.T).diagonal(), [1e-6, 9e-6, 1e-8], atol=1e-11)
    for angle in (0, 30, 60, 90, 135, 180, -135, -90, -60, -30):
        c = actor.camera(angle)
        r = np.array(c["R"])
        assert np.linalg.det(r) == pytest.approx(1)
        np.testing.assert_allclose(r @ -np.array(c["centre"]), [0, 0, 0.8], atol=1e-9)


def test_tiny_wav_rejected(tmp_path):
    pytest.importorskip("pocketsphinx")
    path = tmp_path / "tiny.wav"
    with wave.open(str(path), "wb") as stream:
        stream.setparams((1, 2, 96000, 0, "NONE", ""))
        stream.writeframes(b"\0\0")
    with pytest.raises(ValueError, match="PCM WAV"):
        speech_track(path)


def test_speech_timing_and_metadata(monkeypatch, tmp_path):
    sphinx = pytest.importorskip("pocketsphinx")
    from types import SimpleNamespace

    class FakeDecoder:
        def __init__(self, **kw):
            pass

        def start_utt(self):
            pass

        def process_raw(self, raw, *args):
            assert len(raw) == 32000

        def end_utt(self):
            pass

        def seg(self):
            return [
                SimpleNamespace(start_frame=0, end_frame=39, word="M"),
                SimpleNamespace(start_frame=40, end_frame=99, word="AA"),
            ]

    monkeypatch.setattr(sphinx, "Decoder", FakeDecoder)
    path = tmp_path / "test.wav"
    with wave.open(str(path), "wb") as stream:
        stream.setparams((2, 2, 16000, 0, "NONE", ""))
        stream.writeframes(bytes(64000))
    with path.open("ab") as stream:
        stream.write(b"unrelated metadata")
    track = speech_track(path)
    assert track["cues"][0]["end"] == track["cues"][1]["start"] == 0.4
    assert track["cues"][1]["end"] == track["duration"] == 1
    payload = base64.b64decode(track["audio"])
    assert b"unrelated metadata" not in payload
    with wave.open(io.BytesIO(payload)) as stream:
        assert stream.getnframes() == 16000


def test_payload_preserves_static_viewer_and_script_boundaries(tmp_path):
    from astrally.face.train import write_viewer

    model = np.zeros((10, 25), "f")
    write_viewer(tmp_path, model, {}, "credit", "front")
    assert "function pose(weights)" not in (tmp_path / "viewer.html").read_text()
    write_viewer(tmp_path, model, {}, "credit", "front", dict(targets={}, speech=None))
    text = (tmp_path / "viewer.html").read_text()
    assert "function pose(weights)" in text
    payload = json.loads(text.split('id="payload">')[1].split("</script>")[0])
    assert base64.b64decode(payload["model"]) == model.tobytes()

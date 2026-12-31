"""Exercise the standalone rig without macOS, Blender, a model or a network."""

import base64
import json
import sys
import wave

import numpy as np
import pytest
from PIL import Image, ImageDraw

from astrally.cli import main
from astrally.face import avatar
from astrally.movie.project import sha256


@pytest.fixture
def portrait(tmp_path):
    source = tmp_path / "input.png"
    marks = tmp_path / "marks.json"
    image = Image.new("RGB", (320, 400), "white")
    draw = ImageDraw.Draw(image)
    draw.ellipse((45, 23, 275, 343), fill="tan")
    for x in (120, 200):
        draw.ellipse((x - 15, 152, x + 15, 168), fill="black")
    draw.line((130, 240, 190, 240), fill="red")
    image.save(source)
    marks.write_text(
        json.dumps(
            dict(
                image_left=[0.375, 0.4, 0.1, 0.04],
                image_right=[0.625, 0.4, 0.1, 0.04],
                mouth=[0.5, 0.6, 0.19],
            )
        )
    )
    return source, marks, tmp_path / "viewer.html"


def unpack(output):
    text = output.read_text()
    return json.loads(text.split('id="avatar">')[1].split("</script>")[0])


@pytest.mark.usefixtures("standalone_install")
def test_cli_reopens_packed_geometry(portrait, monkeypatch, capsys):
    source, marks, output = portrait
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "astrally",
            "--json",
            "face-avatar",
            str(source),
            "--landmarks",
            str(marks),
            "--plain-background",
            "-o",
            str(output),
        ],
    )
    assert main() == 0
    report = json.loads(capsys.readouterr().out)
    assert report["diagnostic_only"] and report["foreground"]
    assert report["source_sha256"] == sha256(source)
    assert report["bytes"] == output.stat().st_size < 4_000_000
    model = unpack(output)["model"]
    raw = base64.b64decode(model["splats"], validate=True)
    assert len(raw) == report["points"] * 10
    records = np.frombuffer(raw, dtype=[("xyz", "<i2", 3), ("rgba", "u1", 4)])
    counts = model["counts"]
    assert all(counts.values()) and sum(counts.values()) == len(records)
    interior, skin, left, right = np.split(records, np.cumsum(list(counts.values()))[:-1])
    assert np.ptp(skin["xyz"][:, 2]) > 4000
    assert left["xyz"][:, 0].max() < 0 < right["xyz"][:, 0].min()
    assert len(interior) and model["mouth"] == pytest.approx([0, 1, 0.76])
    assert main() == 2
    assert "already exists" in json.loads(capsys.readouterr().err)["error"]
    assert unpack(output)["model"] == model


@pytest.mark.parametrize(
    "bad",
    [
        {"image_left": [0.8, 0.4, 0.1, 0.04]},
        {"image_left": [0.375, 0.1, 0.1, 0.04]},
        {"mouth": [0.5, 0.1, 0.15]},
        {"mouth": [0.5, 0.6, 0]},
        {"mouth": [0.5, 0.6, float("nan")]},
        {"extra": "</script>"},
    ],
)
def test_reject_bad_landmarks(portrait, bad):
    source, marks, output = portrait
    marks.write_text(json.dumps(json.loads(marks.read_text()) | bad))
    with pytest.raises(ValueError):
        avatar.build(source, output, landmarks=marks)
    assert not output.exists()


def test_vision_path_preserves_alpha_and_disables_closed_lids(portrait, monkeypatch):
    source, marks, output = portrait
    image = Image.open(source).convert("RGBA")
    image.putpixel((0, 0), (0, 0, 0, 0))
    image.save(source)

    def detect(image, segment):
        assert not segment
        data = json.loads(marks.read_text())
        data["image_left"][3] = 0.005
        return avatar.Landmarks.model_validate(data)

    monkeypatch.setattr(avatar, "detect", detect)
    avatar.build(source, output, resolution=128)
    model = unpack(output)["model"]
    assert model["counts"]["lid0"] == 0 < model["counts"]["lid1"]


def test_capture_case_and_column_order(tmp_path):
    path = tmp_path / "capture.csv"
    path.write_text("Timecode,jawOpen,EyeBlinkLeft,MouthFunnel\n0,.6,.4,0\n1,0,0,.8\n")
    track = avatar.motion(capture=path, fps=30)
    assert track["frames"] == 2 and track["fps"] == 30
    assert track["rows"] == [[0.4, 0, 0, 0, 0.6, 0, 0], [0, 0, 0, 0, 0, 0, 0.8]]


@pytest.mark.parametrize(
    "csv",
    [
        "",
        "unknown\n0",
        "jawOpen\nnan",
        "jawOpen\n1.1",
        "jawOpen\n-.1",
        "jawOpen,JAWOPEN\n0,0",
        "jawOpen\n0,1",
    ],
)
def test_invalid_capture(tmp_path, csv):
    path = tmp_path / "capture.csv"
    path.write_text(csv)
    with pytest.raises(ValueError):
        avatar.motion(capture=path)


def test_vowel_intervals_and_audio(portrait):
    source, marks, output = portrait
    audio = source.with_suffix(".wav")
    with wave.open(str(audio), "wb") as stream:
        stream.setparams((1, 2, 8000, 0, "NONE", ""))
        stream.writeframes(bytes(16000))
    sheet = source.with_suffix(".json")
    cues = [dict(start=1, endExclusive=4, vowel="a"), dict(start=5, endExclusive=9, vowel="o")]
    sheet.write_text(json.dumps(dict(fps=10, intervals=cues)))
    avatar.build(source, output, landmarks=marks, speech=sheet, audio=audio)
    track = unpack(output)["track"]
    assert track["intervals"] == cues and track["frames"] == 10
    assert base64.b64decode(track["audio"]) == audio.read_bytes()
    cues[1]["start"] = 3
    sheet.write_text(json.dumps(dict(fps=10, intervals=cues)))
    with pytest.raises(ValueError, match="overlapping"):
        avatar.motion(speech=sheet)
    with pytest.raises(ValueError, match="ends before"):
        avatar.attach_audio(dict(kind="capture", frames=11, fps=10), audio)
    with pytest.raises(ValueError, match="requires"):
        avatar.attach_audio(avatar.motion(), audio)


@pytest.mark.parametrize(
    ("point", "feature"), [((160, 240), "Mouth"), ((120, 160), "Eye"), ((200, 160), "Eye")]
)
def test_reject_missing_feature_surface(portrait, point, feature):
    source, marks, output = portrait
    image = Image.open(source).convert("RGBA")
    x, y = point
    ImageDraw.Draw(image).rectangle((x - 4, y - 4, x + 4, y + 4), fill=(0, 0, 0, 0))
    image.save(source)
    with pytest.raises(ValueError, match=feature):
        avatar.build(source, output, landmarks=marks)
    assert not output.exists()


def test_webgl_lip_separation(portrait, tmp_path):
    """Opt in with FACE_AVATAR_CHROME pointing to a local headless Chrome binary."""
    import os
    import subprocess

    browser = os.environ.get("FACE_AVATAR_CHROME")
    if not browser:
        pytest.skip("Set FACE_AVATAR_CHROME to run the WebGL regression")
    source, marks, output = portrait
    avatar.build(source, output, landmarks=marks, resolution=256)
    # Local y=1 lies within .001 units of a splat row. Opening the jaw must
    # carry that row to a rim, leaving the centre of the mouth unobstructed.
    script = """<script>
    if (!$("err").textContent) {
      controls.jaw.value=1;
      controls.jaw.oninput();
      const px=new Uint8Array(4);
      const centre=480-(model.mouth[1]-model.mid)*240;
      const samples=[];
      for(let i=-19;i<=5;i++){
        gl.readPixels(480, Math.round(centre)+i, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px);
        samples.push([i,...px]);
      }
      $("reset").click();
      const ok=!gl.getError() && +controls.jaw.value===0;
      document.body.textContent=ok?JSON.stringify(samples):"failed";
    }
    </script>"""
    probe = tmp_path / "probe.html"
    probe.write_text(output.read_text().replace("</body>", script + "</body>"))
    run = subprocess.run(
        [
            browser,
            "--headless",
            "--no-first-run",
            "--disable-background-networking",
            f"--user-data-dir={tmp_path / 'profile'}",
            "--enable-unsafe-swiftshader",
            "--dump-dom",
            probe.as_uri(),
        ],
        capture_output=True,
        check=True,
        timeout=45,
    )
    rows = json.loads(run.stdout.partition(b"<body>")[2].partition(b"</body>")[0])
    assert len(rows) == 25
    # Teeth can be bright. The sentinel lip is red, unlike any interior sample.
    assert not [row for row in rows if row[4] != 255 or row[1] - row[2] > 99]

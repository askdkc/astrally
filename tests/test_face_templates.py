"""Regression checks for the Studio head library and JAPANIMATION handoff."""

import shutil
from argparse import Namespace
from pathlib import Path

import pytest

from astrally.docs.japanimation import plan
from astrally.docs.production import production_root
from astrally.face.templates import cli
from astrally.movie.project import sha256


def test_retired_library_absent():
    rows = cli.execute(Namespace(face_command="verify"))
    assert rows["verified_hashes"] and rows["templates"] == []
    assert cli.execute(Namespace(face_command="list", approved=True))["templates"] == []
    assert not list(cli.DATA.glob("J??.*"))
    folder = production_root() / ".agents/skills/japanimation-workflow/references"
    assert "faces derive" not in plan(folder, ["face-library"])["scenes"]["face-library"]["撮影"]
    examples = Path(__file__).resolve().parents[1] / "examples/japanimation-faces"
    assert not [p for p in examples.rglob("*") if p.suffix in {".jpg", ".mp4", ".png", ".blend"}]


def test_cannot_import_or_derive_old_sample(tmp_path):
    for i in range(1, 11):
        key = f"J{i:02}"
        with pytest.raises(ValueError, match="Retired"):
            cli.read_asset(key, verify=False)
        with pytest.raises(ValueError, match="Retired"):
            cli.derive(Namespace(template=key, candidate=True, out=tmp_path / "test.blend"))
    assert not list(tmp_path.iterdir())


def test_changed_raw_source_or_returned_sample_fails_preflight(tmp_path, monkeypatch):
    source = tmp_path / "Studio.blend"
    shutil.copyfile(cli.DATA / "Studio.blend", source)
    monkeypatch.setattr(cli, "DATA", tmp_path)
    assert cli.verify_sources() == cli.SOURCE_SHA256
    (tmp_path / "J05.json").write_text("{}")
    with pytest.raises(ValueError, match="Retired"):
        cli.verify_sources()
    source.write_bytes(b"changed")
    with pytest.raises(ValueError, match="Changed"):
        cli.verify_sources()


def test_renamed_samples_rejected(tmp_path, monkeypatch):
    from zipfile import ZipFile

    from astrally.production import gateway, project_resources, retired, studio_job

    blob = tmp_path / "other.blend"
    blob.write_bytes(b"retired fixture")
    monkeypatch.setattr(retired, "REJECTED", {sha256(blob)})
    monkeypatch.setattr(retired, "SIZES", {blob.stat().st_size})
    with ZipFile(tmp_path / "archive.zip", "w") as archive:
        archive.write(blob, "other.jpg")
    assert not project_resources.inventory(tmp_path)["media"]
    assert not project_resources.inventory(tmp_path)["archives"]
    with pytest.raises(ValueError, match="Retired"):
        studio_job.Input.pin(blob)
    with pytest.raises(ValueError, match="Retired"):
        gateway.validate_artwork(tmp_path, ["other.blend"])


@pytest.mark.parametrize("bad", ["Jaw=nan", "A=1", "Jaw=2", "Blink.L=1", "Chin=-inf"])
def test_reject_mixed_channels(bad):
    with pytest.raises(ValueError):
        cli.sliders([bad])


def test_identity_boundaries():
    assert cli.sliders(["Jaw=-1", "Tilt=1"]) == {"ID.Jaw": -1, "ID.Tilt": 1}
    with pytest.raises(ValueError):
        cli.sliders(["Nose=0", "Nose=.1"])


def test_primary_proofs_stay_with_each_character(tmp_path, monkeypatch):
    from PIL import Image

    from astrally.face.templates import proofs

    images = tmp_path / "images"
    (images / "subject").mkdir(parents=True)
    Image.new("RGB", (8, 8)).save(images / "subject/detail.png")
    plates = {}

    def capture(path, title, label, items, cols, size):
        plates[path.relative_to(tmp_path).as_posix()] = [p.name for p, _ in items]

    monkeypatch.setattr(proofs, "sheet", capture)
    proofs.plates(images, tmp_path, {"subject": "Subject"})
    assert "index.jpg" not in plates
    assert plates["subject/A.jpg"] == [f"A{i}.png" for i in range(len(proofs.ANGLES))]
    assert "subject/expressions.jpg" in plates

"""Contract tests through the actual Astrally CLI and local release boundary."""

from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
CHECKS = (
    "left_articulation",
    "right_articulation",
    "occlusion",
    "contact",
    "line_finish",
    "shot_framing",
    "costume_identity",
)


def call(*args: str | Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "astrally.cli", "output-check", *map(str, args)],
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        check=False,
    )


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path: Path, data: dict) -> Path:
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.fixture
def case(tmp_path, standalone_install):
    source = tmp_path / "cel.png"
    im = Image.new("RGB", (64, 48), "white")
    ImageDraw.Draw(im).line((6, 9, 42, 32), fill="black", width=3)
    im.save(source)
    spec = write_json(
        tmp_path / "spec.json",
        {
            "cut": "A02",
            "phase": "crossing",
            "producer": "artist-01",
            "pose_reference": {"id": "authored-test-reference", "version": "1"},
            "production_reference": {"id": "authored-production-reference", "version": "2"},
            "stage": "line_art",
            "standard": "hand_cel",
        },
    )
    review = {
        "candidate_sha256": digest(source),
        "spec_sha256": digest(spec),
        "reviewer": "review-desk-01",
        "findings": {
            k: {
                "verdict": "pass",
                "candidate_region": [1, 1, 48, 40],
                "reference_region": [0.01, 0.02, 0.9, 0.9],
                "observation": "Synthetic control: registered witness in test asset.",
            }
            for k in CHECKS
        },
    }
    review_path = tmp_path / "review.json"
    stage_path = tmp_path / "staged.png"
    return source, spec, review, review_path, stage_path


def test_artwork_defect_refuses_staging_before_any_output(case):
    source, spec, review, review_path, stage_path = case
    review["findings"]["right_articulation"]["verdict"] = "fail"
    result = call(source, spec, "--review", write_json(review_path, review), "--stage", stage_path)
    assert result.returncode == 3, result.stderr
    report = json.loads(result.stdout)
    assert report["status"] == "revise"
    assert report["failed"] == ["right_articulation"]
    assert not stage_path.exists()


def test_no_review_holds_and_positive_stages_exact_bytes(case):
    source, spec, review, review_path, stage_path = case
    pending = call(source, spec, "--stage", stage_path)
    assert pending.returncode == 3
    assert json.loads(pending.stdout)["status"] == "awaiting_review"
    assert not stage_path.exists()
    write_json(review_path, review)
    approved = call(source, spec, "--review", review_path, "--stage", stage_path)
    assert approved.returncode == 0, approved.stderr
    assert stage_path.read_bytes() == source.read_bytes()
    duplicate = call(source, spec, "--review", review_path, "--stage", stage_path)
    assert duplicate.returncode != 0
    assert stage_path.read_bytes() == source.read_bytes()


def test_stale_review_fails_even_when_replacement_decodes(case):
    source, spec, review, review_path, stage_path = case
    copied = io.BytesIO(source.read_bytes())
    with Image.open(copied) as original:
        altered = original.copy()
    altered.putpixel((10, 10), (9, 8, 7))
    altered.save(source)
    bad = call(source, spec, "--review", write_json(review_path, review), "--stage", stage_path)
    assert bad.returncode != 0
    assert "candidate" in bad.stderr.lower()
    assert not stage_path.exists()


@pytest.mark.parametrize(
    ("bad_case", "reason"),
    [
        ("self", "their own output"),
        ("missing_check", "every required check"),
        ("out_of_frame", "outside decoded image"),
        ("blank_witness", "blank or flat"),
        ("stale_spec", "different shot specification"),
    ],
)
def test_malformed_or_unreviewed_evidence_cannot_stage(case, bad_case, reason):
    source, spec, review, review_path, stage_path = case
    if bad_case == "self":
        review["reviewer"] = "ARTIST-01"
    elif bad_case == "missing_check":
        del review["findings"]["left_articulation"]
    elif bad_case == "out_of_frame":
        review["findings"]["left_articulation"]["candidate_region"] = [0, 0, 65, 48]
    elif bad_case == "blank_witness":
        review["findings"]["left_articulation"]["candidate_region"] = [60, 1, 63, 4]
    else:
        spec.write_bytes(spec.read_bytes() + b" ")
    failed = call(source, spec, "--review", write_json(review_path, review), "--stage", stage_path)
    assert failed.returncode == 2
    assert reason in failed.stderr
    assert not stage_path.exists()


def test_correct_anatomy_does_not_clear_wrong_production_costume(case):
    source, spec, review, review_path, stage_path = case
    review["findings"]["costume_identity"]["verdict"] = "fail"
    result = call(source, spec, "--review", write_json(review_path, review), "--stage", stage_path)
    assert result.returncode == 3
    report = json.loads(result.stdout)
    assert report["failed"] == ["costume_identity"]
    assert report["findings"]["costume_identity"]["reference_role"] == "production"
    assert not stage_path.exists()


def test_finished_still_requires_color_material_and_lighting(case):
    source, spec, review, review_path, stage_path = case
    spec_data = json.loads(spec.read_text())
    spec_data["stage"] = "finished_still"
    write_json(spec, spec_data)
    review["spec_sha256"] = digest(spec)
    failed = call(source, spec, "--review", write_json(review_path, review), "--stage", stage_path)
    assert failed.returncode == 2 and "every required check" in failed.stderr
    assert not stage_path.exists()


def test_uncertain_occlusion_never_stages(case):
    source, spec, review, review_path, stage_path = case
    review["findings"]["occlusion"]["verdict"] = "uncertain"
    result = call(source, spec, "--review", write_json(review_path, review), "--stage", stage_path)
    assert result.returncode == 3
    assert json.loads(result.stdout)["unresolved"] == ["occlusion"]
    assert not stage_path.exists()


def test_director_framing_override_does_not_replace_costume_authority(case):
    source, spec, review, review_path, _ = case
    spec_data = json.loads(spec.read_text())
    spec_data["framing_reference"] = {"id": "new-director-wide", "version": "3"}
    write_json(spec, spec_data)
    review["spec_sha256"] = digest(spec)
    result = call(source, spec, "--review", write_json(review_path, review))
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["framing_reference"]["id"] == "new-director-wide"
    assert report["findings"]["shot_framing"]["reference_role"] == "framing"
    assert report["production_reference"]["id"] == "authored-production-reference"
    assert report["findings"]["costume_identity"]["reference_role"] == "production"


def test_costume_gate(case):
    source, spec, review, review_path, staged = case
    art = ROOT / "examples/costume/fit-ref.png"
    data = json.loads(spec.read_bytes())
    data["production_reference"]["sha256"] = digest(art)
    data["costume_regions"] = {
        "trim": {"reference": [35, 15, 55, 80], "candidate": [35, 15, 55, 80]},
        "buttons": {"reference": [104, 53, 142, 84], "candidate": [110, 60, 148, 91]},
    }
    write_json(spec, data)
    review["spec_sha256"] = digest(spec)
    im = Image.open(art).convert("RGBA")
    im.paste(im.crop((104, 53, 142, 84)), (110, 60))
    im.putpixel((0, 0), (255, 0, 0, 255))
    im.save(source)
    args = (source, spec, "--costume-reference", art)
    assert call(source, spec).returncode == 2
    assert call(source, spec, "--costume-reference", source).returncode == 2
    report = json.loads(call(*args).stdout)
    assert report["costume_check"]["matched"]
    assert report["status"] == "awaiting_review"
    review["candidate_sha256"] = digest(source)
    assert call(*args, "--review", write_json(review_path, review)).returncode == 0

    im.paste(im.getpixel((111, 61)), (124, 64, 133, 72))
    im.save(source)
    review["candidate_sha256"] = digest(source)
    result = call(*args, "--review", write_json(review_path, review), "--stage", staged)
    assert result.returncode == 3 and not staged.exists()
    report = json.loads(result.stdout)
    assert report["failed"] == ["costume_identity"] and report["status"] == "revise"
    regions = report["costume_check"]["regions"]
    assert regions["trim"]["matched"]
    assert regions["buttons"]["changed_pixels"] == 72
    assert regions["buttons"]["difference_box"] == [124, 64, 133, 72]


@pytest.mark.parametrize("box", [[0, 0, 5, 5], [-1, 0, 4, 5], [1, 1, 48, 41]])
def test_invalid_costume_regions(case, box):
    from astrally.production.output_check import review_still

    source, spec, *_ = case
    data = json.loads(spec.read_bytes())
    data["production_reference"]["sha256"] = digest(source)
    candidate = [1, 1, 48, 40] if box[-1] == 41 else box
    data["costume_regions"] = {"cuff": {"reference": box, "candidate": candidate}}
    with pytest.raises(ValueError, match="costume|Costume"):
        review_still(source.read_bytes(), json.dumps(data).encode(), None, source.read_bytes())

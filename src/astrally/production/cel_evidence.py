"""Signed cel inventory and measured scene evidence for production stages 8–12."""

from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from astrally.finish.cel_guard import (
    _run_worker,
    _validate_worker_result,
    check_policy,
)
from astrally.movie.project import read_json, sha256
from astrally.scripts.cel_law import prove_cels


def inventory(paths):
    pins = set()
    for key, path in paths.items():
        if not key.startswith("cel."):
            continue
        with Image.open(path, formats=["PNG"]) as image:
            if getattr(image, "n_frames", 1) != 1:
                raise ValueError("Cel inventory requires single stills")
            image.verify()
        pins.add(sha256(path))
    if not pins:
        raise ValueError("Stage 08 requires reviewed cel.* PNG artwork")
    return pins


def audit_edit(plan, paths, artwork):
    from astrally.finish.timeline import Edit

    recipe = paths["recipe"]
    edit = Edit.model_validate(read_json(recipe))
    edit.check()
    if not check_policy(edit) or "render_recipe" in paths:
        raise ValueError("Signed cel production requires one japanimation-cel recipe")
    if (
        edit.size != [plan.width, plan.height]
        or edit.frames != plan.frames
        or Fraction(edit.fps) != plan.fps
    ):
        raise ValueError("Cel edit differs from the signed production clock")
    shots = {}
    for clip in edit.clips:
        scene = paths[f"scene.{clip.id}"]
        if (
            Path(clip.cel_scene).is_absolute()
            or scene.suffix.lower() != ".blend"
            or (recipe.parent / clip.cel_scene).resolve(strict=True) != scene
        ):
            raise ValueError(f"Unbound guarded scene for {clip.id}")
        digest = sha256(scene)
        last = clip.first + clip.end - clip.start - 1
        clock = clip.first, last, edit.size, edit.fps, "cpu"
        with TemporaryDirectory() as temp:
            output = Path(temp) / "audit"
            output.mkdir()
            worker = _run_worker(scene, output, *clock, mode="audit")
            receipt = _validate_worker_result(output, digest, *clock, worker, audit=True)
        motion = receipt["motion"]
        unknown = set(motion["rasters"]) - artwork
        if unknown:
            facts = dict(motion["facts"], unknown=len(unknown))
            try:
                prove_cels(facts, last - clip.first + 1)
            except ValueError as error:
                raise ValueError(f"{clip.id}: unreviewed cel artwork. {error}") from error
            raise ValueError(f"{clip.id}: unreviewed cel artwork")
        shots[clip.id] = dict(scene=digest, motion=motion)
    return shots

"""Shared eye-opening and mouth-line convention for annotated studio views."""

from collections.abc import Iterable
from typing import Literal

Definition = Literal["eye-opening-mouth-line/1"]
STUDY_DEFINITION: Definition = "eye-opening-mouth-line/1"

# These are surface markings, not the volumetric head or background. Keep their
# mesh IDs for visibility and geometry checks until the coverage reduction.
SURFACE_MARKS = frozenset({"eyelid_crease", "lower_lip_accent"})
_FEATURES = frozenset({"xl", "xr", "il", "ir", "bl", "br", "lip"}) | SURFACE_MARKS


def _feature(name: str) -> str | None:
    if name == "Mouth":
        return "lip"
    if name == "Lip lower":
        return "lower_lip_accent"
    stem, _, side = name.rpartition(".")
    if side not in ("L", "R"):
        return None
    # Anatomical side is fixed by the frontal image. Never swap at profile.
    suffix = "l" if side == "R" else "r"
    if stem == "Crease":
        return "eyelid_crease"
    if stem == "Brow":
        return "b" + suffix
    if stem in ("Limbus", "Iris", "Pupil", "Spark", "Catchlight", "Lower glow"):
        return "i" + suffix
    if stem in ("Sclera", "Lower lid", "Upper liner") or stem.startswith("Lash."):
        return "x" + suffix
    return None


def study_features(names: Iterable[str]) -> dict[str, str]:
    """Build just the studio feature portion of a registration for inspection."""
    return {name: role for name in names if (role := _feature(name)) is not None}


def check_definition(
    objects: dict[str, str], definition: Definition | None, references: Iterable[Definition | None]
) -> None:
    if any(ref != definition for ref in references):
        raise ValueError("Reference and CG part definitions differ")
    if definition is None:
        if SURFACE_MARKS.intersection(objects.values()):
            raise ValueError("Surface marks require a shared part definition")
        return
    specified = {name: role for name, role in objects.items() if role in _FEATURES}
    if specified != study_features(objects):
        raise ValueError("Mesh labels conflict with the registered eye and mouth definition")


def coverage_labels(objects: dict[str, str]) -> dict[str, str]:
    """Merge only after the renderer has resolved occlusion, before applying 50% coverage."""
    return {name: "face" if role in SURFACE_MARKS else role for name, role in objects.items()}

"""Compile shot lighting intent into an editable production and QA handoff."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from astrally.production.color_quality import recommendations

Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
Targets = Annotated[list[Label], Field(min_length=1, max_length=24)]

# Directions and relative effects are design hypotheses, not production
# wattages. Each pattern has a distinctive failure that must be checked.
_PATTERNS = {
    "dialogue-close": (
        "Conversation close-up",
        "eyeline and expression",
        ("soft directional key", "limited cheek fill", "quiet background"),
        ("read both eyes without erasing brow, nose or lip design", "compare opposite face angle"),
    ),
    "dialogue-two-shot": (
        "Two-shot / reverse coverage",
        "shared source direction",
        ("shared environmental key", "subject-specific bounce when needed"),
        (
            "check both eyelines and screen-side shadow across the edit",
            "do not key opposite faces independently by default",
        ),
    ),
    "window-interior": (
        "Day interior",
        "visible window and room depth",
        ("large window key", "interior bounce", "shadow-side negative fill"),
        (
            "retain window-side contrast and readable room depth",
            "separate sunlight from exposure change",
        ),
    ),
    "day-clear": (
        "Clear daylight",
        "sun and sky",
        ("directional sun", "sky fill", "ground bounce"),
        (
            "compare shadow direction across foreground and background",
            "protect bright surface detail",
        ),
    ),
    "day-overcast": (
        "Overcast exterior",
        "broad sky and contact",
        ("soft sky", "weak environmental direction", "contact shadow"),
        ("avoid hard double shadows and floating feet", "retain separation without a studio rim"),
    ),
    "sunset-exterior": (
        "Sunrise / sunset",
        "low sun and cool sky",
        ("low warm direction", "cool sky bounce", "depth-dependent haze"),
        ("warm edges without turning every dark plane orange", "match sun direction across cuts"),
    ),
    "night-practical": (
        "Night with practicals",
        "visible or implied practical",
        ("motivated practical", "local bounce", "restrained ambient"),
        (
            "proof practical core and surrounding falloff separately",
            "do not raise all the blacks to show the face",
        ),
    ),
    "night-moon": (
        "Moonlit exterior",
        "large-scale clean shapes",
        ("single directional moon cue", "low sky fill", "small warm practical if motivated"),
        ("distinguish night silhouette from clipped black", "avoid conflicting shadows"),
    ),
    "backlit-fog": (
        "Backlit haze / atmospheric rays",
        "source–occluder–volume",
        ("backlight", "physical blockers", "spatial volume", "weak subject fill"),
        (
            "track shaft anchor and silhouette across the camera move",
            "check density by depth and volume boundaries",
        ),
    ),
    "stage-live": (
        "Live stage / concert",
        "performer, rig and cue",
        ("performer key", "motivated stage accent", "timed cue effects"),
        ("bind light cues to the shot clock", "distinguish planned flashes from sampling flicker"),
    ),
    "reflective-prop": (
        "Reflective / transmissive hero prop",
        "shape revealed by highlights",
        ("large reflection shape", "thin edge source", "controlled background contrast"),
        (
            "check highlight travel and contact shadow",
            "inspect reflection and transmission separately",
        ),
    ),
    "local-graze": (
        "Rock, fabric and carved relief",
        "small plane changes",
        ("tangent grazing source", "restricted receivers", "dark joints"),
        (
            "compare brighter ridges with unchanged recesses",
            "check protected nearby surfaces for spill",
        ),
    ),
    "hair-silhouette": (
        "Hair and fiber rim",
        "silhouette and strand direction",
        ("narrow edge light", "side key", "quiet background"),
        (
            "read roots and tips without a synthetic glowing outline",
            "review temporal highlight continuity",
        ),
    ),
    "graphic-emotion": (
        "Graphic or emotional accent",
        "selective artistic exception",
        ("restricted palette", "candidate-only accent", "protected continuity"),
        (
            "keep untreated baseline visible",
            "document where and why the non-physical accent is permitted",
        ),
    ),
}


class LightingBrief(BaseModel):
    """One directed lighting comparison; assets and media are not modified here."""

    model_config = ConfigDict(extra="forbid", strict=True)
    pattern: Label
    narrative_focus: Label
    reference: Label
    targets: Targets
    protected: Targets
    motivated_by: Label
    frame_kind: Literal["dialogue", "action", "insert", "establishing", "transition"]
    transition: Literal["continuous", "motivated_change", "hard_cut"]

    @model_validator(mode="after")
    def consistent_regions(self):
        a, b = set(self.targets), set(self.protected)
        if len(a) != len(self.targets) or len(b) != len(self.protected) or a & b:
            raise ValueError("Lighting targets and protected regions must be distinct and unique")
        return self


def _pattern(id_: str) -> dict[str, object]:
    title, focus, roles, checks = _PATTERNS[id_]
    return dict(id=id_, title=title, priority=focus, roles=roles, visual_checks=checks)


def pattern_catalog() -> dict[str, object]:
    """Return independently usable cards, never a shared mutable registry."""
    return {id_: _pattern(id_) for id_ in _PATTERNS}


def compile_lighting(raw: object) -> dict[str, object]:
    """Validate creative intent and return a bounded A/B plan, not an approval."""
    brief = LightingBrief.model_validate(raw)
    if brief.pattern not in _PATTERNS:
        raise ValueError(f"Unknown lighting pattern: {brief.pattern}")
    return {
        "version": "astrally.shot-lighting-plan/1",
        **brief.model_dump(exclude={"pattern"}),
        "pattern": _pattern(brief.pattern),
        "color_quality": recommendations(),
        "lock": (
            "editable_scene",
            "camera",
            "motion",
            "exposure",
            "display_transform",
            "materials",
        ),
        "isolation_steps": (
            "baseline",
            "light_only",
            "receivers",
            "protected_regions",
            "timed_playback",
        ),
        "required_evidence": (
            "reference_region",
            "editable_candidate",
            "aligned_before_after",
            "protected_region_masks",
            "untouched_control",
            "continuity_review",
        ),
        "human_approval": "pending",
    }

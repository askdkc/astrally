"""Generate closed Lispect obligations over the checked production prefix.

The independent role table defines the minimum authority at each transition.
The Python host authenticates the role signatures and measures the evidence.
No production text, paths or user-supplied code enter the proof program.
"""

import os
import shutil
from pathlib import Path

from astrally.direct.event_proof import conjunction
from astrally.scripts.cel_law import tool_path, verify_program

from . import model_guard
from .gates import Evidence, Intent

ROLE_BITS = {
    "director": 1,
    "artist": 2,
    "art_director": 4,
    "modeler": 8,
    "animator": 16,
    "cinematographer": 32,
    "visual": 64,
    "playback": 128,
    "technical": 256,
}
# Independent of the dispatcher's SIGNERS table. Require both to agree for
# every possible subset of actors, including empty and technical-only reviews.
REQUIRED = (1, 6, 70, 69, 67, 72, 72, 24, 144, 96, 448, 288, 449)
CATEGORIES = (
    "character_fidelity",
    "anatomy",
    "artistic_quality",
    "animation_quality",
    "cinematography",
    "physical_plausibility",
    "temporal_consistency",
    "technical_integrity",
)


def stage_law(
    number: int,
    prior: int,
    roles: tuple[str, ...],
    plan: Intent,
    evidence: Evidence | None,
    proof: dict,
) -> str:
    actual = sum(ROLE_BITS[role] for role in roles)
    required = REQUIRED[number - 1]
    individual = conjunction(
        [f"(= (logand available {bit}) {bit})" for bit in ROLE_BITS.values() if required & bit]
    )
    claims = [
        f"(= (+ {prior} 1) {number})",
        f"(= (= (logand available {actual}) {actual}) {individual})",
    ]
    if evidence is not None and number in (4, 5, 11, 13):
        claims.append(f"(= {int(evidence.art_approved is True)} 1)")
    if number == 2:
        if not evidence or not evidence.decisions:
            raise ValueError("Missing decisions for Lispect")
        selected = sum(d.decision == "select" for d in evidence.decisions.values())
        rejected = sum(d.decision == "reject" for d in evidence.decisions.values())
        claims.append(f"(= (+ {selected} {rejected}) {proof['resources']})")
    if number in (9, 10, 12) and plan.requires_cels:
        measured = sum(shot["motion"]["facts"]["frames"] for shot in proof["cel_shots"].values())
        claims.append(f"(= {measured} {plan.frames})")
    if 6 <= number <= 10 and plan.method == "3d":
        claims.extend(model_guard.production_claims(plan, number, proof.get("model_geometry")))
    if number in (9, 10) and plan.method == "3d":
        actors = len(plan.cast)
        hair = sum(actor.hair_dynamics for actor in plan.cast.values())
        claims.extend(
            [
                f"(= {proof['frames']} {plan.frames})",
                f"(= {len(proof['articulated'])} {actors})",
                f"(= {len(proof['contacts'])} {actors})",
                f"(= {len(proof['dynamic_hair'])} {hair})",
            ]
        )
        if number == 10 and plan.moving_camera:
            claims.append(f"(> {proof['camera_poses']} 1)")
    if number in (11, 13):
        if not evidence or not evidence.verdicts:
            raise ValueError("Missing verdicts for Lispect")
        passed = sum(
            1 << i for i, name in enumerate(CATEGORIES) if evidence.verdicts.get(name) == "pass"
        )
        claims.append(f"(= {passed} {255 if plan.cast else 252})")
    if number in (11, 12):
        claims.append(f"(= {proof['frames']} {plan.frames})")
    return (
        f"(defthm stage-{number} ((available i64))\n"
        "  (requires (and (>= available 0) (<= available 511)))\n"
        f"  {conjunction(claims)})\n"
    )


def verify(program: str, count: int) -> dict:
    override = os.environ.get("LISPECT")
    trusted = None
    if override:
        trusted = shutil.which("lispect", path=tool_path())
        if not trusted or Path(override).resolve(strict=True) != Path(trusted).resolve():
            raise ValueError("Untrusted production Lispect override")
    return verify_program(program, count, subject="production stages", executable=trusted)

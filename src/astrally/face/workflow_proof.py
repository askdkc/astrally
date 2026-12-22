"""Verify measured worst cases and authority, independently of the dispatcher."""

from astrally.direct.event_proof import conjunction
from astrally.production.gate_proof import ROLE_BITS
from astrally.scripts.cel_law import verify_program

from .workflow_policy import roles

# technical + visual + (modeler or animator), plus director/playback at reviews.
REQUIRED = (328, 328, 329, 328, 328, 336, 336, 464, 336, 465)
COUNTS = (50, 50, 8, 8, 3, 37, 3, None, 4, None)


# Include host-computed errors for projection, mask overlap and the renderer pair.
ERROR_COUNTS = (4, 5, 5, 9, 2, 2, 2, 10, 1, 3)


def prove(n, previous, count, frames, checks):
    if any(type(x) is not int or not 0 <= x < 2**63 for x in (n, previous, count, frames)):
        raise ValueError("Invalid face coverage")
    if not 1 <= n <= 10 or frames < 2:
        raise ValueError("Invalid face phase or clock")
    mask = sum(ROLE_BITS[k] for k in roles(n))
    required = REQUIRED[n - 1]
    claims = [
        f"(= (+ {previous} 1) {n})",
        f"(= {len(checks)} {ERROR_COUNTS[n - 1]})",
        f"(= {count} {COUNTS[n - 1] or frames})",
        f"(= (= (logand available {mask}) {mask}) (= (logand available {required}) {required}))",
    ]
    for label, (measured, limit) in checks.items():
        if any(type(x) is not int or not 0 <= x < 2**63 for x in (measured, limit)):
            raise ValueError(f"Invalid face measurement: {label}")
        claims.append(f"(<= {measured} {limit})")
    source = (
        f"(defthm face-phase-{n} ((available i64))\n"
        "  (requires (and (>= available 0) (<= available 511)))\n"
        f"  {conjunction(claims)})\n"
    )
    errors = [key for key, (value, limit) in checks.items() if value > limit]
    try:
        proof = verify_program(source, 1, subject=f"face phase {n}")
    except ValueError as exc:
        if errors:
            raise ValueError(f"Phase {n} exceeds tolerance: {', '.join(errors)}. {exc}") from exc
        raise
    if (
        errors
        or previous + 1 != n
        or count != (COUNTS[n - 1] or frames)
        or len(checks) != ERROR_COUNTS[n - 1]
        or mask != required
    ):
        raise ValueError(f"Invalid face transition or evidence: {errors}")
    return dict(**proof, program=source)

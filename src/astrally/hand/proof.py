"""Generate Lispect obligations for measured evidence, never anatomical approval."""

from hashlib import sha256

from astrally.direct.event_proof import conjunction, prove

from . import ANGLES, DIGITS, SAMPLES, names


def theorem(name, claims, bound):
    return (
        f"(defthm {name} ((budget i64))\n"
        f"  (requires (and (>= budget 0) (<= budget {bound})))\n"
        f"  {conjunction(claims)})\n"
    )


def laws(hand, size):
    # Confirm every alert category is carried into the report. A flagged
    # examination can have consistent evidence and hence a valid proof.
    checks = {
        "bone_length": len(hand["length_alerts"]),
        "joint_connection": len(hand["gap_alerts"]),
    }
    if "self_pairs" in hand:
        checks["self_collision"] = len(hand["self_pairs"])
        if hand["prop_pairs"]:
            checks["prop_collision"] = sum(map(len, hand["prop_pairs"].values()))
    expected = names(hand["side"])
    if set(hand["bones"]) != set(expected):
        raise ValueError("Incomplete hand skeleton")
    claims = [f"(= {len(hand['bones'])} 15)", f"(= {int(hand['production_approved'])} 0)"]
    if hand["bone_containment_review"] != "pending":
        samples = hand["samples"]
        if {(r["bone"], r["t"]) for r in samples} != {(b, t) for b in expected for t in SAMPLES}:
            raise ValueError("Incomplete containment samples")
        counts = [
            sum(r["location"] == tag for r in samples) for tag in ("inside", "outside", "ambiguous")
        ]
        claims += [f"(= {len(samples)} 75)", f"(= (+ {counts[0]} (+ {counts[1]} {counts[2]})) 75)"]
        checks["bone_containment"] = counts[1] + counts[2]
    axis = [b["status"] for b in hand["bones"].values()]
    violations = sum(state in ("flagged", "singular") for state in axis)
    claims.append(f"(= {violations} {len(hand['axis_alerts'])})")
    if violations or "uncalibrated" not in axis:
        checks["joint_axis"] = violations
    elif hand["joint_axis_review"] != "pending":
        raise ValueError("Missing calibration must stay pending")
    for key, count in checks.items():
        if hand[key + "_review"] not in ("passed", "flagged"):
            raise ValueError("Missing measured review status")
        flagged = int(hand[key + "_review"] == "flagged")
        claims.append(f"(= (= {flagged} 1) (> {count} 0))")
    yield theorem("hand-checks", claims, 75)
    if "views" not in hand:
        return
    pixels = (2 * size) ** 2
    for angle in ANGLES:
        view = hand["views"][str(angle)]
        claims = [
            f"(= {view['depth_pixels']} {view['id_pixels']})",
            f"(= {len(view['joints_xy_depth'])} 21)",
        ]
        for digit in DIGITS:
            row = view["visibility"][digit]
            total, shown = row["projected"], row["visible"]
            hidden = "0"
            for value in row["blocked_by"].values():
                hidden = f"(+ {hidden} {value})"
            # For any allowed hidden-pixel count, either accounting method
            # must give the same decision, including complete occlusion.
            claims.extend(
                [
                    f"(<= {total} {pixels})",
                    f"(= {total} (+ {shown} {hidden}))",
                    f"(= (<= {hidden} budget) (>= (+ {shown} budget) {total}))",
                ]
            )
        yield theorem(f"visibility-{angle}", claims, pixels)


def verify(hand, size, folder, executable):
    units = list(laws(hand, size))
    program = "\n".join(units)
    (folder / "evidence.lisp").write_text(program)
    result = prove(program, len(units), executable) if executable else dict(status="not_run")
    return dict(**result, program_sha256=sha256(program.encode()).hexdigest())

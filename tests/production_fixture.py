"""Disposable test signers and synthetic, character-free, 2D protocol fixtures."""

from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from PIL import Image

from astrally.movie.assets import write_json
from astrally.production import board, gates
from astrally.production.gate_evidence import discover


def authorize(root, number, keys):
    draft = gates.check(root, number, prepare=True)
    signatures = {
        role: keys[role].sign(message.encode()).hex() for role, message in draft["messages"].items()
    }
    return gates.check(root, number, signatures=signatures)


def fixture(root, monkeypatch, width=96, height=64, frames=48, method="2d", *, cels=False):
    home = root.with_name(root.name + "-test-home")
    monkeypatch.setenv("HOME", str(home))
    request = f"Create an animated abstract {method} test pattern with a timed color change.\n"
    write_json(
        root / "production.json",
        dict(
            version="astrally.production/1",
            project="stripes",
            request=request,
            method=method,
            **({"workflow": "non-cel"} if method == "2d" and not cels else {}),
            rationale="Draw abstract color bars",
            requirements={"change": "Change the color on cue"},
            references={},
            cast={},
            moving_camera=False,
            width=width,
            height=height,
            frames=frames,
            fps=24,
        ),
    )
    keys = {role: Ed25519PrivateKey.generate() for role in gates.ROLES}
    trust = home / ".config/astrally/productions/stripes.json"
    trust.parent.mkdir(parents=True)
    monkeypatch.setattr(gates, "TRUST_DIRECTORY", trust.parent)
    write_json(
        trust,
        dict(
            intent_sha256=gates.contract(root)[1],
            roles={
                role: dict(
                    name=f"fixture-{role}", public_key=key.public_key().public_bytes_raw().hex()
                )
                for role, key in keys.items()
            },
        ),
    )
    folder = root / "gates"
    folder.mkdir()
    inventory = discover(root)
    write_json(
        folder / "02.json",
        dict(
            files={},
            observations={"reuse": "No figures in this cut"},
            decisions={
                name: dict(decision="reject", reason="Unneeded in the synthetic test pattern")
                for name in inventory
            },
        ),
    )
    panels = []
    for i, key in enumerate(
        ("concept_a", "concept_b", "shot", "environment", "lighting", "palette", "materials")
    ):
        im = Image.new("RGB", (96, 64), (i * 25, 45, 25))
        im.putpixel((0, 0), (20, 90, 120))
        path = root / f"{key}.png"
        im.save(path)
        if key in ("shot", "environment", "lighting"):
            panels.append(
                dict(
                    id=key,
                    role=key,
                    image=dict(file=path.name, sha256=gates.sha256(path)),
                    direction="Hold stripes",
                    preserve=["blue stripe"],
                )
            )
    write_json(
        root / "art.json",
        dict(
            version="astrally.image-board/3",
            cast={},
            author="Astra",
            request=request,
            panels=panels,
        ),
    )
    board.freeze(root / "art.json")
    with ZipFile(root / "pattern.ora", "w") as z:
        z.writestr("mimetype", "image/openraster")
        z.writestr(
            "stack.xml", '<image><stack><layer src="a.png"/><layer src="b.png"/></stack></image>'
        )
        for i, key in enumerate(("a", "b")):
            buffer = BytesIO()
            Image.new("RGB", (96, 64), (120, 18 * i, 75)).save(buffer, format="PNG")
            z.writestr(key + ".png", buffer.getvalue())
    return keys


def populate(root, recipe, preview, cut, *, review=None, masters=None):
    stages = {
        3: ("alternatives", {"concept_a": "concept_a.png", "concept_b": "concept_b.png"}),
        4: (
            "composition lighting color materials",
            {k: k + ".png" for k in ("shot", "lighting", "environment", "palette", "materials")},
        ),
        5: ("registration", {"board": "art.lock.json"}),
        6: ("editability reference_comparison", {"source": "pattern.ora"}),
        7: ("surface_detail", {"source": "pattern.ora"}),
        8: ("deformation", {"source": "pattern.ora"}),
        9: ("weight_transfer contact secondary_motion", {"source": "pattern.ora"}),
        10: ("camera lens lighting parallax", {"source": "pattern.ora", "recipe": recipe.name}),
        11: ("visual playback", {"preview": str(preview.relative_to(root))}),
        12: ("render technical_integrity", {"cut": str(cut.relative_to(root))}),
        13: ("director visual playback", {"cut": str(cut.relative_to(root))}),
    }
    if review:
        stages[13][1]["playback_review"] = review.name
    if masters:
        stages[12][1].update(masters)
    for stage, (notes, files) in stages.items():
        data = dict(files=files, observations={})
        if stage in (4, 5, 11, 13):
            data["art_approved"] = True
        if stage in (11, 13):
            data["verdicts"] = {
                k: "pass"
                for k in (
                    "artistic_quality",
                    "animation_quality",
                    "cinematography",
                    "physical_plausibility",
                    "temporal_consistency",
                    "technical_integrity",
                )
            }
            notes += " requirement.change " + " ".join(data["verdicts"])
        if stage in (11, 12):
            notes += " " + " ".join(f"flag.{i}" for i in range(12))
        data["observations"] = {k: f"Synthetic stripe observation for {k}" for k in notes.split()}
        write_json(root / f"gates/{stage:02}.json", data)


def sign_movie(project, screen, review, monkeypatch):
    root = project.parent
    keys = fixture(root, monkeypatch)
    cut = Path(screen["cut"]["path"])
    populate(root, project, cut, cut, review=review)
    for i in range(1, 14):
        authorize(root, i, keys)
    return keys


def signed_cli(*args, error=None):
    # Invoke the real CLI with the isolated trust directory patched in this process.
    import json
    import sys
    from contextlib import redirect_stderr, redirect_stdout
    from io import StringIO
    from unittest.mock import patch

    from astrally.movie.__main__ import main

    stdout, stderr = StringIO(), StringIO()
    with (
        patch.object(sys, "argv", ["movie", *map(str, args)]),
        redirect_stdout(stdout),
        redirect_stderr(stderr),
    ):
        code = main()
    if error:
        assert code == 1 and error in stderr.getvalue(), (stdout.getvalue(), stderr.getvalue())
        return {}
    assert code == 0, stderr.getvalue()
    return json.loads(stdout.getvalue())

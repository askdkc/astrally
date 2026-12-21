"""Reopen the pinned female-12 actor without shipping inputs or model weights."""

import hashlib
import json
from pathlib import Path

import numpy as np

from astrally.movie.project import sha256

SAMPLE = "female-12"
ARCHIVE = Path(__file__).with_name("data") / f"{SAMPLE}.npz"
DIGEST = "89366a1492a2c0200b04a13b38502ce3793a10c62ce599716638e580927cffd6"
CHECKPOINT = "6ab8553eebf6372f013c70542a55da330e7cfcb6ea8f36cfb3a83023fa01130c"
CREDIT = "Uniform study · LAM-20K · Humanoit · Mint Bob · Dan Ulrich anatomy"


def restore(out, gate, audio=None):
    """Materialize a new copy. Keep the original Humanoit fit and recheck its evidence."""
    from .gate import prove
    from .train import dump, write_ply, write_viewer

    if not gate["connected"] or gate["preflight"]["result"]["ok"] is not True:
        raise ValueError("MCP and Lispect preflight required")
    if out.exists() or out.is_symlink():
        raise FileExistsError("Choose a fresh sample directory")
    if ARCHIVE.is_symlink() or sha256(ARCHIVE) != DIGEST:
        raise ValueError("Changed female-12 archive")
    with np.load(ARCHIVE, allow_pickle=False) as stored:
        model = stored["model"]
        metadata = json.loads(stored["metadata"].tobytes())
    rig = metadata["rig"]
    cameras = metadata["cameras"]
    if model.shape != (157674, 25) or not np.isfinite(model).all():
        raise ValueError("Invalid sample geometry")
    for key, block in metadata["components"].items():
        lo, hi = rig["parts"][key]
        if hashlib.sha256(model[lo:hi].tobytes()).hexdigest() != block["block_sha256"]:
            raise ValueError(f"Invalid template contribution: {key}")
    gate.update({k: metadata[k] for k in ("humanoit", "components", "comparisons")})
    gate["postflight"] = prove(
        gate["connected"],
        gate["inventory"],
        gate["components"],
        fitting=gate["humanoit"],
        comparisons=gate["comparisons"],
    )
    if audio is not None:
        from .performance import speech_track

        rig["speech"] = speech_track(audio)
    out.mkdir(parents=True, exist_ok=False)
    np.save(out / "gaussians.npy", model)
    if sha256(out / "gaussians.npy") != CHECKPOINT:
        raise ValueError("Restored actor differs from female-12")
    dump(out / "mcp-lispect.json", gate)
    dump(out / "rig.json", rig)
    dump(out / "cameras.json", cameras)
    dump(out / "parts.json", rig["parts"])
    write_ply(out / "neutral.ply", model)
    write_viewer(out, model, cameras, CREDIT, "front", rig=rig)
    report = dict(
        version="astrally.face-actor/1",
        sample=SAMPLE,
        profile="female-bob",
        refinement=True,
        diagnostic_only=True,
        credit=CREDIT,
        gaussians=len(model),
        checkpoint_sha256=CHECKPOINT,
        archive_sha256=DIGEST,
        rig_channels=list(rig["targets"]),
        generated_views=len(cameras),
        audio_sha256=sha256(audio) if audio else None,
        mcp_lispect=sha256(out / "mcp-lispect.json"),
        rig_sha256=sha256(out / "rig.json"),
        viewer_sha256=sha256(out / "viewer.html"),
    )
    dump(out / "report.json", report)
    return report

"""Fail closed for cel-only Japanimation finishes; render the checked source ourselves."""

import subprocess
from fractions import Fraction
from pathlib import Path

from astrally.blender_bridge.runner import require_blender_access, resolve_blender
from astrally.movie.project import read_json, sha256

from .storage import write

WORKFLOW = "japanimation-cel"
RECEIPT = "astrally.cel-guard/1"


def _pattern(clip):
    return f"guarded/{clip.id}/{{frame:06d}}.png"


def _uses_guarded_inputs(edit):
    return any(
        clip.cel_scene
        or any(
            (node.source or "").startswith("guarded/")
            for node in [*clip.nodes, *(clip.proxy_nodes or ())]
        )
        for clip in edit.clips
    )


def check_policy(edit, *, reuse=None, proxy=False, checkpoint=None):
    if edit.workflow != WORKFLOW:
        if _uses_guarded_inputs(edit):
            raise ValueError("Guarded cel inputs require workflow japanimation-cel")
        return False
    if reuse or proxy or checkpoint or edit.grade:
        raise ValueError(
            "Guarded Japanimation cels require a fresh full-resolution, unmodified render"
        )
    ids = [c.id for c in edit.clips]
    if len(set(ids)) != len(ids):
        raise ValueError("Guarded Japanimation clips must have unique IDs")
    for clip in edit.clips:
        if (
            not clip.cel_scene
            or clip.first < 1
            or Fraction(clip.speed) != 1
            or clip.ramp
            or clip.track
            or clip.transition != "cut"
            or clip.fade_in
            or clip.fade_out
            or clip.proxy_nodes
            or len(clip.nodes) != 1
            or clip.nodes[0].op != "source"
            or clip.nodes[0].source != _pattern(clip)
            or any(
                getattr(clip.nodes[0], name)
                for name in (
                    "proxy",
                    "mask",
                    "protect",
                    "field",
                    "base",
                    "layer",
                    "src_space",
                    "dst_space",
                )
            )
        ):
            raise ValueError(
                f"Guarded Japanimation clip {clip.id}: use one saved .blend, "
                "one fresh cel source and no warp or retime"
            )
    return True


def _run_worker(source, output, first, end, size, fps, backend):
    require_blender_access()
    script = Path(__file__).resolve().parents[1] / "scripts" / "cel_guard.py"
    worker_sha256 = sha256(script)
    request = output.parent / f"{output.name}-request.json"
    write(
        request,
        dict(
            source=str(source),
            output=str(output),
            first=first,
            end=end,
            size=size,
            fps=fps,
            mode="render",
            backend=backend,
        ),
    )
    log = output.parent / f"{output.name}-blender.log"
    with log.open("w+", encoding="utf-8", errors="replace") as stream:
        result = subprocess.run(
            [
                resolve_blender(),
                "--background",
                "-t",
                "4",
                "--factory-startup",
                "--disable-autoexec",
                str(source),
                "--python-exit-code",
                "2",
                "--python",
                str(script),
                "--",
                str(request),
            ],
            stdout=stream,
            stderr=subprocess.STDOUT,
            timeout=3600,
            check=False,
        )
        if result.returncode:
            stream.seek(0, 2)
            stream.seek(max(0, stream.tell() - 2800))
            tail = stream.read().strip().splitlines()
            reason = next(
                (
                    line.strip()
                    for line in reversed(tail)
                    if line.startswith(
                        (
                            "ValueError:",
                            "RuntimeError:",
                            "TypeError:",
                            "AttributeError:",
                            "OSError:",
                        )
                    )
                ),
                "",
            )
            raise ValueError(
                f"Japanimation cel guard rejected {source.name}: "
                f"{reason or 'Blender worker failed'}"
            )
    request.unlink()
    if sha256(script) != worker_sha256:
        raise ValueError("Guarded renderer worker changed during the run")
    return worker_sha256


def _validate_worker_result(
    directory, source_sha256, first, end, size, fps, backend, worker_sha256
):
    receipt_path = directory / "cel-guard.json"
    if not receipt_path.is_file() or receipt_path.is_symlink():
        raise ValueError("Missing guarded cel renderer receipt")
    receipt = read_json(receipt_path)
    expected = dict(
        version=RECEIPT,
        source_sha256=source_sha256,
        first=first,
        end=end,
        size=size,
        fps=str(Fraction(fps)),
        backend=backend,
        worker_sha256=worker_sha256,
    )
    if any(receipt.get(key) != value for key, value in expected.items()):
        raise ValueError("Guarded cel renderer receipt does not match current source or clock")
    audited = receipt.get("audited_keyframes")
    if (
        not isinstance(audited, list)
        or any(type(f) is not int for f in audited)
        or audited != list(range(first, end + 1))
    ):
        raise ValueError("Incomplete guarded cel geometry audit")
    rows = receipt.get("frames")
    if not isinstance(rows, list) or len(rows) != end - first + 1:
        raise ValueError("Missing guarded cel frames")
    for f, row in zip(range(first, end + 1), rows, strict=True):
        name = f"{f:06d}.png"
        path = directory / name
        if (
            not isinstance(row, dict)
            or type(row.get("frame")) is not int
            or row["frame"] != f
            or row.get("path") != name
            or path.is_symlink()
            or not path.is_file()
            or sha256(path) != row.get("sha256")
        ):
            raise ValueError(f"Wrong guarded cel render at frame {f}")
    return receipt


def enforce(assets, edit, *, backend, reuse=None, proxy=False, checkpoint=None):
    if not check_policy(edit, reuse=reuse, proxy=proxy, checkpoint=checkpoint):
        return {}
    summary = {}
    for clip in edit.clips:
        source = assets.path(clip.cel_scene)
        if source.suffix.lower() != ".blend":
            raise ValueError("Guarded Japanimation cels require a saved Blender scene")
        directory = assets.work.resolve() / "guarded" / clip.id
        directory.mkdir(parents=True, exist_ok=False)
        last = clip.first + clip.end - clip.start - 1
        fps = str(Fraction(edit.fps))
        worker_sha256 = _run_worker(source, directory, clip.first, last, edit.size, fps, backend)
        if sha256(source) != assets.digest(source):
            raise ValueError("Saved cel source changed during guard check")
        receipt = _validate_worker_result(
            directory,
            assets.digest(source),
            clip.first,
            last,
            edit.size,
            fps,
            backend,
            worker_sha256,
        )
        for row in receipt["frames"]:
            name = f"guarded/{clip.id}/{row['path']}"
            assets.guarded[name] = directory / row["path"]
            assets.guarded_pins[str(assets.guarded[name])] = row["sha256"]
        summary[clip.id] = dict(
            source_sha256=receipt["source_sha256"],
            worker_sha256=worker_sha256,
            first=clip.first,
            end=last,
            receipt=f"guarded/{clip.id}/cel-guard.json",
        )
    return summary


def _is_digest(value):
    return isinstance(value, str) and len(value) == 64 and set(value) <= set("0123456789abcdef")


def check_delivery(take, source, report):
    """Require the same retained guard evidence for guarded render and delivery."""
    guarded = source.get("workflow") == WORKFLOW
    ledger = report.get("cel_guard")
    if not guarded:
        if ledger or any(clip.get("cel_scene") for clip in source.get("clips", ())):
            raise ValueError("Missing Japanimation workflow seal")
        return
    clips = source.get("clips", ())
    ids = {clip["id"] for clip in clips}
    if (
        not ids
        or not isinstance(ledger, dict)
        or set(ledger) != ids
        or report.get("cel_guard_backend") not in ("cpu", "metal")
    ):
        raise ValueError("Missing Japanimation cel guard results")
    for clip in clips:
        ident = clip["id"]
        record = ledger[ident]
        name = f"guarded/{ident}/cel-guard.json"
        first = clip.get("first", 0)
        last = first + clip["end"] - clip["start"] - 1
        if (
            record.get("receipt") != name
            or name not in report["outputs"]
            or record.get("first") != first
            or record.get("end") != last
            or record.get("source_sha256") not in report["inputs"].values()
            or not _is_digest(record.get("worker_sha256"))
        ):
            raise ValueError(f"Invalid Japanimation guard receipt for {ident}")
        directory = (take / name).parent
        result = _validate_worker_result(
            directory,
            record["source_sha256"],
            first,
            last,
            report["size"],
            report["fps"],
            report["cel_guard_backend"],
            record["worker_sha256"],
        )
        if any(
            report["outputs"].get(f"guarded/{ident}/{row['path']}", {}).get("sha256")
            != row["sha256"]
            for row in result["frames"]
        ):
            raise ValueError(f"Missing retained guarded cel render for {ident}")

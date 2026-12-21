import json

import pytest

from astrally.finish.cel_guard import WORKER
from astrally.finish.storage import Assets
from astrally.finish.timeline import Edit
from astrally.movie.project import sha256
from astrally.scripts.cel_guard import VERSION
from astrally.scripts.cel_law import measurements, prove_cels


def motion(frames):
    facts = dict(measurements(), frames=frames)
    return dict(facts=facts, lispect=prove_cels(facts, frames), rasters=["a" * 64])


def recipe(**changes):
    source = {
        "workflow": "japanimation-cel",
        "fps": "24",
        "size": [640, 360],
        "clips": [
            {
                "id": "child",
                "start": 0,
                "end": 2,
                "first": 1,
                "cel_scene": "cut.blend",
                "nodes": [
                    {"id": "beauty", "op": "source", "source": "guarded/child/{frame:06d}.png"}
                ],
            }
        ],
    }
    source.update(changes)
    return source


def test_recipe_selects_guarded_fresh_blender_source(tmp_path, monkeypatch):
    from astrally.finish.cel_guard import enforce

    spec = tmp_path / "edit.json"
    spec.write_text(json.dumps(recipe()))
    (tmp_path / "cut.blend").write_bytes(b"non-executable test fixture")
    (tmp_path / "guarded/child").mkdir(parents=True)
    (tmp_path / "guarded/child/000001.png").write_bytes(b"unaudited replacement")
    work = tmp_path / "private"
    work.mkdir()
    assets = Assets(spec, work)
    edit = Edit.model_validate(assets.sources)

    def fake_worker(source, output, first, end, size, fps, backend):
        assert (first, end, size, fps, backend) == (1, 2, [640, 360], "24", "cpu")
        frames = []
        for f in range(first, end + 1):
            image = output / f"{f:06}.png"
            image.write_bytes(b"worker-produced" + bytes([f]))
            frames.append(dict(frame=f, path=image.name, sha256=sha256(image)))
        result = dict(
            version=VERSION,
            motion=motion(2),
            source_sha256=sha256(source),
            first=first,
            end=end,
            size=size,
            fps=fps,
            backend=backend,
            frames=frames,
            audited_keyframes=[1, 2],
            worker_sha256=sha256(WORKER),
        )
        (output / "cel-guard.json").write_text(json.dumps(result))
        return sha256(WORKER)

    monkeypatch.setattr("astrally.finish.cel_guard._run_worker", fake_worker)
    summary = enforce(assets, edit, backend="cpu")
    actual = assets.path("guarded/child/{frame:06d}.png", 1)
    assert actual.is_relative_to(work) and actual.read_bytes() == b"worker-produced\x01"
    assert summary["child"]["source_sha256"] == sha256(tmp_path / "cut.blend")


@pytest.mark.parametrize(
    "change", ["workflow", "scene", "import", "retime", "effect", "proxy", "reuse"]
)
def test_guarded_modes_fail_closed_prior_to_render(change, tmp_path, monkeypatch):
    from astrally.finish.cel_guard import enforce

    data = recipe()
    clip = data["clips"][0]
    if change == "workflow":
        del data["workflow"]
    elif change == "scene":
        del clip["cel_scene"]
    elif change == "import":
        clip["nodes"][0]["source"] = "pre-rendered/{frame:06d}.png"
    elif change == "retime":
        clip["speed"] = "2"
    elif change == "effect":
        clip["nodes"].append({"op": "motion", "id": "warp"})
    spec = tmp_path / "edit.json"
    spec.write_text(json.dumps(data))
    monkeypatch.setattr(
        "astrally.finish.cel_guard._run_worker", lambda *_: pytest.fail("Worker called")
    )
    args = dict(backend="cpu", proxy=change == "proxy", reuse=change == "reuse")
    with pytest.raises(ValueError, match="guarded|Japanimation|cel"):
        enforce(Assets(spec, tmp_path), Edit.model_validate(data), **args)


def test_delivery_requires_renderer_evidence(tmp_path):
    from astrally.finish.cel_guard import check_delivery

    with pytest.raises(ValueError, match="Missing Japanimation cel guard"):
        check_delivery(tmp_path, recipe(), {})


def test_renderer_receipt_cannot_cover_replaced_or_omitted_frame(tmp_path):
    from astrally.finish.cel_guard import _validate_worker_result

    good = tmp_path / "000001.png"
    good.write_bytes(b"allowed")
    key = "a" * 64
    record = dict(
        version=VERSION,
        source_sha256=key,
        motion=motion(1),
        first=1,
        end=1,
        size=[640, 360],
        fps="24",
        backend="cpu",
        audited_keyframes=[1],
        worker_sha256=sha256(WORKER),
        frames=[dict(frame=1, path=good.name, sha256=sha256(good))],
    )
    receipt = tmp_path / "cel-guard.json"
    receipt.write_text(json.dumps(record))
    args = tmp_path, key, 1, 1, [640, 360], "24", "cpu", sha256(WORKER)
    assert _validate_worker_result(*args) == record
    missing = dict(record)
    del missing["motion"]
    receipt.write_text(json.dumps(missing))
    with pytest.raises(ValueError, match="Missing Lispect"):
        _validate_worker_result(*args)
    receipt.write_text(json.dumps(dict(record, motion=dict(record["motion"], lispect={}))))
    with pytest.raises(ValueError, match="Stale Lispect"):
        _validate_worker_result(*args)
    receipt.write_text(json.dumps(dict(record, version="astrally.cel-guard/1")))
    with pytest.raises(ValueError, match="masked duplicate"):
        _validate_worker_result(*args)
    receipt.write_text(json.dumps(record))
    good.write_bytes(b"old or substituted raster")
    with pytest.raises(ValueError, match="Wrong guarded cel render"):
        _validate_worker_result(*args)
    record["frames"] = []
    receipt.write_text(json.dumps(record))
    with pytest.raises(ValueError, match="Missing guarded cel frames"):
        _validate_worker_result(*args)

    record["audited_keyframes"] = [True]
    receipt.write_text(json.dumps(record))
    with pytest.raises(ValueError, match="Incomplete guarded cel geometry audit"):
        _validate_worker_result(*args)


def test_project_finish_only_reads_worker_outputs(tmp_path, monkeypatch):
    from astrally.finish import render
    from astrally.mcp import finish_render

    (tmp_path / "edit.json").write_text(json.dumps(recipe()))
    (tmp_path / "cut.blend").touch()
    external = tmp_path / "guarded/child/000001.png"
    external.parent.mkdir(parents=True)
    external.write_bytes(b"unverified")

    def inspect(source, target, *, assets_type, **kwargs):
        assets = assets_type(source, target, None)
        assert assets.path("cut.blend") == tmp_path / "cut.blend"
        name = "guarded/child/000001.png"
        with pytest.raises(ValueError, match="Unverified"):
            assets.path(name)
        fresh = target / name
        fresh.parent.mkdir(parents=True)
        fresh.write_bytes(b"verified")
        assets.guarded[name] = fresh
        assert assets.path(name) == fresh
        return dict(
            frames=2, fps="24", size=[640, 360], device="cpu", unexpected=[], review="pending"
        )

    monkeypatch.setattr(render, "run", inspect)
    finish_render(tmp_path, "edit.json", "new", False, None, "cpu")

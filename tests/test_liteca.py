import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from astrally import liteca

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def models(tmp_path, monkeypatch):
    monkeypatch.setenv("ASTRALLY_LITECA_HOME", str(tmp_path))
    monkeypatch.delenv("ASTRALLY_LITECA_MODELS", raising=False)
    python = tmp_path / ".venv/bin/python"
    python.parent.mkdir(parents=True)
    python.touch()
    for model in liteca.MODELS:
        index = liteca._index(model)
        index.parent.mkdir(parents=True)
        index.write_text("{}")
        for part in ("transformer", "vae", "text_encoder", "text_encoder_2"):
            folder = index.parent / part
            folder.mkdir()
            (folder / "model.safetensors").write_bytes(b"weights")
    return tmp_path / "models"


@pytest.mark.usefixtures("standalone_install")
def test_cli_worker(models, tmp_path, monkeypatch, capsys):
    from astrally.cli import main

    prompt = "rain & cloud"
    out = tmp_path / "preview.mp4"

    def worker(argv, **kwargs):
        assert argv[0] == tmp_path / ".venv/bin/python"
        assert "-I" in argv and prompt not in argv
        assert kwargs["env"]["HF_HUB_OFFLINE"] == "1"
        assert kwargs["env"]["PYTORCH_ENABLE_MPS_FALLBACK"] == "0"
        job = json.loads(kwargs["input"])
        assert job["prompt"] == prompt and job["cache"] and job["rank"] == 2
        assert job["weights"] == str(models / "wan")
        assert (job["frames"], job["fps"]) == (9, 16)
        assert not out.exists()
        Path(job["out"]).write_bytes(b"verified")
        return subprocess.CompletedProcess(argv, 0, '{"skipped_steps":6}', "")

    monkeypatch.setattr(liteca.subprocess, "run", worker)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "astrally",
            "--json",
            "liteca",
            "generate",
            "--model",
            "wan",
            "--prompt",
            prompt,
            "--rank",
            "2",
            "--steps",
            "15",
            "--frames",
            "9",
            "-o",
            str(out),
        ],
    )
    assert main() == 0
    report = json.loads(capsys.readouterr().out)
    assert report["skipped_steps"] == 6 and report["visual_review"] == "pending"
    assert out.read_bytes() == b"verified"
    assert main() == 2
    assert "new .mp4" in json.loads(capsys.readouterr().err)["error"]


def test_runtime_and_partial_download(models, monkeypatch):
    (models / "wan/transformer/model.safetensors.index.json").write_text(
        json.dumps({"weight_map": {"x": "part1.safetensors"}})
    )
    monkeypatch.setattr(liteca, "_run", lambda job: {"devices": ["cpu"]})
    info = liteca.status()
    assert info["missing_weights"]["wan"] == ["transformer/part1.safetensors"]
    assert info["missing_weights"]["flux"] == []
    with pytest.raises(ValueError, match="part1"):
        liteca.generate(models / "test.mp4", model="wan", prompt="waves")


def test_missing_runtime(tmp_path, monkeypatch):
    monkeypatch.setenv("ASTRALLY_LITECA_HOME", str(tmp_path))
    with pytest.raises(ValueError, match="LiteCa.md"):
        liteca.status()


def test_truncated_shards_and_invalid_index(models):
    folder = models / "wan/transformer"
    (folder / "model.safetensors").rename(folder / "model-00001-of-00002.safetensors")
    assert liteca._missing("wan") == ["transformer/*.safetensors"]
    index = folder / "model.safetensors.index.json"
    index.write_text("{}")
    assert liteca._missing("wan") == [f"transformer/{index.name}"]
    index.write_text(json.dumps({"weight_map": {"x": "empty.safetensors"}}))
    (folder / "empty.safetensors").touch()
    assert liteca._missing("wan") == ["transformer/empty.safetensors"]


@pytest.mark.parametrize(
    "options",
    [
        {"model": "../other"},
        {"frames": 10},
        {"width": 65},
        {"height": 0},
        {"steps": 0},
        {"seed": -1},
        {"device": "bad"},
        {"prompt": "  "},
        {"model": "minimax_h3", "frames": 125},
        {"model": "flux", "frames": 5},
        {"rank": 1, "cache": False},
        {"rank": 4},
        {"model": "qwen_image"},
        {"model": "hunyuan_video", "negative_prompt": "blur"},
        {"negative_prompt": "x" * 2001},
    ],
)
def test_invalid_before_loading(tmp_path, options):
    with pytest.raises(ValueError) as exc:
        liteca.generate(tmp_path / "x.mp4", **({"model": "wan", "prompt": "waves"} | options))
    assert "Missing" not in str(exc.value)


def test_preserve_outputs_on_failure_and_race(models, tmp_path, monkeypatch):
    out = tmp_path / "image.png"
    before = set(tmp_path.iterdir())

    def fail(job):
        Path(job["out"]).write_bytes(b"partial")
        raise ValueError("failed")

    monkeypatch.setattr(liteca, "_run", fail)
    with pytest.raises(ValueError, match="failed"):
        liteca.generate(out, model="flux", prompt="waves")
    assert set(tmp_path.iterdir()) == before

    def race(job):
        assert not job["cache"]
        out.write_bytes(b"user")
        Path(job["out"]).write_bytes(b"preview")
        return {}

    monkeypatch.setattr(liteca, "_run", race)
    with pytest.raises(FileExistsError):
        liteca.generate(out, model="flux", prompt="waves", cache=False)
    assert out.read_bytes() == b"user"


@pytest.mark.usefixtures("standalone_install")
def test_mcp(tmp_path, monkeypatch):
    pytest.importorskip("mcp")
    from mcp.server.fastmcp.exceptions import ToolError

    from astrally.mcp import create_server, guide_lookup

    def generate(out, **kwargs):
        assert out == tmp_path / "new.mp4"
        assert kwargs["model"] == "wan" and not kwargs["cache"]
        return {"device": "mps"}

    monkeypatch.setattr(liteca, "generate", generate)
    monkeypatch.setattr(liteca, "status", lambda: {"devices": ["mps"]})
    server = create_server(tmp_path)
    assert "liteca generate" in guide_lookup(ROOT, "liteca", "")

    async def exercise():
        info = await server.call_tool("astrally_liteca_status", {})
        assert json.loads(info[0].text)["devices"] == ["mps"]
        args = dict(model="wan", out="new.mp4", prompt="waves", cache=False)
        result = await server.call_tool("astrally_liteca", args)
        assert json.loads(result[0].text) == {"out": "new.mp4", "device": "mps"}
        with pytest.raises(ToolError, match="relative"):
            await server.call_tool("astrally_liteca", {**args, "out": "../escape.mp4"})

    asyncio.run(exercise())


@pytest.mark.skipif(not os.environ.get("RUN_LITECA"), reason="isolated PyTorch runtime required")
def test_real_pipelines(tmp_path, monkeypatch):
    device = os.environ["RUN_LITECA"]
    monkeypatch.setenv("ASTRALLY_LITECA_MODELS", str(tmp_path))
    subprocess.run(
        [
            liteca._home() / ".venv/bin/python",
            "-I",
            ROOT / "tests/fixtures/liteca/tiny.py",
            tmp_path,
        ],
        check=True,
    )
    options = dict(prompt="rain cloud", width=64, height=48, steps=15, device=device)
    baseline = liteca.generate(
        tmp_path / "full.mp4",
        model="wan",
        frames=5,
        cache=False,
        negative_prompt="cloud",
        **options,
    )
    assert baseline["full_steps"] == 15 and baseline["peak_feature_bytes"] == 0
    for rank in (0, 1):
        report = liteca.generate(
            tmp_path / f"wan{rank}.mp4",
            model="wan",
            frames=5,
            rank=rank,
            negative_prompt="cloud",
            **options,
        )
        assert report["device"] == device and report["rank"] == rank
        assert report["load_seconds"] > 0 and report["inference_seconds"] > 0
        assert (report["full_steps"], report["skipped_steps"]) == (9, 6)
        assert report["peak_feature_bytes"] == 12288 * (1 + rank)
    image = tmp_path / "flux.png"
    flux = liteca.generate(image, model="flux", **options)
    assert flux["skipped_steps"] == 10
    with Image.open(image) as result:
        assert result.size == (64, 48)
        result.load()

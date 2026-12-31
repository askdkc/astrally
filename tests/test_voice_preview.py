import subprocess
import sys


def test_finish_exposes_voice_preview():
    proc = subprocess.run(
        [sys.executable, "-m", "astrally.cli", "finish", "voice-preview", "--help"],
        capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert "--yomi-words" in proc.stdout


import json
from pathlib import Path
import wave

from PIL import Image
import pytest


def request(tmp_path, span=14, rate=24000, silent=False):
    engine = tmp_path / "local-chibi"
    engine.write_text(f"""#!{sys.executable}
import argparse, wave, struct
p=argparse.ArgumentParser()
p.add_argument("operation")
for f in "model yomi yomi-words voice text-file device speed seed output".split():
    p.add_argument("--"+f, required=True)
a=p.parse_args()
assert a.operation == "speak" and a.voice == "mio" and a.device == "cpu"
assert open(a.text_file, encoding="utf-8").read() == "翼をつけよう。"
with wave.open(a.output,"wb") as w:
    w.setparams((1,2,{rate},12000,"NONE",""))
    w.writeframes(struct.pack("<h", {0 if silent else 3000})*12000)
""")
    engine.chmod(0o700)
    model, yomi = tmp_path / "tts", tmp_path / "yomi"
    for d in (model, yomi):
        d.mkdir()
        (d / "config.json").write_text("{}")
        (d / "model.safetensors").write_bytes(b"fake fixture")
    text = tmp_path / "scene.json"
    text.write_text(json.dumps({"fps":"24","frames":18,"lines":[
        {"id":"first","text":"翼をつけよう。","voice":"mio","start":2,"end":span}]}))
    dictionary = yomi / "words.tsv"
    dictionary.write_text("fiction\tフィクション")
    out = tmp_path / "take"
    return [sys.executable,"-m","astrally.cli","finish","voice-preview",str(text),str(out),
            "--engine",str(engine),"--model",str(model),"--yomi",str(yomi),
            "--yomi-words",str(dictionary)], out


@pytest.mark.usefixtures("standalone_install")
def test_voice_preview_conforms_on_finishing_clock(tmp_path):
    cmd,out=request(tmp_path)
    p=subprocess.run(cmd,capture_output=True,text=True)
    assert p.returncode==0,p.stderr
    r=json.loads(p.stdout)
    assert r["lines"][0]["audio_samples"]==24000
    assert r["audio"]["events"]==[{"stem":"dialogue-preview","start":4000,"end":28000}]
    with wave.open(str(out/"mix.wav"),"rb") as s:
        assert s.getparams()[:4]==(2,3,48000,36000)
        assert not any(s.readframes(3800))
        s.setpos(4400)
        assert any(s.readframes(100))
    image = out / "plate.png"
    Image.new("RGB",(64,64),"gray").save(image)
    frag=json.loads((out/"preview-audio.json").read_text())
    assert frag["audio"][0]["preview_only"]
    fixture=out/"edit.json"
    fixture.write_text(json.dumps({"fps":"24","size":[64,64],"proxy_size":[64,64],
        "clips":[{"id":"scene","start":0,"end":18,"nodes":[{"id":"plate","op":"source","source":"plate.png"}]}],
        **frag}))
    master=subprocess.run([*cmd[:4],"render",str(fixture),str(tmp_path/"full")],
                          capture_output=True,text=True)
    assert master.returncode==2 and "only be used with finish render --proxy" in master.stderr


@pytest.mark.usefixtures("standalone_install")
def test_overrun_keeps_listenable_line_but_no_edit_fragment(tmp_path):
    cmd,out=request(tmp_path,span=6)
    p=subprocess.run(cmd,capture_output=True,text=True)
    assert p.returncode==3,p.stderr
    report=json.loads(p.stdout)
    assert report["lines"][0]["overrun_samples"]==16000
    assert (out/"first-scratch.wav").is_file()
    assert not (out/"preview-audio.json").exists()
    assert not (out/"mix.wav").exists()


@pytest.mark.parametrize(("kwargs","error"),[
    ({"rate":16000},"24 kHz mono"),
    ({"silent":True},"silent"),
])
@pytest.mark.usefixtures("standalone_install")
def test_invalid_audio_does_not_publish_a_take(tmp_path,kwargs,error):
    cmd,out=request(tmp_path,**kwargs)
    p=subprocess.run(cmd,capture_output=True,text=True)
    assert p.returncode==2 and error in p.stderr
    assert not out.exists()

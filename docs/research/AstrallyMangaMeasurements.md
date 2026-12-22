# Astrally 性能調査の再現手順と測定記録

[調査レポートに戻る](AstrallyMangaPerformance.md)

2026-12-21 JST。対象は `1689b4068be68e62229df4019d852eeedbd55a31` の処理系。Apple M6、32 GiB、Python 3.12.14、Pillow 13.0.0、NumPy 2.5.5、OpenCV 5.1.0。既存のローカル SR-LUT Model S とネイティブ彩色ライブラリを使用した。投稿で紹介されたモデルは使っていない。

各 Python ブロックは独立している。リポジトリ直下で、編集可能インストール済みの `.venv/bin/python` とセットアップ済みの [SR-LUT](../Upscale.md) を使用する。1 と 2 は Metal が必要。生成物は一時ディレクトリ内に限る。1 の文字列置換はこのリビジョンのソースで差分を試すためのもので、後続版の導入手順には使わない。試行順を交互に変え、各条件の初回を除く11回の中央値を比較した。各試行の後に行う比較用の再読込とハッシュ計算は計時外。関数内の検証は計時に含む。CPU と Metal の順は固定。異なる計測間の差に速度上の意味は持たせない。

## 1. 一時コピーでの変更前後の比較

短縮率は丸める前の時間から計算し、個別の時間と中央値は小数第3位まで表示した。再彩色では、表示値から再計算すると20.85%、元の計測精度では20.86%になる。

単位は ms。各行の条件名に続く値は現行中央値、試作中央値、短縮率（%）、出力の SHA-256。次の2配列は現行、試作の順。初回彩色と再彩色はそれぞれ4枚の合計。初回彩色はモデルロードを含むプロセス起動の意味ではなく、前のテイクを再利用しない処理を指す。再彩色は毎回同じ初回テイクから派生する。彩色は `colors.json` のバイト列に4枚の復号 RGBA を順に連結し、拡大は復号 RGB を検証した。キャッシュも含めたテイク全体のバイト一致を要求する試験ではない。

```text
native paint True
first 55.204 68.13 -23.41 2460836272a998ec8111ecb9a9ddf2465392368ab8388fc3c4e9db4bbb64bf10
[[53.279, 55.118, 56.363, 54.579, 55.204, 55.908, 54.752, 52.496, 55.457, 59.072, 61.149], [70.15, 71.422, 66.677, 67.402, 66.659, 68.13, 70.67, 66.662, 67.16, 73.39, 70.498]]
repaint 29.447 23.306 20.86 774400b8642c8e4b08e42878a326cc4a2e5e0e327e429c1c8b4b41f967459165
[[29.68, 29.991, 30.46, 29.447, 28.055, 27.17, 27.949, 28.718, 30.919, 30.387, 29.095], [22.678, 23.306, 23.786, 24.589, 22.991, 22.128, 22.208, 23.584, 25.038, 25.549, 21.817]]
NPZ bytes 17696
cpu 73.958 57.859 21.77 0b90fbb05a4877e1423f26bb49880d56885421fd801bc841f2577dd1b3a8fd12
[[72.753, 74.068, 73.958, 72.784, 68.548, 70.17, 71.928, 81.769, 77.242, 76.925, 78.103], [57.859, 57.621, 61.409, 55.534, 54.904, 57.681, 54.72, 61.265, 58.647, 58.663, 57.896]]
metal 72.192 57.278 20.66 0b90fbb05a4877e1423f26bb49880d56885421fd801bc841f2577dd1b3a8fd12
[[76.136, 77.403, 77.887, 75.864, 73.532, 72.187, 72.192, 70.475, 70.246, 69.645, 71.114], [59.774, 58.452, 57.47, 57.393, 57.278, 54.677, 54.531, 53.124, 61.428, 54.445, 54.032]]
```

```python
import inspect, json, tempfile, importlib.util
from pathlib import Path
from time import perf_counter
from statistics import median
from hashlib import sha256
from PIL import Image
import numpy as np
from astrally.finish import paint
from astrally.production import upscale

def trial_module(mod, path, src):
    path.write_text(src)
    spec = importlib.util.spec_from_file_location(mod.__package__+'._trial',path)
    temp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(temp)
    return temp

def compare(name, baseline, variant):
    times = [[],[]]
    for i in range(12):
        for mode in [0,1][::(-1)**i]:
            start = perf_counter()
            check = (baseline,variant)[mode](i)
            elapsed = (perf_counter()-start)*1000
            if i: times[mode].append(elapsed)
            value = check()
            if not i and not mode: ref = value
            assert value == ref
    a,b = map(median,times)
    print(name,round(a,3),round(b,3),round((1-b/a)*100,2),ref, flush=True)
    print([[round(x,3) for x in t] for t in times],flush=True)

with tempfile.TemporaryDirectory() as tmp:
    p=Path(tmp)
    src = inspect.getsource(paint)
    a=src.index("    _, nearest =",src.index("def colorize"))
    b=src.index("    native =",a)
    snippet=src[a:b]
    src=src[:a] + "    owners = prepared\n" + src[b:]
    src=src.replace("def colorize(labels,", "def owner_map(labels):\n"+snippet+"    return owners\n\ndef colorize(prepared, labels,")
    src=src.replace("            result = colorize(previous,", """            def make_map(dest):
                np.savez_compressed(dest, owners=owner_map(previous))
            key = ['owners/1', prev_hash, cv2.__version__]
            with np.load(assets.build(f'owners/frame-{f:06}.npz',key,make_map),allow_pickle=False) as cache:
                prepared = cache['owners']
            result = colorize(prepared, previous,""")
    candidate=trial_module(paint,p/'paint_trial.py',src)
    recipe=p/'paint.json'
    for f in range(4):
        ink=np.zeros((540,960),np.uint8)
        ink[50:491,[50,909]]=255
        ink[[50,490],50:910]=255
        ink[51:490,480+f*4]=180
        ink[80,480+f*4]=0
        Image.fromarray(ink).save(p/f'ink-{f}.png')
    config=dict(line='ink-{frame}.png',end=4,gap=1,
        palette=dict(a='#aa0000',b='#223344',ink='#112244'),
        regions=dict(hair=dict(id=300,fill='a',ink='ink',seeds={'0':[60,70]}),
                     coat=dict(id=1,fill='b',ink='ink',seeds={'0':[600,100]})),
        script=[dict(start=0,name='day',intent='daylight')])
    recipe.write_text(json.dumps(config))
    def run(mod,tag,base=None):
        def measure(i):
            out=p/f'{tag}-{i}'
            r=mod.run(recipe,out,base)
            assert r['reused']==(0 if base is None else 4 if mod is paint else 8)
            def read():
                digest=sha256((out/'colors.json').read_bytes())
                for file in sorted(out.glob('frame*.png')):
                    with Image.open(file) as img:
                        assert img.size==(960,540) and img.mode=='RGBA'
                        digest.update(img.tobytes())
                return digest.hexdigest()
            return read
        return measure
    print('native paint',paint.cel_paint.library() is not None,flush=True)
    compare('first',run(paint,'a'),run(candidate,'b'))
    config['palette']['b']='#abcdef'
    recipe.write_text(json.dumps(config))
    compare('repaint',run(paint,'c',p/'a-0'),run(candidate,'d',p/'b-0'))
    print('NPZ bytes',sum(f.stat().st_size for f in (p/'b-0'/'owners').glob('*.npz')),flush=True)
    src=inspect.getsource(upscale).replace('final.save(file, format="PNG", compress_level=1, icc_profile=profile)', '''if not (profile or alpha or grey) and final.mode=="RGB":
                    write_rgb(file,np.asarray(final))
                else:
                    final.save(file,format="PNG",compress_level=1,icc_profile=profile)''')
    test=trial_module(upscale,p/'upscale_trial.py',src)
    test.SOURCE=upscale.SOURCE
    with Image.open('docs/assets/eyes-v1.png') as im:
        im.crop((0,0,1472,828)).resize((960,540),Image.Resampling.BICUBIC).save(p/'sample.png')
    def enlarge(engine,tag):
        def measure(i):
            dest=p/f'{tag}-{i}.png'
            r=engine.run(p/'sample.png',dest,'1920x1080')
            assert r['pass_devices']==[engine.device]
            def check():
                with Image.open(dest) as img:
                    assert img.size==(1920,1080) and img.mode=='RGB'
                    return sha256(img.tobytes()).hexdigest()
            return check
        return measure
    for device in ['cpu','metal']:
        compare(device,enlarge(upscale.Upscaler(device),device+'-a'),enlarge(test.Upscaler(device),device+'-b'))
```

## 2. 現行の拡大処理

入出力は RGB PNG。入力の PNG ファイル SHA-256 は `0d920d9c57bc9b266f36b62431c1a663e8b54f039ba2e0d44195614efef6f5b1`。2倍の復号 RGB は 1 と一致し、4倍は [既存ベンチマーク](../../tools/benchmark_upscale.py) の 960 幅の値と一致した。数値は各列ごとに集計したため、中央値同士の差と差の中央値は一致しない場合がある。

|処理|推論 ms|全体 ms|各回の全体から推論を引いた値の中央値 ms|
|---|---:|---:|---:|
|CPU 2倍|7.295|89.037|82.189|
|CPU 4倍|6.785|21.471|15.190|
|Metal 2倍|5.422|81.452|76.257|
|Metal 4倍|5.516|21.039|15.380|

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from statistics import median
from hashlib import sha256
from PIL import Image
from astrally.production.upscale import Upscaler
import json
with TemporaryDirectory() as tmp:
    p = Path(tmp)
    src = p/'sample.png'
    with Image.open('docs/assets/eyes-v1.png') as im:
        im.crop((0,0,1472,828)).resize((960,540), Image.Resampling.BICUBIC).save(src)
    print('input', Image.open(src).mode, sha256(src.read_bytes()).hexdigest(),flush=True)
    for device in ['cpu','metal']:
        e = Upscaler(device)
        cases = ['1920x1080','3840x2160']
        runs = {s:[] for s in cases}
        for i in range(12):
            for s in cases[::(-1)**i]:
                out = p/f'{device}-{s}-{i}.png'
                r = e.run(src,out,s)
                assert r['pass_devices']==[device]
                with Image.open(out) as img:
                    digest = sha256(img.tobytes()).hexdigest()
                runs[s].append([r['inference_ms'],r['total_ms'],digest])
        for s,rows in runs.items():
            assert len(set(r[2] for r in rows))==1
            print(device, s, rows[0][2], [median(v) for v in zip(*[r[:2]+[r[1]-r[0]] for r in rows[1:]])], json.dumps([r[:2] for r in rows]),flush=True)
```

## 3. 縮小と保存の個別計測

同一の推論済み配列を使う。縮小は Pillow への変換込みで 44.936 ms。PNG 保存は Pillow が 20.302 ms、既存の並列処理が配列変換込みで 3.578 ms。ファイルサイズはそれぞれ 1,068,290 B と 946,129 B。この差は画像の内容にも依存する。

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from statistics import median
from hashlib import sha256
from PIL import Image
from astrally.production.upscale import Upscaler, _resize
from astrally.production.upscale_png import write_rgb
import numpy as np
from time import perf_counter_ns as now
with TemporaryDirectory() as tmp:
    p = Path(tmp)
    with Image.open('docs/assets/eyes-v1.png') as im:
        rgb = im.crop((0,0,1472,828)).resize((960,540), Image.Resampling.BICUBIC)
    x = Upscaler('cpu').infer(np.asarray(rgb))
    runs = {k:[] for k in ('resize','pillow','stripes')}
    for i in range(12):
        start = now()
        img = _resize(x,(1920,1080),False)
        runs['resize'].append((now()-start)/1e6)
        for mode in ['pillow','stripes'][::(-1)**i]:
            path = p/f'{mode}-{i}.png'
            with path.open('wb') as f:
                start = now()
                if mode=='pillow':
                    img.save(f,format='PNG',compress_level=1,icc_profile=None)
                else:
                    write_rgb(f,np.asarray(img))
                f.flush()
                runs[mode].append((now()-start)/1e6)
            with Image.open(path) as saved:
                assert saved.size==img.size and saved.mode=='RGB'
                assert sha256(saved.tobytes()).hexdigest()=='0b90fbb05a4877e1423f26bb49880d56885421fd801bc841f2577dd1b3a8fd12'
            if i==11: print(mode,path.stat().st_size)
    for k,v in runs.items(): print(k,median(v[1:]),v)
```

# 漫画・アニメ素材の処理と Lispect による高速化

既存の `astrally upscale run` と `astrally finish paint` では、条件を満たすと高速処理が自動で働く。線画抽出、画質の異なる2倍拡大、背景補完、文字認識は `astrally manga` から個別に実行する。どれも元画像を上書きしない。

## 準備

このチェックアウトでは `.venv/bin/astrally` を使用する。別環境では必要な追加依存関係とモデルを選ぶ。下の例は全機能を使う場合。SR-LUT は既存の拡大処理と `--protect-resize sr-lut` に必要。

```sh
uv pip install -e '.[manga,finish]'
astrally manga setup sketch anime4k cugan lama ocr
astrally upscale setup
```

- Lispect の `emit-c --shared --verified`、Z3、Clang を使う。必要なら `LISPECT` でコンパイラを、`LISPECT_RUNTIME_DIR` で対応するランタイムを指定する。既存の拡大・彩色はコンパイラがなければ従来の経路を使える。新しいインク濃度の計算、補完、保護マスクの合成には Lispect が必要。
- モデルの取得は明示的な `setup` に限る。[ファイル一覧と SHA-256](../src/astrally/manga/models.py) に従い、既定では `~/.cache/astrally/manga` に保存する。全5種類で約835 MiB。`ASTRALLY_MANGA_HOME` で保存先を変更できる。オフラインでは同じファイル名の検証済みデータを配置する。既存ファイルが違う場合は停止する。
- 推論はローカルで行う。モデルの利用条件は配布元で確認する。特に Anime2Sketch と Real-CUGAN は外部で配布された重みを使う。リポジトリに重みや外部の実行コードは同梱していない。
- 入力は向き補正済みの単一の8ビット RGB またはグレー画像。線画抽出のみ RGBA にも対応する。出力先は新規ディレクトリ。入力とモデルのハッシュ、処理時間、デバイス、出力情報を `report.json` に記録する。レビュー状態は `pending` のまま。

## 線画と原画間の対応付け

```sh
astrally manga sketch key.png work/guide-01 --device mps
```

[Anime2Sketch](https://github.com/Mukosame/Anime2Sketch) の [既定 U-Net の重み](https://huggingface.co/public-data/Anime2Sketch) を使う。旧形式のファイルから数値配列だけを読み出す。透明部分を白に合成し、比率を保って512角に収めた後、元の座標へ戻す。[Lispect](../src/astrally/direct/manga.lisp) が濃度を反転してアルファを掛ける。`ink.png` は白が線、黒が背景の L 画像。縮小して処理するため細線の欠落や二重線が生じうる。

`direct sakuga` と `direct continuous` で登録済みの身体形状を使用するときは、原画ごとに `drawings[].ink_guide` を追加できる。`path` はリグの JSON からの相対パス、`sha256` は線画レポートの出力ハッシュを指定する。

```json
{"path":"work/guide-01/ink.png","sha256":"<ink.png の SHA-256>"}
```

ガイドは既存の特徴点から離れた不透明領域に最大400点の探索候補を足す。追跡は原画上で行い、部品 ID、往復誤差、関節移動量の条件を維持する。線画自体を原画に合成しない。目・指・髪の交差、隠れた部分が再び見える瞬間を、ガイドなしの結果と比較する。

## 配色を変えるとき

```sh
astrally finish paint paint.json takes/day --cache-owners
astrally finish paint night.json takes/night --cache-owners --reuse takes/day
astrally finish paint target.json takes/guided --points matches.json
```

**領域追跡**　多数の閉領域がある場合は、[Lispect の投票規則](../src/astrally/direct/cel_paint.lisp) に従って候補を選び、もう一度走査して過半数を検証する。背景の票も数える。過半数がない、別の領域が同じ ID を取得済み、手指定した ID と以前の色が衝突する場合は既存のエラーを返す。

**配色の再利用**　[ComfyUI](https://github.com/Comfy-Org/ComfyUI) の部分再実行を参考に、既存の `Assets.build` で線の各画素がどの領域に属するかを保存する。ComfyUI サーバーは不要。キャッシュは最終領域ファイルのハッシュ、仕様の版、OpenCV 版で照合し、配色と影、時間方向の検査は毎回やり直す。4枚の検査画像では初回が 42.90 → 53.91 ms、配色変更時は 23.28 → 18.55 ms。3回以上色を変える場合に検討する。

**対応点**　[MangaNinja](https://github.com/ali-vilab/MangaNinjia) で紹介された対応点を、既存パレットの種点として扱う独自機能。[非商用条件のある実装](https://github.com/ali-vilab/MangaNinjia/blob/main/LICENSE) や重みは取り込んでいない。参照テイクと対象で同じ意味の領域に同じ数値 ID を使う。次の例では参照位置の ID を対象のフレーム0の閉領域に指定する。座標は左上原点の整数 `[x, y]`。参照ファイルのパスは対象の彩色レシピを基準とする。

```json
{
  "reference": "takes/day/indices/frame-000000.npz",
  "sha256": "<参照テイクの report.json にある該当 NPZ の SHA-256>",
  "matches": [{"frame": 0, "source": [31, 28], "target": [38, 29]}]
}
```

同じ領域・フレームに種点を重複指定しない。塗り分けには対象レシピの色を使う。AI による自動彩色や見えない領域の推定は行わない。

## 拡大・背景補完・日本語の校正

```sh
astrally upscale run input.png work/sr.png --size 1920x1080 --device metal
astrally manga anime4k input.png work/preview --device mps --protect text.png --protect-resize sr-lut
astrally manga cugan input.png work/restored
astrally manga lama background.png work/patch --mask remove.png --protect keep.png
astrally manga ocr frame.png work/title --box 10 20 310 110 --expected '今日は晴れ'
```

|処理|挙動と制約|
|---|---|
|[SR-LUT](Upscale.md)|最終段で縦横を半分にする場合、出力が262,144画素以上で ICC・透過なしのカラーなら Lispect の丸めを使う分離型 Lanczos を試す。JSON の `final_resize` で経路を確認する。PNG 圧縮の違いでファイルのハッシュは変わりうる。|
|[Anime4K](https://github.com/bloc97/Anime4K)|CNN x2 M の重みを読み取り、PyTorch の畳み込みと画素並べ替えで2倍にする。CPU または Apple GPU の MPS。|
|[Real-CUGAN](https://github.com/bilibili/ailab/tree/main/Real-CUGAN)|[ONNX 版](https://huggingface.co/Hoshino-Yumetsuki/Real-CUGAN-ONNX) の v3、2倍、ノイズ除去なし。CPU、各辺32画素以上。両方の2倍モデルとも入力は最大2048²画素。|
|[LaMa](https://github.com/advimman/lama)|[512角の ONNX 版](https://huggingface.co/Carve/LaMa-ONNX) を CPU で実行。指定領域の周囲を含む窓を処理し、補完を許可した部分だけを書き戻す。実際に隠れていた絵は復元できない。|
|[manga-ocr](https://github.com/kha-white/manga-ocr)|[日本語モデル](https://huggingface.co/kha-white/manga-ocr-base) で画像全体か指定矩形を読む。右と下は範囲外。認識結果を保存し、NFKC 正規化・空白除去後の文字列を比較。指定文字列と不一致なら終了値1。文字検出・翻訳・字幕の書き換えは行わない。|

画像候補は `candidate.png` に出力する。マスクは元画像と同じ寸法のグレー画像で、値は0か255。`--mask` の白が補完対象。`--protect` の白は優先して保護する。拡大時の保護部分は既定で Lanczos、指定時は CPU の SR-LUT。境界をぼかさないため、線や文字の周囲に余白を確保する。LaMa は保護範囲と許可範囲外の RGB が変わると停止する。補完結果を次のフレームの原画には使わない。

## 測定と限界

2026年12月21日、Apple M6、32 GiB、Python 3.12.14、Pillow 13.0.0、OpenCV 5.1.0。変更前 `1689b40` と変更後を同じ入力で交互に計時。初回を除き、領域追跡は3回、画像拡大は11回の中央値。比較用の再読込は計時外。速度は下表の各処理に限る。

|対象|変更前 ms|変更後 ms|倍率|
|---|---:|---:|---:|
|64領域、1025角|19.33|5.39|3.59×|
|1,024領域、1025角|243.30|5.38|45.26×|
|10,000領域、1001角|2,236.40|7.38|303.07×|
|25,600領域、1281角|9,260.72|12.63|733.40×|
|960×540 → 1920×1080、CPU|67.75|16.76|4.04×|
|同、Metal|65.91|16.43|4.01×|
|960×540 → 2880×1620、Metal|97.01|65.45|1.48×|
|960×540 → 3840×2160、Metal|18.53|18.31|1.01×|

領域の試験は、格子状の静止画で前の ID から次の ID を推定する `paint.index` のみ。全ラベルが一致した。拡大は [eyes-v1.png](assets/eyes-v1.png) の左上1472×828を縮小した RGB PNG の読込から保存まで。CPU と Metal の2・3・4倍すべてで変更前後の復号 RGB が一致した。500倍を超えたのは最大の合成試験の追跡処理だけで、制作全体の速度を表さない。

画質は同じ資料の左上736×414を bicubic で368×207に縮小して2倍に戻し、元の RGB に対する PSNR を測った。SR-LUT は26.71 dB、Anime4K は26.34 dB、Real-CUGAN は25.85 dB。文字を含む水平帯（縮小画像の y=0〜41 と138〜166）を SR-LUT で保護し、残りを Anime4K で拡大すると26.77 dB。小さな文字には元の解像度の限界が残る。1画像での小幅な差で、画質が500倍になったという根拠はない。動画全体での時間的一貫性と作画担当者の修正時間は未測定。

```sh
.venv/bin/python tools/benchmark_manga.py --device metal --stress
RUN_MANGA=1 ASTRALLY_TEST_LISPECT_METAL=1 .venv/bin/python -m pytest -q \
  tests/test_manga.py tests/test_upscale.py tests/test_finish.py tests/test_sakuga.py \
  tests/test_coherent.py tests/test_continuous.py tests/test_lispect_metal.py
```

[計測スクリプト](../tools/benchmark_manga.py) は実行環境の2倍拡大と領域追跡を測る。旧版との比較には同じスクリプトをそれぞれのチェックアウトから同一条件で実行し、SHA-256 も比較する。Lispect の定理の対象は投票の更新と判定、丸めの範囲、透明部分と保護範囲の扱い。ニューラルモデルや制作物全体の品質を証明するものではない。

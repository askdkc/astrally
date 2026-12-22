# 彩色・撮影・本編集・納品

配色の繰り返しには [彩色キャッシュと参照点](Manga.md) を利用できる。
実映像での [処理時間と画質の検証](research/ProductionFootage.md) には、描画、合成、音声、出力、再検証を含めた。
その後の [Lispect・Metal の実測](research/MetalPipeline.md) で同じ作品を再計測した。
[色検査を含む全編の比較](research/MirrorCourtColor.md) では、入力と復号後を分けて調べた。

## RGB8 の色検査と可逆書き出し

```sh
astrally --json finish render edit.json work/master --color-quality metal > source-colors.json
astrally --json finish encode work/master work/review --profile h264 --profile h264-rgb --device metal
astrally --json finish verify work/master work/review --quality --color-quality metal > decoded-colors.json
```

- `--color-quality cpu` は Lispect の CPU 経路を使い、利用できない場合に NumPy で数える。
  `metal` は Lispect 生成の Metal カーネルを要求する。合成や圧縮前の変換に使う
  `--device` とは個別に選べる。
- `render` は素材の読込時に RGB8 / RGBA8 PNG を調べる。出力は
  `color_quality.frames`。各行の `shot`、`frame`、`node` はカット、素材番号、入力ノードを表す。
  同一カット内で同じ素材番号を繰り返すときは最初の登録を使う。
  以前のテイクを再利用するときも入力の色を再検査する。EXR や16ビット素材を
  8ビットに切り詰めて検査することはない。
- `verify` は `profiles.<形式>.color_quality.frames` に各出力フレームの結果を記録する。
  標準 H.264 では検証用の RGBA64LE と別に RGBA8 を直接デコードする。
  `h264-rgb` では可逆照合中のバイト列をそのまま使う。10・12・16ビットの形式を
  含む場合は `--quality` で別に検査する。
- `visible` はアルファが0以外の画素数。`true_black` は RGB がすべて0、
  `true_white` はすべて255、`any_255` は少なくとも1成分が255の可視画素数。
  `any_255_fraction` の分母は可視画素数で、可視画素がないときは `null`。
  これらの値は意図的な光や黒ベタも数える。色を自動補正せず、承認状態も変えない。

`h264-rgb` は色票、セル、字幕などの8ビット表示値を厳密に照合するための MKV。
不透明な表示用マスターを最も近い RGB8 に量子化し、libx264rgb で色差の間引きなしに
可逆圧縮する。音声は24ビット PCM。復号時は全フレームの RGBA8 ハッシュと PCM を検査する。
Metal 出力では `display8_sha256` を CPU で再計算する。`--quality` は RGB8 の各成分を
257倍して16ビット表示用マスターとの差を測るため、8ビットで完全一致しても量子化誤差が残る。
透過や16ビットすべてを残す必要があれば FFV1 を選ぶ。VideoToolbox には渡せない。
プレーヤーの対応とファイル容量を確認してから共有すること。

## 実映像の高速処理と圧縮画質の確認

通常の CLI では、OpenEXR が並列処理に対応し、プロセス側で未設定のときに、
最大12スレッドで圧縮と展開を行う。Python ライブラリからの呼び出しでは
アプリ側の設定を維持する。等速の単一 PNG 素材では次の画像を先読みする。
CPU で新規に作成・再読込したカットのうち、合成後も画素が同じ部分は EXR を
独立したファイルに複製し、ハッシュを照合する。件数は `straight_copies` に記録する。
フェード、画面の重なり、グレード、字幕焼き込みには通常の合成経路を使う。

Lispect の配布用ラッパーとビルドツリーを自動判別し、対応するヘッダーを探索する。
明示指定した `LISPECT_RUNTIME_DIR` を優先する。出力時は非負の half 値で 0 から 1 までの
15,361通りを表引きし、RGB には表示変換、アルファには線形変換を適用する。
負のゼロはゼロとして扱い、範囲外や非有限値は拒否する。通常出力は Lispect が
使えない環境でも NumPy 経路で実行できる。

```sh
astrally finish render edit.json work/master
astrally finish encode work/master work/review --profile h264 --profile h264-444
astrally --json finish verify work/master work/review --quality
# Apple silicon での色変換と、12 ビット RGB の比較用出力
astrally finish encode work/master work/rgb12 --profile hevc-rgb12 --device metal
astrally --json finish verify work/master work/rgb12 --quality
```

標準の `h264` は従来の 8 ビット 4:2:0。細い色線の確認用に追加した `h264-444` は
libx264 の 10 ビット 4:4:4、CRF 10、veryfast を使う。対応するソフトウェアデコーダーが
必要で、ファイル容量が増える場合がある。VideoToolbox には渡せない。

`encode --device metal` は EXR の half RGBA を読み、Lispect 生成のカーネルで
範囲と不透明度を確認してから、Metal で計算した RGBA64LE を FFmpeg に渡す。
明示指定時は GPU が使えなければ停止する。標準の `--device cpu` は従来どおり。
新規の Metal 出力には圧縮前の全フレームのハッシュ列をまとめた
`display_sha256` が入る。`verify` で CPU 側の再計算結果と照合する。
映像圧縮をハードウェアに任せる指定は、別の `--videotoolbox`。
エンコード時は EXR の読込と変換を最大3枚ずつ進め、時系列順に書き込む。

`hevc-rgb12` は不透明な RGB 素材向け。12 ビットのフルレンジ GBR に変換した後、
libx265 の lossless モードで符号化し、PCM 24 ビットの音声と MKV に格納する。
16 ビットから12 ビットへの量子化で小さな差が生じる。16 ビット RGBA の完全一致が
必要な場合は FFV1 を使う。12 ビット対応の libx265 と再生ソフトが必要で、
VideoToolbox は利用できない。通常の確認用 MP4 より容量と処理時間が増える。

`--quality` は Lispect とリトルエンディアンの環境で使用する。通常の検証をすべて行い、
デコードした全フレームを、ハッシュを再照合した非圧縮の表示用マスターと比較する。
両方を RGBA64LE とし、RGB の各成分を 65535 で正規化する。

- `rgb_mse` は全 RGB 成分の平均二乗誤差。`rgb_psnr_db` はこの値から算出し、完全一致時は
  `null`。`worst_frame` は誤差最大のフレーム番号で、先頭は0。
- `peak_rgb_error_16bit` は全フレームの RGB 成分で最大の絶対誤差。0〜65535 の値で表す。
- `temporal_mse` は、隣接フレーム間の変化量がマスターからどれだけずれたかを表す
  平均二乗誤差。カット点を含み、1フレームのときは `null`。`worst_change_end` は
  誤差が最大の組の後ろのフレーム。動きの自然さや知覚上のちらつきは再生して確認する。

追加計測ではマスターを再読込するため時間がかかる。通常の速度比較と分けること。
画質の数値は承認状態を変えない。

`astrally finish` は既存のワールドから取り出した連番、原画、色指定、音声を読み、
工程ごとに新しいディレクトリへ保存する。原画、ワールド、シミュレーション、従来の
`direct` や `movie` の納品条件には変更を加えない。カットの承認状態は引き継がない。
技術検査後も `review` は `pending` のまま。

## Lispectで原画を切り抜く

`astrally finish crop` は sRGB の8/16ビット画像を読み、切り抜きとアルファを16ビットPNGで保存する。Lispectの共有ライブラリ対応版、Z3、Cコンパイラ、OpenCVが必要。コンパイラは `LISPECT` またはPATHから選ぶ。セルフホスト版の場合は `LISPECT_RUNTIME_DIR` に対応する `lispect.h` のあるディレクトリを指定できる。検証またはビルドが失敗したら出力を止める。

```sh
astrally finish crop art.png detail --rect 540 570 335 370 --size 1340 1480
astrally finish crop art.png layer --contour paths.json --samples 16
astrally finish crop art.png shot --contour paths.json --size 1920 1080 \
  --transform 1 0 48.5 0 1 22.25 --plate before.png --remove-mask old.png \
  --guard 4 --clean background.png
```

- `--rect` は左上X、Y、幅、高さ。整数範囲では拡大フィルターが隣のセルを読まない。`--transform` は原画から出力への2行3列の行列。座標は左上の画素中心が (0,0)。`--size` は出力の幅と高さ。
- 既存のRGBA、グレースケールの `--mask`、または `--contour` のいずれかを使う。下記の例は時計回り。閉曲線が入れ子になった領域は偶奇で抜く。輪郭は出力座標で水平区間を積分し、縦は `--samples` で1、2、4、8、16回標本化する。
- `refine` は省略可能。0始まりの頂点番号で先頭と末尾を含む区間を指定する。線の内外の明るさの変化を、時計回りで内側が明るければ `falling`、外側が明るければ `rising`、両方探す場合は `either` とする。`radius` は探索半径（1〜32画素）、`smooth` は移動量の平滑化幅（0.1〜12標本）。変更したい線に沿って点を密に置く。区間の端点は固定する。映像では原画上で一度だけ決めて、保存した `contour.json` を各フレームで使う。
- `--inset` は汚染された縁の色を内側の色に置き換える距離（0〜8画素）。シルエットを縮めない。`--softness` は出力上の光学的なぼけの幅（標準偏差、0〜8画素）。元の絵にない細部は復元しない。
- `--plate` は出力サイズのRGB背景。`--remove-mask` は移動前の対象を覆う別マスク。残像を覆うために `--guard` で消去範囲を広げる。`--clean` は同じ位置の背景のみの画像。省略時は各フレームの周辺色から推定するため、見えていなかった背景は要確認。

```json
{"paths":[[[10,10],[20,10],[30,10],[40,10],[50,10],[50,50],[10,50]]],
 "refine":[{"path":0,"first":0,"last":4,"radius":4,"edge":"falling","smooth":1.2}]}
```

新規出力先の `crop.png` はストレートアルファの切り抜き、`alpha.png` は被覆率。`--plate` 指定時は `composite.png` も保存する。`report.json` に入力、実行したLispectソースとCブリッジのハッシュ、出力の検証情報を記録する。Lispectは座標変換、フィルターの参照範囲、被覆率、8タップの重み付き和と範囲制限、線形光での合成を担当する。Cが配列を走査し、PythonとOpenCVが入出力、輪郭探索、色空間変換、背景の推定などを担当する。証明対象はカーネルに明記した性質に限る。

[3Dで位置合わせしたセル](PartMotion.md)には `--world TAKE --cel NAME --frame N` を使う。
登録済みの原画とマスクを照合し、共通カメラで決めた位置・回転・等方倍率を適用する。

## 最初の動作確認

Python 環境に `pip install -e '.[finish]'` で追加する。映像の書き出しと検査には
FFmpeg と ffprobe が必要。Metal のぼかしを使う場合は `.[finish,mlx]` を選ぶ。
リポジトリのルートから次のコマンドで、30秒、6カットの検査用チャートを作れる。
フォントの指定を省くと字幕は別ファイルだけに出る。

```sh
python tools/check_finish.py output/chart24 --fps 24 \
  --font '/System/Library/Fonts/ヒラギノ角ゴシック W4.ttc' \
  --profile prores-hq --profile ffv1 --profile h264
python tools/check_finish.py output/chart60 --fps 60 --profile hevc
python tools/check_finish.py output/chart120 --fps 120 --profile av1
astrally --json finish verify output/chart24/take output/chart24/encodes
python tools/benchmark_finish.py output/compute.json --metal
python -m pytest -q tests/test_finish.py tests/test_finish_contacts.py
```

検査用の円、格子、移動する縦線、フレーム番号、字幕と同期用の短音を使う。
各レートで位置を計算する。画面は320×180。実作品の画質や人物の動作を判定する素材には使わない。
`check.png` は各カットの確認画像。生成した `paint.json` と `edit.json` を個別に編集できる。

## マスターの画素検査

`finish render` は EXR を読み戻して照合した後に、各フレームの画素数を記録する。
`outside_sdr` は丸める前の RGB のいずれかが 0 未満または 1 超の画素を一度だけ数える。
`transparent` は EXR と照合済みの半精度のアルファが 1 未満の画素を数える。
例えば 1 をわずかに超えた赤が保存時に 1 に丸められても、色域外の記録は残る。

連続した RGBA32F と RGBA16F の集計には Lispect の共有ライブラリを使用できる。
`LISPECT` でコンパイラを指定するか、PATH または仮想環境の bin に配置する。
単体版をソースツリーの外に移した場合は `LISPECT_RUNTIME_DIR` に
`lispect.h` のあるディレクトリを指定する。Cargo 版はヘッダーを内蔵している。

初回は Z3 で検証し、Clang で共有ライブラリをビルドする。以降は既存のキャッシュを使う。
色域と透明度を最大8スレッドで集計する。黒判定は保存した RGB に正の値が見つかった時点で終了する。
正の値がなければゼロを探す。全成分が負なら黒と判定しない。
重複判定は保存した RGBA の最初の不一致で終了し、正負のゼロを同じ値として扱う。
これらは EXR の有限値検査と読み戻し照合を終えた画像に適用する。
共有ライブラリが利用できない場合は従来の C++ 集計と NumPy に戻る。

```sh
export LISPECT="$(cd ../lispect && pwd)/target/selfhost/lispect"
python tools/benchmark_finish_counts.py
python -m pytest -q tests/test_finish_counts.py
```

ベンチマークは合成画像のフル HD と 4K、EXR 入出力を含むフル HD 3 フレームで、
予熱後に各方式を順番を変えて6回ずつ測る。集計値と、マスター3枚、`mix.wav`、
`frames.json` の SHA-256 が一致しなければ停止する。初回ビルドを含む読み込み時間は
`kernel_load_ms` に分けて記録する。`previous_cpp` が従来の同梱版、`lispect` が新しい共有版。
黒判定と重複判定は、先頭・中央・末尾で判定できる場合と、最後まで一致する場合を分けて測る。
先頭の判定時間から全フレームの処理時間は推定できない。

`src/astrally/direct/finish_counts.lisp` の定理は有限値の分類、集計の加算、
半精度の符号付きゼロの扱いを検査する。
配列の読み出し、スレッドの実行、Python との接続、機械語は形式証明の範囲外で、実行結果を別途比較する。

## 色台本と領域

```sh
astrally finish paint paint.json paint-a
astrally finish paint revised.json paint-b --reuse paint-a
```

```json
{
  "line": "ink/frame-{frame:06d}.png", "start": 0, "end": 48, "gap": 1,
  "palette": {
    "coat.base": "#846552", "coat.ink": "#352846",
    "coat.shadow.1": "#553F49", "coat.bounce": "#DCA588"
  },
  "regions": {
    "lead.coat": {
      "id": 17, "fill": "coat.base", "ink": "coat.ink",
      "seeds": {"0": [80, 146]},
      "shades": {"coat.shadow.1": "shade/{frame}.png", "coat.bounce": "bounce/{frame}.png"}
    }
  },
  "script": [
    {"start": 0, "name": "inside", "intent": "室内の落ち着き"},
    {"start": 24, "name": "sunset", "intent": "窓辺で赤みを増す",
     "overrides": {"coat.base": "#985F43"}}
  ]
}
```

パスの基準はレシピの隣。連番は `{frame}` または `{frame:06d}`、固定画像はファイル名だけ。
線・マスクは同寸の8ビットグレースケールPNG。白が線または対象部、黒が透明。
輪郭は画面の端から離す。`gap` は水平・垂直の短い切れ目を内部でつなぐ上限画素数。
補正画素数と部位面積を `colors.json` で確認する。

部位ごとに1〜65535の固定IDを割り当てる。色IDを別に持つため複数部位で色を共有できる。
最初のコマは領域内の座標か `mask` を指定する。次のコマでは前の領域が過半を占める場合に
追跡する。重なりが不十分な箇所には追加の座標を置く。意図的な切り替えは
`"resets": [24]` のように宣言し、そのコマで全領域を再指定する。部位数が変わる区間は分ける。
マスクは境界検査も兼ねる。影同士の重なりや越境、漏れ、前コマとのID矛盾はエラーになる。
`reference` を指定すると承認済みの彩色連番とRGBAを全画素照合する。
同じ部位の内部にある共通画素について、隣接コマのRGB最大差と変化画素数を記録する。
色台本の切り替えとリセットは比較から除く。静止色の検査には `"max_color_delta": 0` を指定できる。
この場合に影が動くと差が出る。共通画素がない場合も検査を止める。
色だけ変えた場合、`indices/*.npz` の領域配列を再利用する。PNGだけを後から加工しない。

## 編集と撮影

```sh
astrally finish render edit.json take-a
astrally finish revise edit.json edit-b.json --changes changes.json
astrally finish render edit-b.json take-b --reuse take-a
```

```json
{
  "fps": "24000/1001", "size": [1920, 1080],
  "clips": [
    {"id": "wide", "start": 0, "end": 48, "nodes": [
      {"id": "bg", "op": "source", "source": "cg/frame-{frame:06d}.exr"},
      {"id": "cel", "op": "source", "source": "paint-a/frame-{frame:06d}.png"},
      {"id": "plate", "op": "over", "base": "bg", "layer": "cel"},
      {"id": "light", "op": "transmission", "base": "plate", "mask": "light.png",
       "protect": "ink/frame-{frame:06d}.png", "strength": 0.12, "sigma": 6}
    ]},
    {"id": "close", "start": 42, "end": 96, "first": 10, "transition": "dissolve",
     "nodes": [{"id": "plate", "op": "source", "source": "close/frame-{frame:06d}.png"}]}
  ],
  "audio": [{"stem": "dialogue", "path": "line.wav", "start": 4, "end": 32, "delay": 10}],
  "font": "fonts/approved.ttc",
  "titles": [{"start": 4, "end": 32, "text": "夕暮れ", "ruby": "ゆうぐれ", "size": 42}],
  "grade": [{"id": "final", "op": "lut", "base": "edit", "field": "grade.cube"}]
}
```

- 区間はすべて開始を含み終了を含まない。時刻は整数フレーム、fpsと速度は有理数の文字列。
  `track` は0から順に上へ合成する。0は全尺必須。同一トラックの重なりは3コマ以上、
  後続側で `dissolve`、`wipe`、`dip` を指定。重ならない場合は `cut`。
  `fade_in` と `fade_out` はフレーム数。意図した黒と止めは
  `"black": [{"start": 0, "end": 1}]`、`"holds": [{"start": 1, "end": 4}]` で明示する。
- `first` は素材の先頭番号。`speed` は例えば `"1/2"`、`"0"`、`"-1"`。
  `ramp` は終端速度。各位置の小数部を切り捨てて元コマを選ぶ。音声は独立して指定する。
  素材の不足を補間しない。ネイティブの高fpsには同レートの元連番を使う。
- `changes.json` は例として
  `{"changes":[{"op":"slip","clip":"close","frames":2}]}`。
  `split` は絶対フレームと新しい `right` ID、ほかは符号付きの差分を取る。
  `trim` は終点、`roll` は次との境界、`slide` は前後の境界、`slip` は素材番号を動かす。
  `ripple` は主トラックの終点以降の映像、字幕、音声と検査区間も一緒にずらす。
  境界をまたぐ音声などは先に分ける。複雑な速度・重なりのハンドルは元JSONで編集する。
- `--proxy` は `proxy_size` を使う。カットに低解像度の `proxy_nodes`、または各入力に
  `proxy` を設定する。マスク、深度、最終補正も同寸が必要。プロキシは納品できない。
- ノードは依存順に並べ、末尾を出力する。`base` は先行ノードのID。全編の `grade` では
  `edit` が合成済み映像。カット内のパスは素材番号、全編のパスは編集番号で展開する。
  `--reuse` は同じカットID・素材番号・設定・入力ハッシュ・デバイスの撮影結果を再利用する。
  音声と字幕、編集後の合成は再計算する。元のワールドへの書き戻しは行わない。

### 画素の扱い

PNGはsRGB、EXRはシーンリニアのRGBまたはRGBA。入力はストレートアルファ。
作業空間はリニアsRGBを基準に、必要な色域変換を明示する。ガンマやトーンマップの自動追加はない。
`mask` は効果または発光源の範囲、`protect` は効果を受けない線などの範囲。
`strength` は差分の倍率、`rgb` は3成分の係数。`--device metal` はMLXでガウス畳み込みを
実行する。OCIO、入出力、再マッピングなどはCPUを使う。

| op | 補助入力と動作 |
| --- | --- |
| diffusion / focus | マスク内の拡散。focusは深度と `threshold` の距離で混合 |
| bloom / halation | 輝度しきい値を超えたマスク内の光を3段階または単一半径で拡散 |
| transmission / contact | 指定マスクの光を加算、または接地部を減光 |
| rays / rim / flare | `center` の正規化座標から放射状の光、輪郭光、発光点を生成 |
| fog / motion | 奥行きに応じた散乱、または動きベクトルに沿った9点露光 |
| grain | 素材フレーム番号で固定したノイズ |
| grade / lut / ocio | RGB倍率、OCIO対応のLUT、設定ファイルと `src_space`・`dst_space` による変換 |

最後の3種類だけは全体に適用できる。他はマスク必須。`sigma` はぼかしの標準偏差を画素で指定し、
霧では深度の減衰距離を指定する。`field` に深度なら H×W、動きなら H×W×2 の数値NPY、
LUTやOCIOなら各ファイルのパスを与える。モーションはXY画素単位。被写界深度は近似で、
隠れている背景の復元や複数の焦点面の再構成は行わない。

### 音・字幕・交換

音声は48 kHz、16/24/32ビット整数PCM、モノまたはステレオのWAV。区間境界ごとに
絶対サンプル位置を丸める。`offset` は素材の読み始め、`delay` は開始からの遅延でともに
サンプル単位。終点は固定。`gain` は線形倍率。ステムとミックスのクリップを拒否する。
`mix.wav` とステム別WAVは24ビットステレオ。

`titles` は `x`、`y` に画面内の比率を指定する。`vertical` は文字単位の縦組み、
`ruby` は行全体の読み、`roll` は縦スクロール。`burn:false` は別ファイルのみ。
禁則処理や縦用字形の自動選択には未対応。SRTは本文、WebVTTはルビと縦指定、ASSは位置と
文字サイズを記録する。表示の一致が必要な場合は焼き込みを確認する。
OTIOには時間を確定したEXR連番を編集点で分けて載せ、個別のステムを音声トラックに置く。
元のノードと速度情報はメタデータにも保存する。再編集の原本はJSON。外部OTIOの読み込みは未対応。

## マスターと納品検査

[制作工程の署名と検証](ProductionGates.md)に従う。試写用の候補は次のコマンドで作る。

```sh
astrally finish encode take-b candidate --profile prores-hq --profile ffv1 --profile h264
```

工程12でマスターと候補の両方の `report.json` を指定し、工程13で実際に確認した映像を承認する。
納品時は候補と同じ形式を指定する。承認済みのファイルをそのまま複製する。

```sh
astrally finish deliver take-b files --profile prores-hq --profile ffv1 --profile h264
astrally finish verify take-b files
astrally finish cinema take-b cinema --name Sample --ratio 185
```

`shots/` と `master/` はRGBA半精度EXR。`frames.json` に各コマの素材番号、音声位置、
範囲外画素数と透明画素数を残す。未指定の黒・重複は終了コード1で報告し、その版の納品を止める。
入力不備や処理失敗は2。成功は0。`report.json` は入力・成果物のSHA-256、経過時間、
再利用件数を持つ。元ファイルと記録を一緒に保管する。

- `ffv1` は表示用16ビットRGBAの可逆MKV。EXRのHDR値は元の連番に保存する。
- `prores-hq`、`prores-4444`、`prores-xq`、`dnxhr-hqx`、`dnxhr-444` はMOVとPCM。
  透過はFFV1とProRes 4444系で扱う。
- `h264`、`hevc`、`av1` はMP4とAAC。HEVCとAV1は10ビット。
  H.264とHEVCに限り `--videotoolbox` を選べる。エンコーダの利用可否はローカルのFFmpegに依存する。
- 動画の出力はSDRで、原色はBT.709、伝達はsRGB。範囲外の値は明示的にグレーディングする。
  自動クリップやHDR10のタグ付けは行わない。全尺の時刻、形式、色、音声、字幕のパケット、
  意図しない黒と重複を調べ、PCMとFFV1は復号データを照合する。視聴による判断は別途必要。
- 劇場用は別工程。整数fpsの短編を対象にDCP-o-maticの `dcpomatic2_create` と
  `dcpomatic2_cli` を使い、SMPTE形式で作成する。比率は185または239。
  libdcpの `dcpverify` とCPLのリール別映像・音声尺の照合を必須とする。
  外部ツールがない場合は停止する。劇場での色、チャンネル割当、実上映の検証は別に行う。

## 物理ワールド

`direct world` の既存の `characters.<id>.surface` に `"quality":"precise","friction":0.25`
を追加すると、毛髪頂点・区間中点と移動する布三角形で、厚みを考慮した連続衝突判定と
接線方向の摩擦補正を行う。既定は `preview`、摩擦0。拡張接触はCPUまたはMetalで利用できる。
Metalは法線拘束を計算し、候補探索、連続判定、摩擦はホスト側に残る。

ワールドの最上位に `patches` 配列を追加できる。各項目の `node` は既存ノード、
`faces_m` はローカル空間の三角形の配列。頂点の順で外側を指定する。
`thickness_m` を含む移動面を毛髪・布の頂点と照合する。手や環境などの面は運動学的に動く。
小道具を持たせる場合の例を示す。

```json
{
  "node": "prop", "faces_m": [[[0,0,0],[0.1,0,0],[0,0.1,0]]],
  "grip": {
    "start": 0, "endExclusive": 24, "tolerance_m": 0.001,
    "pads": [
      {"joint":"thumb","face":0,"bary":[0.8,0.1,0.1],"radius_m":0.008},
      {"joint":"index","face":0,"bary":[0.2,0.7,0.1],"radius_m":0.008},
      {"joint":"middle","face":0,"bary":[0.2,0.1,0.7],"radius_m":0.008}
    ]
  }
}
```

2本以上の指、同一直線上にない3点以上の指腹中心で、子ノードを持たない小道具の剛体姿勢を求める。
`offset_m` は各関節から指腹中心までのローカル変位。各コマの `grips` に残差を記録し、許容値を超えると停止する。
把持区間外の物体の運動はノードで指定する。自動IK、指の変形、手を離した後の動力学、
全要素の自己衝突は扱わない。

参考にした [OpenToonz の彩色](https://opentoonz.readthedocs.io/en/latest/painting_animation_levels.html)
は閉領域と輪郭のスタイルを分けて管理する。
[IPC](https://ipc-sim.github.io/) と [C-IPC](https://ipc-sim.github.io/C-IPC/) は
厚み、摩擦、異なる次元の接触を検討する際に参照した。今回の実装は既存の位置拘束法を拡張したもので、
IPCの障壁エネルギー最小化や全形状の非交差保証は含まない。

## Estimate storage and resume shot composites

```sh
astrally finish render edit.json takes/one --checkpoint work/cache --estimate
astrally finish render edit.json takes/one --checkpoint work/cache
```

The estimate groups raw half-float RGBA shot and master frames, optional
cache copies and 24-bit stereo PCM by filesystem. It makes no writes.
Compression, metadata, duplicate source exposures, existing cache entries
and delivery formats can change the actual peak. Check free space again
before encoding.

Use a dedicated cache directory separate from the take. An interrupted
render can repeat the second command while the output directory is absent.
After a completed take choose a fresh output path. The cache stores decoded
and verified shot EXRs with receipts keyed by input content, frame, node
settings, device, proxy mode and dimensions. A missing or damaged entry is
rebuilt. Shared shot inputs can hit the same entry. Master composition,
grading, titles and audio run again. This cache does not resume simulations
or delete old takes.

See [event review](EventReview.md) for comparing source cels and final edit
samples. To reproduce the scheduling benchmark, export the trusted pre-change
`src/astrally/finish/timeline.py` to a separate file and run
`python tools/benchmark_edit_schedule.py /path/to/baseline.py`.

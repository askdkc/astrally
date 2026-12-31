[English](guide.md) | 日本語 | [简体中文](guide.zh-CN.md) | [入口へ戻る](../README.ja.md)

# symplect3d 詳しいガイド (v0.5.0)

> **symplect3d** は、プロシージャル 3D シーンの構築、Beauty と Clay の同時レンダリング、自然環境音の合成を行う CUDA 非依存の Rust ライブラリと CLI です。

[入口の README](../README.ja.md) の続きです。実測した環境、全コマンド、数式とそれを計算しているコード、構成と不変条件、AI エージェントとの進め方をまとめています。

## 目次

- [1. 概要と設計思想](#1-概要と設計思想)
- [2. 前提環境と動作検証済み環境](#2-前提環境と動作検証済み環境)
  <br>[macOS での実測 · 2026-12-31 JST](#macos-での実測--2026-12-31-jst) · [Linux と Windows](#linux-と-windows) · [スモークレンダリング · 640×360](#スモークレンダリング--640360)
- [3. 導入手順と使い方（クイックスタート）](#3-導入手順と使い方クイックスタート)
  <br>[ビルドと組み込みシーンの確認](#ビルドと組み込みシーンの確認) · [1 枚の絵を 7 段階で描く](#1-枚の絵を-7-段階で描く) · [両シーンのレンダリングと QA JSON の出力](#両シーンのレンダリングと-qa-json-の出力) · [OpenCV で 2 組の画像を検証](#opencv-で-2-組の画像を検証) · [ベンチマークと再現性の確認](#ベンチマークと再現性の確認) · [1 フレームのハードカットを確認](#1-フレームのハードカットを確認) · [布のシミュレーション](#布のシミュレーション) · [衝突を保存して好きなステップを描く](#衝突を保存して好きなステップを描く) · [糸のシミュレーション](#糸のシミュレーション) · [皮膚のシェーディング](#皮膚のシェーディング) · [成人アバターに二次的な揺れを加える](#成人アバターに二次的な揺れを加える) · [肌を流れる液体](#肌を流れる液体) · [台風に舞う葉](#台風に舞う葉) · [ししおどしの動きと打音](#ししおどしの動きと打音) · [水平線まで水面を描く](#水平線まで水面を描く) · [澄んだ水をのぞく](#澄んだ水をのぞく) · [潮だまりに波を打ち込む](#潮だまりに波を打ち込む) · [地面に雲を置く](#地面に雲を置く) · [斜面に粉の雲を流す](#斜面に粉の雲を流す) · [斜面に岩を転がす](#斜面に岩を転がす) · [動くものをぶれさせる](#動くものをぶれさせる) · [水平線をかすませる](#水平線をかすませる) · [何万個もの岩を置く](#何万個もの岩を置く) · [垂れた布をなめらかに描く](#垂れた布をなめらかに描く) · [泡を壁に滑らせる](#泡を壁に滑らせる) · [2 フレーム間の動きを追う](#2-フレーム間の動きを追う) · [水風船のシミュレーション](#水風船のシミュレーション) · [ナメクジを這わせる](#ナメクジを這わせる) · [液を滴らせて糸を引く](#液を滴らせて糸を引く) · [縄をよる](#縄をよる) · [落ち葉を降らせる](#落ち葉を降らせる) · [レンズを通して見る](#レンズを通して見る) · [保存した状態から描く](#保存した状態から描く) · [GPU でのカーネル実行](#gpu-でのカーネル実行) · [自然環境音の合成とプレビュー動画の作成](#自然環境音の合成とプレビュー動画の作成) · [CLI リファレンス](#cli-リファレンス) · [Rust ライブラリとしての利用例](#rust-ライブラリとしての利用例) · [領域、追加の画像、状態の保存](#領域追加の画像状態の保存)
- [4. 数式と実装の対応](#4-数式と実装の対応)
  <br>[4.1 1 枚の絵の 7 段階](#41-1-枚の絵の-7-段階) · [4.2 距離場とスフィアトレーシング](#42-距離場とスフィアトレーシング) · [4.3 滑らかな和](#43-滑らかな和) · [4.4 柔らかい影](#44-柔らかい影) · [4.5 ノイズと雲](#45-ノイズと雲) · [4.6 波の重ね合わせ](#46-波の重ね合わせ) · [4.7 積分法と名前](#47-積分法と名前) · [4.8 布と糸](#48-布と糸) · [4.9 表面下散乱](#49-表面下散乱) · [4.10 ししおどし](#410-ししおどし) · [4.11 トーンカーブ](#411-トーンカーブ) · [4.12 ディザ](#412-ディザ) · [4.13 水を通る光](#413-水を通る光) · [4.14 海の波](#414-海の波) · [4.15 煙の中の光](#415-煙の中の光) · [4.16 体積を保つ空気](#416-体積を保つ空気) · [4.17 触れ合う岩](#417-触れ合う岩) · [4.18 動きのぶれ](#418-動きのぶれ) · [4.19 最初にぶつかる三角形を探す](#419-最初にぶつかる三角形を探す) · [4.20 石けん膜の色](#420-石けん膜の色) · [4.21 画面上の動き](#421-画面上の動き)
- [5. アーキテクチャと中核不変条件（AI エージェント契約）](#5-アーキテクチャと中核不変条件ai-エージェント契約)
  <br>[水・運動・音の連動](#水運動音の連動) · [モジュール構成](#モジュール構成) · [中核となる不変条件](#中核となる不変条件)
- [6. AI ワークフロー＆オーケストレーションのコツ](#6-ai-ワークフローオーケストレーションのコツ)
  <br>[6.1 階層型マルチエージェント・オーケストレーション](#61-階層型マルチエージェントオーケストレーション) · [6.2 OpenCV を使う視覚レビュー](#62-opencv-を使う視覚レビュー) · [6.3 段階的な QA と反復](#63-段階的な-qa-と反復) · [6.4 テクスチャと外部素材](#64-テクスチャと外部素材)
- [7. ロードマップ](#7-ロードマップ)
- [クレジットと謝辞](#クレジットと謝辞)
- [コントリビューション](#コントリビューション)
- [ライセンス](#ライセンス)

## 1. 概要と設計思想

**NVIDIA Warp** の設計に着想を得て、物理フィールド、符号付き距離関数（SDF）、粒子カーネルを Rust で組み合わせます。CPU 実装は Rayon と成分別配列（`Vec3SoA`）を使用します。GPU や CUDA、外部メッシュ、写真テクスチャ、実写映像、音声素材は不要です。

各サンプルで一次レイの交差判定を 1 回だけ行い、交差の有無と結果を両パスで共有します。形状のズレは **0 px** です。Clay は単一の輝度値から **R == G == B** の画素を生成します。CLI と JSON により人の目による確認と AI エージェントの自動検証を併用できます。

1 フレームができるまでの全体の流れです。

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/pipeline-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/pipeline-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/pipeline-dark.svg">
  <img src="images/plates/pipeline-light.svg" width="100%" alt="場面（Scene）→ 場（Fields）→ 1回の交差（One hit）と進み、Beauty と Clay に分かれ、検査（QA）で合流して映像（Film）になる流れ。各駅にソースファイル名がある。">
</picture></p>

## 2. 前提環境と動作検証済み環境

ライブラリと CLI のビルドには Rust と Cargo **1.85 以上**（Edition 2021）が必要です。診断には Python **3.10 以上**、OpenCV、NumPy を、動画化には libx265 対応の FFmpeg と FFprobe を任意で使用します。

### macOS での実測 · 2026-12-31 JST

この章の数値は、すべて 1 台の Mac で得たものです。テスト件数とツールのバージョンは v0.5.0 のものです。音声の時間は v0.4.0 のコードで、スモークレンダリングの所要時間は v0.3.0 と v0.2.0 で測定した値で、どちらも測り直していません。音声の時間を計測したときの load average は約 4 でした。

| 項目 | この Mac での実測値 |
| --- | --- |
| OS / Kernel | macOS 27.2.1 · `Darwin 27.2.0 arm64` |
| CPU / GPU / RAM | Apple M3 Pro · 高性能 5 コア + 高効率 6 コア · 14 コア GPU · 18 GB RAM |
| Rust / Cargo | `1.101.0` · `1.85.1` でも Clippy とテストが成功 |
| Python / OpenCV / NumPy | `Python 3.10.11` / `OpenCV 5.1.0` / `NumPy 2.2.6` |
| `cargo test --locked` | **1078 passed, 0 failed**、11 ignored · ライブラリ 335 + コマンドライン 38 + 統合 631 + サンプル 7 + ドキュメント 67 · コンパイラ警告 0 |
| `cargo test --locked --features adult-motion` | **1086 passed, 0 failed**、11 ignored |
| `SYMPLECT3D_REQUIRE_GPU=1 cargo test --locked --features wgpu` | **1118 passed, 0 failed**、11 ignored · Apple M3 Pro（Metal）で実行する `tests/gpu.rs` の 13 件と `tests/gpu_render.rs` の 6 件を含む |
| `cargo fmt` / `cargo clippy` / `cargo doc` | **PASS** · `-D warnings` · Clippy は `--features wgpu`、`--features adult-motion`、`--all-features` でも、rustdoc は `--features wgpu` と `--all-features` でも同じ |
| `python3 -m unittest scripts/test_qa_diagnostics.py scripts/test_bench.py scripts/test_release_check.py scripts/test_pgo.py scripts/test_farm.py scripts/test_review_sheet.py scripts/test_provenance.py scripts/test_compare_artifacts.py scripts/test_check_gpu_env.py` | **242 passed, 0 failed** |
| `python3 scripts/check_provenance.py --check` | **PASS** · `--check-deps` も同じ |
| 風の音 · `sunset_pole_clouds` · 3.00 秒 | `9.7 ms`（9 回の中央値） · 48 kHz / 24-bit / stereo PCM WAV · RMS `-17.00 dBFS` · Peak `-4.02 dBFS` |
| 風の音 · `snow_shore_macro` · 3.00 秒 | `7.9 ms`（9 回の中央値） · RMS `-17.27 dBFS` · Peak `-3.00 dBFS` |

どちらの WAV ファイルも、v0.3.0 のものとバイト単位で一致します。

### Linux と Windows

この版では、Linux での測定をやり直していません。GitHub Actions が、プルリクエストのたびに [`.github/workflows`](../.github/workflows) の検査を実行します。内容は、Linux x86-64 の Rust 1.85.0 と stable での整形、テスト、ドキュメント生成、Clippy、Windows でのテスト、Linux での Python テストです。macOS でのテストは、`main` へのマージ後と 1 日 1 回実行します。これらの実行環境に GPU はありません。Linux ARM64 と Intel Mac は未検証です。

どの環境でも `cargo test --lib portable` を実行すると、正弦、指数関数、べき乗が基準値と同じビットを返すか確認できます。

### スモークレンダリング · 640×360

設定は `--pass both --frame 0 --frames 1 --fps 30 --samples 1` です。所要時間は v0.3.0 で測った値です。`scripts/bench.py` で v0.3.0 と v0.2.0 を交互に実行し、Rayon のスレッド数ごとに 11 回描画しました。表は中央値を「レンダリング時間 / CPU 時間」の順に ms で示します。レンダリング時間は、レイの追跡、シェーディング、形状ハッシュの算出を含みます。CPU 時間は、QA と PNG 出力を含むプロセス全体で、全スレッドが使った時間の合計です。

| シーンとスレッド数 | v0.2.0 | v0.3.0 |
| --- | --- | --- |
| `sunset_pole_clouds` · 1 | 103.6 / 108.6 | 47.6 / 52.6 |
| `sunset_pole_clouds` · 2 | 53.7 / 111.8 | 25.3 / 55.6 |
| `sunset_pole_clouds` · 4 | 29.5 / 121.4 | 13.7 / 59.6 |
| `snow_shore_macro` · 1 | 231.2 / 237.0 | 111.2 / 117.2 |
| `snow_shore_macro` · 2 | 142.4 / 252.8 | 59.8 / 124.4 |
| `snow_shore_macro` · 4 | 66.5 / 265.6 | 34.2 / 139.7 |

2026-12-30 のリリースチェックでは、v0.4.0 が書き出す基準画像と QA レポートは v0.3.0 とバイト単位で一致しました。この計測では、v0.3.0 の CPU 時間は v0.2.0 より 47〜52% 短くなっています。2 つの版の画像には、意図した違いがあります。v0.3.0 は、太陽のハイライトを GGX で描き、金属に空と地面からの拡散光を当てず、ソフトシャドウが薄い物体を飛び越えないようにしました（[#91](https://github.com/tuzuminami/symplect3d/issues/91)、[#95](https://github.com/tuzuminami/symplect3d/issues/95)）。640×360、フレーム 0 では、Beauty の画素のうち、電柱のシーンで 2.2%、海岸のシーンで 9.6% が、255 階調中 2 を超えて異なります。海岸のシーンの Clay PNG は v0.2.0 とバイト単位で一致し、電柱のシーンの Clay は画素の 0.003% が 1 階調だけ異なります。2 つの `geometry_hash` は変わりません。

| 指標（2 スレッド） | `sunset_pole_clouds` | `snow_shore_macro` |
| --- | --- | --- |
| `total_pixels` | `230,400` | `230,400` |
| `geometry_parity_mismatch_px` | `0 px` | `0 px` |
| `clay_max_chroma_diff` | `0` | `0` |
| `clay_non_neutral_px` | `0` | `0` |
| `clay_pct_neutral` | `100.0%` | `100.0%` |
| `clay_edge_overlap_ratio` | `0.9660` | `0.8249` |
| `sobel_gradient_correlation` | `0.913211` | `0.547504` |
| `beauty_mean_luma` | `202.024` | `173.103` |
| `clay_mean_luma` | `124.997` | `137.001` |
| `beauty_clipped_white_pct` | `0.0000%` | `0.8494%` |
| `geometry_hash` | `d3ae9c45d33a497d` | `a1bea83164558379` |
| `engine_matches_images` | `true` | `true` |
| Rust + OpenCV | **PASS** | **PASS** |

## 3. 導入手順と使い方（クイックスタート）

エンジンのみ、opt-in の `wgpu` と `adult-motion` の feature、外部の CC0 素材の選び方と、お手元でのライセンス確認の方法は、README の[エンジンのみか、opt-in モデル・外部 CC0 素材も使うか](../README.ja.md#エンジンのみかopt-in-モデル外部-cc0-素材も使うか)を参照してください。

以下の節の所要時間と負荷の一部は、v0.1.2 で使った Linux の共有仮想マシン（Debian 13、Linux 6.12、x86-64、Intel Xeon、8 vCPU、15 GiB RAM、ハードウェア GPU なし）で測った値です。該当する箇所にはその旨を書いています。その後は測り直していません。2 章の値と、Apple M3 Pro と明記した値は Mac で測ったものです。

### ビルドと組み込みシーンの確認

```bash
git clone https://github.com/tuzuminami/symplect3d.git
cd symplect3d
export RAYON_NUM_THREADS=2
CARGO_BUILD_JOBS=2 cargo test
CARGO_BUILD_JOBS=2 cargo build --release
./target/release/symplect3d info
./target/release/symplect3d list-scenes
```

### 1 枚の絵を 7 段階で描く

水に立つ石の輪を、距離場から完成画まで段階ごとに描き、QA の結果を表示します。Rust 以外は必要ありません。引数は順に、幅、高さ、1 画素あたりのサンプル数、出力先です。

```bash
cargo run --release --example render_stages -- 1280 720 4 out/render_stages
```

上の値は既定値と同じです。出力は `1_distance.png` から `7_beauty.png` までの 7 枚で、それぞれの意味は [4.1 節](#41-1-枚の絵の-7-段階)で説明しています。

### 両シーンのレンダリングと QA JSON の出力

```bash
RAYON_NUM_THREADS=2 ./target/release/symplect3d render \
  --scene sunset_pole_clouds --pass both \
  --width 640 --height 360 --frame 0 --frames 1 --fps 30 --samples 1 \
  --out ./out/pole --qa-json ./out/pole/qa.json

RAYON_NUM_THREADS=2 ./target/release/symplect3d render \
  --scene snow_shore_macro --pass both \
  --width 640 --height 360 --frame 0 --frames 1 --fps 30 --samples 1 \
  --out ./out/shore --qa-json ./out/shore/qa.json
```

### OpenCV で 2 組の画像を検証

Python 仮想環境で実行します。導入済みの場合は先頭のインストール行を省略できます。

```bash
python3 -m pip install opencv-python-headless numpy
python3 -m unittest scripts/test_qa_diagnostics.py

python3 scripts/qa_diagnostics.py \
  --beauty ./out/pole/beauty_0000.png \
  --clay ./out/pole/clay_0000.png \
  --qa-json ./out/pole/qa.json \
  --diag-out ./out/pole/diag &&
python3 scripts/qa_diagnostics.py \
  --beauty ./out/shore/beauty_0000.png \
  --clay ./out/shore/clay_0000.png \
  --qa-json ./out/shore/qa.json \
  --diag-out ./out/shore/diag
```

同じ解像度の RGB8 画像を 2 枚指定します。`--qa-json` を指定すると、解像度とデコード後の各 RGB バッファの CRC32 を Rust レポートと照合し、別の画像との取り違えを検出します。省略時は Clay の無彩色だけで `pass` を判定し、形状関連の値は `null` になります。終了コードは合格が `0`、QA 不合格が `1`、引数や入出力のエラーが `2` です。2 つの CRC32 項目がない旧形式のレポートは再生成してください。

Canny の重なり率は Beauty のエッジから 1 px 以内にある Clay エッジの割合です。Sobel 値は勾配強度のピアソン相関係数です。どちらも陰影で変動し、定義できない場合は `null` になります。平均輝度は出力画素に Rec.709 の重みを適用し、白飛び率は全チャンネルが 250 以上の画素から求めます。トーンカーブは全チャンネルが 255 になる値を出力せず、250 以上ではハイライトの階調が失われます。

透明な面の奥が写るシーンでは、その奥の様子を Clay でも保存できます。`--clay-behind` に渡すと、レポートに `clay_behind_max_chroma_diff`、`clay_behind_non_neutral_px`、`clay_behind_edge_overlap_ratio` が加わり、画像が無彩色でなければ不合格になります。

| `--diag-out` | 診断マップの見方 |
| --- | --- |
| `diag_edge_overlay.png` | 緑は Clay、赤は Beauty、黄はエッジの完全一致 |
| `diag_clay_chroma_heatmap.png` | チャンネル差を 32 倍に増幅、無彩色は黒 |
| `diag_split_beauty_clay.png` | 左が Beauty、右が Clay の等倍比較 |

ちらつきを調べるには、2 フレームとその動きを描画します。`--next-beauty` と `--motion` を指定すると、次のフレームを動きに沿って戻し、面ごとの平均の差を `temporal` に報告し、差の分布を `diag_temporal_diff.png` に保存します。比べるのは、自分と周囲 8 画素がすべて見えていて同じ面を写す画素だけです。`--overlay-out` は Clay の輪郭を Beauty に重ね、`--surface-ids` か動きの ID を使って物体の外形を区別します。`--grid LABEL=PATH` を絵の数だけ指定すると、ラベル付きの比較一覧を作ります。これは 2 枚組がなくても使えます。これらの検査は `pass` を変えません。

```bash
cargo run --release -- render --scene pole --frame 30 --frames 2 --samples 16 \
  --motion ./out/flow/motion.flo --out ./out/flow

python3 scripts/qa_diagnostics.py \
  --beauty ./out/flow/beauty_0030.png \
  --clay ./out/flow/clay_0030.png \
  --next-beauty ./out/flow/beauty_0031.png \
  --motion ./out/flow/motion_0030.flo \
  --diag-out ./out/flow/diag \
  --overlay-out ./out/flow/overlay.png

python3 scripts/qa_diagnostics.py \
  --grid "Frame 30=./out/flow/beauty_0030.png" \
  --grid "Frame 31=./out/flow/beauty_0031.png" \
  --grid-out ./out/flow/grid.png
```

### ベンチマークと再現性の確認

```bash
python3 scripts/bench.py --threads 1 2 4 --runs 5
python3 scripts/bench.py --baseline ../older/target/release/symplect3d --json ./out/bench.json
```

両シーンを描画し、2 枚の PNG と QA JSON の SHA-256 をすべての実行とスレッド数で比較します。`--baseline` を指定すると 2 つのビルドを交互に実行し、ビルド間の一致も確認します。レンダリング時間の中央値と最小値に加え、共有環境でも変動が小さい CPU 時間を表示します。`--json` にはファイル名を指定します。終了コードは出力がすべて一致すれば `0`、不一致や描画・レポート保存の失敗が `1`、引数の誤りが `2` です。

プログラム自体でも、このコンピューターを測れます。`symplect3d benchmark` は両シーンの小さなフレームの時間を測り、予定しているフレームの時間を見積もります（`--estimate W,H,SPP`）。`symplect3d autotune` は、設定を変えずにスレッド数の目安を示します。どちらも `--json <path>` で結果を書き出せます。[`scripts/pgo.py`](../scripts/pgo.py) は、プロファイルに基づく最適化でビルドし、出力が同じバイトになることを確認します。

v0.1.2 の Linux 仮想マシンでは、`RUSTFLAGS="-C target-cpu=native"` を付けても標準ビルドと同じファイルが得られました。640×360、2 スレッドで各ビルドを交互に 5 回ずつ実行したところ、CPU 時間の中央値は海岸で 10.5%、電柱で 8.2% 短縮しました。バイナリの配布には移植性のある標準ビルドを使ってください。

### 1 フレームのハードカットを確認

```bash
RAYON_NUM_THREADS=2 ./target/release/symplect3d render \
  --scene pole --pass timeline --width 160 --height 90 \
  --frame 239 --frames 2 --fps 30 --samples 7 \
  --out ./out/cut --qa-json ./out/cut/qa.json
```

`--pass timeline` は各フレームに PNG を 1 枚出力します。30 fps では `timeline_0239.png` が Beauty、`timeline_0240.png` が Clay です。30 秒のプリセットは `--fps` に合わせて `[8, 13)` 秒と `[21, 25)` 秒を Clay にします。30 fps では 240～389 と 630～749 が Clay、0～899 の残りが Beauty です。範囲外のフレームは指定できません。

複数フレームを指定すると、レポート名にフレーム番号が付きます。この例の `--qa-json ./out/cut/qa.json` は `qa_0239.json` と `qa_0240.json` を生成します。各レポートは内部で計算した両パスを対象とします。OpenCV 用に両方の PNG を保存する場合は `--pass both` を使います。

### 布のシミュレーション

```bash
RAYON_NUM_THREADS=2 cargo run --release --example cloth_drape -- 64 60 ./out/cloth
```

絹、麻、羊毛、濡れた綿の正方形の布を、風の中で球の上に 60 フレームかけて落とします。1 フレームあたりの時間の中央値と最短値、状態のハッシュを表示し、布ごとに OBJ メッシュを書き出します。ハッシュはスレッド数を変えても同じです。引数は 1 辺の頂点数、フレーム数、出力先（省略可）です。組み込みシーンではまだ布を描画しません。

v0.1.2 の Linux 仮想マシンでは、64×64 頂点の布の計算時間は 1 フレームあたり中央値で 3.3～3.5 ms でした（16 サブステップ、風のノイズ計算を含む）。65,536 頂点以上の布は Rayon のワーカーで計算します。8 vCPU でロードアベレージが 20 前後のとき、256×256 頂点の中央値は 1 スレッドで 54～79 ms、4 スレッドで 33～148 ms でした。最短のフレームはそれぞれ 46 ms と 26 ms です。各サブステップに 3 回ある短い並列処理が最も遅いワーカーを待つため、混雑したマシンでは大きな布も 1 スレッドで実行してください。

### 衝突を保存して好きなステップを描く

```bash
cargo run --release --example impact_take
cargo run --release --example impact_take -- bake out/impact
cargo run --release --example impact_take -- render out/impact 60 48 56
```

2 つのブロックが空中でぶつかります。衝突の計算は 1 回だけで、1/240 秒のステップごとに姿勢と接触を 1 つのファイルに保存します。どのステップも、そのファイルだけから任意の順で描けます。引数を省くと、最初の接触の前後のフレームを後ろから順に `out/impact_take` へ描きます。保存したファイルは描画専用です。シミュレーションを続けるには、最初から計算し直してください。保存して描き直すという考え方は [Physika](https://github.com/voyager-so/physika) に着想を得ています。Physika のコードは含んでいません。

### 糸のシミュレーション

```bash
RAYON_NUM_THREADS=2 cargo run --release --example thread_curtain -- 200 45 ./out/threads 960 540 4
```

羊毛、絹、綿、ナイロンの糸と髪の毛を横棒から吊るし、風で球に吹きつけます。同じ風でも、髪の毛は毛糸よりずっと大きくなびきます。繊維ごとに 1 フレームあたりの時間の中央値と最短値、状態のハッシュを表示します。ハッシュはスレッド数を変えても同じです。出力先を指定すると、最後のフレームを Beauty と Clay に描画して QA JSON も書き出し、見えない種類の繊維があれば失敗します。1 画素より細い繊維は 1 画素の太さで描きます。引数は糸の総数、フレーム数、出力先（省略可）、幅、高さ、1 画素あたりのサンプル数です。組み込みシーンではまだ糸を使いません。

v0.1.2 の Linux 仮想マシンでは、49 頂点の糸 2,000 本を 1 フレーム進める時間の中央値は、1 スレッドで 43～49 ms、2 スレッドで 26～43 ms、4 スレッドで 12～34 ms でした（16 サブステップ、風のノイズ計算を含む。繊維とスレッド数ごとに 3 回計測）。最短のフレームは順に 42 ms、21 ms、11 ms です。状態のハッシュ、PNG、QA JSON は 1、2、4 スレッドで一致しました。

### 皮膚のシェーディング

```bash
RAYON_NUM_THREADS=2 cargo run --release --example skin_fingers -- 960 540 4 ./out/skin
```

4 本の指に横から光を当て、Beauty と Clay を描画します。明るい肌、紅潮した肌、中間の肌、濃い肌の色は、メラニンと血液の量だけから決まります。赤い光は明暗境界を越えてにじみ、指の間の薄い水かきを透過します。引数は幅、高さ、1 画素あたりのサンプル数、出力先（省略可）で、出力先には両方の PNG と QA JSON を保存します。空の画像どうしも 0 px で一致してしまうため、QA レポートを表示したうえで、皮膚が 1 画素も写っていなければ失敗として終了します。組み込みシーンではまだ皮膚を使いません。

v0.1.2 の Linux 仮想マシンでは、テーブルの計算は皮膚 1 種類あたり約 5 ms でした。640×360、1 サンプルの描画時間は、他の処理で混雑した状態での 5 回の中央値が 1 スレッド 442 ms、2 スレッド 206 ms、4 スレッド 126 ms、最短がそれぞれ 225 ms、114 ms、71 ms です。PNG はバイト単位で一致しました。

### 成人アバターに二次的な揺れを加える

```bash
cargo test --locked --features adult-motion --lib soft_tissue
```

cargo の feature `adult-motion`（既定では無効）は、[NatuPy](https://github.com/mino-minomushi/NatuPy) のケース `400_bra` を Rust に移植した `soft_tissue::SwayModel` を追加します。**成人のアバター専用**で、呼び出し側が成人であることを確認する必要があります。医学的な正確さや衣類の性能は保証しません。上のコマンドはこのモデルのテストを実行します。自分のクレートで使う場合は `cargo add symplect3d --git https://github.com/tuzuminami/symplect3d --tag v0.5.0 --features adult-motion` を実行してください。

### 肌を流れる液体

```bash
RAYON_NUM_THREADS=2 cargo run --release --example shower_film -- 30 960 540 4 ./out/film
```

後ろへ 20 度傾けた凹凸のある肌 3 枚に、水、粘液、シャンプーを同じ量だけ 2 本の筋で注ぎます。1 秒後、水は薄い膜になってほとんど流れ落ち、粘液とシャンプーは厚い塊のままゆっくり下がり続けます。液体ごとに 1 フレームあたりの計算時間の中央値と最短、残った体積、状態のハッシュを表示します。ハッシュはスレッド数によって変わってはなりません。最後のフレームを Beauty と Clay に描画して QA レポートを表示し、3 枚のどれかが写っていなければ失敗として終了します。引数はフレーム数、幅、高さ、1 画素あたりのサンプル数、出力先（省略可）で、出力先には両方の PNG と QA JSON を保存します。組み込みシーンではまだ液膜を使いません。

8 vCPU に対してロードアベレージが 15 前後だった v0.1.2 の Linux 仮想マシンでは、72×144 セルを 1 フレーム進める時間の中央値は、水が 1 スレッドで 38 ms、2 スレッドで 28 ms、4 スレッドで 24 ms、粘液とシャンプーが同じ順に 159～169 ms、100～116 ms、91～93 ms でした（各 24 フレーム）。最短のフレームは 1 スレッドで水 30 ms、厚い液体 87 ms、4 スレッドで 16 ms と 48 ms です。セルが 0.5 mm の場合、サブステップは 1 フレームあたり水で約 230 回、厚い液体で約 700 回でした。状態のハッシュ、PNG、QA JSON は 1、2、4 スレッドで一致しました。

### 台風に舞う葉

```bash
RAYON_NUM_THREADS=2 cargo run --release --example typhoon_leaves -- 600 30 ./out/leaves 960 540 4
```

突風を伴う風速 18 m/s の風で、カエデ、クスノキ、竹の葉を柱のわきへ吹き飛ばします。種類ごとに 1 フレームあたりの計算時間の中央値と最短、状態のハッシュを表示します。ハッシュはスレッド数によって変わってはなりません。出力先を指定すると、最後のフレームを Beauty と Clay に描画して QA JSON も保存し、葉が 1 画素も写っていなければ失敗として終了します。引数は葉の総数、フレーム数、出力先（省略可）、幅、高さ、1 画素あたりのサンプル数です。組み込みシーンではまだ葉を使いません。

v0.1.2 の Linux 仮想マシンでは、1 万枚の葉を 1 フレーム進めるのに、スレッド数によらず CPU 時間で約 27 ms かかりました（64 サブステップ、風のノイズ計算を含む）。既定の 16 サブステップでは約 9 ms でした。最短のフレームは 1 スレッドで 12.7 ms、2 スレッドで 12.3 ms、4 スレッドで 3.5 ms です。8 vCPU に対してロードアベレージが 11 前後と混雑していたため、スレッド数ごとに 9 回測った中央値は 1 スレッドで 21～35 ms、2 スレッドで 24～36 ms、4 スレッドで 7～25 ms と大きくばらつきました。状態のハッシュ、PNG、QA JSON はどのスレッド数でも一致しました。

### ししおどしの動きと打音

```bash
RAYON_NUM_THREADS=2 cargo run --release --example shishi_odoshi -- 20 640 360 1 ./out/garden
```

毎秒 0.1 L の水を受けた竹筒が傾き、水鉢に水をこぼしてから、戻る勢いで石を打ちます。引数は順に秒数（整数）、幅、高さ、ピクセルあたりのサンプル数、省略可能な出力先です。最初の衝突まで見るには 7 秒以上、戻って石を打つ音を聞くには 8 秒以上を指定してください。流出量が最大の瞬間を描画し、`beauty.png`、`clay.png`、`qa.json`、`knock.wav` を保存します。衝突が一度もない場合、画面に映らない材質がある場合、または QA に不合格の場合はエラーになります。

このコマンドでの状態のハッシュは `e96d8358d1f493f5`、モノラル音声のハッシュは `b30837ca51bfc773` でした。1、2、4 スレッドで 4 ファイルすべてがバイト単位で一致しました。この環境で各 3 回実行した中央値は、20 秒分の運動の計算に 22.4～22.5 ms、ハッシュ計算を含む音声合成に 14.2～14.6 ms、描画にスレッド数順で 1544.3、791.9、392.1 ms でした。

### 水平線まで水面を描く

```bash
cargo run --release --example open_sea -- 1 1280 720 8 ./out/sea
cargo run --release --example open_water -- 1 1280 720 8 ./out/water
```

`open_sea` は、FFT で作るさまざまな長さの波 `Sea` を、`HeightMap` を使って水平線まで描きます。`open_water` は、3 つの波からなる軽量な `WaveField` を同じ方法で描きます。引数はフレーム数、幅、高さ、画素あたりのサンプル数、出力先（省略可）です。どちらも処理時間と形状ハッシュを表示します。ハッシュはスレッド数で変わりません。

### 澄んだ水をのぞく

```bash
cargo run --release --example clear_water -- 1280 720 16 ./out/clear
```

岩と 2 本の杭が、波立つ澄んだ水の下にあり、水は砂の土手へ浅くなっていきます。底には光の模様が映ります。波の形を確かめられるように Clay では水面を不透明な灰色で描き、出力先には水の奥を Clay で描いた `clay_behind.png` も保存します。引数は幅、高さ、サンプル数、出力先（省略可）です。

### 潮だまりに波を打ち込む

```bash
cargo run --release --example rock_pool -- --width 960 --height 540 --start 0 --frames 8 --fps 3 --diagnostics --out ./out/rock_pool
```

波が岩の潮だまりの縁に当たってしぶきを上げ、切れ目から流れ込み、引きながら泡、気泡、濡れた岩を残します。すべてを 1 つの `shore::Whitewater` が動かします。泡の起伏としぶきの粒は Beauty と Clay が共有する形状で、泡の白さ、水中の気泡、濡れは Beauty の陰影だけを変えます。このコマンドは 1/3 秒おきの 8 時点について `beauty_NNNN.png`、`clay_NNNN.png`、`qa_NNNN.json` を書き出します。`--diagnostics` を付けると、`particles_NNNN.png`（気泡は青、泡は黄、しぶきは赤）と `wetness_NNNN.png`（乾いた岩は橙、濡れた岩は青）も書き出します。この 2 つは Beauty と Clay の組にも QA にも含まれません。既存のファイルは置き換えますが、出力先がシンボリックリンクか、書き込めないファイルならエラーになります。Unix では、ハードリンクと、所有者やグループが異なるファイルもエラーになります。オプションを省くと 640×360 を 1 フレーム描きます。フレームレートは 60 の約数にしてください。波は数式で与えたもので、流体計算ではありません。

### 地面に雲を置く

```bash
cargo run --release --example ground_cloud -- 1280 720 8 ./out/cloud
```

輪、柱、球のまわりに雲が横たわります。物体は雲に影を落とし、雲は自分自身と地面に影を落とします。引数は幅、高さ、サンプル数、出力先（省略可）、レイを進める刻み（m）、最初の一歩の終わり方（`spread`、`same`、`plain`）です。

### 斜面に粉の雲を流す

```bash
cargo run --release --example powder_slope -- ./out/powder
```

30 度の斜面で放した重い粉の雲を、体積を保つ空気のソルバー `FluidGrid` で運びます。`powder_slope.png` は 4 つの時刻を、斜面に沿った断面と、上から見た厚みの組で示します。引数は出力先、3 方向のセル数、ステップ数です。1 ステップの時間、量、状態のハッシュを表示します。

### 斜面に岩を転がす

```bash
cargo run --release --example rolling_rocks -- 120 120 1 1280 720 ./out/rocks
```

大きさの違う岩が斜面を転がり、ぶつかり合って止まる様子を `RigidWorld` で解きます。引数は最初と最後のフレーム、間隔、幅、高さ、出力先です。30 fps の連番のうち指定したフレームの Beauty と Clay を PNG に書き、スレッド数に依存しないハッシュを表示します。

### 動くものをぶれさせる

```bash
cargo run --release --example motion_blur -- ./out/blur
```

風に流れる円板と回る車輪を、180 度のシャッターで撮ります。画素の各サンプルが別々の瞬間を写し、各方式が等間隔の 64 瞬間からどれだけ離れているかを表示します。`motion_blur.png` は、ぶれなし、レイごとのでたらめな時刻、サンプルごとの瞬間（4 サンプルと 16 サンプル）を比べます。

### 水平線をかすませる

```bash
cargo run --release --example horizon_haze -- 1280 720 ./out/haze
```

水平線まで続く灰色の平面を、既定のかすみと、地面が空の色につながる `AerialPerspective::horizon` の 2 通りで描きます。水平線付近の行の色を表示し、後者に 1 階調以上の段差が残ると失敗します。

### 何万個もの岩を置く

```bash
cargo run --release --example boulder_field -- 1280 720 16 ./out/boulders
```

数種類の岩の網を斜面の 44,000 か所に置き、2 段の `Bvh` で各光線が当たる三角形を探します。Beauty、Clay、QA レポートを書き出し、構築と描画の時間を表示します。

### 垂れた布をなめらかに描く

```bash
cargo run --release --example smooth_cloth -- 4 1280 720 ./out/smooth
```

絹の正方形を球に落とします。引数は細分の倍率、幅、高さ、出力先です。倍率 0 はシミュレーションの三角形をそのまま描き、影の輪郭がぎざぎざになります。それ以外の倍率では `Cloth::refined_mesh` の細かい網を描きます。

### 泡を壁に滑らせる

```bash
cargo run --release --example lather -- 1 1280 720 16 ./out/lather
cargo run --release --example lather -- bubble 1280 720 16 ./out/bubble
```

`Lather` で解いた泡の山が、濡れたタイルの壁を滑り落ちます。引数はフレーム数、幅、高さ、画素あたりのサンプル数、出力先です。`bubble` を指定すると石けん玉を 1 つ描き、`bench` を指定すると 1、2、4、10 スレッドでの状態ハッシュを表示します。

### 2 フレーム間の動きを追う

```bash
cargo run --release --example moving_shapes -- ./out/moving
```

剛体とカメラが動きます。2 枚のフレームとその間の動きに加え、模様を 3 画素ずらした次フレームの絵を書き出します。診断で見つけるための不具合です。予測した位置の誤差も表示します。

CLI でも動きを書き出せます。次のコマンドは、電柱のシーンのフレーム 1 と 2 を、前方向と後方向の動き、有効性のマスクと一緒に描きます。`--motion-background` を付けると、空、雲、水にも動きが付きます。各オプションの意味は [CLI リファレンス](#cli-リファレンス)で説明しています。

```bash
./target/release/symplect3d render --scene sunset_pole_clouds --pass beauty \
  --width 640 --height 360 --frame 1 --frames 2 --fps 30 --samples 1 \
  --out ./out/motion --motion ./out/motion/m.flo \
  --motion-background --motion-backward --motion-masks
```

### 水風船のシミュレーション

```bash
cargo run --release --example water_balloon -- --scene burst 960 540 4 out/balloon
cargo run --release --example water_balloon -- --bench
```

`balloon::Balloon` は、体積が変わらない水を包んだゴムの閉じた膜です。`--scene` で `squash`（既定）、`rebound`、`burst` を選びます。`--frames N` は 1/240 秒間隔の連番画像を書き出します。画像は出力先を指定したときだけ書き出します。`--bench` は、642 頂点と 2,562 頂点で、ソルバーだけが 1/30 秒ぶんを進めるのにかかる時間（ミリ秒）を表示します。

### ナメクジを這わせる

```bash
cargo run --release --example garden_slug -- 1 960 540 4 out/slug
```

`slug::Slug` は、足の筋肉の収縮波で粘液の上を這い、`film::Film` のつやのある跡を残します。引数は `[FRAMES] [WIDTH] [HEIGHT] [SAMPLES] [PNG_DIR]` です。速度と状態のハッシュを表示します。ハッシュは `RAYON_NUM_THREADS` に依存しません。

### 液を滴らせて糸を引く

```bash
cargo run --release --example liquid_threads -- 960 540 4 out/threads
```

ガラス棒の平らな端から水が滴り、離れていく 2 本の棒の間では粘りと弾性のある液が糸を引きます（`drip::Drip`）。5 番目の引数に `8` を指定すると、一瞬の画像の代わりに短いスローモーションの連番を描きます。落ちた滴は石に届いた所で取り除き、しぶきは計算しません。

### 縄をよる

```bash
cargo run --release --example twisted_rope -- out/rope
cargo run --release --example twisted_rope -- bench
```

19 本の繊維をよった縄を丸棒に掛け、近くから描きます。`rope` と `Strands::step_with_contacts` が、摩擦を伴う接触で糸どうしを重ならないように保ちます。`bench` を指定すると、ぶら下がる糸の束を 1 ステップ進める時間の中央値を、接触なしと接触ありで表示します。

### 落ち葉を降らせる

```bash
cargo run --release --example autumn_leaves -- 420 60 out/leaves
```

葉が触れ合いながら積もり、低い太陽を背にさらに葉が落ちます。輪郭、葉脈、透け方は `foliage` が与えます。引数は `[LEAVES] [FRAMES] [PNG_DIR] [WIDTH] [HEIGHT] [SAMPLES]` です。1 フレームの時間と、状態の生の値のハッシュを表示します。

### レンズを通して見る

```bash
cargo run --release --example lens_and_light
```

夜のガラス玉とランプを、薄肉レンズなしとありで 1 回ずつ追跡します。トーンカーブ、ブルーム（`post`）、8 ビットを超えるファイル（`hdr`）は、すべてこの 2 回の線形の放射輝度から作ります。既定は 1280×720、64 サンプルで、`out/lens_and_light` に書き出します。

### 保存した状態から描く

```bash
cargo run --release --example saved_states -- simulate 60
cargo run --release --example saved_states -- render --frame 45 --out out/from_state
```

落ちる絹の布を一度だけ計算し、各フレームの状態をファイルに残します。保存先は `out/states`、または `SAVED_STATES` で指定したフォルダーです。各フレームは自分のファイルから、どの順番でも、どのマシンでも描けます。[複数のマシンで 1 本の連番を描く](distributed-rendering.md)（英語）では、`scripts/farm.py` でこれを行います。

### GPU でのカーネル実行

```bash
cargo run --release --features wgpu -- info
RAYON_NUM_THREADS=2 cargo run --release --features wgpu --example gpu_particles -- 100000 30
```

cargo の feature `wgpu` を有効にすると、Vulkan、Metal、DirectX 12、OpenGL ES を通じて GPU で計算できます。既定では無効なので、通常のビルドは小さいままで、グラフィックスドライバも不要です。この例は、突風の中の雪を CPU で進めた後、同じ計算を GPU で 2 回行います。1 回目はネイティブの `f32` 演算、2 回目は整数演算だけを使います。それぞれの 1 ステップあたりの所要時間と状態のハッシュを表示し、1 ビットでも違えば失敗します。引数は粒子数とステップ数です。GPU で画像を描く方法は次の節で説明します。

GPU がない環境では、ソフトウェアドライバ（Debian や Ubuntu では `mesa-vulkan-drivers`）を導入し、3 番目の引数に `any` を指定します。Vulkan での 1 スレッドの検証は次のコマンドで再現できます。

```bash
WGPU_BACKEND=vulkan LP_NUM_THREADS=1 RAYON_NUM_THREADS=1 \
  cargo run --release --features wgpu --example gpu_particles -- 20000 20 any
```

20,000 粒子を 20 ステップ進めた結果、CPU と Mesa 25.0.7 のソフトウェアドライバ 2 種で、1、2、4 スレッドのいずれも、またどちらの演算方式でも、状態のハッシュは `bc81b0a03c94d436` でした。この例では、位置と速度の各ビットを 0 の符号まで比較します。1 スレッドでの 1 ステップあたりの経過時間の中央値は、Rust が 3.43 ms（10 回）でした。両ドライバの値は次のとおりです（各 5 回、転送を含む）。

| ドライバ | ネイティブの `f32` | 整数演算のみ |
| --- | --- | --- |
| lavapipe (Vulkan) | 3.79 ms | 13.43 ms |
| llvmpipe (OpenGL) | 3.51 ms | 13.53 ms |

両ドライバとも CPU 上で動作し、自ら演算を融合したり並べ替えたりはしません。Apple M3 Pro の GPU では、Metal でその両方が起こります。WGSL の演算子だけで書いた `a * b + c` は、50,000 組の入力のうち 8,703 組で CPU と異なり、いずれも積和を融合した演算の結果と一致しました。`gpu::NATIVE` の演算では、すべての組が CPU と一致しました。この例の結果も、どちらの演算方式でも CPU とビット単位で一致しました。1 ステップあたりの時間は次のとおりです（転送を含む。10 回の中央値 / 最小値、他の処理も動作中）。

| 粒子数 × ステップ数 | CPU | ネイティブの `f32` | 整数演算のみ |
| --- | --- | --- | --- |
| 20,000 × 20 | 2.37 / 1.41 ms（1 スレッド） | 0.27 / 0.26 ms | 0.42 / 0.41 ms |
| 100,000 × 30 | 4.90 / 3.55 ms（2 スレッド） | 0.47 / 0.45 ms | 1.25 / 1.25 ms |
| 1,000,000 × 30 | 21.42 / 17.07 ms（11 スレッド） | 3.76 / 3.71 ms | 11.40 / 11.37 ms |

他社の GPU は未検証です。

`ParticleField::step` は時刻で決まる突風の成分を 1 ステップに 1 回だけ計算し、全粒子で共有します。20,000 粒子を 40 ステップ進めたとき、粒子ごとに計算する場合と比べて、1、2、4 スレッドで CPU 時間の中央値が 7.5～8.9% 減りました（各スレッド数で両ビルドを交互に 7 回ずつ実行）。経過時間はホストの負荷によってばらつきます。

### 組み込みシーンの GPU プレビュー

```bash
cargo build --release --features wgpu
./target/release/symplect3d render --gpu --scene shore --width 1920 --height 1080 --samples 4 --out ./out/preview
./target/release/symplect3d parity --json ./out/parity.json
```

`render --gpu` は、2 つの組み込みシーンをハードウェア GPU で描きます。ウィンドウは不要です。基準は引き続き CPU の画像です。GPU の画像は CPU の画像に近いものの、バイト単位では一致せず、GPU やドライバによっても変わることがあります。光、カメラ、時刻を試す用途に使い、最終フレームは `--gpu` なしで描いてください。ハードウェア GPU が見つからなければ失敗し、CPU には切り替わりません。`--gpu-allow-software` を付けると、lavapipe のように CPU 上で動くドライバも使えます。これはテスト用で、速くはなりません。GPU で使えるサンプル数は 1 画素あたり 4096 までです。それを超えると、描画やファイルの書き込みを始める前にエラーになります。macOS と Google Colab での準備は、[GPU 検証の手引き](gpu-verification.ja.md)にあります。

`parity` は同じフレームを両方で描き、所要時間を表示して、画像、面 ID、奥行きを比べます。計測対象の回も含め、すべての回の画像を比べ、1 回でも次のいずれかに当てはまると終了コード `1` で失敗します。画像の PSNR が 50 dB 未満、SSIM が 0.99 未満、差が 2 階調を超える画素が 0.1% を超える、または別の面が写る画素と奥行きが 1% を超えて違う画素が合わせて 0.1% を超える場合です。表示する値は、最初に失敗した回のものです。失敗がなければ最初の回の値を表示します。チャンネル差の最大値は表示するだけで、上限はありません。縁をかすめる光線は一方で当たり、他方で外れることがあり、少数の画素だけが大きく変わるためです。

Apple M3 Pro（Metal）でのフレーム 0 の所要時間です（CPU 11 スレッド / GPU、中央値、ミリ秒。10 回、4K は 5 回。Beauty と Clay の合計で、ファイルの書き出しは含みません）。

| サイズ、サンプル数 | `sunset_pole_clouds` | `snow_shore_macro` |
| --- | --- | --- |
| 640×360, 1 | 8.1 / 9.7 | 21.4 / 11.4 |
| 1920×1080, 1 | 62.3 / 39.4 | 168.4 / 61.0 |
| 1920×1080, 4 | 214.2 / 98.6 | 656.8 / 165.3 |
| 3840×2160, 4 | 841.0 / 385.3 | 2651.8 / 638.3 |

640×360、1 サンプルの夕焼けのシーンでは、GPU のほうが遅くなります。測定中は他のプログラムも動いていました。プロセスの最初のフレームでは、シェーダーのコンパイル時間も加わります。この 8 通りの比較では、PSNR は 70.6 dB 以上、SSIM は 0.99998 以上、差が 2 階調を超える画素は 0.0005% 以下、別の面が写った画素は 2 個以下でした。チャンネル差の最大値は 165 です。Vulkan、DirectX 12、OpenGL ES と他社の GPU での描画は未検証です。

### 自然環境音の合成とプレビュー動画の作成

音声コマンドは上記の風音を再現します。任意の動画作成例では 90 フレームをレンダリングし、3 秒の HEVC プレビューを作ります。4K の場合はレンダリング時に `--width 3840 --height 2160` を指定します。`-vf` の行は BT.709 に変換してタグを付けます。省略すると HD や 4K のプレーヤーで色がずれます。

```bash
./target/release/symplect3d audio --scene sunset_pole_clouds \
  --duration 3.0 --out ./out/pole_wind.wav
```

`--profile balanced` は、小さなスピーカー向けに 200 Hz 未満のエネルギーを減らして同じシーンの音を作ります。既定の `legacy` は v0.3.0 と同じ音です。

```bash
./target/release/symplect3d audio --scene sunset_pole_clouds \
  --profile balanced --duration 3.0 --out ./out/pole_wind_balanced.wav
```

次の 2 つのプロファイルは、シーンを指定しない独立した場所の音です。葉に降りる湿った雪と、岩場に寄せる穏やかな波を近くで聞いた音を作ります。

```bash
./target/release/symplect3d audio --profile asmr-snow --duration 30 --out ./out/snow.wav
./target/release/symplect3d audio --profile asmr-surf --duration 30 --out ./out/surf.wav
```

```bash
RAYON_NUM_THREADS=2 ./target/release/symplect3d render \
  --scene pole --pass beauty --width 320 --height 180 \
  --frame 0 --frames 90 --fps 30 --samples 1 --out ./out/clip

ffmpeg -n -threads 2 -filter_threads 2 -framerate 30 -i ./out/clip/beauty_%04d.png -i ./out/pole_wind.wav \
  -vf "scale=out_color_matrix=bt709:out_range=tv,setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709" \
  -c:v libx265 -x265-params pools=2:frame-threads=1 \
  -crf 18 -pix_fmt yuv420p10le -tag:v hvc1 \
  -c:a aac -b:a 192k -movflags +faststart ./out/preview.mp4
```

### CLI リファレンス

| コマンド | オプション | 出力 |
| --- | --- | --- |
| `info` | `--json` | バージョン、バックエンド、スレッド数、CUDA の要否。feature `wgpu` が有効なら GPU アダプタも表示。JSON にはビルド、CPU、メモリも含む |
| `list-scenes` | — | シーン名と説明 |
| `render` | `--scene`, `--pass`, `--width`, `--height`, `--region`, `--frame`, `--frames`, `--fps`, `--samples`, `--shutter`, `--out`, `--qa-json`, `--motion`, `--motion-background`, `--motion-backward`, `--motion-masks`, `--threads`, `--progress`, `--proof`, `--gpu`, `--gpu-allow-software` | PNG 連番、任意の QA レポート、動き、証明ファイル |
| `verify` | `<proof.json>`, `--threads`, `--max-work` | ファイルごとに 1 行、証明とビット単位で一致するかを表示 |
| `audio` | `--scene`, `--duration`, `--profile`, `--out` | 48 kHz / 24-bit / stereo WAV |
| `benchmark` | `--width`, `--height`, `--runs`, `--threads`, `--estimate`, `--json` | このコンピューターでの描画時間と、予定しているフレームの見積もり |
| `autotune` | `--width`, `--height`, `--runs`, `--json` | スレッド数の目安。設定は変えない |
| `parity` | `--scene`, `--width`, `--height`, `--frame`, `--samples`, `--runs`, `--threads`, `--json`, `--gpu-allow-software` | 同じフレームの CPU と GPU の所要時間と、画像の差。feature `wgpu` が必要 |

- `--scene` は `sunset_pole_clouds`（`pole`、既定）と `snow_shore_macro`（`shore`）に対応します。`--pass` は `beauty`、`clay`、`both`（既定）、`split`、`timeline` から選びます。
- 幅、高さ、フレーム数、fps、サンプル数には正の整数を指定します。上限は各辺 32,768 px、1 フレーム 67,108,864 画素、1 画素 16,777,216 サンプルです。フレーム番号は 0 始まりで、`u32` の範囲内に収めます。
- `--region X,Y,W,H` は、フレームのうちその部分だけを描きます。画素は全体を描いたときと同じビットになり、レポートと `geometry_hash` はその領域のものです。
- `--shutter` には、180（半フレーム）のように 360 を割り切る角度を指定します。画素の各サンプルが別々の瞬間を写します。サンプル数が 1 だと、ぶれは出ません。動く形は、多くてもサンプル数と同じ枚数の鮮明な像になり、カメラは静止したままで、すべての瞬間をまとめて準備します。
- `--gpu` は GPU で描きます。feature `wgpu` が必要です。すべての `--pass` と、`--region`、`--shutter`、`--qa-json` に対応し、サンプル数は 4,096 までです。動きのファイルは引き続き CPU で計算します。この feature がないビルドでは、`--gpu` と `parity` は終了コード `2` で終わり、ビルド方法を表示します。`--proof` とは併用できず、指定すると終了コード `2` で終わります。証明は CPU が出力するバイト列を記録するためです。
- `--motion <path.flo>` は、各画素の次フレームまでの動きを Middlebury 形式の `.flo` ファイルに書き出し、`_mask.png`（0 不明、64 画面外、128 隠れる、255 見える）と `_ids.png`（面 ID）を添えます。複数フレームでは各ファイル名にフレーム番号が付きます。水面と空には、`--motion-background` を指定しないかぎり動きがありません。
- `--motion` に追加できるオプションは 3 つです。`--motion` だけで書き出すファイルは変わりません。ただし `--motion-background` は、不明だった画素を埋めます。`--motion-background` は空、雲、水面に動きを与えます。これは近似です。雲は平均の奥行きにある 1 点として動き、水面はさざ波とともに流れながら波で上下します。`--motion-backward` は前のフレームへの動きを `_back.flo` と `_back_mask.png` に追加します。フレーム 0 ではすべて不明です。`--motion-masks` は `_validity.png`（後ろ向きの動きがあれば `_back_validity.png` も）を追加します。255 は安全にワープできる、192 はいずれかのフレームで物体の縁にある、128 は隠れる、64 は画面外、0 は不明です。ワープした絵を比べるときは、255 の画素だけを使います。
- `--profile` は `legacy`（既定、v0.3.0 の音）か `balanced` です。legacy の音はエネルギーの大半が 200 Hz 未満にあり、小さなスピーカーでは再生できません。`balanced` は低いうなりを弱め、風の強まりや波に合わせて変化する流れの音と高い擦過音を加えます。30 秒の音声で 200 Hz 未満のエネルギーの割合は、風が 81% から 31% に、波が 88% から 16% に下がります。`asmr-snow` と `asmr-surf` は近くで聞く静かな場所の音で、`--scene` とは併用できません。200 Hz 未満のエネルギーの割合は 0.3% 未満です。録音ではなく、モデルによる合成音です。
- `--duration` は正の有限値で、丸めた結果がステレオ 1 サンプルフレーム以上かつ 32 ビット RIFF の容量内である必要があります。既定値は `--help`、バージョンは `--version` で確認できます。
- `--threads` は `render` の作業スレッド数です。出力ファイルはスレッド数に依存しません。`--progress` は 1 フレームごとに JSON 1 行を標準エラーに出します。どのコマンドも、コマンド名の後に `--errors json` を付けると、エラーを固定のコードを持つ JSON 1 行で標準エラーに出します。
- `render --proof`（または `--proof <path.json>`）は、最後のフレームのあとに証明ファイル（既定は `<out>/proof.json`）を書き出します。内容は、スキーマの版、ビルドのバージョンと git コミット、設定、スレッド数、各フレームの QA、すべての出力ファイルのサイズと SHA-256 です。出力はすべて証明ファイルのディレクトリ以下に置き、フレーム数は 10,000 以内にします。満たさない場合は、何も書き込まずに終了コード `2` で停止します。証明ファイル内のパスは相対パスなので、ディレクトリごと移動や共有ができます。証明ファイルから出力までの間のディレクトリ名はパスに含まれるため、証明ファイルは出力の隣に置くか、共有する前に名前を確認してください。レンダラーはシードを受け付けないため、`rng.user_seed` は null です。ファイルごとの `data_origin` は `computed` で、`--motion-background` が埋める動きのファイルは `computed_approximate` です。該当するファイルが 1 つでもあれば、証明全体の `data_origin` も `computed_approximate` になります。
- `verify <proof.json>` は、記録された設定を一時ディレクトリでもう一度レンダリングします。`--threads` を指定しないかぎり記録されたスレッド数を使うため、時間はレンダリングと同程度かかります。ファイルごとに `ok` または `FAIL` を表示し、証明ファイルの隣にあるファイル、再レンダリングの結果、証明の 3 つがビット単位で一致した場合にだけ終了コード `0` になります。証明ファイルのディレクトリの外を指すパスや、シンボリックリンクを通るパスは、レンダリングを始める前に失敗します。証明の記載と一致しないファイルがある場合も同様です。また、2^34 ピクセルサンプル（region のピクセル数 × サンプル数 × フレーム数。1920×1080、16 サンプルで約 500 フレーム）を超える証明は、`--max-work` でその量を許可しないかぎりレンダリングせず、終了コード `2` で停止します。`--shutter` を指定した場合は、サンプルごとにシーンのフレームを準備し、その画像ができるまでメモリに保持します。そのため、1 サンプルにつき 256 ピクセル分を加算し、合計は 1 ピクセルあたりのサンプル数の 2^18 倍を下限とします。既定の上限では 65,536 サンプルまでです。一時ディレクトリに置くのは 1 フレーム分だけです。実行を中断すると、システムの一時ディレクトリに `symplect3d-verify-*` ディレクトリが残ります。`--errors json` のコードは `verify_failed` または `invalid_proof` です。
- 証明ファイルに署名はありません。示せるのは、検証に使うビルドでこれらの設定からこれらのファイルが得られることで、誰が作ったかは示せません。サンプル数 1 での `--shutter` のように出力を変えない設定は、書き換えてもファイルが一致します。ビルドの情報で比較するのはバージョンと git コミットだけで、違っていても注記を表示するだけです。PNG のバイト列は `Cargo.lock` の依存バージョンに左右されるため、別のリリースでは古い証明を検証できないことがあります。音声とライブラリからのレンダリングには証明ファイルがありません。`proof.json` の改行コードを変換すると、封印のハッシュが一致しなくなります。
- 終了コードは成功が `0`、レンダリング・QA・検証・入出力の失敗が `1`、引数の誤りが `2` です。`| head` などで標準出力が先に閉じても、レンダリングは最後まで続きます。
- PNG、レポート、WAV は、書き込みが完了した時点で指定の名前になります。失敗や中断があっても不完全なファイルは残らず、以前のファイルがあればそのまま残ります。書き終えたファイルの名前を変更できない場合は失敗となり、新しい内容を持つ隠しファイル `.symplect3d-*.tmp` の名前をエラーに表示します。プロセスを強制終了した場合も、このファイルが残ることがあります。出力先を使う処理がないことを確認してから削除してください。出力名にはこの形式の名前を使わないでください。`render` は、2 つの出力がシンボリックリンク、または Linux と macOS ではハードリンクにより同じファイルになる場合と、出力先を確認できない場合に停止します。
- 既存ファイルを置き換えるとき、権限ビットは引き継がれますが、ACL（アクセス制御リスト）と拡張属性は引き継がれません。Linux では、ACL で特定のユーザーだけに公開していたファイルが、グループ全体から読めるようになります。この制限は、新しいファイルに引き継がれるディレクトリのデフォルト ACL で設定してください。リンク、デバイス、ハードリンクが複数あるファイル、所有者やグループが新規ファイルと異なるファイル、読み取り専用ディレクトリ内など隣に新しいファイルを作れないファイルには直接書き込みます。この場合は、中断すると不完全な内容が残ることがあります。

### Rust ライブラリとしての利用例

```bash
cargo add symplect3d --git https://github.com/tuzuminami/symplect3d --tag v0.5.0
```

Cargo は依存クレートの release プロファイルを無視します。上記の速度を得るには、利用する側のワークスペースの `[profile.release]` に `codegen-units = 1` と `lto = "fat"` を設定してください。出力はこの設定に左右されません。

```rust,no_run
use symplect3d::backend::CpuRayonBackend;
use symplect3d::qa::QaReport;
use symplect3d::render::{try_render_dual, RenderConfig};
use symplect3d::scenes::SunsetPoleCloudsScene;

fn main() -> std::io::Result<()> {
    let scene = SunsetPoleCloudsScene::new();
    let cfg = RenderConfig { width: 640, height: 360, frame: 0, fps: 30, samples: 1 };
    let pair = try_render_dual(&scene, &CpuRayonBackend::new(), cfg)?;
    let qa = QaReport::evaluate("sunset_pole_clouds", cfg.frame, &pair);
    assert!(qa.pass && qa.geometry_parity_mismatch_px == 0 && qa.clay_max_chroma_diff == 0);

    std::fs::create_dir_all("out/example")?;
    pair.beauty.save_png("out/example/beauty.png")?;
    pair.clay.save_png("out/example/clay.png")?;
    qa.save_json("out/example/qa.json")
}
```

独自の形状を描くには `render::Scene` を実装します。独自の力を加えるには `ParticleField::step_with` にクロージャを渡します。ベクトル型の `glam` はこのクレートから再エクスポートしています。

### 領域、追加の画像、状態の保存

`try_render_with` は、`RenderOptions` で領域やシャッターを指定できます。`try_render_layers` は、透明な面の奥の Clay 画像も返します。

```rust,no_run
use symplect3d::backend::CpuRayonBackend;
use symplect3d::render::{try_render_layers, RenderConfig, RenderOptions};
use symplect3d::scenes::SunsetPoleCloudsScene;

fn main() -> std::io::Result<()> {
    let scene = SunsetPoleCloudsScene::new();
    let cfg = RenderConfig { width: 640, height: 360, frame: 0, fps: 30, samples: 1 };
    let options = RenderOptions::default().clay_behind();
    let layers = try_render_layers(&scene, &CpuRayonBackend::new(), cfg, options)?;
    layers.pair.beauty.save_png("beauty.png")?;
    if let Some(behind) = layers.clay_behind {
        behind.save_png("clay_behind.png")?;
    }
    Ok(())
}
```

`SceneFrame` は、各サンプルの番号を受け取ります。呼び出しの順ではなくサンプルから瞬間やでたらめなずれを決めたい場合は、`trace_samples` と `shade_sample` を実装します。追加の画像を埋めるには `shade_clay_behind` を実装します。既定の実装は、これまでどおり `trace_batch` と `shade_pair` を呼びます。

長いシミュレーションを途中から再開するには、同じ設定でソルバーを作り、状態を戻します。`Cloth` と `Strands` は `positions` と `velocities`（先にピンで固定）、`Leaves` はさらに角速度と向き（`set_orientation`）、`Film` は `state` と `set_state`、`ShishiOdoshi` は `state` と `set_state`（`strikes()` を併せて渡す）を使います。このクレートは保存ファイルの形式を定めません。

## 4. 数式と実装の対応

どの項目も「絵 → 一言の説明 → 数式 → 計算しているコード」の順に並べています。数式を飛ばしても話は通じます。関数名のリンクは v0.2.0 の該当行へ、横のファイル名のリンクは現在のファイルへ移動します。

図の曲線、等値線、メッシュは、公開 API の実際の出力から描いたものです。`python3 docs/figures/build.py` が [`examples/figure_data.rs`](../examples/figure_data.rs) を実行して描き直します。図の描き方の決まりは [`docs/figures/STYLE.md`](figures/STYLE.md) にあります（英語）。

### 4.1 1 枚の絵の 7 段階

`cargo run --release --example render_stages` で 7 枚すべてを描けます。場面は水に立つ石の輪で、[`examples/render_stages.rs`](../examples/render_stages.rs) にあります。

| &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;段&#8288;階&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp; | 見えているもの | 計算する関数 |
|---|---|---|
| <img src="images/stage-distance.jpg" width="260" alt="輪の断面のまわりに広がる、距離の等しい線"> | **1 距離。** 輪を切った断面。どの点も、一番近い表面までの距離を知っています。 | `op_smooth_union`、`fbm3` |
| <img src="images/stage-steps.jpg" width="260" alt="歩数の多い輪郭が明るく浮かぶ輪"> | **2 歩数。** レイが距離を尋ねた回数。縁をかすめるレイほど多くなります。 | `sphere_trace` |
| <img src="images/stage-depth.jpg" width="260" alt="近くが明るく、遠くが暗い深度の絵"> | **3 深度。** 当たるまでに進んだ長さ。 | `Hit::t` |
| <img src="images/stage-normal.jpg" width="260" alt="面の向きを色で表した絵"> | **4 法線。** 面の向きを色に置き換えたもの。 | `estimate_normal` |
| <img src="images/stage-clay.jpg" width="260" alt="灰色の粘土模型のような輪"> | **5 Clay。** 同じ交差に、灰色の光だけを当てたもの。 | `Scene::shade_clay`、`clay_to_u8` |
| <img src="images/stage-light.jpg" width="260" alt="明るい部分が白く飛んだ、色付きの輪"> | **6 光。** 材質、太陽、空、影。明るい部分は白で切れています。 | `Scene::shade_beauty`、`soft_shadow` |
| <img src="images/stage-beauty.jpg" width="260" alt="光がなだらかに収まった完成画"> | **7 Beauty。** 同じ光にトーンカーブとディザをかけた完成画。 | `tonemap_agx`、`triangular_dither` |

5 と 7 は 1 回の呼び出しで同時に得られます。サンプルごとにレイを 1 回だけ追跡し、同じ交差を両方の陰影計算に渡します。

[`try_render_layers`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/render.rs#L595-L743), [`save_png`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/render.rs#L119-L123) · [`src/render.rs`](../src/render.rs)

### 4.2 距離場とスフィアトレーシング

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/march-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/march-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/march-dark.svg">
  <img src="images/plates/march-light.svg" width="100%" alt="1つの目から出る2本のレイを横から見た図。レイに沿って並ぶ円は、安全に進める距離を示す。1本は歩幅を縮めながら岩に当たり、もう1本は棒の下を抜けて何にも当たらない。">
</picture></p>

レイは「一番近い表面まであとどれだけか」を尋ね、その距離だけ安全に進みます。距離がほぼ 0 になるまで、これを繰り返します。

```math
\begin{aligned}
t_{i+1} &= t_i + \max\left(d_i,\ \tfrac{1}{2}\tau_i\right) \\
\tau_i &= \varepsilon\,(1 + 0.015\,t_i) \\
\text{hit when}\quad d_i &\lt \tau_i
\end{aligned}
```

$`d_i`$：$`i`$ 歩目での距離。$`t_i`$：それまでに進んだ長さ。$`\varepsilon`$：許容誤差。遠くの面ほど 1 画素が広い範囲を覆うため、$`t_i`$ とともに大きくします。

法線は、距離が最も速く増える向きです。四面体の頂点にあたる 4 点を調べれば求まります。

```math
\mathbf n = \frac{\mathbf g}{\lVert \mathbf g \rVert}, \qquad \mathbf g = \sum_{j=1}^{4} \mathbf k_j\, d(\mathbf p + \eta\,\mathbf k_j)
```

$`\mathbf k_j`$：4 つの頂点 $`(1,-1,-1)`$、$`(-1,-1,1)`$、$`(-1,1,-1)`$、$`(1,1,1)`$。$`\eta`$：ずらす幅で、許容誤差 $`\tau_i`$ 以上。

[`sphere_trace`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/sdf.rs#L363-L403), [`estimate_normal`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/sdf.rs#L506-L511) · [`src/sdf.rs`](../src/sdf.rs)

### 4.3 滑らかな和

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/union-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/union-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/union-dark.svg">
  <img src="images/plates/union-light.svg" width="100%" alt="2つの円を、3通りの k でつないだ図。0 では離れたまま、0.5 では細い首ができ、1.0 では1つの塊に溶け合う。破線は元の円。">
</picture></p>

2 つの形が、水滴のようにつながります。$`k`$ は、どれだけ離れていても互いに引き合うかを決めます。

```math
\begin{aligned}
h &= \frac{1}{2} + \frac{d_2 - d_1}{2k} \qquad (|d_2 - d_1| \lt k) \\
d &= (1-h)\,d_2 + h\,d_1 - k\,h\,(1-h)
\end{aligned}
```

$`d_1, d_2`$：2 つの形までの距離。$`|d_2-d_1| \lt k`$ の範囲の外では、小さい方をそのまま使います。2 つの距離が等しい所では、表面が $`k/4`$ だけ膨らみます。

[`op_smooth_union`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/sdf.rs#L337-L353) · [`src/sdf.rs`](../src/sdf.rs)

### 4.4 柔らかい影

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/shadow-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/shadow-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/shadow-dark.svg">
  <img src="images/plates/shadow-light.svg" width="100%" alt="斜めの光を受ける球と床の影。k = 4 では縁が広くぼけ、球から遠い側ほど柔らかい。k = 12 で狭まり、k = 64 ではほぼくっきりする。下の曲線は床に届く光の量。">
</picture></p>

太陽へ向かうレイは、途中で物にどれだけ近づいたかを覚えています。ぎりぎりですり抜けた所は半影になります。

```math
\begin{aligned}
s &= \min\left(1,\ \min_i \frac{k\,h_i}{t_i}\right) \\
t_{i+1} &= t_i + \mathrm{clamp}(h_i,\ \Delta_{\min},\ 0.3\,t_{\max})
\end{aligned}
```

$`h_i`$：長さ $`t_i`$ の点から物までの距離。$`k`$：影の鋭さ。$`\Delta_{\min}=\min(t_{\max}/250,\,0.02)`$。物との距離が $`\min(t_{\max}/50000,\,10^{-4})`$ を下回ると、遮られたとみなして 0 を返します。

[`soft_shadow`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/sdf.rs#L615-L651) · [`src/sdf.rs`](../src/sdf.rs)

### 4.5 ノイズと雲

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/clouds-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/clouds-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/clouds-dark.svg">
  <img src="images/plates/clouds-light.svg" width="100%" alt="ノイズが雲になるまでの4段階。元のノイズ、層の上下を薄めたもの、しきい値を超えた部分、細かいノイズで縁を削ったもの。">
</picture></p>

雲は、ノイズから薄い部分を取り除いたものです。粗いノイズが本体を、高さの分布が平らな底と丸い頂を作り、細かいノイズが縁を削ります。

```math
\begin{aligned}
F_n(\mathbf p) &= \frac{\sum_{i=0}^{n-1} 2^{-i}\, N(\mathbf p_i)}{\sum_{i=0}^{n-1} 2^{-i}} \\
\mathbf p_{i+1} &= 2.03\,\mathbf p_i + (13.7,\,-7.3,\,5.1)
\end{aligned}
```

$`N`$：格子点に置いた 0〜1 の乱数を滑らかにつないだ値（`value_noise3`）。1 段進むごとに、約 2 倍細かく、半分の強さになります。

```math
\begin{aligned}
P(h) &= S(0,\,0.18,\,h) \\
&\times \bigl(1 - S(0.62,\,1,\,h)\bigr) \\
\mathbf q &= 0.018\,(\mathbf p - 0.65\,t\,\mathbf w) \\
b &= F_4(\mathbf q)\,P(h) - (1 - c) \\
r &= b - 0.18\,\bigl(1 - {} \\
&F_2(2.7\,\mathbf q + (0,\,0.03\,t,\,0))\bigr) \\
\rho &= \mathrm{clamp}(\sigma r,\ 0,\ 1.5)
\end{aligned}
```

$`h`$：層の中での高さ（0〜1）。$`S`$：`smoothstep`。$`c`$：雲の量（`coverage`）。$`\mathbf w`$：風。$`\sigma`$：`density_scale`。$`\rho`$：密度。ノイズで座標をゆがめる処理（ドメインワープ）は行っていません。

[`value_noise3`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/math.rs#L249-L264), [`fbm`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/math.rs#L269-L291), [`shift_octave3`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/math.rs#L314-L319) · [`src/math.rs`](../src/math.rs)<br>[`CloudField::density_from`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/field.rs#L332-L365) · [`src/field.rs`](../src/field.rs)

### 4.6 波の重ね合わせ

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/waves-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/waves-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/waves-dark.svg">
  <img src="images/plates/waves-light.svg" width="100%" alt="大きなうねり、斜めに交わる短いうねり、細かなさざ波を足すと、1つの水面になる。泡は波の頂の近くに現れる。">
</picture></p>

水面は足し算でできています。大きなうねり、それと斜めに交わる短いうねり、さざ波になるノイズの 3 つです。流体の計算ではないため、砕ける波は作れません。

```math
\begin{aligned}
\frac{y}{A} = {} & 0.65 \sin(k\,\mathbf d\cdot\mathbf x + \varphi) \\
& + 0.25 \sin(1.65\,k\,\mathbf d'\cdot\mathbf x + 1.25\,\varphi) \\
& + 0.35\left(F_3(1.4\,\mathbf x - 0.6\,t\,\mathbf d) - \tfrac{1}{2}\right)
\end{aligned}
```

$`A`$：振幅。$`k=2\pi/\lambda`$：波数。$`\varphi = k\,s\,t`$：速さ $`s`$ で進む位相。$`\mathbf d`$：進む向き。$`\mathbf d'`$：それを約 31° 回した向き。$`F_3`$：2D ノイズ `fbm2` の 3 段分。泡は、主なうねりの高い所と、別のノイズの高い所が重なる場所に現れます。

[`WaveField::at_time`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/field.rs#L131-L155), [`WaveFrame::swell`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/field.rs#L195-L197), [`WaveFrame::ripple`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/field.rs#L219-L224), [`WaveFrame::foam`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/field.rs#L228-L232) · [`src/field.rs`](../src/field.rs)

### 4.7 積分法と名前

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/phase-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/phase-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/phase-dark.svg">
  <img src="images/plates/phase-light.svg" width="100%" alt="揺れるおもりを、位置と速度の平面に描いた図。陽的オイラー法は外へ広がる渦になり、エネルギーは60歩で約10倍に増える。このエンジンの半陰的な方法は閉じた輪にとどまり、エネルギーは小さく揺れるだけ。">
</picture></p>

シミュレーションは、時間を細かく刻んで進みます。先に速度を更新し、その新しい速度で動かすと、揺れるおもりは揺れ続けます。古い速度で動かすと、1 歩ごとにエネルギーが増えてしまいます。

```math
\begin{aligned}
\mathbf v_{n+1} &= \mathbf v_n + \mathbf a(\mathbf p_n, \mathbf v_n)\,\Delta t \\
\mathbf p_{n+1} &= \mathbf p_n + \mathbf v_{n+1}\,\Delta t
\end{aligned}
```

$`\mathbf p, \mathbf v`$：位置と速度。$`\mathbf a`$：加速度。$`\Delta t`$：時間の刻み。

力が位置だけで決まるとき、この更新は位置と運動量の平面で面積を保ちます。この性質を「シンプレクティック（symplectic）」と呼び、symplect3d という名前もこの言葉に通じています。図は単位ばねを $`\Delta t = 0.2`$ で計算したものです。$`p^2 + v^2 - \Delta t\,p\,v`$ が一定に保たれ、エネルギーは最初の 0.91〜1.11 倍に収まります。陽的オイラー法は比較のために描いただけで、このクレートでは使っていません。

これが成り立つのは、抵抗のない力を `step_with` に渡した場合です。`ParticleField::step` は速度に依存する風の抗力を含むため、エネルギーは意図どおり減っていきます。布と糸には、次に説明する別の方法を使います。

[`ParticleField::step_with`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/field.rs#L438-L480), [`ParticleField::step`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/field.rs#L415-L421) · [`src/field.rs`](../src/field.rs)

### 4.8 布と糸

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/cloth-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/cloth-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/cloth-dark.svg">
  <img src="images/plates/cloth-light.svg" width="100%" alt="麻の布が球に落ちる3つの瞬間。平らな状態、球に沿って折れる途中、ひだになって垂れた状態。">
</picture></p>

布は、長さを変えまいとする糸の網です。細かい 1 歩ごとに、まず網を落下させ、次に糸を 1 本まるごと元の長さへ引き戻します。

```math
\begin{aligned}
& \bigl((1+\gamma)\,J W J^{\mathsf T} + \tilde\alpha\bigr)\,\lambda \\
& \qquad = -\bigl(C + \gamma\,J\,(\mathbf x - \mathbf x_{\text{old}})\bigr) \\
& \Delta\mathbf x = W J^{\mathsf T} \lambda, \qquad \tilde\alpha = \frac{\alpha}{\Delta t^2}
\end{aligned}
```

$`C`$：各区間がどれだけ長すぎるか。$`J`$：位置による $`C`$ の微分。$`W`$：質量の逆数。$`\alpha`$：柔らかさ（剛性の逆数）。$`\gamma`$：減衰。$`\lambda`$：張力。

この方法は XPBD（拡張された位置ベースの力学）と呼ばれます。糸に沿うと行列は三重対角になるため、往復 1 回の計算で直接解けます。その後、速度を $`(\mathbf x - \mathbf x_{\text{old}})/\Delta t`$ とします。図は `Fabric::LINEN`、41 × 41 頂点の、5、13、45 フレーム目です。

[`newton`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/yarn.rs#L224-L318), [`finish`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/yarn.rs#L393-L449) · [`src/yarn.rs`](../src/yarn.rs)<br>[`Cloth::step_with`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/cloth.rs#L418-L541), [`springs`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/cloth.rs#L737-L771) · [`src/cloth.rs`](../src/cloth.rs)

### 4.9 表面下散乱

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/skin-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/skin-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/skin-dark.svg">
  <img src="images/plates/skin-light.svg" width="100%" alt="3種類の肌に横から光を当て、平らな面と指で比べた図。指では、影との境目を越えて赤みのある光がにじむ。曲線は、赤が最も遠くまで届くことを示す。">
</picture></p>

肌に入った光は、中をさまよって別の場所から出てきます。赤が最も遠くまで届くため、指の影の境目は赤みを帯びます。

```math
\begin{aligned}
E(\cos\theta,\,\kappa) &= \sum_{l} c_l\, P_l(\cos\theta) \\
&\qquad \times R\!\left(\kappa\sqrt{l(l+1)}\right) \\
\max(0, x) &= \sum_{l} c_l\, P_l(x)
\end{aligned}
```

$`\theta`$：法線と光の角度。$`\kappa`$：平均曲率。$`P_l`$：ルジャンドル多項式。$`R(k)`$：空間周波数 $`k`$ で明るさが変わる光を平らな多層に当てたとき、戻ってくる割合。和は $`l=128`$ まで計算し、残りの項は同じ減衰として扱います。

各層の中で、光は次の割合で弱まります。

```math
q = \sqrt{3\,\mu_a\,(\mu_a + \mu_s') + k^2}
```

$`\mu_a`$：吸収係数。$`\mu_s'`$：換算散乱係数。図は、プリセット `Skin::LIGHT`、`MEDIUM`、`DARK` について、平らな面と半径 8 mm の指を比べたものです。

[`Subsurface::new`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/subsurface.rs#L178-L262), [`Subsurface::diffuse`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/subsurface.rs#L274-L284), [`exitance`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/subsurface.rs#L57-L90) · [`src/subsurface.rs`](../src/subsurface.rs)

### 4.10 ししおどし

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/shishi-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/shishi-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/shishi-dark.svg">
  <img src="images/plates/shishi-light.svg" width="100%" alt="竹筒に水がたまり、傾き、戻って石を打つ。下は28秒間の傾きと打音で、どちらも同じシミュレーションの結果。">
</picture></p>

口の側に水がたまり、その重さが勝つと筒が傾きます。水をこぼして軽くなると、戻って石を打ちます。戻る速さが、音の大きさと明るさを決めます。

```math
\begin{aligned}
I\,\dot\omega = {} & g\,\bigl(M\cos\theta \\
& \quad - \rho\,(X\cos\theta - Y\sin\theta)\bigr) \\
& - \text{losses} \\
\dot V = {} & Q_{\text{in}} - \tfrac{1}{2} A \sqrt{g h}
\end{aligned}
```

$`\theta, \omega`$：傾きと、その速さ。$`I`$：筒と水の慣性モーメント。$`M`$：支点まわりの、筒の質量の一次モーメント。$`X, Y`$：水の体積 $`V`$ の一次モーメント。$`\rho`$：水の密度。$`A`$：縁より上に開いた断面積。$`h`$：縁から水面までの高さ。損失は、水が運び去る運動量と、支点の乾いた摩擦です。時間は中点法で進めます。

```math
\begin{aligned}
\delta &= \left(\frac{5\,m v^2}{4K}\right)^{2/5} \\
T &= 2.943\,\frac{\delta}{v} \\
s(t) &= m v\,(1+e) \\
&\times \sum_i g_i\, e^{-6.908\,t/T_i} \sin(2\pi f_i t)
\end{aligned}
```

$`m, v`$：打つ点での実効質量と速さ。$`K`$：ヘルツ接触の剛性。$`\delta`$：へこみの深さ。$`T`$：触れている時間。$`e`$：反発係数。$`f_i, T_i, g_i`$：各共鳴の周波数、60 dB 減衰する時間、強さ。$`s`$ の式は、ごく短い打撃の場合です。触れている時間が長いと力が $`T`$ の間に広がり、高い共鳴が弱まります。

図では、`Tube::BAMBOO` の口が上がっている間だけ毎秒 0.1 L を注いでいます。約 0.54 L で傾き、約 7.2 秒ごとに石を打ちます。

[`rates`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/shishi_odoshi.rs#L823-L853), [`midpoint`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/shishi_odoshi.rs#L856-L872), [`spill`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/shishi_odoshi.rs#L809-L818), [`Strike::blow`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/shishi_odoshi.rs#L227-L237), [`Tube::modes`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/shishi_odoshi.rs#L126-L155) · [`src/shishi_odoshi.rs`](../src/shishi_odoshi.rs)<br>[`ring`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/audio.rs#L276-L358) · [`src/audio.rs`](../src/audio.rs)

### 4.11 トーンカーブ

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/tone-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/tone-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/tone-dark.svg">
  <img src="images/plates/tone-light.svg" width="100%" alt="明るさに対する画素値の曲線。単純な切り詰めは急に白に達し、トーンカーブはなだらかに近づく。橙色の光を明るくしていくと、切り詰めでは平板な黄色になり、トーンカーブでは白へ溶けていく。">
</picture></p>

画面の白には上限がありますが、夕日にはありません。明るい光を切り捨てる代わりに、なだらかに白へ近づけます。その途中で色も薄れていきます。

```math
\begin{aligned}
y &= \frac{x\,(2.51\,x + 0.03)}{x\,(2.43\,x + 0.59) + 0.14} \\
e &= \max(u - 0.94,\ 0) \\
z &= \min(u,\,0.94) + \frac{0.06\,e}{e + 0.06}
\end{aligned}
```

$`x`$：3 色をわずかに混ぜる行列をかけた後の線形の色。$`u`$：混ぜた分の大半を戻す行列を $`y`$ にかけた値。$`z`$：sRGB に変換する前の値。この混ぜ合わせがあるため、鮮やかな光も白に近づきます。AgX に着想を得た曲線で、他のソフトウェアの AgX 変換とは異なります。どれほど明るい光でも、ディザの前の画素値は 255 のうち約 252 で止まります。

Clay は、1 つの輝度 $`L`$ に、より単純な曲線を使います。

```math
\text{Clay} = \frac{L}{1 + L}
```

[`tonemap_agx`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/color.rs#L11-L33), [`clay_to_u8`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/color.rs#L79-L86) · [`src/color.rs`](../src/color.rs)

### 4.12 ディザ

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/dither-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/dither-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/dither-dark.svg">
  <img src="images/plates/dither-light.svg" width="100%" alt="なだらかなグラデーションを3段の灰色に丸めると段差が見える。丸める前にノイズを足すと、列ごとの平均は元のグラデーションに沿う。ノイズは −1〜1 階調の三角形の分布。">
</picture></p>

画面の階調は 1 色あたり 256 段です。なだらかな空では、その段差が縞に見えることがあります。丸める前にわずかなノイズを足すと、縞が細かい粒に変わります。

```math
\begin{aligned}
v &= \mathrm{round}\bigl(255\,s + u_1 - u_2\bigr) \\
p(x) &= 1 - |x| \quad (|x| \le 1)
\end{aligned}
```

$`s`$：0〜1 に符号化した値。$`u_1, u_2`$：画素とフレームから作る、0〜1 の独立な 2 つの一様乱数。$`p`$：その差の分布で、三角形になります。3 色に同じノイズを足すため、灰色は灰色のまま変わらず、Clay は `R == G == B` を保ちます。

[`triangular_dither`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/color.rs#L58-L64), [`clay_to_u8`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/color.rs#L79-L86) · [`src/color.rs`](../src/color.rs)

### 4.13 水を通る光

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/refraction-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/refraction-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/refraction-dark.svg">
  <img src="images/plates/refraction-light.svg" width="100%" alt="波立つ水面を横から見た図。平行な太陽の光が曲がり、底で明るい筋に集まる。下は底の明るさの曲線で、平らな水の値を超える鋭い山がある。">
</picture></p>

水に当たった光は、一部がはね返り、残りは曲がって入ります。曲がった光が集まる所で、底が明るくなります。

```math
\begin{aligned}
\mathbf t &= \eta\,\mathbf d + (\eta\,c_i - c_t)\,\mathbf m \\
c_t &= \sqrt{1 - \eta^2 (1 - c_i^2)}
\end{aligned}
```

```math
\begin{aligned}
s &= \frac{\eta\,c_i - c_t}{\eta\,c_i + c_t}, \quad p = \frac{c_i - \eta\,c_t}{c_i + \eta\,c_t} \\
R &= \tfrac{1}{2}\,(s^2 + p^2)
\end{aligned}
```

```math
T(\ell) = e^{-a\,\ell}
```

$`\mathbf d`$: 光の向き。$`\mathbf m`$: 光の来る側を向いた水面の法線。$`\eta`$: 屈折率の比で、水に入るときは $`1/1.333`$。$`c_i, c_t`$: 曲がる前と後の、法線との角の余弦。$`R`$: はね返る割合。根号の中が負になると、光はすべてはね返ります。$`T`$: $`\ell`$ m 進んだあとに残る割合。$`a`$ は色ごとの吸収です。底の模様は、波の下に届く光を、平らな水の下に届く光で割った値です。

[`ClearMedium::split`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/refraction.rs#L75-L117), [`transmittance`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/refraction.rs#L121-L137), [`caustics`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/caustics.rs#L414-L430) · [`src/refraction.rs`](../src/refraction.rs), [`src/caustics.rs`](../src/caustics.rs)

模様の計算で扱わないもの: 戻る途中の 2 回目の屈折、波の影、底までの吸収と散乱、底に立つ物体。

### 4.14 海の波

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/sea-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/sea-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/sea-dark.svg">
  <img src="images/plates/sea-light.svg" width="100%" alt="波の長さと速さの関係を両対数で描いた図。いちばん遅いのは長さ 1.8 cm の波。長い波ほど速く、深い水では増え続け、深さ 1 m では秒速約 3 m で頭打ちになる。">
</picture></p>

長い波は短い波を追い越します。だから、さまざまな長さの波でできた海は、形を変え続けます。

```math
\omega^2 = (g\,k + \sigma\,k^3)\tanh(k\,h)
```

```math
\hat z(\mathbf k, t) = \hat z_0(\mathbf k)\,e^{-i\omega t} + \overline{\hat z_0(-\mathbf k)}\,e^{+i\omega t}
```

$`k`$: 波数（$`2\pi`$ を波の長さで割った値）。$`\omega`$: 角振動数。波の山は $`\omega/k`$ の速さで進みます。$`g = 9.81`$ m/s²、表面張力の項は $`\sigma = 7.2\cdot10^{-5}`$ m³/s²、$`h`$ は水深。$`\hat z`$: 時刻 $`t`$ まで位相を進めた、1 つの波の振幅。FFT ですべてを足して繰り返し模様のタイルにするため（Tessendorf, 2001）、どの時刻でも直接計算できます。

[`angular_frequency`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/sea.rs#L111-L122), [`Waves::at_time`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/sea.rs#L381-L420) · [`src/sea.rs`](../src/sea.rs)

扱わないもの: 波どうしの影響、砕ける波、山を尖らせる水平方向の動き。

### 4.15 煙の中の光

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/smoke-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/smoke-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/smoke-dark.svg">
  <img src="images/plates/smoke-light.svg" width="100%" alt="左は左上から照らした煙の球の断面で、日が差し込む側がいちばん明るい。右は 1 本のレイに沿った変化で、集めた光が増え、奥から届く光の割合が減る。">
</picture></p>

レイは煙の中を少しずつ進みます。一歩ごとに、そこで散らばった光を足し、奥にあるものを少し隠します。

```math
\begin{aligned}
T_i &= \exp\Bigl(-\sum_{j \le i} \kappa_j\,\Delta_j\Bigr) \\
L &= \sum_i S_i\,\bigl(T_{i-1} - T_i\bigr)
\end{aligned}
```

```math
p(\cos\theta) = \frac{1 - a^2}{4\pi\,(1 + a^2 - 2a\cos\theta)^{3/2}}
```

$`\kappa_j`$: 区間 $`j`$ の煙が光を奪う強さ（1 m あたり）。$`\Delta_j`$: 区間の長さ。$`T_i`$: 奥からの光が最初の $`i`$ 区間を通り抜ける割合。$`S_i`$: その場所の煙が目に向けて送る光で、煙自身の影を通った日光と、空と地面の光からなります。$`p`$: 日光が角度 $`\theta`$ へ曲がる量。$`a`$ が前寄りか後ろ寄りかを決めます。散乱は 1 回だけ数えます。

[`Medium::march`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/medium.rs#L278-L370), [`henyey_greenstein`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/medium.rs#L374-L379) · [`src/medium.rs`](../src/medium.rs)

### 4.16 体積を保つ空気

セルに流れ込んだ空気は、同じだけ出ていかなければなりません。空気を運んで力を加えたあと、ソルバーはこの釣り合いを戻す圧力を求めます。

```math
\begin{aligned}
\sum_{n} (q_n - q_c) &= \sum_{f} u^{*}_f \\
u_f &= u^{*}_f - (q_{\text{high}} - q_{\text{low}})
\end{aligned}
```

$`u^{*}_f`$: 補正前の、面 $`f`$ を通る速度。1 行目では外向きを正とします。$`q`$: 速度の単位にそろえた圧力で、セル $`c`$ とその隣 $`n`$ の値。壁は何も通さず、開いた面の外では $`q`$ を 0 とします。マルチグリッド法の V サイクルを 4 回行うため、わずかな誤差は残ります。

[`FluidGrid::project`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/fluid.rs#L473-L517), [`solve`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/fluid.rs#L1004-L1022) · [`src/fluid.rs`](../src/fluid.rs)

扱わないもの: 粒の沈降、粘性、箱の中の障害物。

### 4.17 触れ合う岩

接触点ごとに、物体がめり込み合わない分だけの小さな力積を与え、全体の釣り合いがとれるまで繰り返します。

```math
\begin{aligned}
j &\leftarrow \max\Bigl(j + \frac{v^{+} - v_n}{m_n},\ 0\Bigr) \\
\lVert \mathbf j_t \rVert &\le \mu\,j
\end{aligned}
```

$`j`$: 接触面の法線方向の力積。押すだけで、引くことはありません。$`v_n`$: 2 点が離れていく速さ。$`m_n`$: 力積 1 単位で $`v_n`$ が変わる量で、質量と慣性モーメントから決まります。$`v^{+}`$: 目標の速さ。0.5 m/s より速くぶつかったときは接近速度に反発係数を掛けた値、それ以外は 0。$`\mathbf j_t`$: 摩擦の力積で、大きさは $`j`$ の $`\mu`$ 倍まで。これを 16 回繰り返します。

[`solve`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/rigid.rs#L867-L935) · [`src/rigid.rs`](../src/rigid.rs)

### 4.18 動きのぶれ

カメラが写すのは一瞬ではなく、短い時間の幅です。画素の各サンプルが、その中の別々の瞬間を受け持ちます。

```math
\begin{aligned}
t_s &= \frac{f\,k + s}{r\,k}, \quad k = N\,d \\
C &= \frac{1}{N} \sum_{s=0}^{N-1} C_s(t_s)
\end{aligned}
```

$`f`$: フレーム番号。$`r`$: 毎秒のフレーム数。$`N`$: 画素あたりのサンプル数。$`d`$: 360 度をシャッター角で割った値で、半フレームなら 2。$`s`$: サンプル番号。$`C`$: 画素の色。瞬間はサンプル番号だけで決まるため、絵はスレッド数に依存しません。

[`Exposure::prepare`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/render.rs#L412-L429), [`RenderOptions::shutter`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/render.rs#L215-L235) · [`src/render.rs`](../src/render.rs)

### 4.19 最初にぶつかる三角形を探す

箱を木の形に重ねて、ほとんどの三角形を候補から外します。残ったわずかな三角形は、光線が z 軸に重なるように変換し、3 つの面積の符号で内側を通るかを調べます。

```math
\begin{aligned}
x' &= x - \frac{d_x}{d_z}\,z, \quad y' = y - \frac{d_y}{d_z}\,z \\
U &= c'_x\,b'_y - c'_y\,b'_x \\
V &= a'_x\,c'_y - a'_y\,c'_x \\
W &= b'_x\,a'_y - b'_y\,a'_x \\
t &= \frac{U a_z + V b_z + W c_z}{(U + V + W)\,d_z}
\end{aligned}
```

$`d`$: 光線の向き。成分の絶対値が最も大きい軸を $`z`$ とします。$`a, b, c`$: 光線の始点から見た三角形の頂点。$`a', b', c'`$: せん断した後の頂点。$`U, V, W`$: $`a, b, c`$ に向かい合う符号付き面積。3 つのうちに逆の符号の組がなく、和が 0 でなければ命中です。$`t`$: 光線に沿った距離。共有する辺については 2 つの三角形が同じビットを計算するので、光線が間をすり抜けることはありません（Woop, Benthin, Wald, 2013）。光線が外れる箱と、それまでの最も近い交点より先で入る箱は調べません。

[`ray_triangle`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/bvh.rs#L403-L450), [`Bvh::closest`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/bvh.rs#L91-L110), [`Bvh::walk`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/bvh.rs#L126-L185) · [`src/bvh.rs`](../src/bvh.rs)

扱わないもの: 作った木の更新、複数スレッドでの構築。

### 4.20 石けん膜の色

光は膜の表と裏の両方で反射します。2 つの反射は波長によって強め合ったり打ち消し合ったりするため、厚さに応じた色が現れます。

```math
\begin{aligned}
\cos\theta_t &= \sqrt{1 - \sin^2\theta / n^2} \\
\delta &= \frac{4\pi\,n\,h \cos\theta_t}{\lambda} \\
R &= \frac{4r \sin^2(\delta/2)}{(1 - r)^2 + 4r \sin^2(\delta/2)}
\end{aligned}
```

$`\theta`$: 気体側で測った、法線と視線のなす角。$`\theta_t`$: 膜の中の角。$`n`$: 屈折率。$`h`$: 厚さ。$`\lambda`$: 波長。$`\delta`$: 2 つの反射の位相差。$`r`$: フレネルの式による片面の反射率で、2 つの偏光ごとに求めます。$`R`$: 膜全体の反射率。2 つの偏光を平均し、CIE 1931 の等色関数で可視域の $`R`$ を積算した結果を、一度だけ表にします。

[`FilmReflectance::at`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/foam.rs#L219-L231), [`airy`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/foam.rs#L111-L119), [`polarized`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/foam.rs#L234-L256) · [`src/foam.rs`](../src/foam.rs)

余弦が 0.05 より小さい角度では正確ではありません。扱わないもの: 膜の中の吸収。

### 4.21 画面上の動き

シーンは、面の各点が次にどこへ行くかを知っています。そのため、2 枚の絵から推定しなくても、全画素の動きが正確に求まります。

```math
\begin{aligned}
\mathbf f &= \Pi_{t'}(\mathbf X_{t'}) - \mathbf p \\
E &= \bigl|\, I_{t'}(\mathbf p + \mathbf f) - I_t(\mathbf p) \,\bigr|
\end{aligned}
```

$`\mathbf p`$: 画素の中心。$`\mathbf X_{t'}`$: その画素に今写っている点の、次のフレームでの位置。$`\Pi_{t'}`$: 次のフレームのカメラによる投影。$`\mathbf f`$: 画素単位の動き。2 本目の光線が、距離の 0.2% に 5 mm を足した範囲で同じ面 ID に当たれば、その点は見えています。$`I`$: 絵の色。$`E`$: 動きを打ち消した後に残る差。`qa_diagnostics.py` は面ごとの $`E`$ の平均を、ちらつきの目安として報告します。

[`Pass::trace`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/motion.rs#L244-L316), [`Scene::position_at`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/src/render.rs#L517-L520), [`temporal_difference`](https://github.com/tuzuminami/symplect3d/blob/v0.2.0/scripts/qa_diagnostics.py#L166-L186) · [`src/motion.rs`](../src/motion.rs), [`scripts/qa_diagnostics.py`](../scripts/qa_diagnostics.py)

`--motion-background` は、水、空、雲の動きを近似して追加します。`--motion-backward` は前のフレームへの動きを求めます。`--motion-masks` は $`E`$ に意味がある画素を示します。縁の画素は前景と背景が混ざっており、隠れる画素には比べる相手がありません。これらのオプションは、@kininarunote34（きになるノート LAB）による Linux での検証の指摘に基づきます。

扱わないもの: 影、映り込み、泡、ディザの動き。

## 5. アーキテクチャと中核不変条件（AI エージェント契約）

`ComputeBackend::try_for_each_mut` は互いに重ならない画像の行や粒子データのブロック単位で CPU カーネルを実行します。複数の要素が失敗した場合は、スレッド数にかかわらず、最も小さいインデックスのエラーを返します。`ParticleField::step_with` は任意の加速度関数を受け取り、速度を更新してから位置を計算します。更新値に非有限値があれば元の状態を保持します。これらのクロージャは CPU でのみ動作します。GPU 用のカーネルは WGSL で書き、`gpu::Gpu` から実行します。

`Scene::prepare_frame` を実装すると、設定の検証後に描画ごとに 1 回だけ `render::SceneFrame` を構築できます。異なる時刻の描画を並行して実行できるよう、`cfg.time_sec()` に対応する状態はフレームに持たせます。既定では従来のシーンのメソッドを呼びます。電柱のシーンは `sdf::CapsuleBatch` で半径の等しい電線の 4 区間をまとめて評価します。海岸のシーンは `WaveField::at_time` で波の向きと位相のずれを求め、波高と泡の計算に使い回します。隣り合うレイをまとめて追跡するには `SceneFrame::trace_batch` を実装します。海岸のシーンはこれを使い、4 本ずつベクトル演算で追跡します。

`sdf::SdfSample::union_bounded` は、距離の下限が現在の距離以上なら、計算コストの高いフィールドの評価を省きます。下限には動きとプロシージャルな変位を含めます。下限が実際の距離を超える可能性があれば `union` を使います。

レイに沿って低周波の 2D ノイズを評価するときは、`trace_primary` の中でレイごとに `math::Fbm2Memo` を 1 つ作ります。結果は `fbm2` とビット単位で一致します。最大 4 オクターブをまとめて計算し、同じ格子セルにいる間は計算済みの隅の値を使い回します。ほとんどのステップでセルが変わる場合は `fbm2` のほうが高速です。

`cloth::Cloth` は `cloth::Fabric` の長方形の布をシミュレーションします。プリセットの `SILK`、`LINEN`、`COTTON`、`WOOL` は格子の細かさに依存しない代表的な SI 単位の値で、`Fabric::wet` はどの生地も濡らせます。`Cloth::step_with` は風速と衝突形状をクロージャで受け取るため、`WindField::sample` やシーンの SDF をそのまま渡せます。各サブステップで、伸びと曲げは糸全体を直接法で解き、せん断はガウス・ザイデル法を 1 回適用します。糸 8 本ごとの固定ブロックと正確に丸められる演算だけを使うため、スレッド数を変えてもビット単位で同じ結果になります。計算に失敗した場合は元の状態を保持します。布どうしの衝突は扱わず、衝突形状は 1 ステップの間は静止しているものとして扱います。強い風の中では糸が伸びすぎるため、`substeps` を増やしてください。平均 5 m/s の突風混じりの風では、41×41 頂点の 1 m 四方の布が、既定の 16 サブステップで最大 32%、64 サブステップで最大 14% 伸びました。

`cloth::LayeredClothWorld` は、動く体に複数の布を重ねて着せます。`ClothLayer` ごとに別の `Fabric` を使え、薄いブラウスの上に硬い `DENIM` を重ねるといった組み合わせができます。テストでは剛性が 22〜35 倍違う布を使っています。`BodyCollider` は、ステップごとに頂点の新しい位置を受け取る三角形メッシュです。体は布を動かしますが、布は体を動かしません。布は体やほかの布と接触して摩擦を受け、無効にしない限り自分自身とも接触します。頂点は固定したり、目標位置を与えたり、体に取り付けたりできます。ソルバーは反復のたびに、面どうしが触れる前で移動を短く切るため、ステップがどれほど大きくても貫通しません。`count_body_penetrations` と `count_layer_intersections` は、完成したフレームの `f32` の位置でこれを証明します。描画用のメッシュは `layer_mesh` と `body_mesh` で得られます。`max_iterations` 回以内に体の通る場所が空かない場合や、固定した頂点が目標位置への移動を終えない場合、そのステップは失敗し、状態は変わりません。ステップの間に全体がまっすぐ一定の速さで動くとしたとき、固定した頂点が体や布の固定した部分を通り抜ける場合も失敗します。そのような動きは、ステップを短く分けてください。スレッド数を変えてもビット単位で同じ結果になります。布は互いに離れた状態から始める必要があり、布と体のどの三角形にも面積が必要です。硬い生地は、`iterations` が足りないと物性値より大きく伸びるため、回数を増やしてください。計算量は `Cloth` よりはるかに大きいので、SDF にかける 1 枚の布には引き続き `Cloth` が向いています。

`strand::Strands` は、1 種類の `strand::Fiber` からなる糸、髪の毛、針金をシミュレーションします。プリセットの `HAIR`、`SILK`、`COTTON`、`WOOL`、`NYLON` は代表的な SI 単位の値で、`Fiber::solid` は直径、密度、ヤング率から丸い単繊維の値を求めます。長さは 1 本ごとに変えられますが、頂点数は全部で共通です。`Strands::step_with` は風速と衝突形状をクロージャで受け取り、伸びと曲げを布と同じ直接法で解きます。糸の線分は 1 サブステップの間に大きく回ることがあるため、伸びの計算は、すべての長さか張力の誤差が 1% 以内に収まるまで繰り返します。嵐の中で残った誤差は、最後に幾何学的な補正で抑えます。49 頂点、長さ 0.7 m の糸の伸びは、16 サブステップの場合、平均 5 m/s と 30 m/s の突風混じりの風の中で最大 2.1% でした。5 m/s の風で球に当たると一部の区間が一時的に最大 12% 伸び、64 サブステップでは 3% でした。空気の力は丸い円柱の抗力として扱い、抗力係数はレイノルズ数によって変わります。糸 8 本ごとの固定ブロックと正確に丸められる演算だけを使うため、スレッド数を変えてもビット単位で同じ結果になります。計算に失敗した場合は元の状態を保持します。衝突するのは頂点だけなので、線分は巻きつく曲面より十分短くしてください。`Strands::step_with` は糸どうしの接触とねじれを扱いません。摩擦を伴う接触は `Strands::step_with_contacts`、ねじれは `Strands::step_twisted` が加え、`rope` は糸をより合わせた縄を作ります。自然な形は常に直線です。

糸を描くには、`Strands::segments` を `sdf::CapsuleTree` に渡します。半径が共通の何千本ものカプセルから最も近いものを探し、全部を調べた場合とビット単位で同じ距離を返します。`CapsuleTree::distance_below` は、ほかの面のほうが近ければ木の大部分を省きます。

`subsurface::Subsurface` は、半透明の物体について `LightingRig::shade_beauty` の拡散項を置き換えます。画素ごとではなく、材質ごとに 1 回だけ作成します。`subsurface::Skin` はメラニン、血液、酸素飽和度、表皮の厚さから層を組み立て、プリセットとして `LIGHT`、`MEDIUM`、`DARK` を備えます。`Subsurface::new` には、蝋など任意の `Layer` の積み重ねを SI 単位で渡せます。拡散方程式を空間周波数ごとに解いて 2 つのテーブルに保存するため、`Subsurface::shade` は表引きだけで済みます。シーンの長さはメートル単位にしてください。法線と平均曲率は `sdf::normal_and_curvature` で、厚さは内向き法線に沿った `sdf::path_inside` で求めます。物体自身の影は明暗境界の先に回り込む光を消してしまうため、`shadow` に含めないでください。同じ層を通るランダムウォークと比べると、平らな明るい肌は 4～9% 明るめでした。球の光が当たる側は、半径 10 mm では 5% 以内で一致し、半径 4 mm では赤が 9～22% 暗めでした。

`refraction::ClearMedium` は水などの透明な媒質の表面で光を分け、`caustics::caustics` は底に映る光の模様を計算します。`sea::Sea` はさまざまな長さの波を作り、`heightmap::HeightMap` はその水面を水平線までレイで捉えます。`medium::DensityGrid` と `medium::Medium` は煙、粉じん、雲を保持してレイを進めます。`fluid::FluidGrid` は箱の中の空気とそれが運ぶ粒を動かし、`rigid::RigidWorld` は凸形の剛体を接触、摩擦、反発とともに動かします。それぞれの限界は、各モジュールのドキュメントに記しています。

`snow::Snowfall` は、湿った雪（牡丹雪）の塊になった雪片を、手前から奥までの `SnowLayer` の箱の中に配置します。前のフレームを計算せずに、任意の時刻の雪片を求められます。`Snowfall::frame` が返す `SnowFrame` の `hit` は `Scene::trace_primary` で使います。`Snowfall::cover` は同じ雪片から `SnowCover` を求めます。`mask` は上を向いた面に雪を重ねる割合で、`depth` は両パスが共有する形状に加えます。`SnowSurface` は、`Snowpack` の内部で散乱する光と `Sparkle` のきらめきで雪を描きます。きらめきは、どの距離でも光の平均を変えません。雪片は互いに衝突せず、障害物も避けません。積もった雪は解けず、滑り落ちもしません。

澄んだ入り江には、純水に溶存物質の吸収を加えた `ClearMedium::mediterranean_turquoise` と `mediterranean_emerald` があります。量はもっともらしい値で、特定の場所の測定値ではありません。`material::limestone_material` は乾いた淡い色の石灰岩です。`Material::wetted` は、`shore::Whitewater::wetness` などの濡れ具合に応じて、任意の材質を暗く滑らかにします。

`bvh::Bvh` は光線の先で最も近い箱、三角形、配置した複製を探し、`bvh::ray_triangle` は隣り合う三角形の間に隙間を作りません。`Cloth::refined_mesh` は、そうした描画に使う布の細かい網を返します。`foam::FilmReflectance` は石けん膜の色を、`foam::Lather` は壁の泡の動きを計算します。`motion::try_render_motion` は `Scene::position_at` から各画素の次フレームまでの動きを求めます。

`film::Film` は、正方形の格子で区切った平らな面を、1 種類の `film::Liquid` の薄い層で覆います。プリセットの `WATER`、`SALIVA`、`MUCUS`、`SHAMPOO` は代表的な SI 単位の値で、`Liquid::simple` は粘度がせん断によって変わらない液体を作ります。面は独自の座標系を持ち、X が右、Y が面に沿って上、Z が面から外向きです。そのため、重力の向きを変えるだけで壁にも床にも天井にもなります。`Film::set_relief` は緩やかな凹凸を付け、`Film::pour` は液体を一度に加えます。`Film::step_with` には、1 秒間に降り注ぐ厚さを返すクロージャを渡します。縁は壁として扱われ、`Drains` で指定した辺からだけ流れ出ます。速度は膜の深さ方向に平均し、重力、表面張力、慣性、壁の抵抗を計算します。理論値との差は、Nusselt と Ellis の流下膜で 0.1% 以内、Jeffreys の排液で 1% 以内、乾いた壁を下る液の先端（Huppert）で 3% 以内、さざ波が平らになる速さで 1% 以内であることをテストで確認しています。サブステップ数は自動で決まり、体積は丸め誤差の範囲で保存されます。表面張力があると、サブステップ数は 1 m あたりのセル数の 2 乗と最大の厚さの平方根に比例して増えるため、厚い液体には 1 mm 以上のセルを使ってください。正確に丸められる演算だけを使うため、スレッド数を変えてもビット単位で同じ結果になります。計算に失敗した場合は元の状態を保持します。`film` では液体が面全体を濡らすものとして扱うため、玉になりません。落ちる滴と 2 面の間の糸は、別の `drip::Drip` で計算します。

液膜を描くには、下の面の高さに `Film::sample` の値を足します。面上の任意の位置について、滑らかに補間した厚さと傾きを返します。

`leaf::Leaves` は 1 種類の `leaf::Leaf` からなる葉の群れをシミュレーションします。葉は 1 枚ずつ、6 自由度で動く楕円形の剛体の板として扱います。プリセットの `MAPLE`、`GINKGO`、`CAMPHOR`、`BAMBOO` は代表的な SI 単位の値です。`Leaves::step_with` は布と同じように風速と衝突形状をクロージャで受け取ります。葉は散らばっているため、`at_time` ではなく `WindField::sample` を渡してください。空気の力は Andersen、Pesavento、Wang（2005）の準定常モデルを 3 次元に拡張したもので、楕円板の付加質量を含みます。軽い円板はひらひらと揺れ、重い円板は回転しながら落ちます。水中で測定された 3 種類のアルミニウム板と比べると、横方向の平均の速さは 20% 以内、沈む速さと回転の速さは 2 倍以内の差に収まりました。既定の 1 フレーム 16 サブステップは風速 10 m/s 程度までに向きます。嵐の中では軽い葉の回転が遅くなりすぎるため、64 に増やしてください。葉 8 枚ごとの固定した組と正確に丸められる演算だけを使うため、スレッド数を変えてもビット単位で同じ結果になります。計算に失敗した場合は元の状態を保持します。`Leaves::step_with` は葉どうしの接触を扱いません。接触は `Leaves::step_with_contacts` が加え、`foliage` が輪郭、葉脈、透け方を与えます。葉のしなりと渦の放出は扱いません。`Leaves::to_blade` はワールド座標を葉の座標系に変換するため、そこで `sdf::sd_leaf_y` など任意の SDF を使って葉の形を与えられます。

`gpu::Gpu` は WGSL カーネルを実行します。利用には cargo の feature `wgpu` が必要です。`Gpu::open` はハードウェア GPU を選び、使う前に 1,024 点のノイズを CPU の結果と照合します。該当する GPU がなければエラーを返すので、呼び出し側は CPU に切り替えれば同じビットを得られます。`Gpu::step_particles` の結果は `ParticleField::step` とビット単位で一致します。ステップ間も粒子は GPU 上に残るので、多くの時刻をまとめて渡してください。`Gpu::fbm3` は多数の点のノイズを一括で計算します。

`Gpu::render` は組み込みシーンを描き、CPU と同じ `DualRenderOutput` を返します。シーンの公開フィールドは自由に変更できます。通常の `f32` で計算するため、結果は CPU に近いだけで、ビットは一致しません。`RenderOptions` のうち対応するのは、領域、シャッター、動くカメラ、露出、トーンマッパーです。それ以外を指定するとエラーを返します。`qa::ParityReport::compare` は、同じフレームの 2 つの描画の差を測ります。

粒子数やステップ数が多い場合は、粒子と時刻の配列を確保する前に `Gpu::check_particle_batch(particles, steps)` でデバイスのサイズ制限を確認してください。ステップが拒否された場合は、再試行の前に入力を確認してください。CPU の `ParticleField::step` は更新値が不正だとパニックになります。

独自の WGSL モジュールは `Gpu::kernel` でコンパイルし、**同じ `Gpu` インスタンス**の `Gpu::launch` で実行します。要素数とパス数がともに正ならデータを 1 ワード以上渡し、配列の範囲内で読み書きします。各要素が書き込めるのは、ほかの要素が読み書きしないワードだけです。カーネルが要素を拒否すると、エラーは最初に失敗したパスの最小の要素番号を示し、入力は変更されません。

ビットの一致が必要なカーネルでは、`f32` の演算を直接書かないでください。WGSL では、非正規化数を 0 にするか、積と和を融合するか、どちらの方向に丸めるかがドライバに任されています。代わりに、次のどちらかのモジュールをカーネルに組み込みます。使える関数は同じで、どちらも CPU と同じビットを返します。

- `gpu::EXACT` は IEEE 754 の加減乗除と平方根を `u32` 演算だけで計算します。`u32` 演算の結果はどの GPU でも一つに決まります。その代わり、`f32` 演算 1 回につき数十回の整数演算が必要です。
- `gpu::NATIVE` は加算、減算、乗算にネイティブの `f32` を使うため、より高速です。演算結果をコンパイラから隠し、ドライバによる融合や並べ替えを防ぎます。非正規化数を 0 にする処理やオーバーフローで結果が変わりうる要素には印を付け、同じパスの中で `gpu::EXACT` を使って計算し直します。

`gpu::NATIVE` を使うカーネルでは、最後の演算より後、最初の書き込みや `fail` の呼び出しより前に `if retry(item) { return; }` を置いてください。この行がないカーネルは、疑わしい結果が出た時点で拒否されます。`Gpu::open` は 12,688 組の値でデバイスの丸めを CPU と照合します。1 組でも違えば `Gpu::native` は false を返し、このモジュールは `gpu::EXACT` に置き換わります。速度を比較するときは、`Gpu::set_native(false)` で同じ状態にできます。

`gpu::NOISE` はどちらのモジュールとも組み合わせられます。`Gpu::fbm3` と `Gpu::step_particles` は `gpu::NATIVE` を使います。WGSL ファイルは `math::fbm3`、`WindField`、`ParticleField::step` と同じ演算を同じ順序で行うため、変更するときは必ず両方をそろえてください。

### 水・運動・音の連動

`shishi_odoshi::ShishiOdoshi::new(Tube::BAMBOO)` で開始します。`step_with` に渡すクロージャはサブステップごとに時刻（秒）と傾き（ラジアン）を受け取ります。筒に入る流量を m³/s で返し、水が口を外れたら 0 を返してください。`TubeStep::default()` は 1/30 秒を 32 サブステップで進めます。水面は水平と仮定し、流入する水の勢いが筒に与える力は無視します。`Tube::tipping_volume` は支点の摩擦がない場合の値です。摩擦があると傾き始めるのが遅くなります。計算に失敗した場合は元の状態を保持します。

描画には `angle()`、`water_level()`、`outflow()` を使います。`poured()` は流出した水の累積体積です。`strikes()` の各衝突を `Strike::blow` で変換し、`Tube::modes()` とともに `audio::ring` に渡します。得られた 48 kHz のモノラル音声を左右に振り分け、`audio::save_wav` で保存します。共鳴は竹筒の壁と空の筒内の空気をモデル化し、減衰には推定値を使います。運動と音声の計算にはそれぞれ CPU の 1 スレッドを使います。

### モジュール構成

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/plates/modules-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/plates/modules-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/plates/modules-dark.svg">
  <img src="images/plates/modules-light.svg" width="100%" alt="モジュールの対応表。行が列を使う。土台、形、動き、音、絵の5群に分かれ、ほとんどの点は自分の群より左にある。">
</picture></p>

行が列を使います。行を横に読むと、そのモジュールが何に依存しているかが分かります。図は v0.2.0 時点のモジュールを示します。以下の表には、その後に追加したものも載せています。

| モジュール | 責務 |
|---|---|
| `src/main.rs` | CLI コマンド、入力検証、出力ファイル名の決定 |
| `src/backend.rs` | `ComputeBackend` トレイト＆`CpuRayonBackend`（CPU） |
| `src/math.rs` | `Ray`、`Aabb`、決定論的 PCG ハッシュ、2D/3D ノイズ＆fBM、`Vec3SoA` |
| `src/math/portable.rs` | どのプラットフォームでも同じビットを返す `sin`、`cos`、`tan`、`exp`、`powf` |
| `src/camera.rs` | 物理ベース `Camera` と滑らかな `OrbitTrajectory` |
| `src/sdf.rs` | 構成可能な SDF プリミティブ、カプセルの木構造、スムーズブーリアン、スフィアトレーシング、四面体法線、曲率、厚さ、ソフトシャドウ |
| `src/field.rs` | Warp に着想を得た物理フィールド `WindField`、`WaveField`、`CloudField`、SoA `ParticleField` |
| `src/cloth.rs` | 生地のプリセット `Fabric` と XPBD ソルバー `Cloth`（固定点、風の抗力、SDF との接触と摩擦） |
| `src/cloth/layered.rs`、`src/cloth/contact.rs` | 重ねた布と動く体を互いに貫通させない `LayeredClothWorld` と、完成したメッシュの検査 |
| `src/strand.rs` | 繊維のプリセット `Fiber` と、糸や髪の毛のソルバー `Strands`（固定点、風の抗力、SDF との接触と摩擦） |
| `src/yarn.rs` | 糸 8 本ずつの伸びと曲げを解く非公開のソルバー。布と糸で共用 |
| `src/leaf.rs` | 葉のプリセット `Leaf` と、風の中の薄い板を扱う剛体ソルバー `Leaves`（SDF との接触と摩擦） |
| `src/shishi_odoshi.rs` | 形状のプリセット `Tube` と、水がたまって傾き、空になって石を打つ竹筒のソルバー `ShishiOdoshi`（水の収支、支点まわりの運動、衝突と共鳴） |
| `src/film.rs` | 液体のプリセット `Liquid` と、壁、床、天井を流れて平らになる薄い層のソルバー `Film` |
| `src/subsurface.rs` | 皮膚の色素 `Skin`、多層の拡散ソルバー `Subsurface`、半透明の物体のシェーディング |
| `src/snow.rs` | 塊になって降る湿った雪 `Snowfall`、上を向いた面を覆う雪 `SnowCover`、雪の内部の光ときらめきを描く `SnowSurface` |
| `src/gpu.rs` | feature `wgpu`：ビット照合つきの GPU 選択 `Gpu`、カーネル `Kernel` の実行、ノイズの一括計算、粒子の更新 |
| `src/gpu/render.rs` | feature `wgpu`：組み込みシーンをプレビュー用に描く `Gpu::render` |
| `src/gpu/*.wgsl` | `u32` またはネイティブの `f32` による正確な演算、ノイズ、粒子の更新、各カーネルの共通の枠組み、組み込みシーンのシェーダー |
| `src/heightmap.rs` | `HeightMap`。地面の上の高さで与えた面とレイの交差 |
| `src/refraction.rs` | `ClearMedium`。水などの透明な媒質の屈折、フレネル反射、吸収と、澄んだ海水のプリセット |
| `src/caustics.rs` | 波立つ水面の下の底に集まる光 |
| `src/sea.rs` | FFT で作る、さまざまな長さの波 `Sea` |
| `src/shore.rs` | 水が岩に当たる場所の気泡、泡、しぶきを上限付きのトレーサーで追い、岩の濡れも計算する `Whitewater` |
| `src/soft_tissue.rs`、`src/soft_tissue/` | feature `adult-motion`：成人アバター専用の二次的な揺れ `SwayModel` |
| `src/gait.rs` | `Gait`。歩行とジョギングの胸郭・骨盤の動きと着地を合成する |
| `src/medium.rs` | `DensityGrid` と `Medium`。単一散乱と影をもつ煙、粉じん、雲 |
| `src/fluid.rs` | `FluidGrid`。箱の中で体積を保ち、粒を運ぶ空気 |
| `src/rigid.rs` | `RigidWorld`。接触、摩擦、反発をもつ凸形の剛体 |
| `src/bvh.rs` | 箱の木 `Bvh` と、隙間のない `ray_triangle` |
| `src/foam.rs` | 液膜の色 `FilmReflectance` と、壁の泡 `Lather` |
| `src/motion.rs` | 各画素の次フレームまでの正確な動き。可視判定と面 ID を含む |
| `src/material.rs` | PBR シェーディング、プロシージャル経年劣化（コンクリート・錆・雪・濡れ砂・石灰岩）、任意の材質の濡れ、`LightingRig`、空気遠近法 |
| `src/color.rs` | リニア Rec.709 → sRGB パイプライン、AgX 着想フィルムトーンマップ、無彩色 Clay 量子化、三角ディザ |
| `src/render.rs` | ロックステップ `try_render_dual` / `render_dual`、`TimelineSchedule`（1 フレーム Beauty⇔Clay ハードカット）、PNG＆分割出力 |
| `src/audio.rs` | 自然環境音と共鳴モードによる打音の合成、48 kHz 24-bit ステレオ WAV 出力 |
| `src/audio/asmr.rs` | 降る雪と岩場の波を近くで聞く環境音 `synthesize_asmr` |
| `src/qa.rs` | Rust ネイティブの整合性／色ズレ／輝度検証と JSON レポート出力 |
| `src/qa/parity.rs` | `ParityReport`：同じフレームの 2 つの描画の PSNR、SSIM、最大差、面、奥行きの比較 |
| `src/balloon.rs` | 体積が変わらない水を包んだゴム膜 `Balloon` と破裂 |
| `src/drip.rs` | `Drip`: くびれて落ちる滴と、2 面の間の液の糸 |
| `src/slug.rs` | 粘液の上を這う `Slug` と、跡を作る `TrailPatch` |
| `src/rope.rs` | 糸どうしの接触と摩擦、ねじり、より合わせた縄 |
| `src/foliage.rs` | 葉の輪郭、葉脈、透け方 |
| `src/mesh.rs` | 滑らかな法線を持つ `TriangleMesh`、薄い殻、尖った波の水面 |
| `src/material/bsdf.rs` | クリアコート、シーン、導体、誘電体、ガラスを重ねる `Bsdf` |
| `src/surface.rs` | 手続き的な質感プリセット。空間の点から色・起伏・法線・BSDF を返し、JSON に書き出せる |
| `src/path.rs` | NEE と MIS を使う決定的なパストレーサー |
| `src/envmap.rs` | `EnvMap`: `.hdr` と OpenEXR の一部を読む正距円筒図法の HDRI 環境光 |
| `src/sampling.rs` | 画素内のサンプル点と、サンプリングを打ち切る条件 |
| `src/denoise.rs` | 少ないサンプルの描画向けの、輪郭を保つ À-Trous フィルター |
| `src/hdr.rs` | 線形画像、合成用バッファー、16 ビット PNG、Radiance HDR、OpenEXR |
| `src/post.rs` | トーンカーブの前の露出とブルーム（Beauty のみ） |
| `src/machine.rs` | コマンドライン専用（非公開）: `info`、`benchmark`、`autotune`、`parity` |
| `src/output.rs` | PNG、レポート、WAV を、書き込み完了後に指定の名前へ変更する非公開モジュール |
| `src/scenes/` | すぐ動かせる組み込みシーン（`sunset_pole_clouds`、`snow_shore_macro`） |
| `examples/cloth_drape.rs` | 4 種類の布を球に落とし、所要時間と状態のハッシュを表示して OBJ メッシュを書き出す例 |
| `examples/thread_curtain.rs` | 5 種類の繊維を球に吹きつけ、所要時間と状態のハッシュを表示して Beauty と Clay に描画する例 |
| `examples/typhoon_leaves.rs` | 3 種類の葉を柱のわきへ吹き飛ばし、所要時間と状態のハッシュを表示して Beauty と Clay に描画する例 |
| `examples/shishi_odoshi.rs` | 竹筒に水をためて傾かせて石を打たせ、打撃、所要時間、ハッシュを表示する例。同じシミュレーションから打撃音を合成して WAV に書き出し、水をこぼす様子を Beauty と Clay に描画 |
| `examples/skin_fingers.rs` | 肌の異なる 4 本の指を横からの光で Beauty と Clay に描画する例 |
| `examples/shower_film.rs` | 水、粘液、シャンプーを肌に流し、所要時間と状態のハッシュを表示して Beauty と Clay に描画する例 |
| `examples/gpu_particles.rs` | 粒子を CPU と GPU で進め、所要時間と状態のハッシュを表示し、結果が違えば失敗する例 |
| `examples/render_stages.rs` | 1 つの場面を、距離場から Beauty まで 7 段階で描く例 |
| `examples/open_water.rs` | `WaveField` を `HeightMap` で水平線まで描く例 |
| `examples/open_sea.rs` | `Sea` を `HeightMap` で水平線まで描く例 |
| `examples/clear_water.rs` | 波立つ澄んだ水の下の岩と杭を、底の光の模様とともに描く例 |
| `examples/rock_pool.rs` | 潮だまりに打ち込む波を、しぶき、泡、気泡、濡れた岩とともに描き、診断用の画像も出す例 |
| `examples/ground_cloud.rs` | 物体のまわりの地面に雲を描く例 |
| `examples/powder_slope.rs` | 粒の雲を斜面に流して描く例 |
| `examples/rolling_rocks.rs` | 斜面に岩を転がし、Beauty と Clay を描く例 |
| `examples/motion_blur.rs` | 動きのぶれの作り方を比べる例 |
| `examples/horizon_haze.rs` | 水平線の 2 種類のかすみを比べる例 |
| `examples/boulder_field.rs` | 44,000 個の岩の複製を 2 段の木で描く例 |
| `examples/smooth_cloth.rs` | 垂れた布を細分ありとなしで描く例 |
| `examples/lather.rs` | タイルの壁を滑る泡、または石けん玉 1 つを描く例 |
| `examples/moving_shapes.rs` | 2 フレームと正確な動き、検出用のずれた模様を書き出す例 |
| `examples/figure_data.rs` | 図に使う曲線、等値線、メッシュを公開 API で計算し、JSON に書き出す例 |
| `examples/water_balloon.rs` | 2 個の水風船がタイルの床に当たる様子を Beauty と Clay で描画 |
| `examples/garden_slug.rs` | ナメクジが濡れた石を這い、跡を残す |
| `examples/liquid_threads.rs` | ガラス棒から水が滴り、粘る液が糸を引く |
| `examples/twisted_rope.rs` | 棒に掛けた 19 本よりの縄。または接触の計算時間を測る |
| `examples/autumn_leaves.rs` | 葉が積もり、低い太陽を背に落ちる |
| `examples/lens_and_light.rs` | 薄肉レンズ、トーンカーブ、ブルーム、8 ビットを超えるファイル |
| `examples/surface_gallery.rs` | `surface` の手続き的な質感プリセットを球と見本板で描く |
| `examples/saved_states.rs` | フレームごとの状態を保存し、ファイルから描画 |
| `examples/impact_take.rs` | 2 個のブロックの衝突を 1 ステップ 1 ファイルに保存し、任意の順番で描く例 |
| `examples/kernel_bench.rs` | 各シミュレーションの 1 ステップを計時し、結果をハッシュ化 |
| `scripts/farm.py` | 連番を複数のマシン向けのジョブに分割 |
| `scripts/pgo.py` | 出力のバイト一致を確認するプロファイル最適化ビルド |
| `scripts/review_sheet.py` | オフラインで確認するための一覧画像と切り抜き |
| `scripts/release_check.py` | リリース前の自動検査 |
| `scripts/qa_diagnostics.py` | OpenCV（`cv2`）定量 QA ＆診断マップ生成スクリプト |
| `scripts/bench.py` | レンダリングのベンチマークと、実行・スレッド数・ビルド間のバイト単位の再現性検査 |
| `docs/figures/build.py` | README とこのガイドの図版と、7段階の絵を描き直すスクリプト |
| `tests/`, `scripts/test_*.py` | Rust 統合テスト、OpenCV とベンチマークの回帰テスト |

### 中核となる不変条件

1. **C1 · 形状**　各サンプルの交差判定は 1 回だけ行います。`SceneFrame::trace_samples` は 1 行の連続するサンプル（シャッター使用時は、隣り合う画素の同じ番号のサンプル）を受け取り、既定では `SceneFrame::trace_batch` を呼びます。`trace_batch` は 1 つずつ `SceneFrame::trace_primary` を呼びます。交差の有無と結果は、`SceneFrame::shade_sample`（既定では `SceneFrame::shade_pair`）が共有します。1 サンプルでは画素中心、4 サンプルでは 2×2 格子、それ以外では基数 2 と 3 の決定論的な Halton 列を使います。
2. **C2 · Clay**　`clay_to_u8` はディザと量子化の後で `[v, v, v]` を書き込み、全画素で `R == G == B` を保証します。
3. **C3 · タイムライン**　`TimelineSchedule::is_clay_frame` はフレームごとに片方のパスだけを選び、混ぜずに切り替えます。
4. **C4 · ハイライト**　`tonemap_agx` は sRGB 変換前に高輝度域を滑らかに圧縮し、`triangular_dither` はグラデーションの縞を抑えます。
5. **C5 · 音声**　決定論的な 2 回の処理で 48 kHz 24-bit ステレオ PCM を正規化します。CLI は一定のメモリ量で環境音を順次生成します。`audio::ring` はモノラル音声全体のバッファを返します。RMS 目標は `-17.0 dBFS`、ピーク上限は `-3.0 dBFS` です。上限を優先するため、組み込みの 30 秒音声の RMS は約 `-20 dBFS` になります。
6. **C6 · 移植可能なビット。** 正弦、指数関数、べき乗には `f32` と `f64` のメソッドではなく `math::portable` を使います。標準のメソッドは C の数学ライブラリを呼び、その丸めは OS やプロセッサで異なります。glibc 2.41 だけを見ても、FMA を備えたプロセッサでは `sinf`、`cosf`、`expf` の計 36 個の入力で結果のビットが変わります。`cargo clippy` はテスト以外での使用をエラーにします。同じライブラリを呼ぶ、または ARM64 で丸めが変わる glam のメソッド（`Quat::from_rotation_z`、`Quat::normalize` など）も対象です。`f32::min` と `f32::max` は、`0.0` と `-0.0` のどちらを返すかが決まっていません。どちらか一方に固定した 2 種類の検証用ビルドは、すべてのテストに合格し、画像と音声も一致しました。
7. **C7 · 瞬間。** シャッターを使うとき、サンプルの瞬間はサンプル番号から決まり、スレッドや呼び出し順には依存しません。

## 6. AI ワークフロー＆オーケストレーションのコツ

このリポジトリを変更するエージェントは、[AGENTS.md](../AGENTS.md) と[エージェントの作業手順](agent-workflow.md)（いずれも英語）から始めます。[14 作の再現用レシピ](../prompts/recipes.ja.md)では、しずくが離れる瞬間など、目で確かめる場面と参考になる Rust 作例をセットで紹介しています。

symplect3d を*使う*だけのエージェントは、[`skills/symplect3d/SKILL.md`](../skills/symplect3d/SKILL.md) のスキルを導入できます。ペアの描画、QA の失敗の調査、シーン API を使った画づくりを扱います。

```bash
npx skills add tuzuminami/symplect3d
```

### 6.1 階層型マルチエージェント・オーケストレーション

上位のオーケストレーター（Grok Bot、Muse、Dot、Antigravity、MuseWonder など）が演出方針、出力先、CPU の使用上限、合格条件を管理します。Codex や Claude Code には範囲を絞った実装と相互レビューを割り当てます。別の担当者が結果を再現できるよう、コマンド、フレーム番号、レポート、画像を返してもらいます。

### 6.2 OpenCV を使う視覚レビュー

Claude Opus 5.6 などのマルチモーダルモデルに、元の 2 枚、診断マップ 3 枚、電線の取り付け部と波打ち際の等倍画像を渡します。両パスが同じ交差を見逃すと、形状のズレが 0 px でも空が隙間から見えます。共通の欠陥があれば交差バッファを調べます。動画のちらつきは別途作成した深度マップやオプティカルフローでも追跡できます。[`scripts/review_sheet.py`](../scripts/review_sheet.py) は、こうしたレビュー用の一覧画像と切り抜きを PNG だけから作ります。

### 6.3 段階的な QA と反復

- 4K で 900 フレームを描画する前に、640×360 または 960×540 で 0、270、450、780 フレームと各カットの前後を確認します。
- 共有環境では `CARGO_BUILD_JOBS=2` と `RAYON_NUM_THREADS=2` を設定します。ジョブごとに出力先を分け、Linux では `flock` で重いレンダリングを直列化します。
- 同一条件で `geometry_hash` を比較します。対象は各画素の最初のサンプルのサーフェス ID と、この 2 シーンでは 0.1 mm 単位に丸めた深度です。一致しても、それ以外の変化は検出できません。
- `cargo test --test render serial_and_rayon` で、Rayon の 1、2、4 スレッドによる描画と粒子の更新を逐次実行と比較します。両パスの RGB バッファ、サーフェス ID、丸め前の深度、粒子の位置と速度がビット単位で一致することを確認します。布は `cargo test --test cloth`、重ねた布は `cargo test --test layered_cloth`、糸は `cargo test --test strand`、皮膚は `cargo test --test subsurface`、葉は `cargo test --test leaf`、液膜は `cargo test --test film`、ししおどしは `cargo test --test shishi_odoshi` で同様に確認します。
- `cargo test --features wgpu --test gpu` で、その環境のすべてのアダプタについて GPU カーネルの結果が CPU とビット単位で一致することを確認します。アダプタがなければスキップします。`SYMPLECT3D_REQUIRE_GPU=1` を設定すると、スキップせずに失敗します。`--test gpu_render` は同じ条件で、GPU の描画が `ParityReport` の許容範囲で CPU と一致することを確認します。
- `NEEDS_FIX` の場合は該当フレームを特定し、回帰テストを追加して再描画します。レポートと等倍画像を確認してから `PASS` にします。

### 6.4 テクスチャと外部素材

[画づくりのコツ: まず形、次に表面](craft-tips.ja.md)では、手続き的なテクスチャと画像生成テクスチャ、外部素材の探し方、使う前の確認方法を扱います。形、色、シェーダー、光が先です。テクスチャがなくても形が成り立つかは Clay パスで確かめます。

同ページの「パブリックドメイン献呈」は [CC0 1.0 Universal](https://creativecommons.org/publicdomain/zero/1.0/) を指します。これは、法律が認める範囲で著作権と関連する権利を放棄するものです。商標権と特許権は放棄されず、第三者の権利も処理されません。素材ごとにライセンスを確認し、外部のファイルはリポジトリの外に置いて、入手元を記録してください。

## 7. ロードマップ

- **v0.1.0** では CPU レンダラー、物理フィールド、2 シーン、音声、タイムライン CLI、OpenCV 診断、3 言語のドキュメントを公開しました。
- **v0.2.0** では、澄んだ水で曲がる光、海、煙と雲、空気の流れ、剛体、動きのぶれ、三角形の網と大量の配置、泡、画面上の動きをライブラリに追加し、それぞれの例を用意しました。
- **v0.3.0** では、水風船、ナメクジ、滴と糸を引く液、縄、触れ合う葉、環境マップに対応したパストレーサー、層を重ねた材質、適応サンプリング、デノイズ、HDR 出力、機械が読める CLI、複数マシンでの描画を追加しました。Beauty のライティングも変わります（[CHANGELOG](../CHANGELOG.md)）。
- **v0.4.0** では、岩に当たる水のしぶき、泡、気泡と濡れた岩、動く体が貫通しない重ね着の布、前のフレームと背景の動きおよび有効性のマスク、balanced の音声プロファイル、衝突の保存、エージェント用スキル、`adult-motion` を有効にした場合の成人アバターの二次的な揺れを追加しました。既定の画像と音は v0.3.0 とバイト単位で同じです。
- **v0.5.0** では、`wgpu` を有効にした場合の組み込みシーンの GPU 下見と比較、`verify` で照合できるレンダリングの証明、降る雪と積もる雪、澄んだ海水、濡れた石、近くで聞く 2 つの環境音、手続き的な歩き方と表面、制作のコツを追加しました。CPU の既定の出力は v0.4.0 とバイト単位で同じです。
- **作業中:** 1 ビットも変えない高速化（[#1](https://github.com/tuzuminami/symplect3d/issues/1)）。
- **今後の検討:** 流体として解く砕ける波。方向性であり、時期は決めていません。

## クレジットと謝辞

- **移植したコードとデータ。** `soft_tissue`（feature `adult-motion`）は、mino-minomushi（るー、`@ru__ru__ru__ru`）による [NatuPy](https://github.com/mino-minomushi/NatuPy)（MIT）の Rust 移植です。正弦、余弦、指数関数、べき乗は [Arm Optimized Routines](https://github.com/ARM-software/optimized-routines)（MIT）に従います。
- **設計の着想のみ（コードと素材は含みません）。** Yong Su 氏の [Intertidal](https://github.com/jeantimex/Intertidal)（MIT）、Nullframe, Inc. の [Physika](https://github.com/voyager-so/physika)（MIT OR Apache-2.0）、Jingyu Zhou、Chenyang Zhou、Junjie Cao、Miles Macklin、Anka He Chen の各氏による [NeDO](https://github.com/zhojyu/nedo)（Apache-2.0）。
- **コミュニティによる検証。** `@kininarunote34`（きになるノート LAB）さんには、Linux の Ryzen 9 5950X（32 スレッド）で検証し、`--motion` と `audio` への意見をいただきました。`@proxyhikaru` さんには、Windows 11 の Core i7-13620H で CPU のみの描画と独自シーンを検証していただきました。JukaStudio さんは、Rust 1.85.1 と CPU を使い、Linux（4 スレッド）と Windows の Ryzen 7 9700X（16 スレッド）で v0.3.0 を検証し、Blender 4.5.9 LTS の Cycles（CPU）とも比較してくださいました（[#132](https://github.com/tuzuminami/symplect3d/issues/132)）。
- **AI ワークフロー。** このプロジェクトの開発には、Codex Astra、Claude Opus 5.6、Claude Sonnet 5.6、Gemini 4 Neon が参加しています。

固定したコミットとライセンスは [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md) にまとめています。

## コントリビューション

Issue とプルリクエストはどなたでも歓迎します。AI を使って作成したものも歓迎します。事前に実行する検査は [CONTRIBUTING.md](../CONTRIBUTING.md) を参照してください。

## ライセンス

MIT License — 詳細は [LICENSE](../LICENSE) を参照してください。

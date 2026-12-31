<h1 align="center">symplect3d</h1>

<p align="center"><i>Mathematics as Truth. Motion as Art.</i></p>

<p align="center"><a href="#cover-film"><picture>
  <source type="image/webp" srcset="docs/images/cover-film.webp">
  <img src="docs/images/cover-film.jpg" width="100%" alt="黒く光る岩場に砕ける波。">
</picture></a></p>

<h3 align="center"><a href="#cover-film">▶ 表紙映像を見る（15秒・音あり）</a></h3>

<a id="cover-film"></a>

https://github.com/user-attachments/assets/f676bf66-6932-4edc-9169-6775276110dd

<p align="center"><sub>表紙映像：同じ岩場の海岸を、Beauty と Clay で描いたもの。</sub></p>

<h3 align="center">NVIDIA の GPU が無くても楽しめる 3D</h3>

<p align="center">symplect3d は、数式だけから絵と映像を描く 3D エンジンです。普通の CPU で動きます。<br>描くたびに、完成した絵と、その下にある粘土模型のような絵が、2 枚一組でできあがります。</p>

<p align="center"><a href="README.md">English</a> · <b>日本語</b> · <a href="README.zh-CN.md">简体中文</a><br><br>
<a href="https://github.com/tuzuminami/symplect3d/actions/workflows/checks.yml"><img src="https://github.com/tuzuminami/symplect3d/actions/workflows/checks.yml/badge.svg" alt="Checks"></a></p>

**はじめての方**は、このまま読み進めてください。すぐ試すなら[最初の 1 枚を描く](#最初の-1-枚を描く)へ。<br>**詳しく知りたい方**は、[詳しいガイド](docs/guide.ja.md)へ。全コマンド、数式とコードの対応、実測値があります。

## エンジンのみか、opt-in モデル・外部 CC0 素材も使うか

プロジェクトに何を取り込むかを選べます。既定はエンジンのみです。

| 選び方 | 追加されるもの | ライセンス |
| --- | --- | --- |
| [エンジンのみ](#1-エンジンのみ既定)（既定） | Rust 製のエンジン | MIT。Cargo の依存ライブラリは、それぞれの寛容型ライセンス |
| [エンジン + opt-in の機能](#2-エンジン--opt-in-の機能) | `--features wgpu`、`--features adult-motion` | MIT（`wgpu` は緩やかな条件の Cargo 依存ライブラリを追加し、`adult-motion` は NatuPy の表示が必要） |
| [外部の CC0 素材](#3-外部の-cc0-素材symplect3d-の外に置くもの) | ご自身で取得するファイル | CC0 1.0（各作者） |

### 1. エンジンのみ（既定）

```bash
git clone https://github.com/tuzuminami/symplect3d.git
cd symplect3d
cargo build --release
```

ライブラリとして使う場合は、ご自身のプロジェクトで次を実行します。symplect3d は crates.io に公開していないため、Cargo は Git のタグから取得します。

```bash
cargo add symplect3d --git https://github.com/tuzuminami/symplect3d --tag v0.5.0
```

既定のビルドが直接依存するのは `crc32fast`、`glam`、`png`、`rayon` の 4 つで、`wgpu` と `adult-motion` は無効です。symplect3d は、3D メッシュのファイル、画像テクスチャ、モーションのファイルを同梱していません。独自コードは MIT で、Arm Optimized Routines から移植した部分も MIT です（[表示](LICENSES/Arm-MIT.txt)）。直接・間接の依存ライブラリは MIT、Apache-2.0、Zlib、0BSD のいずれかの条件を宣言しており、[LICENSES/dependencies.txt](LICENSES/dependencies.txt) に一覧があります。

clone したフォルダで、お手元の環境でも確認できます（Python 3.10 以上）。

```bash
python3 scripts/check_provenance.py --check        # ソースのファイルと第三者の表示（オフライン）
python3 scripts/check_provenance.py --check-deps   # Cargo の依存ライブラリが宣言するライセンス
cargo tree --depth 1 --edges normal                # 既定のビルドが直接依存するもの
```

### 2. エンジン + opt-in の機能

2 つの feature はどちらも既定で無効で、個別に選びます。

```bash
cargo build --release --features wgpu           # GPU での下見と比較
cargo build --release --features adult-motion   # 二次的な揺れ
```

`wgpu` は `wgpu` と `pollster` の crate とその依存ライブラリを追加します。実行には Metal、Vulkan、DirectX 12 のいずれかに対応した GPU が必要です。追加される依存ライブラリの緩やかな条件は [LICENSES/dependencies.txt](LICENSES/dependencies.txt) に一覧があり、Apache-2.0、ISC、Unicode-3.0、1 つの crate では CC0-1.0 も含みます。[GPU 検証の手引き](docs/gpu-verification.ja.md)を参照してください。

**▶ ブラウザから NVIDIA GPU で試す：**[Google Colab の手順書](examples/colab/README.ja.md)は、Colab をはじめて使う方向けに書いています。

二次的な揺れをご自身のプロジェクトで使う場合は、次を実行します。

```bash
cargo add symplect3d --git https://github.com/tuzuminami/symplect3d --tag v0.5.0 --features adult-motion
```

`symplect3d::soft_tissue` が加わります。成人であることを明示的に確認したアバター専用です。`mino-minomushi` 氏の [NatuPy](https://github.com/mino-minomushi/NatuPy) の `400_bra` を移植したもので、MIT、Copyright (c) 2026 るー (`@ru__ru__ru__ru`) です。全文は [LICENSES/NatuPy-MIT.txt](LICENSES/NatuPy-MIT.txt) にあります。第三者の検証用 CSV は同梱していません。係数ファイル `src/soft_tissue/400_bra.bin` はどちらの場合も取得するソースに含まれますが、ビルドに組み込まれるのはこの feature を有効にしたときだけです。

### 3. 外部の CC0 素材（symplect3d の外に置くもの）

`symplect3d` の crate とリポジトリに外部の 3D 素材は入っておらず、このリポジトリのコマンドが素材をダウンロードすることもありません。エンジンだけを使う場合、素材が手元に届くことはありません。

このリポジトリの外で作る紹介映像では、Human Base Meshes bundle v1.4.1 のようなメッシュを使えます。作者は Blender コミュニティと Blender Studio（写実的なメッシュの作者名は Dan Ulrich 氏）、ライセンスは [CC0 1.0 Universal](https://creativecommons.org/publicdomain/zero/1.0/) です。同じアーカイブを使う場合は、clone の外のフォルダに取得し、開く前に照合してください。

```bash
mkdir ../human-base-meshes && cd ../human-base-meshes
curl -LO https://download.blender.org/demo/asset-bundles/human-base-meshes/human-base-meshes-bundle-v1.4.1.zip
shasum -a 256 human-base-meshes-bundle-v1.4.1.zip   # Linux では sha256sum
```

結果は `811f43accbb31a88266d932f8f5563b2d13586fca0ba2693aad1f5fe582b3515` になります。この値は 2026-12-30 に公式の配布ファイルから本プロジェクトで計算したもので、Blender が公開しているチェックサムではありません。`.blend` ファイル内の説明文は、収録素材を CC0 としています。同じファイルには「Rain Rig」を CC BY 4.0（Blender Foundation、cloud.blender.org）とするテキストもあるため、両方を確認したうえで利用してください。作品には CC0 1.0 と作者名を記載してください。

symplect3d には `.blend` を読む機能がありません。ご自身のコードから、頂点と三角形の配列を `mesh::TriangleMesh` に渡します。Blender のアドオンは、GPL のものを含めて必要ありません。

## 目的別・最初の 1 コマンド

リポジトリを clone したフォルダで実行します（[取得の手順](#最初の-1-枚を描く)）。絵は `out/` にできます。

| やりたいこと | コマンド |
| --- | --- |
| 1 枚の絵ができるまでを段階ごとに見る | `cargo run --release --example render_stages` |
| 内蔵シーンを Beauty と Clay で描く | `cargo run --release -- render --scene pole --samples 4 --out out/pole` |
| 水風船が割れる瞬間を見る | `cargo run --release --example water_balloon -- --scene burst 960 540 4 out/balloon` |
| ナメクジと、その通り道を見る | `cargo run --release --example garden_slug -- 1 960 540 4 out/slug` |
| レンズのぼけ、ブルーム、HDR のファイルを試す | `cargo run --release --example lens_and_light` |
| 自分のパソコンで描画にかかる時間を知る | `cargo run --release -- benchmark` |

## 1 回の計算から、2 枚の絵

<p><picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/images/versus.jpg">
  <img src="docs/images/versus.webp" width="100%" alt="岩の海岸。境界線が画面を横切り、左側に完成した絵、右側に同じフレームの灰色の粘土のような絵が見える。">
</picture></p>

左が完成した絵の **Beauty**、右が同じ瞬間から色と質感を取り除いた **Clay** です。何がどこに見えるかの計算は 1 回だけで、その結果を 2 通りに塗り分けます。だから輪郭は決してずれません。絵に違和感があるとき、Clay を見れば、原因が形なのか塗りなのかが分かります。

## 水、氷、雪、岩

<p align="center">
  <img src="docs/images/gallery/11-waterfall.jpg" width="98.5%" alt="木の台に載った庭園模型のような、苔むした岩の小さな滝。">
  <img src="docs/images/gallery/04-shampoo.jpg" width="49%" alt="緑のタイルを伝うシャンプーの泡としずく。">
  <img src="docs/images/gallery/05-rocks.jpg" width="49%" alt="土ぼこりを上げて石の斜面を転がる大岩。">
  <img src="docs/images/gallery/02-coast.jpg" width="32.3%" alt="重い雲の下に岩の柱が立つ海岸。">
  <img src="docs/images/gallery/03-tropical.jpg" width="32.3%" alt="白い砂とヒトデが透けて見える浅瀬。">
  <img src="docs/images/gallery/07-glacier.jpg" width="32.3%" alt="氷河の先端から海へ崩れ落ちる氷。">
  <img src="docs/images/gallery/06-avalanche.jpg" width="49%" alt="木々の間を走る粉雪の雪崩。">
  <img src="docs/images/gallery/01-shoreline.jpg" width="49%" alt="濡れた砂にレース模様を描く波の泡。">
  <br><sub>滝 · 泡としずく · 転がる岩 · 海岸 · 南国の浅瀬 · 氷河 · 雪崩 · 波打ち際</sub>
</p>

symplect3d を土台にして作った 8 点の作例です。描画、見えるものの判定、書き出し、検査はエンジンの仕事です。一方、質感や動きの多くは作例ごとに自作したもので、**そのソースはこのリポジトリにはありません**。

[10 枚の絵と現存する依頼文](prompts/README.ja.md)をまとめました。水風船の破裂、庭のナメクジ、[雨のウッドデッキのナメクジ](prompts/recipes.ja.md#雨のウッドデッキのナメクジ)まで、[そのまま使える再現用レシピ 14 作](prompts/recipes.ja.md)も試せます。

## 1 枚の絵ができるまで

<p><picture>
  <source media="(max-width: 600px)" srcset="docs/images/stages-narrow.jpg">
  <img src="docs/images/stages.jpg" width="100%" alt="水に立つ石の輪の絵を縦に7つに分けた図。左から距離、歩数、深度、法線、Clay、光、Beauty。">
</picture></p>

水に立つ石の輪を、制作の 7 つの段階で切り分けました。この場面はすべてこのリポジトリにあり、[コマンド 1 つ](#最初の-1-枚を描く)で 7 枚とも描けます。

1. **距離** — 空間のどの点も、一番近い表面までの距離を知っています。
2. **歩数** — 視線はその距離だけ前へ進み、何かに触れるまで繰り返します。明るい所ほど歩数が多い所です。
3. **深度** — 視線が触れるまでに進んだ長さです。
4. **法線** — 面がどちらを向いているかを、色で表しています。
5. **Clay** — 灰色の光だけを当てた、形そのものです。
6. **光** — 材質、太陽、空、影を加えます。明るすぎる所は、まだ白く飛んでいます。
7. **Beauty** — 明るさを画面に収まる範囲へなだらかに整えて、完成です。

絵と動きは、オーナーと AI エージェントが想像して組み立てたものです。オーナーの説明によると、最初の依頼は GrokBot に渡し、Codex の GPT-6.3-Astra に実装させる形でした。すぐに Astra と Claude Opus が GrokBot 側の仮想マシンに合う内容へ書き直し、実装が進みました。詳しくは[出発点になった依頼文](prompts/origin/README.ja.md)をご覧ください。

## このリポジトリで描ける絵

上の 8 点の作例と違い、**ここにある絵は、全部このリポジトリの例で描けます**。コマンドは、[最初の 1 枚を描く](#最初の-1-枚を描く)で取得したフォルダーで実行します。画像は指定した `out/` の下にできます。

### 水平線まで続く海

<p><img src="docs/images/examples/open-sea.jpg" width="100%" alt="水平線まで続く青い海。右奥の空が明るく、波がその光を反射している。"></p>

大きさの違う波を足して海面を作り、遠くでは画素に写らないほど細かい波を省いて、ちらつきを抑えます。

```bash
cargo run --release --example open_sea -- 1 1280 720 8 out/open_sea
```

### 澄んだ浅瀬

<p align="center">
  <img src="docs/images/examples/clear-water.jpg" width="100%" alt="澄んだ浅瀬を上から見た絵。赤と白の杭が水面で折れ曲がって見え、砂の底に網目の光が揺れる。岩と砂の岸もある。">
  <img src="docs/images/examples/clear-water-clay.jpg" width="49%" alt="同じ浅瀬の Clay。水面が灰色の不透明な面になり、波の起伏だけが見える。">
  <img src="docs/images/examples/clear-water-below.jpg" width="49%" alt="水の奥の Clay。水中の杭と岩と底の光の模様を灰色で描いたもの。">
</p>

水に入った光と視線は曲がり、底には網目の光ができます。左下は水面の形を見る Clay、右下は水の向こうに見えるものの Clay です。

```bash
cargo run --release --example clear_water -- 1280 720 16 out/clear_water
```

### 地面を這う雲

<p><img src="docs/images/examples/ground-cloud.jpg" width="100%" alt="地面を這う白い雲の中に、橙の輪、灰色の柱、青い球が立っている。"></p>

雲は細かなマス目に入れた濃さで表します。物は雲に影を落とし、雲は地面に影を落とします。

```bash
cargo run --release --example ground_cloud -- 1280 720 8 out/ground_cloud
```

### 斜面を転がる岩

<p><picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/images/examples/rolling-rocks.jpg">
  <img src="docs/images/examples/rolling-rocks.webp" width="100%" alt="大小の岩が、土の斜面を転がり落ちていく短いアニメーション。">
</picture></p>

大きさの違う岩がぶつかりながら転がり、やがて止まります。コマンドは、そのうちの 1 コマを描きます。

```bash
cargo run --release --example rolling_rocks -- 120 120 1 1280 720 out/rolling_rocks
```

### 岩だらけの斜面

<p><img src="docs/images/examples/boulder-field.jpg" width="100%" alt="大小の灰色と茶色の岩が斜面一面に広がり、地平線に向かってかすんでいく。"></p>

数種類の岩の形を、何万か所にも置いています。視線が最初にぶつかる三角形は、箱を木の形に重ねた仕組みで探します。

```bash
cargo run --release --example boulder_field -- 1280 720 16 out/boulder_field
```

### タイルの壁の泡

<p><img src="docs/images/examples/lather.jpg" width="100%" alt="青緑のタイル張りの壁に、無数の小さな泡でできた白い泡の塊と水滴がある。"></p>

泡は一粒ずつ動きながら、塊になって壁を滑り落ちます。膜の色は光の干渉で決まります。

```bash
cargo run --release --example lather -- 1 1280 720 16 out/lather
```

### 動きのぶれ

<p><img src="docs/images/examples/motion-blur.jpg" width="100%" alt="4 分割の比較図。左上はぶれなし、右上はざらついたぶれ、左下は円が数個に分かれて見えるぶれ、右下は滑らかなぶれ。"></p>

左上から順に、ぶれなし、光線ごとにばらばらの時刻、サンプルごとに時刻を決める方法の 4 サンプルと 16 サンプルです。エンジンの `--shutter` は下の段の方法で、ざらつきが出ない代わりに、速い物はサンプル数だけの像に分かれます。

```bash
cargo run --release --example motion_blur -- out/motion_blur
```

### ししおどし

<p><img src="docs/images/examples/shishi-odoshi.jpg" width="100%" alt="水が竹筒に注ぎ、石の鉢と石が草地に置かれたししおどし。"></p>

竹筒から流れ出る水が最も多いコマを描き、打音の WAV ファイルも書き出します。

```bash
cargo run --release --example shishi_odoshi -- 20 1280 720 4 out/shishi_odoshi
```

## 絵の裏側にある考え方

ここに数式は出てきません。図の曲線や形は、エンジンが実際に計算した結果から描いています。数式とコードは、それぞれのリンク先にあります。

### 円で歩く

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/images/plates/march-narrow-dark.svg"><source media="(max-width: 600px)" srcset="docs/images/plates/march-narrow-light.svg"><source media="(prefers-color-scheme: dark)" srcset="docs/images/plates/march-dark.svg">
  <img src="docs/images/plates/march-light.svg" width="100%" alt="1つの目から出る2本のレイを横から見た図。レイに沿って並ぶ円は、安全に進める距離を示す。1本は歩幅を縮めながら岩に当たり、もう1本は棒の下を抜けて何にも当たらない。">
</picture></p>

円は「この中には何もない」と分かっている範囲です。円の縁まで進んで、また尋ねる。これを繰り返すと、表面を突き抜けることなくたどり着けます。<br>[数式で読む →](docs/guide.ja.md#42-距離場とスフィアトレーシング)

### 溶け合う形

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/images/plates/union-narrow-dark.svg"><source media="(max-width: 600px)" srcset="docs/images/plates/union-narrow-light.svg"><source media="(prefers-color-scheme: dark)" srcset="docs/images/plates/union-dark.svg">
  <img src="docs/images/plates/union-light.svg" width="100%" alt="2つの円を、3通りの k でつないだ図。0 では離れたまま、0.5 では細い首ができ、1.0 では1つの塊に溶け合う。破線は元の円。">
</picture></p>

2 つの形を近づけると、水滴のようにつながります。どれだけつながりやすいかは、数字 1 つで決まります。<br>[数式で読む →](docs/guide.ja.md#43-滑らかな和)

### ノイズから雲へ

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/images/plates/clouds-narrow-dark.svg"><source media="(max-width: 600px)" srcset="docs/images/plates/clouds-narrow-light.svg"><source media="(prefers-color-scheme: dark)" srcset="docs/images/plates/clouds-dark.svg">
  <img src="docs/images/plates/clouds-light.svg" width="100%" alt="ノイズが雲になるまでの4段階。元のノイズ、層の上下を薄めたもの、しきい値を超えた部分、細かいノイズで縁を削ったもの。">
</picture></p>

でたらめな濃淡から濃い所だけを残し、もっと細かい濃淡で縁を削ります。残ったものが雲に見えてきます。<br>[数式で読む →](docs/guide.ja.md#45-ノイズと雲)

### 足し算でできた海

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/images/plates/waves-narrow-dark.svg"><source media="(max-width: 600px)" srcset="docs/images/plates/waves-narrow-light.svg"><source media="(prefers-color-scheme: dark)" srcset="docs/images/plates/waves-dark.svg">
  <img src="docs/images/plates/waves-light.svg" width="100%" alt="大きなうねり、斜めに交わる短いうねり、細かなさざ波を足すと、1つの水面になる。泡は波の頂の近くに現れる。">
</picture></p>

大きなうねり、斜めに交わる短いうねり、細かなさざ波。3 つを足すと水面になります。<br>[数式で読む →](docs/guide.ja.md#46-波の重ね合わせ)

### 暴走しない動き

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/images/plates/phase-narrow-dark.svg"><source media="(max-width: 600px)" srcset="docs/images/plates/phase-narrow-light.svg"><source media="(prefers-color-scheme: dark)" srcset="docs/images/plates/phase-dark.svg">
  <img src="docs/images/plates/phase-light.svg" width="100%" alt="揺れるおもりを、位置と速度の平面に描いた図。陽的オイラー法は外へ広がる渦になり、エネルギーは60歩で約10倍に増える。このエンジンの半陰的な方法は閉じた輪にとどまり、エネルギーは小さく揺れるだけ。">
</picture></p>

コンピューターは動きを細かい刻みで計算するため、小さな誤差がたまります。古い速度で動かすと、揺れるおもりの勢いは増え続けます。先に速度を更新すれば、揺れは揺れのまま続きます。後者のような方法を「シンプレクティック」と呼び、symplect3d の名前もこの言葉に通じています。青い輪がこのエンジンの粒子の動かし方、橙の渦は比較のために描いた古い速度の方法です。<br>[数式で読む →](docs/guide.ja.md#47-積分法と名前)

### 布は糸の網

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/images/plates/cloth-narrow-dark.svg"><source media="(max-width: 600px)" srcset="docs/images/plates/cloth-narrow-light.svg"><source media="(prefers-color-scheme: dark)" srcset="docs/images/plates/cloth-dark.svg">
  <img src="docs/images/plates/cloth-light.svg" width="100%" alt="麻の布が球に落ちる3つの瞬間。平らな状態、球に沿って折れる途中、ひだになって垂れた状態。">
</picture></p>

網を少し落とし、糸を元の長さに引き戻す。それを繰り返すだけで、ひだが自然に生まれます。<br>[数式で読む →](docs/guide.ja.md#48-布と糸)

### 音の鳴るししおどし

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/images/plates/shishi-narrow-dark.svg"><source media="(max-width: 600px)" srcset="docs/images/plates/shishi-narrow-light.svg"><source media="(prefers-color-scheme: dark)" srcset="docs/images/plates/shishi-dark.svg">
  <img src="docs/images/plates/shishi-light.svg" width="100%" alt="竹筒に水がたまり、傾き、戻って石を打つ。下は28秒間の傾きと打音で、どちらも同じシミュレーションの結果。">
</picture></p>

竹筒に水がたまり、傾き、戻って石を打ちます。傾きと音を同じ計算から作るので、竹が石に当たった瞬間に音が鳴ります。<br>[数式で読む →](docs/guide.ja.md#410-ししおどし)

### 場面から映像まで

<p><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/images/plates/pipeline-narrow-dark.svg"><source media="(max-width: 600px)" srcset="docs/images/plates/pipeline-narrow-light.svg"><source media="(prefers-color-scheme: dark)" srcset="docs/images/plates/pipeline-dark.svg">
  <img src="docs/images/plates/pipeline-light.svg" width="100%" alt="場面（Scene）→ 場（Fields）→ 1回の交差（One hit）と進み、Beauty と Clay に分かれ、検査（QA）で合流して映像（Film）になる流れ。各駅にソースファイル名がある。">
</picture></p>

場面は数式で書きます。視線をたどって何が見えるかを 1 回だけ調べ、その結果から Beauty と Clay を塗り、2 枚を照らし合わせて検査し、フレームをつないで映像にします。

詳しいガイドには、[柔らかい影](docs/guide.ja.md#44-柔らかい影)、[肌の下で広がる光](docs/guide.ja.md#49-表面下散乱)、[トーンカーブ](docs/guide.ja.md#411-トーンカーブ)、[ディザ](docs/guide.ja.md#412-ディザ)の図もあります。

## 最初の 1 枚を描く

**必要なもの** — [Rust](https://rustup.rs/) 1.85 以上（インストーラーが案内する C のリンカーを含む）と [Git](https://git-scm.com/)。グラフィックボードは不要です。<br>
**コマンド** — ターミナルに次の 3 行を入力します。初回は、ライブラリのダウンロードとビルドも行います。

```bash
git clone https://github.com/tuzuminami/symplect3d.git
cd symplect3d
cargo run --release --example render_stages
```

**できあがる画像** — `out/render_stages/` に 7 枚の絵ができます。下は `7_beauty.png` と `5_clay.png` です。最後に表示される文字は検査の結果で、`"pass": true` なら 2 枚の形が一致しています。

<p align="center">
  <img src="docs/images/stage-beauty.jpg" width="49%" alt="桃色の夕空の下、静かな水に立つ石の輪。">
  <img src="docs/images/stage-clay.jpg" width="49%" alt="灰色だけで描いた同じ輪。">
</p>

次は、2 つある内蔵シーンの 1 つ、電柱の立つ夕空を描いてみましょう。

```bash
cargo run --release -- render --scene pole --samples 4 --out out/pole
```

`out/pole/` に Beauty と Clay の画像ができます。`--scene shore` にすると雪の海岸になります。動画、音、検査の方法は、[詳しいガイド](docs/guide.ja.md#3-導入手順と使い方クイックスタート)に続きます。

### バージョン 0.5.0 で増えたもの

- **GPU での下見** — cargo feature `wgpu` を有効にしたビルドは、2 つの組み込みシーンを GPU で描き（`render --gpu`）、CPU の絵と比較できます（`parity`）。基準は引き続き CPU です。[GPU 検証の手引き](docs/gpu-verification.ja.md)を参照してください。NVIDIA GPU で実行する場合は、[Google Colab の手順書](examples/colab/README.ja.md)に沿って進めてください。
- **レンダリングの証明** — `render --proof` は設定、ビルド、すべての出力の SHA-256 を記録し、`verify` はもう一度描いてビット単位で照合します。
- **雪、海水、濡れた石** — `snow::Snowfall` と `SnowCover`、澄んだ海水の 2 色、濡れた材質と乾いた石灰岩を、自分の場面で使えます。
- **近くで聞く音** — `audio --profile asmr-snow` と `asmr-surf` は、降る雪と岩場の波の静かな環境音を合成します。
- **歩き方と表面** — `gait::Gait` は合成した歩行と軽いジョギングの動きを、`surface::Surface` はコンクリート、石、雪、漆喰、布の手続き的な表面を与えます。
- **ガイド** — [制作のコツ](docs/craft-tips.ja.md)と、[着衣ソフトボディ映像の制作 Tips](prompts/dressed-softbody-tips.ja.md) を追加しました。

CPU の既定の画像と音は、0.4.0 と 1 バイトも変わりません。今回のリリースに使った Mac では、既定のビルドで Rust のテスト 1078 件（ほかに ignored 11 件）と Python のテスト 242 件が成功しています（[実測値](docs/guide.ja.md#macos-での実測--2026-12-31-jst)）。すべての変更と制約は[変更履歴](CHANGELOG.md)にあります（英語）。

## オーナーの作品

オーナーが制作した 8 点です。**どれも内蔵シーンの出力ではありません**。内蔵シーンは、これよりずっと簡素です。雪の海岸と夕空は、オーナーが自作の専用レンダラーで制作した作品です。色の付いた絵と灰色の絵は、それぞれ別のフレームです。

<p align="center">
  <img src="docs/images/work-winter-shore.jpg" width="98.5%" alt="山並みの下、雪の浜に寄せる波。">
  <img src="docs/images/work-snow-edge.jpg" width="49%" alt="低い日差しの中、濡れた砂の上で溶けていく雪の縁。">
  <img src="docs/images/work-evening.jpg" width="49%" alt="橙と紫の雲を背にした電柱と電線。">
  <img src="docs/images/work-winter-shore-clay.jpg" width="32.3%" alt="雪の海岸を灰色で描いた Clay。">
  <img src="docs/images/work-snow-edge-clay.jpg" width="32.3%" alt="雪の縁を灰色で描いた Clay。">
  <img src="docs/images/work-evening-clay.jpg" width="32.3%" alt="電柱と雲を灰色で描いた Clay。">
</p>

<p align="center">
  <img src="docs/images/work-breaker.jpg" width="49%" alt="黒く濡れた岩に砕ける波しぶき。">
  <img src="docs/images/work-breaker-clay.jpg" width="49%" alt="同じフレームの波しぶきと岩を灰色で描いた Clay。">
</p>

岩に砕ける波。同じフレームの Beauty と Clay です。オーナーが GrokBot で制作した作品で、依頼文は残っていません。

## まだできないこと

- **砕ける波** — 海は、数式で動かす 1 枚の面で、それ自体は波が砕けません。自分の場面では、`shore::Whitewater` で水が岩にぶつかる場所にしぶきや泡を加えられます。`rock_pool` の例がその見本ですが、波は流体の計算ではなく数式で動かしています。
- **水の流れ** — 流体の計算は、箱の中の空気の流れと、それに運ばれる粒までです。流れて飛び散る水は解きません。`liquid_threads` の例が扱うのは、しずくと細い液の糸だけです。
- **壊れる岩** — 剛体の計算は、岩が転がり、ぶつかるところまでです。割れたり崩れたりはせず、積み上げた状態を静かに保つことも対象外です。
- **既存のモデルの利用** — glTF、OBJ、USD などの 3D モデルやシーンのファイル、写真の質感は読み込めません。形は Rust で書きます。外から取り込めるのは光で、自分の場面では `envmap::EnvMap` が Radiance `.hdr` や OpenEXR の HDRI 環境光を読み込みます。
- **GPU での仕上げの描画** — 仕上げの絵を描くのは CPU で、どの環境でも同じバイトになります。オプションのビルドでは、2 つの組み込みシーンの下見を GPU で素早く描けます。仕上げの絵に近いものの、バイトは一致しません。動作を確認したのは Mac 1 台だけです。自作のシーンは CPU で描きます。

水の屈折、海、雲や煙、空気の流れ、岩、三角形の網、布、糸とロープ、葉、肌、液体の膜、泡、しずく、水風船、岩の白波、ナメクジ、ししおどしは、自分の場面に組み込むための部品で、それぞれに見本のプログラムがあります。パストレーサー、環境マップ、新しい材質モデル、適応サンプリング、ノイズ除去、重ね着の布は、専用の見本がないライブラリ機能です。2 つの内蔵シーンは、どれも使っていません。

## クレジット

- **移植したコードとデータ** — `adult-motion` のモデルは、mino-minomushi 氏（るー、`@ru__ru__ru__ru`）の [NatuPy](https://github.com/mino-minomushi/NatuPy)（MIT）を Rust に移したものです。sin、cos、指数、べき乗は [Arm Optimized Routines](https://github.com/ARM-software/optimized-routines)（MIT）に基づきます。
- **設計の着想元**（コード、データ、素材は含みません） — 白波は Yong Su 氏の [Intertidal](https://github.com/jeantimex/Intertidal)（MIT）、ベイクと再生は voyager-so の [Physika](https://github.com/voyager-so/physika)（Nullframe, Inc.、MIT または Apache-2.0）、重ね着の布は Jingyu Zhou 氏らの [NeDO](https://github.com/zhojyu/nedo)（Apache-2.0）です。
- **コミュニティによる検証** — `@kininarunote34` さん（きになるノート LAB）は Linux の Ryzen 9 5950X（32 スレッド）で検証し、`--motion` と `audio` への指摘を寄せてくださいました。`@proxyhikaru` さんは Windows 11 の Core i7-13620H で、CPU のみと独自の場面で検証してくださいました。JukaStudio さんは、Rust 1.85.1 と CPU を使い、Linux（4 スレッド）と Windows の Ryzen 7 9700X（16 スレッド）で v0.3.0 を検証し、Blender 4.5.9 LTS の Cycles（CPU）とも比較してくださいました（[#132](https://github.com/tuzuminami/symplect3d/issues/132)）。
- **AI ワークフロー** — バージョン 0.5.0 は、オーナーの指揮のもと、Codex Astra、Claude Opus 5.6、Claude Sonnet 5.6、Gemini 4 Neon を使って開発しました。

著作権表示、ライセンス、参照したリビジョンは [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) にあります。

## 参加とライセンス

Issue とプルリクエストを歓迎します。AI を使って作ったものも歓迎です。事前の検査は [CONTRIBUTING.md](CONTRIBUTING.md) に、AI エージェントとの進め方は [AGENTS.md](AGENTS.md) と[エージェント向けの作業手順](docs/agent-workflow.md)に、変更の履歴は [Releases](https://github.com/tuzuminami/symplect3d/releases) にあります。symplect3d は [MIT License](LICENSE) で自由に使えます。

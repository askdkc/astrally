# 3D Face Creation Workflow

ローカルでの顔の制作、保存、修正、照合に署名、公開鍵登録、制作契約は不要。
立体は8方向、質感は5方向で検査する。外部のスタジオ認証を明示的に求められた場合だけ、
[制作契約と独立署名](ProductionGates.md)の工程を追加する。

## 頭部と髪を8方向で合わせる

顔のある `create-3d --plan` は `before_texture` に形状検査を出す。ローカル制作の
`face-workflow fit-head` は共通メッシュを変形し、無彩色のまま保存、再読込、照合する。
Blender の形状を確認してから後段の5方向の色・構造の照合へ進む。署名は不要。

### 公式の女性素体から始める

`face-workflow fit-head` と `calibrate-head` の既定値は `--base studio`。
[Blender 公式配布の Human Base Meshes v1.4.1](https://www.blender.org/download/demo-files/#assets)
の Body Female - Realistic（Dan Ulrich、CC0）を使用する。配布版の Multiresolution
レベル3から肩より上と両眼を取り出したデータを同梱している。顔、両耳、首は
一つの連続メッシュで、耳や首の区別は面のマテリアル番号に記録する。
眼球には頭部と共通の変形をかける。ボブは Astrally の独立した形状。
素体のUVと色は形状検査に含めない。保存ファイルには主要なシェイプキーがある。
画面上の左右を取り違えないよう、正面と左右の真横を同じ版で先に確認する。
再投影では目鼻口などの位置に加えて両側面の可視輪郭を使う。

[公式ZIP](https://download.blender.org/demo/asset-bundles/human-base-meshes/human-base-meshes-bundle-v1.4.1.zip)
からデータを再構築するには、展開した元ファイルと新規出力先を指定する。
抽出時は配布版の SHA-256、作者、ライセンス、彫刻レベルを照合する。

```sh
blender -b --factory-startup --disable-autoexec --python-exit-code 1 \
  -P tools/export_studio_head.py -- human_base_meshes_bundle.blend new-studio-head.npz
```

以前の独自素体を使う場合は両コマンドに `--base custom` を付ける。
テンプレートを切り替えたら形状を全方向で再検査し、異なるパラメーターセットと
検査結果を混ぜない。形状の自動検査と本人らしさの目視確認は別に記録する。

### 再現用データ

[女性の頭部の比較用資料](../examples/face-benchmark/tilt.json) を同梱した。
元の正面と右斜め前は生成原画。残り6枚は左右それぞれの補完資料で、観測写真ではない。
`eight.json` は水平カメラ、`tilt.json` は元の画像、領域、対応点を保ったまま、
正面を固定し、別途推定したカメラを保存した比較用の版。結果を混ぜない。
この資料は矛盾した入力で合格を出さないことも確認する負例。

```sh
astrally face-workflow plan
astrally face-workflow preflight examples/face-benchmark female-bob
astrally face-workflow fit-head examples/face-benchmark/tilt.json work/head-01 \
  --base custom --pin 4f58fbe47c595f1096515d18cb4fb7a5e484068afb5aaec7020081686056ee5c --iterations 14
```

必要なものは C コンパイラー、OpenCV、Astrally MCP、Humanoit、Rust Blender MCP、
Cycles Metal、Lispect と Z3。各出力には新規のディレクトリを指定する。
[OpenCV Metal ブリッジ](Metal.md#optional-opencv-metal) が入っている Mac では、
通常のフィットと `--primary-from` の輪郭補正に自動で使う。
`--contour-device metal` はブリッジを必須にし、`--contour-device cpu` は従来の距離変換を選ぶ。
`report.json` の `contour_backend` に選択した経路を記録する。
終了値0は技術的な形状基準を通過、1は照合が完了し未達、2は実行エラー。
目視レビューを完了するまでは終了値0でもテクスチャーを適用できない。
`shape_passed` と `texture_blocked` を確認する。検証器の `proved` は不合格の
判定にも付く。目視や完成品の承認は別に記録する。

`calibrate-head INPUT NEW_LOCK --pin SHA256` は同じディレクトリに別の候補を書き出す。
頭の向き、倍率、平行移動、上下角、傾きを輪郭、耳、特徴点から推定する。
結果の標準出力にある新しい pin を保管してから、同一条件の各試行に使う。
推定カメラにはテンプレートへの依存がある。較正済みカメラがある場合には元の値を使う。

### 補完6枚の再生成と不整合の診断

[差し替えた8方向の資料](../examples/face-benchmark/rebuild/revised.json) では、
正面・右斜め前の画像と領域と特徴点を維持し、元の2枚から新たに生成した6方向を
`inferred` とした。元画像と各マスクのハッシュは同じJSONに固定している。
輪郭抽出時には髪の縁が首と誤分類されることがある。補完分の首の連結成分と
頭頂付近を確認し、修正後は新しい版として採点する。

```sh
astrally face-workflow fit-head examples/face-benchmark/rebuild/revised.json work/rebuilt \
  --base studio --pin 97602d50cb3f162b1196cc0ee1d4223911d89698d1c541635c8c06fa02b84dbb --iterations 28
```

各特徴点の許容円の組が両立しない場合、変形を続けても全項目には合格できない。
カメラの傾きを含む場合は重み付き最小二乗の残差から線形結合を求め、最大誤差の
大きい視点に反復して重みを移す。`diagnosis.json` の `lower_bound_fraction` は
現在の点の対応と投影条件での誤差率の下限。原画2方向だけの証拠と補完を加えた
場合を区別する。輪郭上の見かけの極値が同じ解剖学的位置とは限らない。
異なる点やマスクを仮定して計測した結果を合算しない。旧資料も負例として保持する。

### 原画優先の修正と進行判定

既存の Studio 試作から修正を開始するときは `--primary-from` にその保存先を指定する。
組み付け、全体形状、原画の整合性を満たしてから細部の変形に進む。
この処理では SciPy と OpenCV を使う。追加依存は `head-fit` にまとめている。
前版の `portrait.blend`、再読込の頂点、入力の固定値、パラメーター、部位画像と
各カメラを照合する。前版に分離表示がなければ現物を開き、新しい `layers` に保存する。
不足した証拠を他の試行から転用してはならない。

```sh
astrally face-workflow fit-head examples/face-benchmark/rebuild/revised.json work/primary-01 \
  --base studio --primary-from work/rebuilt --iterations 26 \
  --pin 97602d50cb3f162b1196cc0ee1d4223911d89698d1c541635c8c06fa02b84dbb
```

1. **組み付けを確認する。** 同じ保存版の頭部、髪、組み付けを8方向で撮る。
   `layers/contact.json` は、髪の各メッシュと両耳の交差面数、毛束の始点から頭部までの距離。
   支持面上の294本の開始断面中心を調べる。全ての毛髪の物理的な植毛を意味しない。
   耳との交差はゼロ、開始点の最大距離は座標丸めを見込んで0.01 mm以内。
   単体2枚の輪郭の和集合と組み付け画像の差はアンチエイリアスのため0.1%まで。
   これらはこのテンプレート用の工程基準。頭皮とのその他の交差は記録し、目視で確認する。
2. **全体を先に見る。** `index.html` は見本、立体単独、重ね合わせを並べる。
   透過率を0、50、100%で確認し、髪と頭の単独表示を切り替える。部位差は補助表示。
   原画では人物全体、髪と耳を含む頭部、顔の各投影領域で IoU 95%以上を要求する。
   補完6方向は全体と頭部を各90%以上で確認する。これは局所検査に加える粗形状検査で、
   94項目の95%基準は維持する。RGBや質感、本人らしさの点数ではない。
3. **原画2枚を優先する。** 公式素体の同じ立体を使い、両カメラの可視境界と
   特徴点から格子変形を求める。側面・背面は立体の飛び出しを抑える制約として使う。
   `lattice.npz` は再適用する変形。反復中の `iterations.json` は数値解の履歴。
   保存・再読込・目視を伴う修正の回数と区別する。
4. **保存後に再判定する。** `guard.json` は原画33項目、補完61項目、前版からの
   後退、投影矛盾、目視確認を区別する。`next_action` は最初に戻るべき工程。
   `lispect.status=proved` は不合格を正しく報告したときにも付く。欠陥があっても
   修正のための診断候補と証拠は保存できる。採用とテクスチャー適用は許可しない。
5. **目視結果を照合する。** 形状基準を満たしてから、独立した確認者が保存版と原画を照合し、
   `review-request.json` の `review_id` と対象ファイルを確認する。ホストは制作担当から
   書き込めない `/etc/astrally/reviews/<review_id>.json` に、確認者の `reviewer`、
   `review_id`、各項目の判定 `checks` と観察記録 `observations` を保存する。
   両方の項目は `payload.checks` と完全に一致させる。全項目が `pass` の場合だけ
   テクスチャーに進める。制作ディレクトリの自己申告ファイルは使わない。
   署名を使わないローカルの確認者の認証はホストのアクセス制御に依存する。
   原画ロック、保存版、組み付け、8方向と回転24枚の検査画像を再照合する。
   旧版で確認依頼がない場合は、新しい保存版で再検査が必要になる。
   目視署名を必須にする案件は [監督実行](ProductionGates.md#lispect-workflow-supervision) を使う。

[制作MCPの実行範囲](ProductionGates.md) を参照。Lispect は渡された事実の判定を検証する。
汎用シェルやファイルの直接編集、画像を見た人の判断を制御する機能ではない。

### 形状と判定の範囲

- 旧方式の `--base custom` の頭部は Blender Studio Human Base の四角形トポロジーを基にした人物Aの第41版から、
  色、UV、法線、毛髪曲線を除いた形状を初期値にした。側頭部の土台の上に、耳輪、
  対耳輪、耳珠、耳甲介、耳たぶを備えた左右の耳を別々の閉じた四角形メッシュとして構築する。
  ボブの外側と内側、こめかみ、
  耳前・耳後の毛束、表面の毛束がある。同一人物からの初期化を含むため未知の人物での性能は未検証。
- 公式版の166個、旧方式の382個の係数はミリメートル単位の変形場の強度。変形場は頭部と髪の全頂点で共有し、
  カメラごとの形状変更を許さない。各回で可視輪郭と特徴点を再投影し、上限付きの
  正則化最小二乗法で一緒に更新する。後半は深度から手前にある輪郭を選び、
  見本の部位の境界までの符号付き距離と投影微分で調整する。原画と補完の重みは
  フィッティング時のみ異なる。判定では8方向すべてに同じ閾値を課す。各反復を `steps.json`、最終値を
  `fitted/parameters.json` に保存する。次の試行で `--start FILE` を指定できる。
  Blender にも主要な局所シェイプキーを保存する。個別メッシュのスライダーの変更は
  隣接パーツへ自動伝播しない。再照合するときは共通パラメーターを使う。
- `astrally.head-fit/1` は下記5方向と `oblique_l`、`side_l`、`rear_oblique_l` を要求する。
  参照画像、人物マスク、部位マップ、固定枠を準備する。左右は本人基準。
  目は目尻・上まぶた・目頭・下まぶた、眉は外端・山・内端、鼻は本人右の小鼻・鼻先・
  本人左の小鼻・鼻下、口は本人右の口角・上端・本人左の口角・下端・閉じ目中央の順に
  `features` に画素座標を置く。真横では目頭は除き、鼻は手前の小鼻・先端・鼻下、
  口は手前の口角・上端・下端を使う。対応点は事前に指定する。全自動の特徴点抽出は含まない。
- 各部位の IoU を95%以上とする。耳、髪、首には可視部全体、その他は固定枠内の
  所属領域を使う。眉・目・鼻・口は所属領域だけで通さず、共通頂点からの最大投影誤差が
  当該部位の見本の特徴点を囲む矩形の対角長の5%以下であることも要求する。
  検査は計94項目。耳の軟骨、鼻孔、唇の厚み等は外形と点だけで判定し切れないため、
  原画、無彩色モデル、24方向の周回を目視して未達を残す。
- `diagnosis.json` には同一頂点で満たせない許容範囲を記録する。水平カメラでは高さの
  区間を比較し、傾いたカメラでは3D点が各軸±500 mmの範囲で全投影の許容円を
  同時に満たせるか、線形結合で必要条件を検査する。Lispect は計測値から得た
  整数不等式を検証する。点の同一性、カメラ、マスク自体の正しさを保証しない。
  矛盾が出ない場合も実現可能性の証明にはならない。
- `initial/shape.json` と `fitted/shape.json` はCPUの投影結果、`reopened/shape.json` は
  保存した `portrait.blend` を再読込し、Metal で描画した部位IDと実際の頂点を使った結果。
  `index.html` で照合する。未達の試行は診断用に残し、3回連続未達時には手法を再設計する。
- 共通テンプレートへの `surface texture` には `--head-fit DIR --head-lock FILE --head-pin SHA256`
  を渡す。数値と保存版を再検査し、UV作業後も全メッシュの頂点、面の順序、形状が
  合う場合だけ適用する。一般の手作業による Blender への直接編集までは制御しない。

## ローカルの顔制作と5方向照合

原画、出所、マスク、カメラを造形前に固定する。前、斜め前、横、斜め後ろ、後ろの
原画は同じ姿勢の人物を1人ずつ含む。追加生成で補った方向は `inferred` と記録する。
MCP に接続して素材を確認し、Humanoit の事前検査を実行する。各修正で正本を新しい版に
保存する。原画やカメラを修正する場合は新規の照合として扱い、以前の結果と合算しない。

```sh
astrally face-workflow plan
astrally face-workflow preflight . female-bob
astrally --json create-3d parts.json --plan
astrally --json create-3d parts.json -o portrait.blend
astrally face-workflow match portrait.json portrait.blend check-01 --pin "$ORIGINAL_LOCK_SHA256"
```

環境は下記のベンチマークと同じで、固定版の `ASTRALLY_HUMANOIT_HOME` も必要。
ロックは `version` が `astrally.portrait/2`、`head` が頭部メッシュの名前、
`humanoit` が `portrait` または `female-bob` の JSON。
`views` のキーは `front`、`oblique`、`side`、`rear_oblique`、`back`。
各値は次の形式。角度は順に 0、30〜55、90、125〜150、180 度。
正面は−Y側、+Zが上、人物は画面右へ向く。正投影で世界原点の画素位置を左上基準の
`cx` と `cy`、縮尺を1メートルあたりの画素数 `px_m` で指定する。

```json
{
  "yaw": 37, "cx": 362, "cy": 468, "px_m": 3326.666667,
  "origin": "artwork",
  "reference": {"file": "oblique.png", "sha256": "<画像のSHA-256>"},
  "mask": {"file": "oblique-mask.png", "sha256": "<マスクのSHA-256>"},
  "regions": {
    "labels": {"file": "oblique-anatomy.png", "sha256": "<部位マップのSHA-256>"},
    "boxes": {"eye_r": [385, 433, 523, 507], "chin": [442, 736, 622, 850]}
  }
}
```

上の `boxes` は抜粋。実際には `face-workflow plan` の `local.required_regions` で
各視点に指定した部位を全て記録する。座標は左上を原点とした [左, 上, 右, 下] で
右端と下端は含まない。左右は本人基準。原画に対して先に部位を指定し、レンダーを
見てから領域を狭めない。各枠に対象が64画素以上必要。旧版のロックには原画、マスク、
カメラを変えずに部位の定義を追加し、新しいハッシュで再検査する。

部位マップは原画と同寸の8ビットのグレースケールPNG。背景0、頭部1、髪2、右耳3、
左耳4、首5、衣服6。背景以外は人物マスクと一致させる。ロック直下の `objects` で
この6種類に対応するシーンのオブジェクト名を列挙する。例は次のとおり。

```json
{"objects":{"head":["Head"],"hair":["Bob","Groom"],"ear_r":["Ear.R"],
            "ear_l":["Ear.L"],"neck":["Neck"],"clothing":["Sweater"]}}
```

ロック自体の SHA-256 をモデルの外に保存し、全試行に同じ値を渡す。
照合用のコピーは静止状態で、頂点色、手続き型の材質、またはファイルにパックした
静止画を名前付きUVから Principled BSDF の Base Color へ接続した材質を使う。
外部画像、カメラ依存の材質、コンポジット、動画の差し替えを許さない。
検査器が保存版を再読込し、固定したカメラを作成して実際に Cycles Metal で描画する。
判定時に既存のレンダーや申告された一致率は読み込まない。

- 輪郭は8ビットの基準マスクと描画αを128で区切り、共通部分の面積を和集合の面積で割る。
- 色は人物の共通部分だけで RGB 各成分の絶対差を合計し、画素数×765で割って1から引く。
- 5方向の全体検査に加えて、57の視点・部位の組み合わせで、領域の重なり、共通部分の色、
  局所輝度SSIMをそれぞれ95%以上とする。1項目の未達でも `matched=false`。
  `part_failures` に視点・部位・指標を残す。Lispectが各判定を個別に検証する。
  `lispect.status=proved` は不合格判定の正しさも示す。必ず `matched` と `below_target` を見る。
- 部品の識別画像は検査器が同じモデルから再描画する。髪、左右の耳、首は画像全体で
  余分な投影も含めて輪郭を照合する。生え際と襟足は枠内の髪、目、眉、鼻、口、頬、顎は
  枠内で見えている頭部の範囲を照合する。目などの枠のIoUは眼裂自体の一致率を意味しない。
  枠内の細部は輝度SSIMで比較する。11×11画素、標準偏差1.5のガウス窓で原画の対象領域を
  評価し、各画素を百万分率に丸める。見失った領域をSSIMの分母から除外しない。
- 水平22.5度刻みの16方向と、上下30度から各4方向を撮る。24枚の欠落・重複は検証不能。
  逆側の耳、顎下、頭頂、髪と首の境界を目視で検査する。見本のない方向は照合済みと扱わない。
- 終了値0は数値目標達成、1は要修正、2は検証不能。差分のピンクは輪郭の不一致を示す。
  目、口、耳、髪の生え際、首や衣装との干渉は拡大して別途審査する。

## 顔のベンチマーク

3D Model Creation の顔の回帰試験には、架空の成人女性の
[正面](../examples/face-benchmark/front.png) と [斜め](../examples/face-benchmark/oblique.png)
を固定して使う。[生成条件](../examples/face-benchmark/prompt.txt) も保存してある。
内蔵の画像生成で作った一組の原画で、実在人物の撮影資料や校正済みの多視点計測には当たらない。
この基準を個別作品の監督指定の原画に上書きしない。

形状検査を通った別人のモデルでも違いを発見できるかを確認する。顔を扱う実装の変更では、
この比較も実行し、元画像、保存版のハッシュ、カメラ、実際の出力、差と目視所見を残す。
正面では左右のまぶた、本人の右頬のほくろ、小鼻、唇、顎先を見る。斜めでは奥の目、
鼻孔、頬から耳への質感のつながり、下顎と首の境界を見る。

macOS、Blender、Metal、Apple Vision、Clang、Lispect と Z3 を使う。チェックアウトの
部品表には `"portrait": {"kind": "face", "objects": ["Anatomy"]}` のように
頭部を含むメッシュを指定する。以下はメートル単位、正面が −Y、上が +Z の保存版の例。
承認済みの作業範囲内で既存のモデルのコピーを使い、MCP の設定を引き継ぐ。

```sh
.venv/bin/astrally --json create-3d parts.json --plan > plan.json
.venv/bin/astrally --json create-3d parts.json -o checked.blend > stage.json
.venv/bin/python tools/benchmark_face.py stage.json checked.blend measure-01 --centre-m 0 0 1.493
```

`--centre-m` は対象の頭部中心に合わせ、比較する版どうしで固定する。別人の比較例では
目の高さから約17 mm下を中心にした。保存版を開き直し、同じフレームでカメラを動かして
正面と斜めを撮る。出力先は毎回新しくする。正面と斜めの PNG、`camera.json`、
`blender.log`、`report.json` を確認する。左右は画面上の左右。
両目の中心間隔を各画像で100としたときの8項目について、描画値から基準値を引いた差を返す。
背景や照明、遮蔽、画角の違いが推定に影響するため、差を実寸や造形の修正量に換算しない。

基準の差し替え、モデルのハッシュ違い、同一画像の流用、顔の検出漏れは検査を停止する。
Lispect による測定件数の検証と独立した外観審査を分ける。この試験には本人性や美しさの
自動合格点を置かない。顔の制作には以下の契約、50視点の照合と全10工程を維持する。

## 任意のスタジオ認証を開始する場合

ソースツリーで実行するときは、以下の `astrally` を `.venv/bin/python -m astrally.cli` に置き換える。ROOT は制作プロジェクトのディレクトリを指す。

```sh
astrally face-workflow plan > face-plan.json
astrally face-workflow preflight ROOT portrait > ROOT/preflight.json
```

MCP では初期化、ping、ツール一覧、`astrally_face_inventory` の順に確認する。`astrally_face_workflow` は引数なしで検査一覧、`{"humanoit":"portrait"}` で事前検査の記録を返す。手順書は `astrally_guide` の `face-creation` からも取得できる。CLI の preflight は MCP に接続し、資産のハッシュ、Humanoit のフィットと Lispect の証明を含む JSON を出力する。[Humanoit の固定版と環境変数](FaceAvatar.md#required-order)、MCP、Lispect、Z3、Blender、FFmpeg が必要。検証時にも同じ環境で事前検査を再実行する。

監督が `production.json` の `method` を `3d` とし、対象人物ごとに `cast.ACTOR.face` を指定する。次の例は署名前の下書き用。監督が決めた上限を全項目に整数で入れるまで受理されない。

```sh
jq '{version, humanoit:"portrait", max_errors:(.director_limits | map({key:.,value:null}) | from_entries)}' face-plan.json
```

- `humanoit` は `portrait` または `female-bob`。事前検査と同じものを使う。元資料や監督指定の基準画像は制作契約の `references` に固定する。
- `max_errors` のキーは計画の `director_limits` と完全一致させる。誤差は絶対値で、大きいほど悪い。`um` は µm、`mpx` は 1/1000 画素、`mdeg` は 1/1000 度、`us` は µs、`ppm` は基準量の百万分率、`delta_e2000_milli` は ΔE2000 の千倍。`peak_mib` はメモリ上限。各測定の領域・基準量・露出・色変換を審査者間で固定する。
- 貫通など `zero_tolerance` の項目は常にゼロ。処理時間は制作契約の fps から計算する。試作コードの定数、推奨の毛数やポリゴン数を一律の合格基準には使わない。
- 既存契約の互換性のため、指定のない人物にはこの追加検査が適用されない。監督は契約署名前に対象者の漏れを確認する。署名後の削除・緩和は契約のハッシュを変える。独立した検証環境の信頼設定と秘密鍵を制作 AI に渡さない。

## 制作順と検査

既存の原画・マスター・ボード検査を完了し、制作ステージ05の署名を得てから始める。表の右端のステージを封印する前に、該当する顔工程を全対象者について順に封印する。同じステージ内でも各顔工程の署名が必要。ステージをまたぐときは前の制作ステージの署名を先に済ませる。

| 顔工程 | 必要な確認 | 制作ステージ |
|---|---|---|
| 01 anatomy | 頭蓋・顎・筋肉・脂肪・皮膚、エッジループ、共通モデルの50視点再投影、輪郭、鼻の深度、顎の曲率 | 06 |
| 02 contact | 眼球・角膜・涙・上下まぶた・唇・歯・歯茎・舌の構造と全50方向の接触 | 07 |
| 03 cycles | 閉じた肌、Random Walk、13種のマップ、8照明のデノイズ前後、反射・RGB拡散・色差。写真らしさを監督が確認 | 07 |
| 04 metal | 同じシーンと8照明で Cycles と比較。拡散成分だけの水平・垂直 SSS、厚みと透過、二重反射、屈折・反射位置 | 07 |
| 05 microdetail | 極端なアップ、側光、逆光で毛穴の周波数、眉・上下まつ毛・産毛、輪郭と異方性を確認 | 07 |
| 06 facs | 左右各15 AU と7つの複合補正を個別撮影。交差、体積誤差、独立した変位を検査 | 08 |
| 07 strain | 圧縮・中立・伸長でシワの強さが順に減少。主伸長方向と毛穴の滑りを確認 | 09 |
| 08 performance | 音付きの全フレームで瞬き、顎、笑顔、視線、歯、シワ、毛穴、反射、産毛、音声と口形を検査 | 09 |
| 09 layers | 素肌、化粧、汗、血色の独立性。本人の形状が変わらないことを確認 | 09 |
| 10 optimization | Apple GPU の全フレーム時間・メモリ・帯域と最適化後の画質を確認。監督署名が必要 | 10 |

## 証拠ファイル

`ROOT/faces/ACTOR/NN.json` に次を保存する。NN は01から10の2桁。正確なキーと対象一覧は `face-workflow plan` の各 `phases` 要素を使う。

- `phase` は計画の `name`。`source_sha256` はその工程の保存済み Blender ファイルの SHA-256。
- `files` は計画の `files` 全キーから ROOT 相対パスへの辞書。リンクや空ファイルは禁止。`source` はパック済みの .blend。各制作ステージの最後の顔工程では制作ステージの `source` とバイト単位で一致させる。
- `observations` は計画の同名リストの各キーに対する個別の審査記録。確認箇所、条件、所見を書く。未解決の指摘があれば署名を保留する。
- `measurements` は `samples` の各 ID から、`errors` と `signals` 全項目の数値辞書への対応。全フレーム検査は "0" から "frames−1" までの連番。値は0以上 2³¹ 未満の整数。真偽値、合格宣言、抜粋、平均値だけの報告は受理しない。動的信号は一定の単位で非負の値にして記録する。全区間で一定の信号があると停止する。
- 静止画は各サンプル ID をキーにした正立 RGB/RGBA PNG。空白と同一検査グループ内の画像複製を拒否する。比較用画像には同じ表示変換を適用し、元のシーンリニア出力と取得ログも審査者が照合する。

**01** では `files.preflight` と各視点の `reference.ID` を加える。参照・出力とも同じサイズの背景透過 RGBA とする。別々に生成した参照に矛盾があれば記録し、全方向で一つのモデルを修正する。視点ごとの変形は禁止。

追加フィールド `geometry` に次の4項目を入れる。

- `origin_mm` は頭部中心の XYZ。身体のローカル座標を mm に換算し、スケールを適用しておく。
- `vertices` は特徴点名から契約の body のベース頂点番号への対応。`landmarks_mm` は同じ各点の原点相対 XYZ。8点以上、非共面、別々の頂点を使う。Blender で保存データとの差を各軸 0.001 mm 以内で確認する。
- `cameras` は全50視点の ID から `{focal_px, distance_mm, reference_px}` への対応。`reference_px` は可視点名から左上原点の [x,y] への対応で各4点以上。光軸は頭部中心を通り主点は画面中央。水平0度で +Y を見て Z が上。水平角は0、±30、±60、±90、±135、180度、仰角は0、±15、±30度。全視点で再投影の最大誤差は参照輪郭の長辺の2%以内、アルファ128以上の輪郭 IoU は95%以上。既存のボード照合は別に実施する。

**03–04** では正面軟光、硬い側光、上、下、逆光、屋外 HDRI、暖色室内、点光源を使う。03の `skin_material` は body に割り当てた材質名。現行検査は Cycles 出力へ直結した Principled BSDF と正の固定 Subsurface Weight に対応する。`raw.ID` にデノイズ前画像、`map.NAME` にパッキング前の PNG/TIFF を指定する。色は sRGB から線形、データは Non-Color とし、UV・接線・法線 Y の向きを照合する。04では03と同一の .blend を使い、各照明で可視領域の乗算済み RGBA 平均絶対差を百万分率で再計算する。

**06** の `controls` は全37サンプル ID から body の相対シェイプキー名への対応。頂点グループの重みを反映し、各キーが2頂点以上を動かすことと変位の重複を検査する。筋肉の方向、補正ドライバーの発火、組み合わせた表情の見え方は動かして確認する。

**08** の `clip` は制作契約と同じ長さと fps の音声付き MOV/MP4。全動作を含む試験を用意する。黒画面、静止、フレーム間隔の異常を検出したら修正する。

**10** の `gpu_trace` は JSON で、`device` に Apple GPU 名、`source_sha256` にモデルのハッシュ、`frames` に順番どおりの計測行を入れる。各行は整数の `start_ns`、`end_ns`、`resident_bytes`、`transferred_bytes`。処理時間とメモリは µs と MiB に切り上げ、帯域は MiB/s に切り捨てる。連続フレームの完了時刻の間隔も検査する。

## 署名と再検証

```sh
astrally face-workflow prepare ROOT lead 1 > phase-01.draft.json
astrally face-workflow seal ROOT lead 1 signatures.json
astrally face-workflow verify ROOT lead 1
astrally production prepare ROOT 6 > stage-06.draft.json
```

各担当者が信頼できる環境で原本を検査し、`messages[role]` の ASCII 文字列を改行なしで署名する。署名ファイルは役割名から Ed25519 署名の16進文字列への辞書。制作契約と同じ独立した公開鍵を使う。`seal` は再検証後に `NN.receipt.json` を新規作成する。修正時は別の版に変更のない先行工程だけを引き継ぐ。

Lispect は工程の順序、署名者の要件、サンプルと検査の件数、最悪値と上限の関係を検証する。ホストは署名、ファイル、画像、頂点、素材設定、変位、動画の時間軸と計測記録の整合性を検査する。光学値や接触距離などの入力値の取得元、画像が指定したレンダラーから得られた事実、実機ログの真正性、写真らしさは独立審査の対象になる。すべての数値を画像から自動推定する機能はない。顔工程の結果は常に `certified=false`。最終納品には制作ステージ13までの再検証が必要。

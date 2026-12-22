# 3D creation workflow

映像・ウォークスルー・新規シーンは [CG制作の9工程](CG-Studio-Production.md)で制作表と検査を決める。
`astrally docs studio` で作業票と12の実践例を参照し、`--check` で比較素材を検査できる。

アニメ調の人物・頭部は、[Anime Character Studioの参照整理と比較手順](AnimeCharacterStudio.md)で
原画への再現性と、ポーズを変えたときの破綻を別々に確認する。

実写調のCGを作るときは、新規制作・改訂ともに[実写調CGの共通プロンプト](PhotorealWalkthrough.md#実写調cgの共通プロンプト)を使う。
制作前に実例をウェブで調べ、初版のスクリーンショットからChatGPTで実写風の目標画像を生成する。
初版・目標画像・修正版を同じ画角で見比べ、差の原因を3Dシーンや描画コードで直す。

アニメの人物を作るときは、まず [JAPANIMATION のキャラクター設定指示書](JAPANIMATION-WORKFLOW.md#アニメキャラクターの3dモデリング基礎)に
全身８方向と素体・髪・目・鼻・口の画像をそろえ、独立審査を終えてから制作モデルに着手する。

原画を承認したら、部品ごとに寸法、変形の有無、接続先、カメラの最接近距離を決める。
同じステージでも、床の反復部材とマイクの筐体は Sculta、歌い手の身体、髪、衣装、口の動きは Blender で作る。
留め具は Sculta で形を作り、Blender で衣装への取り付けと変形時の接触を確認する。
衣装の布シミュレーション後、内外の関係が一定な布面に限って [ThreadFit の3Dレイヤー接触仕上げ](ThreadFitContact.md) を適用できる。候補は別の .blend へ戻し、元の衣装と全コマを比較してから採否を決める。
承認済みの身体やリグは保存済みのマスターを再利用する。
体・顔・毛束・衣装をHumanoitで作る場合は[Humanoit→Blenderの制作ルート](HumanoitCharacterWorkflow.md)を選べる。
手の造形やポーズをHumanoitで作る場合は、[両手のリグ付きGLBの取り込み](HumanoitHands.md)を使う。
原画・モデル・適合・リグの承認後、人物・動物・多関節の小道具の動作案には
[UniMate の骨格モーション生成](UniMateMotion.md)を選べる。公開重みは CC BY-NC 4.0。
`character` または `rig` に `"performance": "unimate"` を指定すると、計画に検査と引き継ぎ手順が加わる。
生成は別環境で行い、Blender 正本のコピーに動作だけを移して比較する。

## リアルタイム短編の制作と比較（shorts）

[Yoshi / よっしぃの SHORTS](https://github.com/yoshi-visuals/shorts/tree/5aecc58d52b4f208f0320755148ec869d3ac9458)
の5作品で、各フォルダーの README、画面操作、描画コード、音のキューを調べた。
下表の右列は Astrally での応用例。原作のコード、素材、音源、キュー表は取り込んでいない。

| 作品と公開実装で確認した点 | 制作時の使い方と不具合の切り分け |
| --- | --- |
| PLATFORM 0 では反転板の表・裏・縁を分け、配置ごとに姿勢を変える | ヒンジの軸、板厚、隙間を一組で決める。横から回転の途中を見て、縁が隣の板を貫いたら共有部品と全配置を直す。 |
| RESONANCE は振動板、流体、粒子を組み合わせ、計算の準備後に再生する | 駆動部、流れ、粒子の順に調べる。初期状態と乱数を固定し、連続再生と途中から復元した同じ時刻を比較する。密度を下げたときも動きの発端と到達時刻を確認する。 |
| BAYSIDE 1987 にはカメラの時刻と毎秒12回のセル用の時刻がある | 音とカメラを進めながら、指定した層だけポーズを保持する。接点が滑ったら、ポーズの切替前後とカメラの移動を分けて見る。 |
| BAYSIDE 1987 HYBRID は実写調、アニメ調、混合結果を個別に表示できる | 同じ立体とカメラで両方の輪郭と遮蔽を確かめる。混合時だけ縁が二重になる場合は切替範囲と深度を調べる。 |
| SUMMER LINE は線路の金物や架線に材質を分け、細い線や葉までワイヤー表示で確認できる | 手前・中景・遠景に追跡する部品を置く。移動中に細部が消えたら、形状、遮蔽、解像度、描画効果を一つずつ切り分ける。 |

[計画用の部品表](../examples/shorts.parts.json)をコピーし、既存の部品表なら `shorts` を追加する。
原画承認や既存の制作条件は維持する。次のコマンドは Blender を起動しない。

```sh
astrally --json create-3d examples/shorts.parts.json --plan
```

MCP でも `astrally_check` に同じ部品表を渡せる。Rust Blender MCP を使う場合は
CLI に `--require-mcp` を加える。結果の `shorts_workflow` を次の順で読む。

1. `frames` は総コマ数、`fps` は整数、`rate` は音声のサンプルレート。
   `cues` に1〜64件の合図を登録し、各 `sample` は先頭を0としたチャンネルあたりの位置、
   `part` は部品 ID、`protect` は守る特徴にする。例の閃光は48 kHzの144000番、24 fpsの72コマ目（0始まり）。
   `window` は前後を含む71、72、73。端では `loop` のときだけ反対側に回る。
2. `capture_frames` は先頭・末尾と全キューの確認コマ。対応する `cel_pose_frames` は、
   0から `cel_hold` コマごとに更新する層のポーズ番号。既定は1。例では2なので71、72、73に対し70、72、72を使う。
   カメラと音は元の時刻を保つ。保持する層がなければ1を使う。
3. 保存版を開き直し、各コマで `views` を同じ画角で撮る。ワイヤーと単色の立体をそれぞれ完成画と左右に並べ、
   境界を動かして輪郭と接点を確認する。裏側の点検後は撮影カメラに戻す。`hybrid` で2種類の画調を加える。
   `lite` と `high` は同じ縦横比の幅・高さで、前者を小さくする。画面の差と処理時間を別々に記録する。
4. `steps` に沿って全区間を音あり・音なしで再生し、ループは2周見る。問題のコマ、部品、修正した工程を記録し、
   新しい保存版で全配置を再確認する。

Lispect と Z3 で `shorts_workflow.lisp` と部品表から作った検査式を処理する。
`schedule_proof.status` が `proved` ならキューの所属、前後のコマ、セルの保持、解像度の組を検証済み。
計画は撮影やレンダリングを行わない。`visual_review` は `pending` のままで、形状検査、原画照合、通し再生、独立審査が別途必要になる。

### ゲーム用メッシュを部品別に検査する

[Tripo の制作例](https://www.tripo3d.ai/tutorials/game-character-workflow-tripo-h3-5-gpt-6-3-astra)
から、動きや材質が独立する部品の分割、リトポと UV 展開を先に済ませる順序、地色と照明入り資料の分離を採用した。
顔は表情に沿ったループと滑らかさ、髪は背面を含む毛束の輪郭、服と装飾は縫い目や留め具の立体感を優先する。
参照の不足は既存の原画審査で解消する。外部サービスへの送信や自動リトポは行わない。

1. 編集用の Blender 正本から検査するメッシュだけを選ぶ。次は `parts.json` の例。
   数値は例示で、最接近時の見え方と対象機種に合わせて決める。部品間で同じオブジェクトを重複指定しない。

```json
{
  "version": "astrally.creation/1",
  "master": "master.blend",
  "parts": {
    "coat": {
      "kind": "cloth", "objects": ["Coat"],
      "game_mesh": {"uv": "FabricUV", "max_triangles": 18000, "min_quad_percent": 90}
    }
  }
}
```

2. `astrally --json create-3d parts.json --plan` または MCP の `astrally_check` で
   `parts.coat.game_mesh` を確認する。計画時点の状態は `pending`。
   `astrally --json create-3d parts.json -o uv.blend` で候補を保存・再読込する。
   Rust Blender MCP を使う場合は計画・保存ともに `--require-mcp` を加える。
   四角面率の下限は編集用メッシュごとに判定し、三角形数の上限は現在フレームで
   モディファイアを評価した部品内の合計に適用する。両方のメッシュで全三角形の UV を確認する。
3. [surface texture](SurfaceProduction.md#bind-actual-texture-images-on-an-authored-surface)
   で地色・粗さ・金属度・法線を割り当てる。例えば
   `astrally surface texture uv.blend Coat cotton maps.json coat-out --uv FabricUV`。
   複数スロットでは直前の `textured.blend` を入力にして `--slot` を選び、新しいディレクトリに保存する。
4. 部品表のコピーで `master` を最後の `coat-out/textured.blend` に変更し、
   `game_mesh` に例えば `"max_texels": 16777216` を追加する。再び計画してから別名で保存する。
   全使用スロットに4種のマップが必要になる。2,048² の4枚でちょうどこの上限になる。
   追加マップや他スロットでの再利用分も割り当てごとに数える。圧縮後の VRAM 使用量とは異なる。
   設定前の版や他のシェーダーには UV の記録がないため、コピーに `surface texture` で再適用する。

保存時に `reopened.game_meshes` でオブジェクトごとの計測値を確認する。
Blender 側で UV と面の対応、シェーダーの接続、同梱画像のハッシュと色空間を照合し、
Lispect で四角面率、UV の有効数、予算、指定時の PBR 4種とスロットの充足を検証する。
`game_mesh_guard.status` が `proved` で、`source_sha256` が保存版のハッシュと一致することを確認する。
`totals` の `texels: null` は材質未検査。UV 島の重なり、変形時の面の流れ、地色への影の混入、
ゲームエンジンに再取込した結果は別に確認する。検査成功後も `visual_review` は `pending` のまま。

## 背景を複数の視点から確認する

撮影済みの場所は[実写からの再構築](FootageReconstruction.md)で撮影カメラと寸法根拠を確かめる。
一から都市・町・港・自然景観を作る場合は[都市・景観制作](CinematicLandscapes.md)を使う。
画面外でも動き続ける実写調の背景には [Unreal Engine の制作手順](UnrealBackground.md)を選べる。
部品の制作工程と正本を維持し、同じレベルでウォークスルーと撮影時の位置・影・音を照合する。

柱の裏や窓越しの遠景が初めて見えるコマを、先に検査用として取り分ける。
静止したセットを同じカメラ経路で `astrally world render` の `--plates` で書き出し、
[Atlas の視点選択と再投影](ProceduralWorld.md#atlas-background-reconstruction)で他の視点から見える範囲を調べる。
点群と元の立体を重ね、隙間がサンプリングによるものか、実際に面が足りないのかを別角度から確かめる。
形状の不足は共有モデルで直し、同じ検査用の視点とカメラ移動の全区間を見直す。

## 形状と質感を分けて設計する

部品ごとに、原画の特徴が最も大きく映るカットと納品解像度を基準にする。
まず輪郭、厚み、接触、変形を保てるシンプルなベースメッシュを作る。
最接近時に斜めから見て、輪郭や視差、落ち影に現れる細部を見極める。

| 画面に現れる特徴 | 作り方 | 確認すること |
| --- | --- | --- |
| 顔の丸み、まぶた、布の大きなひだ | 変形に沿って面を張り、必要な曲面に Subdivision Surface を使う | 単色でも輪郭と表情が原画に合う。細分化で角や接点が痩せない |
| 穴、面取り、合わせ目、留め具 | 寸法や接触を決める形を実際に造形する | 断面、隙間、可動域を保つ |
| 横から高さが見える凹凸 | 形状に作り込むか、十分な分割密度で実際に頂点を動かす Displacement を使う | 本番の描画環境で輪郭、影、干渉を再確認する |
| 毛穴、織り目、細かな傷 | 実寸に合わせた Normal / Bump で陰影を付ける | UV の境目や伸び、動いたときのちらつきがない |
| 地色、艶、肌の柔らかさ | Base Color、Roughness、金属度を分け、必要な素材に表面下散乱（SSS）を使う | 地色に影や反射が焼き付かず、照明に応じて艶が変わる |

例えば歌い手の衣装では、肩の丸みと袖口の厚みをメッシュで決める。
刺繍が縁から盛り上がる寄りのカットでは高さを造形し、糸の細かな凹凸は法線、光沢の差は粗さで表す。
セル調では原画の色面と影の形を優先し、細部が画面を乱す場合は省く。

[`astrally surface texture` の `height`](SurfaceProduction.md#bind-actual-texture-images-on-an-authored-surface)
は陰影だけに効く。輪郭が欠ける場合はメッシュか実変位を修正する。
色は入力の色空間（一般的な色票は sRGB）、法線・高さ・粗さなどの数値マップは Non-Color として読み込む。

## 色と光の推奨品質設定

部品表を作る前に[共通の推奨設定](ColorQuality.md)で地色、照明、表示の条件を分ける。
`create-3d --plan` の `color_quality` は推奨事項で、既存の材質や出力設定は変更しない。

1. 黒い塗膜などの非金属で True Black や純白を広く使うときは、実物の反射率と入力単位を照合する。
   露出金属と塗膜を分け、面取り、法線の向き、接地を中立光で確認する。
2. 主光と周囲の反射色を OKLCH の色票で比較し、光量と光源色を分けて設定する。
   光源の寸法と距離を記録し、影の硬さと反射の幅を見てから粗さを調整する。
3. 光をシーンリニアで合成し、実写調は同一 EXR から AgX と比較用の表示を出す。
   `astrally --json docs color-quality --frame review.png` で表示値の分布の両端を確認し、
   意図した黒や点光と、残すべき形が消えた場所を目視で区別する。復号後の階調と細線も確認する。

## 部品表を作る

| `kind` | 制作工程 | 重点的に見る箇所 |
| --- | --- | --- |
| `mechanical`, `architecture`, `prop` | Sculta → Blender | 筐体や配管の肉厚、穴、面取り、部材の継ぎ目、縮尺 |
| `accessory` | Sculta → Blender で取り付け | 金具や宝飾の接点、屈曲時の貫通、反射 |
| `vehicle` | Blender | 外装の曲面とハイライトの連続性。規格部品は別に分ける |
| `character`, `face`, `hair`, `cloth` | Blender | 全身8方向、顔の斜めと側面、生え際、布の輪郭、変形 |
| `nature`, `fx` | Blender | 植生の分布、地形の視差、水・煙・発光の時間変化 |
| `rig`, `shot` | Blender | 関節、接地、カメラ移動、光と影、カットのつながり |

以下を `parts.json` に保存する。計画時は `kind` だけでもよい。
`--plan` は担当と確認項目を表示する。造形部品があれば `surface_plan` に対象の部品名と
形状・凹凸・材質・照明の作業指針をまとめる。リグ、ショット、FX は各部品の `review` で扱う。
計画時は部品の形状ファイルを開かず、Blender も起動しない。組み立て時にも細分化や材質の変更は自動適用しない。

```json
{
  "version": "astrally.creation/1",
  "parts": {
    "floor": {
      "kind": "architecture",
      "source": "floor.sculta",
      "size_m": [1, 0.5, 0.04],
      "positions_m": [[0, 0, 0], [1, 0, 0], [2, 0, 0]]
    }
  }
}
```

```sh
astrally --json create-3d parts.json --plan --require-mcp
sculta spec
printf '%s\n' 'units("mm")' 'floor=box(1000,500,40)' > floor.sculta
astrally --json create-3d parts.json -o stage-01.blend --require-mcp
```

## MCP で部品表と保存版を検査する

[Blender MCP の初回設定](WorldHarness.md#blender-mcp-setup)で `installed` を選んだ環境では、
JSON 部品表の計画と組み立てで MCP を自動的に呼ぶ。上の例の `--require-mcp` は、
設定のない自動実行環境でも今回の検査を必須にする。設定ファイルは変更しない。
ローカル実行を選んだ場合はこのオプションを外す。画像分割や画素検査は対象外。

1. 計画と組み立てのそれぞれで Astrally MCP を起動し、初期化、ping、ツール一覧の取得後、
   同じ部品表を `astrally_check` に渡して計画の一致を確認する。人物、顔、髪、布、リグでは
   先に `astrally_face_inventory` で素材と Lispect の証明を確認する。これらの組み立てには
   Blender 側の接続を省いた場合も Astrally MCP が必要。Humanoit の事前検査や原画承認は別途行う。
2. 組み立て後は Rust Blender MCP の専用ヘッドレスセッションで出力候補を開く。
   `session` で既存の PID を除外し、新しい PID に限定して `file`、`scene`、`render` を呼ぶ。
   ファイル、Blender の版、フレーム、シーン内の全オブジェクトの名前、型、変換行列を照合し、
   カメラ、描画エンジン、ノイズ除去設定を記録する。確認後は専用セッションだけを閉じる。
3. JSON の `mcp.astrally` で部品表のハッシュと実行ツール、`mcp.blender` で対象数、PID、
   `closed`、警告を確認する。接続失敗、検査不一致、検査中のファイル変更、終了失敗時は
   出力を確定しない。接続を直し、同じ入力から再実行する。正常時も `visual_review` は `pending`。

自動検査には `astrally[mcp]` と Rust Blender MCP が必要。実行ファイルは
`ASTRALLY_BLENDER_MCP`、macOS の `~/Library/Application Support/rust-blender-mcp/bin/rust-blender-mcp`、
PATH の順で選ぶ。実行ファイルを明示すると、設定未回答の環境でも検査が有効になる。
対話操作用の別ブリッジに自動で切り替えることはない。

## 既存のシーンに組み込む

`version` と同じ階層に `"master": "performer.blend"` を追加し、
`parts` に `"singer": {"kind": "character", "objects": ["Body", "Rig"]}`
を追加する。名前は保存済みのアクティブシーンに合わせる。既に仕上げた部品には
種類を問わず `objects` を指定する。元のシーン全体を保持し、指定したオブジェクトの型、
ボーン名、シェイプキー名、材質スロット名、アクション名を再読込時に照合する。
キャラクターの新規造形や自動バインドは行わない。リンク先のライブラリや素材は別途保管する。

- 入力は部品表のディレクトリ内の相対パス。出力は新しい `.blend` にする。
  再試行は同じマスターから始めて、以前の配置を二重に取り込まない。
- Sculta はスクリプトごとに1回だけ、全体を厳密モードで生成する。
  [隣接する PBR 設定](Sculta.md#pbr-texture-maps)を利用できる。
  リグ付きの `.transfer.glb` は単体の `astrally model` で検証してからマスターで管理する。
  完成した Blender シーンを Sculta に戻すと、リグ、アニメーション、法線マップなどを失うおそれがある。
- `size_m` は配置前のアセンブリ全体の軸に沿った外寸。Blender の X、Y、Z 順にメートルで指定する。
  `tolerance_m` の既定値は 0.0001 m。シーンの単位スケールは 1 にする。
  `positions_m` は原点からの平行移動で、省略時は原点に1個置く。
  同一ファイルを参照する配置はコレクションを共有する。個別の形状変更には別の原本を使う。
- 開いた面、巻き方向の不整合、非多様体、退化面、正の体積を持たない形状、近似ブーリアンは差し戻す。
  Blender で組み立て、保存後に開き直して外寸と配置を確認する。MCP 使用時は別プロセスでも照合する。
  不合格なら出力を確定しない。Sculta の `solids` 内の寸法は原本の単位、
  `reopened.size_m` はメートル。外寸だけでは穴径、内部の隙間や干渉を保証できない。
  `section` や `clearance` と断面の目視で確認する。

## 統合画像から部品候補を分ける

部品別パスがないときは、原画や CG 静止画の見えている範囲を Lispect で自動分割する。
PNG または JPEG をそのまま指定できる。縦横の向きは保存画素に合わせ、最大 8,847,360 画素、
8 ビットまで。Lispect、Z3、Clang を使う。学習済みモデルやネット接続は不要。

```sh
astrally --json create-3d flat.png --plan
astrally --json create-3d flat.png --separate split-01
astrally --json create-3d split-01/parts.json --pixels check-01 --reference source.png --focus region_001 --probe 12 8
```

1. `regions.png` で色分けと境界を確認する。パレットの番号は `report.json` の
   `regions.*.index` と `front.npz` の `layer_id` に対応する。0 は透明部分。
   `box_xyxy` は左上を含み、右端・下端を含まない。部品名と `part_id` の対応は `part_ids` にある。
2. 部品ごとの RGBA PNG と `parts.json` は別の場所に複製して編集できる。
   `source.png` は入力を復号した RGBA、`composite.png` は保存した各層を開き直した結果。
   全 RGBA の一致と、可視画素がちょうど一つの層に属することを検査する。
   α が 0 の RGB 値は最初の層だけに保持する。元ファイルは変更しない。
3. `--pixels` で単独表示と除外表示を見比べ、細線、反射、同系色の隣接部を確認する。
   `visible_only: true` の層には深度・移動量がなく、除外した部分は透明になる。
   重複する編集や深度付きパスとの混在は拒否する。半透明部分は合成済みの観測色で、
   元の透過率や下地は確定できない。実際に動かす前に、独立した原画か 3D から隠れた面を用意する。
4. 名前のない領域は `kind: region` として残す。形状の担当は未定で、このまま組み立てには使えない。
   部品の意味を確認し、元の部品表に対応付けてから形状・リグの制作に進む。

上下左右の隣接画素について、RGB 各成分の差と α 差の 1/4 の最大値を境界の強さとする。
透明部分はつながない。自動時は 3〜32 で分割を比較し、大きな領域で画面を覆いつつ
一つの領域に集中しにくい値を選ぶ。面積の大きな領域同士が弱い境界でつながるのも抑える。
結果は `selected_edge` に記録する。必要なら画像を直接指定して次の設定で新しい版を試す。

- `--edge 0`〜`255` は自動調整を解除する。異なる部品がつながったら小さくし、細分化しすぎたら大きくする。
- `--min-area` は既定で 16 画素。これ未満の小領域は境界の強さが判定値の 2 倍以内なら
  隣にまとめる。`1` でこの処理を止める。
- `--max-parts` は 2〜255、既定は 24 層。指定した部品と大きい候補を優先し、上限を超える分は
  まとめて残す。`report.json` の `residual` に記録された層は未分類のため、単一の物体とみなさない。

部品表がある場合は `pixel_source` を使う。例えば左右に離れた金具を一つの部品にするには、
それぞれの内側の座標を同じ名前に指定する。異なる名前が同じ領域を指したら、境界か座標を見直す。
座標で指定した領域は小領域の整理から保護される。設定は部品表内に保存する。

```json
{
  "version": "astrally.creation/1",
  "parts": {"trim": {"kind": "accessory"}},
  "pixel_source": {
    "image": "flat.png", "min_area": 8, "max_parts": 32,
    "seeds": {"trim": [[12, 8], [80, 8]]}
  }
}
```

`astrally create-3d parts.json --separate split-02` で実行する。
`--plan` と MCP の `astrally_check` では入力を開かずに設定を確認できる。
出力の部品表は画素編集専用で、元の 3D マスターや部品表は別に維持する。

## 部品の意味と下地と奥行きを推定する

統合画像から 3D を作る前に、どの部品がどこにあり、何を隠しているかの仮説を作る。
`--infer` には静止画、`pixel_source` のある部品表、または分割済みの `visible_only` 部品表を渡す。
Lispect が領域の分類、前後関係の判定、奥行きと下地の計算を行う。外部サービスや学習済みの重みは使わない。

```sh
astrally --json create-3d flat.png --infer study-01 --probe 500 340
astrally --json create-3d study-01/observed/parts.json --infer study-02 --focus region_003
astrally --json create-3d study-02/proposal/parts.json --pixels replay-02
```

最初のコマンドで自動分割も実行する。次のコマンドでは、最初の結果で選んだ部品名に
`region_003` を置き換える。`--focus` の省略時は、背景・空・地面・台座を除き、
下地を推定できた面積のある候補のうち、可視面積が最大のものを選ぶ。候補がなければ
復元プレビューは作らない。出力先は毎回新しくする。

| 出力 | 読み方 |
| --- | --- |
| `observed/` | 観測された RGBA と可視範囲の分割。元の部品 ID と合成結果をここで確認する |
| `roles.png`、`report.json` | 色分けと凡例、部品別の `meaning`、判定根拠、前後の順位、矛盾した判定、各手法で補った画素数 |
| `depth.png` | 手前ほど白い 16 ビット表示。黒は未推定。距離の測定や視差の確定には使えない |
| `underlay.png` | 画素ごとに、手前の部品を外したときの次の面を推定したもの。裏の面が分からない点は透明 |
| `restored.png`、`fill.png` | 指定部品を外した結果と補完範囲。85 は片側参照、128 は小片の合成、170 は両側参照、212 は反復模様、255 は面の補間。0 は未補完または対象外 |
| `proposal/parts.json` | 復元後の部品別 PNG を再編集する候補。各層に `origin: estimated` を付け、再合成を検査する。残る画素がない場合は作らない |
| `reflection.png` | 反射の分類。0 は判定なし、85 は反射面の本体、170 はハイライト、255 は映り込みの候補 |
| `relit.png`、`shadow.png` | 対象を外した後の接地影を補正した候補と、補正の強さ。補正範囲は白いほど強く、黒は変更なし |
| `proposal/relit.json` | 影を補正した部品表。変わった層だけを別 PNG で持ち、補正前の版と比較できる |
| `illumination.png` | 方向別の補正または光源別の影マスクを使った場合の、手前の部品を残した補正画像 |
| `pattern.png` | 模様を補った範囲。白が復元候補。採用した方法は `report.json` の `pattern.mode` にある |
| `overlap.png` | `--lights` 使用時に影が重なった範囲。1 灯で 85、2 灯で 170、3 灯以上で 255 |

**部品の認識**　形、色、画面端への接触、面積、位置から背景、空、地面、台座、円形物、
柱状物、パネル、ハイライト、縁取り、前景物の候補を返す。判別できない場合は `unknown`。
作品固有の名称には `--examples library/parts.json` を追加する。例えば金具と車輪の見本なら、
それぞれを元の画面位置に置いた名前付き RGBA 層を `pixel_layers` に入れる。
色、縦横比、占有率、画面内の寸法と位置を比べ、差が大きいときや別名の見本と拮抗するときは
見本名を採用しない。手指定の名前を優先する。結果の `meaning.basis` で手指定、見本、形状と配置の
どれに基づくかを確認する。推定した部品名や `kind` は既存の部品表に自動適用しない。

**前後関係と下地**　縦・横・斜めの走査で、遮蔽物の両側に同じ部品が現れる回数を比較する。
矛盾する順序は強い根拠を優先し、循環する関係は `conflicts` に残す。手掛かりが足りない場合は
役割と画面下端の位置を使い、同点は ID 順に並べる。丸みや面の傾きは形状からの仮定。
下地は奥と推定した層から補間する。複数の面が交差する場合は輪郭の連続性を調べ、既知の色を
固定して粗い解像度から細かい解像度へ補う。境界の未分類画素も最大 2 画素まで候補に含め、
`fringe_pixels` に数を残す。単眼の画像だけでは模様の続き、透明物の内訳や、物を外した後の
影と反射は決まらない。実際の反対側の視点や別撮りの下地と比較してから 3D へ反映する。

`estimates.npz` の `role` は役割番号、`depth_relative` は同じ画面内で手前が 0 側、
奥が 1 側の相対値。`depth_valid` で有効域を選ぶ。`behind_id` は補完元、`fill_owner` は
外す部品の ID、`method` は `report.json` の `methods` の番号。観測側の `part_ids` と照合する。
復元候補側では ID を振り直すため部品名で対応付ける。相対値を `depth_m` に転記しない。
復元案を `--infer` の観測入力や見本に戻さない。別の部品を調べるときは `observed/` から始める。
CLI の `--plan` と MCP の `astrally_check` で `pixel_plan.inference` を確認できる。

### 複数の影と模様の復元

織物やタイルの上で影が交差するときは、まず `--infer` を使う。同じ表面の繰り返しや
安定した色を確認できる場合、対象の接地点付近から連続する暗部をたどる。
`lighting.directions_degrees` は画像の右を 0 度、下を 90 度とした影の伸びる方向の候補。
単眼画像から光源の個数や位置は確定できない。対象を残した補正と、対象を外した補正を
それぞれ `illumination.png` と `relit.png` で確認する。方向の根拠が足りないときは
接地影の検査に戻るか、模様だけを補って影の補正を見送る。

- `lattice` は模様をずらすと重なる二つの方向を調べる。斜めや千鳥配置にも対応する。
  同じ位置に相当する観測点を 3 点以上照合し、色の推定から取り分けた画素と、
  物体の輪郭の外側でも一致を確認する。繰り返しを支える画素数は `pattern_support` に残す。
- `patches` は周期が見つからず、周囲の色と細かさが似ているときに使う。
  完全に見えている小片を選び、境界の色差が小さいものから配置する。影は近傍の平均色を
  使って補正し、粒状の変化を保つ。一度しか現れない文字、紋章や木目の位置は復元できない。
- `estimates.npz` の `pattern_sample` は模様の参照元を左上から行優先で数えた番号で、
  `-1` は参照なし。周期模様では合意した色に最も近い観測点、小片では採用した画素を示す。
  `--probe X Y` で補完方式と周期模様の支持数を調べられる。

**光源別のパスがある場合**　同じカメラと時刻で、対象が各光源を遮る割合を
グレースケール 8 ビット PNG に出す。対象以外の影は含めない。黒は遮蔽なし、白は
完全遮蔽で、中間値は線形の遮蔽率。マスクは入力画像と同じ寸法・向きで用意する。
光源は 2〜16 灯。次の例を `lights.json` に保存し、各マスクを同じディレクトリに置く。

```json
{
  "ambient": [0.20, 0.20, 0.20],
  "lights": {
    "key":  {"rgb": [0.55, 0.45, 0.30], "shadow": "key.png"},
    "fill": {"rgb": [0.25, 0.35, 0.50], "shadow": "fill.png"}
  }
}
```

```sh
astrally --json create-3d flat.png --infer study-03 --lights lights.json --probe 125 84
astrally --json create-3d study-03/proposal/relit.json --pixels replay-03
```

`ambient` は遮られない光、`rgb` は各光源が受け面に与える相対的な線形 RGB 照度。
同じ材質で照度比が一定の範囲を使う。可視部分の sRGB を線形値に戻し、
環境光と各光源の残った寄与を足してから、影のない場合との比を一度だけ適用する。
模様の推定にもこの補正後の観測点を使う。透明・半透明画素は変更しない。
一つでも受光量が本来の 1/16 未満のチャンネルがあれば暗部を増幅せず、
`light_unsupported` に記録する。`light_overlap` は遮られた光源の数。
マスクの位置ずれ、白飛び、鏡面反射、強いトーンマッピングには注意する。
実写や複雑な材質では、影のない別撮りや CG で光源を切り替えた結果と比較する。
補正した画素を独立した観測やキャラクターの形状照合に使わない。

### 反射面と接地影の確認

球面に映り込んだ色や照明を部品として扱うと、ハイライトだけが手前に飛び出す。
`--infer` は輪郭に沿ったコントラスト、明暗差、光沢の位置と色、周囲の材質の連続性から
同じ面に属する領域を推定する。球状の反射面と、単一の面に囲まれた小さな輝点が対象。
別部品として名前を指定した部分は統合しない。観測した ID は `observed/front.npz` の
`part_id`、推定した所属は `estimates.npz` の `surface_id`、分類は `reflection` に保存する。
`--probe` は `observed_part` と `part` を返す。反射元の物体そのものは特定しない。
ロゴや白い模様との取り違えは、別の光や角度で撮った画像と照らし合わせる。

影の補正では `--focus` の下端付近に暗部があるかを調べ、影を受けた面の周囲から
明るさと色を推定する。隣の物体に近い領域では補正を弱める。光の当たった部分と
色の比率が合わない場合や、比較に使える面が足りない場合は変更を控える。
`estimates.npz` の `shadow_weight` は 0〜256、`report.json` の `shadow` は受け面と変更画素数。
対象がないときは影の出力を作らない。補正に使える根拠がなければ `relit.png` は
`restored.png` と一致する。離れた長い投影、複数光源で重なる影、色の似た暗い模様は要確認。

```sh
astrally --json create-3d docs/assets/color-quality/standard.png --infer optics-01 --focus region_003 --probe 741 110
astrally --json create-3d optics-01/proposal/relit.json --pixels optics-replay
```

補正前後の画像、影のマスク、隣の物体とその接地影を同じ倍率で比較する。
補正結果は造形と光の検討用。正本の反射や影は実際の形状、光源、材質で調整する。

## 画素から部品をたどる

髪と飾りの重なりや、手前のガラス越しに見える物を調べるときは、同じカメラ、時刻、
解像度で部品別に書き出した画像を使う。隠れる面も各部品の画像に残す。
完成画からの推定は上記の `--infer` に分け、Blender や Sculta の正本はそのまま保管する。

`parts.json` の `pixel_layers` に部品名とファイルを指定する。例えば次の部品表では
パネルを固定距離に置き、ガラスの奥行きは画素ごとに変える。

```json
{
  "version": "astrally.creation/1",
  "parts": {"panel": {"kind": "prop"}, "glass": {"kind": "fx"}},
  "pixel_layers": [
    {"part": "panel", "rgba": "panel.png", "depth_m": 2.0},
    {"part": "glass", "rgba": "glass.png", "fields": "glass.npz", "field_id": 7}
  ]
}
```

- 入力画像は同じ大きさの sRGB、ストレートアルファの RGBA8 PNG。上限は各 8,847,360 画素、
  合計 255 層。小さな部品も同じ画面座標で用意する。全ファイルを部品表の下に置く。
- 奥行きが分かっている各層に `depth_m`（一定距離）か `fields`（NPZ）を一つ指定する。NPZ の `depth_m` は
  高さ×幅の float32。α が正の点にはカメラからの正の有限距離をメートルで入れる。
  手前から順にリニア光で合成し、同距離ならリストの先頭側を手前に置く。部品ごとに複数層を使える。
- `field_id` は任意。指定時は、α が正の全点で NPZ の `part_id` または `object_id` と照合する。
  手前の物だけが記録された深度パスを、奥の物に流用しない。`tick_120` があるパスは時刻も照合する。
- 移動量を渡す場合、NPZ に前フレームへの `backward_px`（高さ×幅×2 の float32、右・下が正）と
  無効点の bool 配列を入れる。`Fields.sample` の双方向パスでは `disocclusion`、
  `Temporal.Passes` の逆方向のみのパスでは `occlusion` を使う。動きが不明な点は無効扱い。
  これらは照合用。動きは 3D 形状やリグで直し、完成画を変形せずに再出力する。

```sh
astrally --json create-3d parts.json --plan
astrally --json create-3d parts.json --pixels review-01 --focus glass --probe 12 8
astrally --json create-3d review-01/parts.json --pixels review-02 --reference composite.png
```

`--plan` と MCP の `astrally_check` は画像を読まずに計画を返す。MCP の `astrally_guide` では
`3d-creation` を開く。`--pixels` は Lispect、Z3、Clang を使用し、Blender を起動しない。

1. `composite.png`、指定部品のみの `only.png`、指定部品を外した `without.png` を見比べる。
   左上を (0, 0) として `--probe X Y` を繰り返すと、完全に隠れた点も含め、部品名、RGBA、
   奥行き、移動量を手前から `report.json` に記録する。
2. `front.npz` は α が正の最前面の `part_id`、`layer_id`、`depth_m`、`backward_px`、
   `occlusion` を持つ。ID の 0 は空白。数値 ID と部品名の対応は各版の `report.json` にある。
3. 保存したフォルダを複製し、部品別 PNG を描き直すか、同じ部品に新しい層を足す。
   出力先の `parts.json` は画素の再編集用。3D 組み立てには元の部品表を使う。
4. `--reference` は部品表からの相対パス。全 RGBA の差を調べ、各点の最大絶対差を
   `difference.png` に残す。差があれば終了値 1、入力や実行のエラーは 2。
   一致しても部品分けや動きの妥当性は別途確認する。

着想は LinkHUB の [Conxel の公開理論](https://github.com/ShironaLink/LinkHUB-Conxel/blob/main/paper/README.md)。
[ライセンス第1条・第8条](https://github.com/ShironaLink/LinkHUB-Conxel/blob/main/LICENSE)にある
独自実装の扱いを確認した。公式ツール、コード、作例、配布資料は組み込んでいない。

## 仕上げと計測

`visual_review: pending` は目視確認が残っている状態。
[Blender 工程](../.agents/skills/astrally-blender-workflow/SKILL.md)で法線、UV、接点を点検し、
[表面の再照明](SurfaceProduction.md#artwork-to-3d)と動作確認に進む。
セル調なら Eevee、光の輸送を重視する場合は Cycles を候補にして、同じカメラと時刻で比較する。
既存の World や Metal の制作指定を維持する。

保存版を開き直し、最接近時のカメラ、時刻、露出、解像度を固定して次の順に比較する。

1. **形状**。細分化と実変位を残した単色表示で輪郭と接点を確認する。崩れたら形状を直す。
2. **材質**。同じ光で材質を戻し、次に主光源を左・右・背後に移す。固定された影や反射があれば地色を調べる。
3. **本番照明**。実写調ではHDRで明暗の階調を保ち、グローバルイルミネーション（GI）で反射光の回り込みを表現する。
   直接光のみの画と比べ、日陰の明るさ、色移り、接地影を確認する。
   本番の光に戻してカット全体を再生し、細部のちらつきや模様の滑りを確認する。

比較した版、カメラ、フレーム、差が出た箇所と修正した工程を残す。
[原画照合・原動画比較・独立審査](../AGENTS.md)を経て本番に進む。

チェックアウトで `.venv/bin/python tools/benchmark_creation.py --count 500` を実行すると、
同じ GLB の反復読込とコレクション共有を比較できる。各方式で Sculta を1回、Blender を1回起動し、
形状生成から保存・再読込までを測る。別プロセスで両方の配置、外寸、面数、材質の有無を確認する。
反復回数の削減と実時間の倍率を分ける。最終レンダーは計測に含まない。

制作全体を比較するときは同じ仕様、原画、照明、解像度、時刻、機材を固定する。
Sculta CLI の形状生成、Blender CLI、常駐 Blender＋MCP、両ツール併用を分けて記録し、
形状のみの結果は同じ形状工程で比較する。初回と再実行を分け、ピークメモリ、入出力トークン、
ツール呼び出し、修正回数、寸法誤差、画面上の不具合、承認までの総時間を残す。未測定は空欄にする。

## カット照明の設計と比較
[共通のカット照明ワークフロー](ShotLighting.md)で、原画と連続したカットの意図を固定し、
カット別の光を設計する。照明だけを変えた実出力の比較と、合成後に保護部位が隠れていないかの
検査は別々に行う。機械検査を通っても、上映したときに芝居を読めるかは人間が確認する。

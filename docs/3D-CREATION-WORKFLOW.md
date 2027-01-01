# 3D creation workflow

ゲーム背景や小道具の違和感を調べるときは、[モデルの細部と比較手順](GameModelDetail.md)から
症状を選ぶ。CLI では `astrally docs astra --search "車輪が浮く"`、MCP では
`astrally_plan(brief="車輪が浮く")` で該当する検査を探せる。

画像や回転動画から、8方向の形を保ったまま細部を加えるときは、
[img2threejs と Three.js による360度確認](Img2ThreeJS.md)を使う。
MCP の `astrally_img2threejs({})` で入力と手順を確認し、
`astrally_plan(ids=["hybrid-turntable"])` で工程と検査方法を取得する。

## 制作課題とツールの索引

[@everyonebpup の記事](https://x.com/everyonebpup/status/2137120456121409974)の
第10節にある14分野・228件のリポジトリ名と、制作例をもとにした42件の検査手順をローカルで引ける。
`astrally create-3d parts.json --plan` の `field_guide.suggestions` で部品別に候補を確認する。
`astrally_plan(ids=["field-guide"])` からも使い方を確認できる。

| 調べたいこと | CLI | MCP |
|---|---|---|
| 分野名と手順ID | `astrally docs astra --field-guide` | `astrally_plan(field_guide="")` |
| 接地中に足が滑る | `astrally docs astra --field-guide foot` | `astrally_plan(field_guide="foot")` |
| 手持ち道具のずれ | `astrally docs astra --field-guide 把持` | `astrally_plan(field_guide="把持")` |
| CADの検査と候補一覧 | `astrally docs astra --field-guide cad` | `astrally_plan(field_guide="cad")` |
| リポジトリ名で検索 | `astrally docs astra --field-guide three.js` | `astrally_plan(field_guide="three.js")` |

手順の `group` を再検索すると同じ分野の候補が出る。リポジトリ名とURLは記事掲載時の情報で、
稼働、ライセンス、品質の確認は別途必要。`inspect` で導入前の確認事項を読む。
索引からのダウンロード、実行、設定変更はない。既存の担当エンジンと承認条件を維持する。

1. `brief` で参照画像ごとの用途と変更禁止点を決める。対象に合う検査を選び、撮影条件と版を固定する。
2. `sheet` で承認版と候補を同じ画角で並べる。下の輪郭補正は形の診断に使う。
   床のある接地確認用の画像と、床を除いた輪郭用の画像を分ける。人物の必須方向は省略しない。
3. `blind` で独立評価用の資料を準備する。比較図のパス、向き・時刻、観察した症状と原因仮説を分けて
   `previews/review.md` に記録する。既知の接地不良や照明の左右差を入れた試験版でも見落としを調べる。
4. `restore` で後退した点を別版で修正し、改善済みの箇所も再検査する。
   手順の表示は検査を実行した証拠にはならない。

### ゲーム開発の作業別OSS

[ナギさんのOSS地図](https://x.com/nagi_aiwatch/status/2134587321706274983)の8分野32件を
同じ索引で検索できる。前の228件と共通する4件は同じリポジトリにまとめた。
`astrally docs astra --field-guide game-oss` または `astrally_plan(field_guide="game-oss")` で
全件を表示する。引数を `GLBが重い`、`棒立ち`、`ドット絵`、`CurioMesh` などに替えて絞り込む。
`use` は適した作業、`skip` は見送る条件、`check` は採用前の検査。
既存の索引にもある候補は検索結果の `game_oss` 内に追加情報を表示する。

| 検索語 | 分けて試す工程 | 保存版での確認 |
|---|---|---|
| `game-2d` | Pixeloramaの連番をFree Texture Packerでまとめる。動的照明がある場合だけLaigterを試す。LDtkのマップとjsfxrの効果音は別途用意する | エンジン上で原点、コマ順、当たり判定、発音時刻を比較する |
| `game-3d` | スキャンした自然物はCurioMeshの候補を原本と比較し、形状確認後にglTF-Transformで配信用の複製を作る。人物は別途Mesh2Motionで試し、必要ならHandcraftで指を調整する | 輪郭・破面・UV・三角形数を記録し、対象環境で復号と再生を確認する。人物は接地と握りも再検査する |
| `game-godot` | TrenchBroomの仮組みをfunc_godotで取り込む | 尺度、上下軸、通路幅、衝突判定、再取込後の差を調べる |

`create-3d --plan` の `field_guide.game_oss.parts` から部品別の候補を引く。
機械と車両では穴や軸の位置、別部品の境界、可動域を保つ。自然物での結果を機械に当てはめない。
`game_mesh` を指定した既存のLispect検査、モデル全体の目視検査、承認手順は維持する。
記事中の実測は著者の事例。導入前に対象版と配布元を確認し、コード、画像、動作データ、
組み込みライブラリ、ビルド済み製品の条件を区別する。索引は利用許諾や動作を保証しない。

## CurioMesh と glTF-Transform でゲーム用のGLBを書き出す

`create-3d --game-ready` は指定したBlenderマスターの静的メッシュ1個を処理する。
[CurioMesh 1.1.0](https://github.com/CurioCrafter/CurioMesh/releases/tag/v1.1.0)を
バックグラウンドのBlender内で読み込み、[glTF-Transform](https://gltf-transform.dev/)の
NodeIO と Meshopt で書き出す。実行時の自動インストールや常用Blenderへの登録は行わない。
通常の `-o stage.blend` ではこの処理を実行しない。

### レシピと実行

同じフォルダにある `stone.blend` のオブジェクト `Stone` を対象にする例。
単位はメートル。親子関係、拘束、モディファイア、シェイプキー、アニメーションのない
表示中のローカルメッシュを選ぶ。閉じた立体を対象とする。リグ付き人物や組み立て全体は対象外。

```json
{
  "version": "astrally.creation/1",
  "master": "stone.blend",
  "parts": {
    "rock": {
      "kind": "nature",
      "objects": ["Stone"],
      "game_mesh": {"uv": "UVMap", "max_triangles": 4096, "min_quad_percent": 0}
    }
  },
  "game_export": {"method": "lod", "max_triangles": 4096}
}
```

```sh
.venv/bin/astrally create-3d parts.json --plan --require-mcp
.venv/bin/astrally create-3d parts.json --game-ready game-r01 --require-mcp
lispect --json verify game-r01/checks.lisp
```

MCPの利用は既存の設定を引き継ぐ。必須の場合は例の両方に `--require-mcp` を付ける。
macOS の Codex では Blender を起動する処理をサンドボックス外で実行する。

| game_export.method | 処理 | 対象 |
|---|---|---|
| `lod` | CurioMesh の `gamelod.make_lods` に三角形上限を渡す。ネイティブ Reducer がない場合は停止 | nature、prop |
| `quads` | CurioMesh の `TRIAD_Q_LITE` で上限の半分を目標面数にし、再読込後に全四角面を検査 | nature、prop |
| `keep` | CurioMesh を通さず三角形数を維持して圧縮 | 上記に加えて mechanical、vehicle、accessory |

`game_mesh` の検査を指定した場合、UV、四角面率、予算、指定したPBR検査を追加で通す。
既存のテクスチャが古いUVに結び付いている場合は、再ベイクと再検査が必要。
`game_export.smooth` は省略時 false。軽量化後に全ポリゴンをスムーズにしたい場合だけ true にする。
[Blender公式の Shade Smooth](https://docs.blender.org/manual/en/latest/scene_layout/object/editing/shading.html)
に従い、面境界の陰影だけを和らげる。輪郭の折れは残るため、硬い稜線を保つ場合は使わない。
検証用の凹凸付き球体では同一カメラ・平行光で45度ずつ8方向を比較し、1,910四角面のまま面境界の陰影が減った。
凹部には原形との差が残った。自然物の形状比較には通常のLOD版も残す。

### 出力と検証範囲

- `asset.blend` は対象を差し替えた編集可能なコピー。`raw.glb` は再読込後の対象だけを出力した圧縮前のGLB。
  `asset.glb` は **EXT_meshopt_compression 対応の読み手が必要**。対象端末で表示を確認する。
- SDKで圧縮版を復号し、圧縮前と頂点属性、三角形の順序と向き、ノード変換、材質名と割当、画像バイト列を照合する。
  元のBlenderシェーダーの再現性は別途確認する。属性の量子化は追加しない。
- `checks.lisp` は保存版の測定値によるLispectの検証式。`report.json` に入力と出力のハッシュ、
  Blender・CurioMesh・SDKの情報、警告、MCPと証明結果を残す。三角形数と予算、立体の投影指標、
  非多様体・不整合な辺や面積ゼロの三角形の検出数、UV有効数、復号後の三角形数、容量削減を検証する。
  小さなモデルなどで圧縮版が縮まらない場合も失敗とし、新規出力先に結果を公開しない。
  証明式の再実行は記録した数値のみを検査する。モデルを変更した場合は新しい出力先で再実行する。
- 技術検査後も `visual_review` は pending。照明・材質・シルエットと動作条件は別途レビューする。

### 別環境での準備

作業用Pythonの `sys.prefix/astrally-tools`、または環境変数 `ASTRALLY_GAME_TOOLS` の絶対パスを使用する。
Blender、Node.js、Lispect、Z3を確認する。下はこのMacで確認した公式配布物の組み合わせ。
配布ZIPのラベルはBlender 5.2、実行確認はApple siliconのBlender 5.3.1。新しい空のツール用フォルダで実行する。

```sh
mkdir -p .venv/astrally-tools
cd .venv/astrally-tools
curl -fLsS https://github.com/CurioCrafter/CurioMesh/releases/download/v1.1.0/curiomesh-1.1.0-blender-5.2-extension.zip -o curio.zip
echo '1dac56045893d0e84f75ccdf172fa6b5de81428e98ce893f9a7fae01fb779efe  curio.zip' | shasum -a 256 -c - && unzip -q curio.zip -d curiomesh
npm install --prefix . --ignore-scripts --no-audit --no-fund --save-exact @gltf-transform/core@4.5.1 @gltf-transform/extensions@4.5.1 meshoptimizer@1.2.0
```

## 輪郭補正

[おじぎねこさんの解説](https://x.com/ojigineko_tips/status/2137862493552902567)と
[配布手順](https://rinkaku-hosei.pages.dev/)をもとに、形のずれを診断する。
`astrally docs astra --plan contour`、MCP では `astrally_plan(ids=["contour"])` で呼び出す。
既存の Python 環境に Astrally の `[head-fit]`（OpenCV、SciPy、NumPy）と Lispect、Z3 が必要。
不足時は導入前に確認する。外部送信・有料生成・公開は別途許可を取る。

### 1. 比較する部位と画像をそろえる

対象が不明なら、最初に「どのモデルのどの部分を合わせますか？」と聞く。次に不足している
原画と編集元の場所を確認する。質問は一度に一つ。元ファイルを残し、作業先を伝える。
`ref/` と `renders/v1/` に向きごとに同名のファイルを置く（例 `front.png`、`diag.png`、
`side.png`）。PNG、JPEG、WebP に対応し、拡張子を除いた名前で照合する。
三面図は向き別に切り出す。左右の向き、ポーズ、平行投影、画角を確認し、白または透明背景で、
影・床・文字を除く。指先や足先まで余白を残す。分離した前景も測るので小さなゴミにも注意。

資料が不足する場合は手元の向きで診断するか、承認済みの原画から補助案を作るかを監督と決める。
Codex への依頼例は「同じ縮尺と高さ、遠近なしで正面・側面・背面をそろえる。顔は髪をまとめ、
正面・45度・真横で頬と首を隠さない」。Muse 等で回転を補う場合は全身図と顔の拡大を渡し、
左右の目印を固定して正面から45度刻みで一方向に一周する順序を指定する。反転と折り返しを
調べ、必要なら反対側の別テイクや顔の寄りを使う。角度を実測してぶれや瞬きを除く。
生成案は独立確認まで草案。検査対象のレンダーを欠けた原画の代用にしない。
一方向での診断は可能だが、奥行きや全方向の一致は未確認のまま残す。

### 2. 線を重ねて確認する

```sh
astrally board contour --ref ref --model renders/v1 --out review-01
astrally board contour --ref ref --model renders/v1 renders/v2 --out review-02 --bands 100 --height-mm 1660 --near 10
```

MCP ではプロジェクト内の相対パスで
`astrally_contour(ref="ref", model=["renders/v1","renders/v2"], out="review-02", bands=100, height_mm=1660, near=10)`。
版は古い順、出力は新規フォルダ。先に `compare.png` で原画、各版の画像と重ね図を開く。
赤が原画、青が CG、緑が画面左右の差（px）。同じ部品を拾えていなければ入力を直して再計測する。

登録済みカメラは `ref/views.json` で `same` を指定する。下例は正面だけ色を絞り上半分を測る。

```json
{"*":{"align":"same","bg_tol":14},"front":{"measure":[0,0,1,0.5],"color":"#f8d8c8","tol":15}}
```

- `same` は同じ縦横比で解像度だけを合わせる。既定の `box` は上下端と水平中心を合わせるため、
  身長差が消え、片側の厚み差が左右に分かれることがある。`center_band:[0,0.15]` なら上部15%で中心を決める。
- `measure` は原画の左・上・右・下を0〜1で指定。外形全体の距離と混同しない。
  `color` は RGB 各成分の許容差を `tol` で指定。指定がなければ透過または背景色との差で抽出する。
  白い服が欠けたら透明背景を使うか `bg_tol` を下げる。
- 髪と重なる顎や目は両方のフォルダに `front.lines.json` を置き、各画像を拡大して同名の線を
  左上 (0,0)、右下 (1,1) の点列で記す。線は枠とは別に全長を測る。例は次の通り。

```json
{"_anchor":[[0.3,0.4],[0.7,0.4]],"jaw":[[0.2,0.5],[0.3,0.7],[0.5,0.8]]}
```

意図した部分図は修正箇所以外の対応点を同じ順で2点以上指定する。既定の位置合わせでは
`_anchor` が優先され、回転・等方拡大・移動を推定する。`same` では移動せず、画面端で切れた入力を拒否する。
`cropped` や `outside_frame` が立ったら、画面外の範囲とスケールを再確認する。

### 3. 一度に一部位を選ぶ

`result.json` の `versions → 版 → 向き` に、双方向の最近傍距離の平均・最大、許容差未満の割合、
手描き線別の値、上からの高さ別の `bands`（既定20段）を記録する。単位は原画の対象の高さに対する
百分率。`--height-mm` に写っている対象の高さを指定すると mm に換算する。許容差は既定で高さの1%。
生成画との差や換算値は実物の測量値ではない。

`top` は向き別に最大3件。左右は画面基準で、正は出すぎ（内側へ）、負は不足（外側へ）。
共通する走査行の最外端なので、腕が重なる胴や片側しかない枠は部品別の画像や線で確認する。
空の段は未測定。手描きの数 px の誤差を追わない。全方向から候補を3件以内に絞り、
場所・方向・量を示して一つを選ぶ。画像しかなければ診断まで。

### 4. 保存版を修正し全方向を測り直す

正面で幅、真横で厚み、斜めで角の出方を確認する。下記の調査手順を経て共有形状を複製上で直し、
同じカメラで全方向を再出力する。`summary` の平均と各版の `regressions` を併読し、直前の版より
悪化した平均・最大・線・左右の段、消えた段を報告する。中心移動も確認する。
`checks.lisp` と `lispect` は段の左右の差の合計、比較した非負誤差の大小判定、比較枚数の算術を検証する。
抽出やカメラの正しさ、形の良否は証明しない。検証失敗時は出力を止める。

### 5. 目視で版を選ぶ

原画・旧版・新版を並べて監督に示す。表情、顎下の筋、継ぎ目、隙間、貫通を見て、悪化したら
旧版を保つ。色・光沢・毛束・動きは別に検査する。平均半減や2回の停滞は方針を見直す目安。
残差と未測定範囲を残す。3回連続失敗時の再設計、全体検査、8方向、`board fit`、独立審査、
監督承認は引き続き必要。診断は承認記録を発行しない。

## Codex とヘッドレス Blender で画を詰める

[にくさんの制作例](https://x.com/29meat_ai/status/2135743374787227777)から、少数の静止画を
自分で見て 3D の生成元を直す手順を取り入れた。Codex が Python の編集、描画、画像の確認、
再検査まで担当する。端末ごとの速度は実測する。CLI では `astrally docs astra --plan blender-loop`、
MCP では `astrally_plan(ids=["blender-loop"])` と `astrally_guide(name="3d-creation")` を読む。
このリポジトリでは `source .venv/bin/activate` を実行するか、以下の `astrally` を
`.venv/bin/astrally` として呼び出す。

Codex への依頼例

> 承認済みのカメラと尺を保ち、夕方の街の遠景が単調に見える原因を調べて。
> 冒頭、屋根を越える瞬間、最接近、逆光、着地を同じ時刻で比較して、街並みの生成元を直す。
> 変更前後の PNG、採用理由、未解決点、1 枚あたりの実測秒数を残して。

### 1. 保存版を再現できるようにする

- 対象はローカルで再現できる Blender のショット。原画、監督の GO、部品計画、人物や原動画の
  必須照合を維持する。[初回設定](WorldHarness.md#blender-mcp-setup)を引き継ぐ。
  保存版のバッチ描画に常駐 Blender MCP は不要。未保存の編集は確認済みの対話セッションで扱う。
  MCP 必須の検査や登録・署名案件の指定経路は変えない。
- 新規なら Codex が案件内の `scene.py` に構築処理をまとめる。空シーンから始め、部品 ID、
  配置、乱数シード、光源、カメラ、フレーム範囲と fps を固定する。既存作は承認済みマスターの
  複製から必要な層だけを更新する。版ごとにスクリプト、入力と編集可能な .blend を残す。
  下例はコードを確認済みで、末尾の出力先を `sys.argv[-1]` から読み、新規保存する場合。
  macOS の Codex では Blender を起動するコマンドごとに最初から `require_escalated` を使う。

```sh
blender -b --factory-startup --disable-autoexec --python-exit-code 1 -P scene.py -- "$PWD/shot-r01.blend"
astrally blender --blend shot-r01.blend --tool env_report -- --limit 20
astrally blender --blend shot-r01.blend --preview look-r01 --backend cycles-metal --samples 16
```

### 2. Codex が同じ時刻の PNG を見て直す

`--preview` は保存範囲の先頭、1/4、中間、3/4、末尾を半解像度で描く。短い範囲は重複を除く。
接触、最接近、遮蔽の切り替わりが抜けたら `--at 1 53 120 189 240` のように実際の
Blender フレームを昇順で指定する。1 始まりの 8 秒・30 fps なら最終は 240。
`shorts_workflow.capture_frames` は 0 始まりなので保存版の開始フレームを足し、必須時刻を全て残す。

1. Codex が `preview.png` と各 `frame-*.png` を開く。まず構図、奥行き、背景の反復を調べる。
   次に原寸で接地、貫通、反射、白飛び、暗部の輪郭を確認する。最後に別角度と動きで回帰を探す。
   3 回の確認を初期試作の目安にし、改善根拠のない編集は加えない。
2. 影響順に最大 5 件を記録する。例えば「F120 で手前の屋根と奥の壁が同化する」なら、
   単色の形状でも重なるかを見て、配置と照明を切り分ける。モデリングの問題は
   [最初の修正前に調査](#モデリングの問題を調べる)する。共有部品と隠面を含めて全体を調べる。
3. 変更する要因を一つに絞り、`scene.py` や元の編集層を直し、新しい保存版から同条件で再描画する。
   変更対象以外のカメラ、時刻、露出、解像度、シード、表示変換を固定し、元版・修正版・原画を並べる。
   各版の作業メモに「版とフレーム／画面位置／症状／保護する細部／変更と予測／再検査結果／未解決」を残す。
   同一問題で検証済みの修正が 3 回連続で外れたら[再設計](../AGENTS.md#zero-based-repair-after-three-consecutive-misses)に移る。

### 3. 動きと独立審査を経て連番を作る

承認済みの演出に沿って低コストの全尺を納品速度で再生し、音、視差、接触、ちらつきを調べる。
[独立した静止画審査](../.agents/skills/astrally-cinematic-review/SKILL.md#before-the-full-render)
には同じ時刻の 720p または 1080p の 2〜3 枚を使う。審査用には中立名の画像だけを渡し、
作業メモやフレーム番号入りの一覧は渡さない。審査の予算を引き継ぎ、未合格なら本番を保留する。

```sh
# 例は 1920×1080 の保存版。低コストの全尺と審査用の静止画を別に作る
astrally blender --blend shot-r03.blend --sequence draft-r03 --percent 50 --samples 8
astrally blender --blend shot-r03.blend --preview review-r03 --percent 100 --at 53 120 189
# 必要な審査を通過した同じ版を本番設定で一度だけ描く
astrally blender --blend shot-r03.blend --sequence take-r03
# 中断した場合だけ、同じ引数と出力先で再開する
astrally blender --blend shot-r03.blend --sequence take-r03 --resume
```

- 各出力先は新規ディレクトリ。`world.blend` は保存版のコピー。`--resume` はシーン、描画コード、
  設定、Blender の版、デバイス情報と完了 PNG のハッシュを照合する。記録済みの連続区間を再利用し、
  未確定の画像は退避する。入力を変えたら新しい出力先で始める。新たに描いたフレームは
  GPU の演算差で別実行と画素値が異なる場合がある。再開の境界を含めて出力を再検査する。
- macOS の既定は `cycles-metal`。実行ログで Metal を確認し、失敗時に CPU へ切り替えない。
  他の OS の既定は `cycles-cpu`。必要に応じて `--backend eevee` を選ぶ。エンジン変更は別試験にする。
  `--samples` 省略時は保存版の値を使い、プレビューだけ Cycles は最大 32、EEVEE は最大 16 に抑える。
  審査で本番と同じサンプル数が必要なら明示する。`--sequence` の既定は縦横 100%。
- 自己完結し、任意フレームを独立に描ける信頼済みのシーン用。整数 fps、正方画素、ステップ 1、
  全画面、単眼、MP4 は偶数寸法。外部依存、未ベイクの物理、コンポジター、VSE、EXR 合成や
  原動画照合が必要な作品には既存の [world](WorldHarness.md) や [仕上げ工程](Finishing.md)を使う。
- `report.json` で画像と時刻の対応、描画秒数、デバイス、復号結果を確認する。`movie.mp4` は
  FFmpeg で作った無音の確認用。必要な音を合わせて再生し、変更点、出力先、実測秒数と残る問題を報告する。
  `visual_review` は目視待ちのまま。技術検査と監督の最終承認を別に記録する。

## モデリングの問題を調べる

問題に気づいた時点で、最初の修正に入る前に無料公開のチュートリアルをWeb検索する。
検索語にはツール名、操作、見えている症状を使い、原因を決めつけない。
作品名や未公開の画像は送らない。検索結果の要約だけで判断せず、該当する解説や実演を確認する。
操作や設定の違いは使用版の公式資料と照合する。

たとえば箱の角が細分化で丸まりすぎたら、`Blender subdivision cube corners too rounded tutorial`
で調べる。次のように、資料から学んだ原理と実物で確かめる仮説を分ける。

- **原理**　[Blender Tutoring の「Why It Melts」](https://www.blendertutoring.com/blog/blender-subdivision-support-loops)
  と[Blender マニュアルの「Edge Loops」](https://docs.blender.org/manual/en/latest/modeling/modifiers/generate/subdivision_surface.html#edge-loops)
  を参照。Catmull-Clark 法では近くの制御点の位置が曲面に影響する。角の両側に補助ループを
  寄せると、丸みが及ぶ範囲を狭められる。
- **予測と試験**　平らな二面が接する稜線で、補助ループの間隔が広すぎると仮定する。
  複製で両側のループを稜線までの距離の半分だけ近づける。細分化レベルを固定し、
  稜線中央の同じ断面で、元の角から曲面までの最短距離が縮むか測る。端部にくぼみが出ていないかも見る。
- **判断**　距離が縮んでも、原画の輪郭や端部が崩れたら採用しない。予測と違った場合は
  実際に現れた症状で再検索する。出典、予測、変更前後の断面と測定値、採否を
  [モデル全体の検査記録](WorldHarness.md#whole-model-inspection)に残す。

## 3D Model Creation で参照と立体を照合する

個人のローカル制作には署名や公開鍵登録を求めない。人物の顔は
[頭部と髪を8方向で合わせる](FaceCreation.md#頭部と髪を8方向で合わせる) 工程で
無彩色の保存版を再検査する。全94項目に合格し、投影矛盾と目視上の欠陥を解消してから
テクスチャーを適用する。色と質感には
[5方向のLispect検査](FaceCreation.md#ローカルの顔制作と5方向照合)を使う。
同じ保存版で正面、斜め前、横、斜め後ろ、後ろの輪郭と色がすべて95%以上になるまで
一致とは報告しない。署名がある場合も同じ検査を行う。

周回映像を使うときは、先に「何を、どの方向から確認できるか」を決める。
正面の一枚から生成した背面は仮説として扱う。カメラが一周して最初の画に戻っても、
袖の裏、金具の厚み、髪の分け目が途中で入れ替わることがある。次の順に確認する。

1. **参照を固定する。** 部品 ID、正本のオブジェクト名、保護する特徴、視点・時刻、
   出所を記録する。実測・原画・生成候補・未観測・棄却を区別する。新規の署名付き制作では
   [model_bindings](ProductionGates.md#model-bindings) に検査対象の立体と参照を登録する。
   生成動画から推測した物差しやカメラを実測扱いしない。
2. **原画承認後に大きな形を決める。** 同じ姿勢・縮尺の編集可能なモデルで、まず単色の輪郭、
   接点、遮蔽を合わせる。人物は [8方向の原画照合](ImageBoard.md#eight-view-verification)
   を維持する。輪郭がずれたら共有形状を直す。色で欠けを隠さない。
3. **中間角を検査用に残す。** 正面から45度刻みの8方向に加え、その中間8方向と上下を見る。
   例として取っ手が本体の裏に隠れ、反対側から現れる区間を選ぶ。対向する面の法線、
   付け根の位置、開口の奥行き、模様の左右を見比べる。裏付けがなければ未観測のまま残す。
4. **保存版を開き直す。** 下記の自動検査で失敗した部品・方向を調べ、同じ作り方の部品と
   全配置を調べ直す。修正後は新しい版で全方向を再検査する。通った角度の使い回しはしない。
5. **材質と動きを別に確認する。** [仕上げと計測](#仕上げと計測) に従って光源を動かし、
   ハイライトや影が地色に固定されていないかを見る。周回は開始・終了だけで済ませず、
   隠れていた面が現れる全区間を等速で再生する。修正箇所と残る不明点を独立審査へ渡す。

### 人物の比較と部分レンダー

人物の新規造形・既存モデルの修正・生成メッシュの検査には
[Character 3D](../.agents/skills/japanimation-workflow/references/character-3d.md) を使う。
`astrally docs japanimation --plan character-3d` で部位別の比較手順を確認できる。
MCP では `astrally_guide` の名前に `character-3d` を指定する。
`character-modeling` の制作計画には同じ手順が `character_3d` として含まれる。
作業開始版、比較基準版、新しい候補版を区別し、原画と同じ構図で検査する。

[0xCheshire の記事](https://x.com/0xcheshire/status/2137553177897746551)を応用し、
全身モデルでスカートの重なりが良く、頭部専用モデルで髪の分岐が良い場合は、
[部位移植の比較](../.agents/skills/japanimation-workflow/references/character-3d.md#compare-a-full-body-and-a-separate-head)を行う。
生成用の上下視点は補助資料とし、左右の後ろ斜めを含む水平8方向を維持する。
複製で毛束だけを移植し、原画の透過線と単色モデルの投影線を重ねて耳の隙間、襟足、
裾の裏地を確認する。地色は再生成を重ねるたびに変わり得るため、承認原画に戻って測る。

編み込みや結び位置を変える場合は、[VHBM の比較手順](../.agents/skills/japanimation-workflow/references/character-3d.md#style-straight-hair-with-vhbm)
を試す。ストレートヘアの原型を保存し、複製でカットの長さ、毛束の交差順、結び位置を記録する。
結び目を一つ動かし、毛根と対象外の毛束が動かないか、編み目の裏側で毛束が貫通しないかを調べる。

#### 人物・髪・衣装・曲面の陰影

滑らかな四角面だけのモデルで、対角線を替えると陰影が変わる場合は
`board reconstruct` の対象部品の `appearance` に `"quad_normals": true` を指定する。
`board turntable` で新規復元するときは計画の直下に同じ設定を入れると、
色の採用に使う視線と法線の角度に反映される。既存の比較基準はそのまま残す。
Lispect、Z3、Clang が必要。硬い稜線を共有頂点で表す部品と直角部品モードは対象外。
[入力・照明・測定結果](research/QuadNormals.md)を参照し、輪郭と陰影を別々に比較する。

#### 段差と貫通穴のある直角部品

登録済みの正面・側面・上面から復元する場合は、[三面図の設定](ImageBoard.md#automatic-geometry-reconstruction)
で対象部品に `"orthogonal": true` を指定できる。単色部品で角の丸まり、穴の奥行き、
透明部のRGBを確認する。[実測と適用限界](research/OrthogonalHull.md)も参照。

#### 品質と速度の500倍目標

同じロック、端末、カメラ、解像度、照明で基準版と候補版を交互に測る。以下は改善目標で、
記事の実績値ではない。案件の合格条件と独立審査は維持する。

- 品質の代理指標は `board fit` の各パネルの RGBA 不一致画素数。基準が正なら
  `候補 × 500 ≤ 基準` を各パネルで確認し、基準がゼロならゼロを維持する。
  全基準がゼロなら倍率は算出しない。線幅、輪郭、接触、原画の色と目視結果も別に残す。
- 速度は同じ検査に合格するまでの準備、修正、再読込、再検査を含む総時間の中央値で
  `候補時間 × 500 ≤ 基準時間` を確認する。未合格や未計測なら達成を報告しない。
- `PYTHONPATH=src python tools/benchmark_review_pixels.py --rounds 5` で
  Lispect の差分マスク単体（`rgba_mask`）と、同じ変更をPNG入出力込みで測る
  `panel_mask_change` を分けて確認する。これは検査処理の計測に限る。

#### 人物の部分レンダーの例

[vastxie の制作例](https://x.com/vastxie/status/2135561185093460075)について提供された解説をもとに、
中国風の女性キャラクターを Blender Python で一から作った一例を整理した。
既存モデルを使わなかったこと、毛の本数、照明の強さ、計測値はこの作例の条件に限る。
既存の資産確認、Humanoit、原画承認、各工程の検査は維持する。

1. **造形前に比較の準備をする。** 資料が食い違う箇所は部位ごとに基準と理由を記録し、
   未決のデザインは監督に確認する。両瞳が見える正面で瞳孔間距離を1として寸法比を保存する。
   斜めの見かけの瞳孔間距離で縮尺を決め直さない。顔の対応点は
   [`astrally detail compare pair.json`](PortraitTextiles.md#face) で照合できる。
2. **周回映像の角度をフレームごとに確かめる。** 等速を仮定せず、既知のカメラ情報を優先し、
   不明なら複数の目印を追って推定する。元フレーム番号、時刻、角度、根拠、推定の不確かさを残す。
   角度を確定できないコマは未判定にし、比較時刻をずらさない。
3. **最初の粗い形から並べて見る。** 姿勢、角度、投影、画角、切り抜き、画像寸法、ピクセル縦横比を揃える。
   [`astrally board overlay`](ImageBoard.md#compare-a-transparent-subject) の **Side by side** で
   原画と透過CGを比較し、次の版からは修正前も並べる。ツールは角度を自動で合わせない。
   縮小して全体の印象、原寸と拡大で境界を見て、差の大きい順に最大3件を部位・方向・量で示す。
   残りも検査記録に残す。形が合うまでは無彩色で直し、照明、材質、細部の順に進む。
4. **肌の地色に影を焼き込まない。** 地色だけの表示で鼻脇や目の下の暗部を調べる。
   同じ形状と露出で主光源を左右から当て、動く陰影と肌本来の色を区別する。
5. **修正中は該当部位だけをレンダーする。** 比較用の複製でカメラを動かさず、接点や周囲の影まで
   含む矩形を指定する。周囲の物体は残す。参照と修正前後を同じ座標で切り出す。
   本番と同じ設定を読み込み、乱数シードを固定して一度に一要因だけ変える。悪化したら元に戻す。
   部分描画が使えない工程では全画面を描画して同じ領域を比較する。
6. **採用前に全体へ戻す。** 入力、設定、シード、再構築コマンドを残す。保存版を開き直し、
   描画範囲の指定を解除して全画面・全必須方向・対象区間を再検査する。
   部分画像は診断用に分け、[全体検査](WorldHarness.md#whole-model-inspection)の合格には使わない。

#### 感想から検査箇所を絞る

以下は原因の候補。まず指摘が出た版と角度で現象を確認し、[修正前の調査](#モデリングの問題を調べる)を行う。

| 指摘 | 最初に見比べるもの |
| --- | --- |
| 別人に見える | 正面・斜め45度・横顔を並べる。目の間隔、目尻の傾き、口幅と口角、下顎の輪郭を測る。 |
| 肌が汚い | 地色と照明込みの鼻脇・目の下を比較する。鼻翼から鼻柱への線や鼻孔の色は原画を基準にする。 |
| 白く平らに見える | 露出を固定し、環境光の強さと主光源の方向を別々に変えて頬と鼻の陰影を見る。 |
| 人形っぽい | 無彩色で頬から鼻への面の連続性、まぶたの厚み、眼球との隙間、虹彩の隠れ方を確認する。次に肌の色むらを見る。 |
| 髪やまつげが帯に見える | 髪の大きな束、細い束、後れ毛を分け、まつげは束の間隔と根元から毛先への細り方を遠近で見る。 |
| 手が不自然 | 皮膚の輪郭を直す前に各指の関節位置と曲げ角を原画に重ね、指ごとに比べる。 |
| プラスチックに見える | 光を固定して粗さの分布とハイライト幅を確認する。布は織り、金属や玉は厚み・面取り・溝の断面も調べる。 |
| 裏地が透ける・突き抜ける | 各層の厚み、縁、間隔を断面で調べる。視線レイで見える箇所を絞り、隠面も三角形同士の交差で確認する。薄紗の形が安定しない場合は断面をつなぐロフト曲面も同じ姿勢で試す。 |

### 保存時に必ず行う形状検査

`create-3d --plan` と MCP の `astrally_check` は `model_guard.required_parts` と
`opposing_pairs` を返す。計画は `pending`。組み立て時は `-o` の確定前に Blender で
候補を再読込し、三角形から次の量を計算する。Lispect と Z3 が必要。

| `reopened.model_geometry` の部品別の値 | 確認する内容 |
| --- | --- |
| `normal_spread_ppm` | 面積で重み付けした単位面法線の二次モーメントの最小固有値。傾けた板や表裏を重ねた板を見分ける |
| `projected_area_ppm` | 正面を −Y、右を +X とし、22.5度刻みで向かい合う8組と上下1組の順に、各側を向く面の投影面積を総表面積で割った18値 |
| `separation_ppm` | 各組で手前向きと奥向きの面の重心を投影面積で重み付けし、軸方向の差を外接箱の対角長で割った9値。逆向きの面や奥行きの欠落を調べる |

各値は100万倍してゼロ方向に丸める。全対象で各値が正であることを要求する。
孤立頂点や面積ゼロの面は根拠に使わない。部品や方向の欠落、検証器の不在、証明の欠落、
検査中の保存版の変更があれば出力を確定しない。既存の `.blend` は上書きしない。

対象は `mechanical`、`architecture`、`prop`、`accessory`、`vehicle`、`character`、`face`。
顔だけを検査するときも `face` の `objects` に頭部の立体を指定する。眼球や制御用のリグだけでは
顔の検証にならない。胴体と一体のメッシュでは18方向の計算は全体に対する値なので、
顔の特徴と一致するかは [顔のベンチマーク](FaceCreation.md#顔のベンチマーク) で別に調べる。
Blender の対象部品では指定したメッシュを一つずつ検査し、最弱のメッシュと対象名を残す。
Sculta は材質で分割されたメッシュをコレクション単位で調べ、各配置を別に照合する。
意図的に開いた服や髪、制御用のリグなどは実際の種類で分け、固有の検査と目視確認を行う。
対象の立体がなければ `not_applicable`。立体の検証済みとは扱わない。

`model_guard.status` が `proved` なら `source_sha256` が保存版の `sha256` と一致することを確認する。
この計算は遮蔽を含むレンダーではない。投影面積には重なった面も含まれ、局所的な穴、
厚みの正確さ、原画との一致、意味の取り違えまでは保証できない。薄い部品や開いた形状で
失敗した場合は、単位・巻き方向・部品分け・実際の断面を点検する。`visual_review` は
`pending` のまま残る。署名付き制作では工程06〜10で正本を再検査する。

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

### 調査から採用した点

添付レポートの「周回映像を形状の証拠と混同しない」という区別を、
[Kling-Omni の技術報告](https://arxiv.org/abs/2512.16776) が説明する映像生成の範囲と照合した。
[L3DE](https://openaccess.thecvf.com/content/ICCV2025/html/Chang_How_Far_are_AI-generated_Videos_from_Simulating_the_3D_Visual_ICCV_2025_paper.html) は生成動画に残る3Dの不整合を調べている。
追加で調べた [Wonder3D](https://openaccess.thecvf.com/content/CVPR2024/html/Long_Wonder3D_Single_Image_to_3D_using_Cross-Domain_Diffusion_CVPR_2024_paper.html) の多視点の法線と色の扱い、
[Eval3D](https://openaccess.thecvf.com/content/CVPR2025/html/Duggal_Eval3D_Interpretable_and_Fine-grained_Evaluation_for_3D_Generation_CVPR_2025_paper.html) の複数の観点に分けた評価を参考にした。
18方向と上記の数値判定は Astrally 独自の検査で、各論文のモデルや Kling の非公開実装は使用しない。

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
衣装の動作を比較する場合は [Symplect3D の Blender 衣装キャッシュ](Symplect3D.md#blender-garment-caches)
を選べる。元のリグと現行の布計算を保存し、作業用コピーから評価済み人体、衣装、固定点と物性を出力する。
単一の規則格子は Cloth、任意形状・自己接触・重ね着・人体付きは LayeredClothWorld で試す。
同じ時刻、カメラ、照明で現行方式を `garment --audit`、候補を `garment` で検査する。
`garment-check` の再計算・Lispect 検証後、新規保存した版を再読込する。失敗時は最後の正常姿勢を保持し、
原画の輪郭、結び目・縫い目、裾の返り、急旋回時の遅れと収束を実時間で比較する。数値の合格と美術承認は別に記録する。

衣装の布シミュレーション後、内外の関係が一定な布面に限って [ThreadFit の3Dレイヤー接触仕上げ](ThreadFitContact.md) を適用できる。候補は別の .blend へ戻し、元の衣装と全コマを比較してから採否を決める。
`create-3d --plan` の `character` と `rig` には `rig_review` が付く。
[Conceptual Smooth Rigging](ConceptualSmoothRigging.md) に沿って関節の断面と接触を検査し、動作の生成方法とは別に結果を記録する。
承認済みの身体やリグは保存済みのマスターを再利用する。
体・顔・毛束・衣装をHumanoitで作る場合は[Humanoit→Blenderの制作ルート](HumanoitCharacterWorkflow.md)を選べる。
人物の原画は正面・斜めを2案以上用意する。顔だけを切り出したテンプレートを見本にしない。
[顔・首・肩の原画照合](ImageBoard.md#portrait-proportions) に従い、審査済みの原画と同じ角度で
頭頂・顎・首の付け根・頬・肩先を実測する。`create-3d parts.json --art-check` または
MCP の `astrally_art_check` で確認する。`--plan` は制作許可を出さない。
ボードには審査済みの設計モデルを固定する。制作候補の別のモデルと新たに撮影した8方向・4詳細は
部品表の `character_art.candidate_reviews` に人物ごとのシートとして登録する。
同一モデルや見本画像の再利用、原画間の首の比率の矛盾、技術検査の未達があれば作業を止める。

正投影の設定画から毛束を組む場合は、`hair` に `"authoring": "hair-views"` を指定する。
[毛束の復元と再計測](HairReconstruction.md) に従い、同じ束のマスクを複数方向で登録する。
`surface groom reconstruct` で断面表と OBJ を作り、各方向の差分と高さ別の左右の誤差を確認する。
`stations.json` の複製を mm 単位で直し、`--stations` で別の出力先へ再生成する。
軽量化した OBJ と毛髪用のガイドは別々に検査し、Blender に取り込んだ後も全方向を確認する。

承認済みの髪メッシュから毛束を生成する場合は、`hair` に `"authoring": "anyhair"` を指定する。
[AnyHair](AnyHair.md) で Alembic の毛髪と頭皮 OBJ、または軽量なヘアカード GLB（ベータ）を作り、
Blender の複製で生え際、分け目、背面の輪郭、首を振ったときの接触を比較する。
重力下の形状として作られた髪は[重力初期補償](FiberProduction.md#gravity-preload)を無風・風ありで比較し、原画の許容差と全コマで採否を決める。
手の造形やポーズをHumanoitで作る場合は、[両手のリグ付きGLBの取り込み](HumanoitHands.md)を使う。
原画・モデル・適合・リグの承認後、人物・動物・多関節の小道具の動作案には
[UniMate の骨格モーション生成](UniMateMotion.md)を選べる。公開重みは CC BY-NC 4.0。
`character` または `rig` に `"performance": "unimate"` を指定すると、計画に検査と引き継ぎ手順が加わる。
生成は別環境で行い、Blender 正本のコピーに動作だけを移して比較する。

成人キャラクターの胴体の二次動作には [Tawawa の参照ベイク](TawawaEngine.md)を検討する。
承認済みリグのコピーで収束、輪郭、衣装との間隔を比較する。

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

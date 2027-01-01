# アニメ3DCGの顔を原画に重ねて検査する

全キャラクターを改訂ごとに検査する。基準は8方向、左右別、可視部位ごとに境界F1が95%以上。
許容幅は原画の2画素。各方向で同じ部位に属する縁の最近傍距離を双方向に計測し、適合率と再現率の調和平均を取る。
平均や全身の面積IoUで不一致を相殺しない。全画素一致、独立した美術審査、監督の承認も別に必要。

`astrally face-to-face face-edges.json` または MCP の `astrally_face_edges(manifest="face-edges.json")` で再計算する。
CLI 終了コードは0が部位検査通過、1が未達、2が資料不正。
v3 の character_style を anime にする。省略しても部位検査が必要。
写実の人物と非人型の被写体に限り、それぞれ photoreal と non-humanoid を宣言できる。
v3 の board fit と board turnaround は `SOURCE.fit/faces/ACTOR/face-edges.json` を確認する。
docs studio --character-gate と character-study check は審査資料のディレクトリの face-edges.json を使う。

## 承認資料の登録と再測定

元の正面・斜めを最優先し、不足時は元絵から補完案を生成する。補完案と検証対象CGを独立させる。
承認済み資料で頭部全体の位置、回転、倍率を一度だけ決め、同じ参照とカメラを使い続ける。
個別パーツの移動、片側の反転、角度ごとの別メッシュは禁止。各回、同じ保存済みモデルを再度開いて全方向を撮り直す。
原画とCGを重ね、部位別の不一致、逆側、隠れ面、既に通った箇所の退行を確認する。
3回連続で未達なら [再設計手順](../AGENTS.md#zero-based-repair-after-three-consecutive-misses) に従う。

### 検証側で固定する入力

制作の部位検査には `astrally.face-edges/2` を使う。検証ホストは原画担当と独立審査担当が確認した
`registration.json` のファイル SHA-256 を `ASTRALLY_FACE_PINS` に設定する。複数の登録値はカンマで区切る。
CLI、証明発行側、stdio MCP サーバーを同じ設定で起動する。MCP の引数や提出物から許可リストを取り込まない。
登録値を編集できる人は検証の信頼主体になる。作者自身が環境変数を設定した結果だけでは承認の証明にならない。
制作データを扱う場合は、ホストが実行環境、Blender と Astrally 本体を管理し、作者の書き込みから分離する。
モデルを改訂する場合は原画・カメラ・マスクの固定を保ち、新しいモデルと部位対応の検査後に新しい登録値を使う。
接続先やグローバル設定は自動変更しない。

- `version` は `astrally.face-registration/1`。正式な型は
  [Registration と View](../src/astrally/production/face_replay.py) にある。
  `source` は保存済み .blend か埋め込み GLB の `{file, sha256}`。全ファイルは登録ディレクトリ内の相対パスで指定する。
  `actor` は配役名、`artwork_sha256` はボードの digest、単体審査では承認原画のハッシュ。
  `frame` は共通の整数フレーム、`center` はメートル単位の投影原点、`basis` はその局所 X、Y、Z を行に並べた右手正規直交基底。
- `objects` は全レンダーメッシュのオブジェクト名から下記部位名への対応表。身体や手などの遮蔽物には `other` を使う。
  眼球と虹彩、左右、耳、眉、鼻、唇、顔、髪は別の可視 ID が必要。眼球には虹彩、顔には目・眉・鼻・口・顎、
  頭部には顔・耳・髪を含める。物体名からの自動推定は行わない。
- `lines="ink"` は独立した線メッシュ `jaw` と `texture` が必要。
  `lines="geometry"` は毛束ごとに独立した形状があり、内部線を毛束同士の境界として審査した場合に限る。
  隣接する可視毛束 ID の境界と投影原点より下の顔の外形を線パスに出す。テクスチャに描いた線や
  ハイライトをこの方法で測定したことにはできない。分離不能な描線は未計測として制作登録しない。
  耳との境界を含む顔の下部を顎線とした原画には[顔面境界の登録](#顔面境界の登録)を使う。
- `views` は下記の8方向をすべて含む。各方向に `panel`、`crop`、`reference_parts`、`camera`、
  `hidden`、`reviewed`、`origin` を指定する。`panel` は原画全体の `{file, sha256}`。
  ボードでは同じ方向のパネル、単体審査では正面、study では正面と左斜めを外部の固定値と照合する。
  `crop=[left, top, right, bottom]` は左上原点、右と下を含まない整数の原寸範囲。全画面のレンダー後に同じ範囲を切り出す。
  可視頭部を切り落とす範囲は不正。`reference_parts` はこの範囲の基準マスクで、`image_sha256` に元パネルの SHA-256 を指定する。
- `projection="board"` はネイティブ画素の正投影。倍率は全方向で共通、`samples_per_pixel=1` とし、
  x と y は切り出し前の全画面座標で指定する。別の拡大率や画像変形は許可しない。
  `projection="study"` は既存の頭部回転式と事前に登録されたサンプル倍率を読み取る診断専用モード。
  旧 A/B 検査の余白付き画像では投影原点に左右・上下各100pxの余白を反映する。
  補完案、未審査、旧版、study 専用投影はいずれも制作合格にならない。

### 目の開口部と口の線を測る場合

Studio の A・B のように、原画で目の開口部と閉じた口の線を囲んだ場合は、
登録の `part_definition` と全8方向の `reference_parts.definition` に
`eye-opening-mouth-line/1` を指定する。原画の注釈とマスクがこの定義に合うことを先に確認する。
定義の混在、登録した部位とメッシュ名の不一致、左右の取り違えはレンダー前に拒否する。
従来の登録は自動変換しない。既存の画像とマスクを保存し、別ディレクトリで登録と取得をやり直す。

| 原画の範囲 | Studio の可視メッシュ | 判定先 |
|---|---|---|
| 目の開口部、上下の縁とまつ毛 | Sclera、Upper liner、Lower lid、Lash.* と虹彩部 | xl / xr |
| 虹彩とその内側 | Limbus、Iris、Pupil、Spark、Catchlight、Lower glow | il / ir と対応する目 |
| 眉 | Brow | bl / br |
| 閉じた口の線 | Mouth | lip |
| 上まぶたの独立した折れ線 | Crease | eyelid_crease として登録し、顔面・頭部に含める |
| 下唇の独立した影 | Lip lower | lower_lip_accent として登録し、顔面・頭部に含める |

正面で画面左にある本人の右目が xl、画面右の左目が xr。横顔でも同じ部位IDを使う。
[study_features](../src/astrally/production/face_parts.py) でこの命名規則の対応表を作成し、
ほかのメッシュの登録と合わせて確認する。折れ線と影は形状・遮蔽検査に残し、Cryptomatte が各物体の
可視寄与を確定した後で顔面に合算する。50%のカバレッジ、原画2px、部位別F1 95%は変えない。
別の命名や開口した口をこの定義に当てはめない。原画で別途指定された線は独立して審査する。

### 取得と再生

Blender 5.3.1 と Astrally の `[finish]` に含まれる OpenEXR で動作確認した。
入力を新しい検査ディレクトリに置き、ホストで登録を固定してから実行する。

```sh
astrally face-to-face registration.json --capture
astrally face-to-face face-edges.json
```

取得は `face-edges.json` と `replay/` を新規作成する。取得の終了コード0は書き出し成功のみ。
検査は毎回、別の一時ディレクトリで保存モデルを開き直す。自動スクリプト、コンポジット、シーケンサー、
モーションブラーを無効化し、同じフレームと登録カメラで Cycles CPU 8サンプルのカラーと
Cryptomatte Object 深度8を同時に生成する。外部依存、未登録の可視 ID、平面の顔部品、屈折などの
未対応表現は不合格。パックされた画像は個別に記録し、ほかのシーン設定はモデル全体の固定に含める。

`*-passes.npz` には再生成した32ビットの Combined と Cryptomatte 全層、ID 表、方向、登録値を保存する。
可視寄与を部位ごとに合算して0.5以上を採用し、全寄与とアルファの不一致は拒否する。
線パス、色画像、マスク、重ね合わせ、レンダー条件と抽出規則も再計算する。
重ね合わせは赤が基準、青がCG、白が共通の縁。提出されたパスを読み込んで正解とみなすことはない。
実行環境・版が異なり同一出力を再現できないときも、既存の証明を流用しない。

`board fit` では `*-full.png` と各方向の実際の fit 画像を切り出し前の全 RGBA で照合する。
`require_fit` も再実行し、結果が未達なら証明を発行しない。現行の `board turnaround` が読む
再構築 assembly JSON には可視部位 ID がないため、アニメ顔の技術合格は取得できない。
`exact` は画素一致だけを表す。MCP では必ず `passed` を確認する。
`provenance_verified` は登録に基づく再生成一致のみを示し、美術審査や監督の承認を与えない。

### 再検証の速度と部位別の診断画面

検証側は登録済みのフレーム、カメラ、範囲、画像との対応を先に照合する。切り出し全体の輝度が
一様なら、可視頭部に必要な輝度差が存在しないため、Blender を起動せずに入力不正として拒否する。
新規アニメキャラクターのスタジオ制作では、再構築前に全方向の原画マスクを検査する。
原画を登録して取得する場合にも、未審査の資料、必須部位の欠落、理由のない未注釈、遮蔽指定と可視部位の矛盾を先に報告する。
提出済みのマスクで原画の可視部位が完全に欠けていれば、その方向と部位を `preflight_rejection` に出す。
Lispect と Z3 で原画の部位ビットが提出マスクに存在しないことを証明する。`provenance_verified` は `false` となる。
頭や肩の輪郭が合い、全体の画素比較に通っても、目・眉・口などの欠落があれば工程を通過できない。
詳しい位置ずれや保存モデル由来の証拠が必要な場合は `--review` で全方向を再描画する。
事前検査だけで合格は発行しない。残った候補は毎回保存版を開き、全方向を再レンダーする。
撮影が終わった方向から EXR の抽出と証拠の保存を進め、Blender の正常終了と最終記録を待つ。
原画と CG の両マスクを含む共通の矩形で距離を計算する。位置、倍率、原画2pxの許容幅は変えない。

輪郭が欠落を隠した事例は [リダの制作記事](https://x.com/LidaMidorin/status/2138887533560008913) を参照。

検証済みの部位ごとの不一致を調べるには、新規 HTML のパスを指定する。

```sh
astrally face-to-face face-edges.json --review review.html
```

8方向の原画・CGと検査値を含むローカル閲覧用ファイルができる。機密の原画を含む場合は元資料と同じ扱いにする。
方向と部位を選び、画像をクリックすると同じ範囲を拡大できる。橙は原画から CG への未一致、
水色は CG から原画への未一致を示す。「許容内」をオフにすると原画2px以内の一致を隠せる。
画像の切替では再検証しない。入力を変更したら新しい HTML を生成する。
通常の検査と同じ終了コードで、部位未達や診断専用の場合も再生成が一致すれば出力できる。
旧版の証拠、対応不明、入力不正では出力しない。HTML は制作証明として受け付けない。

### macOS で複数の保存版を再検証する

ホストの `ASTRALLY_FACE_PINS` に各登録値を固定した状態で実行する。
Mac の Metal デバイス、C++20 対応の Apple Clang、Blender、OpenEXR が必要。

```sh
astrally face-to-face A/face-edges.json --metal-check B/face-edges.json
```

1件だけ検査する場合は `--metal-check` の後ろを省く。最大2件を並列に処理する。
モデルごとに別の Blender を起動し、全方向を Cycles CPU で再レンダーする。
一時 EXR と一時 PNG は非圧縮にし、シーンの永続データは無効にする。
最終 PNG、全精度のパス、マスクと検査記録には通常経路と同じ照合を適用する。
Cycles のレンダーデバイス変更は画素差の原因になるので、既存の CPU 証拠に GPU レンダーを流用しない。

C++ ホストは起動ごとに一時ディレクトリでビルドする。Metal は可視寄与の部位ごとの集計、
輪郭抽出、原画2pxの円内の双方向照合と画素数の集計を行う。線の扱いと閾値は共通。
デバイスやパスが取得できない場合は検証エラーにする。
出力の `reports` は指定順の通常レポート。`runs` は同じ順のレンダー時間とGPU実行時間で、
並列に処理した時間を合算して経過時間にはできない。合否は `passed`、制作承認は別途確認する。

全体時間を比較する場合はリポジトリのルートで次を実行する。出力には新規ディレクトリを指定する。

```sh
python tools/benchmark_face_replay.py A/face-edges.json B/face-edges.json --out benchmark-r01
```

各回とも通常CLIを1件ずつ、次に一括CLIを実行する。プロセス起動から終了までを計測し、
全方向の再生成が検証済みで、両経路の個別レポートが完全一致した場合に限り倍率を出す。
レンダー結果、部位パス、スコアを再利用しない。OSやドライバー内部のキャッシュは消去しない。

### GLB を直接検査する専用エンジン

[C++20 / Objective-C++ ホスト](../src/astrally/direct/face_glb.mm) と
[Metal 描画・ID パス](../src/astrally/direct/face_glb.metal) は、Apple silicon で静止した
Studio の GLB を直接開く。起動、描画、再照合には Blender、Python、外部レンダーサービスを使わない。
通常の Cycles 証拠とは別に、専用の登録と記録を作る。シェーディングと標本位置が異なるため、
Cycles の画像一致や既存の制作承認を引き継げない。

ビルドには Xcode の Metal Toolchain、Apple Clang、pkg-config、libpng が必要。
リポジトリのルートで実行する。指定先は新規の実行ファイル名とディレクトリにする。

```sh
python tools/build_face_glb.py output/astrally-face-glb
output/astrally-face-glb --capture evidence A/registration.json B/registration.json
output/astrally-face-glb --verify evidence A/registration.json B/registration.json
```

登録は前述のホスト固定方式。GLB の実ファイルと SHA-256 を `source` に登録し、
元原画 `front.png` を `artwork_sha256` と照合する。入力の順序と実行ファイルを保持する。
1体または2体、各8方向。現行の対応範囲は `projection="study"`、`frame=1`、
`lines="geometry"` または `lines="geometry-face-border/1"`、`eye-opening-mouth-line/1`、
全方向同じ寸法で全画面の登録。
GLB 2.0 はワールド座標に適用済みの静止三角形、各ノード1メッシュ・1プリミティブ、
連続した位置・法線・必要なUV、16/32ビットのインデックス、埋め込みRGB PNG、
両面不透明の非金属材質を扱う。最大255メッシュ、32テクスチャ。スキン、動的変形、
外部参照、半透明や屈折素材にはこの経路を使わない。別のエンジンへの自動切り替えは行わない。

1回の深度判定で色と物体IDを複数の描画先に同時出力する。横2区画の各4点を合わせた
8点のうち4点以上の可視寄与で部位を決める。元の全サンプルを保持し、共通の境界カーネルで
原画2px、F1 95%を方向別・部位別に判定する。全画面RGBA差も記録する。
出力は `evidence/0` と `evidence/1` の `record.json` および各方向の画素列。
上から行順で `.rgba` と `.overlay` はRGBA8、`.ids` は各画素8個のuint8物体ID（背景0）、
`.masks` は原画とCGのuint16ペア、`.lines` はCGの線ビットを格納したuint16。整数はリトルエンディアン。
再検査ではGLBと全参照を再読込し、再生成した各ファイルと記録を全バイト照合する。
取得成功は終了コード0。再現できた診断は1で `provenance_verified=true`、不正・実行不能は2。
診断は `passed=false` のまま保持し、制作の fit 証明を発行しない。

```sh
python tools/benchmark_face_glb.py output/astrally-face-glb A/registration.json B/registration.json --out timings --repeats 7
python tools/check_face_glb.py A/registration.json timings/evidence/0 A-review.html
python tools/check_face_glb.py B/registration.json timings/evidence/1 B-review.html
```

計時はビルド済みの単体プログラムを毎回新規起動し、GLB読込から再検査・終了までを含む。
初回の証拠取得は別記する。CPUでの独立検算とHTML生成は計時後の任意の追加検査。
上記の一括CLIの測定結果を `--baseline benchmark-r01/summary.json` として指定すると、
モデルファイルの指定以外の登録内容を照合し、通常版の逐次実行に対する倍率を計算する。

### A・Bの横顔を再現する

元の静止GLB、原画、登録、部位マスクを保持した A と B の親ディレクトリを指定する。
SciPy が必要。対象はスクリプトに記録した2つの登録に限る。入力素材は配布しない。

```sh
python tools/rebuild_face_profiles.py original revised
```

頭部と口・鼻の立体形状を調整し、B の首と顎下をつなぐ。出力先は新規作成し、
原画とカメラは変更しない。新しい登録値は診断用で、独立審査や制作承認を代行しない。
再生成後に上記の GLB 検査で両方の全方向を再計測する。

### B の頬・顎・首を再現する（診断用 r06）

登録済みの `form05/B` を入力にする。原画とモデルは配布しない。
SciPy、Trimesh と Blender 5.3.1 を使用した。新しい出力先を指定する。

```sh
python tools/rebuild_face_jaw.py form05/B jaw-r06
```

正面と左斜めの輪郭から下顎の断面を作り、首と頭の重複部分を取り除き、
64辺の接続部を持つ一体の肌を `B-edit.blend` に保存する。
部位IDを区別する検査版は頭と首を同じ境界で分ける。
`B/registration.json` は上記のMetal診断、`cycles/registration.json` は
保存した `B.blend` からの `face-to-face --capture` と再検査に使う。
再生成した登録は別途固定する。全8方向を毎回確認し、補完6方向は診断に限る。

| 原画と部位 | Metal 旧版 → r06 | Cycles 旧版 → r06 |
|---|---|---|
| 正面の顔 | 68.8% → 72.4% | 68.9% → 72.7% |
| 正面の顎 | 59.1% → 71.5% | 58.3% → 71.5% |
| 左斜めの顔 | 60.1% → 78.3% | 60.4% → 78.5% |
| 左斜めの顎 | 32.2% → 88.1% | 32.5% → 88.1% |

既存の合格19件を維持した。左右側面の顎はMetalで左22.6%から16.4%、
右33.5%から32.6%に低下した。顎下の段差とうなじの境目が残り、美術審査は保留。
頭頂部には旧版と同じ190組の面の重なり警告もある。

造形を繰り返す前に、顎の原画マスクと線の抽出範囲を照合する。
この正面原画は顔の境界の414行目以降を含み、耳との内部境界も含む。
一方、`lines="geometry"` は頭部外周にある顔の点を
`y >= camera.y` で抽出する。最初の対象行は452、許容半径は原画2pxに相当する
5サンプル。447行未満の66点は一致できない。適合率が1でも再現率は最大333/399、
F1は最大90.98%となる。登録と95%の基準は維持し、未達として記録する。

### 顔面境界の登録

原画が顎を「指定行以降の可視顔面の縁」と定義した場合に限り、
`registration.json` の `lines` に `"geometry-face-border/1"` を指定する。
毛束の要件は `geometry` と共通。独立した `jaw` メッシュとの併用は拒否する。

1. 原画の注釈から全8方向それぞれの開始行を確認し、`views.<方向>.jaw_start_y` に固定する。
   切り抜き前のパネル左上を0とする整数の行番号で、開始行を含む。
   `crop[1] <= jaw_start_y < crop[3]` が必要。B 正面の候補は414。
   他方向への転記や CG からの推定は行わない。投影原点と倍率は変更しない。
2. 各原画で `jaw == border(face) & (y >= jaw_start_y)` を全画素検査する。
   上下左右のいずれかが顔でない顔側の点を採る。顔と耳の境界を含み、耳の外周は含めない。
   髪や他の遮蔽物との境界も範囲内なら含む。原画の定義が異なる場合は登録を止める。
   既存の顎線の削除、原画マスクの自動生成、CGとの共通部分への限定は行わない。
3. 原画、マスク、カメラ、モデルを保ち、別ディレクトリで登録を審査し直す。
   GLB と Cycles で同じ方向の設定を使い、両登録の新しい SHA-256 をホストに固定する。
   Metal 実行ファイルを再ビルドし、両経路で全方向を新規取得、再検査する。
   旧 `geometry` と `ink` の登録に開始行を追加するだけでは移行できない。

CG 側は遮蔽処理後の可視寄与50%以上で顔を確定し、同じ規則で独立に抽出する。
Cycles CPU と `--metal-check` は全画面で抽出してから切り抜く。
GLB 直接描画は Metal で抽出し、`tools/check_face_glb.py` が可視 ID から独立に検算する。
許容半径は原画2px（検査画像で `2 * samples_per_pixel`）、部位別の合格基準は F1 95%。

#### 合成データによる再現

[テスト](../tests/test_face_jaw.py)では正面の顎線を座標で指定し、両耳に接した箱を使う。
原画相当の399点中66点が447行未満。旧方式では適合率1、再現率333/399、
F1 は 666/732（90.98%）。新方式では同じ399点で F1 100%。
倍率2.5で5サンプルの平行移動は許容し、6サンプルでは95%に届かない。

```sh
python -m pytest -q tests/test_face_jaw.py tests/test_face_replay.py -m "not blender"
# macOS、Metal、Blender、OpenEXR、Trimesh を使う実機試験
python tools/build_face_glb.py output/face-glb-jaw
RUN_BLENDER=1 ASTRALLY_FACE_GLB="$PWD/output/face-glb-jaw" python -m pytest -q tests/test_face_jaw.py
```

実機試験では全8方向の両エンジンの顎線を相互比較する。正面用の基準を側面に当てた
不一致も確認する。これは診断用で、8方向の原画に対する合格を示さない。
非公開の B では原画マスクと定義の一致、各方向の新スコア、既合格19件の維持、
左右側面の退行、顎下・うなじの形状と面の重なりを別途検査する。

### 旧版と共通の画素形式

旧版は診断値を再計算しても `diagnostic_only=true`、`provenance_verified=false`、`passed=false`。
バージョン番号の書き換えで移行できない。

- 旧版のルートは `version="astrally.face-edges/1"`、`source`、`actor`、`artwork_sha256`、`views`。
  画像・マスク・単独検査のモデルは `file` と `sha256` で固定する。パスはマニフェストからの相対パス。
  ボードでは source のハッシュを実ファイル、artwork_sha256 をロックの digest、actor を配役名と照合する。
  studio は承認原画、character-study は front.png のハッシュを照合する。
- views のキーは front、front_right、right、back_right、back、back_left、left、front_left。
  各行に `source_sha256`、ボード時の `panel_sha256`、`origin`（original / approved_design / generated_draft）、
  `reviewed`、`camera`（yaw, pitch, roll, x, y, pixels_per_mm, samples_per_pixel）と
  `capture_camera_sha256`（カメラに対する astrally.movie.project.fingerprint）を保存する。
  x, y は投影原点、角度は度、samples_per_pixel は原画1pxあたりの検査用サンプル数。
- 同一寸法の PNG 4枚を reference、capture、reference_parts、capture_parts として固定する。
  各 parts は対象画像の image_sha256 も保持する。16ビットの単チャンネルPNGに
  `astrally.production.face_edges.pack` で部位マスクを格納する。下位ビットから順に
  xl, xr, il, ir, bl, br, nose, lip, el, er, jaw, face, hair, texture, head。
  順に画面左右の目、虹彩、眉、鼻、口、左右耳、顎の線、顔、髪、髪内部線、頭部。
  jaw と texture は線、他は面マスク。画素ごとに複数部位の重なりを許す。
- 両画像で隠れた部位だけ `hidden` に部位名と理由を登録する。片側にしか存在しない場合は0点。
  辺の抽出や手動マスクの正しさ、画像の由来、承認の真正性は独立検査が必要。ハッシュは改訂の照合に使う。

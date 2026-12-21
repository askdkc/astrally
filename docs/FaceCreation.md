# 3D Face Creation Workflow

リアルな人間の顔を制作する場合は、[制作契約と独立署名](ProductionGates.md)に顔ごとの検査を加える。Blender の編集可能なモデル、Cycles の基準画像、Metal の比較画像、表情試験、実機計測を順に審査する。ここで扱うのは制作と承認の検査で、モデリングやレンダラーの生成は制作側が行う。

## 開始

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

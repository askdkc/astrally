# Blender の局所修正を検証する

[指定コミット](https://github.com/askdkc/astrally/commit/f8a6ce9fb9762b32d1a5b1254fa3e4a877b4b49b) の
[連携仕様](../../docs/ConceptualSmoothRigging.md)に合わせた独立した技術例。
`create-3d --plan` の rig_review は検査予定、`rig-motion-check` は計測を担当する。
この例で編集するのは lab.py が新規作成する診断シーンだけ。人体のファイルを入力しないこと。

## 再現

上流版 82c346fbb85dd340042d879413f193c151f1019a を連携仕様に従って別置きし、
sample_blender.py を読んでからリポジトリ直下で実行する。CLI のハッシュ検証は
measure_motion.py だけに適用される。試験時の sample_blender.py の SHA-256 は
`951242f3a2086aa56e2a9b28616bd75abcb373bd98a88e70ad1947c70b01ca69`。
新しい出力先を使う。

```sh
set -eu
SKILL="$PWD/local-engine/conceptual-smooth-rigging"
OUT="$PWD/work/rig-repair/replay"
mkdir -p "$(dirname "$OUT")"
blender -b --factory-startup --disable-autoexec --python-exit-code 1 \
  -P examples/rig_repair/lab.py -- "$OUT" "$SKILL"
for stage in before weights shape after
do
  astrally rig-motion-check "$OUT/$stage.trace.json" --skill "$SKILL" -o "$OUT/$stage.report.json"
done
python3 examples/rig_repair/verify.py "$OUT"
```

Blender 5.3.1、24 fps、1 BU = 1 m。各保存版を再読込し、同一の probes.json を上流
sample_blender.extract に渡す。フレーム 1〜5 の 33 時点、接地は半開区間
[2, 4.125) の 17 時点。tick 16 がフレーム 3。6 点は同時接地する平板の独立した頂点。
動く床は並進だけの無限平面。関節は別のヒンジ試験片。5 断面の各 8 方向の対向頂点距離を測る。
診断用の期待値は累積 8 mm、最大横ずれ 4 mm、浮き 3 mm、終点差 0 mm。
補正後は各 0 mm、断面径 80 mm を誤差 0.01 mm 未満で検査する。保護頂点は 0.001 mm 以下。
これらは人体用の一律の許容値ではない。

## 人体のコピーに適用する工程

1. 保存版・アクション・NLA・骨軸・制約・単位・評価モード・ドライバー・頂点順・依存資産を固定。
   Sheet 07 や演出指定から保護キー、意図した滑走、足のロール、接触相、許容差を記録。
   自動実行無効時にポーズが違う、共有データを分離できない、対応が不明なら編集を止める。
2. probes の入力は左右の足底パッチと支持物、荷重区間。例では登録済みの頂点グループを走査する。
   未登録なら変形骨の所属と連結成分で候補を絞り、靴底の形と前後軸で踵、母趾球、爪先を分ける。
   低い高さ・小さい相対速度・持続時間から接地候補を作り、開始と解除に別の閾値を置く。
   滑っている区間を速度だけで捨てず、指定区間を優先し、不確定な候補は保留。
   接触ごとに固有 ID と [開始, 終了) を発行し、着地時に頂点または三角形と重心座標を固定。
   途中で最下点を選び直さない。手と道具も同じ方式。支持面の原点は表面、+Z は外向き。
3. 各時刻の支持面位置 s、回転 R、変形後の点 p を使い u = Rᵀ(p−s) を m で計算。
   累積滑りは隣接 u.xy の差の長さの総和、終点差は最初と最後だけの距離。
   4 mm 往復なら 4+4=8 mm、終点差は 0。各点ごとに最大変位とピーク時刻も残す。
   u.z の正は浮き、負は平面への沈み。曲面や変形床には追従する三角形座標と実表面への
   符号付き距離、面交差検査を追加する。欠測、breaks、null、支持面変更、カットを跨いで補間しない。
4. 同じ骨運動で中立・中間・深い屈曲を比較。遮蔽、誤接続、骨中心とロール、衣装を先に切り分ける。
   上流 scan_skin.py で頂点対応・面伸び・縫い目、audit_roll.py で捻りを調べる。
   人体では骨に追従する断面の最小幅と面積を承認済みの同角度の基準と比較し、内側の折れと外側の量感、
   面反転と自己交差も確認する。試験片の対向距離は一般形状の最小幅を保証しない。
5. 原因を一つずつ変える。誤所属が確定した頂点だけでロック外の変形骨間に質量を再配分し、
   非負・総和 1・影響数・縫い目を確認。試験では 25% の誤所属を戻して隣接断面だけが回復する。
   残る中央の 50:50 線形ブレンドは曲げ角 θ で径が cos(θ/2) 倍になるため、0〜90 度に限り
   逆倍率をバインド空間の Z 成分に掛ける。中立で値 0。人体では承認形状との差を局所マスクで制限し、
   各頂点のスキニング線形部 A に対し (AᵀA+λI)⁻¹AᵀΔ を候補にする。特異点付近は保留。
   補正を相対キーに分け、局所屈曲と捻りで駆動。既存キーや Basis は上書きしない。
6. 再計測した接点から、信頼できる着地の局所 XY と必要な接触高さへの残差を求める。
   例では全点が同じ移動を要求するときだけ元の IK 目標の子に差分を打つ。最大 6 mm、
   点間の残差不一致 0.01 mm 超は停止。元のキーと膝の曲がる向きは維持し、区間外は差分ゼロ。
   回転床では R で世界に戻し、目標の親空間と BU に変換する。複数点が合わなければ平均で押し込まず、
   許可された自由度だけで接点の数値ヤコビアンを取り、残差・変更量・時間二階差を最小化。
   支点の切替、ポール、到達限界、膝反転、両脚の競合、IK/FK 境界に違反する候補は棄却。
7. 保存・再読込後に同じ probes、全頂点、反対側、隠面、衣装、全アクションを再検査。
   接触ごとの最大値・累積値・符号、step_deg、速度と加速度、保護キーの位置と姿勢を比較。
   不足や悪化があれば元版を維持。最大誤差の前後と本番・別角度の輪郭を見て Sheet 08 を等速再生し、
   技術判定、独立レビュー、監督判断を分ける。

## 出典と適用範囲

- [上流 Blender recipes の moving-contact と data extraction](https://github.com/gokayfem/conceptual-smooth-rigging/blob/82c346fbb85dd340042d879413f193c151f1019a/skills/conceptual-smooth-rigging/references/blender-tools.md)。
  接点を支持物基準で固定すると床の移動が滑りに混ざらない。
- [上流 deformation の Build and test the bind と Choose a corrective](https://github.com/gokayfem/conceptual-smooth-rigging/blob/82c346fbb85dd340042d879413f193c151f1019a/skills/conceptual-smooth-rigging/references/deformation.md)。
  ウェイトと姿勢依存の残差を分離する。
- [Blender Corrective Shape Keys の Interface](https://docs.blender.org/manual/en/3.6/addons/animation/corrective_shape_keys.html#interface)。
  ポーズに対する補正の参考。アドオンは使わず試験片の既知の変形を逆算した。

## 既存の人体リグを調べる（a038326 からの機能）

12月27日の [65f5d89](https://github.com/askdkc/astrally/commit/65f5d89043e60e227a5b2a8c0b5a0d0c28dd5023)
の lab.py は診断シーンを生成する。既存の `astrally humanoit` は GLB の検査、変換、
保存し直したシーンでの両手の変形検査を行う。手の計測で評価メッシュの複製を省いた。
[rig_repair.py](../../src/astrally/scripts/rig_repair.py) は別コマンドで呼び出す。
コピーを作る場合も元の handoff の判定や承認を引き継がない。

```sh
astrally humanoit actor.glb handoff
astrally --json rig-repair handoff/character.blend plan.json audit-r01
# 検査した同一版で apply を true にした計画を使う
astrally --json rig-repair handoff/character.blend repair.json trial-r01
```

Blender 5.3.1、1 BU = 1 m。信頼できる単独ファイルで、身体は Armature 1個、
衣装は Armature のみまたはモディファイアなし。リンクや共有メッシュ、相対参照、
頂点順が変わる構成には自己完結した作業版を用意する。シーンを編集した場合は
その版で `shasum -a 256 character.blend` を取り直す。未編集なら receipt.json の
blend_sha256 と body を使える。以下の値は書式例。頂点番号・体積・時間・上限は流用しない。

```json
{
  "sha256": "対象blendのSHA-256",
  "body": "Fitted body", "apply": false,
  "start": 1, "end": 3, "protected": [1,3],
  "max_mm": 1, "max_edge_strain": 0.05, "tolerance_mm": 0.01, "clearance_mm": 0.1,
  "contacts": [{"support":"FloorFrame","vertices":[101,102],"start":1,"end":4}],
  "joints": [{"vertices":[201,202,203,204],"cells":[[0,1,2,3]],
              "min_ratio":0.99,"reference_mm3":{"2":41000}}],
  "garments": ["Shirt"], "garment_masks": {"Shirt":[501,502]},
  "self_targets": {}
}
```

- start〜end の両端を含む範囲で（既定は整数フレーム）、現在の演技を評価。項目が空配列ならその検査は対象外。
  身体の自己交差は常に調べる。report.json の contacts と joints のキーは配列の添字。
- 接地は剛体支持面の原点を表面、+Z を外側として半開区間で登録。踵・前足部の切替は分ける。
  先頭の XY と高さゼロからのずれ、累積移動を各点で測る。意図した滑走は含めない。
  複数点の差分が一致しない場合は停止。補正は足底表面だけに効き、脚全体の IK は解かない。
- 関節は登録頂点を結ぶ正向きの重ならない四面体の合計体積。cells は vertices 内の添字。
  同角度の基準を与えた時刻だけ測る。比率が下限未満なら重心からの距離を体積比の立方根で補う。
  体積は局所指標。ケージの妥当性と境界の滑らかさは目視で確認する。
- 身体と各衣装の自己交差は頂点を共有しない三角形の BVH 交差候補。身体の補正には
  `"self_targets":{"2":[{"vertices":[301],"world_m":[[0.1,0.2,1.2]]}]}`
  のように交差面上の頂点と同じ姿勢の承認座標を指定。衣装は身体との面交差と最近傍面の
  法線方向で調べる。内側の頂点だけを外へ出し、マスク外なら停止。
  [Shrinkwrap の Options](https://docs.blender.org/manual/en/latest/modeling/modifiers/deform/shrinkwrap.html#options)
  にある最近傍面とオフセットの考え方を使う。閉じた外向きの面を前提とし、凹部・開口・裏地では
  誤判定し得る。面だけの交差や衣装同士の貫通は自動修正しない。
- 補正はスキニング後に Geometry Nodes で加算。時刻別の属性を持ち前後1サンプルで重みゼロ。
  元の骨、キー、ウェイト、Basis は書き替えない。短い区間向けでメモリは頂点数と時刻数に比例。
  再読込後に変更量、保護頂点（0.001 mm）、骨行列、面反転、辺長変化率、交差増加と各残差を検査。
  変更があり検査を通った場合だけ candidate.blend を残す。既存の交差が残ることがある。
  report.json で before/after と対象外メッシュを確認する。サンプル間、別アクション、
  外見や演技の自然さは保証しない。候補を別アクションに流用しない。

### 今回の拡張

既存の計画に以下の任意項目を追加できる。数値は書式例。保護する頂点は対象版で指定する。

```json
{
  "substeps": 4,
  "protected_vertices": {"Fitted body": [17, 19], "Shirt": [21]},
  "max_step_mm": 0.15
}
```

- 1フレームを 1、2、4、8、16 等分して評価する。start と end は整数のまま。
  protected と接触の開始・終了は測定時刻に合わせる。最終時刻を含む接触は end + 1 で閉じる。
  reference_mm3 と self_targets の時刻キーは "2"、"2.25" のように書く。
  関節の基準と自己交差の目標は指定時刻だけで使う。基準のない時刻の体積は推定しない。
- [Scene Time の Outputs](https://docs.blender.org/manual/en/3.6/modeling/geometry_nodes/input/scene/scene_time.html)
  の Frame は小数時刻を返す。各補正の重みを max(0, 1 − substeps × |時刻 − 指定時刻|) とし、
  次の測定時刻に補正を残さない。従来のキー補間とは測定点間の動きが変わる。
  時間リマップのない短い区間向け。端での影響を避けるには両端を protected に含める。
- protected_vertices への補正要求は拒否する。max_step_mm は元の演技からの変位ベクトルが
  隣接サンプル間で変わる量の上限。レポートの同名項目はその実測最大値。時刻間隔を変えたら
  上限も見直す。速度や加速度の連続性までは証明しない。
- 身体の補正案を反映した表面でも衣装を調べ、その面から外に出す。before は元の身体で測る。
  自己交差の指定頂点が再読込後に交差面に一つでも残れば棄却する。無関係な交差の減少で相殺しない。

Blender 5.3.1 の同梱 FitnessRig で下記と同じ人工条件を4分割、9時点で再計測した。
足底の累積ずれは 0.400000 → 0.000025 mm、時刻2の体積比は 0.997009 → 1.000000。
保護頂点の移動は最大 0 mm、補正量の変化は最大 0.075788 mm、辺長変化率は最大 3.09%。
既存の自己交差候補は各時刻66組のまま。眼球2メッシュは対象外。
別の閉じた人工メッシュでは時刻1.5の体積補正に伴う衣装1頂点の補正を確認。
別の面に新しい交差を生じた試験では候補を棄却した。実衣装や全身の自然な演技は未検証。

### 再現試験と測定範囲

```sh
RUN_BLENDER=1 python -m pytest -q tests/test_rig_repair.py tests/test_humanoit.py tests/test_smooth_rigging.py
blender -b --factory-startup --disable-autoexec src/astrally/master/data/gym-fitness-ladies/master.blend \
  --python-exit-code 1 -P examples/rig_repair/bench.py
```

Blender 5.3.1 で同梱 FitnessRig の作業コピーから細分割を外した10,582頂点のケージを使い、
前腕を動かす3フレームで検証。足底1点に対する床の往復と膝4点の基準体積（実測の1.003倍）は
試験用に設定した。累積ずれ 0.400000 → 0.000007 mm、体積比 0.997009 → 1.000000、
保護頂点の最大移動 0 mm、最大辺長変化率 3.09%。各時刻で身体の自己交差候補66組が前後とも残った。
別の人工試験で中央時刻の自己交差1組、衣装交差1組、内側1頂点が各0になった。
Humanoit 命名の手の試験 GLB は取込と監査用。実際の Humanoit 全身演技と実衣装は未検証。

bench.py は同じ評価済みメッシュで7回の中央値を比較する。各段階で座標、三角形、距離、
法線、最大移動を基準計算と照合。下表は7変更を累積した幾何計算の時間。
基準は比較用の逐次実装。Blender 起動、全交差探索、ファイル入出力、描画は含まない。

| 段階 | 変更 | ms |
|---|---|---:|
| 0 | 逐次比較用 | 192.795 |
| 1 | 評価データを直接参照 | 193.251 |
| 2 | 頂点座標を一括取得 | 190.981 |
| 3 | ワールド変換を一括処理 | 183.195 |
| 4 | 三角形を一括取得 | 178.553 |
| 5 | 同一時刻の身体 BVH を再利用 | 176.554 |
| 6 | 面法線の外積を一括処理 | 13.730 |
| 7 | 保護頂点の変位を一括処理 | 5.272 |

段階1では複製単体 0.00233 → 0.00017 ms、合計時間の改善は確認できなかった。
全7変更でこの比較は約36.6倍。Astrally 全体の高速化率と品質倍率は未計測。

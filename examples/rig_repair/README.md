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

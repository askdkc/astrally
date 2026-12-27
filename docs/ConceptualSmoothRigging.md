# Conceptual Smooth Rigging を使った3Dリグの検査

[上流の手順とツール](https://github.com/gokayfem/conceptual-smooth-rigging/tree/82c346fbb85dd340042d879413f193c151f1019a/skills/conceptual-smooth-rigging)
を使い、関節が細くなる原因と、支持面に対する滑りを別々に調べる。
`create-3d --plan` の `rig_review` は検査予定を示す。生成・修正や承認は行わない。

1. 原画、造形、照合と既存の承認を確認する。保存版のコピーに対象、左右、時刻、接触区間、守る形を記録する。JAPANIMATION は Sheet 07 で関節の許容範囲を決める。
2. 中立と深い屈曲で同じ部位を本番カメラと別角度から比較する。形が消える場合は遮蔽、元メッシュの誤接続、骨軸、ウェイト、補正形状、衣装との衝突を切り分ける。上流の references/deformation.md に沿って scan_skin.py で頂点対応・面の伸び・縫い目を調べ、断面の最小幅も複数方向で測る。ねじれには audit_roll.py を使う。
3. リグ承認後、Sheet 08 や動作試験で荷重の前から解放後まで検査する。上流の references/blender-tools.md を読み、コピーの実名と頂点番号で probes.json を作る。IK 目標の代わりに変形後の同じ頂点を追う。踵、母趾球、爪先、持ち替えは区間と ID を分ける。動く剛体の支持面は局所 XY、外向きを +Z とする。曲面や変形する床には別の計測が必要。
4. 最大誤差と前後のコマ、反対側、隠面、衣装、接触、手直ししていない動作を確認する。保存し直した版で全区間を再測定し、通常速度でも再生する。作画では3D投影と完成セルの接点を照合し、修正は3Dの原因箇所か原画に戻す。完成画は歪ませない。独立評価と監督承認は別に残す。

## 外部ツールの準備

上流のコードは Astrally の配布物に含めない。作業ルートの
`local-engine/conceptual-smooth-rigging` に scripts と references があればそのまま使える。
別の環境では利用条件を確認し、次のように固定版を別置きする。

```sh
git clone --filter=blob:none --no-checkout https://github.com/gokayfem/conceptual-smooth-rigging.git rig-library
git -C rig-library checkout 82c346fbb85dd340042d879413f193c151f1019a -- skills/conceptual-smooth-rigging/scripts skills/conceptual-smooth-rigging/references
SKILL="$PWD/rig-library/skills/conceptual-smooth-rigging"
```

既定の場所なら `SKILL="$PWD/local-engine/conceptual-smooth-rigging"`。
Blender の起動設定と権限を確認し、スクリプトを読んでから信頼できる作業コピーで実行する。
自動実行の無効化でドライバーの挙動が変わる場合は比較を中止する。

```sh
blender -b --factory-startup --disable-autoexec copy.blend --python-exit-code 1 -P "$SKILL/scripts/sample_blender.py" -- probes.json trace.json
astrally rig-motion-check trace.json --skill "$SKILL" -o report.json
```

既存の trace.json だけでも計測できる。CLI は固定版の measure_motion.py の SHA-256 を照合し、結果を標準出力か新規ファイルに書く。
入力は references/motion-data.md の形式で、単位は m、回転は [w,x,y,z]。最小例では接点が 2 mm 動く。

```json
{"fps":24,"supports":{"floor":{"p":[0,0,0]}},"samples":[
  {"frame":1,"contacts":{"toe":{"support":"floor","p":[0,0,0]}}},
  {"frame":2,"contacts":{"toe":{"support":"floor","p":[0.002,0,0]}}}
]}
```

累積滑り slip_m、始終点の差 net_drift_m、面からのずれ normal_abs_m、回転差 step_deg を見る。
滞空の検査には重力と質量配分に基づく重心を指定する。欠測、breaks、null は未検証として残す。
Blender のサンプル番号は start + tick / substeps で元のフレームに戻す。
計測だけでは貫通の有無や芝居の良否は判断できない。

## 局所修正の実験

[Blender の診断例](../examples/rig_repair/README.md)では、動く床と関節の試験片を新規作成し、
ウェイト、補正シェイプキー、IK 目標を順に修正する。各保存版を開き直して同じ頂点を追い、
4 mm 往復時の累積滑り 8 mm、断面径、保護領域の変位を検証する。実際の人体リグへの適用条件も同ページに記載した。

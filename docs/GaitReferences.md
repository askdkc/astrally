# 歩きと走りの参照資料

## 3Dモーションと荷重の見本

[なべ氏の第2弾](https://x.com/nabe_ai_dev_pt/status/2135025955135721672)で公開された
[gait-motion-lab の固定版](https://github.com/na-bey/gait-motion-lab/tree/ff9599b90a14a932f018c80e59bf910113df4df5)
から、平地を一定速度で直進する歩行と走行を収録した。5つの架空の体格ごとに
`_walk` と `_run` を選べる。実測値や年齢・性別ごとの標準値を示すものではない。

```sh
astrally docs japanimation --plan world-first gait walk
astrally direct gait-reference refs/walk --clip F01_walk --cycles 2
astrally direct gait-reference refs/run --clip F01_run --cycles 2
```

MCPでは `astrally_guide(name="gait")` と
`astrally_gait_reference(clip="F01_walk", out="refs/walk", cycles=2)` を使う。
保存先は新規フォルダ。1周期は左接地から次の左接地の直前までの2歩で、1〜32周期を指定できる。

| ID | 歩行の周期（コマ） | 速度（m/s） | 走行の周期（コマ） | 速度（m/s） |
| --- | ---: | ---: | ---: | ---: |
| F01 | 62 | 1.098 | 42 | 2.562 |
| P10 | 59 | 1.485 | 44 | 2.907 |
| G02 | 55 | 1.350 | 42 | 3.350 |
| P05 | 62 | 1.117 | 42 | 2.547 |
| P06 | 72 | 1.150 | 44 | 2.823 |

- `motion.bvh` は29関節、60 fps、cm単位。本人の左が+X、上が+Y、前が+Z。
  元の腰の前後動に速度×通し秒を加えた。読み込み時に前進を追加しない。
- `reference.json` は同じ時刻の詳細骨格の見本。位置はm、右が+X、前が+Y、上が+Z。
  BVH座標からは `(-x, z, y) / 100` で換算する。骨盤中心 `pelvis_m`、分節の質量から求めた
  `segment_com_m`、力学計算の `reference_com_m` を別々に追う。簡略化したBVHとは姿勢に差がある。
- 左右の `contact` は幾何学的な接地。踵、母趾球、爪先の位置は `heel_m`、`ball_m`、`toe_m`。
  膝屈曲と母趾の付け根の伸展は `knee_deg` と `mtp_deg`。推定床反力 `grf_n` はN単位で、
  前後成分は第2要素。無荷重の足の足圧中心 `cop_m` は null。接地した瞬間に荷重がゼロでもよい。

例えば F01_walk の3コマ目（0始まり、50 ms）では左足が制動し、右足は前へ押している。
両足を足すとこの違いが見えない。F01_run の同時刻では上向きの力が体重を超えても
重心はまだ下がる。これらの時刻は見本の観察点。原動画の時刻や演出を優先する。
[移植と原画の手順](JAPANIMATION-WORKFLOW.md#歩きと走りを3dで再現する)に従い、
移植先で[別の検査資料](DirectorIntentGuard.md#locomotion-acceptance)を作る。

### 同梱データの再生成

固定版のルートで `python3 -B generate.py --out ../cycles` を実行し、
`GAIT_OUTPUT=../cycles python3 -B -m unittest discover -s tests` で検査する。
Astrallyのルートで `python3 tools/japanimation/pack_gait.py /path/to/cycles /tmp/gait.json.gz`
を実行する。展開したデータのSHA-256を `src/astrally/direct/gait_reference.py` と照合する。
元のMITライセンスは同梱し、各出力先にも `gait-LICENSE` として保存する。

## ランウェイの正面映像

女性向けランウェイの実映像69例から、Kobayashi・Saito・Murahori（2024）が
5群の代表動作を**正面の2D骨格線として再構成**した。女性一般の歩き方ではなく、
衣装、靴、演技に応じて選ぶランウェイの見本である。

```sh
astrally docs gait
astrally docs gait runway-s3
astrally --json docs gait runway-s3
```

| 見本 | 使い分け |
| --- | --- |
| S1 | 脚を強く交差させる、誇張したモデルウォーク |
| S2 | S1より交差を抑えたモデルウォーク |
| S3 | 上体の横揺れが特徴。腰と腕を効かせたいときの比較元 |
| S4 | 上体の揺れを小さく抑えた歩き方 |
| S5 | 脚を強く交差させないランウェイ歩き。S1やS3の対照 |

51コマは歩行周期の0〜100%を2%刻みで表す。動画の30 fpsは補足資料の
再生用で、モデルの実際の歩数や歩幅ではない。かかとの接地を基準に同位相で
比べる。腰が支持脚側へ移るタイミング、肩と空いた腕の振り、頭の上下幅を別々に
見る。横方向の情報がないので、正面だけから奥行き、膝の伸展、足裏の接触は
確定できない。横向きの実写または3D計測と編集モデルで別検査する。
手に物を持つ場合はその腕の拘束も別に扱う。

日常歩行は[Fukuchiほかの平地の実測データ](https://pmc.ncbi.nlm.nih.gov/articles/PMC5922232/)
を別の対照にする。女性だけの平均やランウェイの代替とはしない。
日常歩行の映像・リグ、3Dモーション、衣装・髪の物理演算は、この見本に同梱していない。
本編のカメラ、スタイル、原画の意図については通常の監督レビューを省略しない。

出典：Kobayashi, Y., Saito, S. & Murahori, T. *Classification of Fashion Models’ Walking Styles
Using Publicly Available Data, Pose Detection Technology, and Multivariate Analysis*.
Sensors 2024, 24(12), 3865, doi:[10.3390/s24123865](https://doi.org/10.3390/s24123865),
補足動画 S1〜S5、[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。
収録ファイル名だけ変更した。元のファッションショー映像は同梱していない。

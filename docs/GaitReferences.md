# 歩き方の参照映像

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

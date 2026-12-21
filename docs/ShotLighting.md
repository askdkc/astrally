# カット照明：見せたいものを決めてから光を当てる
CG Creation と Japanimation で同じ照明計画・比較検査を使う。実装は照明のワット値を
自動決定しない。光源の規模・距離・レンズ・素材・単位が変われば値も変わるため、
カット内の意図、光を当てる場所、残すものを人間が比較する。

## 使い方
- [色と光の推奨品質設定](ColorQuality.md)を `astrally docs color-quality` または MCP の
  `astrally_guide`（`name="color-quality"`）で参照する。照明計画の `color_quality` は両制作工程の
  共通推奨。OKLCH 色票や表示用 PNG の確認には `astrally_color_quality` を使う。
- `astrally --json docs lighting`：14パターンを一覧（会話の寄り／二人、窓、晴天／曇天／夕景、
  実景光の夜／月夜、逆光・霧、ステージ、反射小物、斜光、髪の縁光、感情のための誇張）。
- `astrally --json docs lighting --brief BRIEF.json`：カットを設計。パターン、見せたいもの、
  承認された原画の版、理由のある光源、変更対象、保護対象、前後の光の連続性を記録。
- Japanimation では同じ入力を director brief の `lighting` に入れる。原画版を一致させると
  仕上げ担当の引き継ぎに入る。原画・コンテのGOや、人間の最終承認の代わりにはならない。
- `astrally --json docs lighting --review REVIEW.json`：同時刻の比較画像を全コマ検査。
  モデル、材質、カメラ、姿勢、露出、表示変換を固定する。光だけを変えた美術比較では、変更部位に
  意図した変化が出て、保護領域に光が漏れず、不意の明滅がないことを別々に見る。
- `astrally --json docs lighting --visibility VISIBILITY.json`：セット・衣装・レイヤーを変更した
  比較では、**色より前に対象が見えているか**を判定する。基準コマで見えていた部位と候補側の
  独立した可視マスクを比較し、隠れて消えた割合を出す。可視画素の共通部分だけでは判定しない。

`blocked`（検査NG）、`review_required`（機械検査は通過、目視待ち）を区別。
比較ツールの終了コードは 0（検査通過）、1（品質条件に未達）、2（入力・証拠不備）。
異常が1コマでもあれば、そのカットを自動で承認しない。

## 制作手順
1. **絵と芝居を先に読む。** 何を一番早く読ませるか、次に見せるもの、意図的に暗く残す箇所を
   カラースクリプトや承認済みの原画に記録。会話では視線と表情、逆光カットでは輪郭、
   小物では面の向きと反射の移動など、目的を一つ決める。
2. **光源・材質・露出を混ぜない。** まず素材を固定し、主光、補助光、環境光、反射、必要なら
   霧を一つずつ比較する。焼き込まれた影と実際の光を区別。機材やレンダーエンジンが許せば、
   Diffuse/Glossy の Direct/Indirect パスを比較する。
3. **光と影を局所で設計。** 胸元や目に不要な補助光を外してよい。必要なら受光範囲を光ごとに
   制御し、影を落とす範囲は別扱いにする。石の縁を見せるために目地全体を持ち上げない。
   反射光や合成に残る副作用は最終画で確認する。
4. **カットをつないで確認。** カメラが動く場合は、反射の変化と意図しないちらつきを区別する。
   比較候補は同じ表示変換で再生し、納品MP4もデコードし、保護部位と境界を比較する。
   4:2:0では隣接する画素で色情報を共有するため、元素材の画素一致だけで納品画像の一致を主張しない。
5. **破綻は戻す。** 例：石壁の変更で鐘の紋章が同じでも、回廊や草が隠れれば不採用。
   許可された局所的な誇張でも、意味のある部位を消すことや元の画の変形は許容しない。

## 明るくしただけの画を通さない
顔、石彫、布のひだなどで立体感が演出上必要なら、対象の中にキー側と陰側の
小領域を別々に取り、同じ露出・姿勢で各コマの輝度の中央値差を比較する。
単に明るくして両面を均す案や、光源動機と逆の面を明るくして差を逆転する案は通さない。
基準にする側・許容幅は、比較を見る前に原画と演出指示から決める。明暗を逆転させる
意図がある場合は、その演出の役割分担で新しい比較基準を作る。数値の緩和で採用しない。

`--review` の `shape_checks` は任意。例えば
`"face volumes":{"target":"face","key":"window cheek","shadow":"far cheek","minimum_gap_codes":8,"minimum_gain_codes":0}`
を指定し、各 `rows[].shape_masks` に2つの名前とL（0または255）PNG・SHAを入れる。
形状領域同士は重ねず、同じ対象の中だけに置く。候補でキー側から陰側を引いた差が
指定値を下回るか、基準版に対してその差が縮むとブロックする。8は例であり
全作品共通値ではない。形状チェックも美術承認の代わりにはならない。

## 制作エージェントから呼び出す
既存の `astrally mcp --root PROJECT` で `astrally_lighting_plan({})` を呼ぶと14パターンを
取得できる。`astrally_lighting_plan({"brief":"shots/C016/lighting.json"})` はプロジェクト内の
照明案を読み、同条件で確認すべき項目を返す。`astrally_guide({"name":"shot-lighting"})` は本書を
返す。比較画像を用いる検査は CLI の `--review` と `--visibility` を使う。

## 証拠の範囲
比較は同じ表示空間の RGB8 PNG のコード値を扱う。輝度差は画素値の代理指標で、
露出差・シーン線形の光量・測光の代替ではない。レンダー済みの画像、マスク、状態指紋は
制作側が同じ評価時刻から書き出す。比較ツールは、提出された指紋が同じことを検査するが、
シーンデータを自動監査して指紋を再計算するものではない。透明・モーションブラー・ごく細い
輪郭は、対象に応じた別パスで目視と照合する。

### 一次資料
- [Walt Disney Animation Studios: Lighting](https://www.disneyanimation.com/process/lighting/)：色の基準画から視線、ムード、カットの階調を設計。
- [Pixar: Lighting](https://sciencebehindpixar.org/pipeline/lighting) と [Story and Art](https://sciencebehindpixar.org/pipeline/story-and-art)：配色・光と影は芝居や視線の順序のために使う。
- [Disney Hyperion, §5.3](https://media.disneyanimation.com/uploads/production/publication_asset/177/asset/a.pdf#page=16)：物理的な光輸送に、対象を絞った演出用の光・影の制御を組み合わせる。
- [Disney: Show Yourself](https://media.disneyanimation.com/technology/publications/2020/siggraph_2020_showYourself.pdf)：反射と屈折が多い場面では材質と照明を共同設計。
- [Blender: Light Linking](https://docs.blender.org/manual/en/latest/render/lights/light_linking.html)、[Color Management](https://docs.blender.org/manual/en/4.5/render/color_management.html)。

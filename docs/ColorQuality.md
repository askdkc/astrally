# 色と光の推奨品質設定

[3D CG Creation](3D-CREATION-WORKFLOW.md) と [JAPANIMATION](JAPANIMATION-WORKFLOW.md)
で共通の手順を使う。最初に、暗部で読ませたい形、明部で残す色、意図してつぶす範囲を
原画と照合する。下の数値は比較例。既存の色指定、作品のルック、承認条件を維持する。

## 最初に固定するもの

1. 入力ごとに用途、色空間、αの形式を記録する。色画像は埋め込み情報と制作側の指定を照合する。
   通常の sRGB 色票と、線形 RGB で指定した反射率を区別する。
2. 作業色空間、OCIO 設定と版、露出、表示変換、Look、表示先を記録する。
   光の加算と最終の光学合成にはシーンリニアの浮動小数点 EXR を使い、1 を超える光量を保つ。
   セルの色指定や意図した撮影効果については、その処理を行う色空間も記録する。
3. 黒、暗灰、白、肌や衣装の代表色を、素材・合成・表示・納品の各段階で追う。
   同じカメラ、時刻、露出、解像度で一つの設定だけ変える。[照明比較](ShotLighting.md)では
   表示変換も固定する。表示変換を評価するときは同じ EXR から別々に出力する。

## セルと光の色を決める

部位ごとに地色を固定し、主光と周囲から返る光を観察する。影に黒、明部に白を一定比率で
混ぜる手順を避け、OKLCH の L で線と面の明度差、h で光源の色味、C で色の強さを調整する。
3D の光源色でも色票を比較し、レンダラーへは作業空間の線形 RGB と光量を分けて渡す。
OKLCH の L は放射量や反射率を表さない。

| 同じ地色からの試験 | 地色 | 一号影 | 二号影 | ハイライト |
| --- | --- | --- | --- | --- |
| 白黒の定率混色 | #E9604D | #9C4034 | #622820 | #F5B7AF |
| B　色相の移動を抑える | #E9604D | #A43442 | #691C2F | #FEB598 |
| C　暖色と寒色を対比させる | #E9604D | #A72761 | #671352 | #FCB974 |

![上段はセルの三案。下段は同一 EXR の Standard と AgX](assets/color-quality/comparison.png)

この例は各列の L を揃えて比較した。通常は B 程度から試し、夕景などの演出に合わせて
C も検討する。特定の色相や影の段数を全作品に適用しない。無彩色では h を使わず、
色域を外れたら L と h を保って C を下げた候補を表示色域内で確かめる。
元の指定値と変換後の色票を分けて残す。

- Sheet 06 に部位、色の役割、元の値と色空間、OKLCH、線幅、場面、版、適用カットを記録する。
  通常・昼・夕・夜・室内から必要な場面色を作る。前後のカットを並べて意図した転換を区別する。
- 背景のみ、人物のみ、合成後の順で影の二重掛け、瞳と髪の分離、肌、細線を確認する。
  表示用 PNG の試写と最終 EXR の工程を分け、表示済みのセルに表示変換を二重に掛けない。
- 黒ベタ、純黒の線、白い点光、暗転、中立光、乗算の白、遮蔽マットや ID の 0 と 1 は用途を守る。

[W3C の OKLCH 仕様案](https://www.w3.org/TR/css-color-4/#ok-lab)、
[Unity Toon Shader の影色](https://docs.unity3d.com/Packages/com.unity.toonshader@0.11/manual/Basic.html)、
[場面ごとの色替えの制作例](https://cgworld.jp/feature/201903-codegeass2.html)を参照。
OKLCH の併記と比較例は Astrally の提案。

## 3D の地色と反射を見直す

![黒い塗膜の入力値と赤い球の粗さを個別に変えた比較](assets/color-quality/materials.png)

- **True Black / White**　一般的な非金属で地色の広い範囲が全成分 0 または 1 なら、
  単位、実測資料、焼き込んだ影と反射を確認する。木炭 0.02、新雪 0.81 は
  [Epic の実測例](https://dev.epicgames.com/documentation/unreal-engine/physically-based-materials-in-unreal-engine)。
  無彩色での sRGB 8 bit 換算は約 39 と 232。上下限には使わない。地色が 0 でも鏡面反射は残りうる。
- **数値マップ**　法線、粗さ、高さ、金属度、マスクは Non-Color。粗さ 0.5 を sRGB として
  復号すると約 0.214 になる。[glTF](https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html)
  の金属粗さテクスチャは G が粗さ、B が金属度。[接空間法線](https://docs.blender.org/manual/en/latest/render/shader_nodes/displacement/normal_map.html)
  の UV、接線基底、Y の向きを照合する。glTF は +Y。反転は必要な変換時に一度だけ行う。
- **形状と材質**　均一な非金属の塗膜は金属度 0、露出金属は 1 から試す。混合面と境界では
  中間値もありうる。接地と[稜線の反射](https://docs.blender.org/manual/en/latest/render/shader_nodes/input/bevel.html)
  を確認し、輪郭に出る面取りは実物の加工寸法で造形する。
- **照明**　中立光で地色を確認し、左・右・背後からの再照明で継ぎ目と光沢を見る。
  [光源](https://docs.blender.org/manual/en/latest/render/lights/light_object.html)の色、寸法、距離を記録し、
  影の硬さと反射の幅を見てから粗さを調整する。直射のみと GI を比較し、暗部の形、色移り、
  接地影を確認する。[反射回数やクランプ](https://docs.blender.org/manual/en/4.5/render/cycles/render_settings/light_paths.html)
  は明るい反射まで消していないか対照を残す。
- **表示**　実写調では [AgX](https://docs.blender.org/manual/en/4.5/render/color_management.html)
  を候補に、白い物の形と高彩度の色を比較する。セルは承認色票を出力まで通して決める。

## 合成と納品

[PNG は通常ストレート](https://docs.blender.org/manual/en/4.5/editors/image/image_settings.html)、
[EXR は慣例上乗算済み](https://openexr.com/en/latest/TechnicalIntroduction.html)。
読み込み設定を確認し、明暗両背景で縁を見る。[乗算済みの合成](https://www.w3.org/TR/compositing-1/)
では前景 RGB に背景 RGB × (1−前景 α) を足す。発光パスは α が 0 でも RGB に意味がありうる。

納品の色域、伝達特性、行列、レンジ、ビット深度、色差形式を確認する。階調の段差には
最終量子化の直前に[ディザ](https://docs.blender.org/manual/en/4.5/render/output/properties/post_processing.html)
を試し、均一な塗りやマスクを保つ。[4:2:0](https://learn.microsoft.com/en-us/windows/win32/medfound/recommended-8-bit-yuv-formats-for-video-rendering)
では近接画素で色差を共有する。復号後の 1〜4 px の線、影の境界、勾配、時間方向のちらつきを
等速で確認し、最初に差が出た工程へ戻す。

## 数値を確かめる

```sh
astrally docs color-quality
astrally --json docs color-quality --swatches '#E9604D' '#A43442' '#691C2F' '#FEB598'
astrally --json docs color-quality --frame review.png
astrally --json docs color-quality --frame review.png --device metal
astrally docs japanimation --plan palette sequence-light
```

MCP は `astrally_guide` に `{"name":"color-quality"}`、数値確認は `astrally_color_quality` に
`{"swatches":["#E9604D","#A43442"],"frame":"review.png"}` を渡す。両入力は任意。
MCP の画像はプロジェクト内のリンクを介さない相対パスに限る。

- 色票は sRGB の #RRGGBB を 1〜64 個。入力順に線形 sRGB と OKLCH（L 0〜1、C、h 度）を返す。
  無彩色の h は null。別の色域の素材は元の指定を保持し、sRGB 確認用の色票を別に用意する。
- 画像は RGB8／RGBA8 の単一 PNG（最大 8,847,360 画素）。格納コードをそのまま数える。
  α > 0 を各 1 画素とし、visible、全成分 0 の true_black、全成分 255 の true_white、
  どれかが 255 の any_255 と visible に対する比率を返す。全透明なら比率は null。
  白は any_255 にも含む。合成後の見えは背景を含む画で別に調べる。
- backend は Lispect の検証付きビルドを優先し、使えない環境では NumPy を使う。
  判定は表示値の集計に限定する。HDR の情報損失、意図した黒、画の良否を自動判定せず、
  画像や既存設定の書き換えも行わない。

### 同梱画像での再現

チェックアウトのルートで次を実行する。Blender 5.3.1 の Cycles で保存した同じ EXR を、
露出 0 EV、追加 Look なしで sRGB 表示に変換した。左上の白い球と赤い球の発色を見比べる。

```sh
astrally --json docs color-quality --frame docs/assets/color-quality/standard.png
astrally --json docs color-quality --frame docs/assets/color-quality/ref.png
```

| 960 × 640 | 純黒 | 純白 | どれかが 255 |
| --- | ---: | ---: | ---: |
| [Standard](assets/color-quality/standard.png) | 0 | 11,374 | 48,613 |
| [AgX](assets/color-quality/ref.png) | 11 | 0 | 291 |

この例では AgX の白い球で明部の濃淡が残る一方、純黒は 11 画素増える。
作品の指定色と、明暗のどちらに形を残すかを見て選ぶ。

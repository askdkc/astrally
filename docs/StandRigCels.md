# StandRigのPSD原画を編集可能なセルへ

[StandRigのPSD入力仕様](https://github.com/sayaka-aiart/StandRig/blob/159639bb3e1584e3bcf1d26c1c9792ee52514d46/docs/PSD.md)
と [bundle定義](https://github.com/sayaka-aiart/StandRig/blob/159639bb3e1584e3bcf1d26c1c9792ee52514d46/packages/core/src/bundle.ts)
を基準とする。StandRigは原画のレイヤー整理とプレビューに使い、ランタイムもMCPもAstrallyへ組み込まない。
PSD自体と、動くと見える裏側を含めて描いた原画を別に保管する。

1. PSDを読み込み、未編集の状態で画像込み `.srig` を書き出す。分割すべき例は両目・別表情、口形、前髪・横髪、耳飾り、袖、手と持ち物。非表示の差し替え絵も別レイヤーにする。
2. 原画ごとのIDで1始まりの露出表を作る。表示切替と整数画素のXY移動を指定する。支点を明記した部品では面内回転も使える。移動量は初期位置からのオフセット、記載しない値はそのまま保持される。
3. 保存された `.blend` を開いて原画の前後、輪郭、隙間とカットの全コマを確認し、[既存の検査付き仕上げ](JAPANIMATION-WORKFLOW.md#作画セルの強制検査原画を歪ませない)に渡す。

```json
{"fps":"24","frames":24,"cues":[
  {"frame":8,"part":"eye-open","visible":false},
  {"frame":8,"part":"eye-closed","visible":true},
  {"frame":10,"part":"eye-open","visible":true},
  {"frame":10,"part":"eye-closed","visible":false},
  {"frame":12,"part":"earring","dx":1,"dy":0}
]}
```

```sh
astrally finish standrig artwork.srig cut-01.blend --exposures cut-01.json
```

頭の向きや口形は描き分け、皮膚や髪の1枚絵を伸ばして代用しない。グループ階層の描画順、
初期座標、非表示、PNG原画を保持し、入力と露出表のハッシュを保存する。
メッシュ、変形、マスク、クリッピング、非標準の描画モード、レイヤー不透明度、色を変える効果、
読み込み警告は黙って捨てずに拒否する（「非表示レイヤー」通知を除く）。
必要な効果は元PSDのコピーで、その部位だけに焼き込み、元の見た目と比較してから書き出す。
入力の絵が事前に歪んでいないことや、切断線の見えない完成品質は、この変換だけでは証明しない。

### 同じ部位の描き分けは同時に露出させない

露出表のトップレベルに `"exclusive":{"blink":["eye-open","eye-closed"]}` を追加できる。
各バンクは全期間を通してちょうど1枚だけ表示。閉じ目が1コマ抜ける、口形が二重になる、
存在しないレイヤーを登録するなどはBlenderの起動前に拒否する。
目・母音と無音口・視線違いを別バンクに置く。髪、イヤリング、涙など独立して重なる要素は
別セルとし、同時に出てよい場合は同じバンクに入れない。

### 演出の指定語と実装を分ける

[おじぎねこの64パターン](https://x.com/ojigineko_tips/status/2132974054281986101)は、
4本の映像で演技の指定語を並べた見本。プロンプトの具体化に使い、
MuseやStandRigが内部でどう計算しているかの証拠とはしない。

| 参照番号 | Astrallyで採る方法 | 見る項目 |
| --- | --- | --- |
| 1–2、10–12、16 | 前後の原画を描き分け、隠れていた部分を描き足す。マスクや色効果は適用済みの部品セルを用意し、未対応のPSD効果を捨てない。 | 頭と首、袖と手、目と前髪の隙間・前後関係。 |
| 3–8、17–20、50–52、57 | 格子ワープや四隅補間で向きを作らない。横向き・俯仰・お辞儀は描き分けまたは本物の3D。面内の首傾げは剛体回転として別に設計。 | カメラと同位相で鼻、顎、首、肩のつながり。 |
| 13–15、21–44 | 目・眉・口は各部を別トラックにする。閉じ口、5母音、無音、顔の感情と視線を別管理。涙や記号は重ねる。 | 台詞の発音に合わせる。無音で口をばたつかせない。片目のウインクと視線を混同しない。 |
| 9、45–49、58–60 | 流れを先に決め、頭→髪の根元→毛先、耳→金具の順で反応時刻を分ける。屈曲は描き分けまたは3D。根元ごと横滑りさせない。 | 前髪が目を隠すタイミング、もみあげの根元、髪と耳飾りの衝突、裾の遅れ。 |
| 53–56、61–64 | 手を振る、歩く、跳ぶ、踊る場面は支持点と動作を先に指定。歌、寝起き、笑いなどは、先行動作・強調する絵・静まる動作を設計してからセルを選ぶ。 | 手指と小物の接触、足の接地、音声とつながる瞬間、原画から顔が変わらないこと。 |

これは制作の振り分け表であり、表にある動きを自動生成する機能の一覧ではない。

### 輪郭が荒いときは原画の解像度を先に確認する

撮影の解像度だけを引き上げても、入力PNGに焼き付いた階段状の輪郭は戻らない。
編集可能な線画があれば細い線やまつ毛・髪先を上の解像度で描き出し、その原画で新しいPSD
（同じ縦横比、画素単位の位置と露出オフセットも同じ倍率）を作る。最終映像への縮小は
合成済み画面に対して行い、部品を個別に引き伸ばさない。
試作では、同じ48コマの輪郭を4倍の原画から計算した比較基準に合わせると、顔周辺の
平均絶対差は標準解像度3.87、撮影だけ2倍3.75、原画を2倍で描き出した版1.33。
この数値は単一試作・8ビットRGBの画素差であり、他の絵柄の品質保証ではない。
静止・切り替えのタイミングは3版とも27／20区間で一致した。

### Anchored planar accessories

Optional `"pivots": {"pendant-id": [8, 1]}` puts an origin at integer
coordinates in the cropped paint (x right, y down; edges inclusive). A cue
`{"frame": 14, "part": "pendant-id", "rotation_deg": 12}` rotates rigidly
clockwise in the camera plane, held until the next angle cue. Keep the earlobe
hook in its own cel and only rotate the dangling part. Synchronize hook and
pendant translation with the head; rotation does not imply transforms inherit
from a PSD group. Unanchored angles, invalid numbers and unknown operations
are rejected. A side view that reveals new surfaces needs a distinct drawing
or a 3D asset, not this hinge. Preview ears with the front hair occluder moving:
check contact throughout, blink timing, and fine-edge stepping at final size.

For thin rotating details, compare 1× with a native 2× full-stage render
resolved in linear light. Keep the same authored exposure and camera. Use
a 4× same-source render as a convergence reference, not as proof of intent
or drawing quality. Examine ear/eyes together, and avoid retiming or
interpolating cels to hide spatial aliasing. Native source jaggies that persist
even at 4× must be re-rasterized from paint or redrawn; changing the renderer
cannot recover missing source information. This check was prototyped on opaque
stage output; independently test transparent edge compositing before shipping
a generic resolve option.

For transparent handoff, average **linear RGB premultiplied by alpha**, average
alpha separately, then unpremultiply only where the average alpha is nonzero.
Set zero-coverage RGB to zero. Never average straight RGB through transparent
pixels. Compare both orders on light and dark plates:
1. composite the native higher-resolution frame first, then area-resolve;
2. resolve the transparent cel stage first, then composite it.
They should agree within 8-bit quantization for constant-color plates. Include
a moving thin edge that really crosses transparent space: a full staging
render can be transparent at its outer silhouette but still fail to challenge
the filter if the accessory crosses only opaque hair. This is a reference
test recipe, not a generic delivery CLI flag.

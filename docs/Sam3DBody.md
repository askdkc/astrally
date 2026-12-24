# SAM 3D Body を使った単画像の人体推定

中央に全身が写る1人を対象に、[Meta の公式実装](https://github.com/facebookresearch/sam-3d-body/tree/b5c765a0d89d789985e186d396315e7590887b94)
の body デコーダーで人体を推定する実験用 CLI。手の再推定、人物検出、衣服・髪・靴の造形、着色、リグ化は含まない。
全画面を1人分の入力として扱うため、無人の画像でも人体を出力し得る。制作ボードの審査と検収は別に行う。

## 初回の準備

公式チェックポイントの入手には [DINOv3 版](https://huggingface.co/facebook/sam-3d-body-dinov3)
または [ViT-H 版](https://huggingface.co/facebook/sam-3d-body-vith) のアクセス承認と
Hugging Face の認証が必要。[公式手順](https://github.com/facebookresearch/sam-3d-body/blob/main/INSTALL.md)
と [SAM License](https://github.com/facebookresearch/sam-3d-body/blob/main/LICENSE) を確認する。
Astrally は外部コード・学習済み重みを同梱しない。信頼済みのローカル仮想環境だけを指定する。

Astrally 側は `pip install -e '.[sam3d]'` と [Humanoit 事前検査の環境](FaceAvatar.md#required-order)
を使う。ASTRALLY_HUMANOIT_HOME を固定版のディレクトリに設定する。
モデルの保存先を `MODEL_ROOT` に指定する。外付けドライブならマウントを確認してから
ディレクトリを作る。推論用の Python は Astrally から分離する。

```sh
home="${MODEL_ROOT:?Set MODEL_ROOT to your model directory}/sam-3d-body"
git clone https://github.com/facebookresearch/sam-3d-body.git "$home"
git -C "$home" checkout --detach b5c765a0d89d789985e186d396315e7590887b94
uv venv --python 3.12 "$home/.venv"
uv pip install --python "$home/.venv/bin/python" torch==2.8.0 torchvision==0.23.0 \
  'numpy<2.3' pytorch-lightning==2.5.6 timm==1.0.32 roma einops yacs omegaconf \
  opencv-python-headless braceexpand termcolor
```

ViT-H の場合は次を使う。

```sh
weights="$MODEL_ROOT/sam-3d-body-vith"
hf download facebook/sam-3d-body-vith --revision f7f4ba4f67739e297f291639afb7c59041745367 --local-dir "$weights"
```

DINOv3 の場合はバックボーンのコードも固定する。推論時は PyTorch Hub をローカルで使う。

```sh
weights="$MODEL_ROOT/sam-3d-body-dinov3"
git clone https://github.com/facebookresearch/dinov3.git "$home/dinov3"
git -C "$home/dinov3" checkout --detach 6876159a11b4df116f30f667f8c9888617df0751
hf download facebook/sam-3d-body-dinov3 --revision 11aaa346c7204874a1cbafe3d39a979080b2c55a --local-dir "$weights"
```

## 1枚を評価する

```sh
astrally --json sam-3d-body image.png --home "$home" --weights "$weights" \
  --device cpu --profile female-bob --mask mask.png --landmarks points.json -o output/study-01
```

- 出力先は新規ディレクトリ。MCP 接続、資産照合、Humanoit、Lispect の検査を実行する。
  profile は事前検査用。推定に別人の顔や髪を混ぜない。
- 公式の model.ckpt、assets/mhr_model.pt と model_config.yaml の組み合わせを検証する。
  上流の Python コードは検証した一時コピーで実行する。CPU ではバッチとカメラ光線の CUDA 固定を外し、
  FP32 と通常の attention を使う。CUDA は明示指定。MPS、Metal は未対応。
- 入力は画像の保存画素の向きで揃える。透明部分は白に合成する。採点画像と座標は推論に渡さない。
  どちらも省略できる。mask.png は入力と同寸の白前景・黒背景。輝度128以上を前景とする。
- points.json は被写体本人から見た left と right のそれぞれに shoulder、elbow、wrist、
  hip、knee、ankle の全12点を持つオブジェクト。キーは `left-shoulder` など、
  値は左上原点の `[x, y]` ピクセル座標。評価にはマスクも必要。

## 出力の読み方

- body.glb は静止メッシュ。単位は m、Y 上向き。prediction.npz に元のカメラ座標系の頂点、
  面、関節、カメラ移動量、焦点距離、MHR パラメーターを保存する。preflight.json は事前検査記録。
- GLB を再読込し、頂点と面を照合してから描画する。GLB 座標の Y と Z を反転して
  translation_xyz を加え、正の Z で XY を割り focal_px を掛けて principal_px を加える。
  正解への位置合わせは行わない。clay.png は単色の形状確認、projection.png は投影マスク。
- report.json の IoU は描画範囲内の共通前景面積を和集合面積で割った値。
  difference.png は濃紺が一致、橙が原画のみ、水色が推定のみ。
  髪や衣服込みのマスクでは、それらと人体の差も含む。
- joints.png は橙が手動の点、水色が推定点。mean_joint_error_px は12点の画像平面上の
  ユークリッド距離の平均。pck_05 は誤差が前景全高の5%以内に入る点の割合。
  いずれも奥行きや推定した顔の同一性は測れない。seconds はモデル読み込み後の1回の推定時間。
  load_seconds はモデルと推定器の初期化時間。peak_rss_bytes は読み込みから推定終了までの
  推論プロセスの最大常駐メモリで、GPU 専用メモリや親プロセスの使用量は含めない。
  個別の実測を比較し、衣装や画角をまたぐ平均で不一致を隠さない。

## 2枚からの姿勢補正

同じ人の同じ直立を描いた正面と斜めを、それぞれ ViT-H で推定してから実行する。
別人の組み合わせ、屈んだ姿勢、歩行中、足が交差する画像は対象外。2枚の人物と演技の一致は人が確認する。

```sh
astrally --json posture-fix study/front study/oblique \
  --front-art art/front.png --oblique-art art/oblique.png \
  --home "$home" --weights "$weights" --profile female-bob \
  --textured study/front/anime.glb -o study/upright-01
```

任意の `--textured` には元の正面と三角形の位置と順序が一致する UV 付き GLB を指定する。
UV 継ぎ目を含めて面の頂点を対応付け、出力の座標、UV、画像を再読込して検査する。

1. 各画像と推定結果をハッシュで照合する。[MHR](https://github.com/facebookresearch/MHR#model-parameters)
   で正面の推定頂点を再現できなければ停止する。推定方位は正面が ±15° 以内、2枚の差が15〜70°。
2. 体の左右軸を揃え、頭と脚の奥行きは正面3、斜め7、足幅は正面3、斜め1の重みで目標値を作る。
   奥行きは2枚から一意に決まらないため、自然な直立を仮定する。体型・骨の尺度を保持し、
   体幹、首、頭、脚、足首の回転を減衰付き最小二乗法で解く。MHR の姿勢依存の補正も使う。
3. pose.npz に補正後のパラメーターと形状、report.json に原画識別子・角度の変化量・接地検査を残す。
   数値は推定モデル上の値。補正前後を同じカメラで正面と斜めに再投影し、見え方の悪化も記録する。
   投影の一致度、左右側面での姿勢、足裏の高さは別々に評価する。

## 静止キャラクターの制作と検査

```sh
astrally character-study build study/upright-01 \
  --front-art art/front.png --oblique-art art/oblique.png \
  --maker maker-id --style teal-bob -o study/look-01
astrally character-study check study/look-01
astrally character-study check study/look-01 --review study/look-01/review.json
```

Blender 5.3、MCP、Humanoit、Lispect、Trimesh と CPU の mesh_scan を使う。
実装は `src/astrally/body/studio`。手作業で設計した2案、流し前髪と競技服の teal-bob、
巻き髪とジャケットの orange-curls を使う。未知の外観を自動で作る機能は含まない。
別の人物では顔の断面と瞼、髪の分け目と毛束、衣服の構成を原画から設計し直す。

- 直立試作では耳の前方差0〜4 cm、肩と股の前後差2.5 cm以内、膝が前へ2〜7°屈曲、
  両足の踵と前足部の高さの開き2 mm以内を検査する。人体一般の基準には使わない。
- look.blend を開き直し、look.glb を出力する。同一 GLB から頭部8方向、全身8方向、
  単色頭部4方向を別々に撮る。000 が正面、090 と270 が横、180 が背面。
  check はファイルと画素を照合し、再レンダーで保存画像を検証する。後方へ目の部品が
  はみ出す場合や、髪・瞳・靴などの必須部品が欠ける場合は停止する。
- 作成者と別の担当者が review-template.json の複製に reviewer、部位別の angles、
  observation、status（pass または unresolved 等）を記録する。顔、目、髪、首、膝、足、
  服、手の全方向の所見が揃わない場合や退行がある場合、check は終了コード2。
  担当者名は申告制で身元を証明しない。build の成功は試作の生成だけを示す。
- 合格時も director_approval は pending。運動時の接触、布や髪の物理、制作ボード、
  署名付き監督工程は既存の[制作フロー](ProductionGates.md)を適用する。

### 顔の断面とテクスチャ

開始時に[短縮手順](Anime3DShortcuts.md)を確認する。新しい build の出力にも同じガイドを保存する。
`--head-profile rounded`（既定）はA・B共通の頭部と目の断面を使い、ハイライトと瞼は別の部品にする。
顔の陰影には楕円体から求めた編集用法線を使う。旧版と同じ造形での比較には `--head-profile athletic` を使う。

`--texture` を付けると、前身頃や袖のしわを正面原画から採取し、髪の根元から毛先の流れ、
顔の色、虹彩、縫い目や靴の模様を加える。原画座標はA・Bの627×1254の構図専用。
背中などの見えない部分は推定で補い、一部の細い部品は単色で残す。
同じ姿勢と形状でオプションを外した版を別の出力先に作れば、質感だけを比較できる。
検査では外部PNGのハッシュ、GLBの色画像との画素一致、UVの範囲、再描画の一致を確認する。
静止画のテクスチャには原画の陰影が一部残る。動作や照明を変えた場合の品質は別に評価する。

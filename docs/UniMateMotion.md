# UniMate で承認済みの骨格に動作案を付ける

[UniMate](https://github.com/Friedrich-M/UniMate/tree/b78c7807df7cf4231d4e67f8d0ece29c5e11025b)
は、人物、四足動物、翼、多関節の機械などの骨格に、短い指示から動きを生成する。
原画、モデル、原画への適合、リグの承認を済ませ、カットの演出と固定する接点を記録してから使う。
Blender の正本には操作骨、制約、ウェイト、既存アクションを残す。

**利用条件を先に確認する。** [コード](https://github.com/Friedrich-M/UniMate/blob/main/LICENSE)は MIT、
[公開重み](https://huggingface.co/Linzhan/UniMate)は CC BY-NC 4.0。商用案件では商用利用の許諾がある
重みと素材を使うか、Blender で動きを作る。入力モデル、学習データ、元クリップの条件と帰属表示も個別に確認する。

## 部品表と実行環境

[部品表](3D-CREATION-WORKFLOW.md)で動きを担当する `rig` または `character` に指定する。
顔の台詞や髪・衣装の二次動作は別に管理する。

```json
{
  "version": "astrally.creation/1",
  "master": "robot.blend",
  "parts": {
    "body": {"kind": "rig", "objects": ["RobotRig"], "performance": "unimate"}
  }
}
```

`astrally --json create-3d parts.json --plan` は手順を表示する。組み立て時も自動生成や外部送信は行わない。
CLI は `astrally docs prompts unimate`、MCP は `astrally_plan` の ID と `astrally_guide` の name に
`unimate` を指定すると読める。

[上流の環境](https://github.com/Friedrich-M/UniMate/blob/main/requirements.txt)は Python 3.10、
CUDA 12.4 と bpy を前提にしている。Astrally とは環境を分ける。Mac の Metal で推論できるとは想定しない。
コードのコミット、許諾済みの重み、設定、正規化統計、書き出したリグのハッシュを保管する。
以下は UniMate のルートから実行する。モデル一式を `outputs/approved` に用意し、
`astrally` は Astrally 側の実行ファイルを使う。自分のリグだけを渡す場合、UniML3D 全体の取得は不要。

## 1. リグを書き出し、左右と前方を確認する

正本のコピーから、スキン付きメッシュと単一のアーマチュアを GLB、glTF または FBX に書き出す。
例では `robot.glb` を使う。[前処理](https://github.com/Friedrich-M/UniMate/blob/main/data_process/rig_preprocess/README.md)
はローカルの規則でラベルを付け、確認のために一度止める。外部の言語モデルには送らない。

```sh
exp=outputs/approved
rig=outputs/rig/robot-01
python -m data_process.rig_preprocess run --input robot.glb --output_dir "$rig" \
  --annotate rule --review
```

`REVIEW.md` と `annotation_preview.png` を見て、`annotation.json` の関節ラベル、左右の組、
頭尾を使う場合の体軸を照合する。元の骨名は保つ。確認済みのファイルを明示して続ける。

```sh
python -m data_process.rig_preprocess run --input robot.glb --output_dir "$rig" \
  --annotation "$rig/annotation.json" --exp_dir "$exp" --save_clips
```

`summary.json` の `model_joint_limit.fits`、除外された骨、失われた平行移動と警告を読む。
`preview.png` で接地、正面（+Z）、関節の向きを確認し、`cond.npy` と `robot.glb` がそろった版を保管する。
骨数が超過したら書き出し用のコピーだけを簡略化し、元のリグへの対応表を作り直す。

## 2. 一つの動作を試す

一つのリグにつき新しい出力先を使う。同じ場所への再実行は既存のサンプルに追記される。
短い英文で動作を一つ指定し、同じ条件で複数案を比べる。

```sh
take=outputs/samples/robot-01
python -m unimate.inference.sample --exp_dir "$exp" --asset "$rig" \
  --prompt "An object takes two steps and stops." --seed 17 \
  --num_repetitions 3 --cfg_scale 3 --output_dir "$take"
```

[条件付きの生成](https://github.com/Friedrich-M/UniMate#-applications)では次のうち一つを選び、
`--cfg_scale` を 1 より大きくする。元の時間窓と制約ファイルを保存する。

| 目的 | 指定と照合 |
| --- | --- |
| 原ポーズ間の補間 | `--inbetween --keep_frames 0,-1`。末尾は生成窓の最終コマ。元クリップが短い場合は先頭から時刻を照合する |
| 一部の関節を固定して編集 | `--motion_edit --keep_joints Neck,Head`。実際の骨名に合わせ、親の動きも含めて固定部位を確認する |
| 連続動作の延長 | `--motion_expand --expand_overlap 10`。一つの `--prompt` に複数の文を別引数で渡し、継ぎ目の速度と接地を見る |

補間と編集では `--prompt` を `--test_cases_json cases.json --gt_start_frame 0` に置き換え、
`--asset "$rig"` を残す。例は `{"robot-CLIP_ID":"An object turns left."}`。
`CLIP_ID` は `--save_clips` で保存した実在のクリップに合わせる。
検査時の `take` は各モードの `inbetween/`、`motion_edit/`、`motion_expand/` まで含める。

## 3. 照合してから Blender に戻す

```sh
astrally --json unimate-check "$take" "$rig/robot.glb"
```

単一リグの `unimate-samples/1` について、`manifest.json` と正規化済み GLB の骨順・基準姿勢の識別子、
台帳にある各 `motions/*.npy` のコマ数・関節数・有限値を確認する。生成分と元クリップを
区別し、ハッシュを記録する。検査は `cond.npy` や重みを読み込まず、
姿勢を再計算しない。結果を保存し、同じ版の信頼できる入力で上流の照合と書き出しを行う。

同梱例の `unitree_go2.glb` など、`canonical_frame_digest` がない旧版は骨順しか確認できない。
`canonical_cond_digest` は別の値なので代用できない。元のリグから手順 1 に戻り、新規の出力先で再生成する。

```sh
bash scripts/run_animate_motion.sh "$take"
```

`animated/` の GLB または FBX を別シーンで確認する。必要なら選んだ GLB を
`astrally model candidate.glb -o review-01.blend` で新規ファイルに移す。単位、軸、レスト姿勢、
FPS と開始時刻を合わせ、動作を正本のコピーの別アクションに移す。正規化時の縮尺とルート移動を二重に適用しない。

保存版を開き直し、同じカメラと時刻で元の動作と比較する。逆走や左右の取り違えはラベルと前方から直す。
足滑りはスケール、時刻、ルート、IK の順に切り分ける。全区間で固定ポーズ、接地、持ち物、関節の潰れ、
衣装の貫通を確認し、[歩行の検査](DirectorIntentGuard.md)、該当する原動画照合と独立審査に戻す。
`visual_review: pending` のまま本番に採用しない。

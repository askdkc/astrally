# LiteCaで動画と静止画を試作する

Astrallyのチェックアウトから実行する。生成はローカルで完結し、重みは自動取得しない。
まず `status` でデバイスと不足ファイルを確認する。対象モデルの `missing_weights` が
空のときは、次の短いテストで読み込みから復号まで確かめる。ファイルの存在だけでは
重みの正しさ、メモリに収まるかどうか、デバイスとの互換性は判定できない。

```sh
.venv/bin/astrally --json liteca status
.venv/bin/astrally --json liteca generate --model wan --device mps \
  --prompt "Close-up of raindrops falling on a dark green pond. Crisp circular ripples spread across the water, soft reflections of trees, fixed camera, natural light." \
  --negative-prompt "oversaturated colors, overexposure, neon, synthetic, abstract graphics, painting, blurry details, still frame, static, text, watermarks, low quality, jpeg artifacts, deformed, messy composition" \
  --width 640 --height 384 --frames 17 --steps 30 --seed 123 -o previews/rain-01.mp4
```

同じ条件に `--no-cache` を加え、別の出力名で通常推論と比較できる。各生成は独立し、
既存のファイルは上書きしない。PNGは再検査し、無音のH.264 MP4は全フレームを復号して
寸法・枚数・fpsを確認する。結果は試作用。生成後に構図、細部、時間方向の変化を目視する。
WanとQwen-Imageでは `--negative-prompt` で避けたい表現を指定できる。
上の雨の例を320×192に縮めると、通常推論とLiteCaの両方で水面が蛍光色に崩れた。
速度を優先する試験でも、解像度を保ってフレーム数を抑えると比較しやすい。

| モデル指定とディレクトリ名 | 対象 | 既定の出力 |
| --- | --- | --- |
| `wan` | Wan 2.1 T2V 1.3B | 832×480、81枚、16 fps |
| `hunyuan_video` | HunyuanVideo 1.0 T2V | 640×480、65枚、24 fps |
| `minimax_h3` | MiniMax-H3 Modular Diffusers、テキスト入力、映像のみ復号 | 672×384、124枚、24 fps |
| `flux` | FLUX.1-dev | 1024×1024 PNG |
| `qwen_image` | Qwen-Image-2512 | 1024×1024 PNG |

各モデルの利用条件を確認し、信頼できるローカルのDiffusers形式の重みを使用する。
MiniMax-H3には `modular_model_index.json`、ほかのモデルには `model_index.json` が必要。
WanとHunyuanVideoの枚数は4の倍数に1を加えた値。MiniMax-H3は17の倍数に5を加えた値で
5〜15秒の範囲。縦横はMiniMax-H3で32の倍数、ほかは16の倍数。バッチは1。

## MiniMax H3 の事前検査

ショットを JSON で渡すと、Lispect が推論前に入力の矛盾を判定し、
症状ごとに確認箇所を返す。Apple silicon では事前に証明済みの同梱 Lispect を使用する。
非分割 AVC の動画参照も同梱実装で寸法と平均 fps を読める。モデルの重みは検査時に読み込まない。
[Galuoro の制作ガイド](https://github.com/Galuoro/AI-Filmmaking-Notes/blob/main/MiniMax-H3-Filmmaking-Guide.md)
の経験則をもとにしている。同じ作品や機材でも効果はショットと条件によって変わる。

```json
{
  "version": "astrally.h3-shot/1",
  "backend": "liteca",
  "seed": 123,
  "prompt": "A small bird on a shaded riverbank. Fixed camera.",
  "motion": [
    {"subject": "The bird", "mode": "still", "action": "facing the river"}
  ]
}
```

```sh
astrally --json liteca preflight shot.json > shot.preflight.json
astrally --json liteca generate --model minimax_h3 --shot shot.json -o previews/shot-01.mp4
astrally --json liteca preflight retry.json --baseline shot.preflight.json
```

`generate --shot` は推論の直前にも検査し、レシピのシードと組み立てたプロンプトを使う。
複数ショットは `{"shots":[...]}` でまとめて検査できる。1回の Lispect 起動で判定し、
同じローカル参照の読み取りとハッシュ計算を再利用する。CLI の終了コードは
準備済みが 0、検査で停止が 1、入力・ツールのエラーが 2。

- `motion` では `still`、`rigid`、`direction`、`arrival`、`action` を指定できる。
  `direction` は `heading` と `pace` を要求し、`destination` は `arrival` で指定する。
  全員が静止する指定では、分類済みの `motion_negatives` を外す。
  自由記述の `prompt` や `negative_prompt` は制作者が確認する。複数の被写体が
  異なる動きをする場合は、それぞれの状態を文章に残して共通の禁止語を確認する。
- `backend: "comfyui"` では `references` を実際の接続順で登録する。各項目に
  レシピを基準とする `path` と `role` を置く。役割は `first-frame`、`face`、
  `costume`、`environment`、`prop`、`last-frame`、`motion`。
  顔・衣装・動作には対象を識別する `subject` を入れる。固定が必要な特徴は
  `features` に記す。レポートは画像と動画に別々の1始まりの番号を割り当てる。
  実際のノードの順序とラベル構文は ComfyUI 側で合わせる。
- 各参照は端と隠れやすい箇所まで目視し、確認したファイルの SHA-256 を
  `reviewed_sha256` に記録する。意図しない物が写っていれば `contaminated: true`。
  未確認、ハッシュの不一致、混入の報告は停止になる。レポートで対象ファイルを確認し、
  元画像のコピーを修正してから確認し直す。
- `--baseline` は準備済みの単一ショットのレポートと比較する。プロンプト、
  ハッシュ付き参照、生成設定のうち複数を変えた試行は停止する。
  `runtime-anomaly` で再起動を試す場合は、同じ入力を使う。ComfyUI のモデル、
  グラフの版、LoRA、実行設定は `settings` に記録して比較対象に加えられる。
- 動作参照で `limited_vram: true` を指定すると、高さ480以下・最大8 fpsの試験案が出る。
  指や接点、厳密な時刻を評価するショットは `critical_motion: true` で元の動作参照を使う。
  次のコマンドでプロキシを書き出し、復号して表示アスペクト比と尺を確認する。動作の要所が
  残っているかは元映像と並べて確認する。

```sh
astrally --json liteca motion-proxy references/motion.mp4 -o references/motion-proxy.mp4
```

`observations` に既知の症状を入れると、該当する確認手順だけが返る。

| 症状 | 指定値 |
| --- | --- |
| 顔・衣装の変化、鏡像化 | `identity-drift`, `mirrored-detail` |
| 時間内の動作が多すぎる、急加速、複数動作の一部が失敗 | `temporal-overload`, `unexpected-speed`, `simultaneous-dynamics` |
| 背景の改変、不要な物、過去の指示が残る | `background-redesign`, `unexpected-object`, `stale-prompt` |
| 光が逆、形や位置が不安定、経路や水の向きを誤る | `wrong-light`, `unstable-visual-fact`, `conflicting-scene-cues` |
| カメラが指示から外れる、垂直ショットで上下が反転 | `camera-drift`, `vertical-framing` |
| 人物が浮いて見える、遠景の小物が拡大する | `artificial-character`, `tiny-subject` |
| 複雑な身ぶりを再現できない、モデル切り替え後に異常 | `subtle-motion`, `runtime-anomaly` |

`audio_only: true` は外部の映像・音声生成に向けて、音が出る動作を順に
演出し、映像を消して音だけを試聴する手順を返す。LiteCa の H3 ワーカーは
テキストから無音の映像を復号する。参照入力、音声抽出向けの生成、外部の設定は
ComfyUI で行う。レポートの `ready` は入力の準備状態を表し、出来映えは生成後に確認する。

Apple silicon 上で、参照ファイルなしの1,024ショットを個別に検査すると112.58秒、
一括検査では0.110秒（5回の中央値）だった。全ショットのレポートが一致した。
計測範囲は JSON の読み込みから Lispect の判定結果の組み立てまで。

## キャッシュと計測

[公式LiteCa](https://github.com/samynhn/LiteCa/tree/b123ec141e023b89f1a28c8f408c64fd35113e9e)
のモデル別プリセットでTaylor予測と実行時補正を使う。既定は50ステップ、シード123。
`--rank 0` は残差のみを保持し、1〜3ではその数の集約特徴量を追加する。
キャッシュ利用時は初期の通常計算を超えるステップ数を指定する。
WanとMiniMax-H3は9以上、HunyuanVideoとQwenは6以上、FLUXは4以上が必要。

- `full_steps` と `skipped_steps` は通常計算と予測で進めたステップ数。キャッシュ有効時は
  スケジューラの更新を数え、省略が一度も起きなければエラーにする。
- `peak_feature_bytes` は全分岐の履歴に保持した残差と集約特徴量の合計バイト数の最大値。
  モデル本体、一時領域、ゲート表、アロケータの予約領域は含まない。
- `load_seconds` はモデルの読み込みとデバイスへの転送にかかった秒数。
  `inference_seconds` にはテキスト処理、サンプリング、画素への復号を含める。
  モデル読み込みとファイル書き出しは含めない。同じ設定で複数回測る。
- `--device auto` はCUDA、MPS、CPUの順に選ぶ。明示したデバイスが使えなければ停止する。
  MPSではモデルとキャッシュをMetal上に置き、倍精度が必要な基底の分解と補正用の
  行列計算をCPUで実行する。自動CPUフォールバックは無効。大きなモデルでは重みだけでも
  メモリを使い切る場合がある。

## MCP

このチェックアウトのMCPサーバーで `astrally_liteca_status()` と
`astrally_guide(name="liteca")` を利用できる。`astrally_liteca` の出力先は
プロジェクト相対パスで指定する。通常推論には `"cache": false` を指定する。
`astrally_liteca_h3_preflight(source, baseline)` と
`astrally_liteca_h3_motion_proxy(source, out)` もプロジェクト相対パスを使う。
H3 レシピで生成する場合は `prompt` の代わりに `shot` を渡す。

```json
{"model":"wan","prompt":"Rain ripples on a pond","negative_prompt":"neon, oversaturated colors","out":"previews/rain-02.mp4","width":640,"height":384,"frames":17,"steps":30,"device":"mps"}
```

## 専用環境を再現する

既存のAstrally環境と推論用Pythonを分けておく。ホスト側で
`ASTRALLY_LITECA_HOME` と `ASTRALLY_LITECA_MODELS` を変更できる。
以下は新しい環境を用意する場合の手順。GPUの種類に対応するPyTorchを使用する。

```sh
export ASTRALLY_LITECA_HOME="$HOME/.local/share/astrally/liteca"
export ASTRALLY_LITECA_MODELS="$ASTRALLY_LITECA_HOME/models"
uv venv --python 3.12 "$ASTRALLY_LITECA_HOME/.venv"
uv pip install --python "$ASTRALLY_LITECA_HOME/.venv/bin/python" \
  'liteca[diffusers,presets] @ git+https://github.com/samynhn/LiteCa.git@b123ec141e023b89f1a28c8f408c64fd35113e9e' \
  diffusers==0.43.0 torch==2.16.0 transformers==5.27.1 accelerate==1.16.0 \
  imageio-ffmpeg==0.8.2 ftfy pillow protobuf
```

[公式Wan 2.1 T2V 1.3B](https://huggingface.co/Wan-AI/Wan2.1-T2V-1.3B-Diffusers/tree/0fad780a534b6463e45facd96134c9f345acfa5b)
の取得例。約29GBの空きとダウンロード時間が必要。

```sh
"$ASTRALLY_LITECA_HOME/.venv/bin/hf" download Wan-AI/Wan2.1-T2V-1.3B-Diffusers \
  --revision 0fad780a534b6463e45facd96134c9f345acfa5b \
  --include 'model_index.json' 'scheduler/*' 'text_encoder/*' 'tokenizer/*' 'transformer/*' 'vae/*' \
  --local-dir "$ASTRALLY_LITECA_MODELS/wan"
```

重みの取得前にも `RUN_LITECA=mps .venv/bin/python -m pytest tests/test_liteca.py`
で小型WanとFLUXの接続、キャッシュ、復号を試せる。CPUの場合は `RUN_LITECA=cpu`。
乱数で初期化したモデルなので、この試験で画質や高速化の倍率は評価できない。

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

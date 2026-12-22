# 日本語の仮セリフと試聴

[chibi-tts](https://github.com/simulacra-inc/chibi-tts) と
[chibi-yomi](https://github.com/simulacra-inc/chibi-yomi) をローカルで使う。
原画・台本を外部へ送らず、台詞の尺や言い回しを仮編集で比べる。
本番の声・演技、アクセントの正しさ、口パクの採否を保証する機能ではない。

別環境に upstream の `chibi-tts` CLI を入れる。Astrallyのインストールでは
PyTorchやモデルをダウンロードしない。確認版は
[chibi-tts de4db62](https://github.com/simulacra-inc/chibi-tts/commit/de4db62ea38de729405ce44da7bde4c36ff29b26)、
[音声モデル](https://huggingface.co/simulacra-inc/chibi-tts/tree/0742bc4f0a53d39597806fc383bbac3ead26c267)、
[読みモデルと辞書](https://huggingface.co/simulacra-inc/chibi-yomi/tree/d76d99c3c193db5bdd3086cb1723e80fb70749fd)。
両モデルの `config.json` と `model.safetensors`、読みモデルの `words.tsv` をローカルに用意する。
FFmpeg/FFprobeが必要。公開の `mio` / `yamato` のみを使い、声の複製や学習は行わない。

```json
{"fps":"24","frames":96,"lines":[
  {"id":"line-a","voice":"mio","text":"明日、翼をつけようね。","start":8,"end":96}
]}
```

```sh
astrally finish voice-preview dialogue.json voice-take \
  --engine /path/to/chibi-tts --model /path/to/chibi-tts-small \
  --yomi /path/to/chibi-yomi-base --yomi-words /path/to/words.tsv
```

開始は0始まり、終了は含まない。各台詞に必要なら `speed` と `seed` を設定。
ローカルの24 kHzモノラル音声を48 kHzに変換し、指定コマに合わせる。
`mix.wav` を試聴する。完成編集に上書きせず、`preview-audio.json` の
`audio` 行を試写用レシピに追記し、音声の相対パスをレシピの位置に合わせて
`astrally finish render … --proxy` に渡す。本番レンダーでは仮音声行を拒否する。
台詞が枠を超えた場合、行ごとの WAV と超過サンプル数だけを提示し、終了コード3を返す。
台詞を勝手に切ったり加速したりしない。台本や枠を見直す際の判断材料にする。

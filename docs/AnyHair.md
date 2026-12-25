# AnyHair で髪メッシュから毛髪を作る

[スタンドアロン版 AnyHair v1.4.1](https://github.com/baitouwuya/any-hair/tree/b4eb275ef5fd71dc490278274b07ae50fac8ba63)
は、髪型の立体を表すポリゴンから毛流れを推定する。寄りのカットには Alembic の毛髪と頭皮 OBJ、
リアルタイム表示にはテクスチャを含むヘアカード GLB（ベータ）を試せる。
原画しかない場合は先に髪の外形、分け目、前髪と後ろ髪の重なりを造形する。
既存のガイドから増毛する場合は [Astrally の groom](FiberProduction.md) を使える。

## 3D 制作に組み込む

キャラクター制作の MCP 接続、素材一覧、Humanoit、Lispect、原画承認と形状照合を先に済ませる。
[部品表](3D-CREATION-WORKFLOW.md)では髪だけに指定する。

```json
{
  "version": "astrally.creation/1",
  "master": "lead.blend",
  "parts": {
    "locks": {"kind": "hair", "authoring": "anyhair", "objects": ["HairShell"]}
  }
}
```

`astrally --json create-3d parts.json --plan` の `parts.locks.handoff` で手順を確認する。
計画と組み立てでは変換を実行しない。生成物を取り込んだ別版で組み立てるときは
`master` と `objects` をその版の実ファイルとオブジェクト名に合わせる。
MCP では `astrally_plan` の ID と `astrally_guide` の name に `anyhair` を指定できる。

## ローカル CLI の準備

Astrally の Python 環境にネイティブライブラリ込みのホイールを入れるか、別環境の
`anyhair` を PATH に通す。Apple Silicon では Python 3.11 以降と C++20 コンパイラを用意し、
以下のようにビルドできる。例では Astrally の仮想環境を有効にしておく。

```sh
git clone --depth 1 --branch v1.4.1 https://github.com/baitouwuya/any-hair.git
cd any-hair
git rev-parse HEAD  # b4eb275ef5fd71dc490278274b07ae50fac8ba63
python build.py --with-cli
python -m pip install dist/anyhair-1.4.1-py3-none-macosx_*_arm64.whl
cd ..
```

pip のない uv 環境では `uv pip install` を使う。Blender アドオンや追加の MCP 設定は不要。
顔ひげの専用設定や Maya XGen は[上流の CLI](https://github.com/baitouwuya/any-hair/blob/v1.4.1/docs/cli.md)を参照する。

## 変換と照合

1. 編集可能な正本を保管し、複製から髪だけを GLB、glTF、OBJ、PLY のいずれかで書き出す。
   変形を評価した非圧縮の GLB を推奨する。複数部位の glTF では `--part HairShell` で
   ノード名かメッシュ名を大文字小文字まで合わせる。衝突用の頭部は `--head head.glb`、
   UV のある頭皮は `--scalp scalp.glb` で同じ座標系の別ファイルを渡す。
2. 新しい出力先を指定し、`--plan` で対象部位、寸法、上方向、法線や縮退面の警告、
   `plan.native_library` と出力形式を調べる。必要なら `--scale`（入力 1 単位あたりのメートル数）
   と `--up-axis y` または `--up-axis z` を設定する。

```sh
astrally --json anyhair hair.glb -o hair-r01 --groom-preset LIGHT --plan
astrally --json anyhair hair.glb -o hair-r01 --groom-preset LIGHT
astrally --json anyhair hair.glb -o cards-r01 --target cards --style ANIME --card-preset LOW
```

3. 既定の `--target groom` は毛髪と頭皮を出力する。両方の表現を比べるには
   `--target both` を指定する。カードのスタイルは `ANIME` と `REALISTIC` を選べる。
   変換はローカルの standalone バックエンドで実行する。Astrally は `manifest.json` と
   出力の種類、サイズ、SHA-256 を照合する。入力ファイルと外部テクスチャ、設定、出力、
   JSON の記録を一緒に保管する。失敗した版を再利用せず、入力を直して別の出力先で再試行する。
4. Blender の複製へ読み込み、元の外形と生成物を切り替えて比較する。頭皮への固定、ウェイト、
   毛の太さと材質を確認する。カードでは透過、裏面、斜めからの隙間、重なりも見る。
   保存し直して全 8 方向と最接近画角で原画に照合する。首振りと静止までを再生し、
   生え際の滑り、耳・まぶた・衣装への貫通、毛先やハイライトのちらつきを点検する。
   適合検査と独立レビューを終えるまで `visual_review` は保留とする。

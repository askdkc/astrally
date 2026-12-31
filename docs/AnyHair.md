# AnyHair で髪メッシュから毛髪を作る

[AnyHair v1.4.3](https://github.com/baitouwuya/any-hair/tree/0918d6aaddd548c826232ad13fb264cfb47edd52)
は、髪型の立体を表すポリゴンから毛流れを推定する。寄りのカットには Alembic の毛髪と頭皮 OBJ、
リアルタイム表示にはテクスチャを含むヘアカード GLB（ベータ）を試せる。
原画しかない場合は先に髪の外形、分け目、前髪と後ろ髪の重なりを造形する。
既存のガイドから増毛する場合は [Astrally の groom](FiberProduction.md) を使える。

上流の CLI、ネイティブ C++ コア、Blender アドオン、MCP、WebGPU Studio、データ、テストとライセンスを
`tools/any-hair` に同梱している。Astrally の変換コマンドは同梱した v1.4.3 を優先して使う。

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

同梱 CLI は Astrally の Python から起動する。初回に Apple Silicon 用ネイティブ C++20 コアを
ビルドする。Xcode Command Line Tools と Astrally の仮想環境を用意し、リポジトリのルートで実行する。

```sh
.venv/bin/python tools/any-hair/build.py --native-only
.venv/bin/astrally anyhair --help
```

生成したライブラリは `tools/any-hair/addon/any_hair/bin` に置かれ、`.gitignore` 対象のローカル成果物。
他の対応 OS では上流 `build.py --native-only` のプラットフォーム要件を確認する。
既存の Blender アドオンを配布用にビルドする場合は `python tools/any-hair/build.py` を使う。
Browser Studio は同梱したlockfileで依存を用意し、Astrallyのルートから起動する。

```sh
pnpm --dir tools/any-hair/web install --frozen-lockfile --allow-build=esbuild
pnpm --dir tools/any-hair/web dev
```

`http://127.0.0.1:5173` を開く。
顔ひげの専用設定、Maya XGen、MCP は同梱した `tools/any-hair/docs` と
[上流の CLI ガイド](https://github.com/baitouwuya/any-hair/blob/v1.4.3/docs/cli.md)を参照する。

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

## Alembic を既存の毛髪物理に渡す

`--target groom` または `both` の出力ディレクトリを使う。下の球は試験用の値。
対象の頭部に合わせて中心と半径を m で指定する。各出力先には未作成の名前を選ぶ。

```sh
astrally surface groom import-anyhair hair-r01 groom-r01 --points 24
astrally surface groom verify groom-r01
astrally surface motion simulate groom-r01 motion-r01 --device cpu --guides-only \
  --frames 12 --fps 30 --substeps 10 --iterations 16 --rest-strength 0.85 --damping 0.15 \
  --wind 0.8 0 0 --head-translation examples/fiber/head-translation.json \
  --sphere 0.01147 0.79222 0.19409 0.10 --check-collisions
astrally surface groom blender groom-r01 check-r01 --motion motion-r01 --model HUANG --lod near
```

- 対応入力は AnyHair 1.4.3 の静的な `ue-abc` と `scalp-obj`。
  `manifest.json` の出力パス、サイズ、SHA-256 を変換の前後に照合する。
  カードだけの出力、一般の Alembic、複数時刻や未知の書式は対象外。
- [上流の書き出し処理](https://github.com/baitouwuya/any-hair/blob/v1.4.3/anyhair/export_io.py)
  に合わせ、UE の (X,Y,Z) cm を (−Y,Z,X) × 0.01 m、直径を半径に変換する。
  OBJ は (x,z,−y) に `input.meters_per_unit` を掛ける。各カーブの位置と半径を
  弧長で等間隔に再標本化する（4〜128 点、半径の下限 1 nm）。曲がりの強い箇所は元の輪郭とも比べる。
- Blender 5.3.1 の標準読込では毛束 ID が欠落したため、静的 Ogawa の属性を直接読む。
  元のガイドを造形・物理の両方に使い、描画毛を再生成せず `groom_group_id` で親を決める。
  ガイドの重複や親の欠落はエラー。全毛根の UV と頭皮三角形から位置を復元し、
  元の毛根との差が 10 µm を超えたら止める。描画毛の UV、毛束番号、三角形番号、
  重心座標は `roots.f32` に残す。メラニン 0.5 は試験値で、元の RGB の再現は未検証。
- [動作と検査の範囲](FiberProduction.md#anyhair-motion)を確認する。
  静止髪型に重力が二重に掛かる場合は、[重力初期補償](FiberProduction.md#gravity-preload)の比較を行う。
  この経路では `--guides-only` を使う。従来の全姿勢パケットは親の変位を直接加えるため、
  長さが異なる毛の伸縮補正や頭部移動の保存には使わない。原画との照合と動きの目視確認は別に行う。

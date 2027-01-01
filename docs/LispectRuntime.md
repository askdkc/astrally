# Astrally に同梱する Lispect

wheel と sdist は Lispect v0.15.2 のソースとランタイムを収録する。Apple silicon では
同梱コンパイラが ARM64 実行ファイルを直接生成する。macOS と Linux の C 経路では、
同梱する C ブートストラップを初回の使用時に Clang で構築する。生成物は
ユーザー専用のキャッシュへ保存し、ビルド時のネットワーク接続は不要。
`astrally --json check-env` で Lispect と Z3 の実行ファイルを確認できる。

Apple silicon で次の処理は外部コマンドなしで実行できる。

- JAPANIMATION の動画指示文と H3 の事前検査。公開前に Lispect の `--safe` で証明し、
  実行時には同じソースのハッシュに対応するネイティブ実行ファイルを使う。
- H3 が参照する非分割 AVC の MP4、MOV、M4V。動画トラックの寸法とサンプル時刻から
  平均フレームレートを読む。映像の復号やプロキシ生成には FFmpeg が必要。
- `part=box(1.6,0.46,0.085)` 形式の Sculta ソースをモデルおよびワールドへ取り込む処理。
  整数マイクロメートルで表せる 0.0001〜10 m の寸法を使える。OBJ と GLB の頂点順を
  既存の箱と照合した。材質、UV、ブーリアンなどのスクリプトは引き続き Sculta を使う。
- 定数だけで真偽が決まる定理と、単一の整数値に前提で固定された定理の一部。
  Z3 が利用できない場合は Lispect で型検査し、その値で命題を評価する。
  除算や未束縛の変数を含む証明には従来どおり Z3 が必要。

制作ゲートはホストが信頼するパスから Z3 を探し、証明が未完了の場合は処理を停止する。
ローカル処理で特定版を使用する場合は `LISPECT` と、必要に応じて
`LISPECT_RUNTIME_DIR` を指定する。制作ゲートのコンパイラ指定は従来の信頼規則に従う。
付属の実行経路を利用できないホストはインストール済み Lispect を探索する。

顔の部位輪郭照合は、ネイティブ原画座標の同じ半径で整数の二乗距離を比較する。
大きなマスクでは Lispect の判定を使い、小さなマスクやネイティブツールがない
環境では同じ整数条件を NumPy で評価する。登録レイヤー、OpenRaster の合成照合、
衣装領域比較は Lispect の RGBA 一致判定を共有する。透明画素の RGB と半開区間の
変更範囲も維持する。これらの経路に OpenCV のインストールは不要。

| 機能 | 引き続き必要な依存先 |
| --- | --- |
| Lispect の一般的な証明、共有ライブラリと Metal ホストの生成 | Z3 と Clang。Metal の実行は対応する OS と GPU |
| 編集可能なシーン、手続き的な造形、リグ、物理 | Blender、Sculta、Humanoit、Symplect3D と対応する実行環境 |
| 画像・動画・仕上げ | NumPy、Pillow、OpenCV、SciPy、FFmpeg、OpenEXR、OpenColorIO、OpenTimelineIO など、工程別に使用 |
| 補間・推論 | RIFE、MLX、PyTorch、ONNX Runtime など、選択したモデルとバックエンド |
| 連携とアプリの実行 | Python と基本パッケージ、MCP、Node.js、制作エージェントと接続サービス |

Python の必須パッケージと工程別の追加パッケージは
[`pyproject.toml`](../pyproject.toml) に記載する。未使用の Click と Rich は
インストール要件から削除した。

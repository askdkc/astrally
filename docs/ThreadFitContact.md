# ThreadFit: 衣装の3Dレイヤー接触仕上げ

Blenderで骨格、衣装のメッシュ、布の動きを作り、そこに残った**内外の順序が一定な2枚の接触**をThreadFitで補正します。例えば、ライナーを突き抜ける上着の一部です。原画や映像の画素は変形しません。衣装部品の造形、風、慣性、切断、物理ソルバーの置換に使う手順ではありません。

1. 元の衣装を保存し、スカート前面、裾、裏地、金具などの動きが正しいかを全コマ確認します。接触を直す場合だけ、内側・外側をそれぞれ独立した三角メッシュとして選びます。カメラ移動、骨格や演技は変えません。
2. Blenderから各コマの評価済み位置をメートル単位で採取します。2面とその順序、外への方向、接触隙間、探索範囲を明示します。大きく湾曲する服には、部位別にフレームと頂点ごとの単位外向きベクトルを作ってください。
3. `threadfit-contact` で同じトポロジをコマ間で再利用し、余分な隙間を作らないよう補正を比較します。探索範囲の内側の接触が残る場合、診断とコマ番号を返し、候補を生成しません。候補は非承認として扱います。
4. 別の `.blend` へ候補を読み込みます。元オブジェクトを非表示にして候補単独を確認した後、同じカメラ・同じ時刻の比較を作ります。内外の交差、固定部のずれ、端の跳び、輪郭や縫い目の変化を全コマで確認します。別方向からも独立したメッシュ交差検査を行い、探索範囲外の突き抜けや、風による自然な衣装動作の退行を見逃さないようにします。

## リアルタイムの布と接触させる場合

`surface fiber live --contact` で [外布の変形・破断と連成](FiberProduction.md#threadfit-と破断の連成) できる。下記の仕上げコマンドと同じ入力形式を使い、外側には型紙の Simulation 格子を指定する。破断時は残っている三角形だけで接触を解き直す。既存の `threadfit-contact` は従来どおり固定トポロジ用。

## 実行例

ここでの上下方向は平らに近い試料用です。実衣装では外向きの方向を部位ごとに指定してください。ローカルの [ThreadFit](https://github.com/ycwdjb599-hub/ThreadFit) のGitリポジトリに固定コミット `86bfe66fdc68c14f5b1c242f3240ece11d40c523` が必要です。元の作業ツリーは変更しません。ランタイムの3ソースをダイジェスト照合してから、ローカルのC++コンパイラで一時ビルドします。デモ素材、WASM、DLLは使用しません。

```sh
bridge=$(python -c 'from importlib.util import find_spec; print(find_spec("astrally.costume.threadfit_blender").origin)')
blender -b source.blend --disable-autoexec --python-exit-code 1 -P "$bridge" -- \
  export --inner Lining --outer Coat --first 24 --last 71 --escape 0 0 1 -o shot.npz
astrally --json threadfit-contact shot.npz --upstream ~/src/ThreadFit \
  --gap 0.003 --search 0.03 -o coat-contact.npz
blender -b source.blend --disable-autoexec --python-exit-code 1 -P "$bridge" -- \
  import --inner Lining --outer Coat --first 24 --last 71 \
  --before shot.npz --bake coat-contact.npz -o coat-review.blend
```

- NPZ入力: `frame_ids[T]`（連続したBlender整数コマ）、`inner_xyz[T,N,3]`、`outer_xyz[T,M,3]`、`inner_tri[F,3]`、`outer_tri[G,3]`、`escape_xyz[T,M,3]`（単位ベクトル）、任意の `mobility[M]`（0で固定、1で可動）。位置は同じ空間・メートル単位。トポロジは全コマで一定。CLIは1組を扱い、逆転する内外、両方向の反力、自己衝突、切断、独立したUV頂点の溶接は扱いません。Blender橋渡しは一様方向の入力例で、可動率や可変方向は別途NPZへ入れます。
- 出力: `frame_ids`、`outer_xyz`、`outer_tri`、元入力のSHA-256。`.blend` の保存時は元の位置・トポロジと再照合します。保存先は新規名のみ。候補は階層・リグとは別のメッシュで、最初のコマのUVと材質割り当てを保持します。ベイクの整数コマだけを対象にし、モーションブラーのサブフレーム、動的なUVや材質割り当ては未対応です。
- 布の物理シミュレーション、GPU、レンダリングはこの計測の対象外です。再現用: `python tools/benchmark_threadfit.py ~/src/ThreadFit`。C++の同じ2回投影（補正と残差検査）を、コマごとにトポロジを開く場合と、ショットで1度だけ開く場合で比較し、出力一致も確認します。ビルド、入出力、Blenderは計測に含みません。

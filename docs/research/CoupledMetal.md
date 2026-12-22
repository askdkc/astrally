# Lispect と Metal による髪・布の双方向接触

[実測値とフレーム別の補正回数](CoupledMetal.json) · [比較ツール](../../tools/benchmark_coupled_metal.py) · [回帰試験](../../tests/test_coupled_metal.py)

Apple M6、macOS 27.2.1、Lispect 0.10.0、Python 3.12.14、NumPy 2.5.5 で測定。
今回の範囲では、処理時間を優先するなら既存の倍精度 C++ が最速だった。
既存の Metal 版から GPU に処理を集約する場合は `batched`、
C++ と同じ順で接触を反映したい場合は `sequential` を選べる。既存の設定は変わらない。

## 対象

`surface hair-cloth` の固定した毛根、固定した布の頂点、ガイドの伸縮と曲げ、布の辺とヒンジ、
ガイド上の点・中点と有限三角形の接触を一つの粒子系で解く。単位は m、s。
`two-way` は双方、`hair-only` は髪だけに接触補正を適用する。`off` は接触補正を止める。
毛根の先頭2点と布の固定点の逆質量はゼロ。
描画用の子毛は親ガイドに追従し、接触の計算対象には入らない。

- [Lispect の予測](../../src/astrally/direct/coupled_predict.lisp)は静止位置からの変位を保持し、前回の変位差に髪 0.87、布 0.90 の減衰係数を掛け、加速度に時間刻みの二乗を掛けて加える。
- [Metal の拘束と接触](../../src/astrally/direct/coupled_metal.metal)は、同じ頂点を共有しない距離拘束を並列に解く。接触は前回から今回にかけて移動した範囲で候補を絞り、有限三角形上の最近点と面の横切りを調べる。両物体に同じ補正量を逆質量と重心座標に応じて逆向きに配分する。
- `batched` は一度に候補を求め、頂点を共有する接触を別のグループに分けて順次補正する。`sequential` は各接触の直後に位置を更新し、次の候補を再評価する。1点に対する三角形探索は SIMD で行う。接触の適用順が違えば同じ入力でも軌跡は変わる。
- [ホスト](../../src/astrally/direct/coupled_metal.mm)は一つのコマンドバッファで全サブステップを実行し、[Lispect の検査](../../src/astrally/direct/coupled_check.lisp)で全粒子の変位の非有限値と固定点の移動を検出する。CPU 側でも読出し後に再検査する。Lispect が検証した10件は境界や検査結果の範囲に関するもの。浮動小数点精度、手書きシェーダー、衝突の完全性は証明していない。

髪の制御点は最大512、布は最大512頂点、900面。既存のフレーム数と反復予算も適用する。
端点間の掃引は近似。完全な連続衝突検出、自己衝突、摩擦、動く固定点、背面ガード、
外部障害物には未対応。破断を扱う `fiber live` と ThreadFit、単体の毛髪 XPBD は従来のまま。

## 速度

合成したガイドと48頂点70面の布を使用。30 fps、静止初期状態を含む11コマ、各コマ2分割、各分割3反復。
片方にだけ 3.5 m/s² の加速度を加えた。各欄は11コマ全体の ms。初回のコンパイルとウォームアップを除き、
実行順を交代した6回の中央値。拘束の準備、GPU の投入と完了待ち、読出し、ガイド・布の座標出力を含む。
描画、ファイル入出力、比較のための追加検査を除く。各実装内で全試行の座標と統計が再現した。

| 条件 | CPU 参照 | C++ | 既存 Metal | 新版 batched | 新版 sequential |
| --- | ---: | ---: | ---: | ---: | ---: |
| 4束×6点、髪が押す | 121.46 | 0.85 | 116.80 | 4.53 | 6.62 |
| 4束×6点、布が押す | 185.24 | 0.91 | 204.26 | 5.80 | 7.96 |
| 32束×12点、髪が押す | 2082.43 | 5.52 | 2822.50 | 19.41 | 32.05 |

既存 Metal は接触補正ごとにホストと同期し、探索や拘束の一部を CPU で行う。
新版 batched は既存 Metal の 25.8〜145.4 倍、CPU 参照の 26.8〜107.3 倍。
同じ条件で C++ は新版 batched の 3.5〜6.4 倍。候補数は探索手法ごとに数え方が異なる。

## 整合性

全コマ・全点での最大位置差を µm で示す。各欄は髪 / 布の順。
固定点の変位はすべてゼロ。既存 Metal と新版 batched は同じ順で補正するが、
既存版は接触探索と座標更新が倍精度、新版は単精度なので接触数も異なる場合がある。

| 条件 | batched 対 既存 Metal | sequential 対 C++ | batched 対 C++ |
| --- | ---: | ---: | ---: |
| 4束、髪が押す | 0.457 / 0.141 | 0.454 / 0.134 | 2209.08 / 597.50 |
| 4束、布が押す | 77.42 / 100.26 | 5.366 / 1.186 | 2144.35 / 402.36 |
| 32束、髪が押す | 249.40 / 34.73 | 0.893 / 0.105 | 667.15 / 294.71 |

6分割・8反復でも同じ入力を測った。32束で batched と C++ の布の差が 147.82 µm だったため、
接触の順序をそろえて再測定した。sequential では 0.203 µm になった。

| 6分割・8反復 | C++ ms | batched ms | sequential ms | sequential 対 C++ µm |
| --- | ---: | ---: | ---: | ---: |
| 4束、髪が押す | 2.66 | 7.43 | 11.98 | 0.083 / 0.151 |
| 4束、布が押す | 2.77 | 8.90 | 14.13 | 0.228 / 0.538 |
| 32束、髪が押す | 22.90 | 30.60 | 175.42 | 0.429 / 0.203 |

重なりは各出力コマでガイドの点と中点から布の全三角形までの最短距離を別計算し、
半径と厚みの和に不足した長さを測った。コマ間の通過や面の裏側への抜けは判定できない。
布が押す場合に batched の最大重なりが 97.66 µm から 0.0066 µm 未満に減った。
全3条件で batched の最大区間長誤差は髪が 17.53% から 3.16% 未満、布が 12.25% から 1.15% 未満に減った。
分割数によって1秒あたりの減衰も変わるため、刻み幅だけの収束試験には使えない。

## 再現

Apple silicon、Metal、Clang、Z3、Lispect のコンパイラと対応するヘッダーが必要。
出力先には新しい名前を指定する。明示的な GPU 指定が失敗した場合は停止する。

```sh
export LISPECT="$PWD/../lispect/target/arm64/lispect"
export LISPECT_RUNTIME_DIR="$PWD/../lispect/compiler"
.venv/bin/astrally surface hair-cloth demo output/groom output/contact-demo \
  --backend lispect-metal --substeps 6 --iterations 8
.venv/bin/astrally surface hair-cloth simulate output/groom output/contact-demo/two-way/cloth.json \
  output/contact-ordered --backend lispect-metal --contact-order sequential \
  --substeps 6 --iterations 8
.venv/bin/astrally surface hair-cloth verify output/contact-ordered
.venv/bin/python tools/benchmark_coupled_metal.py output/coupled-run.json --rounds 6
RUN_METAL_CONTACT=1 .venv/bin/python -m pytest -q tests/test_coupled_metal.py
```

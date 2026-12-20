# Humanoitで作った手をAstrallyで使う

[Humanoit](https://github.com/azakhary/humanoit) は手の造形・寸法・ポーズの編集に使い、Astrallyはその書き出しを編集可能なBlenderシーンへ引き継ぐ。HumanoitやブラウザーはAstrallyの実行時依存ではない。編集元の `.humanoit` は保管し、承認済みのBlenderマスターを直接上書きしない。

1. **Humanoit** の Hands で左右の手首、手のひら、指の長さ、指間、爪を原画に合わせる。Fanで指間と親指の付け根を見て、自然に曲げた姿勢でも肉厚と爪の位置を見直す。
2. **Export → Animation rig** のGLBを、後からポーズを作る場合の第一候補にする。**Rigged model** は画面上のポーズがバインドに焼き込まれたスナップショットなので、ニュートラルとして扱わない。**Surface model**（OBJ）では手のスキニングを持ち越せない。
3. 素材を埋め込んだGLBを新しい検証用ディレクトリに読み込む。

   ```sh
   astrally --json humanoit singer.glb singer-hand-review
   ```

   `character.blend` と `receipt.json` ができる。既定の身体メッシュ名は `Fitted body`。別名で保存した場合は `--body '名前'` を明示する。元GLBのハッシュ、著作権表記、アニメーションクリップ名を記録する。ハッシュは版の同一性の確認であり、出所や利用許諾の証明ではない。
4. 開き直したBlenderで、各指の3関節を小さく曲げ、スキンが追従することと逆の手が引きずられないことを確認している。試験の角度は保存しない。通ったキャラクターは [既存の組み立て工程](3D-CREATION-WORKFLOW.md#既存のシーンに組み込む) のBlenderマスター候補にできる。

## 本番で使う前の手のレビュー

- 手の甲、掌、親指側、斜めの比較を用意する。同じカメラ、焦点、時刻で原画を合わせ、手首の幅、指の長さの比、関節の角、親指の付け根、爪の先を別に見る。
- 開いた手、半分握った手、実際の小物を持つ手を比較する。握りでは親指と各指の接触点、指と物体のめり込み、指どうし・手首と袖の干渉、表裏の遮蔽が重要。既存の [Astrallyのブロッキング検査](DirectRendering.md) も使い、拾う前から離した後まで確認する。距離センサーの合格だけで、指先の形状や画面上の握りを合格にしない。
- 組み立て後は [部位別の原画照合](CharacterFidelity.md) を行う。ここでは自動リターゲット、握りの自動生成、衣装・髪の物理、公開用の出力や作画承認は行わない。結果の `artwork_review` と `grip_review` は常に保留で、試験はボーンごとの重み付き頂点の標本に限る。

Humanoitの編集コードと素材は同じ条件ではない。[上流のライセンス一覧](https://github.com/azakhary/humanoit/blob/main/LICENSES.md) を確認し、GLBに含まれる身体・テクスチャ・衣装の利用条件を別に確認する。Astrallyは上流のキャラクターデータや素材を同梱しない。

## 3Dの手から検査用の線画を作る

正本は同じ版の身体、変形骨、ウェイト、ポーズ、カメラ、表面に固定した線。描き直すときは、原因のある3Dデータか投影・作画規則を直して新しい出力先へ全視点を再生成する。生成したPNGを入力に戻さない。

```sh
astrally --json humanoit singer.glb singer-hand-review
astrally --json hand anatomy singer-hand-review structure-01 --lispect
astrally --json hand pose singer-hand-review/character.blend pose-01 --frame 48 --reference-frame 1
astrally --json hand collision shot.blend contact-01 --frames 40 55 --prop Microphone --prop Sleeve
astrally --json hand review shot.blend drawings-01 --frames 40 55 --scene --distance 2 \
  --prop Microphone --prop Sleeve --lock-camera --lispect
```

各コマンドは保存済みの `.blend` または `astrally humanoit` の出力ディレクトリと、新規出力先を取る。作業用コピーを用意する。バックグラウンドのBlenderで自動スクリプトを無効にして開き、保存しない。メートル単位、対象メッシュに有効なアーマチュアが1つ必要。既定は `--body 'Fitted body'`、両手。片手は `--side l` または `--side r`。既定は保存時のフレーム、`--frames FIRST LAST` は両端を含む全整数フレーム。作業ディスクには評価メッシュと全視点分の空き容量を用意する。

| コマンド | 測定対象 |
| --- | --- |
| `hand anatomy` | 変形後の全身表面に対する骨の内包、骨長、指節の接続、回転 |
| `hand pose` | 皮膚を評価せずに骨長、接続、関節角と校正値の差を確認 |
| `hand collision` | 体の自己交差、指定した小物と手の交差を評価済み三角形で検査 |
| `hand occlusion` / `hand multiview` / `hand lineart` | 同一の8方向投影を保存。可視率、骨格、線画の各工程が共通の深度・部位IDを参照する |
| `hand review` | 上記の検査と投影を同じフレームと形状からまとめて作成 |

総括は `review.json`、詳細は `000048/r/review.json` の形式で保存する。終了コード0は検査処理の完了。各項目の `passed`、`flagged`、`pending` を個別に読む。異常があっても原因の確認用に下図を保存する。`anatomy_review`、`grip_review`、`occlusion_review`、`lineart_review`、`artwork_review` は自動承認せず、`production_approved` は常に `false`。

### 手を組み込む前と動かした後

1. 取り込み時の `rig_review` は骨の列と祖先関係、`skin_deformation_review` は左右計30本を各12°で動かす試験。ディレクトリを渡すと身体名、シーンのSHA-256、両手の試験記録を照合する。別フレームや細分割変更時は取り込み時の結果を `import_skin_deformation_review` に区別して残す。単独の `.blend` では以前の変形合格を引き継がない。
2. 中立姿勢で左右を検査し、使用する各姿勢でも繰り返す。各骨の10、30、50、70、90%で全身の三角形の立体角総和を4πで割り、絶対値が0.5未満の点を外部候補とする。最近接面までの距離はmm。面上や多重巻きは要確認。開いた面、辺の向き・面数の異常、縮退面、非変形骨があれば内包は保留。既定は表示用モディファイア込みの評価形状。`--base` は細分割だけを除外し、`--smooth` は既存の細分割がない場合だけ1段追加する。制御用に伸ばした末端、別部位への入り込み、標本間はリグ設計者が別途確認する。
3. バインド時からの骨長変化が1%超、隣り合う指節の隙間が1 mm超なら記録する。親指はCMC・MCP・IP、他の指はMCP・PIP・DIPを対応候補とし、実物の起点と向きで確認する。回転は親に対するローカル回転の差。既定はバインド姿勢、`--reference-frame` で基準を指定できる。`--profile axes.json` の例は `{"index_02_r":{"axis":[1,0,0],"min":0,"max":50,"off_axis_max":8}}`。単独屈曲から校正した軸と角度を使う。値は書式例で、判定は度単位で小数第4位に丸める。未校正は保留。MCPの外転、親指の対立や指腹の向き、PIPとDIPの連動、肉厚は別に確認する。
4. 自己交差は頂点共有のない三角形のBVH交差候補。全身の `body_self_pairs`、対象の手が関わる `self_pairs`、小物別の `prop_pairs` を確認する。組数から侵入深度や接触面積は決まらない。隣接面の折返し、完全内包、滑り、圧縮、フレーム間のすり抜けは別途検査する。

### 8方向の投影と内線

手首から中指の付け根を上に取り、人差し指・小指の付け根から左右別に法線を求める。正投影で45°刻み、既定は幅0.23 m、距離0.45 m、640 px。`--span`、`--distance`、`--size` で変更する。通常は手に追従し、`--lock-camera` で先頭フレームの8台を固定する。手首周辺の接続面までを含め、`--scene` で同じ身体の全面を投影する。別メッシュは `--prop` で1つずつ指定する。`finger_clipped` や `near_clip_candidates` があれば画角・距離と遮蔽を見直す。本編の撮影カメラでの確認は別に行う。

- `000/` から `315/` に `line.png`、`depth.png`、隠れた骨も示す `skeleton.svg` を保存。左上原点の `joints_xy_depth` は手首、親指から小指の各3起点、各末端の順で計21点。
- PNGの縦横2倍で `depth_m.npy`（カメラ軸方向のm、背景NaN）、`id.npy`（他の身体0、掌1、親指から小指2〜6、小物7以降、背景255）、`digit_masks.npy`（親指から小指の単独投影を下位5ビットに格納）を保存。部位は各三角形の変形ボーンの合計ウェイトから推定する。
- 各指の `projected` は画面内の投影画素数。`visible` と `blocked_by` の内訳を足すとこの値に戻る。完全遮蔽の可視率は0、投影なしは `null`。見える指の本数だけで判定しない。
- 外形と2 mm超の深度差を描く。原画で指定した内線には `--marks marks.json` を渡す。評価後の三角形番号は0始まり。各点を重心座標で追従させる。線分ごとに両端の支持面だけを使い、最前面と0.5 mm以内で一致した画素に限る。通過する各面に点を置く。トポロジーが変わったら再登録する。

```json
{
  "topology_sha256": "同じ版の詳細レポートの mesh.topology_sha256",
  "lines": [
    {"side":"r", "kind":"crease", "bone":"index_02_r",
     "points":[[123,[0.2,0.3,0.5]],[124,[0.6,0.2,0.2]]]}
  ]
}
```

内線種別は `web`、`nail`、`crease`、`thenar`、`palm`。`bone` を指定すると基準姿勢からの回転量で線幅を変える。爪や掌線の位置は自動推測しない。原画で指の比率、爪、指股、肉厚、線の強弱を確認する。マイクを持つカットは接触前から解放後まで親指の回り込み、隠れる指腹、袖と手首、顔や髪との前後関係を全フレームで確認する。

### Lispect と再現試験

各手の `evidence.lisp` は常に生成する。`--lispect` または `--lispect /path/to/lispect` でLispectとZ3による検証を必須にする。検査件数と判定、内包標本の内訳、21点、深度とIDの有効画素数、可視画素と遮蔽内訳の保存則を確認し、許容遮蔽画素数のどの設定でも両方の計算法が一致することを検証する。失敗や証明件数の不足時は出力を公開しない。浮動小数点の測定精度やモデルの正しさはこの証明の対象外。

元の検証キットと比較する場合、人体候補のコピーを `--body Anatomy --naming candidate --frame 193` で開く。元ファイルは同梱しない。次の試験では候補のSHA-256を照合し、元の細分割付き両手と、復元条件に合わせてシェイプキーを無効にした試験用コピーで9条件・72視点を確認する。

```sh
RUN_BLENDER=1 LISPECT=/path/to/lispect ASTRALLY_HAND_CANDIDATE=/path/to/Astrally-Human-Body-Candidate.blend \
  python -m pytest -q tests/test_hand_review.py tests/test_humanoit.py
```

移動撮影では[部位の3D拘束](PartMotion.md)で、手首に対する道具の位置と回転を保持区間全体で検査する。
動きだけが崩れた場合は、手の造形を変更する前にカメラ単独と演技単独の投影を比較する。

## 同梱モデルから原画ガイドを作る

[可動手版の人体](BodyMasters.md#articulated-hands)をインストールする。従来版を使う作品には影響しない。
次はソースツリーでマイクの柄を握る姿勢を取り出し、右手をカットのカメラから描く例。

```sh
astrally master install gym-fitness-hands --library library
model=library/gym-fitness-hands/1.0.0/master.blend
astrally --json hand review "$model" mic-01 --study microphone --guide-mesh --lispect
astrally --json direct world examples/body-masters/hand-world.json mic-keys-01 \
  --guides --hand-guide wrist_r r mic-01/review.json
```

`--study` はシーンのマーカーとフレームを照合する。既定のメッシュは `Anatomy`。
Blenderでは作業コピーを開き、タイムラインでポーズを選ぶ。小物はアウトライナーで対象の
`Study.microphone.r` などを表示する。各姿勢は独立しており、連続した演技としては未調整。

| 指定 | フレーム | 確認対象 |
|---|---:|---|
| `open` | 25 | 開いた手、骨の内包、指股 |
| `relaxed` | 26 | 軽い屈曲、指先の見え方 |
| `microphone` | 27 | 直径31.9 mmの柄、掌・親指・4指 |
| `pen` | 28 | 直径約12.85 mmの軸、親指・人差し指・中指 |
| `hold` | 29 | 相手の手を包む姿勢。逆側の手と前腕を評価した静止メッシュを使用 |

`prop_nearest` は各部位に属する三角形の頂点から小物表面までの最短標本距離（mm）。
部位の境界にある頂点は複数の部位に含まれる。交差候補と併読する。微小な隙間、指腹の滑り、
圧縮や保持力、相手の動きは個別に確認する。実際の芝居では専用のコピーに道具や相手を配置し、
`--study` を外して `--body Anatomy --frames 40 55 --prop Microphone` などを使う。

`--guide-mesh` は各フレームの手と指定した小物の評価済み三角形、部位ID、骨格21点を
手首原点・メートル単位の `guide.npz` に書く。手首付近の前腕も含むため袖との境界を確認する。
`--scene` は全身の遮蔽検査用で、手首への取り付けとは別に実行する。

`--hand-guide 手首ノード lまたはr 総括review.json` は人物の手首に形状を取り付ける。
ローカルの +Y が中指の付け根、+Z が掌側。手首ノードの回転で向きを合わせる。
1姿勢はカット中保持し、複数なら表示フレームと同じ枚数を先頭から順に割り当てる。
両手には左右別のノードで繰り返し指定する。両手を組にした `hold` は片側の指定に相手の形状も含む。
指・小物・他の手の奥行きを撮影カメラで合成し、透過ガイド `guides/frame-000000.png` と
`report.json` の各フレームの `hand_guides` で投影結果を確認する。カットの背景、髪、衣装が
自動的に遮蔽に加わることはない。作画の承認と本編への合成は別工程。

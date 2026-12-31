# Fab 素材を使った形状・リグの検査例

Blender 5.3.1 で15素材の33ファイルを検査した。28ファイルでメッシュの読み込み、UV の存在、参照画像の欠落に関する検査を通過した。結果と検査条件を [inspection.json](inspection.json)、出典・ライセンス・ファイルごとの SHA-256 を [sources.json](sources.json) に記録した。全点とも `art_approved` は false。作品の原画や承認済みのキャラクターを、これらのサンプルで置き換えない。

## 目的から選ぶ

| 用途 | 開くファイル | 比較ポイント |
|---|---|---|
| ゲーム向け装備と骨格 | [Stylized Paladin](../../private/fab/paladin/Stylized_Paladin_Clean.blend) | 30メッシュにスキンあり。412骨中75本が変形骨。Idle と T-pose を収録。制御骨と変形骨を分けて確認する。 |
| ゲーム向け衣装 | [Stylized Dark Witch](../../private/fab/witch/Stylized_Dark_Witch_Final.blend) | 16メッシュにスキンあり。415骨中78本が変形骨。収録アクションは0件。 |
| ゲーム向け軽量キャラクター | [Modern Female Character の Blender 版](../../private/fab/modern/girl.blend) と [FBX 版](../../private/fab/modern/army_girl.fbx) | どちらも8,948三角形。骨数は86本と77本。アニメーション転送前に対応表が必要。 |
| アニメ顔のトポロジー | [Free Pack - Anime Head](../../private/fab/anime-head/free_pack_anime_head.blend) | 実測2,858面中2,562面が四角形。まぶたと口角の辺の流れを確認する。スキン、表情キーは未収録。 |
| 耳の細かさ | [Free Pack - Ears](../../private/fab/ears/free_pack_ears.blend) | 説明文字のメッシュを除くと耳本体は順に31、117、382、1,532三角形。同じ画角で外輪と耳甲介を見比べる。 |
| 素体の交換形式 | [Female body base 原版](female/maneken.fbx) と [GLB](female/female_body_base.glb) | 本体と左右の目で計33,496三角形。原版は全て四角形。変換後は UV 境界などで頂点の分割数が異なる。 |
| 男性の素体 | [BASE MALE BODY 原版](male/GREY_MALE_BASE_FIGURE_0920222647.fbx) と [GLB](male/base_male_body_meshy.glb) | 55,066三角形。生成後未修整と作者が明記。骨、表情キーは未収録。 |
| ヘアメッシュ | [Pocolov Hair 06](hair-06/Pocolov%20Hair%2006.fbx) と [Hair 17](hair-17/Pocolov%20Hair%2017.fbx) | 29,200と29,512三角形。UV と画像参照を検査。頭皮への接続や揺れの動作は別途検証する。 |
| アニメのスキン構成 | [Hina の GLB](hina/hina_3d_anime_character_girl_for_blender.glb) | 109骨、スキン付きメッシュ14個。表情キーなし。面積が極小の面が4枚あり、用途は構造調査に限定する。 |
| 衣装の立体造形 | [Maiden Moo(2021)](../../private/fab/maiden-moo/maiden_moo2021.glb) | 36メッシュ、567,969三角形。静的な資料。 |
| 木材と金具の質感 | [Quixel Megascans の木箱・High](../../private/fab/megascans/industrial_miscellaneous_military_crate_wood_old_03_wlkice0_high.glb) | 12,999三角形、画像3枚。3面以上に共有される辺が1本あるため、閉じた物理形状としての検証は保留。 |

## 検査で保留したもの

| 素材 | 未解決点 |
|---|---|
| Pocolov Hair 03 | 同梱画像を照合後も外部画像 Map #1820 が欠落。 |
| Anime hair | 15メッシュ中1個の UV が欠落。読み込み時の高さが約36 m で、実寸も要確認。 |
| Girl | 13個の OBJ のうち2個で、MTL 指定の BMP が欠落。 |
| Hina の元の Blender ファイル | 顔のシェイプキーの参照エラー。GLB 版の読み込み成功で元ファイルの不具合を解決済みにしない。 |

## 再検査

リポジトリのルートで実行する。作業中の Blender シーンを開かず、別プロセスで入力を読み取る。自動実行は無効にする。入力の書き換え、画像のレンダリング、第三者サービスへの送信は行わない。

```sh
blender --background --factory-startup --disable-autoexec --python-exit-code 1 \
  --python examples/fab-assets/inspect_meshes.py
blender --background --factory-startup --disable-autoexec --python-exit-code 1 \
  --python examples/fab-assets/inspect_meshes.py -- --local --id ears
```

出力中の `ASTRALLY_FAB_REPORT` に各ファイルの計測値がある。`--local` でこの Mac の `private/fab/` も調べる。`--id` を省略すると対象の全件を検査する。境界辺は読み込んだ頂点の接続関係で数える。UV 継ぎ目の頂点分割と実際の穴はこの集計だけでは区別できない。マテリアルの見た目、ウェイトの品質、表情・動作の自然さは未判定。

## 設定画と照合するとき

[ルカさんの多方向・衣装・顔幅の比較例](https://x.com/tukiyomi_shion/status/2138107811972411875)に基づく確認項目。投稿の画像は収録していない。

1. 同じ姿勢・縮尺の全身8方向を固定する。頭部は前後左右・斜めに加え、頭頂と髪の結び目が分かるものを用意する。見えていない部分は未確認と記録する。
2. 襟、袖口、衣服の各層、手の甲と掌、靴の側面と底、留め具の表裏を分ける。重なり順を記録する。全身写真で隠れる部分も省略しない。
3. 顔幅を比較するときはカメラと目・鼻・口それぞれの寸法を固定し、頬幅と瞳の間隔を実測する。元の幅と複数案を並べ、採用理由を記録する。特定の比率を一律に採用しない。
4. 造形、表情、動きを別々に判定し、使ったモデルと設定を記録する。笑顔、走り、手振りを同じリグで再生し、複数の方向と元の画角で再確認する。判断は監督に残す。

## 出典と利用範囲

[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) の各素材は以下の作者に帰属する。原ファイルの展開と配置、Fab 提供の変換版の併用を行った。メッシュや画像そのものは改変していない。配布時は該当する作者・作品名・出典・ライセンスと変更の有無を引き継ぐ。

- Dori Mur — [Female body base](https://www.fab.com/listings/60ca248c-f02f-4866-b5f7-06a27682b7e2)
- EthanFromEngland — [BASE MALE BODY [MESHY]](https://www.fab.com/listings/c55ce22b-4f0b-440f-9e9f-f1e7746cc7bf)
- Pocolov Studio — [Hair 03](https://www.fab.com/listings/2257098d-b77c-4eef-9132-85f1454f0ae3)、[Hair 06](https://www.fab.com/listings/14c3cd52-02f9-4bfe-bb40-b5c3acb1f428)、[Hair 17](https://www.fab.com/listings/7f6f687d-bb13-40c6-8b69-64044ededc1d)（Hair 17 の作者は Thang）
- Gis-juskos-2 — [Anime hair](https://www.fab.com/listings/6efa4147-bb56-4ff8-9a71-fb176836479e)
- CGCOOL — [Hina 3D Anime Character Girl for Blender](https://www.fab.com/listings/d5d356ab-e99a-4681-a95b-12d8057db771)
- SculptEon — [Girl](https://www.fab.com/listings/0c52631a-fc08-4b2c-b19c-5c48f2af544e)
- ScarletJadeDream — [Maiden Moo(2021)](https://www.fab.com/listings/b1ec1260-ac77-40b1-bde1-707063d363ac)（原デザインは Rinotuna）
- Hawtor Studio — [Stylized Paladin](https://www.fab.com/listings/a3cea968-df2c-41bb-829a-6c0bfd295392)、[Stylized Dark Witch](https://www.fab.com/listings/d5d52109-d4e5-4c40-b751-bfc9a79c93aa)

次の素材は [Fab Standard License](https://www.fab.com/eula) の対象。単独の素材を再配布しない。原本は Git 管理外のローカル領域に置く。[Quixel Megascans の木箱](https://www.fab.com/listings/e1248ec6-9927-4a16-bf9f-b61017915662)、Alpen wolf の [Modern Female Character](https://www.fab.com/listings/468f4d31-a500-430d-b832-736cc9896aa2)、PolyOne Studio の [Anime Head](https://www.fab.com/listings/01cd3fd5-02c0-44ba-8aa5-c1addaa4286e) と [Ears](https://www.fab.com/listings/4f61007b-1b05-4e93-8b25-5a0884de7ea9)。

## キャラクター制作ゲートでの利用

[自動検査の入力と停止条件](../../docs/ProductionGates.md#character-design-and-construction)を参照。
`astrally --json docs japanimation --plan character-3d` の `character_standard.fab`
に選定した10点の計測値、出典、作者、ライセンスとファイルのハッシュが入る。
`construction_schema` に追加の設定画の形式を収録した。
Modernの実ファイルで唇、脚、腕のボーンを動かし、変形後の頂点と中立姿勢への復帰を調べるには、
上のBlenderコマンドのスクリプトを `examples/fab-assets/check_deformation.py` に変更する。
メモリ上の検査だけを行い、元ファイルを保存しない。

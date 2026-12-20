# Humanoitを使う3Dキャラクター制作ルート

Humanoitは任意の造形・リグ準備用ツール。最終の編集とリグ調整はAstrally側の同じBlenderマスターで行う。
外部モデルやネットサービスの自動実行はしない。上流エディターはCompanionが必要で、出力する素材の利用条件は
[LICENSES.md](https://github.com/azakhary/humanoit/blob/main/LICENSES.md)で別に確認する。

1. 承認済み設定画の正面・斜め・横・背面から、体格、顎、手の比率、髪の生え際と毛束、衣装の縫い目と長さを決める。
2. Humanoitで素体・顔・手を造形し、必要なら毛束や型紙を編集する。編集元の `.humanoit` は保持。最終体裁を確認したポーズなら **Rigged model**、再利用する中立姿勢とクリップなら **Animation rig** を選ぶ。[上流の書き出し案内](https://github.com/azakhary/humanoit#save-and-export)
3. 自己完結GLBをBlenderの未承認の複製に取り込む。実ファイルで寸法、骨、ウェイト、表情、材質、クリップの有無を確認。
   髪、衣装、表情が全形式で完全に移ると仮定しない。欠落があれば編集元で再出力するか、Blenderで個別に作り直す。
   手専用は既存の [`astrally humanoit`](HumanoitHands.md) を使い、指と手首の再オープン試験を行う。汎用のGLB取込と取り違えない。
4. Blenderのマスター上で、前髪・もみあげ・毛先、衣装、ピアスを独立させ、根元と遅れ、接触、遮蔽を確認。
   部品表でマスターと既存オブジェクトを選択し、未使用の視点・極端な表情・手の動きを含む動画を確認する。
   取込やファイル生成だけでは美術承認にしない。

## ビューポートと書き出しを別々に検収する

[上流のエディターガイド](https://github.com/azakhary/humanoit/blob/main/docs/editor.md#change-the-renderer)によると、Anime表示で描かれる顔と束状の髪はプレビュー表現で、メッシュ書き出しは元の頭部とジオメトリを使う。
Viewport PNGは見え方の参照用であり、編集できるモデルではない。
[書き出しの仕様](https://github.com/azakhary/humanoit/blob/main/docs/editor.md#save-rig-and-export)上、ポーズ付きGLBは衣装のフィットした形を保持するが、布のライブシミュレーションは引き継がない。クリップ付きのリグは別の出力経路になる。

初回は制作・利用を許可された全身モデル1体で、同じ画角・姿勢の標準表示とAnime表示、編集可能な `.humanoit`、
ポーズ付きGLBと中立姿勢＋選択した動作のGLBを保存する。編集マスターの検証用複製に取り込み、保存し直して開き、
顔・目と口・前髪と毛束・衣装の縫い目・指の握り・クリップの一動作を見比べる。引き継がない描画や挙動は
Astrally側の造形、シェーダー、リグまたはシミュレーションとして別に扱う。手専用の合成GLB試験ではこの検収の代わりにならない。

## 表情とリップシンクの指示を分ける

[モーション名称の例](https://x.com/ojigineko_tips/status/2132974054281986101)と
[静止画のリップシンク例](https://x.com/ojigineko_tips/status/2134121618905682226)から取り入れるのは、
「どの部位が、いつ、どの程度、何をきっかけに動くか」を名前で指定する方法。Museに生成を委譲する機能や、
Live2Dの画像変形器を取り込むものではない。[Live2D公式の標準パラメータ](https://docs.live2d.com/cubism-editor-manual/standard-parameter-list/)
を参考に、口形、感情、視線、まばたき、体の動き、揺れ物を別トラックとして持つ。

例えば子音の閉口・母音の保持は録音の時刻に合わせ、笑顔は別の表情として残す。首が動き始めたあとに前髪と毛先の反応が
来るようにし、イヤリングは別の支点から揺らす。時刻と部位を同じ編集可能な世界へ渡す。3Dリグか描き分けたセルで
動きを作り、元絵一枚を伸縮して口や首を表現しない。原画と実際のショットを合わせて人が確認する。
リンクの64項目の添付図版は入手できておらず、完全な64種の実装とは見なさない。

```json
{"version":"astrally.creation/1","parts":{
  "body":{"kind":"character","authoring":"humanoit"},
  "digits":{"kind":"rig","authoring":"humanoit-hands"},
  "talk":{"kind":"face","performance":"dialogue-cues"}
}}
```

`astrally --json create-3d parts.json --plan` は制作ルート、渡す形式、確認項目、演技の独立トラックを返す。
`-o` は事前にレビューしたBlenderマスター内の部品を使う。計画機能はHumanoitを起動せず、リップシンクを自動生成しない。

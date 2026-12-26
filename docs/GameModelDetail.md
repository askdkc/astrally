# ゲーム背景と小道具の細部を調べる

[game-model-detail の参照版](https://github.com/starwakelabs-sketch/game-model-detail/tree/bb7b777a93132b1c386cbc18ee8e62c457323e15)
で扱う14の課題を、Astrally の制作手順に合わせて整理した。検索と計画の取得は読み取り専用。
モデルや画像を自動解析したり、ファイルを書き換えたりする処理はない。

## 使い方

```sh
astrally docs astra --search "窓が平面に見える"
astrally --json docs astra --plan window-reveal game-model-detail
```

MCP では `astrally_plan(brief="窓が平面に見える", full=true)` で候補と出典を取得する。
対象を決めたら `astrally_plan(ids=["window-reveal","game-model-detail"])` で
部位の検査と共通の比較手順を取り出す。この一覧は `astrally_guide(name="game-model-detail")` で読める。

| 見た目の問題 | ID | 最初に確認する箇所 |
| --- | --- | --- |
| 街並みが単調 | street-profile | 通りの両端から見た棟線 |
| 窓が平面に見える | window-reveal | 斜めから見た枠とガラスの重なり |
| 屋根が薄い | roof-edge | 軒裏と端の瓦 |
| 城門の中が消える | arch-passage | アーチ下面と通行範囲 |
| 石畳が平ら | stone-road | 目地の底と歩行面 |
| 籠の編み目が不自然 | basket-weave | 一周した帯の継ぎ目 |
| 車輪が浮く | cart-contact | 左右の接地位置と支脚 |
| 樽のたがや綱が浮く | barrel-rope | 胴の断面と綱の支え |
| 日よけが硬い | awning-tension | 固定点とたるみ |
| 果物が整列している | fruit-stack | 上段を支える果実 |
| 素材がプラスチックに見える | edge-finish | 斜光での縁と平面 |
| 濡れた路面が一様に光る | wet-road | 排水経路と粗さ |
| 建物が突然現れる | lod-transition | 変化する距離と対象 ID |
| モデルの比較条件が揃わない | game-model-detail | カメラと変更した要素 |

## 依頼に合わせて使う

- **画像だけの場合**は画面上の位置と現象を特定し、考えられる原因と、仮説を区別できる追加の視点を書く。実寸や内部構造、実機性能は未確認とする。
- **作業指示を作る場合**は対象、維持する寸法や意匠、変更する箇所、確認する視点、期待する見え方を一つの指示にまとめる。例として「西側の窓一枚で開口幅を維持し、枠からガラスまでの奥行きを試す。壁沿いに移動して枠がガラスを隠す幅の変化を比較する」。
- **編集する場合**は承認済みの原画と版、単位、軸、対象 ID、生成元を確認する。[修正前の調査](3D-CREATION-WORKFLOW.md#モデリングの問題を調べる)を済ませ、複製した一例で予測を試す。既存の制作環境を維持する。新規の剛体部品は [Sculta](Sculta.md)、変形する布は Blender、材質は [surface](SurfaceProduction.md) を候補にする。輪郭、遮蔽、接触を変える箇所は形状で試す。

## 比較記録

変更前後の版と対象 ID、固定した条件、変更した変数、同じ時刻の画像、実測値と単位、
未検証項目を残す。形状だけを比べるときは同じ灰色の材質でも撮る。
保存版を開き直し、同じ生成元を使う全インスタンスと裏面、別のカット、既に合格した箇所まで再検査する。
[全体検査](WorldHarness.md#whole-model-inspection)と既存の原動画照合、独立レビュー、監督承認を維持する。

---
name: hair-dynamics
description: Astrally で毛根の固定、ガイドの伸び、風と減衰を調べる。
---

# 毛束の揺れと復元

無風時と風を加えた場合で最大伸びと毛根の変位を比較する。復元を強める前に時間刻みで変わる誤差を調べる。衣装接触には hair-cloth を使い、子の毛が個別に衝突判定されない点を接写で補う。

```sh
astrally surface motion simulate groom motion --frames 12 --substeps 10 --iterations 16 --rest-strength 0.85 --guides-only
astrally surface groom blender groom motion-blend --motion motion
```

原画で重力下の髪型が承認済みなら、[重力初期補償](../../../docs/FiberProduction.md#gravity-preload)を無風・風ありで比較する。
`--gravity-preload` は元のガイドを保存し、別の弾性静止形状を推定する。実際の頭部の球と衝突検査を指定し、画角に合う残差上限も指定すること。結果の目視審査は別途行う。

[実寸と入力形式](../../../docs/FiberProduction.md)と[共通の検証スクリプト](../../../examples/fiber/study.py)を参照する。

# Unreal Engine で作る、カメラの外でも動き続ける背景

飛行場、港、街など、視点を変えても位置関係と出来事が続く実写調の背景に使う。
[@YuukiM0rita の飛行場の例](https://x.com/YuukiM0rita/status/2133548265010278548)では、
作者が音付きのレンダーと UE 内のウォークスルーを紹介し、個々の造形の粗さを課題に挙げている。
以下は Astrally での実装案。投稿の内部構成は未確認。

## 制作依頼

```text
【場所、時刻、天候】を実寸で組み、【前景の遮蔽物】の奥で【動く物とその行動】が続く背景を作ってください。
【カメラ経路、レンズ、尺、正確な fps、解像度】と【維持する原画・形・色・音のきっかけ】を守ってください。
同じレベルを歩いて裏側を確認し、指定のカメラでも撮影してください。画面から外れて戻ったときに、
動く物が経過時間に応じた位置にいて、影・反射・音もその位置に合うことを示してください。
```

## 1　使う範囲を決める

- [CG制作の9工程](CG-Studio-Production.md)と[原画の確認](ImageBoard.md)を先に行う。
  既存のエンジン指定、画風、原動画の固定、監督の承認待ちを引き継ぐ。背景だけを UE で試す場合も
  人物・リグの正本と撮影用カメラを保つ。承認済みのプロジェクトは複製して試す。
- UE の版、端末、GPU、利用できる機能、対象の `.uproject`、レベルと依存素材を記録する。
  編集前に対象を読み取り、最も難しい区間で描画、保存、再読込、再生を試す。
  UE や必要なプラグインがなければ未検証と記す。無断で導入したり指定のエンジンを変更したりしない。
  ここで紹介する Astrally のコマンドは手順の取得と証拠の検査を行う。UE の編集と描画は別途エディタで行う。

## 2　歩いても成立するセットを組む

1. [実写調CGの共通手順](PhotorealWalkthrough.md#実写調cgの共通プロンプト)で実例と寸法の根拠を集める。
   原点、軸、単位、部品 ID と支点を対応付ける。既知の長さと非対称な目印で縮尺と左右を確認する。
   前景の柱、中景の車路、遠景の格納庫のように、横移動で重なりが変わる三つの距離を決める。
2. [部品ごとの制作工程](3D-CREATION-WORKFLOW.md)で作ったメッシュを再利用する。
   仮の箱や円柱を一覧にして、最接近時の輪郭に出る窓枠の厚み、車輪の接地、裏面や継ぎ目を造形する。
   単体の寄り、逆方向、全景で確認し、共有メッシュの修正後は全インスタンスを見直す。
3. 露出を固定し、直射光と空の光、間接光、反射、霧を順に比較する。
   対応する実機では [Lumen](https://dev.epicgames.com/documentation/en-us/unreal-engine/lumen-global-illumination-and-reflections-in-unreal-engine)
   の GI と反射を別々に試す。日陰の色移り、濡れた路面の粗さ、画面外の反射源、細線のちらつきを移動中に確認する。

## 3　背景の時計をカメラから独立させる

[Blueprint](https://dev.epicgames.com/documentation/en-us/unreal-engine/blueprints-visual-scripting-in-unreal-engine)
で経路、運行表、表示を分ける。車両ごとに ID、[Spline](https://dev.epicgames.com/documentation/en-us/unreal-engine/blueprint-spline-components-overview-in-unreal-engine)、
出発時刻、距離曲線、停止区間、初期位相を持たせる。交差点では先行車が通過してから後続車を出す。
灯火、影、音の開始と停止も同じ状態に結ぶ。

- 時刻は共通の開始フレームからの差を正確な fps で割る。歩行時は世界の時計、撮影時は Sequencer の
  時刻を同じ評価処理に渡す。カメラの切替、画面外への移動、読み込み直しで初期化しない。
- 時刻から累積走行距離を求め、経路上の距離から位置と向きを取得する。閉路では累積距離を経路長で割った余りを使う。
  開いた経路では始点と終点の間に制限する。経路はレベルに固定し、車両だけを移動させる。
  車輪の回転は累積距離を半径で割った角度（ラジアン）から求める。物理や群衆など履歴に依存するものは
  初期状態、乱数種、固定刻み、入力を記録し、再現できない場合は承認した動きをベイクして再生する。
- **最小試験**　24 fps、開始 0、直線を毎秒 200 cm で走る作業車を用意する。
  フレーム 24 で柱に隠し、48 で別のカメラに切り替え、72 で再び見せる。
  出発点からの距離は順に 200、400、600 cm。連続再生、72 への直接移動、保存後の再読込で
  同じ ID の位置と向きを照合する。違えば時刻の起点、二重更新、非表示時の停止を切り分ける。

この試験の Blueprint では次の順で値をつなぐ。経路は 600 cm より長く取り、時刻を変えても前のフレームに依存しないようにする。

```text
TimeSeconds = (Frame - StartFrame) * FpsDenominator / FpsNumerator   (浮動小数)
DistanceCm = Clamp(TimeSeconds * 200, 0, Get Spline Length)
Pose = Get Transform at Distance Along Spline(DistanceCm, World, Use Scale = false)
Vehicle → Set Actor Location and Rotation(Pose.Location, Pose.Rotation)
```

## 4　同じレベルで歩行と撮影を検査する

- 歩行版で経路を往復し、曲がり角、遮蔽物の裏、移動物とのすれ違い、遠景の切替、実測 fps を記録する。
  撮影版は Cine Camera の位置、センサー寸法、焦点距離、フォーカス、シャッター、露出、色変換と
  Sequencer のカット範囲を固定する。比較時は歩行版も同じカメラと時刻に合わせる。
- [Movie Render Queue](https://dev.epicgames.com/documentation/en-us/unreal-engine/movie-render-pipeline-in-unreal-engine)
  で短い試写を作る。[ウォームアップと時間サンプル](https://dev.epicgames.com/documentation/en-us/unreal-engine/cinematic-rendering-image-quality-settings-in-unreal-engine)
  を記録し、先頭やカット直後の残像、走行位置、音のずれを確認する。合成には色空間を記録した線形 EXR を使い、
  表示変換の二重適用を防ぐ。必要な[深度やマスク](https://dev.epicgames.com/documentation/en-us/unreal-engine/cinematic-render-passes-in-unreal-engine)
  を実機で確認し、既知の距離と輪郭で検証する。人物との前後関係、接地影、反射を合成後にも見直す。
- 同一カメラ・時刻のワイヤー、クレイ、ビューティーの PNG を `astrally docs studio --check PROOF.json`
  で照合する。`--captures` は Blender 専用。UE の実行証明や美術承認は別に残す。
  [カメラ移動の全区間](WorldHarness.md#camera-motion-and-depth)と隣接カットを音付きで再生し、
  不具合は共有レベル、素材、運行表に戻して直す。独立した静止画審査を通してから本番を描画する。
  レベル、依存素材、Blueprint、Level Sequence、描画設定、試写、未確認箇所を同じ版として引き継ぐ。

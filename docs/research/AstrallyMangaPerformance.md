# Astrally の拡大・彩色・作画支援をどこから改善するか

調査日 2026年12月21日（日本時間）｜対象 Astrally `1689b40` の作業ツリー｜[実測の再現手順と数値](AstrallyMangaMeasurements.md)

**最初の変更は、2倍拡大時の PNG 保存に既存の並列処理を使うこと。** 次に、配色案を何度も比較する工程に限り、ComfyUI のように入力の変わらない計算を再利用する。画質面では Anime2Sketch の線を原画間の対応付けに使う実験を優先する。投稿の20件に、Blender のレンダリングや物理計算を直接高速化できる根拠は見つからなかった。

|実装の順番|対象と参考にするもの|確認した効果・判断|規模の目安|
|---|---|---|---|
|1|拡大後の保存。Anime4K・Real-CUGAN との比較検討で発見した Astrally 内の改善|2倍 RGB 出力の全体時間を Metal で20.66%、CPU で21.77%短縮|小。保存分岐とテスト|
|2|再彩色。ComfyUI の部分再実行、style2paints のレイヤー分離|配色変更時に20.86%短縮。初回は23.41%増え、同じ線画で3回以上配色を変える場合が候補|小〜中。キャッシュ形式と失効条件|
|3|原画の追跡と色指定。Anime2Sketch と MangaNinja の対応点|線のずれと手直しの削減を検証。速度・品質とも未測定|中。補助データと比較試験|
|4|試写の2倍表示に Anime4K、劣化した静止画に Real-CUGAN|処理時間と画質を同一素材で比較してから選ぶ。両モデルの速度は未測定|中〜大。GPU 実装と画質検証|
|用途限定|字幕校正に manga-ocr、背景補完に LaMa|対象のカットだけで使う。制作全体の短縮率は未測定|中。独立した補助処理|

## 何を調べたか

ローカル Firecrawl（`127.0.0.1:3002`）で [元投稿](https://x.com/renproton/status/2134751117334732899) を直接取得できなかったため、同じサーバーで [X の埋め込み情報](https://publish.twitter.com/oembed?url=https%3A%2F%2Ftwitter.com%2Frenproton%2Fstatus%2F2134751117334732899) と [同じ投稿 ID の公開 JSON](https://api.fxtwitter.com/renproton/status/2134751117334732899) を取得した。投稿者・ID・本文冒頭を照合し、全文の番号付きリストと展開済み URL の両方で20件を確認した。[引用投稿](https://x.com/beamnxw/status/2132619201038680210) の [記事](https://x.com/i/article/2132597519318138880) に含まれる GitHub リンク4件も別枠で確認した。

24件すべての GitHub ページをローカル Firecrawl で取得し、README と主要候補のソースを確認した。対象は本文と引用記事に明示されたリンク。返信や各 README の下流の依存先は件数に含めていない。優先順位は、現行処理と重なる範囲、繰り返し頻度、出力を変えるリスク、Apple silicon 上での実装負担で決めた。スター数や他社 GPU での公開値は速度の根拠に使っていない。

## 1. 2倍拡大の待ち時間を減らす

[現行の Upscaler.run](../../src/astrally/production/upscale.py) は SR-LUT で縦横4倍の配列を作る。960×540 から 1920×1080 にする場合も、いったん 3840×2160 まで拡大した後に Lanczos で縮小する。4倍ちょうどの RGB は [並列 PNG ライター](../../src/astrally/production/upscale_png.py) を通るが、縮小後は Pillow で保存する。

同梱の [eyes-v1.png](../assets/eyes-v1.png) から作った RGB 入力で、現行の Metal 推論は2倍指定で 5.42 ms、4倍指定で 5.52 ms。読込から保存までの中央値はそれぞれ **81.45 ms と 21.04 ms** だった。別に工程単位で測ると、2倍指定時の縮小は 44.94 ms、保存は Pillow で 20.30 ms、既存の並列処理で 3.58 ms だった。

### 一時コピーで変えた箇所と結果

縮小後の ICC なし、不透明、非グレーの RGB にも `write_rgb(file, np.asarray(final))` を使った。モデル、補間、アルファ処理は現行どおり。以下は同じ実験内で現行と変更版を交互に実行した結果で、上の工程分析とは別計測。

|960×540 → 1920×1080|現行|保存のみ変更|短縮率|
|---|---:|---:|---:|
|CPU|73.958 ms|57.859 ms|21.77%|
|Metal|72.192 ms|57.278 ms|20.66%|

全試行で復号 RGB の SHA-256 は一致した。PNG のバイト列とファイルサイズは変わる。既存の素材やロックは置き換えず、新しい派生画像として記録する。小さい画像では並列化の準備時間が不利になる可能性がある。

**実装案**　[tests/test_upscale.py](../../tests/test_upscale.py) に2倍・3倍・端数倍率の RGB と、従来経路を維持する ICC、透過パレット、RGBA、L、LA、EXIF 回転の比較を追加する。小画像から4Kまでの実測で切替点を決める。保存先の上書き防止と書き込み後の確認を残す。次の改善対象は縮小。現行と同じ係数・境界・丸めを保った分離型 Lanczos を検証し、復号画素が一致しない実装は互換経路に入れない。

## 2. 配色変更で同じ距離変換を繰り返さない

[ComfyUI の入力署名](https://github.com/Comfy-Org/ComfyUI/blob/3c786618c44d24ee483cc5a5ca9f943e10a8ee3a/comfy_execution/caching.py) は上流の依存関係までたどって処理結果を再利用する。Astrally にはすでに [Assets.build](../../src/astrally/finish/storage.py) と [彩色の領域キャッシュ](../../src/astrally/finish/paint.py) がある。追加するのは **各画素の線色をどの領域が決めるかを表す `owners` 配列** だけでよい。

`paint.index()` は線画・隙間・領域 ID・種点・マスク・直前の領域結果から `labels` を作る。現在はこれを再利用できても、`colorize()` 内で `distanceTransformWithLabels` を再実行する。ここで使う最終ラベルには線の下の塗りが含まれるため、`index()` の途中で計算した距離変換をそのまま流用すると境界が変わりうる。

|960×540、動く境界と1画素の隙間を含む2領域、4枚合計|現行|独立した圧縮 NPZ に保存|差|
|---|---:|---:|---:|
|初回彩色|55.204 ms|68.130 ms|12.926 ms 増|
|配色のみ変更して再彩色|29.447 ms|23.306 ms|6.141 ms 減|

全試行で復号 RGBA と `colors.json` が一致した。追加キャッシュは4枚で17,696 B。中央値からの概算では、初回の増分を 1 回あたりの短縮量で割ると 2.10 回。**3回目の配色変更で累計が逆転する**。単純な検査画像なので、細かい髪、影、4K、多数の領域で再測定するまで常時有効にはしない。

**実装案**　配色比較を予定した処理でのみ生成する。`owners` のキーには領域ファイルの SHA-256、距離変換の仕様版、OpenCV 版を使う。読込時に形状と `uint16` を確認する。配色や影の変更でも [cel_paint.colorize](../../src/astrally/direct/cel_paint.py) と時間方向の色差検査は再実行する。線画・種点・マスクの変更、リセット、キャッシュ破損時は従来の依存関係から再計算する。[既存の再彩色テスト](../../tests/test_finish.py) に境界の同距離点、ID の入れ替え、欠損キャッシュを足す。初回の負担を下げる次案は、同一プロセスで複数案を処理し、1フレーム分の配列だけを共有する方法。

## 3. 線画と対応点を使って作画の手直しを減らす

ここからは未計測の実装案。元投稿が推す3件のうち、動画の作画で最初に試すのは Anime2Sketch。MangaNinjia は色指定、manga-image-translator は作品内の文字の検査に用途を絞る。

### Anime2Sketch を原画間の対応付けに使う

[推論スクリプト](https://github.com/Mukosame/Anime2Sketch/blob/47b520e02f478fa747031272fab7df7f4a072627/test.py) は CPU / CUDA を選び、[前処理](https://github.com/Mukosame/Anime2Sketch/blob/47b520e02f478fa747031272fab7df7f4a072627/data.py) は既定で RGB を正方形の512画素にする。アルファと縦横比の扱いが Astrally と異なる。Mac では CPU を比較基準とし、MPS 対応は実際にモデルを変換・照合してから判断する。

1. 原画単位で透明領域を明示的に処理し、縦横比を維持して余白を付ける。線の強さを表すグレー画像を元座標に戻し、余白・透明部を除外する。原画ハッシュ、モデル、前処理、座標変換を記録し、同じ原画で再利用する。
2. [sakuga_landmarks.locate](../../src/astrally/direct/sakuga_landmarks.py) の特徴点候補を線の近傍からも取る。追跡は元画像で行い、同一部品 ID・往復誤差・関節からの予測距離・シルエットの検査は維持する。[sakuga](../../src/astrally/direct/sakuga.py) と [continuous](../../src/astrally/direct/continuous.py) の順方向・逆方向を両方試す。線画像を完成セルへ重ねない。
3. 目、髪留め、交差する指、暗い服、再出現を含む区間で、現行、通常のエッジ抽出、学習線画を比較する。人が記録した対応点との距離の中央値・95パーセンタイル、別部品への誤対応、修正時間、初回と再実行の時間を測る。原画フレームは画素一致を必須とし、中間フレームはちらつきと線切れを再生確認する。特徴点の数だけでは判定しない。

### MangaNinja の対応点という発想を既存の塗り分けに生かす

リポジトリ名は MangaNinjia、論文名は MangaNinja。[推論部](https://github.com/ali-vilab/MangaNinjia/blob/6363c81aaedab0a435d18cba9209a7e842881ad7/inference/manganinjia_pipeline.py) は参照画像と対応点の誘導強度を別々に持つ。出力色の数値一致は保証されない。[LICENSE](https://github.com/ali-vilab/MangaNinjia/blob/6363c81aaedab0a435d18cba9209a7e842881ad7/LICENSE) は CC BY-NC 4.0。商用利用を想定する標準機能へのコード・重みの組み込みは保留する。

Astrally では既存の `Region.seeds` を活用する。参照側の領域 ID と対象側の点を組で記録し、[paint.index](../../src/astrally/finish/paint.py) が曖昧とした閉領域にのみ候補を示す。点が線上、画像外、別の所有者、複数領域の競合に当たる場合は確定しない。承認した種点から既存パレットで塗り、線・影・アルファを分離したまま保つ。比較指標は手入力点数、塗り漏れ、色 ID の入れ替わり、修正時間。自動提案が失敗しても既存のエラー検出を残す。

## 4. 画質が変わる拡大処理を比較する

|候補|最初に試す実装|見送る条件|
|---|---|---|
|[Anime4K の x2 M シェーダー](https://github.com/bloc97/Anime4K/blob/7684e9586f8dcc738af08a1cdceb024cc184f426/glsl/Upscale/Anime4K_Upscale_CNN_x2_M.glsl)|入力解像度で畳み込み、最後に Depth-to-Space で縦横2倍にする。まず不透明 RGB の試写専用で Metal に移し、テクスチャを再利用する。現行の4倍中間 RGB は約23.7 MiB、2倍の出力 RGB は約5.9 MiB。CNN の特徴マップは別途計測する。|描画・読戻し・保存を含む時間やピークメモリが改善しない、線幅や顔が変わる、移動中にちらつく。GLSL のアルファ演算を透過素材に適用しない。|
|[Real-CUGAN の UpCunet](https://github.com/bilibili/ailab/blob/2799af78ef105b414cc4b796c67c8511acdcdf6f/Real-CUGAN/upcunet_v3.py)|圧縮ノイズや網点のある静止画で倍率別モデルを試す。タイルごとの特徴量から全体の平均を集約する経路を保ち、全面処理と分割処理を比較する。最初は独立したローカル処理で出力を保存する。|細線、文字、網点の消失、タイル境界の段差、肌や影の色ずれが発生する。Apple GPU での互換性や重みの条件を確認できない。|

現行 SR-LUT、保存のみ改善した版、各候補を同じ元画像・出力寸法・使用機器で測る。縮小前の正解画像がある試料と実素材を分け、推論時間、全体時間、ピークメモリ、細線の欠落、ズーム時のちらつきを記録する。透明素材は白黒両背景でも点検する。既存の [拡大処理](../Upscale.md) を比較基準に残す。外部モデルを導入する場合は、コードと重みの出所・利用条件を別々に確認し、明示的なセットアップで版とハッシュを固定する。

## 5. 字幕校正と背景補完を必要なカットに限定する

- **文字の照合**　[manga-image-translator の工程分離](https://github.com/zyddnys/manga-image-translator/blob/d7ede06e605a52a8918929c13ae8b24a719ec3ba/manga_translator/manga_translator.py) と [manga-ocr の認識処理](https://github.com/kha-white/manga-ocr/blob/c333b5d36e88d539d6b040b4c4cf90ad5ecd4f69/manga_ocr/ocr.py) を参考にする。既存の [Title](../../src/astrally/finish/timeline.py) が持つ本文・ルビ・縦書き・位置・時刻を使い、焼き込み済み文字の領域を切り出す。位置が不明な素材のみ検出器を追加する。manga-ocr は MPS 分岐があるが、空白・三点リーダー・数字などを正規化する。原文、OCR 結果、比較用の正規化結果を分け、欠字や誤検知を報告する。タイミングは既存の [字幕検査](../../src/astrally/finish/delivery.py) で確認する。縦書き・ルビ別の文字誤り率と見逃し率で判定し、自動修正や外部翻訳にはつながない。
- **背景の欠損補完**　[clean_plate](../../src/astrally/finish/crop.py) には位置合わせ済み背景を指定でき、省略時は OpenCV の Navier–Stokes 法で補完する。大きな欠損で現行法が崩れる場合のみ LaMa を試す。候補を別ファイルに保存し、[protected_patch](../../src/astrally/finish/local_patch.py) の許可領域と保護領域を守って比較する。補完画像の由来を記録し、実測した背景とは区別する。正解がある背景に人工的な穴を開け、穴の内部・境界・保護領域の差を別々に測る。前フレームの補完を次の入力にしない。

これらの案は [保護されたセルの仕上げ](../../src/astrally/finish/cel_guard.py) の制限を変えない。試写、補助データ、承認済み素材の保存先を分け、自動処理の結果はレビュー待ちにする。

## 6. 全リンクの調査結果

番号1〜20は投稿順。ライセンス欄は調査時の GitHub 表示またはリンク先のライセンスファイルに基づく。学習データ、重み、追加モデル、外部サービスの利用条件は含まない。Astrally は [MIT](../../LICENSE) で公開されている。今回の試作に他リポジトリのコードやモデルは含めていない。

|番号|GitHub|確認内容|Astrally での判断|コードのライセンス表示|
|---:|---|---|---|---|
|1|[style2paints](https://github.com/lllyasviel/style2paints)|V4 の下塗り・陰影の分離|既存の fill・ink・shades と重なる。色指定だけを変える試験に活用。|Apache-2.0|
|2|[ControlNet](https://github.com/lllyasviel/ControlNet)|輪郭・深度・姿勢による拡散生成の制御|絵コンテの候補生成に限定。3D 投影やカメラの整合は既存の世界で検査。|Apache-2.0|
|3|[Anime2Sketch](https://github.com/Mukosame/Anime2Sketch)|イラストから線画を抽出|原画の特徴点候補を補う。追跡の品質改善を優先検証。|MIT|
|4|[MangaNinjia](https://github.com/ali-vilab/MangaNinjia)|参照画像と点の組による彩色誘導|対応点を種点として扱う独自案。直接導入は保留。|[CC BY-NC 4.0](https://github.com/ali-vilab/MangaNinjia/blob/6363c81aaedab0a435d18cba9209a7e842881ad7/LICENSE)|
|5|[Paints-UNDO](https://github.com/lllyasviel/Paints-UNDO)|完成画像から描画過程を推定|実際の編集履歴は復元できない。原画の履歴管理や中割りには使わない。|Apache-2.0|
|6|[StoryDiffusion](https://github.com/HVision-NKU/StoryDiffusion)|複数画像で自己注意を共有して人物の一貫性を高める|絵コンテ候補向け。衣装や顔の実測形状、時間方向の一致を保証できない。|Apache-2.0|
|7|[DiffSensei](https://github.com/jianzongwu/DiffSensei)|白黒のコマ生成。[人物とセリフの矩形を指定](https://github.com/jianzongwu/DiffSensei/blob/main/scripts/demo/gradio.py)|字幕が顔を隠す箇所の事前検査に矩形情報を利用。ページ全体の自動生成は前提にしない。|未確認|
|8|[PhotoMaker](https://github.com/TencentARC/PhotoMaker)|複数の人物画像から ID 埋め込みを作る|実写系の人物案に用途が限られる。アニメの多視点設定画やモデル検査への採用は保留。|[Apache-2.0、第三者分は別](https://github.com/TencentARC/PhotoMaker/blob/main/LICENSE)|
|9|[ComfyUI](https://github.com/Comfy-Org/ComfyUI)|依存関係に応じたグラフの部分再実行|領域から線の所有者を求める処理を独立させる。既存の Assets を使用。|GPL-3.0|
|10|[MyPaint](https://github.com/mypaint/mypaint)|レイヤー、グループ、ブラシによる編集|修正者向けに同じ原点・寸法の線画とマスクを出力。再取込時にずれを検出。|GPL-2.0|
|11|[manga-image-translator](https://github.com/zyddnys/manga-image-translator)|検出、OCR、翻訳、補完、組版の分割|文字の検査だけ切り出す。台本と位置が既知なら検出・翻訳・消去を省ける。|GPL-3.0|
|12|[BallonsTranslator](https://github.com/dmMaze/BallonsTranslator)|文字枠の編集、マスク修正、用語表|OCR 修正画面で人名・固有語と枠位置を確認。翻訳案件がある場合に検討。|GPL-3.0|
|13|[comic-translate](https://github.com/ogkalu2/comic-translate)|吹き出し検出と言語別 OCR、領域への再配置|多言語化する場合の分岐設計を参考にする。日本語の検査では下記と重複。|Apache-2.0|
|14|[manga-ocr](https://github.com/kha-white/manga-ocr)|日本語の縦横書き・ルビを含む画像認識|焼き込み後の字幕を台本と照合。映像全体の一括 OCR は避ける。|Apache-2.0|
|15|[LaMa](https://github.com/advimman/lama)|フーリエ畳み込みで大きなマスクを補完|背景のみの正解素材がない場合の修復候補。時間方向の安定性は別途検査。|[Apache-2.0](https://github.com/advimman/lama/blob/main/LICENSE)|
|16|[Anime4K](https://github.com/bloc97/Anime4K)|アニメ向けのリアルタイム拡大・ノイズ除去|2倍試写に限定して Metal 化を評価。実測済みの保存改善とは別案。|MIT|
|17|[bilibili/ailab](https://github.com/bilibili/ailab)|[Real-CUGAN](https://github.com/bilibili/ailab/tree/main/Real-CUGAN) の2・3・4倍モデルとタイル処理|劣化した静止画向け。SR-LUT との同条件比較が必要。|[サブディレクトリは MIT](https://github.com/bilibili/ailab/blob/2799af78ef105b414cc4b796c67c8511acdcdf6f/Real-CUGAN/LICENSE)|
|18|[Mihon](https://github.com/mihonapp/mihon)|Android の漫画閲覧とローカル読書|漫画納品時の端末確認用。映像の処理速度に直接寄与しない。|Apache-2.0|
|19|[Kavita](https://github.com/Kareadita/Kavita)|CBZ、画像、電子書籍の配信|大量の設定画を閲覧する需要があれば別サービスとして検討。|GPL-3.0|
|20|[Komga](https://github.com/gotson/komga)|漫画ライブラリの API と OPDS 配信|閲覧連携に限定。既存のテイク検証や承認記録は置き換えない。|MIT|

### 引用記事に含まれる開発用の4件

|番号|GitHub|確認内容|Astrally での判断|コードのライセンス表示|
|---:|---|---|---|---|
|21|[playwright-mcp](https://github.com/microsoft/playwright-mcp)|ブラウザ操作とアクセシビリティ情報の取得|[Three.js 試写](../../src/astrally/direct/preview.py) の操作回帰試験に利用可能。描画結果は画像でも検査する。|Apache-2.0|
|22|[agents.md](https://github.com/agentsmd/agents.md)|コーディングエージェントの作業指示|Astrally は導入済み。再現コマンドの所在を明記する程度で十分。|MIT|
|23|[openai/codex](https://github.com/openai/codex)|ローカルで動くコーディングエージェント|比較試験や検証結果の整理に使用。レンダラーの実行時依存にはしない。|Apache-2.0|
|24|[openai/skills](https://github.com/openai/skills)|スキルのカタログ|調査時の README で非推奨。新たな依存先にせず、既存のプロジェクト内手順を使う。|スキルごと|

## 7. 実装時の判定手順

1. 最初の変更を PNG 保存だけに絞り、[現行ベンチマーク](../../tools/benchmark_upscale.py) に2倍出力の条件を追加する。現行と候補を交互に走らせ、計時とは別に全出力を再読込する。画像単位で寸法、復号画素、色プロファイルとアルファを比較する。
2. 彩色は別の変更にする。1回限りの処理と、同じ線画で1・3・10回色を変えた場合を分け、キャッシュ作成を含む累計時間、容量、ヒット数、全フレームの色差記録を比較する。初回処理のみの案件には追加費用を負わせない。
3. 線画抽出と拡大モデルは別々に試す。対象のカット、比較時刻、解像度、フレームレート、原画を固定する。元動画に合わせる案件では従来の全フレーム比較を維持する。計算時間の短縮と、作画担当者による修正時間の短縮を別々に報告する。

今回の数値は Apple M6、32 GiB の1台と限定した入力によるもの。外部モデル同士の優劣、長編での効果、4K でのメモリ使用量、作品の画質は未検証。測定値を制作全体に外挿しない。

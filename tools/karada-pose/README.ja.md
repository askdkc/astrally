# Karada Pose

ブラウザで3Dの人物にポーズを付け、絵、棒人間、ポーズのデータとして保存できます。
**商用を含めて自由に使えます。クレジットの表記はいりません。**（[English](README.md)）

**[ブラウザで試す](https://hanageruge.github.io/karada-pose/)**　スマホでもPCでも、インストール不要です。

作った人：[@hanageruge](https://x.com/hanageruge)。ブラウザで学べる3D人体解剖「[JINTAI 3D](https://jintai3d.com/)」も作っています。

![ポーズの一覧と人物](docs/screen.png)

## 自分のPCで動かす

[Node.js](https://nodejs.org) 22.15以上が必要です。ほかに入れるものはありません。

```
npm start
```

http://localhost:8080 を開きます。このフォルダを配信できる別のWebサーバーでも動きます。

## 入っているもの

- **ポーズ1,972個**（日本語と英語の名前つき）：日常の動作、スポーツ、ダンス、身ぶり、運動
- **男女の体**と、それぞれの骨格
- **動作モデル**：関節のふつうの範囲、一緒に動く肩甲骨と背骨、床から離れない足、骨や手足のめり込み防止
- **簡素な画面**：PCとスマホ、日本語と英語

どの順番で計算し、どこまでが測定値でどこからが推定かは、**[動きのしくみ](docs/how-it-works.ja.md)** で説明しています。

画面は自由に作り替えられます。動作モデルは、この画面がなくても使えます。使い方の例は[英語版](README.md#use-the-model-in-your-own-page)にあります。

## 知っておいてほしいこと

- 姿勢と形は、絵やデザインのための推定です。医療の測定値ではありません。
- ラケット、椅子、相手などは描かれません。必要なポーズには、一覧にそう書いてあります。
- 肩は改良の途中です。腕を上げきった時や胸の前へ深く引いた時に、皮膚にしわが出ることがあります。
- 両手で道具を握る形や、手を体に添える形では、指が少し重なることがあります。

## なぜ、無料なのか。

Karada Poseを作れたのは、3Dモデルを自由に使える形で公開してくれた人たちのおかげです。

その恩恵を、次の誰かへ。

手首を動かすとひじや肩が連動する仕組みも、ここで作ったポーズも、公開しています。

**自由に使って、自由に作る。**

## 使用条件

Karada Poseの骨格モデルは、Blender StudioのPaul Kotelevets氏が手がけた「Skeleton - Realistic」です。「[Human Base Meshes](https://www.blender.org/download/demo-files/)」に収録され、[CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/deed.ja) で公開されています。

CC0は、権利者が法律で認められる限り著作権などを放棄するという宣言です。この骨格は自由に改変でき、商用にも使えます。クレジットの表記は不要です。

- この企画で作ったコードとポーズは [CC0 1.0](LICENSE) です。MakeHumanの人体モデルや外部のポーズ素材もCC0です。[素材と出典の一覧](data/sources.json)で確認できます。
- 同梱の [Three.js](https://threejs.org) とOrbitControlsはMITライセンスです。これらを再配布するときは [著作権表示と許諾文](vendor/three-LICENSE.txt) を残してください。作った画像への表示は不要です。
- [JINTAI 3D](https://jintai3d.com/) の骨格は別の素材です。そちらを利用する際はクレジット表記が必要です。

## 作った人

体の動きが目で見てわかる道具を作っています。

- **[JINTAI 3D](https://jintai3d.com/)**：筋肉をはがして、奥の骨や神経、動きのしくみまで見られる3D人体解剖です。ブラウザで、無料、登録なしで使えます。
- **作者のX**：[@hanageruge](https://x.com/hanageruge)（開発の話など）
- **JINTAI 3D**：[X](https://x.com/jintai3d) · [Instagram](https://www.instagram.com/jintai3d/) · [YouTube](https://www.youtube.com/@jintai3d) · [TikTok](https://www.tiktok.com/@jintai3d) · [Threads](https://www.threads.com/@jintai3d)

Karada Poseにクレジットの表記はいりません。何か作ったら **#KaradaPose** を付けて投稿してもらえると、見に行きます。気に入ったら、このリポジトリにスターをお願いします。

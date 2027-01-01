# JAPANIMATION アニメ演出プロンプト

監督のカット指示から、Kling 4.5 Preview 向けのプロンプト案をローカルで作る。
既存の `astrally.director-brief/1` に `video_prompt` を指定すると、分担票に `video_prompt` の結果が加わる。
CLI と MCP は同じ Lispect の演出ルールを使う。Apple silicon では事前に証明済みの
同梱実行ファイルを使い、ほかの環境では Lispect と Z3 でコンパイルする。

```sh
astrally --json docs japanimation --director-brief BRIEF.json
```

MCP は `astrally_japanimation` の `director_brief` に同じ JSON オブジェクトを渡す。

## 演出を入力する

観客に見せたい変化を `observable` に書き、必要なビートに視点、決定的な原画、音、効果、次の画面へ持ち越す状態を添える。
接触や受け渡しは前後のポーズに加え、関係が変わる瞬間を指定する。
カメラには何をいつ見せるか、効果には発生箇所と画面に残る変化を記す。
通常のつなぎは簡潔にし、観客が結果を読み取る時間を要所に残す。
局部修正では元のブリーフにある `protect`、切り替え時刻、参照の版を確認し、許可された変更を反映する。

```json
{
  "version": "astrally.director-brief/1",
  "shot": "STOP-01",
  "reference_revision": "storyboard-r01",
  "story_intent": "発車の合図に先に気づいた子の目を追う",
  "transfer_stage": "observe",
  "interval": ["10", "14"],
  "protect": ["赤い傘と停留所の看板"],
  "change": ["振り向くタイミング"],
  "beats": [
    {
      "interval": ["10", "11.5"],
      "intent": "合図を聞く",
      "observable": "赤い傘を持つ子の視線が画面右へ動く",
      "direction": {
        "camera": "腰の高さから傘と看板を一緒に捉える",
        "sound": "画面右から発車ベルが一度鳴る"
      }
    },
    {
      "interval": ["11.5", "14"],
      "intent": "出発を見送る",
      "observable": "肩が遅れて右を向き、傘の奥を車両が横切る",
      "direction": {
        "key_pose": "視線が先に止まり、肩と傘だけが回り切る一枚",
        "continuity": "看板は同じ位置に残る"
      }
    }
  ],
  "video_prompt": {
    "format": "one-take",
    "style": "手描きの鉛筆線と薄い水彩",
    "cast": "黄色い長靴の子と赤い傘",
    "space": "雨上がりの停留所。看板は子の左後方",
    "lighting": "曇り空の拡散光",
    "motion": "視線、肩、傘の順に向きが変わる",
    "effects": "車両が通る間だけ水たまりに窓の色が流れる",
    "aspect_ratio": "16:9",
    "locked_frame": true,
    "sound_driven": true
  }
}
```

`format` 省略時は `status: choose_format` と推奨、七つの選択肢が返る。書式名か番号を指定して再実行する。
書式選定を任せる場合は `format: auto`。観客の体験に合わせた推奨が必要なら `emphasis` に書式名を指定できる。

| 番号 | `format` | 出力 |
| --- | --- | --- |
| 1 | `timed` | 九段構成と実際の `CUT` 番号・時刻 |
| 2 | `story` | 時刻付きの出来事と画面の変化 |
| 3 | `minimal`（`bomb` も可） | 一段の短い本文 |
| 4 | `causal` | 作用と結果を前に出す本文 |
| 5 | `audio-driven` | 音のきっかけを反応の前に置く本文 |
| 6 | `one-take` | 全尺をつなぐ撮影指示 |
| 7 | `json` | 画風・人物・空間・動き・時刻・音の構造化データ |

本文は `video_prompt.prompt`。製作設定の画幅、対象モデル、参照 ID は結果の各フィールドから参照できる。
書式確定後は `style`、`cast`、`space` が必須。`timed` では `lighting`、`motion`、`effects` も指定する。
ビート内の `direction` には `camera`、`key_pose`、`effects`、`sound`、`continuity` と `cut_before` を指定できる。
最初のビートが第1カットを開く。二つ目以降の `cut_before: true` が実際の切り替えを表す。
尺は 3〜45 秒。ブリーフの絶対秒を起点ゼロに直し、ビートを空白や重複なくつなぐ。
時刻は小数または分数の秒文字列を受け付ける。本文では有限小数にできる値を小数、それ以外を分数で表す。

`continuous: true` は他の書式にもワンカットを指定する。`locked_frame: true` では構図も固定する。
`sound_policy` は `natural`（既定の BGM なし）、`silent`、`music`。`sound_driven: true` と `audio-driven` は時刻付きの音キューが必要。

## 参照素材

| `input.mode` | 指定する内容 |
| --- | --- |
| `text`（既定） | 本文から場面を起こす |
| `first` | `input.first` に `{ "ref": "ASSET_ID", "state": "画面の初状態" }` |
| `pair` | `input.first` と `input.last` にそれぞれ参照 ID と状態 |
| `planned-first` | `input.first` に `state` を指定し、別欄の初フレーム案も出す |

`first` と `pair` で実際の初フレームが番号付き参照パネルの場合は、`input.grid` に各番号の役割を順番に指定する。
本文に 0 秒で参照パネルから全画面へ切り替える指示が加わる。
`planned-first` の初フレーム案は既定で画面記述。`first_frame_tool: midjourney-v9` で画幅と v9 のパラメーターを付ける。

## 原稿の確認と引き継ぎ

Lispect が尺、時間の連続性、指定カットとワンカットの整合、無音と音キューの矛盾を検査する。
16,000 トークンの判定にはローカル推定値を使う。
`ready_for_review` の原稿は、実画像での参照状態、物の所在と接点、画面内の連続性、音の位置を監督が確認する。
画像の照合、文章からの演出矛盾の判定、Kling や Midjourney への送信は別工程。
本番への引き継ぎには通常の絵コンテ承認、編集可能な制作データ、作画と撮影の検査、最終試写を使う。

七書式、入力経路、要所の原画と音の扱いは、南鸢（nuyoah）の公開版を参照して Astrally 向けに実装した。
[kling45-anime-director](https://github.com/nuyoah-ai-works/kling45-anime-director)

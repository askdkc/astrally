# Muse映像の動作検査と局所修正

Museの演技・原画・カメラ・音声を元版として保持する。髪と口は別件として扱い、
検出結果から変更部位と時刻を限定した監督票を作る。画像のワープ、画像の伸縮、
コマ補間による隠蔽は修正手段にしない。本機能は既存の
`motion-trace`（頭部の2点による平行移動・回転・一様拡大の正規化）と
`director-brief` を再利用する。Museの動画生成やアップロードは行わない。

[Motion Inspector](Motion.md) でも同じ種点と観測値を使用できる。
カメラ移動を除いた部位別の更新頻度、意図した止め、手と小道具のずれを検査する。
MCP では `astrally_guide(name="motion")` を参照。

## 1. 観測する

```sh
astrally docs japanimation --muse-track shot.mp4 seeds.json > observations.json
astrally docs japanimation --muse-motion review.json observations.json > review-result.json
```

追跡にはFFmpeg / FFprobe、OpenCV、NumPyを使う。表示順に全コマをデコードし、
PTSは最初の表示時刻からの正確な有理数で残す。音声が別オフセットで始まる場合は
音声側の基準を映像のPTSへ合わせてから検査票に記入する。
種点には自動判別でなく、切り替わる視点ごとに監督・検査担当が確認した座標を使う。
前髪・横髪・後ろ髪の各毛束はそれぞれ根元・中間・毛先の3点。口は上唇・下唇・左右口角。
基準点は鼻・目尻などの演技に引かれにくい点を選び、瞳孔や可動まぶたは避ける。

`seeds.json` の例（SHA-256、位置・サイズ、カット位置は素材に合わせる）:

```json
{
  "version": "astrally.muse-track/1",
  "source_sha256": "<shot.mp4のSHA-256>",
  "decoded_size": [960, 540],
  "cut_ordinals": [],
  "anchors": ["nose", "outer_eye"],
  "marks": ["rear_root", "rear_mid", "rear_tip"],
  "keys": [
    {"ordinal": 0, "points": {
      "nose": [510, 220], "outer_eye": [560, 190],
      "rear_root": [708, 183], "rear_mid": [787, 250], "rear_tip": [815, 301]
    }},
    {"ordinal": 12, "points": {"rear_tip": null}},
    {"ordinal": 23, "points": {"rear_tip": [809, 302]}}
  ]
}
```

座標はレビュー画像（アスペクト比を保ち、最大辺960px）の画素。カット時に追跡を
リセットする。往復Lucas–Kanadeと最終シードの見た目との比較を通らない点は
`null`。同じ種類に見える近傍の点を自動で代用しない。大きい表情変化、横顔、
遮蔽後は別キーを記入する。点の意味を識別するAIではなく、素材に追跡し直せる目印が
なければ、人手または3Dパスから得た同じ形式の観測値を使う。

## 2. 演出と比較する

[検査票例](../examples/muse-motion/review.json)に示す通り、部位別に計測する
連続コマ範囲（両端を含む）を指定する。実映像は `source_sha256`、`end_pts`、
`cut_ordinals` を追跡結果と一致させる。テストや外部の手動観測では、
`docs studio --motion-trace` と同じ配列形式も使用可（素材との結び付きは呼び出し側の責任）。
頭部を追跡できないコマは `anchors: null` とし、コマ自体は飛ばさない。
カットをまたいだ検査、欠コマ、許容間隔を超えたPTS、観測点の欠測を
「正常」や「静止」にしない。観測できなかったコマを報告する。

- **髪**: 根元に対する中間と毛先の変位を別に測る。風、頭部の動きなどの演出上の
  根拠を明記した区間だけ静止候補を探す。パン・ズームだけでは動作を要求しない。
  根元の漂いと投影長の変化も検査の手がかりにするが、顔の向きでも投影長は変わるので
  「毛束が実際に伸びた」と断定しない。停止画、固定髪、隠れた毛束は区間を分ける。
- **口**: 上下唇の距離を口幅で割り、開・閉2つのしきい値で開口イベントを数える。
  監督の固定した発話時刻・口形ガイドと照らし、余分な開閉、静止、欠落、早い・遅いを
  区別する。ガイドがなければ保留。BGMや音量を母音の代わりに使わない。
  日本語5母音や閉唇子音のキューは元の台詞から編集者が確認し、必要な開口の時刻と
  同期許容を指定する。音素の自動抽出、話者分離、歌唱同期、母音そのものの
  自動見分けは未実装。タイミングが合っても口形や演技が合うとは限らない。
- 既定のしきい値は試作用。正しい芝居の比較素材を使って部位ごとに校正する。
  `no_flag` は指定した条件で候補が出なかったことだけを表す。

## 3. 修正候補と独立検査

各候補の `repair.brief` は既存の `--director-brief` に渡せる。
髪は二次動作、口は芝居担当へ。正常な口・非話者・表情・顔の輪郭、
カメラ・衣装・声・音楽を保護項目として明記する。髪の根元は頭皮に固定し、
前髪・横髪・後ろ髪で別の遅れと減衰を持たせる。
既存の髪・布の物理機能は位置と遮蔽のガイドに使い、見える原画は描くか、
承認済みの編集可能な3D部品を再レンダーする。ラスタ写真への物理ワープではない。
Museで局所編集できるかは実際の契約と出力を確認し、対応しなければ別作画を選ぶ。
この機能で物理ソルバーが自動起動するわけではない。

元版・候補のPTSと画角を固定し、旧・新の毛束領域の和を許可したフェザー範囲に
収める。新しく露出する背面・顔は素材から描き起こす。
`astrally.finish.local_patch.protected_patch` は既存フェザー合成を使い、
許可範囲外・保護マスク内の画素をエンコード前に必ず元に戻す。
原画の意味やマスクの妥当性を自動保証する処理ではない。
全コマで切り口・残像・遮蔽、元の音声と編集時刻、変更対象外の保持を確認する。
修正担当とは別の視点で実際の再生映像を確認し、監督の承認がない限り完了にしない。

## ローカル再現

```sh
python examples/muse-motion/make_observations.py > /tmp/muse-example-observations.json
astrally docs japanimation --muse-motion examples/muse-motion/review.json \
  /tmp/muse-example-observations.json > /tmp/muse-example-report.json
python -m pytest -q tests/test_muse_motion.py tests/test_art_direction_motion.py \
  tests/test_director_packet.py tests/test_local_patch.py
```

合成例は横移動・回転・ズームに追従するだけの髪と、2回の開口予定に対し5回開閉
する口を独立して検出する。合成例はSkyChimeの目視判定や修正後品質の証拠ではない。

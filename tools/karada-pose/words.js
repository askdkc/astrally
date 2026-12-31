// Every word on the screen, in both languages. `parts` and `turns` go with HANDLES and controls() in model/figure.js.
export const WORDS = {
  en: {
    other: '日本語', undo: 'Undo', redo: 'Redo', flip: 'Mirror', reset: 'Stand', poses: 'Poses', adjust: 'Adjust', save: 'Save',
    stage: 'Figure. Drag a point to move the body, drag beside it to turn the view.', search: 'Search poses', grip: 'Panel height', category: 'Category', kind: 'Kind', all: 'All poses', every: 'All kinds',
    count: n => `${n} poses`, none: 'No pose found. Try another word.', missing: t => t ? `Not shown: ${t}` : 'Props are not shown',
    woman: 'Woman', man: 'Man', doll: 'Body', bones: 'Skeleton', limits: 'Keep joints within their normal range', part: 'Body part', choose: 'Choose a part',
    hint: 'You can also drag the points on the figure. The orange one, at the pelvis, moves the whole body.', white: 'White background', png: 'Save picture (PNG)', stick: 'Save stick figure (PNG)', json: 'Save pose file (JSON)', open: 'Open pose file',
    free: 'Pictures and poses are free to use for any purpose, also commercially. No credit is needed.', estimate: 'Poses and shapes are estimates for drawing and design, not medical measurements.',
    maker: 'Made by', more: 'Anatomy in 3D, by the same maker:',
    loading: 'Loading the figure', failed: 'Could not load. Check the connection and reload the page.', noGL: 'This browser cannot show 3D (WebGL is off).', badFile: 'This is not a pose file from this app.', stop: t => `${t}: end of range`,
    parts: { head: 'Head', chest: 'Trunk', pelvis: 'Pelvis', shoulder: 'shoulder', elbow: 'elbow', hand: 'hand', hip: 'hip', knee: 'knee', foot: 'foot' }, side: (s, t) => (s === 'L' ? 'Left ' : 'Right ') + t,
    tops: { daily: 'Daily life', sports: 'Sports', dance: 'Dance', poses: 'Poses', exercise: 'Exercise' },
    cats: { gesture: 'Feelings and gestures', basic: 'Basic positions', action: 'Action', strength: 'Strength training', stretch: 'Stretching', yoga: 'Yoga and Pilates' },
    turns: { nod: 'Nod', turn: 'Turn', tilt: 'Tilt sideways', bow: 'Bow from hips and back', bend: 'Bend', tip: 'Tip forwards', face: 'Facing', forward: 'Raise forwards', out: 'Raise sideways', rotate: 'Rotate outwards', across: 'Swing to the front', shrug: 'Shrug', reach: 'Reach forwards', palm: 'Turn palm', side: 'Towards little finger', grip: 'Close hand', point: 'Point toes', sole: 'Tilt sole outwards', toes: 'Lift toes' }
  },
  ja: {
    other: 'English', undo: '戻す', redo: 'やり直す', flip: '左右反転', reset: '直立', poses: 'ポーズ', adjust: '調整', save: '保存',
    stage: '人物。点をつかむと体が動き、それ以外の場所をなぞると向きが変わります。', search: 'ポーズをさがす', grip: '操作画面の高さ', category: '分類', kind: '種類', all: 'すべてのポーズ', every: 'すべての種類',
    count: n => `${n}件`, none: '見つかりませんでした。別の言葉でさがしてください。', missing: t => t ? `${t}は出ません` : '道具は出ません',
    woman: '女性', man: '男性', doll: '体', bones: '骨格', limits: '関節をふつうの範囲に保つ', part: '動かす場所', choose: '場所を選ぶ',
    hint: '人物の点をつかんでも動かせます。オレンジの点（骨盤）は、体ごと動かします。', white: '背景を白にする', png: '絵を保存（PNG）', stick: '棒人間を保存（PNG）', json: 'ポーズを保存（JSON）', open: '保存したポーズを開く',
    free: '絵もポーズも、商用を含めて自由に使えます。クレジットの表記はいりません。', estimate: '姿勢と形は、絵やデザインのための推定です。医療の測定値ではありません。',
    maker: '作った人：', more: '同じ作者の3D人体解剖：',
    loading: '人物を読み込んでいます', failed: '読み込めませんでした。通信を確かめて、開き直してください。', noGL: 'このブラウザでは3Dを表示できません（WebGLが無効です）。', badFile: 'このアプリで保存したポーズではありません。', stop: t => `${t}はここまで`,
    parts: { head: '頭', chest: '胴体', pelvis: '骨盤', shoulder: '肩', elbow: 'ひじ', hand: '手', hip: '股関節', knee: 'ひざ', foot: '足' }, side: (s, t) => (s === 'L' ? '左の' : '右の') + t,
    tops: { daily: '日常の動作', sports: 'スポーツ', dance: 'ダンス', poses: 'ポーズ', exercise: '運動' },
    cats: { gesture: '気持ち・身ぶり', basic: '基本の姿勢', action: 'アクション', strength: '筋トレ', stretch: 'ストレッチ', yoga: 'ヨガ・ピラティス' },
    turns: { nod: 'うなずく', turn: '左右へ回す', tilt: '横にかたむける', bow: 'おじぎ', bend: '曲げる', tip: '前に倒す', face: '体の向き', forward: '前に上げる', out: '横に上げる', rotate: '外へ回す', across: '水平に前へ', shrug: 'すくめる', reach: '前に出す', palm: '手のひらの向き', side: '小指側へ', grip: '指をにぎる', point: 'つま先を下げる', sole: '足裏を外へ', toes: '指を反らす' }
  }
}

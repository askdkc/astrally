import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import './three.mjs'
const { Figure, HANDLES } = await import('../model/figure.js')
const { readFrame } = await import('../model/frame.js')
const { WORDS } = await import('../words.js')
const { Vector3 } = await import('three')
const json = f => JSON.parse(fs.readFileSync(new URL('../data/' + f, import.meta.url)))
const people = Object.fromEntries(await Promise.all(['woman', 'man'].map(async who => [who, await Figure.load(who, json)])))
const { poses } = json('poses.json'), sources = json('sources.json')

test('every pose has both names, a place on the shelf and a source', () => {
  assert.equal(new Set(poses.map(p => p.id)).size, poses.length)
  for (const p of poses) {
    assert.ok(p.ja && p.en, p.id); assert.ok(!/[ぁ-んァ-ヶ一-龠]/.test(p.en + (p.missing?.en ?? '')), p.en)
    assert.ok(WORDS.en.tops[p.top] && WORDS.ja.tops[p.top], p.id); assert.equal(sources.packs[sources.poses[p.id]].license, 'CC0-1.0', p.id)
  }
  assert.equal(Object.keys(sources.poses).length, poses.length)
})
test('no examination positions', () => assert.deepEqual(poses.filter(p => /検査|測定|触診|徒手|テスト|\b(ROM|MMT|manual muscle|palpation)\b/i.test([p.ja, p.en, p.words].join(' '))).map(p => p.ja), []))
test('the English screen has no Japanese, and both languages have the same words', () => {
  const keys = o => Object.entries(o).flatMap(([k, v]) => v && typeof v === 'object' ? keys(v).map(x => k + '.' + x) : [k])
  assert.deepEqual(keys(WORDS.en), keys(WORDS.ja))
  for (const f of people.woman ? HANDLES : []) for (const c of people.woman.controls(f.id)) assert.ok(WORDS.en.turns[c.name] && WORDS.ja.turns[c.name], c.name)
})
for (const who of ['woman', 'man']) {
  const f = people[who]
  test(who + ': Stand is on the floor, and pulling the pelvis up does not bend the knees', () => {
    const low = () => f.points().reduce((m, v, i) => i % 3 === 1 ? Math.min(m, v) : m, 9), up = () => f.body.at('root')
    f.setPose({ key: 'stand' }); assert.ok(Math.abs(low()) < .002); const from = up()
    f.drag('pelvis', from.clone().add(new Vector3(0, .2, 0))); assert.ok(Math.abs(up().y - from.y) < .01, String(up().y - from.y)); assert.ok(Math.abs(low()) < .005)
    f.drag('pelvis', from.clone().add(new Vector3(0, -.2, 0))); assert.ok(Math.abs(up().y - from.y + .2) < .02)
  })
  test(who + ': poses open, stand on the floor, and come back from JSON', () => {
    for (let i = 0; i < poses.length; i += 40) {
      f.setPose(poses[i], { quick: true }); f.toFloor(); const p = f.points(); let lo = Infinity; for (let k = 1; k < p.length; k += 3) lo = Math.min(lo, p[k])
      assert.ok(Math.abs(lo - (poses[i].air ? .15 : 0)) < .004, poses[i].id + ' ' + lo)
      const saved = JSON.parse(JSON.stringify(f)), q = readFrame(saved).q; for (const j in q) q[j].toArray().forEach((x, k) => assert.ok(Math.abs(x - saved.q[j][k]) < 1e-9, j))
    }
  })
  test(who + ': a hand goes where it is dragged, an elbow keeps its limit', () => {
    f.setPose({ key: 'stand' }); f.body.solve(f.pose)
    const to = f.body.at('wrist.L').add(new Vector3(.12, .3, .2)); f.drag('handL', to.clone()); f.body.solve(f.pose)
    const miss = f.body.at('wrist.L').distanceTo(to); assert.ok(miss < .02, miss + ' m, ' + f.stops)
    const bend = f.controls('elbowL')[0]; bend.set(90); assert.ok(Math.abs(bend.get() - 90) < 2); bend.set(400); assert.ok(bend.get() < 151)
    f.setPose({ key: 'stand' })
  })
}

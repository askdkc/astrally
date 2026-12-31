// The posable person, without any screen. A Figure owns one body and one pose:
//   const f = await Figure.load('woman', name => fetch('data/' + name).then(r => r.json()))
//   f.setPose(row)                     one row of data/poses.json
//   f.drag('handL', new Vector3(...))  moves a handle towards a point (metres, +Y up, +Z in front, +X on the person's left)
//   f.controls('elbowL')[0].set(90)    sets one movement in degrees
//   f.mesh                             three.js object to put into a scene; f.update() after every change
// Limits keep joints inside a normal range and stop bones and limbs from entering each other.
import * as T from 'three'
import { Pose, Body, PRESETS, angles, euler } from './pose.js'
import { ROM, NOD, within, bendOf, armOf, armAt, armTurn, hipOf, hipAt, girdleWithin } from './limits.js'
import { lateralSkin, drawSkin } from './skin.js'
import { pelvisOf, pelvisShare } from './chain.js'
import { flesh, contacts, balance } from './ground.js'
import { unpack } from './codec.js'

const V = T.Vector3, Q = T.Quaternion, D = Math.PI / 180
const clamp = (x, a, b) => Math.min(b, Math.max(a, x))
const bytes = s => Uint8Array.from(atob(s), c => c.charCodeAt(0)).buffer
const bare = id => id.replace(/[LR]$/, '')
const unpackPoints = d => { const q = new Uint16Array(bytes(d.p)), o = new Float32Array(q.length); for (let i = 0; i < q.length; i++) o[i] = d.lo[i % 3] + q[i] / 65535 * d.size[i % 3]; return o }

/** The points a person can be taken by. `at(body)` = where it is now. */
export const HANDLES = [
  { id: 'head', at: b => b.carry('head', b.H[b.ix.head].clone().add(new V(0, .05, .11))) },
  { id: 'chest', at: b => b.at('spine01').lerp(b.at('neck01'), .45) },
  { id: 'pelvis', at: b => b.at('root') },
  ...[...'LR'].flatMap(s => [
    { id: 'shoulder' + s, s, small: true, at: b => b.at('upperarm01.' + s) },
    { id: 'elbow' + s, s, small: true, at: b => b.at('lowerarm01.' + s) },
    { id: 'hand' + s, s, at: b => b.at('wrist.' + s) },
    { id: 'hip' + s, s, small: true, at: b => b.at('upperleg01.' + s).lerp(b.at('lowerleg01.' + s), .45) },
    { id: 'knee' + s, s, small: true, at: b => b.at('lowerleg01.' + s) },
    { id: 'foot' + s, s, at: b => b.at('foot.' + s) }
  ])
]
const handle = id => HANDLES.find(h => h.id === id)
const limb = id => !/[LR]$/.test(id) ? '' : (/^(foot|knee|hip)/.test(id) ? 'leg' : 'arm') + id.at(-1)

export class Figure {
  static async load(who, read, { bones = false } = {}) {
    const [data, rig, lateral] = await Promise.all([read(`body-${who}.json`), read('rig.json'), read('body-lateral.json')])
    const f = new Figure(who, data, rig[who], lateral[who])
    if (bones) await f.addBones(read)
    return f
  }

  constructor(who, data, rig, lateral) {
    this.who = who; this.made = [data, rig]
    const body = this.body = new Body(data, rig); body.limits = true
    this.joints = body.bones.map(() => new T.Bone()); for (const b of this.joints) b.matrixWorldAutoUpdate = false
    this.skeleton = new T.Skeleton(this.joints, body.bones.map(() => new T.Matrix4()))
    this.mesh = new T.Group()
    let under
    this.parts = data.parts.map(p => {
      const P = unpackPoints(p), J = new Uint8Array(bytes(p.j)), W = new Uint8Array(bytes(p.w)), F = new Uint16Array(bytes(p.f)), g = new T.BufferGeometry()
      body.ease(J, W, P, F); under ??= { J, W, F, P: P.slice() }
      if (p.face) return null // the first sheet is the one the shoulder data were made on; only the plain one is drawn
      const at = (n, a, k, norm) => g.setAttribute(n, new T.BufferAttribute(a, k, norm))
      at('position', P, 3); at('normal', new Int8Array(bytes(p.n)), 3, true); at('skinIndex', J, 4); at('skinWeight', W, 4, true); g.setIndex(new T.BufferAttribute(F, 1))
      const m = this.skin = this.sheet(g, new T.MeshStandardMaterial({ color: 0xd8d3cb, roughness: .85 }))
      m.userData = { name: 'skin', face: true }; return m
    }).filter(Boolean)
    const surface = flesh(body, under)
    surface.F = under.F
    surface.lateral = lateralSkin(surface, lateral); body.flesh = surface
    this.pose = body.preset('stand'); this.toFloor()
  }
  sheet(g, material) {
    const m = new T.SkinnedMesh(g, material); m.bind(this.skeleton, new T.Matrix4()); m.frustumCulled = false; m.castShadow = m.receiveShadow = true; this.mesh.add(m); return m
  }
  /** The skeleton (2.5 MB), read when it is first wanted. */
  async addBones(read) {
    if (this.bones) return this.bones
    const d = await read(`bones-${this.who}.json`), g = new T.BufferGeometry(), at = (n, a, k, norm) => g.setAttribute(n, new T.BufferAttribute(a, k, norm))
    if (this.bones) return this.bones
    at('position', unpackPoints(d), 3); at('normal', new Int8Array(bytes(d.n)), 3, true); at('skinIndex', new Uint8Array(bytes(d.j)), 4); at('skinWeight', new Uint8Array(bytes(d.w)), 4, true); g.setIndex(new T.BufferAttribute(new Uint16Array(bytes(d.f)), 1))
    this.bones = this.sheet(g, new T.MeshStandardMaterial({ color: 0xe9dfc8, roughness: .7 })); this.bones.userData = { name: 'bones' }; this.parts.push(this.bones); return this.bones
  }
  /** Finer shoulder data for all directions (190 KB). Without them raised arms are right in the side plane only. */
  refineShoulder(data) { const s = this.body.skinBase.lateral; s.install(data, 0); s.progress(1) }
  /** A second person that shares the drawn data: for small pictures. */
  twin() {
    const f = Object.create(Figure.prototype), body = new Body(...this.made); body.flesh = this.body.flesh; body.limits = true
    Object.assign(f, { who: this.who, made: this.made, body, joints: body.bones.map(() => new T.Bone()), mesh: new T.Group(), of: this })
    for (const b of f.joints) b.matrixWorldAutoUpdate = false
    f.skeleton = new T.Skeleton(f.joints, f.joints.map(() => new T.Matrix4()))
    f.skin = f.sheet(this.skin.geometry, this.skin.material); f.skin.userData = this.skin.userData
    f.parts = new Map([[this.skin, f.skin]]); f.pose = body.preset('stand'); return f
  }

  /** Brings the drawn mesh to the pose. */
  update() {
    this.solve(); this.of ? drawSkin(this.of, this) : drawSkin(this)
    this.joints.forEach((b, i) => b.matrixWorld.copy(this.body.m[i]))
  }
  /** The closed hands of data/hands.json (model/hands.js). Without them the plain hands of the body are drawn. */
  useHands(kit) { this.kit = kit; this.pose && this.solve() }
  get hands() { return this.of ? this.of.hands : this.kit }
  solve() {
    if (this.hands) this.handRig = this.hands.present(this.body, this.who, this.pose, null)
    else this.body.solve(this.pose)
  }
  /** Calls `draw` with the fine shoulder and hands in place of the plain ones; `copies` = this figure or its twin. */
  render(copies, draw) {
    const hands = this.hands ? () => this.hands.render(this, copies, draw) : draw
    return this.relief ? this.relief.render(copies, hands) : hands()
  }
  /** Points of the skin as posed [x, y, z, ...], every `step`-th corner. */
  points(step = 1) {
    this.body.solve(this.pose)
    const { J, W, P } = this.body.flesh, m = this.body.m, out = [], v = new V(), s = new V(), t = new V()
    for (let i = 0; i < P.length / 3; i += step) {
      v.fromArray(P, i * 3); s.set(0, 0, 0)
      for (let k = i * 4; k < i * 4 + 4; k++) if (W[k]) s.addScaledVector(t.copy(v).applyMatrix4(m[J[k]]), W[k] / 255)
      out.push(s.x, s.y, s.z)
    }
    return out
  }
  /** Puts the lowest point of the skin on the floor (y = 0). */
  toFloor(row = this.row) {
    const { body: b, pose } = this, p = this.points(); let lo = Infinity; for (let i = 1; i < p.length; i += 3) lo = Math.min(lo, p[i])
    pose.root.y += (row?.air ? .15 : 0) - lo; b.solve(pose)
    if (row) return this.pins(row.air)
    for (const s of 'LR') { pose.pin[s] = b.at('foot.' + s).y < b['ankle' + s] + .12; if (!pose.pin[s]) b.relax(pose, s) }
  }
  pins(air) { const list = air ? [] : contacts(this.body); for (const s of 'LR') this.pose.pin[s] = list.some(c => c.s === s && /^(heel|fore)$/.test(c.part)) }

  set limits(on) { this.body.limits = !!on; if (on) { this.body.hits = []; this.body.tidy(this.pose); if (this.body.hits.length) this.toFloor() } }
  get limits() { return this.body.limits }
  /** Joints that came to their end in the last movement, e.g. ['foreArmL']. */
  get stops() { return [...new Set(this.body.hits.map(h => h[0]).filter(j => !j.startsWith('toes')))] }

  /** `row` = { angles } or { frame } from data/poses.json, or { key } of a preset. */
  setPose(row, { mirror = false, quick = false } = {}) { // quick: without searching for clearance, for small pictures
    const b = this.body; b.hits = []; this.row = row
    if (row.key) { this.pose = b.preset(row.key); this.row = null }
    else if (row.angles) this.pose = unpack({ source: row.id, angles: row.angles, fist: row.fist, handShape: row.handShape }, this.who)
    else {
      this.pose = Pose.from(row.frame); for (const s of 'LR') this.pose.girdle[s] = girdleWithin(this.pose.girdle[s])
      b.solve(this.pose); this.pins(row.air)
    }
    const was = b.limits; if (row.off) b.limits = false // a few positions are beyond the normal range on purpose
    if (mirror) this.pose = this.pose.mirror()
    if (row.key || quick) b.tidy(this.pose); else b.settle(this.pose, () => this.toFloor())
    if (row.key && PRESETS[row.key].steady) { balance(b, this.pose, .04); b.tidy(this.pose) }
    if (row.key) this.toFloor()
    b.limits = was; b.hits = []
  }
  mirror() { this.pose = this.pose.mirror(); this.body.tidy(this.pose) }
  toJSON() { return this.pose.toJSON() }
  /** A pose saved with toJSON. */
  open(frame) { this.pose = Pose.from(frame); this.row = null; this.body.hits = []; this.body.tidy(this.pose) }

  /** Does `move(k)`, k = the part of the way; with limits on only as far as nothing enters anything else. */
  solid(move, first, aim) {
    const b = this.body; b.hits = []
    if (!b.limits) return move(1)
    this.pose = b.step(this.pose, (p, k) => { this.pose = p; b.hits = []; move(k) }, { first, ...aim }).pose
  }
  drag(id, point) {
    const h = handle(id), b = this.body; b.solve(this.pose)
    const from = h.at(b), tip = { hand: 'wrist.', foot: 'foot.' }[bare(id)]
    const n = clamp(Math.ceil(from.distanceTo(point) / .04), 1, 25), hits = [] // a long way in small steps: one large step gives up at the first contact
    for (let i = 1; i <= n; i++) {
      b.solve(this.pose); const start = h.at(b), goal = from.clone().lerp(point, i / n)
      this.solid(k => this.pull(h, start.clone().lerp(goal, k)), limb(id), tip && { tip: tip + h.s, goal }); if (i === n) hits.push(...b.hits)
    }
    b.hits = hits
  }
  bowed() { const { q } = this.pose; return angles(q.pelvis)[0] + angles(q.chest)[0] }
  pull(h, p) {
    const { body: b, pose } = this, s = h.s, on = b.limits, w = b.solve(pose), arc = (o, a, c) => new Q().setFromUnitVectors(a.clone().sub(o).normalize(), c.clone().sub(o).normalize())
    const free = (q, [x, y, z]) => { const a = angles(q); q.copy(euler(clamp(a[0], -x, x), clamp(a[1], -y, y), clamp(a[2], -z, z))) }
    if (h.id === 'head') { const d = arc(b.at('neck03'), h.at(b), p); free(pose.q.head.copy(w.chest.clone().invert().multiply(d).multiply(w.head)), [80, 90, 60]); if (on) b.enforce(pose, ['head']) }
    else if (h.id === 'chest') { // the lumbar spine leads, the pelvis comes in more and more and takes over where the spine ends (chain.js)
      const d = arc(b.at('root'), h.at(b), p), goal = d.clone().multiply(w.chest), a = this.bowed(), all = 2 * Math.acos(clamp(Math.abs(d.w), 0, 1)) / D, part = all > 1e-4 ? new V(d.x, d.y, d.z).normalize().multiplyScalar(d.w < 0 ? -1 : 1).dot(new V(1, 0, 0).applyQuaternion(w.pelvis)) : 0, z = a + all * part
      const share = on ? .28 + (pelvisShare(a, z) - .28) * Math.abs(part) : .5
      b.planted(pose, () => {
        pose.q.pelvis.copy(new Q().slerp(d, share).multiply(w.pelvis)); pose.q.chest.copy(pose.q.pelvis.clone().invert().multiply(goal))
        if (!on) return free(pose.q.chest, [80, 80, 60])
        const c = within('chest', pose.q.chest, b.state(pose, 'chest')); if (c.hits.length) { b.hits.push(...c.hits.map(x => ['chest', ...x])); pose.q.chest.copy(c.q); pose.q.pelvis.copy(goal.clone().multiply(c.q.clone().invert())) }
        const nod = q => new V(0, 1, 0).applyQuaternion(q), n = nod(w.pelvis), m = nod(pose.q.pelvis); pose.root.x -= (m.x - n.x) * .13; pose.root.z -= (m.z - n.z) * .13 // the hips go the other way, for balance
      })
    } else if (h.id === 'pelvis') {
      const by = p.clone().sub(b.at('root')); by.y = Math.max(by.y, .1 - b.root0.y - pose.root.y)
      b.planted(pose, () => { pose.root.x += by.x; pose.root.z += by.z }); b.sink(pose, new V(0, by.y, 0))
    } else if (h.id.startsWith('shoulder')) {
      const d = p.clone().sub(h.at(b)).applyQuaternion(w.chest.invert()).multiplyScalar(1 / .15 / D), [up, fore] = pose.girdle[s]; b.moveGirdle(pose, s, [up + d.y, fore + d.z])
    } else if (h.id.startsWith('hand')) {
      p.y = Math.max(p.y, .03); b.reach(pose, 'arm', s, p)
      if (on) { for (let i = 0; i < 4 && b.followArms(pose) > .05; i++) { b.hits = []; b.reach(pose, 'arm', s, p) } b.enforce(pose, ['hand' + s]) }
    } else if (h.id.startsWith('hip')) { // the whole leg swings from the hip
      const goal = arc(b.at('upperleg01.' + s), h.at(b), p).multiply(w['thigh' + s])
      this.swing(s, () => pose.q['thigh' + s].copy(pose.world().pelvis.invert().multiply(goal)))
    } else if (h.id.startsWith('foot')) {
      const low = b['ankle' + s], near = p.y < low + .03; pose.pin[s] = near; if (near) p.y = low; else b.relax(pose, s)
      b.reach(pose, 'leg', s, p); if (on) for (let i = 0; i < 4 && b.followLeg(pose, s, !near) > .05; i++) { b.hits = []; b.reach(pose, 'leg', s, p) }
      if (near && b.at('foot.' + s).y < low + .02) { const f = new V(0, 0, 1).applyQuaternion(w['foot' + s]).setY(0); if (f.lengthSq() > .05) b.holdFoot(pose, s, new Q().setFromUnitVectors(new V(0, 0, 1), f.normalize()), new Q().setFromUnitVectors(new V(0, 0, 1), f)) }
      if (!on) return
      b.enforce(pose, ['foot' + s])
      for (let i = 0; near && i < 4; i++) { // the ankle does not let the heel down: stay on the ball of the foot
        b.solve(pose); const toe = 'toe2-1.' + s, dip = b.H[b.ix[toe]].y - b.floor0 - b.at(toe).y; if (dip < .002) break
        p.y += dip; b.reach(pose, 'leg', s, p); const flat = new V(0, 0, 1).applyQuaternion(pose.world()['foot' + s]).setY(0).normalize()
        b.enforce(pose, ['foot' + s]); pose.q['toes' + s].copy(pose.world()['foot' + s].invert().multiply(new Q().setFromUnitVectors(new V(0, 0, 1), flat)))
      }
      b.enforce(pose, ['toes' + s])
    } else { // elbow and knee swing round the line from shoulder to hand, hip to foot; the far end stays
      const arm = h.id.startsWith('elbow'), end = b.at((arm ? 'wrist.' : 'foot.') + s), far = w[(arm ? 'hand' : 'foot') + s].clone()
      b.reach(pose, arm ? 'arm' : 'leg', s, end, p, arm ? null : far)
      const n = pose.world(); arm ? pose.q['hand' + s].copy(n['foreArm' + s].invert().multiply(far)) : pose.q['foot' + s].copy(n['shin' + s].invert().multiply(far))
      if (on) b.enforce(pose, [(arm ? 'hand' : 'foot') + s])
    }
  }
  /** Moves a thigh, lets the pelvis follow, and sets the foot down where it meets the floor. */
  swing(s, set) {
    const { body: b, pose } = this, foot = handle('foot' + s), low = b['ankle' + s]; pose.pin[s] = false; b.relax(pose, s)
    if (b.limits) for (let i = 0; i < 4; i++) { b.hits = []; set(); b.enforce(pose, ['thigh' + s]); if (b.followLeg(pose, s) < .05) break }
    else set()
    b.solve(pose); const at = foot.at(b)
    if (at.y < low + .015) { const noted = b.hits; this.pull(foot, at); b.hits.unshift(...noted) }
  }

  /** The movements of one handle: [{ name, min, max, get(), set(degrees) }]. `grip` counts in percent. */
  controls(id) {
    const f = this, s = id.at(-1), k = s === 'L' ? 1 : -1, on = this.body.limits, part = bare(id)
    const q = j => f.pose.q[j]
    const turn = (name, tight, wide, get, put) => { const [min, max] = on ? tight : wide; return { name, min, max, get, set: v => { const from = get(); f.solid(t => { put(from + (v - from) * t); if (f.body.limits) f.body.enforce(f.pose) }, limb(id)) } } }
    const hinge = (name, tight, wide, j, sign) => turn(name, tight, wide, () => sign * bendOf(q(j)), v => q(j).copy(euler(sign * v)))
    const ang = (j, i, sign = 1, order) => [() => sign * angles(q(j), order)[i], v => { const a = angles(q(j), order); a[i] = sign * v; q(j).copy(euler(...a, order)) }]
    const trunk = ([get, put]) => [get, v => f.body.planted(f.pose, () => put(v))]
    if (part === 'head') return [turn('nod', [-ROM.neckBack, 60], [-80, 80], ...ang('head', 0, 1, NOD)), turn('turn', [-ROM.neckTurn, ROM.neckTurn], [-90, 90], ...ang('head', 1, 1, NOD)), turn('tilt', [-50, 50], [-60, 60], ...ang('head', 2, 1, NOD))]
    if (part === 'chest') return [
      turn('bow', [0, 110], [0, 110], ...trunk([() => f.bowed(), v => { const a = f.bowed(), p = pelvisOf(v) - pelvisOf(a), h = angles(q('pelvis')), c = angles(q('chest')); q('pelvis').copy(euler(h[0] + p, h[1], h[2])); q('chest').copy(euler(c[0] + v - a - p, c[1], c[2])) }])),
      turn('bend', [-30, 45], [-80, 80], ...ang('chest', 0)), turn('turn', [-40, 40], [-80, 80], ...ang('chest', 1)), turn('tilt', [-50, 50], [-60, 60], ...ang('chest', 2))]
    if (part === 'pelvis') return [turn('tip', [-90, 90], [-90, 90], ...trunk(ang('pelvis', 0))), turn('face', [-180, 180], [-180, 180], ...trunk(ang('pelvis', 1))), turn('tilt', [-60, 60], [-60, 60], ...trunk(ang('pelvis', 2)))]
    if (part === 'shoulder') {
      const j = 'upperArm' + s, arm = () => armOf(q(j), k), girdle = i => [() => f.pose.girdle[s][i], v => { const x = [...f.pose.girdle[s]]; x[i] = v; f.body.moveGirdle(f.pose, s, x) }]
      // the arm swings in one plane of the body and keeps its place in the others
      const plane = (a, b, sa, sb) => [() => { const { dir } = arm(); if (Math.hypot(dir[a], dir[b]) < .02) return 0; const v = Math.atan2(sa * dir[a], sb * dir[b]) / D; return v < -90 && f.body.limits ? v + 360 : v }, v => { const { dir } = arm(), r = Math.hypot(dir[a], dir[b]), to = dir.clone(); to[a] = sa * r * Math.sin(v * D); to[b] = sb * r * Math.cos(v * D); q(j).premultiply(new Q().setFromUnitVectors(dir, to)) }]
      const { up, head } = arm(), [inside, outside] = armTurn(up, head)
      return [turn('forward', [-ROM.shoulderBack, 180], [-180, 180], ...plane('z', 'y', 1, -1)), turn('out', [-30, 180], [-180, 180], ...plane('x', 'y', k, -1)), turn('rotate', [-inside, outside], [-180, 180], () => arm().turned, v => q(j).copy(armAt(arm().dir, v, k))), turn('across', [-30, 135], [-180, 180], ...plane('z', 'x', 1, k)), turn('shrug', [-10, 20], [-10, 20], ...girdle(0)), turn('reach', [-20, 20], [-20, 20], ...girdle(1))]
    }
    if (part === 'elbow') return [hinge('bend', [-5, 145], [-30, 170], 'foreArm' + s, -1)]
    if (part === 'hip') {
      const j = 'thigh' + s, tilt = () => Math.max(0, f.pose.auto[s]), now = () => { const a = hipOf(q(j), k); a[0] += tilt(); return a }
      const way = i => [() => now()[i], v => { const a = now(); a[i] = v; f.swing(s, () => q(j).copy(hipAt(a[0] - tilt(), a[1], a[2], k))) }]
      return [turn('bend', [-ROM.hipBack, 125], [-60, 160], ...way(0)), turn('out', [-25, 60], [-60, 85], ...way(1)), turn('rotate', [-47, 51], [-120, 120], ...way(2))]
    }
    if (part === 'knee') return [turn('bend', [-ROM.kneeExtension, 150], [-30, 170], () => bendOf(q('shin' + s)), v => { q('shin' + s).copy(euler(v)); const { body: b, pose } = f; b.solve(pose); pose.pin[s] = b.at('foot.' + s).y < b['ankle' + s] + .03; if (!pose.pin[s]) b.relax(pose, s) })]
    if (part === 'hand') return [turn('palm', [-90, 90], [-180, 180], ...ang('hand' + s, 1, k)), turn('side', [-25, ROM.ulna], [-60, 60], ...ang('hand' + s, 0)), turn('bend', [-70, 90], [-90, 90], ...ang('hand' + s, 2, -k)), { name: 'grip', min: 0, max: 100, ...(f.hands ? { ...f.hands.slider(() => f.pose, s), step: .25 } : { get: () => f.pose.gripPercent(s), set: v => f.pose.setGripPercent(s,v) }) }]
    const b = this.body, stands = () => f.pose.pin[s] && b.limits, sole = ang('foot' + s, 2, k), toes = ang('toes' + s, 0, -1)
    return [turn('point', [-40, ROM.plantar], [-60, 80], ...ang('foot' + s, 0)), turn('rotate', [-40, 30], [-90, 90], ...ang('foot' + s, 1, k)),
      turn('sole', [-30, 20], [-45, 45], () => stands() ? f.pose.tread[s][0] : sole[0](), v => stands() ? b.tiltHeel(f.pose, s, v) : sole[1](v)),
      turn('toes', [-35, 60], [-60, 80], toes[0], v => b.onFoot(f.pose, s, () => { toes[1](v); if (b.limits) b.enforce(f.pose, ['toes' + s]) }))]
  }
}

// Pose of a person, independent of the body that wears it.
// Right-handed, metres, +Y up, +Z in front of the person, +X on the person's LEFT.
// Every joint is a unit quaternion relative to its parent. All of them at identity = standing, arms hanging, palms to the thighs.
import { balls, near, tissue, restLegs, patchNormal, skinNear, skinGap, blocked } from './touch.js'
import { Quaternion as Q, Vector3 as V, Matrix4, Euler } from 'three'
import * as spine from './spine.js'
import { Muscles } from './muscle.js'
import { ROLL, SHARE, footBones, footShape, footSkin, pelvisGoal, sunk, windlass } from './foot.js'
import { ROM, armAt, armOf, hipAt, hipOf, within, excess, girdleWithin, COLLAR, easeEnd, bendOf, NOD } from './limits.js'
import { held as grips, turns, fistTurns, handShapes, paired, occupied, follow, trunkHits, fingerSkin } from './hold.js'

export const PARENT = { pelvis: null, chest: 'pelvis', head: 'chest' }
for (const s of 'LR') Object.assign(PARENT, {
  ['upperArm' + s]: 'chest', ['foreArm' + s]: 'upperArm' + s, ['hand' + s]: 'foreArm' + s,
  ['thigh' + s]: 'pelvis', ['shin' + s]: 'thigh' + s, ['foot' + s]: 'shin' + s, ['toes' + s]: 'foot' + s
})
export const JOINTS = Object.keys(PARENT)
const D = Math.PI / 180, X = new V(1, 0, 0), Y = new V(0, 1, 0), DOWN = new V(0, -1, 0)
const clamp = (x, a, b) => Math.min(b, Math.max(a, x))
export const euler = (x = 0, y = 0, z = 0, order = 'YXZ') => new Q().setFromEuler(new Euler(x * D, y * D, z * D, order))
export const angles = (q, order = 'YXZ') => { const e = new Euler().setFromQuaternion(q, order); return [e.x / D, e.y / D, e.z / D] }

/** Rotation that takes a0 to a1 and, as far as possible, b0 to b1. */
function align(a0, b0, a1, b1) {
  const f = (a, b) => { a = a.clone().normalize(); b = b.clone().addScaledVector(a, -b.dot(a)).normalize(); return new Matrix4().makeBasis(a, b, a.clone().cross(b)) }
  return new Q().setFromRotationMatrix(f(a1, b1).multiply(f(a0, b0).transpose()))
}

/** What the body has added by itself, in degrees. For raised arms: `arms` = lower back of the ribcage straightened, `tilt` = pelvis tipped forwards,
 *  `neck` = C3 to C7 bent forwards, `nod` = head tipped back on the top vertebra. L, R = pelvis tipped back for that leg.
 *  `tip`, `lean` = pelvis tipped forwards and to the side by a tilted heel. */
const REST = { arms: 0, tilt: 0, neck: 0, nod: 0, L: 0, R: 0, tip: 0, lean: 0 }
export class Pose {
  constructor() { this.root = new V(); this.q = Object.fromEntries(JOINTS.map(j => [j, new Q()])); this.pin = { L: true, R: true }; this.grip = { L: .1, R: .1 }; this.fist = { L: 0, R: 0 }; this.handShape = {}; this.girdle = { L: [0, 0], R: [0, 0] }; this.tread = { L: [0, 0], R: [0, 0] } /* heel tilted with the sole outwards, shank turned inwards by it (degrees) */; this.auto = { ...REST }; this.rules = { lock: {}, cap: {} }; this.tool = null; this.source = ['pose/stand'] }
  clone() { return Pose.from(this.toJSON()) }
  toJSON() { // PoseFrame v1
    return { format: 'pose-frame/1', t: 0, root: this.root.toArray(), q: Object.fromEntries(JOINTS.map(j => [j, this.q[j].toArray()])), contacts: { footL: this.pin.L, footR: this.pin.R }, grip: { ...this.grip }, ...(this.fist.L || this.fist.R ? { fist: { ...this.fist } } : {}), ...(this.handShape.L || this.handShape.R ? { handShape: { ...this.handShape } } : {}), girdle: { L: [...this.girdle.L], R: [...this.girdle.R] }, tread: { L: [...this.tread.L], R: [...this.tread.R] }, auto: { ...this.auto }, ...(Object.keys({ ...this.rules.lock, ...this.rules.cap }).length ? { rules: structuredClone(this.rules) } : {}), ...(this.tool ? { tool: { ...this.tool } } : {}), source: [...this.source] }
  }
  static from(o) {
    if (o?.format !== 'pose-frame/1') throw Error('not a pose-frame/1')
    const p = new Pose(); p.root.fromArray(o.root)
    for (const j of JOINTS) { p.q[j].fromArray(o.q[j]).normalize(); if (!Number.isFinite(p.q[j].x + p.q[j].w)) throw Error('bad rotation ' + j) }
    p.pin = { L: !!o.contacts.footL, R: !!o.contacts.footR }; p.grip = { ...o.grip }; if (o.girdle) p.girdle = { L: [...o.girdle.L], R: [...o.girdle.R] }; if (o.tread) p.tread = { L: [...o.tread.L], R: [...o.tread.R] }; p.auto = { ...REST, ...o.auto }; if (o.rules) p.rules = structuredClone(o.rules); if (o.tool) p.tool = { ...o.tool }; p.source = [...o.source]
    for (const s of 'LR') if (o.fist?.[s] || o.handShape?.[s])
      p.setHand(s, o.handShape?.[s] ?? 'fist', o.fist?.[s])
    return p
  }
  // F1's number remains the blend weight. Only named variants need a
  // discriminator. An unknown future shape falls back to the saved grip.
  setHand(s, name, amount = 1) {
    this.fist[s] = handShapes.includes(name) ? amount : 0
    if (this.fist[s] && name !== 'fist') this.handShape[s] = name
    else delete this.handShape[s]
  }
  handName(s) { return this.fist[s] ? this.handShape[s] || 'fist' : '' }
  selectHand(s, name) {
    const sides = paired(name) ? 'LR' : s
    if ([...sides].some(side => occupied(this,side))) return
    for (const side of sides) this.setHand(side, name)
  }
  handKey() {
    const fields = [this.fist.L, this.fist.R, this.grip.L, this.grip.R]
    if (this.handShape.L || this.handShape.R) fields.push(this.handShape.L || '', this.handShape.R || '')
    return fields.join(',')
  }
  readHands(key) {
    const fields = key.split(',')
    if (![4,6].includes(fields.length) || !fields.slice(0,4).every(x => x.trim() && +x >= 0 && +x <= 1)) return
    for (const [i,s] of ['L','R'].entries()) {
      this.setHand(s, fields[4+i] || 'fist', +fields[i])
      this.grip[s] = +fields[2+i]
    }
  }
  // A marked hand starts at 100 even when the original grip was outside
  // the slider range. Store the blend so a partial release also round-trips.
  gripPercent(s) {
    if (occupied(this,s)) return this.grip[s] * 100
    return this.fist[s] ? 25 + 75 * this.fist[s] : this.grip[s] * 260
  }
  setGripPercent(s, v) {
    if (occupied(this,s)) return
    if (this.fist[s]) this.setHand(s, this.handName(s), clamp((v - 25) / 75, 0, 1))
    this.grip[s] = v / 260
  }
  world() { const w = {}; for (const j of JOINTS) { w[j] = PARENT[j] ? w[PARENT[j]].clone().multiply(this.q[j]) : this.q[j].clone(); if (j.startsWith('shin')) w[j].multiply(this.spin(j.at(-1))) } return w }
  /** What a tilted heel turns the shank about its own length. The knee itself (q.shin) stays a hinge. */
  spin(s) { return euler(0, (s === 'L' ? -1 : 1) * this.tread[s][1], 0) }
  /** What the user holds fast (`rules.lock`): a joint's name with its rotation, 'bladeL' with the arm's direction and the shoulder girdle at that moment,
   *  'lumbar' or 'thorax' with the bend, turn and lean of that part. `rules.cap`: a joint's name with the end of its main movement in degrees. */
  hold(key, on = true) {
    const { lock } = this.rules, s = key.at(-1)
    if (!on) delete lock[key]
    else if (key.startsWith('blade')) lock[key] = { arm: DOWN.clone().applyQuaternion(this.q['upperArm' + s]).toArray(), girdle: [...this.girdle[s]] }
    else if (key === 'lumbar' || key === 'thorax') { const { low, high } = parts(this); lock[key] = key === 'lumbar' ? low : high }
    else lock[key] = this.q[key].toArray()
    return this
  }
  mirror() {
    const m = q => new Q(q.x, -q.y, -q.z, q.w), other = j => j.replace(/[LR]$/, c => c === 'L' ? 'R' : 'L'), p = this.clone()
    p.root.x *= -1; for (const j of JOINTS) p.q[j] = m(this.q[/[a-z][LR]$/.test(j) ? other(j) : j])
    p.pin = { L: this.pin.R, R: this.pin.L }; p.grip = { L: this.grip.R, R: this.grip.L }; p.girdle = { L: [...this.girdle.R], R: [...this.girdle.L] }; p.tread = { L: [...this.tread.R], R: [...this.tread.L] }; p.auto = { ...this.auto, lean: -this.auto.lean, L: this.auto.R, R: this.auto.L }
    for (const s of 'LR') p.setHand(other(s), this.handName(s), this.fist[s])
    if (this.tool) { p.tool = { ...this.tool, s: other('x' + this.tool.s).at(-1), ...(this.tool.by ? { by: other('x' + this.tool.by).at(-1) } : {}) }; if (p.tool.roll !== undefined) p.tool.roll *= -1 }
    p.rules = { lock: {}, cap: {} }; for (const j in this.rules.cap) p.rules.cap[other(j)] = this.rules.cap[j]
    for (const [j, v] of Object.entries(this.rules.lock)) p.rules.lock[other(j)] = v.arm ? { arm: [-v.arm[0], v.arm[1], v.arm[2]], girdle: [...v.girdle] } : v.length === 4 ? [v[0], -v[1], -v[2], v[3]] : [v[0], -v[1], -v[2]]
    return p
  }
}

/** Written by hand as joint angles in degrees: [bend forward/back x, turn y, sideways z]. One side given = both sides, mirrored. */
const both = o => Object.fromEntries(Object.entries(o).flatMap(([j, a]) => [[j + 'L', a], [j + 'R', [a[0], -a[1] || 0, -a[2] || 0]]]))
export const PRESETS = {
  stand: { ...both({ upperArm: [2, 0, 7], foreArm: [-10, 0, 0], thigh: [0, 5, 3], foot: [0, 4, -3] }) },
  oneleg: { steady: true, ...both({ upperArm: [0, 0, 66], foreArm: [-12, 0, 0], hand: [0, 0, 0] }), thighL: [-88, 0, 2], shinL: [88, 0, 0], footL: [8, 0, 0], thighR: [0, 0, 3], footR: [0, 0, -3] },
  armsup: { raised: true, ...both({ upperArm: [-172, 0, -6], foreArm: [-6, 0, 0], thigh: [0, 5, 4], foot: [0, 3, -4] }) },
  squat: { pelvis: [32, 0, 0], chest: [4, 0, 0], head: [-26, 0, 0], ...both({ upperArm: [-122, 0, 6], foreArm: [-8, 0, 0], hand: [0, -70, 0], thigh: [-118, 14, 10], shin: [106, 0, 0], foot: [-20, 0, -8] }) },
  lunge: { steady: true, pelvis: [4, 0, 0], ...both({ upperArm: [10, 0, 40], foreArm: [-80, 0, 0] }), waist: true, thighL: [-88, 0, 3], shinL: [86, 0, 0], footL: [-2, 0, -3], back: 'R' }
}

/** Share of a bend that has happened after each vertebra, from below, see spine.js. */
const shares = t => Object.fromEntries(Object.entries(t).map(([k, row]) => [k, spine.upTo(row)])), TRUNK = shares(spine.TRUNK), NECK = shares(spine.NECK), LUMBAR = 4, LOWER_NECK = 5 // the last joint of the lower part
/** The bones that carry the skin of trunk and neck go along with these vertebrae. */
const FOLLOW = { spine05: null, spine04: 'L4', spine03: 'L2', spine02: 'T10', neck01: 'C7', neck02: 'C5', neck03: 'C3' }
/** Bend, turn and lean of the lumbar spine and of the thoracic spine. A part that is held keeps its own, the other one takes the rest. */
export function parts(pose) {
  const a = angles(euler(pose.auto.arms).multiply(pose.q.chest)), set = [a[0] > 0 ? TRUNK.fore : TRUNK.back, TRUNK.turn, TRUNK.side], { lumbar, thorax } = pose.rules.lock
  const low = a.map((x, i) => lumbar ? lumbar[i] : thorax ? x - thorax[i] : x * set[i][LUMBAR]); return { low, high: a.map((x, i) => x - low[i]) }
}
/** With the neck bent to its end the lower part is locked and the upper one does most of the turning: 85% of the 46 degrees of the flexion-rotation test is what the
 *  top joints have (Ishii 2004). The course until there is drawn. */
const bentNeck = bend => { const f = clamp(bend / 60, 0, 1) ** 2, low = NECK.turn[LOWER_NECK], end = low * (1 - f) + Math.min(low, .15) * f; return { ...NECK, turn: NECK.turn.map((x, i) => i <= LOWER_NECK ? x * end / low : end + (x - low) * (1 - end) / (1 - low)) } }
const level = (a, set, i, order) => euler(a[0] * (a[0] > 0 ? set.fore : set.back)[i], a[1] * set.turn[i], a[2] * set.side[i], order)
/** Degrees added with one arm at 140 and at 180, against 30 (Roren 2024, table 3): T7 to T12, pelvis, C3 to C7, skull on C1. */
const RAISED = { arms: [1.7, 10.2], tilt: [4.8, 5.2], neck: [-.4, 15.2], nod: [2.5, 7.4] }
const smooth = (x, a, b) => { x = clamp((x - a) / (b - a), 0, 1); return x * x * (3 - 2 * x) }

/** How shoulder blade and clavicle go along with the arm, in degrees from the hanging arm. Sizes at a full raise: Ludewig 2009, 12 people:
 *  blade up 39, tipped back 21, turned in -2; clavicle back 16, up 6, rolled back 31. The course in between is drawn.
 *  With the arm behind the body: up and outwards all the way, the tip of the shoulder up and back, tipped back until 30 degrees and forwards after that (Shirai 2024,
 *  22 people sitting; the abstract gives directions only, the sizes are ours). */
export function blade(dir, k) {
  const up = Math.acos(clamp(-dir.y, -1, 1)) / D, plane = up < 1 ? 0 : Math.atan2(dir.z, k * dir.x) / D
  const behind = smooth(-plane, 20, 80) * (1 - smooth(up, 110, 150)), x = (up - 15) / 124
  // straight up, forwards and sideways are the same place: past the horizontal the heading counts only as far as the arm still leans that way
  const lean = up > 90 ? Math.sin(up * D) : 1, ahead = 35 + (clamp(plane, 0, 90) - 35) * lean
  const s = Math.min(1.24, x < -.08 ? 0 : x < .08 ? (x + .08) ** 2 / .32 : x) * (1 - behind), rhythm = ahead < 35 ? 2.1 + ahead / 350 : 2.2 + (ahead - 35) / 275
  const side = (clamp(plane, -30, 130) - 35) * smooth(up, 0, 70) * lean
  // Keep the estimated rise per degree of extension, including the
  // last ten degrees. The turning limits of the humerus are separate.
  const rearRise = clamp(up, 0, ROM.shoulderBack)
  return { roll: 31 * s, up: 124 / (1 + rhythm) * s + .1 * behind * rearRise, tilt: 21 * s ** 1.4 + behind * (3 * smooth(up, 0, 28) - 5 * smooth(up, 28, ROM.shoulderBack)), inward: -2 * s + .16 * side, back: 16 * s - .15 * side, lift: 6 * s + .06 * behind * rearRise }
}

/** A shoulder joint that gives only `end` degrees of raising (`rules.cap.ballL`): how much further than usual the blade has to turn up for the arm to be where it
 *  is. Early and more than usual is measured (Vermeulen 2002, Fayad 2008); the smooth way into the end is drawn. The blade's own end stays what it is. */
const BLADE_END = blade(new V(0, 1, 0), 1).up
export function ahead(dir, k, end) { const n = blade(dir, k).up, g = Math.max(0, Math.acos(clamp(-dir.y, -1, 1)) / D - n); return Math.min(g - g / (1 + (g / end) ** 4) ** .25, Math.max(0, BLADE_END - n)) }
/** How high such an arm comes in the direction it has now. */
export function stiffTop(dir, k, end) {
  const f = Math.atan2(dir.z, dir.x), r = Math.hypot(dir.x, dir.z), need = u => { const d = r < .2 ? new V(k * Math.sin(u * D), -Math.cos(u * D), 0) : new V(Math.sin(u * D) * Math.cos(f), -Math.cos(u * D), Math.sin(u * D) * Math.sin(f)), n = blade(d, k).up, g = Math.max(0, u - n); return n + g - g / (1 + (g / end) ** 4) ** .25 }
  let lo = 0, hi = 180; if (need(hi) <= BLADE_END) return hi; for (let n = 0; n < 12; n++) { const m = (lo + hi) / 2; need(m) > BLADE_END ? hi = m : lo = m } return lo
}

/** Bend of the hip against the pelvis, in degrees. */
export const hipBend = (pose, s) => { const d = DOWN.clone().applyQuaternion(pose.q['thigh' + s]); return Math.atan2(d.z, -d.y) / D }
const LEGS = [...'LR'].flatMap(s => ['thigh' + s, 'shin' + s, 'foot' + s, 'toes' + s])
const ORDER = ['chest', 'head', ...[...'LR'].flatMap(s => ['upperArm' + s, 'foreArm' + s, 'hand' + s, 'shin' + s, 'thigh' + s, 'foot' + s, 'toes' + s])] // the hip depends on the knee

// A drag continues even if the wrist cannot follow the target. This history is not part of PoseFrame.
const handGoals = new WeakMap(), ARM_STEP = 14 * D, ARM_MAX = 15 * D
/** Shorten a hand drag before changing elbow planes. Project again: the arc can cut across the shoulder limit.
 *  An old pose outside the range goes towards it first. Returns the fraction left for the elbow. */
function shortenArm(j, start, goal, state) {
  const fit = within(j, start, state).q
  if (start.angleTo(fit) > ARM_STEP) { goal.copy(start).rotateTowards(fit, ARM_STEP); return 0 }
  for (let f = ARM_STEP / start.angleTo(goal); f > .001; f /= 2) {
    const q = within(j, start.clone().slerp(goal, f), state).q
    if (start.angleTo(q) <= ARM_MAX) { goal.copy(q); return f }
  }
  goal.copy(fit); return 0
}

/** Solves A x = B by elimination; A square, B with one column per question. */
function linear(A, B) {
  const n = A.length, M = A.map((r, i) => [...r, ...B[i]])
  for (let i = 0; i < n; i++) { let p = i; for (let j = i; j < n; j++) if (Math.abs(M[j][i]) > Math.abs(M[p][i])) p = j; [M[i], M[p]] = [M[p], M[i]]; for (let j = 0; j < n; j++) if (j !== i) { const f = M[j][i] / M[i][i]; for (let c = i; c < M[i].length; c++) M[j][c] -= f * M[i][c] } }
  return M.map((r, i) => r.slice(n).map(v => v / r[i]))
}

/** One MakeHuman body: turns a Pose into bone matrices and moves limbs by their ends. */
export class Body {
  constructor(data, rig) {
    this.rig = rig // where the skeleton has its joints (rig.json). It leads, the skin follows
    this.limits = false; this.hits = [] // joint limits on or off; what was in the way since the caller emptied the list
    this.bones = [...data.bones]
    for (const s of 'LR') for (const [name, on] of [['midarm.', 'upperarm01.'], ['midleg.', 'upperleg01.'], ['bladebone.', 'shoulder01.'], ['collarbone.', 'clavicle.'], ['armbone.', 'upperarm01.'], ['ulnabone.', 'lowerarm01.'], ['radiusbone.', 'lowerarm01.'], ['thighbone.', 'upperleg01.'], ['kneecap.', 'lowerleg01.']]) { // helpers half way round shoulder and hip, see ease(), and the bones of the skeleton
      const b = this.bones.find(b => b.name === on + s); this.bones.push({ name: name + s, parent: b.parent, head: b.head })
    }
    for (const [n, p] of Object.entries(rig.spine)) if (n !== 'skull') this.bones.push({ name: 'v.' + n, parent: 0, head: p })
    for (const { name, foot, head } of footBones(rig)) this.bones.push({ name, parent: this.bones.findIndex(b => b.name === 'foot.' + foot), head })
    this.floor0 = data.floor
    this.ix = Object.fromEntries(this.bones.map((b, i) => [b.name, i]))
    this.H = this.bones.map(b => new V().fromArray(b.head))
    const h = n => this.H[this.ix[n]]
    this.root0 = h('root').clone(); this.hip = h('upperleg01.L').clone().add(h('upperleg01.R')).multiplyScalar(.5).sub(this.root0); this.A = {}; this.len = {}
    this.ac = {} // where the shoulder blade hangs on the clavicle: above the middle of the shoulder joint, a little towards the neck (drawn size)
    for (const s of 'LR') {
      const e = '.' + s, side = s === 'L' ? 1 : -1
      const sh = h('upperarm01' + e), el = h('lowerarm01' + e), wr = h('wrist' + e), hip = h('upperleg01' + e), kn = h('lowerleg01' + e), an = h('foot' + e)
      this.ac[s] = sh.clone().add(new V(-side * .012, .036, 0).multiplyScalar(el.distanceTo(sh) / .27))
      const u = el.clone().sub(sh), f = wr.clone().sub(el), n = u.clone().cross(f)      // n: axis of elbow flexion in the rest shape
      const i = h('finger2-1' + e), m = h('finger3-1' + e), p = h('finger5-1' + e), palm = m.clone().sub(wr)
      const across = i.clone().sub(p)                                                     // little finger to index = forwards when the arm hangs
      const toe = h('toe2-1' + e).clone().sub(an).setY(0)
      this.A['upperArm' + s] = align(DOWN, X.clone().negate(), u, n)
      this.A['foreArm' + s] = align(DOWN, X.clone().negate(), f, n)
      this.A['hand' + s] = align(DOWN, new V(0, 0, 1), palm, across)
      const yaw = align(Y, new V(0, 0, 1), Y, toe), kx = X.clone().applyQuaternion(yaw)
      this.A['thigh' + s] = align(DOWN, X, kn.clone().sub(hip), kx)
      this.A['shin' + s] = align(DOWN, X, an.clone().sub(kn), kx)
      this.A['foot' + s] = yaw; this.A['toes' + s] = yaw
      this.len['arm' + s] = [u.length(), f.length()]; this.len['leg' + s] = [kn.distanceTo(hip), an.distanceTo(kn)]
      this['ankle' + s] = an.y - this.floor0; this['side' + s] = side
    }
    this.armOf = Object.fromEntries([...'LR'].map(s => [s, this.bones.map((b, i) => i).filter(i => { for (; i >= 0; i = this.bones[i].parent) if (i === this.ix['upperarm01.' + s]) return true })]))
    this.count = 0; if (rig?.balls) this.balls = balls(this)
    this.m = this.bones.map(() => new Matrix4()); this.O = this.H.map(v => v.clone()); this.R = this.H.map(() => new Q())
    if (rig) {
      this.axes = {}; for (const s of 'LR') { const at = this.bladeAxes(s); this.axes[s] = { at, back: at.clone().invert(), rest: [0, 0, 0] }; this.axes[s].rest = this.bladeAngles(s, new Q()) }
      this.collar = {}; this.solve(new Pose()); this.collarRest = { ...this.collar }
      this.hang = Object.fromEntries([...'LR'].map(s => [s, this.bladeAngles(s)])); if (rig.muscles) this.muscles = new Muscles(this, Pose)
      if (rig.flesh) {
        this.soft = tissue(this)
        this.solve(this.preset('stand'))
        this.allow = {}
        restLegs(this)
        for (const s of 'LR') for (const t of ['chest','belly']) {
          const c = skinGap(this, 'upper'+s, t, 0)
          if (c) this.allow[c.a+c.b] = -c.gap
        }
        this.solve(new Pose())
      }
    }
  }

  // Copies (comparison and thumbnails) share bind data, never posed points.
  set flesh(value) {
    this.skinBase = value
    this.skinSheet = value?.lateral?.(this)
  }
  get flesh() { return this.skinSheet?.current() ?? this.skinBase }

  /** What moves the shoulder girdle: the arm's direction and the shrug, or what they were when the blade was held. */
  drive(pose, s, upper = pose.q['upperArm' + s], request = pose.girdle[s]) {
    const h = pose.rules.lock['blade' + s], dir = h ? new V(...h.arm) : DOWN.clone().applyQuaternion(upper)
    const more = this.more(pose, s, dir), g = h?.girdle ?? request
    const b = this.limits && (g[0] > 0 || g[1] < 0) && blade(dir, this['side' + s])
    return [dir, girdleWithin(g, b, more, b && (b.up + more) / BLADE_END), more]
  }
  more(pose, s, dir) { const end = pose.rules.cap['ball' + s]; return end === undefined ? 0 : ahead(dir ?? DOWN.clone().applyQuaternion(pose.q['upperArm' + s]), this['side' + s], end) }
  /** Actual change from the relaxed, fitted clavicle, in the last full solve. */
  collarChange(s) {
    const c = this.collar[s], rest = this.collarRest[s]
    return { up: c.up - rest.up, back: c.back - rest.back }
  }
  /** A handle or slider changes the request. Loading, solving and limiting other joints leave it alone. */
  moveGirdle(pose, s, v) {
    const j = 'girdle' + s
    if (this.limits && pose.rules.lock['blade' + s]) return void this.hits.push([j, 'scapula', 'locked', null])
    const was = pose.girdle[s], g = girdleWithin(v)
    pose.girdle[s] = g
    const used = this.drive(pose, s)[1], end = this.drive(pose, s, undefined, [20, -20])[1], c = this.collarChange(s)
    v.forEach((x, i) => {
      const sign = i ? -1 : 1, toward = (x - was[i]) * sign > 0, key = i ? 'back' : 'up'
      const move = i ? x < 0 ? 'retract' : 'protract' : x < 0 ? 'lower' : 'shrug'
      const full = Math.abs(g[i] - used[i]) > .01 && Math.abs(end[i] - used[i]) < .01
      if (this.limits && toward && x * sign > 0 && (full || c[key] >= COLLAR[key] - .01))
        this.hits.push([j, 'girdleHere', move, null])
      else if (Math.abs(x - g[i]) > .3) this.hits.push([j, 'girdle', move, Math.abs(g[i])])
    })
  }
  /** [clavicle, shoulder blade] for the skin, both relative to the ribcage. */
  shoulder(s, dir, [up, fore], more = 0) {
    const k = this['side' + s], b = blade(dir, k)
    return [euler(0, k * (b.back - fore), k * (b.lift + up + more * .3)), this.axes ? this.bladeTurned(s, this.bladeWish(s, dir, [up, fore], more)) : euler(-b.tilt, k * (-b.inward - fore), k * (b.up + up * .5 + more))]
  }
  /** The shoulder blade's own axes (along its spine, up in its plane, square to it) in the rest shape, from three points on the bone. */
  bladeAxes(s) {
    const k = this['side' + s], [corner, root, tip] = this.rig.marks.map(p => new V(...p)), x = corner.clone().sub(root).normalize(), z = corner.clone().sub(tip).cross(root.clone().sub(tip)).normalize()
    if (z.z < 0) z.negate(); const q = new Q().setFromRotationMatrix(new Matrix4().makeBasis(x, z.clone().cross(x), z)); return k > 0 ? q : new Q(q.x, -q.y, -q.z, q.w)
  }
  /** Shoulder blade turned `turn` = [up, tipped back, inwards] degrees from the rest shape, one after the other about its own axes, as the studies count. */
  bladeTurned(s, turn) { const k = this['side' + s], a = this.axes[s], r = a.rest; return new Q().setFromEuler(new Euler(-(r[1] + turn[1]) * D, -k * (r[2] + turn[2]) * D, k * (r[0] + turn[0]) * D, 'YZX')).multiply(a.back) }
  /** What the arm's direction and the shrugged shoulder ask of the blade: [up, tipped back, inwards]. */
  bladeWish(s, dir, [up, fore], more = 0) { const b = blade(dir, this['side' + s]); return [b.up + up * .5 + more, b.tilt, b.inward + fore] }
  /** Turn of every vertebra against the pelvis, and of every neck vertebra against the ribcage. What the raised arms add sits where it was measured. */
  stack(pose) {
    const { arms, tilt, neck: low, nod } = pose.auto, net = arms - tilt, rows = (q, all, set, names, extra) => {
      const order = set === NECK ? NOD : 'YXZ', a = angles(euler(-all).multiply(q), order); let sum = 0; if (set === NECK) set = bentNeck(a[0])
      return names.map((n, i) => euler(sum += extra[n] ?? 0).multiply(level(a, set, i, order)))
    }
    const lift = Object.fromEntries(['T11', 'T10', 'T9', 'T8', 'T7'].map(n => [n, -arms / 5])), left = (net - low + nod) / 2, bow = { C6: low / 4, C5: low / 4, C4: low / 4, C3: low / 4, C2: left, C1: left, skull: -nod }
    const { lumbar, thorax } = pose.rules.lock; let trunk
    if (lumbar || thorax) { // one part is held: each part shares its own movement out as before
      const { low, high } = parts(pose), at = (v, i) => { const set = [v[0] > 0 ? TRUNK.fore : TRUNK.back, TRUNK.turn, TRUNK.side]; return set.map(t => i <= LUMBAR ? t[i] / t[LUMBAR] : (t[i] - t[LUMBAR]) / (1 - t[LUMBAR])) }; let sum = 0
      trunk = spine.TRUNK_BONES.map((n, i) => { sum += lift[n] ?? 0; const l = i <= LUMBAR ? at(low, i) : [1, 1, 1], h = i <= LUMBAR ? [0, 0, 0] : at(high, i); return euler(sum).multiply(euler(...low.map((x, c) => x * l[c] + high[c] * h[c]))) })
    }
    return { trunk: trunk ?? rows(pose.q.chest, -arms, TRUNK, spine.TRUNK_BONES, lift), neck: rows(pose.q.head, net, NECK, spine.NECK_BONES, bow) }
  }
  /** Stacks the vertebrae: each one turns on the disc below it and carries the next. Returns for every bone of the trunk and the neck
   *  its turn, a point it is held by, and where that point is at rest. */
  column(pose, w) {
    const P = this.rig.spine, held = {}, at = new V().fromArray(P.L5).sub(this.root0).applyQuaternion(w.pelvis).add(this.root0).add(pose.root); let last = null
    const add = (n, q) => { const o = new V().fromArray(P[n]); if (last) at.add(o.clone().sub(last[1]).applyQuaternion(last[0])); last = [q, o]; held['v.' + n] = [q, at.clone(), o] }
    const { trunk, neck } = this.stack(pose)
    spine.TRUNK_BONES.forEach((n, i) => add(n, w.pelvis.clone().multiply(trunk[i]))); spine.NECK_BONES.forEach((n, i) => add(n, w.chest.clone().multiply(neck[i])))
    for (const n in FOLLOW) held[n] = FOLLOW[n] ? held['v.' + FOLLOW[n]] : [w.pelvis, this.root0.clone().add(pose.root), this.root0]
    held.spine01 = [w.chest, ...held['v.T4'].slice(1)]; held.head = held['v.skull']; delete held['v.skull']; return held // spine01 carries breast bone, collar bones and shoulder blades
  }
  /** Angles between neighbouring vertebrae: [bend forwards, turn left, lean right], from below. */
  between(pose) {
    const { trunk, neck } = this.stack(pose), row = (names, a) => names.map((n, i) => [n, angles(i ? a[i - 1].clone().invert().multiply(a[i]) : a[i])])
    return [...row(spine.TRUNK_BONES, trunk), ...row(spine.NECK_BONES, neck)]
  }
  /** [up, tipped back, inwards] of the shoulder blade against the ribcage, as it lies now or for the turn `q` from the rest shape. */
  bladeAngles(s, q = this.R[this.ix.spine01].clone().invert().multiply(new Q().setFromRotationMatrix(this.m[this.ix['bladebone.' + s]]))) {
    const k = this['side' + s], e = new Euler().setFromQuaternion(q.clone().multiply(this.axes[s].at), 'YZX'); return [k * e.z / D, -e.x / D, -k * e.y / D]
  }
  /** How far the blade has turned from the hanging arm: as it lies, and as the measured course would have it. */
  bladeTurn(s, pose) {
    const less = (a, b) => a.map((x, i) => x - b[i]), dir = DOWN.clone().applyQuaternion(pose.q['upperArm' + s])
    return { arm: Math.acos(clamp(-dir.y, -1, 1)) / D, now: less(this.bladeAngles(s), this.hang[s]), goal: less(this.bladeWish(s, ...this.drive(pose, s)), this.bladeWish(s, DOWN, [0, 0])) }
  }

  /** World rotations and positions of all bones. */
  solve(pose) {
    const w = pose.world(), I = new Q(), inv = {}
    for (const j in this.A) inv[j] = w[j].clone().multiply(this.A[j].clone().invert())
    const mix = (a, b, t) => a.clone().slerp(b, t)
    // a limb's first bone turns less about its own axis than the second, so the skin at shoulder and hip does not wring
    const part = (parent, full, rest, t) => {
      const r = parent.clone().invert().multiply(full), d = rest.clone().applyQuaternion(r), swing = new Q().setFromUnitVectors(rest, d)
      return parent.clone().multiply(swing.clone().multiply(mix(I, swing.clone().invert().multiply(r), t)))
    }
    const set = (n, q) => { const i = this.ix[n]; if (i !== undefined) this.R[i].copy(q) }
    set('root', w.pelvis)
    const held = this.column(pose, w); set('spine01', w.chest); set('head', w.head)
    const drives = {}
    for (const s of 'LR') {
      const e = '.' + s, dir = n => this.H[this.ix[n[1] + e]].clone().sub(this.H[this.ix[n[0] + e]]).normalize()
      drives[s] = this.drive(pose, s)
      const [collar, scapula] = this.shoulder(s, ...drives[s])
      set('clavicle' + e, w.chest.clone().multiply(collar)); set('shoulder01' + e, w.chest.clone().multiply(scapula))
      const ar = dir(['upperarm01', 'lowerarm01']), lr = dir(['upperleg01', 'lowerleg01']), fr = dir(['lowerarm01', 'wrist'])
      set('upperarm01' + e, part(w.chest, inv['upperArm' + s], ar, .35)); set('upperarm02' + e, part(w.chest, inv['upperArm' + s], ar, .85))
      const fa = inv['foreArm' + s], rel = fa.clone().invert().multiply(inv['hand' + s])
      const along = fr.clone().multiplyScalar(rel.x * fr.x + rel.y * fr.y + rel.z * fr.z), tw = new Q(along.x, along.y, along.z, rel.w).normalize()
      set('lowerarm01' + e, fa.clone().multiply(mix(I, tw, .15))); set('lowerarm02' + e, fa.clone().multiply(mix(I, tw, .7))); set('wrist' + e, inv['hand' + s])
      set('armbone' + e, inv['upperArm' + s]); set('thighbone' + e, inv['thigh' + s]); set('ulnabone' + e, fa); set('kneecap' + e, mix(inv['thigh' + s], inv['shin' + s], .8)); set('radiusbone' + e, fa.clone().multiply(tw))
      set('pelvis' + e, w.pelvis); set('upperleg01' + e, part(w.pelvis, inv['thigh' + s], lr, .4)); set('upperleg02' + e, part(w.pelvis, inv['thigh' + s], lr, .9))
      const half = (a, b) => mix(this.R[this.ix[a + e]], this.R[this.ix[b + e]], .5); set('midarm' + e, half('shoulder01', 'upperarm01')); set('midleg' + e, half('pelvis', 'upperleg01'))
      set('lowerleg01' + e, inv['shin' + s]); set('lowerleg02' + e, inv['shin' + s]); set('foot' + e, inv['foot' + s])
      for (let i = 1; i < 6; i++) set(`toe${i}-1${e}`, inv['toes' + s])
      const tool = grips(this, pose.tool, s)
      const fingers = tool ? turns(this, s, tool.angles) : pose.fist?.[s] && !occupied(pose,s) ? fistTurns(this, s, pose.fist[s], pose.grip[s], pose.handShape?.[s]) : null
      if (fingers) fingers.forEach((d, f) => d.forEach((q, k) => set(`finger${f + 1}-${k + 1}${e}`, inv['hand' + s].clone().multiply(q)))) // round a thing, see hold.js
      else {
        const g = pose.grip[s], A = this.A['hand' + s], hinge = new V(0, 0, -this['side' + s]).applyQuaternion(A) // finger flexion: towards the palm
        for (let f = 2; f < 6; f++) for (let k = 1; k < 4; k++) set(`finger${f}-${k}${e}`, inv['hand' + s].clone().multiply(new Q().setFromAxisAngle(hinge, D * g * [68, 160, 235][k - 1])))
        const th = new V(0, -1, 0).applyQuaternion(A)
        for (let k = 1; k < 4; k++) set(`finger1-${k}${e}`, inv['hand' + s].clone().multiply(new Q().setFromAxisAngle(th, D * g * 38 * this['side' + s])).multiply(new Q().setFromAxisAngle(hinge, D * g * [10, 45, 85][k - 1])))
      }
    }
    this.bones.forEach((b, i) => {
      if (b.parent < 0) this.O[i].copy(this.root0).add(pose.root)
      else this.O[i].copy(this.H[i]).sub(this.H[b.parent]).applyQuaternion(this.R[b.parent]).add(this.O[b.parent])
      if (held[b.name]) { const [q, p, o] = held[b.name]; this.R[i].copy(q); this.O[i].copy(this.H[i]).sub(o).applyQuaternion(q).add(p) }
      if (b.name.startsWith('shoulder01')) { // the blade turns about that point. Turned about the bone's own head it would lever the joint out of the body
        const a = this.ac[b.name.at(-1)], c = b.parent; this.O[i].copy(a).sub(this.H[c]).applyQuaternion(this.R[c]).add(this.O[c]).add(this.H[i].clone().sub(a).applyQuaternion(this.R[i]))
      }
      const s = b.name.at(-1), end = { lowerarm01: ['upperarm01.', 'upperArm'], wrist: ['lowerarm01.', 'foreArm'], lowerleg01: ['upperleg01.', 'thigh'] }[b.name.slice(0, -2)]
      if (end) { const o = this.ix[end[0] + s]; this.O[i].copy(this.H[i]).sub(this.H[o]).applyQuaternion(inv[end[1] + s]).add(this.O[o]) } // elbow, wrist and knee do not feel how the twist is shared out
    })
    const lay = i => this.m[i].makeRotationFromQuaternion(this.R[i]).setPosition(this.H[i].clone().applyQuaternion(this.R[i]).negate().add(this.O[i]))
    this.bones.forEach((_, i) => lay(i))
    if (this.rig?.foot) for (const s of 'LR') this.underfoot(pose, s, lay)
    if (this.rig) for (const s of 'LR') { // the knee cap goes round the end of the thigh bone and comes closer to the joint in a deep bend
      const i = this.ix['kneecap.' + s], k = this.ix['lowerleg01.' + s], c = this.rig.cap, far = new V(this['side' + s] * c[0], c[1], c[2]).sub(this.H[k]).applyQuaternion(this.R[i]); this.O[i].copy(this.O[k]).addScaledVector(far, -.3 * smooth(bendOf(pose.q['shin' + s]), 0, 120)); lay(i)
    }
    if (this.rig && !this.quick) for (const s of 'LR') { // the arm hangs on the socket of the shoulder blade, and its skin goes along
      const by = this.shoulderBlade(s, pose, drives[s]); this.armOf[s].forEach(i => { this.O[i].add(by); lay(i) }); for (const [n, on] of [['armbone.', 'upperarm01.'], ['ulnabone.', 'lowerarm01.']]) { this.O[this.ix[n + s]].copy(this.at(on + s)); lay(this.ix[n + s]) } this.O[this.ix['midarm.' + s]].addScaledVector(by, .5); lay(this.ix['midarm.' + s]); this.armBones(s)
    }
    for (const s of 'LR') this.armSkin(s, pose, w.chest)
    this.count++; return w
  }
  /** Skin only, after the socket, elbow and hand are fixed. Measure twist from the gauge's zero, including overhead. */
  armSkin(s, pose, chest) {
    const joint = 'upperArm' + s, k = this['side' + s], q = pose.q[joint], bind = this.A[joint].clone().invert()
    const zero = armAt(armOf(q, k).dir, 0, k).multiply(bind), full = q.clone().multiply(bind)
    const part = t => chest.clone().multiply(zero.clone().slerp(full, t))
    const i = this.ix['upperarm01.' + s], j = this.ix['upperarm02.' + s], mid = this.ix['midarm.' + s]
    const lay = (a, r, at) => this.m[a].makeRotationFromQuaternion(r).setPosition(at.clone().sub(this.H[a].clone().applyQuaternion(r)))
    const first = part(.35)
    lay(i, first, this.O[i])
    lay(j, part(.85), this.H[j].clone().applyMatrix4(this.m[i]))
    lay(mid, this.R[this.ix['shoulder01.' + s]].clone().slerp(first, .5), this.O[mid])
  }
  /** Millimetres by which the arch stands higher than at rest: [from the toes, from the heel]. */
  arch(pose, s) { return [windlass(-bendOf(pose.q['toes' + s]), pose.pin[s]), -sunk(pose.tread[s][0])] }
  /** Places the parts of the foot below the ankle, see foot.js. The sole is what stays, so seen from the ankle all of it moves the other way. */
  underfoot(pose, s, lay) {
    const roll = pose.tread[s][0], [a, b] = this.arch(pose, s), rise = (a + b) / 1000, f = this.ix['foot.' + s]
    const { ankle, ...parts } = footShape(this, s, roll, rise), put = (i, q, by) => { this.R[i].copy(this.R[f]).multiply(q); this.O[i].copy(this.H[i]).add(by).sub(ankle).applyMatrix4(this.m[f]); lay(i) }
    for (const [n, [q, by]] of Object.entries(parts)) put(this.ix[n + '.' + s], q, by)
    for (let n = 1; n < 6; n++) { const i = this.ix[`toe${n}-1.${s}`]; this.O[i].copy(this.H[i]).sub(ankle).applyMatrix4(this.m[f]); lay(i); const t = this.ix[`tip${n}.${s}`]; this.R[t].copy(this.R[i]); this.O[t].copy(this.H[t]).sub(ankle).applyMatrix4(this.m[f]); lay(t) }
  }
  /** Where the ankle is against its place over a foot at rest, in the world, for a foot turned by `foot`. */
  ankleOff(pose, s, foot) { if (!this.rig?.foot) return new V(); const [a, b] = this.arch(pose, s); return footShape(this, s, pose.tread[s][0], (a + b) / 1000).ankle.applyQuaternion(foot.clone().multiply(this.A['foot' + s].clone().invert())) }
  /** Lays the shoulder blade on the ribs. A blade that turned at the skin's shoulder with the measured angles would leave the ribs. So the measured turn
   *  is the wish, and the blade gives way to the ribs as little as it can: it turns a little differently, and the joint moves by a centimetre or two.
   *  The collar bone keeps its length exactly. Returns how far the arm has to move so that its head sits in the socket. */
  shoulderBlade(s, pose, drive = this.drive(pose, s)) {
    const { rig, ix, H, m } = this, k = this['side' + s], h = new V(k * this.rig.socket[0], this.rig.socket[1], this.rig.socket[2]), trunk = m[ix['spine01']], back = trunk.clone().invert()
    const joint = this.O[ix['upperarm01.' + s]].clone().applyMatrix4(back).add(h).sub(H[ix['upperarm01.' + s]]), wish = this.bladeWish(s, ...drive)
    const roll = blade(drive[0], k).roll
    const touch = rig.touch.map(p => new V(k * p[0], p[1], p[2]).sub(h)), [ex, ey, ez, rx, ry, rz] = rig.egg
    const gap = p => { const x = (k * p.x - ex) / rx, y = (p.y - ey) / ry, z = (p.z - ez) / rz, f = Math.hypot(x, y, z); return (f - 1) * f / Math.hypot(x / rx, y / ry, z / rz) } // how far a point is outside the ribs, taken as an egg shape
    const [c0, c1] = rig.collar.map(p => new V(k * p[0], p[1], p[2])), hang = c1.clone().sub(h), long = c1.distanceTo(c0)
    const v = [0, 0, 0, 0, 0, 0], M = v.length, loose = [4, 20, 2, .02, .015, .012], q = new Q(), at = new V(), p = new V() // tilt, inward, up (degrees), joint inwards, forwards and up (m)
    const lay = v => { q.copy(this.bladeTurned(s, [wish[0] + v[2], wish[1] - v[0], wish[2] - v[1]])); at.set(joint.x - k * v[3], joint.y + v[5], joint.z + v[4]) }
    const off = v => { lay(v); return [...touch.map(c => { const d = gap(p.copy(c).applyQuaternion(q).add(at)) - .012; return d / (d < 0 ? .004 : .009) }), (p.copy(hang).applyQuaternion(q).add(at).distanceTo(c0) - long) / .002, ...v.map((x, i) => x / loose[i])] }
    let r = off(v), cost = r.reduce((t, x) => t + x * x, 0), damp = .01
    for (let n = 0; n < 40 && damp < 1e6; n++) { // least squares (Levenberg-Marquardt), run to the end so that the blade does not twitch from one pose to the next
      const J = v.map((x, i) => { const w = [...v], e = loose[i] * 1e-3; w[i] += e; return off(w).map((y, a) => (y - r[a]) / e * loose[i]) }), grad = J.map(a => a.reduce((t, x, c) => t + x * r[c], 0)), sq = J.map(a => J.map(b => a.reduce((t, x, c) => t + x * b[c], 0)))
      let gain = 0
      while (damp < 1e6) {
        const A = sq.map((row, i) => [...row.map((x, j) => i === j ? x * (1 + damp) : x), -grad[i]])
        for (let i = 0; i < M; i++) for (let j = 0; j < M; j++) if (j !== i) { const f = A[j][i] / A[i][i]; for (let c = i; c <= M; c++) A[j][c] -= f * A[i][c] }
        const w = v.map((x, i) => x + A[i][M] / A[i][i] * loose[i]), r2 = off(w), c2 = r2.reduce((t, x) => t + x * x, 0)
        if (c2 < cost) { gain = cost - c2; w.forEach((x, i) => { v[i] = x }); r = r2; cost = c2; damp = Math.max(damp / 5, 1e-6); break }
        damp *= 5
      }
      if (gain < 1e-7) break
    }
    // The fit itself can lift the outer end. Keep it on the clavicle's sphere and move the blade and socket together.
    lay(v); p.copy(hang).applyQuaternion(q).add(at).sub(c0)
    const up = Math.atan2(p.y, Math.hypot(p.x, p.z)) / D, rear = Math.atan2(-p.z, k * p.x) / D, rest = this.collarRest?.[s]
    const u = this.limits ? easeEnd(up, rest.up + COLLAR.up) : up, a = this.limits ? easeEnd(rear, rest.back + COLLAR.back) : rear
    this.collar[s] = { up: u, back: a }
    if (u === up && a === rear) at.addScaledVector(p, long / p.length() - 1)
    else {
      const r = long * Math.cos(u * D)
      at.sub(p).add(p.set(k * r * Math.cos(a * D), long * Math.sin(u * D), -r * Math.sin(a * D)))
    }
    const place = m[ix['bladebone.' + s]].makeRotationFromQuaternion(q).setPosition(h.clone().applyQuaternion(q).negate().add(at)).premultiply(trunk)
    this.rod('collarbone.' + s, c0, c1, c0.clone().applyMatrix4(trunk), c1.clone().applyMatrix4(place), this.R[ix['spine01']].clone().multiply(euler(-roll)))
    this.fit = { ...this.fit, [s]: v }
    const skin = H[ix['upperarm01.' + s]]; return h.clone().applyMatrix4(place).add(skin.clone().sub(h).applyQuaternion(this.R[ix['armbone.' + s]])).sub(this.O[ix['upperarm01.' + s]])
  }
  /** Lays a stiff bone with the ends a, b so that a comes to A and b points to B: turned by `turn` first, then the shortest way. */
  rod(name, a, b, A, B, turn) {
    const r = new Q().setFromUnitVectors(b.clone().sub(a).normalize().applyQuaternion(turn), B.clone().sub(A).normalize()).multiply(turn), i = this.ix[name]
    this.R[i].copy(r); this.m[i].makeRotationFromQuaternion(r).setPosition(a.clone().applyQuaternion(r).negate().add(A))
  }
  /** Ulna: turns with the elbow only. Radius: its head stays by the ulna, its other end goes round the ulna with the hand. */
  armBones(s) {
    const { ix, H, O, R } = this, [a, b] = this.rig.radius.map(p => new V(this['side' + s] * p[0], p[1], p[2])), el = ix['lowerarm01.' + s], wr = ix['wrist.' + s], turn = R[ix['radiusbone.' + s]].clone()
    this.rod('radiusbone.' + s, a, b, a.clone().sub(H[el]).applyQuaternion(R[ix['ulnabone.' + s]]).add(O[el]), b.clone().sub(H[wr]).applyQuaternion(turn).add(O[wr]), turn)
  }
  /** Clothes round the shoulder move with the skin that lies below them, so that it does not come out at the sleeve. `skin` = its eased { J, W, P }. */
  cling(J, W, P, skin) {
    const size = this.len.armL[0] / .27, heads = [...'LR'].map(s => this.H[this.ix['upperarm01.' + s]]), far = (Q, i) => Math.min(...heads.map(h => Math.hypot(Q[i * 3] - h.x, Q[i * 3 + 1] - h.y, Q[i * 3 + 2] - h.z))) / size, B = this.bones.length
    const near = []; for (let i = 0; i < skin.P.length / 3; i++) if (far(skin.P, i) < .42) near.push(i)
    for (let i = 0; i < P.length / 3; i++) {
      const go = 1 - smooth(far(P, i), .26, .36); if (go <= 0) continue
      const best = [] // the six closest points of the skin
      for (const k of near) { const x = skin.P[k * 3] - P[i * 3], y = skin.P[k * 3 + 1] - P[i * 3 + 1], z = skin.P[k * 3 + 2] - P[i * 3 + 2], d = x * x + y * y + z * z; if (best.length < 6 || d < best[5][0]) { best.push([d, k]); best.sort((a, b) => a[0] - b[0]); if (best.length > 6) best.pop() } }
      const w = new Float32Array(B), all = best.reduce((n, [d]) => n + 1 / (d + 1e-5), 0)
      for (const [d, k] of best) for (let c = 0; c < 4; c++) w[skin.J[k * 4 + c]] += skin.W[k * 4 + c] / 255 * go / (d + 1e-5) / all
      for (let c = 0; c < 4; c++) w[J[i * 4 + c]] += W[i * 4 + c] / 255 * (1 - go)
      const top = [...w.keys()].sort((a, b) => w[b] - w[a]).slice(0, 4), sum = top.reduce((n, j) => n + w[j], 0); let rest = 255
      top.forEach((j, c) => { J[i * 4 + c] = j; W[i * 4 + c] = Math.round(w[j] / sum * 255); rest -= W[i * 4 + c] }); W[i * 4] += rest
    }
  }
  /** Widens the band round the shoulder in which skin follows both trunk and arm, so that no corner stands out at the armpit when the arm is up. */
  soften(J, W, P, F, rounds) {
    fingerSkin(this, J, W, P, F)
    const N = P.length / 3, same = new Map(), id = new Int32Array(N), near = new Float32Array(N), hub = [...'LR'].map(s => this.H[this.ix['upperarm01.' + s]]), size = this.len.armL[0] / .27
    for (let i = 0; i < N; i++) { // corners at one place (texture seams) count as one
      const k = [0, 1, 2].map(c => Math.round(P[i * 3 + c] * 1e4)).join(); id[i] = same.get(k) ?? (same.set(k, i), i)
      near[i] = Math.max(...hub.map(h => smooth(-Math.hypot(P[i * 3] - h.x, P[i * 3 + 1] - h.y, P[i * 3 + 2] - h.z) / size, -.25, -.13)))
    }
    const link = new Map(), add = (a, b) => { if (near[a] || near[b]) (link.get(a) ?? link.set(a, new Set()).get(a)).add(b) }
    for (let f = 0; f < F.length; f += 3) for (let c = 0; c < 3; c++) { const a = id[F[f + c]], b = id[F[f + (c + 1) % 3]]; if (a !== b) { add(a, b); add(b, a) } }
    const B = this.bones.length; let now = new Map(); for (const a of link.keys()) { const w = new Float32Array(B); for (let c = 0; c < 4; c++) w[J[a * 4 + c]] += W[a * 4 + c]; now.set(a, w) }
    // the cap of the deltoid hangs on the shoulder blade: what lies above the joint does not turn with the arm, it follows from about 9 cm down the arm
    const arm = this.bones.map(b => /^(upperarm|lowerarm|wrist)/.test(b.name))
    for (const [a, w] of now) {
      if (!near[a]) continue; const s = P[a * 3] > 0 ? 'L' : 'R', h = this.H[this.ix['upperarm01.' + s]], u = this.H[this.ix['lowerarm01.' + s]].clone().sub(h).normalize()
      const deep = u.dot(new V(P[a * 3], P[a * 3 + 1], P[a * 3 + 2]).sub(h)) / size, most = 255 * smooth(deep, -.03, .085); let has = 0; for (let j = 0; j < B; j++) if (arm[j]) has += w[j]
      if (has > most) { const k = 1 - near[a] * (1 - most / has); for (let j = 0; j < B; j++) if (arm[j]) w[j] *= k; w[this.ix['shoulder01.' + s]] += has * (1 - k) }
    }
    // the side of the chest under the armpit lies over the shoulder blade and the latissimus: part of it goes along when the blade turns up
    for (const [a, w] of now) {
      if (!near[a]) continue; const s = P[a * 3] > 0 ? 'L' : 'R', h = this.H[this.ix['upperarm01.' + s]], x = Math.abs(P[a * 3]) / Math.abs(h.x), y = (P[a * 3 + 1] - h.y) / size, z = (P[a * 3 + 2] - h.z) / size
      const go = .55 * smooth(x, .4, .85) * smooth(-y, 0, .06) * smooth(y, -.24, -.12) * (1 - smooth(z, .03, .08)); let torso = 0
      for (let j = 0; j < B; j++) if (/^(spine|breast|clavicle)/.test(this.bones[j].name)) { torso += w[j] * go; w[j] *= 1 - go }
      w[this.ix['shoulder01.' + s]] += torso
    }
    for (let n = 0; n < rounds; n++) {
      const next = new Map(); for (const [a, w] of now) { const t = near[a] * .6; if (!t) { next.set(a, w); continue } const o = new Float32Array(B), l = link.get(a); let k = 0; for (const b of l) { const v = now.get(b); if (v) { k++; for (let j = 0; j < B; j++) o[j] += v[j] } } for (let j = 0; j < B; j++) o[j] = w[j] * (1 - t) + o[j] / k * t; next.set(a, o) }
      now = next
    }
    for (let i = 0; i < N; i++) {
      if (!near[i]) continue; const w = now.get(id[i]); if (!w) continue
      const top = [...w.keys()].sort((a, b) => w[b] - w[a]).slice(0, 4), sum = top.reduce((a, j) => a + w[j], 0); let left = 255
      for (let c = 3; c >= 0; c--) { J[i * 4 + c] = top[c]; W[i * 4 + c] = c ? Math.round(w[top[c]] / sum * 255) : left; left -= W[i * 4 + c] }
    }
  }
  /** Where the skin of the trunk goes over into a limb, part of its weight moves to the helper half way round the joint.
   *  Without it the skin collapses when the arm goes overhead, and the shoulder looks out of joint. Changes four indices and weights (0-255) per corner. */
  ease(J, W, P, F, rounds = 14) {
    this.soften(J, W, P, F, rounds)
    const kind = this.bones.map(b => { const m = /^(upperarm|lowerarm|wrist|finger|metacarpal|upperleg|lowerleg|foot|toe|midarm|midleg).*\.([LR])$/.exec(b.name); return m ? (/arm|wrist|finger|meta/.test(m[1]) ? 'arm.' : 'leg.') + m[2] : '' })
    for (let i = 0; i < W.length; i += 4) {
      const of = {}; let trunk = 0; for (let c = 0; c < 4; c++) { const w = W[i + c], k = kind[J[i + c]]; if (!w) continue; if (k) of[k] = (of[k] ?? 0) + w; else trunk += w }
      const limb = Object.keys(of).sort((a, b) => of[b] - of[a])[0]; if (!limb || !trunk) continue
      let m = Math.min(trunk, of[limb])
      if (limb.startsWith('arm')) { // the armpit is a hollow: there the skin may draw in, or it would stand out as a corner under the raised arm
        const s = limb.at(-1), h = this.H[this.ix['upperarm01.' + s]], u = this.H[this.ix['lowerarm01.' + s]].clone().sub(h).normalize(), n = new V(-this['side' + s], 0, 0); n.addScaledVector(u, -n.dot(u)).normalize()
        m *= 1 - .6 * smooth(n.dot(new V(P[i / 4 * 3], P[i / 4 * 3 + 1], P[i / 4 * 3 + 2]).sub(h)), 0, .05)
      }
      const list = [[this.ix['mid' + limb], 2 * m]]
      for (let c = 0; c < 4; c++) { const w = W[i + c], k = kind[J[i + c]]; if (w) list.push([J[i + c], k === limb ? w * (1 - m / of[limb]) : k ? w : w * (1 - m / trunk)]) }
      list.sort((a, b) => b[1] - a[1]); const top = list.slice(0, 4), sum = top.reduce((a, x) => a + x[1], 0); let left = 255
      for (let c = 3; c >= 0; c--) { const x = top[c]; J[i + c] = x ? x[0] : 0; W[i + c] = c ? x ? Math.round(x[1] / sum * 255) : 0 : left; left -= W[i + c] }
    }
    this.roundFold(J, W, P)
    footSkin(this, J, W, P)
  }
  // Soften the mid-arm weight step at the short anterior axillary edge.
  // Bind landmarks in metres, shared by both variants of the female mesh.
  roundFold(J, W, P) {
    for (let i = 0; i < P.length; i += 3) {
      if (Math.abs(P[i + 1] - .333) > .008 || Math.hypot(Math.abs(P[i]) - .152, P[i + 1] - .333, P[i + 2] - .074) >= .008) continue
      const j = i / 3 * 4, side = P[i] > 0 ? 'L' : 'R'
      if (J[j] !== this.ix['midarm.' + side] || J[j + 1] !== this.ix['shoulder01.' + side]) continue
      if (P[i + 1] > .333) {
        const t = Math.round(.025 * W[j])
        W[j] -= t; W[j + 1] += t
      } else if (J[j + 2] === this.ix.spine02 && J[j + 3] === this.ix.spine01) {
        // Return the excess shoulder share to mid-arm and both trunk influences.
        const t = Math.round(.57 * W[j + 1]), arm = Math.round(.375 * t)
        const upper = Math.round((t - arm) * W[j + 2] / (W[j + 2] + W[j + 3]))
        W[j] += arm; W[j + 1] -= t; W[j + 2] += upper; W[j + 3] += t - arm - upper
      }
    }
  }
  at(n) { return this.O[this.ix[n]].clone() }
  /** A point given in the rest shape, carried by a bone. */
  carry(bone, p) { return p.clone().applyMatrix4(this.m[this.ix[bone]]) }

  /** What a joint's limit depends on in this pose. */
  state(pose, j) {
    const s = j.at(-1), { lock, cap } = pose.rules, own = {}; if (lock[j]) own.lock = new Q(...lock[j]); if (cap[j] !== undefined) own.cap = cap[j]
    if (j === 'chest' && (lock.lumbar || lock.thorax)) {
      if (lock.lumbar && lock.thorax) own.lock = euler(-pose.auto.arms).multiply(euler(...lock.lumbar.map((x, i) => x + lock.thorax[i])))
      else { const low = !lock.lumbar, held = [...(lock.lumbar ?? lock.thorax)]; held[0] -= pose.auto.arms; own.part = { share: ['fore', 'back', 'turn', 'side'].map(k => low ? TRUNK[k][LUMBAR] : 1 - TRUNK[k][LUMBAR]), held } }
    }
    if (j.startsWith('upperArm')) {
      const held = lock['blade' + s], give = held ? blade(new V(0, 1, 0), this['side' + s]).up - blade(new V(...held.arm), this['side' + s]).up : 0 // a blade that is held takes its share of a full raise away
      return { ...own, high: 180 - (lock.thorax && !pose.rules.still ? RAISED.arms[1] : pose.auto.arms) + pose.auto.tilt - 23.6 * smooth(lock.thorax ? lock.thorax[0] : angles(pose.q.chest)[0], 5, 30) - give, ...(cap['ball' + s] !== undefined && !held && { cap: Math.min(own.cap ?? 999, stiffTop(DOWN.clone().applyQuaternion(pose.q[j]), this['side' + s], cap['ball' + s])) }) }
    }
    const by = this.muscles, tilt = Math.max(0, pose.auto[s] ?? 0)
    if (j.startsWith('thigh') || j.startsWith('foot')) return { ...own, by, knee: bendOf(pose.q['shin' + s]), loaded: pose.pin[s], tilt, give: (SHARE.shin + SHARE.thigh) * pose.tread[s][0] }
    if (j.startsWith('shin')) return { ...own, by, hip: hipBend(pose, s), loaded: pose.pin[s] }
    if (j.startsWith('toes')) return { ...own, by, loaded: pose.pin[s], ankle: -angles(pose.q['foot' + s])[0] }
    if (j.startsWith('foreArm')) return { ...own, most: () => by.elbowMost(pose, s) }
    return own
  }
  /** Brings every joint inside its limits. What was in the way is noted in `hits`. */
  enforce(pose, only = ORDER) {
    for (const j of only) { const c = within(j, pose.q[j], this.state(pose, j)); if (c.hits.length || j.startsWith('upperArm')) { pose.q[j].copy(c.q); this.hits.push(...c.hits.map(h => [j, ...h])) } }
    for (const s of 'LR') if (only.includes('hand' + s) && this.muscles && !grips(this, pose.tool, s)) pose.grip[s] = Math.max(pose.grip[s], this.muscles.gripLeast(pose, s)) // a wrist bent far back closes the fingers
    return pose
  }
  excess(pose, joints = JOINTS) { return Math.max(...joints.map(j => excess(j, pose.q[j], this.state(pose, j)))) }

  /** Apply the editor's rules to a restored pose. Free editing keeps every value. */
  tidy(pose) {
    if (!this.limits) return
    this.enforce(pose)
    return this.clear(pose)
  }

  /** Align the skin to the floor and determine support, then solve under
   *  those limits. align() translates and sets pins once, without clamping.
   *  A new support state changes ankle, toe and knee limits together. */
  settle(pose, align, onLimited) {
    const met = []
    align()
    if (!this.limits) return { met, passes: 0 }
    for (let passes = 1; passes <= 3; passes++) {
      const support = { ...pose.pin }
      this.enforce(pose)
      if (passes === 1) onLimited?.(pose)
      const result = this.clear(pose)
      met.push(...result.met)
      align()
      if (support.L === pose.pin.L && support.R === pose.pin.R) return { ...result, met, passes }
      if (passes === 3) {
        // Prefer the measured support when it satisfies both constraints.
        // Otherwise keep the support for which the last pass was solved.
        this.solve(pose)
        if (this.excess(pose) > .5 || this.overlap() > result.left || skinNear(this, -.001, true).length) {
          pose.pin = support
          this.solve(pose)
        }
        return { ...result, met, passes, fallback: true }
      }
    }
  }

  /** How deep the deepest pair of bones lies in each other (m), in the pose solved last. */
  overlap() { return Math.max(0, ...near(this).map(c => -c.gap)) }
  /** Least angular correction with a soft wrist position target. Each contact
   *  is a one-sided constraint. Moving away from one may already clear another. */
  freeArm(pose, w, s, contacts, line, end, room) {
    const up = 'upperArm'+s, low = 'foreArm'+s, hand = 'hand'+s, lock = pose.rules.lock
    const rows = [], q = Array(7).fill(0)
    for (const c of contacts) {
      const owns = p => /^(upper|fore|palm|shoulder|ulna|radius|hand)/.test(p) && p.endsWith(s)
      const mine = owns(c.a), name = mine ? c.a : c.b, d = mine ? c.way : c.way.clone().negate()
      const r = line(c.at, d, !/^(upper|shoulder)/.test(name))
      if (lock[up] || owns(c.a) && owns(c.b)) r.fill(0,0,3)
      if (lock[low]) r[3] = 0
      const wrist = /^(palm|hand)/.test(name) && !lock[hand] ? c.at.clone().sub(end).cross(d) : new V()
      r.push(...wrist.toArray())
      rows.push({r, need: Math.min(.045,((c.skin ? -.00045 : room)-c.gap)*(c.share??1)), push:0})
    }
    const E = [X,Y,new V(0,0,1)].map(d => line(end,d,true))
    const H = [0,1,2,3].map(i => [0,1,2,3].map(j =>
      (i===j ? 1 : 0) + (lock[up] || lock[low] ? 0 : 80)*E.reduce((t,r)=>t+r[i]*r[j],0)))
    const inverse = linear(H,[0,1,2,3].map(i => rows.map(a => a.r[i])))
    const dot = (a,b) => a.reduce((t,x,i)=>t+x*b[i],0)
    rows.forEach((a,i)=>{
      a.dir = [...inverse.map(r=>r[i]), ...a.r.slice(4)]
      a.norm = dot(a.dir,a.r)+.0001
    })
    for (let i=0;i<6;i++) for (const a of rows) {
      const step = Math.max(-a.push,(a.need-dot(a.r,q))/a.norm)
      a.push += step
      for (let j=0;j<q.length;j++) q[j]+=step*a.dir[j]
    }
    const f = Math.min(1,.22/(Math.hypot(...q)||1))
    const turn = (joint, offset) => {
      const axis = new V().fromArray(q,offset), angle = axis.length()
      if (angle>1e-8) pose.q[joint].copy(w[PARENT[joint]].clone().invert().multiply(new Q().setFromAxisAngle(axis.normalize(),angle*f)).multiply(w[joint]))
    }
    turn(up,0); turn(hand,4)
    if (!lock[low]) pose.q[low].copy(euler(bendOf(pose.q[low])+q[3]*f/D))
    const had = this.hits; this.hits = []; this.enforce(pose,[up,low,hand]); this.hits = had
  }
  // With both soles down the targets themselves can overlap. Slide across
  // the feet rather than following a local normal into the next toe.
  slideFeet(pose, w, c, movers, room) {
    const across = X.clone().applyQuaternion(w.footL).add(X.clone().applyQuaternion(w.footR)).setY(0)
    if (across.lengthSq()<.01) across.copy(X).applyQuaternion(w.pelvis).setY(0)
    const normal=c.way.clone().setY(0)
    if ((c.gap>-.01 || c.legs && !(c.a.startsWith('sole')&&c.b.startsWith('sole'))) && normal.lengthSq()>.04) across.copy(normal)
    across.normalize()
    const step = Math.min(.024,(room-c.gap)/Math.max(.5,normal.dot(across)))/movers.length
    const targets = movers.map(l=>{
      const s=l.at(-1)
      return [s,this.at('foot.'+s).addScaledVector(across,this['side'+s]*step)]
    })
    const notes=this.hits
    this.hits=[]
    for (const [s,to] of targets) {
      const foot=w['foot'+s], before=pose.clone()
      this.reach(pose,'leg',s,to,null,foot)
      this.holdFoot(pose,s,foot)
      if (Math.abs(this.at('foot.'+s).y-to.y)>.0001 || this.excess(pose,['thigh'+s,'shin'+s,'foot'+s,'toes'+s])>.5)
        pose.q=before.q
    }
    this.hits=notes
  }
  /** Moves arms and free legs out of contact with skin and bones, as little as it takes, and with hand or foot kept where they are if
   *  another way round is there. `first` = the limb that was moved ('armL', 'legR'), it gives way if two limbs meet. `room` = metres to leave between.
   *  Joint limits and held joints stay in force. Returns the deepest overlap that is left (m) and what touched. */
  clear(pose, options = {}) {
    const { room = .0005, limbs = ['armL','armR','legL','legR'] } = options
    // A trial with just one permitted limb already has a leading side.
    const first = options.first || (limbs.length === 1 ? limbs[0] : '')
    const start = this.limits && this.soft && !options.drag ? pose.clone() : null
    // trial.hang explicitly requests bone clearance for a hanging arm
    // while the trial itself is solving without joint limits.
    if (!this.limits && !options.limbs) { this.solve(pose); return {left:0,met:[]} }
    const world=options.world??this.solve(pose)
    const feet=pose.pin.L && pose.pin.R ? [this.at('foot.L'),this.at('foot.R')] : null
    const report=r=>{
      if (feet) r.slide=Object.fromEntries([...'LR'].map((s,i)=>[s,this.at('foot.'+s).sub(feet[i])]))
      return r
    }
    let result = this.separate(pose, first, room, limbs, world)
    if (!start || !result.met.some(c=>c.skin && !c.legs)) return report(result)

    // A saved pose may already straddle two surfaces. If local normals oppose
    // each other, try nearby shoulder directions, retaining only feasible poses.
    const arms = [...'LR'].filter(s => limbs.includes('arm'+s) && result.met.some(c=>c.skin && [c.a,c.b].some(n=>/^(upper|palm|fore|shoulder)/.test(n) && n.endsWith(s))))
    const displacement = p => arms.reduce((sum,s)=>sum+['upperArm','foreArm','hand'].reduce((a,j)=>a+start.q[j+s].angleTo(p.q[j+s])**2,0),0)
    // A forearm buried between thigh and torso can move the wrist far
    // even with little joint rotation. Include such starts in the trials.
    const buried = !first && arms.some(s=>{
      const fore = result.met.filter(c=>c.a==='fore'+s)
      return fore.some(c=>c.b.startsWith('leg') && c.gap<-.04) && fore.some(c=>c.b==='belly')
    })
    if (buried || result.left > 0 || displacement(pose) > .4**2) {
      const wrist = (p,s) => {
        const [a,b] = this.len['arm'+s]
        return DOWN.clone().multiplyScalar(b).applyQuaternion(p.q['foreArm'+s]).addScaledVector(DOWN,a).applyQuaternion(p.q['upperArm'+s])
      }
      const lap = !first && arms.length===2 && arms.every(s=>result.met.some(c=>c.a==='palm'+s && c.b.startsWith('leg')))
      const cost = p => {
        const shifts=arms.map(s=>wrist(p,s).distanceToSquared(wrist(start,s)))
        return displacement(p)+80*(lap ? 2*Math.max(...shifts) : shifts.reduce((a,b)=>a+b,0))
      }
      const notes = this.hits; this.hits = []
      let best = cost(pose)
      const directions = [[8,6],[0,14],[14,0],[24,0],[12,24],[40,0],[0,40]]
      // If both palms are inside the lap, also try resting them flat.
      // Keep the larger of the two wrist shifts small, even when one
      // hand could stay put by making the other do all the moving.
      if (lap) directions.unshift([0,0,true])
      for (const [out,front,flat] of directions) {
        if (!result.left && Math.hypot(out,front)>20) break
        const trial = start.clone()
        for (const s of arms) {
          const j = 'upperArm'+s
          trial.q[j].premultiply(euler(-front,0,this['side'+s]*out))
          if (flat) {
            trial.q['foreArm'+s].multiply(euler(-8))
            trial.q['hand'+s].premultiply(euler(-40,0,this['side'+s]*30))
          }
          this.enforce(trial,[j,'foreArm'+s,'hand'+s])
        }
        const r = this.separate(trial,first,room,limbs)
        const price = cost(trial)
        const tied = Math.abs(price-best)<.01
        if (r.left < result.left - 1e-8 || (!r.left && (tied ? displacement(trial)<displacement(pose) : price<best))) {
          best = cost(trial)
          pose.q = trial.q; pose.grip = trial.grip
          result = {left:r.left,met:result.met}
        }
        if (first && !result.left && best < .25**2) break
      }
      this.hits = notes; this.solve(pose)
    }
    // Back up towards the request when a large correction left visible air.
    if (!result.left && !result.met.some(c=>c.share)) for (const s of arms) {
      const keys = ['upperArm','foreArm','hand'].map(j=>j+s)
      const affects = c => [c.a,c.b].some(n=>n.endsWith(s) && /^(upper|palm|fore|shoulder|hand|radius|ulna)/.test(n))
      if (!keys.some(j=>start.q[j].angleTo(pose.q[j])>.01) || skinNear(this,.0005,!first).some(affects)) continue
      const goal = pose.clone(), had = this.hits
      let lo = 0, hi = 1
      for (let i=0;i<8;i++) {
        const t = (lo+hi)/2, q = goal.clone()
        for (const j of keys) q.q[j].slerp(start.q[j],t)
        this.hits = []; this.enforce(q,keys); this.solve(q)
        if (skinNear(this,-.0008,!first).some(affects) || near(this,room-.0002).some(affects)) hi=t
        else { lo=t; pose.q=q.q; pose.grip=q.grip }
      }
      this.hits = had; this.solve(pose)
    }
    return report(result)
  }
  separate(pose, first, room, limbs, world, skin = this.limits) {
    const met = new Map(); if (!this.balls) { this.solve(pose); return { left: 0, met: [] } }
    const limb = p => { const m = /^(upperArm|ulna|radius|hand|thigh|cap|shin|foot)([LR])$/.exec(p); return m ? (/upperArm|ulna|radius|hand/.test(m[1]) ? 'arm' : 'leg') + m[2] : null }
    const gives = c => {
      if (c.skin && !c.legs) {
        const arms = []
        for (const name of [c.a,c.b]) {
          if (!/^(upper|fore|palm|shoulder)/.test(name)) continue
          const s = name.at(-1), lock = pose.rules.lock
          if (!limbs.includes('arm'+s)) continue
          if (!lock['upperArm'+s] || /^(fore|palm)/.test(name) && !lock['foreArm'+s] || name.startsWith('palm') && !lock['hand'+s]) arms.push('arm'+s)
        }
        return arms.includes(first) ? [first] : [...new Set(arms)]
      }
      const x=c.legs?'legL':limb(c.a), y=c.legs?'legR':limb(c.b)
      if (x?.startsWith('leg') && y?.startsWith('leg') && x!==y) {
        const slide=pose.pin.L && pose.pin.R
        const legs=[x,y].filter(l=>limbs.includes(l) && (slide || !pose.pin[l.at(-1)]))
        return legs.includes(first) ? [first] : legs
      }
      const able = l => l && limbs.includes(l) && !(l.startsWith('leg') && pose.pin[l.at(-1)])
      const movers = [...new Set([x,y].filter(able))]
      if (movers.includes(first)) return [first]
      return movers.length<2 ? movers : movers.filter(l=>l.startsWith('arm'))
    }
    const both = skin && !first
    const parts = both ? this.paired??=balls(this,true) : this.balls
    let open, crossed, kept = null, idle = 0, score = Infinity
    for (let n = 0; n < 24; n++) {
      const w = !n && world ? world : this.solve(pose), bones = near(this, Math.max(0, room - .0002),undefined,parts)
      const soft = skin ? skinNear(this, -.001,both) : []
      const list = bones.filter(c => limb(c.a) || limb(c.b)).concat(soft)
      const deep = Math.max(0, ...bones.map(c => -c.gap)), cost = Math.max(0, -(soft[0]?.gap ?? 0)) + deep*2
      for (const c of list) if (!met.has(c.a + c.b)) met.set(c.a + c.b, c)
      if (!list.length) return { left: deep, met: [...met.values()] }
      if (cost < score - (soft.length ? 1e-5 : 1e-4) || !kept) { score = cost; kept = pose.clone(); idle = 0 } else if (++idle > 7) break
      if (!n && both && list.some(c=>(c.gap<-.01 || !c.skin) && gives(c).length===2 && gives(c).includes('armL'))) {
        const side=X.clone().applyQuaternion(w.chest),front=new V(0,0,1).applyQuaternion(w.chest)
        const fingers=this.at('finger3-1.L').sub(this.at('finger3-1.R'))
        const stride=front.dot(this.at('foot.L').sub(this.at('foot.R')))
        // Preserve a crossing. When the hands are exactly level, oppose
        // the leading foot, as in walking. Neither rule prefers a side.
        open=side
        if (side.dot(fingers)<0 && Math.abs(front.dot(fingers))<.01 && Math.abs(stride)>.02) {
          // If only the fingers cross, give the wrists room to follow them.
          const wrists=side.dot(this.at('wrist.L').sub(this.at('wrist.R')))
          open=front.multiplyScalar(-Math.sign(stride)).addScaledVector(side,-.5*smooth(wrists,0,.05)).normalize()
        }
      }
      const planted = pose.pin.L && pose.pin.R && (bones.find(c=>limb(c.a)==='legL' && limb(c.b)==='legR') ?? soft.find(c=>c.legs))
      if (planted && gives(planted).length) {
        this.slideFeet(pose,w,planted,gives(planted),room)
        continue
      }
      const by = {}
      for (const c of list) {
        const movers = gives(c)
        if (both && c.gap<0 && movers.some(l=>l.startsWith('arm'))) patchNormal(this,c)
        if (both && (c.b==='skull'||c.b==='face') && c.gap<-.002) {
          // Within the skull a fingertip can be nearer the far wall.
          const centre = this.carry('head',this.H[this.ix.head].clone().setX(0).addScaledVector(Y,.06))
          c.way.copy(c.at).sub(centre).normalize()
        }
        if (movers.length>1) {
          c.share=1/movers.length
          if (open && movers.includes('armL')) c.way.copy(open)
        }
        for (const l of movers) (by[l] ??= []).push(c)
      }
      if (!Object.keys(by).length) break
      for (const [l, cs] of Object.entries(by)) {
        const arm = l.startsWith('arm'), s = l.at(-1), up = (arm ? 'upperArm' : 'thigh') + s, low = (arm ? 'foreArm' : 'shin') + s, o = this.at((arm ? 'upperarm01.' : 'upperleg01.') + s), e = this.at((arm ? 'lowerarm01.' : 'lowerleg01.') + s), end = this.at((arm ? 'wrist.' : 'foot.') + s), h = X.clone().applyQuaternion(w[up])
        const line = (p, d, all) => { const a = p.clone().sub(o).cross(d); return [a.x, a.y, a.z, all ? h.dot(p.clone().sub(e).cross(d)) : 0] } // how a turn of the limb's root (x, y, z) and of its hinge moves the point p along d
        if (arm && (both || cs.some(c => c.skin))) {
          this.freeArm(pose, w, s, cs, line, end, room)
          continue
        }
        if (!arm && cs.some(c=>c.legs)) {
          // Keep the upper ankle across the supporting leg. Lift the
          // knee and turn the thigh out so the shin still rests across it.
          const k=this['side'+s], opposite=s==='L'?'R':'L'
          const side=X.clone().applyQuaternion(w.pelvis).multiplyScalar(k)
          const knees=e.clone().sub(this.at('lowerleg01.'+opposite))
          const crossedFeet=side.dot(end.clone().sub(this.at('foot.'+opposite)))<-.04
          if (!n && pose.pin[opposite] && crossedFeet && side.dot(knees)<.015 && knees.y>.04 &&
              cs.some(c=>c.a==='legL'&&c.b==='legR')) crossed=s
          if (crossed===s && crossedFeet) {
            const turn=Math.min(4,Math.max(...cs.map(c=>-c.gap))/.21/D)
            const [flex,out,twist]=hipOf(pose.q[up],k)
            pose.q[up].copy(hipAt(flex+turn*.45,out+turn,twist+turn,k))
            pose.q[low].copy(euler(bendOf(pose.q[low])+turn*.2))
            this.enforce(pose,[low,up,'foot'+s,'toes'+s])
            continue
          }
        }
        const J = cs.slice(0,cs.some(c=>c.legs)?1:5).map(c => { const mine = c.legs ? s==='L' : limb(c.a) === l, d = mine ? c.way : c.way.clone().negate(); return [line(c.at, d, !(mine ? c.a : c.b).startsWith(c.legs?'leg':up.slice(0, -1))), Math.min(.02, (room - c.gap)*(c.share??1))] }), E = [X, Y, new V(0, 0, 1)].map(d => line(end, d, true))
        // least movement, with the end of the limb held softly: (I + k E'E) q = J' x,  J q = wanted
        const H = [0, 1, 2, 3].map(i => [0, 1, 2, 3].map(j => (i === j ? 1 : 0) + 80 * E.reduce((t, r) => t + r[i] * r[j], 0))), HJ = linear(H, [0, 1, 2, 3].map(i => J.map(([r]) => r[i])))
        const x = linear(J.map(([r], i) => J.map((_, k) => r.reduce((t, v, a) => t + v * HJ[a][k], 0) + (i === k ? 1e-5 : 0))), J.map(([, d]) => [d])), q = HJ.map(r => r.reduce((t, v, k) => t + v * Math.max(0, x[k][0]), 0)), size = Math.hypot(...q), f = Math.min(1, .25 / (size || 1))
        const turn = new V(q[0], q[1], q[2]).multiplyScalar(f), a = turn.length(); if (a > 1e-7) pose.q[up].copy(w[PARENT[up]].clone().invert().multiply(new Q().setFromAxisAngle(turn.divideScalar(a), a)).multiply(w[up]))
        pose.q[low].copy(euler(bendOf(pose.q[low]) + q[3] * f / D)); if (this.limits) { const had = this.hits; this.hits = []; this.enforce(pose, arm?[up, low]:[low,up,'foot'+s,'toes'+s]); this.hits = had }
      }
    }
    pose.q = kept.q; pose.grip = kept.grip; this.solve(pose)
    const stuck = skin && skinNear(this, -.001,both)[0]
    return { left: Math.max(this.overlap(), stuck ? -stuck.gap : 0), met: [...met.values()] }
  }

  /** Follow the rotation arc, including both arms when the trunk or a thigh moves.
   *  Use the length of the moving chains to bound the spacing of samples. */
  crossing(start, goal, met, leg=false) {
    if (!this.soft || !this.limits) return false
    const turn = j => start.q[j].angleTo(goal.q[j])
    const trunk = .85*turn('chest') + .24*turn('head')
    let reach = 0
    for (const s of 'LR') {
      const [a,b] = this.len['arm'+s]
      if (leg) {
        const [thigh,shin]=this.len['leg'+s]
        reach=Math.max(reach,(thigh+shin+.2)*turn('thigh'+s)+(shin+.2)*turn('shin'+s)+.2*turn('foot'+s))
      }
      const shoulder = .004*Math.hypot(...start.girdle[s].map((v,i)=>v-goal.girdle[s][i]))
      const arm = (a+b+.2)*turn('upperArm'+s)+(b+.2)*turn('foreArm'+s)+.2*turn('hand'+s)
      reach = Math.max(reach,arm+shoulder+.25*Math.abs(start.grip[s]-goal.grip[s]),.46*turn('thigh'+s))
    }
    const steps = Math.ceil((reach+trunk)/.018)
    if (steps<=1) return false
    const p = start.clone()
    if (goal.tool?.two) p.tool = { ...goal.tool }
    for (let i=1;i<steps;i++) {
      const t = i/steps
      p.root.lerpVectors(start.root,goal.root,t)
      for (const j of JOINTS) p.q[j].slerpQuaternions(start.q[j],goal.q[j],t)
      for (const key in start.auto) p.auto[key] = start.auto[key]*(1-t)+goal.auto[key]*t
      for (const s of 'LR') {
        p.fist[s] = start.fist[s]*(1-t)+goal.fist[s]*t
        p.grip[s] = start.grip[s]*(1-t)+goal.grip[s]*t
        for (const key of ['girdle','tread']) for (const k of [0,1]) p[key][s][k] = start[key][s][k]*(1-t)+goal[key][s][k]*t
      }
      this.solve(p)
      const c = skinNear(this,-.002)[0] ?? (leg && near(this)[0])
      if (p.tool?.two && trunkHits(this,p.tool).size) return true
      if (c) { met.set(c.a+c.b,c); return true }
    }
    this.solve(goal)
    return false
  }

  /** One step of a movement that lets no bone go into another. `move(pose, k)` does the part k (0..1) of the way; arms and free legs then give way.
   *  A step does not count if bones stay in each other, if the limb hops to another way round the bone, or if it ends farther from `goal` (`tip` = the
   *  joint that is led there): then a shorter one is tried, and in the end the pose stays as it was; `ok(pose)` may refuse a step too. Returns the new pose and the parts that met. */
  step(pose, move, { first = '', tip = null, goal = null, ok = null } = {}) {
    this.solve(pose); const s = first.at(-1), ends = !first ? [] : (first.startsWith('arm') ? ['lowerarm01.', 'wrist.'] : ['lowerleg01.', 'foot.']).map(n => n + s), at = () => ends.map(n => this.at(n)), from = at(), way = () => Math.max(0, ...at().map((p, i) => p.distanceTo(from[i])))
    const close = near(this, .02)
    const far = () => goal ? this.at(tip).distanceTo(goal) : 0, was = far(), deep = Math.max(0,-(close[0]?.gap ?? 0)) + .001, met = new Map(), own = new RegExp(`^(${first.startsWith('arm') ? 'upperArm|ulna|radius|hand|upper|fore|palm|shoulder' : 'thigh|cap|shin|foot|leg'})${s}$`), hop = close.some(c => own.test(c.a) || own.test(c.b)) ? .08 : 9 // bones already close to others slide on, they do not leap
    const upper = tip === 'wrist.' + s && this.limits ? 'upperArm' + s : null
    const across = upper && goal && blocked(this, this.at(tip), goal, s)
    const go = k => {
      const p = pose.clone()
      if (upper && handGoals.has(pose.q[upper])) handGoals.set(p.q[upper], handGoals.get(pose.q[upper]))
      move(p, k)
      // Following the hand with the spine can lower the ceiling after reach().
      if (upper) {
        const fore = 'foreArm' + s
        this.enforce(p, [upper])
        if (pose.q[upper].angleTo(p.q[upper]) > ARM_MAX && !pose.rules.lock[upper]) {
          const f = shortenArm(upper, pose.q[upper], p.q[upper], this.state(p, upper))
          p.q[fore].slerp(pose.q[fore], 1 - f)
        }
        this.enforce(p, [fore])
      }
      const world = this.solve(p), free = way()
      if (across && free>.08) {
        met.set('palm'+s+across,{skin:true,a:'palm'+s,b:across})
        return null
      }
      const r = this.clear(p, { first, drag:true, world }); for (const c of r.met) if (!met.has(c.a + c.b)) met.set(c.a + c.b, c)
      if (upper && p.q[upper].angleTo(pose.q[upper]) > ARM_MAX) {
        this.hits.push([upper, 'shoulderHere', 'reach', null]); return null
      }
      const touch = r.met.some(c => c.skin)
      if (r.left>deep || touch && r.left>0 || r.met.length && (way()>Math.min(hop,free*1.5+.02) || far()>was+.002)) return null
      if (upper && way()>=.089 && (across || touch || skinNear(this,.012).some(c=>own.test(c.a)||own.test(c.b)))) return null
      if (p.tool?.two && !follow(this,p,{ by:first.startsWith('arm') ? s : undefined })) return null
      const leg=this.limits && tip==='foot.'+s && first.startsWith('leg')
      if (leg && way()>.099 || this.crossing(pose,p,met,leg)) return null
      return !ok || ok(p) ? p : null
    }
    let best = null; for (const k of across ? [1, .5, .2, .14, .07] : [1, .5, .2, .07]) if (best = go(k)) break
    if (!best) { best = pose.clone(); this.solve(best) }
    if (upper && goal) handGoals.set(best.q[upper], goal.clone())
    if (ok) this.solve(best)
    return { pose: best, met: [...met.values()].filter(c => c.skin || !first || own.test(c.a) || own.test(c.b)) }
  }

  /** Puts the end of a limb (wrist or ankle) at `target`; `bend` = where elbow or knee should point, `hold` = world rotation the foot has to keep
   *  (both optional). With limits on, the limb turns about the line to the target until it fits, and stops where it cannot. Returns the distance missed. */
  reach(pose, limb, s, target, bend, hold) {
    const arm = limb === 'arm', a = (arm ? 'upperArm' : 'thigh') + s, b = (arm ? 'foreArm' : 'shin') + s, c = (arm ? 'hand' : 'foot') + s, base = arm ? 'chest' : 'pelvis'
    const from = (arm ? 'upperarm01.' : 'upperleg01.') + s, [l1, l2] = this.len[limb + s], flex = arm ? X.clone().negate() : X.clone(), most = arm ? this.limits ? 145 : 148 : !this.limits ? 152 : pose.pin[s] ? 150 : ROM.knee
    const far = t => Math.sqrt(l1 * l1 + l2 * l2 + 2 * l1 * l2 * Math.cos(t * D)), stiff = this.limits && this.state(pose, b).lock, bend0 = stiff ? Math.abs(bendOf(stiff)) : 0
    const minD = stiff ? far(bend0) : far(Math.min(most, this.limits ? this.state(pose, b).cap ?? most : most)), maxD = stiff ? minD : (l1 + l2) * .9995
    const hand = arm && this.limits && !bend, start = hand && pose.q[a].clone(), elbow = hand && pose.q[b].clone()
    let close = false, initialGap, valid, miss = 0, hits = []
    if (hand) {
      const old = handGoals.get(pose.q[a]); handGoals.set(pose.q[a], target.clone())
      const state = this.state(pose, a), fit = within(a, start, state), over = start.angleTo(fit.q)
      valid = over < .01 * D
      close = !valid || old?.distanceTo(target) <= .015
      if (!state.lock && over > ARM_STEP) { // a pose saved outside today's range
        pose.q[a].rotateTowards(fit.q, ARM_STEP); this.hits.push(...fit.hits.map(h => [a, ...h]))
        this.enforce(pose, [b]); this.solve(pose); return this.at('wrist.' + s).distanceTo(target)
      }
    }
    for (let pass = 0; pass < (arm ? 30 : 1); pass++) { // the shoulder itself moves with the arm: repeat until the hand is there
      const w = this.solve(pose), S = this.at(from)
      if (arm) {
        const gap = this.at('wrist.' + s).distanceTo(target)
        if (!pass && hand) { initialGap = gap; close ||= gap < .03 }
        if (pass > 1 && Math.abs(gap - miss) < 5e-4) break
      }
      const to = target.clone().sub(S), d0 = to.length() || 1e-6, d = clamp(d0, minD, maxD); miss = Math.abs(d - d0)
      const dir = arm && !to.lengthSq() ? DOWN.clone().applyQuaternion(w[a]) : to.divideScalar(d0)
      let n
      if (bend) { n = bend.clone().sub(S).cross(dir); if (n.lengthSq() < 1e-8) n = null }
      if (!n) { // keep the present plane of the bend, carried along with the limb
        const was = DOWN.clone().applyQuaternion(w[a]).multiplyScalar(l1).add(DOWN.clone().applyQuaternion(w[b]).multiplyScalar(l2)).normalize()
        n = flex.clone().applyQuaternion(w[a]).applyQuaternion(new Q().setFromUnitVectors(was, dir))
      }
      n.addScaledVector(dir, -n.dot(dir)).normalize()
      const alpha = Math.acos(clamp((l1 * l1 + d * d - l2 * l2) / (2 * l1 * d), -1, 1)), home = w[base].clone().invert()
      const bent = turn => {
        const m = n.clone().applyAxisAngle(dir, turn * D), d1 = dir.clone().applyAxisAngle(m, -alpha), d2 = dir.clone().multiplyScalar(d).addScaledVector(d1, -l1).normalize(), q1 = align(DOWN, flex, d1, m)
        return [home.clone().multiply(q1), q1.clone().invert().multiply(align(DOWN, flex, d2, m))]
      }
      let [qa, qb] = bent(0)
      if (this.limits) {
        const spin = arm ? new Q() : pose.spin(s), state = this.state(pose, a), low = { ...this.state(pose, b), hip: undefined }, /* the hip moves too: it is the one that keeps the muscles' ends */ end = this.state(pose, c), fixed = state.lock, attempt = turn => {
          let [ta, tb] = bent(turn); if (fixed) tb = euler(clamp(turn, -100, 100) * (arm ? -1.5 : 1.5)) // the upper joint is held: only elbow or knee looks for the target
          const up = arm && within(a, ta, state), B = within(b, tb, arm ? { ...low, most: () => this.muscles.elbowMost(pose, s, up.q) } : low), A = up || within(a, ta, { ...state, knee: bendOf(B.q) }), g = w[base].clone().multiply(A.q), h = g.clone().multiply(B.q).multiply(spin)
          const off = S.clone().add(DOWN.clone().applyQuaternion(g).multiplyScalar(l1)).add(DOWN.clone().applyQuaternion(h).multiplyScalar(l2)).distanceTo(target)
          const twist = hold ? excess(c, h.invert().multiply(hold), { ...end, knee: bendOf(B.q) }) : 0
          // On a short drag prefer the nearby elbow, even if a remote solution would miss by a few mm less.
          const travel = close ? start.angleTo(A.q) / D : 0
          const cost = close ? off * 1000 + twist * 4 + travel * .25 + Math.max(0, travel - 12) * 4 : off < .003 && twist < .3 ? Math.abs(turn) * .15 : 100 + off * 1000 + twist * 4 + Math.abs(turn) * .5
          return { turn, off, twist, cost, qa: A.q, qb: B.q, hits: [...B.hits.map(x => [b, ...x]), ...A.hits.map(x => [a, ...x])] }
        }
        let best = attempt(0)
        if (best.hits.length || best.twist > .2 || close && start.angleTo(best.qa) > ARM_STEP) {
          const look = t => { const x = attempt(t); if (x.cost < best.cost - 1e-6) best = x }
          for (let t = 10; t <= 100; t += 10) { look(t); look(-t) }
          for (const t of [5, 2.5, 1.2]) { const c = best.turn; look(c + t); look(c - t) }
        }
        qa = best.qa; qb = best.qb; miss = best.off; hits = best.off > .004 ? best.hits : []
        if (close && start.angleTo(qa) > ARM_STEP) {
          const f = shortenArm(a, start, qa, state)
          pose.q[a].copy(qa); pose.q[b].copy(elbow).slerp(qb, f); this.enforce(pose, [b]); break
        }
      }
      pose.q[a].copy(qa); pose.q[b].copy(qb)
    }
    this.solve(pose)
    if (hand) {
      miss = this.at('wrist.' + s).distanceTo(target)
      if (close && valid && miss > initialGap && excess(b, elbow, { ...this.state(pose, b), most: () => this.muscles.elbowMost(pose, s, start) }) < .01) {
        pose.q[a].copy(start); pose.q[b].copy(elbow); this.solve(pose); miss = initialGap
      }
      if (miss <= .004) hits = []
      else if (!pose.rules.lock[a] && !stiff && !hits.some(h => h[1] === 'shoulderHere' || h[0] === b)) hits.push([a, 'shoulderHere', 'reach', null])
    }
    this.hits.push(...hits); return miss
  }

  /** Where the ankles of the standing feet belong: over the place of the sole noted when the movement began, as heel and arch have it now. */
  footing(pose, feet = pose.pin) {
    const key = [...'LR'].filter(s => feet[s]).join(''), w = this.solve(pose)
    const kept = (this.anchor ??= {})[key] ??= [...key].map(s => ({ s, sole: this.at('foot.' + s).sub(this.ankleOff(pose, s, w['foot' + s])), foot: w['foot' + s].clone() }))
    return kept.map(f => ({ ...f, p: this.ankleOff(pose, f.s, f.foot).add(f.sole) }))
  }
  /** Runs `change` (which moves the trunk) and puts the planted feet back where they stood when the movement began
   *  (`anchor`, cleared by the caller at the end of a movement), so that small errors do not add up to a slide.
   *  With limits on, the movement goes only as far as the legs and ankles allow. `give(goal, 0..1)` may offer another way before it stops. */
  planted(pose, change, feet = pose.pin, give) {
    const keep = this.footing(pose, feet)
    const before = pose.clone(), legs = keep.flatMap(f => ['thigh' + f.s, 'shin' + f.s, 'foot' + f.s]), bad = p => keep.length ? Math.max(this.excess(p, legs), ...keep.map(f => this.at('foot.' + f.s).distanceTo(f.p) * 200)) : 0
    const had = this.limits ? bad(before) : 0
    change(); if (this.limits) this.enforce(pose, ['chest'])
    if (keep.length) { const hip = this.hip.clone(); pose.root.add(hip.clone().applyQuaternion(before.q.pelvis)).sub(hip.applyQuaternion(pose.q.pelvis)) } // the pelvis tips over the hip joints, not over its back
    const goal = pose.clone(), put = t => {
      pose.root.lerpVectors(before.root, goal.root, t); for (const j of ['pelvis', 'chest']) pose.q[j].copy(before.q[j]).slerp(goal.q[j], t)
      for (const j of LEGS) pose.q[j].copy(before.q[j])
      this.stand(pose, keep)
    }
    const most = Math.max(.4, had)
    put(1)
    if (this.limits && keep.length && bad(pose) > most) {
      this.hits.push(...legs.flatMap(j => within(j, pose.q[j], this.state(pose, j)).hits.map(h => [j, ...h])))
      if (give) for (let k = 1; k <= 8; k++) { give(goal, k / 8); put(1); if (bad(pose) <= most) return void this.solve(pose) }
      if (give) give(goal, 0)
      let lo = 0, hi = 1; for (let i = 0; i < 7; i++) { const t = (lo + hi) / 2; put(t); if (bad(pose) > most) hi = t; else lo = t }
      put(lo)
    }
    this.solve(pose)
  }
  /** Moves the hips by `by`. Where the ankles would stop a squat, the hips go back and the trunk leans forwards for balance (drawn). */
  sink(pose, by) {
    const w = this.solve(pose), root = pose.root.clone().add(by), q = pose.q.pelvis.clone(), back = new V(0, 0, -1).applyQuaternion(w.pelvis).setY(0).normalize()
    this.planted(pose, () => pose.root.copy(root), pose.pin, by.y < 0 ? (goal, t) => { goal.root.copy(root).addScaledVector(back, t * .06); goal.q.pelvis.copy(q).multiply(euler(t * 5.5)) } : null)
  }
  stand(pose, keep) {
    const fold = this.limits ? 149 : 151, reachOf = (s, a, b) => { const { lock, cap } = this.limits ? this.state(pose, 'shin' + s) : {}, far = t => Math.sqrt(a * a + b * b + 2 * a * b * Math.cos(t * D)); return lock ? [far(bendOf(lock)), far(bendOf(lock))] : [far(Math.min(fold, cap ?? fold)), (a + b) * .999] }
    for (let k = 0; k < 80; k++) { // the pelvis stays within what the legs can stretch and fold
      this.solve(pose); let moved = 0
      for (const f of keep) { const to = f.p.clone().sub(this.at('upperleg01.' + f.s)), [a, b] = this.len['leg' + f.s], d = to.length(), over = d - clamp(d, ...reachOf(f.s, a, b)); if (Math.abs(over) > 1e-5) { pose.root.addScaledVector(to.normalize(), over); this.solve(pose); moved = 1 } }
      if (!moved) break
    }
    const noted = this.hits; this.hits = []
    for (const f of keep) { this.reach(pose, 'leg', f.s, f.p, null, f.foot); this.holdFoot(pose, f.s, f.foot) }
    this.hits = noted; this.solve(pose)
  }

  /** Changes something under a standing leg (`change`: tilt of the heel, toes) while the sole stays where it is. */
  onFoot(pose, s, change) {
    if (!pose.pin[s]) { change(); return void this.solve(pose) }
    const at = () => this.footing(pose).find(f => f.s === s).p, was = at(), bend = this.straightest(pose); change(); if (at().distanceTo(was) > 1e-5) this.rise(pose, bend); this.tipPelvis(pose)
  }
  /** Bend of the straighter standing leg. */
  straightest(pose) { return Math.min(...[...'LR'].filter(s => pose.pin[s]).map(s => bendOf(pose.q['shin' + s]))) }
  /** Lifts or lowers the hips by the few millimetres that keep the straighter standing leg as straight as it was (`bend`). */
  rise(pose, bend) {
    const keep = this.footing(pose)
    for (let n = 0; n < 4; n++) {
      this.solve(pose); let up = .02
      for (const f of keep) { const to = this.at('upperleg01.' + f.s).sub(f.p), d = to.length(), [a, b] = this.len['leg' + f.s], goal = Math.sqrt(a * a + b * b + 2 * a * b * Math.cos(Math.max(5.3, bend) * D)); if (to.y > .4 * d) up = Math.min(up, (goal - d) * d / to.y) }
      if (up === .02 || Math.abs(up) < 1e-5) break; pose.root.y += Math.max(-.02, up)
    }
    this.stand(pose, keep)
  }
  /** Tilts the heel of a standing foot to `to` degrees, + = sole outwards. Shank and thigh turn with it, the pelvis tips (foot.js); what is held passes its part on. */
  tiltHeel(pose, s, to) {
    const { lock } = pose.rules, k = this['side' + s], t = pose.tread[s], note = (move, deg) => this.hits.push(['foot' + s, 'ankle', move, deg]); if (lock['foot' + s]) return note('locked', null)
    if (Math.abs(to) > ROLL) { note(to > 0 ? 'eversionLoaded' : 'inversionLoaded', ROLL); to = clamp(to, -ROLL, ROLL) }
    const d = to - t[0]; if (Math.abs(d) < .01) return
    this.onFoot(pose, s, () => {
      const shin = lock['shin' + s] ? 0 : SHARE.shin, thigh = lock['thigh' + s] ? 0 : SHARE.thigh + SHARE.shin - shin; t[0] = to; t[1] += shin * d
      const w = pose.world(), leg = this.at('foot.' + s).sub(this.at('upperleg01.' + s)).normalize(); pose.q['thigh' + s].copy(w.pelvis.invert().multiply(new Q().setFromAxisAngle(leg, k * thigh * d * D)).multiply(w['thigh' + s]))
    })
  }
  /** Brings the pelvis to where the tilted heels want it, and level over an ankle that the toes have lifted; the lumbar spine takes it up, so the chest stays. */
  tipPelvis(pose) {
    const on = s => pose.pin[s] ? pose.tread[s][0] : 0, high = s => pose.pin[s] ? this.arch(pose, s)[0] / 2000 : 0, [tip, side] = pelvisGoal(on('L'), on('R')), { auto } = pose
    const lean = side + Math.asin((high('L') - high('R')) / this.at('upperleg01.L').distanceTo(this.at('upperleg01.R'))) / D, d = [tip - auto.tip, lean - auto.lean], all = Math.hypot(...d); if (all < .01) return
    const by = euler(d[0], 0, d[1]), q = pose.q.pelvis.clone(), bend = this.straightest(pose); this.planted(pose, () => { pose.q.pelvis.multiply(by); pose.q.chest.premultiply(by.clone().invert()) }); if (pose.pin.L || pose.pin.R) this.rise(pose, bend)
    const got = clamp(q.angleTo(pose.q.pelvis) / D / all, 0, 1); auto.tip += got * d[0]; auto.lean += got * d[1] // the legs may have stopped it
  }
  /** A foot that leaves the ground gives up its tilt. */
  relax(pose, s) {
    const t = pose.tread[s]; if (!t[0] && !t[1]) return
    const a = angles(pose.q['foot' + s]); a[1] -= this['side' + s] * t[1]; pose.q['foot' + s].copy(euler(...a)); pose.tread[s] = [0, 0]; this.tipPelvis(pose); this.solve(pose)
  }

  /** Raising an arm moves the whole spine (Roren 2024, ten people, one arm, X-rays at 30, 140 and 180 degrees): RAISED. In between, straight lines
   *  (ours). Both arms up have not been measured; they count like the higher one. The gaze stays level, as it did there. */
  followArms(pose) {
    const was = { ...pose.auto }, net = was.arms - was.tilt, back = euler(was.arms).multiply(pose.q.chest), head = euler(-net).multiply(pose.q.head)
    const up = s => Math.acos(clamp(-DOWN.clone().applyQuaternion(pose.q['upperArm' + s]).applyQuaternion(pose.q.chest).applyQuaternion(back.clone().invert()).y, -1, 1)) / D
    const u = Math.max(up('L'), up('R')), now = k => { const [a, b] = RAISED[k]; return u < 140 ? a * clamp((u - 30) / 110, 0, 1) : a + (b - a) * (u - 140) / 40 }
    const arms = pose.rules.lock.thorax ? was.arms : clamp(now('arms'), 0, Math.max(0, 30 + angles(back)[0])), d = now('tilt') - was.tilt; let tilt = was.tilt
    if (Math.abs(d) > .02) { const q = pose.q.pelvis.clone(); this.planted(pose, () => pose.q.pelvis.multiply(euler(d))); tilt += 2 * Math.asin(clamp(q.invert().multiply(pose.q.pelvis).x, -1, 1)) / D } // the legs may have stopped it
    pose.q.chest.copy(euler(-arms).multiply(back)); pose.q.head.copy(euler(arms - tilt).multiply(head)); Object.assign(pose.auto, { arms, tilt, neck: now('neck'), nod: now('nod') })
    return Math.max(Math.abs(arms - was.arms), Math.abs(tilt - was.tilt))
  }
  /** The pelvis tips back with a lifted leg: 18.1% of the whole angle (Murray 2002, standing). With the leg behind it tips forwards (drawn).
   *  The lumbar spine takes it up, so the chest stays where it is. */
  followLeg(pose, s, lifted = true) {
    const dir = DOWN.clone().applyQuaternion(pose.q['thigh' + s]), was = pose.auto[s], whole = Math.atan2(dir.z, -dir.y) / D + was
    let is = !lifted ? 0 : whole > 5 ? .181 * (whole - 5) : whole < 0 ? .3 * whole : 0
    const x = angles(pose.q.chest)[0] - was; is = clamp(is, Math.min(0, -30 - x), Math.max(0, 45 - x))
    const other = s === 'L' ? 'R' : 'L', d = is - was, tip = () => { pose.q.pelvis.multiply(euler(-d)); pose.q.chest.premultiply(euler(d)); pose.auto[s] = is }
    if (Math.abs(d) < .02) return 0
    const chest = pose.q.chest.clone(), pelvis = pose.q.pelvis.clone(); this.planted(pose, tip, { [other]: pose.pin[other] })
    const got = 2 * Math.asin(clamp(pelvis.invert().multiply(pose.q.pelvis).x, -1, 1)) / D; pose.auto[s] = was - got // the standing leg may have stopped it
    return Math.abs(got)
  }

  /** Which part of the spine, the shoulder and the hip does how much, for the panel. */
  report(pose, id) {
    const r = Math.round, way = (v, a, b) => r(v) === 0 ? null : [v > 0 ? a : b, Math.abs(r(v))], list = (n, ...x) => [n, ...x.filter(Boolean)]
    const say = v => [way(v[0], 'forward', 'backward'), way(v[1], 'turnLeft', 'turnRight'), way(v[2], 'rightTilt', 'leftTilt')], split = (a, i, low, high, o) => [list(low, ...say(angles(a[i], o))), list(high, ...say(angles(a[i].clone().invert().multiply(a.at(-1)), o)))]
    if (id === 'head') return split(this.stack(pose).neck, LOWER_NECK, 'lowerNeck', 'upperNeck', NOD)
    if (id === 'chest') return split(this.stack(pose).trunk, LUMBAR, 'lumbar', 'thorax')
    const s = id.at(-1), tip = angles(pose.world().pelvis)[0], pelvis = list('pelvis', way(tip, 'anterior', 'posterior'))
    if (id === 'pelvis') return [pelvis, ...split(this.stack(pose).trunk, LUMBAR, 'lumbar', 'thorax')]
    const dir = DOWN.clone().applyQuaternion(pose.q[(/^(hip|knee|foot)/.test(id) ? 'thigh' : 'upperArm') + s])
    if (/^(hip|knee|foot)/.test(id)) {
      const [roll, turned] = pose.tread[s], [toes, heel] = this.arch(pose, s), high = toes + heel, out = [list('hip', way(Math.atan2(dir.z, -dir.y) / D, 'hipBend', 'backward')), pelvis]
      if (id.startsWith('foot') && Math.abs(high) >= .5) out.unshift(['arch', high])
      if (id.startsWith('foot') && roll) out.unshift(list('shin', way(turned, 'inTurn', 'outTurn')), list('thigh', way(SHARE.thigh * roll + SHARE.shin * roll - turned, 'inTurn', 'outTurn')))
      return out
    }
    const { arm: up, now: [b, tilt] } = this.bladeTurn(s, pose)
    const out = [['armHeight', [null, r(up)]], ['scapula', ['upRotation', r(b)], ['posterior', r(tilt)]], ['ballJoint', [null, r(up - b)]]]
    if (id.startsWith('shoulder')) {
      const c = this.collarChange(s)
      out.push(list('collar', way(c.up, 'elevation', 'depression'), way(c.back, 'retraction', 'protraction')))
    }
    return out
  }
  holdFoot(pose, s, foot, toes) { const w = pose.world(); pose.q['foot' + s].copy(w['shin' + s].invert().multiply(foot)); if (toes) pose.q['toes' + s].copy(foot.clone().invert().multiply(toes)) }

  preset(key) {
    const p = new Pose(), o = PRESETS[key]; for (const j of JOINTS) if (o[j]) p.q[j].copy(euler(...o[j])); p.source = ['pose/' + key]
    if (o.back) { // rear leg of the lunge: on the ball of the foot, knee just above the floor
      const s = o.back; this.solve(p); const floor = this.at('foot.' + (s === 'L' ? 'R' : 'L')).y - this['ankle' + s], hip = this.at('upperleg01.' + s), [a, b] = this.len['leg' + s]
      const at = new V(hip.x, floor + this['ankle' + s] + .072, hip.z - b * 1.12), toe = this.ix['toe2-1.' + s]
      for (let n = 0; n < 3; n++) { this.reach(p, 'leg', s, at, new V(hip.x, floor, hip.z + a * .1)); this.holdFoot(p, s, euler(58, 0, 0), euler()); this.solve(p); at.y += this.H[toe].y - this.floor0 + floor - this.O[toe].y } // the ball on the floor, as high as the front sole
    }
    if (o.waist) for (const s of 'LR') { // hands on the hips, elbows out
      const k = this['side' + s], w = this.solve(p), put = (o, v) => o.add(new V(k * v[0], v[1], v[2]).applyQuaternion(w.chest))
      this.reach(p, 'arm', s, put(this.at('upperleg01.' + s), [.085, .15, .03]), put(this.at('upperarm01.' + s), [.5, -.2, -.35])); p.q['hand' + s].copy(euler(0, 0, -k * 25))
    }
    if (o.waist) {
      // Start with exactly the old bone clearance, so both hands approach from the front.
      const arms = ['armL','armR']
      this.separate(p, '', .012, arms, null, false)
      if (this.limits && this.soft) this.clear(p, {room:.012, limbs:arms})
    }
    if (o.raised) { const had = this.anchor; this.anchor = null; for (let k = 0; k < 3; k++) this.followArms(p); this.anchor = had }
    return p
  }
}

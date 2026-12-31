// How long the eight muscles that cross two joints are in a pose, and how far a joint can go before one of them is stretched out.
// A muscle is a line from bone to bone (rig.json, build_muscles.mjs) that goes round the joints; finger and toe joints count as pulleys.
// `end` = the pose in which it is stretched out. That pose comes from a study, or it is our estimate (`sure`).
import { Quaternion as Q, Vector3 as V, Euler } from 'three'
import { ROM } from './limits.js'

const D = Math.PI / 180, clamp = (x, a, b) => Math.min(b, Math.max(a, x))
const turn = (x = 0, y = 0, z = 0) => new Q().setFromEuler(new Euler(x * D, y * D, z * D, 'YXZ')), flip = q => new Q(q.x, -q.y, -q.z, q.w)
/** `only: 'show'` = its length is shown, but it stops nothing.
 *  Joint angles in degrees, as they are measured: hip, shoulder and trunk forwards, knee and elbow bent, ankle and toes up, wrist back = positive.
 *  `line` = points of the muscle, `round` = what lies between point i and i + 1, `pulley` = metres per radian that a joint further out adds (adult hand and foot).
 *  `loose`, `end` = the slack pose and the stretched pose. */
export const MUSCLES = {
  rf: { limb: 'leg', line: ['aiis', 'patella'], round: [['hip', 'knee']], loose: { hip: 120 }, end: { hip: 0, knee: 125 }, sure: 'guess', from: ['dillen'] },
  ham: { limb: 'leg', line: ['ischium', 'fibula'], round: [['ham']], loose: { hip: -ROM.hipBack, knee: ROM.knee }, end: { hip: 75 }, sure: 'guess', from: ['murray', 'yildirim', 'youdas'] },
  gas: { limb: 'leg', line: ['condyle', 'heel'], round: [['ham', 'heel']], loose: { knee: ROM.knee, ankle: -ROM.plantar }, end: { ankle: 13 }, loaded: { ankle: 34 }, sure: 'guess', from: ['digiovanni', 'hall', 'chan'] },
  fhl: { limb: 'leg', line: ['fhl0', 'talus', 'shelf', 'ball', 'hallux'], round: [['heel']], pulley: { toe: .0126 }, loose: { ankle: -ROM.plantar, toe: -35 }, end: { ankle: 20, toe: 45 }, loaded: { ankle: 40, toe: 60 }, sure: 'guess', from: ['michelson', 'goldmann'] },
  bic: { limb: 'arm', line: ['glenoidTop', 'groove', 'tuber'], round: [['head'], ['front']], loose: { shoulder: 120, elbow: 145 }, end: { shoulder: -ROM.shoulderBack, palm: -90 }, only: 'show', sure: 'guess', from: ['nasa'] },
  tri: { limb: 'arm', line: ['glenoidLow', 'olecranon'], round: [['below', 'olecranon']], loose: {}, end: { shoulder: 180, elbow: 135 }, sure: 'guess', from: ['nasa'] },
  lat: { limb: 'trunk', line: ['crest', 'side', 'lat'], round: [], loose: { side: -50 }, end: { shoulder: 180, side: 50 }, only: 'show', sure: 'guess', from: ['nasa'] },
  fdp: { limb: 'arm', line: ['epicondyle', 'palm', 'knuckle', 'joint2', 'joint3', 'tip'], round: [['wrist']], pulley: { mp: .0131, pip: .0118, dip: .0078 }, loose: { elbow: 145, wrist: -90, grip: 1 }, end: { wrist: 60 }, sure: 'guess', from: ['franko', 'knutson'] }
}
const FINGER = { mp: 68, pip: 92, dip: 75 } // bend at a full grip, see Body.solve

/** Way from a to b round a roller of radius `r` at c that lies across the line, always on the side of `lean`: its length, and where it meets and leaves the roller.
 *  A roller and not a ball: on a ball the side is not defined once the line runs past the joint obliquely, and the length jumps. */
function wrap(a, b, c, lean, r) {
  const L = b.clone().sub(a), h = lean.clone().cross(L); if (h.lengthSq() < 1e-12) return { long: L.length(), on: null }
  h.normalize(); const u = a.clone().sub(c), side = h.clone().multiplyScalar(u.dot(h)), mid = c.clone().add(side); u.sub(side); const v = b.clone().sub(mid), da = Math.max(u.length(), r * 1.0001), db = Math.max(v.length(), r * 1.0001)
  let full = Math.atan2(u.clone().cross(v).dot(h), u.dot(v)); if (full < -Math.PI / 2) full += 2 * Math.PI // the straight line lies on the wrong side of the joint
  const p = Math.acos(r / da), arc = full - p - Math.acos(r / db), on = t => u.clone().normalize().applyAxisAngle(h, p + arc * t).multiplyScalar(r).add(mid)
  return arc <= 0 ? { long: L.length(), on: null } : { long: Math.sqrt(da * da - r * r) + Math.sqrt(db * db - r * r) + r * arc, meet: on(0), leave: on(1), on }
}
/** A taut string from a to b round one ball or two in a row; `line` = its corners, for drawing. */
function string(a, b, balls) {
  const arc = w => w.on ? Array.from({ length: 9 }, (_, i) => w.on(i / 8)) : []
  if (!balls?.length) return { long: a.distanceTo(b), line: () => [a, b] }
  if (balls.length === 1) { const w = wrap(a, b, ...balls[0]); return { long: w.long, line: () => [a, ...arc(w), b] } }
  let x, y = { on: null, meet: b }
  for (let n = 0; n < 6; n++) { x = wrap(a, y.on ? y.meet : b, ...balls[0]); y = wrap(x.on ? x.leave : a, b, ...balls[1]) }
  const last = x.on ? x.leave : a, target = y.on ? y.meet : b; return { long: x.long - last.distanceTo(target) + y.long, line: () => [a, ...arc(x), ...arc(y), b] }
}

export class Muscles {
  constructor(body, Pose) {
    const m = body.rig.muscles, P = ([bone, x, y, z]) => ({ bone: bone.replace(/\.L$/, ''), at: new V(x, y, z) })
    this.body = body; this.Pose = Pose; this.size = m.size; this.points = Object.fromEntries(Object.entries(m.points).map(([k, p]) => [k, P(p)])); this.balls = Object.fromEntries(Object.entries(m.round).map(([k, [c, side, r]]) => [k, { c: P(c), side: P(side), r }]))
    const H = n => body.H[body.ix[n + '.L']]; this.H = { hip: H('upperleg01'), knee: H('lowerleg01'), ankle: H('foot'), toe: H('toe1-1'), elbow: H('lowerarm01'), wrist: H('wrist'), head: new V(...body.rig.socket), skin: H('upperarm01'), collar: H('clavicle') }
    this.back = Object.fromEntries(['thigh', 'shin', 'foot', 'toes', 'upperArm', 'foreArm', 'hand'].map(j => [j, body.A[j + 'L'].clone().invert()])); this.memo = {}
    this.long = {}; for (const k in MUSCLES) { const { loose, end, loaded } = MUSCLES[k]; this.long[k] = { rest: this.length(k, {}), least: this.length(k, loose), most: this.length(k, end), loaded: loaded && this.length(k, loaded) } }
  }
  /** Where a point of each bone goes, for the left side. `a` = joint turns; bones in a row from the pelvis, or from the shoulder blade. */
  leg(a) {
    const { H, back } = this, chain = (o, q, from) => p => p.clone().sub(from).applyQuaternion(q).add(o), t = a.thigh, s = t.clone().multiply(a.shin), f = s.clone().multiply(a.foot), e = f.clone().multiply(a.toes), of = (q, j) => q.clone().multiply(back[j])
    const on = { root: p => p.clone().sub(H.hip), thighbone: chain(new V(), of(t, 'thigh'), H.hip) }, k = on.thighbone(H.knee); on.lowerleg01 = chain(k, of(s, 'shin'), H.knee); const n = on.lowerleg01(H.ankle); on.foot = chain(n, of(f, 'foot'), H.ankle); on['toe1-1'] = chain(on.foot(H.toe), of(e, 'toes'), H.toe)
    const c = new V(...this.body.rig.cap).sub(H.knee), q = of(t, 'thigh').slerp(of(s, 'shin'), .8), bend = clamp(2 * Math.atan2(a.shin.x, a.shin.w) / D / 120, 0, 1), in_ = c.clone().applyQuaternion(q).multiplyScalar(-.3 * bend * bend * (3 - 2 * bend)); on.kneecap = chain(k.clone().add(in_), q, H.knee)
    return on
  }
  arm(a) {
    const { H, back, body } = this, chain = (o, q, from) => p => p.clone().sub(from).applyQuaternion(q).add(o), dir = a.dir ?? new V(0, -1, 0).applyQuaternion(a.upperArm), b = body.bladeTurned('L', body.bladeWish('L', dir, a.girdle, a.more)), u = a.upperArm.clone().multiply(back.upperArm), fw = a.upperArm.clone().multiply(a.foreArm), f = fw.clone().multiply(back.foreArm), h = fw.clone().multiply(a.hand).multiply(back.hand)
    const o = new V(); if (a.trunk) { const [collar] = body.shoulder('L', dir, a.girdle, a.more); o.copy(H.head).sub(H.collar).applyQuaternion(collar).add(H.collar) } // for the latissimus the place of the shoulder on the ribcage counts too
    const on = { bladebone: chain(o, b, H.head), armbone: chain(o, u, H.head) }, e = on.armbone(H.elbow); on.ulnabone = chain(e, f, H.elbow)
    const fr = H.wrist.clone().sub(H.elbow).normalize(), rel = f.clone().invert().multiply(h), al = fr.clone().multiplyScalar(rel.x * fr.x + rel.y * fr.y + rel.z * fr.z), tw = new Q(al.x, al.y, al.z, rel.w).normalize(), r0 = new V(...body.rig.radius[0])
    on.radiusbone = chain(on.ulnabone(r0), f.clone().multiply(tw), r0); on.wrist = chain(on.ulnabone(H.wrist), h, H.wrist)
    if (a.trunk) { const { rig, root0 } = body, inv = a.trunk.clone().invert(), hub = new V(...rig.spine.T4), o4 = a.hub; on.spine01 = p => p.clone(); on.root = p => p.clone().sub(root0).sub(o4).applyQuaternion(inv).add(hub) }
    return on
  }
  /** Turns from the angles named above, all other joints as in standing. */
  turns(k, o) {
    if (MUSCLES[k].limb === 'leg') return { thigh: turn(-(o.hip ?? 0)), shin: turn(o.knee ?? 0), foot: turn(-(o.ankle ?? 0)), toes: turn(-(o.toe ?? 0)), toe: o.toe ?? 0 }
    const e = o.shoulder ?? 0, a = { upperArm: turn(-e), foreArm: turn(-(o.elbow ?? 0)), hand: turn(0, o.palm ?? 0, o.wrist ?? 0), grip: o.grip ?? 0, girdle: [0, 0] }
    return MUSCLES[k].limb === 'trunk' ? { ...a, ...this.trunk(turn(0, 0, o.side ?? 0)) } : a
  }
  /** The ribcage's turn against the pelvis, and where its fourth vertebra is, seen from the pelvis. */
  trunk(q, pose) {
    const p = pose?.clone() ?? new this.Pose(); p.q.chest.copy(q); p.q.pelvis.identity(); p.root.set(0, 0, 0); const c = this.body.column(p, p.world()); return { trunk: p.q.chest, hub: c['v.T4'][1].clone().sub(this.body.root0) }
  }
  /** The same from a pose; the right side is looked at in a mirror. */
  of(k, pose, s, upper = pose.q['upperArm' + s]) {
    const m = s === 'L' ? q => q : flip, q = j => m(pose.q[j + s]); if (MUSCLES[k].limb === 'leg') return { thigh: q('thigh'), shin: q('shin').clone().multiply(m(pose.spin(s))), foot: q('foot'), toes: q('toes'), toe: -2 * Math.atan2(pose.q['toes' + s].x, pose.q['toes' + s].w) / D }
    const [dir, girdle, more] = this.body.drive(pose, s, upper); if (s === 'R') dir.x *= -1
    const a = { upperArm: m(upper), foreArm: q('foreArm'), hand: q('hand'), grip: pose.grip[s], girdle, more, dir }
    if (MUSCLES[k].limb !== 'trunk') return a
    if (s === 'L') return { ...a, ...this.trunk(pose.q.chest, pose) }
    const t = this.trunk(pose.q.chest, pose); return { ...a, trunk: flip(t.trunk), hub: new V(-t.hub.x, t.hub.y, t.hub.z) }
  }
  /** Length in metres. `a` = angles by name, or turns from `of`. */
  length(k, a, on) {
    const M = MUSCLES[k]; if (!a.thigh && !a.upperArm) a = this.turns(k, a); on ??= M.limb === 'leg' ? this.leg(a) : this.arm(a)
    const put = p => on[p.bone](p.at), whole = M.line.map(n => this.points[n]), cut = k === 'fdp' ? 3 : k === 'fhl' ? 4 : whole.length, pts = whole.slice(0, cut).map(put); let sum = 0
    for (let i = 1; i < pts.length; i++) sum += string(pts[i - 1], pts[i], this.around(M.round[i - 1], put)).long
    if (k === 'fhl') sum += M.pulley.toe * this.size.leg * a.toe * D
    if (k === 'fdp') for (const j in FINGER) sum -= M.pulley[j] * this.size.hand * FINGER[j] * a.grip * D
    return sum
  }
  /** Corners of the muscle's line on the skeleton as it was solved last, for drawing. */
  line(k, s) {
    const M = MUSCLES[k], { body } = this, side = body['side' + s], put = p => body.carry(body.ix[p.bone] === undefined ? p.bone + '.' + s : p.bone, new V(side * p.at.x, p.at.y, p.at.z)), pts = M.line.map(n => put(this.points[n]))
    return pts.flatMap((p, i) => i ? string(pts[i - 1], p, this.around(M.round[i - 1], put)).line().slice(1) : [p])
  }
  /** How far a muscle is stretched in a pose: `now`, `most` and `more` (against standing) in metres, `share` = 0 at its shortest, 1 at its longest. */
  stretch(k, pose, s) {
    const L = this.long[k], now = this.length(k, this.of(k, pose, s)), most = pose.pin[s] && L.loaded || L.most; return { now, most, more: now - L.rest, share: (now - L.least) / (most - L.least) }
  }
  /** Where the muscles stop the joints of the leg, from tables made once (5 degrees apart). Knee, hip and ankle in degrees, hip counted from the pelvis, for that is where the muscles begin. */
  table(name, lo, hi, make) { return this.memo[name] ??= { lo, row: Array.from({ length: Math.round((hi - lo) / 5) + 1 }, (_, i) => make(lo + 5 * i)) } }
  read({ lo, row }, x) { const t = clamp((x - lo) / 5, 0, row.length - 1), i = Math.min(row.length - 2, Math.floor(t)); return row[i] + (row[i + 1] - row[i]) * (t - i) }
  /** The angle at which such a table has the value `y`. */
  find({ lo, row }, y) { const up = row.at(-1) > row[0]; let i = 0; while (i < row.length - 2 && (row[i + 1] < y) === up && row[i + 1] !== y) i++; const d = row[i + 1] - row[i]; return lo + 5 * (i + clamp(d ? (y - row[i]) / d : 0, 0, 1)) }
  ham() { return this.table('ham', 0, 150, knee => this.far('ham', hip => ({ hip, knee }), 0, 160)) }
  rf() { return this.table('rf', 0, 150, knee => this.far('rf', x => ({ hip: -x, knee }), -120, 40)) }
  hipTop(knee) { return this.read(this.ham(), knee) }
  hipBack(knee) { return this.read(this.rf(), knee) }
  /** The knee cannot get straighter than this with the hip bent so far, nor bend more than that with the hip stretched. */
  kneeLeast(hip) { return hip <= this.ham().row[0] ? -ROM.kneeExtension : this.find(this.ham(), hip) }
  kneeMost(hip) { return -hip <= this.rf().row.at(-1) ? 150 : this.find(this.rf(), -hip) }
  ankleUp(knee, loaded) { return this.read(this.table(loaded ? 'gas1' : 'gas0', 0, 150, knee => this.far('gas', ankle => ({ ankle, knee }), -ROM.plantar, 60, loaded ? this.long.gas.loaded : this.long.gas.most)), knee) }
  toeUp(ankle, loaded) { return this.read(this.table(loaded ? 'fhl1' : 'fhl0', -ROM.plantar, 45, ankle => this.far('fhl', toe => ({ ankle, toe }), -35, 90, loaded ? this.long.fhl.loaded : this.long.fhl.most)), ankle) }
  elbowMost(pose, s, upper) { const a = this.of('tri', pose, s, upper); return this.far('tri', x => ({ ...a, foreArm: turn(-x) }), 0, 150) }
  gripLeast(pose, s) { const a = this.of('fdp', pose, s); return 1 - this.far('fdp', x => ({ ...a, grip: 1 - x }), 0, 1) }
  around(names, put) { return names?.map(n => { const { c, side, r } = this.balls[n], m = put(c); return [m, put(side).sub(m), r] }) }
  /** The largest x between lo and hi at which the muscle is not yet stretched out; `at(x)` = the pose for it. It grows longer from lo to hi. */
  far(k, at, lo, hi, most = this.long[k].most) {
    if (this.length(k, at(hi)) <= most) return hi; if (this.length(k, at(lo)) > most) return lo
    for (let n = 0; n < 12; n++) { const m = (lo + hi) / 2; this.length(k, at(m)) <= most ? lo = m : hi = m } return lo
  }
}

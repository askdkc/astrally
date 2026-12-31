// Things in the hand of a body: what they are, how a hand takes them, where they are then. The closing itself is in grip.js.
//
// `pose.tool` = { tool, s, two, way, size, by, roll }: which thing, the hand that has it (the upper one of two), both hands or not, the way of holding, the thickness
// in millimetres, the hand that leads, and how the other hand has turned round the handle. The finger angles are not kept: they follow from the hand of
// the person who holds the thing, so another person gets their own.
import { Matrix4, Quaternion as Q, Vector3 as V } from 'three'
import { GIVE, ball, grasp, lay, rest, rod, bones, oppose, close, padContact } from './grip.js'
import * as T from 'three'
import { near, skinNear } from './touch.js'
import { excess, FINGER_ENDS } from './limits.js'

const D = Math.PI / 180, clamp = (x, a, b) => Math.min(b, Math.max(a, x))
// Estimated search bounds for contact with the model ball and handles.
export const ENDS = FINGER_ENDS
/** A bat: half its thickness at u metres from the end of its knob (own shape, of usual size: handle 24.5 mm, barrel 64 mm, 84 cm). */
const bat = u => { const s = (a, b) => { const t = clamp((u - a) / (b - a), 0, 1); return t * t * (3 - 2 * t) }; return u < .002 ? .0215 : u < .011 ? .0235 : .0122 + .0113 * (1 - s(.011, .021)) + .0010 * s(.2, .34) + .0188 * s(.34, .62) }
export const TOOLS = {
  ball: { kind: 'ball', r: .0366, ways: ['palm', 'seam'] },
  bat: { kind: 'rod', long: .84, r: bat, way: { from: .060 } },
  bar: { kind: 'rod', long: .5, size: [15, 70, 30] }
}

/** The way from the numbers of a hand (grip.js) into the body at rest: origin, three directions as columns, and -1 for the hand whose numbers are mirrored. */
export function frame(b, s) {
  const A = b.A['hand' + s], c = [new V(0, -1, 0), new V(0, 0, 1), new V(-b['side' + s], 0, 0)].map(v => v.applyQuaternion(A)); return { o: b.H[b.ix['wrist.' + s]], c, flip: b['side' + s] }
}
const into = (F, p) => { const v = p.clone().sub(F.o); return F.c.map(c => v.dot(c)) }, line = (F, a) => F.c[0].clone().multiplyScalar(a[0]).addScaledVector(F.c[1], a[1]).addScaledVector(F.c[2], a[2])
export const out = (F, p) => line(F, p).add(F.o)
const unit = a => { const l = Math.hypot(...a); return a.map(x => x / l) }, minus = (a, b) => a.map((x, i) => x - b[i]), cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]
/** Joints and axes of the five digits. A finger opens sideways about the line out of the palm and bends in its own plane, so that the tips come together in
 *  the closed hand. The thumb swings in front of the palm about the line of the middle finger, opens beside it, and bends towards its pad. */
export function digits(b, s) {
  const F = frame(b, s); return [1, 2, 3, 4, 5].map(f => {
    const joints = [1, 2, 3].map(k => into(F, b.H[b.ix[`finger${f}-${k}.${s}`]])), t = unit(minus(joints[2], joints[0]))
    if (f === 1) { const u = [0, -1, .15], k = u[0] * t[0] + u[1] * t[1] + u[2] * t[2]; return { joints, axes: [[1, 0, 0], [0, 0, 1], unit(cross(t, unit(u.map((x, i) => x - k * t[i]))))] } }
    const h = unit([t[1], -t[0], 0]); return { joints, axes: [[0, 0, 1], h, h] }
  })
}
/** Turns of the finger bones against the hand, in the body at rest: [digit][bone] = quaternion. */
export function turns(b, s, angles) {
  const all = (b.digitsOf ??= {})[s] ??= digits(b, s), F = frame(b, s), q = (a, deg) => new Q().setFromAxisAngle(line(F, a), deg * D * F.flip)
  return all.map((d, i) => { const x = angles[i], one = q(d.axes[0], x[0]).multiply(q(d.axes[1], x[1])), two = one.clone().multiply(q(d.axes[2], x[2])); return [one, two, two.clone().multiply(q(d.axes[2], x[3]))] })
}
// Precomputed with dev/q4c2-fist.mjs on the two bind meshes. Key by
// wrist-to-middle knuckle span (rounded mm) so a skeleton-only solver
// uses the same fit without loading skin or storing a body in the pose.
const fistFit = {
  81: [[20,-25,11,45],[-8,56.51043678741736,80.08092942931451,73.32373860439306],[0,63.00574940177879,93.634745745076,76.71156905799727],[1,63.95524484040109,92.9934294070888,79],[3,63.45560203193733,87.71879353217994,79]],
  106: [[25,-17,19,34],[-8,57.6096943050849,80.52007017909403,73.7801786101386],[0,65.26972622916104,92.53964570519612,77.14060678319026],[1,67.85315360489608,90.21257769720168,78.25261255908777],[3,62.79668317293086,87.89356171238639,79]]
}
// Absolute MP/PIP/DIP flexion including the bind pose. The first number
// is spread. The thumb instead uses opposition, spread, MP and IP.
// Keep the resting bends here for skeleton-only thumbnails (no handOf).
const resting = {
  81: [[16.49,12.92,5.68],[20.99,5.37,2.29],[20.04,6.01,0],[21.54,11.28,0]],
  106: [[15.39,12.48,5.22],[18.73,6.46,1.86],[16.15,8.79,.75],[22.2,11.11,0]]
}
const straight = [[-17,1,1,1],[2,1,1,1],[13,1,1,1],[20,1,1,1]]
const fan = [[14,2,2,1],[12,1,1,1],[6,2,2,1],[-8,4,2,2]]
// The palm moves slightly with the thumb and adjacent fingers. Fit PIP
// flexion to the two skins, leaving the other hinges common to both.
function shapeFit(span) {
  const small = span === 81
  const folded = (index,middle,ring,little) => [
    [2,72,index,70],[4,77,middle,74],[7,76,ring,74],[4,74,little,76]
  ]
  const curl = small ? folded(79.5,91.5,85,84) : folded(80.5,92,86,84.5)
  const point = small ? folded(0,93,85.5,84) : folded(0,93.5,86.5,84.5)
  const peace = small ? folded(0,0,84.5,82.5) : folded(0,0,85,83)
  const pinkie = small ? folded(81.5,92,81,0) : folded(83.5,93,81.5,0)
  return {
    flat: [[-10,-30,12,3], ...straight],
    spread: [[-10,0,-10,-8],[8,2,2,1],[5,1,1,1],[0,2,2,1],fan[3]],
    point: [[35,-9,17,36],[-8,2,2,1], ...point.slice(1)],
    peace: [[51,small?-8:-9,15,37],[2,1,1,1],[-10,5,2,1], ...peace.slice(2)],
    thumb: [[-7,-4,-12,-5], ...curl],
    pinkie: [[17,-11,10,31], ...pinkie.slice(0,3),[0,4,3,2]],
    fingerHeart: [[10,-20,-8,1],[-6,75,32,12], ...curl.slice(1)],
    ok: [[8,-20,3,16],[-2,31,57,38], ...fan.slice(1)],
    flick: [[12,-21,13,22],[-3,small?25:20,88,62], ...curl.slice(1)],
    claw: [[5,14,27,44], ...fan.map(([x])=>[x,12,64,45])],
    gun: [[-10,3,-18,-7],[-10,2,2,1], ...curl.slice(1)],
    clasp: [[16,-8,6,10],[-9,2,2,1],[14,38,57,32],[3,42,68,37],[-9,42,70,39]],
    heart: [[15,-9,-10,-7], ...straight.map(([x])=>[x,8,51,55])]
  }
}
const shapes = {81:shapeFit(81), 106:shapeFit(106)}
export const handShapes = ['fist', ...Object.keys(shapes[81])]
export const paired = name => name === 'clasp' || name === 'heart'
export function handAngles(b,s,name) {
  const span = Math.round(1000*b.H[b.ix['wrist.'+s]].distanceTo(b.H[b.ix['finger3-1.'+s]]))
  if (name === 'fist') return fistFit[span]
  return shapes[span][name].map((x,i) => i ? x.map((a,k) => k ? a-resting[span][i-1][k-1] : a) : x)
}
export function fistTurns(b, s, amount, g, name = 'fist') {
  const cache = (b.fists ??= {})[s] ??= {}
  const full = cache[name] ??= turns(b, s, handAngles(b,s,name))
  if (amount === 1) return full
  // Interpolate at each hinge. The cumulative turn of a fingertip can
  // exceed half a revolution and would take the short way through the back.
  const A = b.A['hand'+s], hinge = new V(0,0,-b['side'+s]).applyQuaternion(A)
  const th = new V(0,-1,0).applyQuaternion(A)
  // Release the thumb and knuckles before the other joints uncurl,
  // so the index fingertip clears the base of the thumb.
  const blend = amount * (.75 + .25 * amount)
  const base = name === 'fist' ? amount ** 3 : blend
  const tip = name === 'fist' ? amount ** 2 * (3 - 2 * amount) : blend
  return full.map((digit, i) => {
    const knuckle = !i && name === 'pinkie' ? amount ** 2.5 : base
    const q = new Q()
    return digit.map((target, k) => {
      const local = k ? digit[k-1].clone().invert().multiply(target) : target
      const normal = new Q()
      if (!i && !k) normal.setFromAxisAngle(th, D * g * 38 * b['side'+s])
      normal.multiply(new Q().setFromAxisAngle(hinge, D * g * (i ? [68,92,75] : [10,35,40])[k]))
      return q.multiply(normal.slerp(local, i && k ? tip : knuckle)).clone()
    })
  })
}

/** The hand as grip.js wants it, from the skin of the body at rest. */
export function handOf(b, s) {
  const kept = (b.handsOf ??= {}); if (kept[s]) return kept[s]
  const F = frame(b, s), all = digits(b, s), { J, W, P } = b.flesh, palm = [], palmId = [], own = all.map(() => ({ skin: [], weights: [], part: [], id: [] }))
  const at = new Map(); [1, 2, 3, 4, 5].forEach((f, i) => [1, 2, 3].forEach(k => at.set(b.ix[`finger${f}-${k}.${s}`], [i, k])))
  for (let i = 0; i < P.length / 3; i++) {
    let c = 0; for (let k = 1; k < 4; k++) if (W[i * 4 + k] > W[i * 4 + c]) c = k
    const j = J[i * 4 + c], where = at.get(j); if (!where && j !== b.ix['wrist.' + s]) continue
    const p = into(F, new V(P[i * 3], P[i * 3 + 1], P[i * 3 + 2])); if (!where) { palm.push(...p); palmId.push(i); continue }
    const o = own[where[0]], w = [0, 0, 0, 0]; for (let k = 0; k < 4; k++) { const n = at.get(J[i * 4 + k]); w[n && n[0] === where[0] ? n[1] : 0] += W[i * 4 + k] / 255 }
    o.skin.push(...p); o.weights.push(...w); o.part.push(where[1] - 1); o.id.push(i)
  }
  const ends = all.map((d, i) => {
    const o = own[i], [p, q, r] = d.joints, t = unit(minus(r, q)); let far = 0, tip = r
    for (let k = 0; k < o.part.length; k++) if (o.part[k] === 2) { const v = [0, 1, 2].map(n => o.skin[k * 3 + n] - r[n]), u = v[0] * t[0] + v[1] * t[1] + v[2] * t[2]; if (u > far) { far = u; tip = [0, 1, 2].map(n => o.skin[k * 3 + n]) } }
    // Transverse half-width in the middle third of each bone. A radial
    // median includes the depth of the palm at the webs between fingers.
    const thick = [0, 1, 2].map(n => {
      const a = [p,q,r][n], v = new V(...minus([q,r,tip][n],a))
      const axis = new V(...d.axes[1]).cross(v).cross(v).normalize(), w = []
      for (let k = 0; k < o.part.length; k++) {
        const point = new V().fromArray(o.skin,3*k).sub(new V(...a)), u = point.dot(v)/v.lengthSq()
        if (u > .32 && u < .68) w.push(point.dot(axis))
      }
      return w.length ? (Math.max(...w)-Math.min(...w))/2 : .007
    })
    // how far each joint is bent already in the body at rest
    const steep = v => Math.atan2(v[2], Math.hypot(v[0], v[1])) / D, e = r.map((x, n) => r[n] + (tip[n] - r[n]) * .86), dirs = [minus(q, p), minus(r, q), minus(e, r)].map(steep), bent = i ? [dirs[0], dirs[1] - dirs[0], Math.max(0, dirs[2] - dirs[1])] : [0, 0, 0]
    const E = ENDS, low = i ? [-20, E.mp[0] - bent[0], E.pip[0] - bent[1], E.dip[0] - bent[2]] : [-10, -30, E.thumb.mp[0], E.thumb.ip[0]], high = i ? [20, E.mp[1] - bent[0], E.pip[1] - bent[1], E.dip[1] - bent[2]] : [90, 25, E.thumb.mp[1], E.thumb.ip[1]]
    return { ...d, tip: r.map((x, n) => x + (tip[n] - x) * (1 - thick[2] / Math.max(far, 1e-6))), thick, bent, low, high, skin: new Float64Array(o.skin), weights: new Float64Array(o.weights), part: o.part, id: o.id }
  })
  return kept[s] = { digits: ends, palm: new Float64Array(palm), palmId, size: Math.hypot(...ends[2].joints[0]) }
}

/** Takes a thing into the hand: angles of the five digits, and the thing's place in the numbers of the hand. The same for both hands, so the left one is asked. */
export function plan(b, o) {
  const key = JSON.stringify(o), kept = b.plans ??= new Map(); if (kept.has(key)) return kept.get(key)
  const H = handOf(b, 'L'), T = TOOLS[o.tool], k = H.size
  let thing, c, a, r, angles
  if (T.kind === 'ball') {
    r = T.r
    const seam = o.way === 'seam'
    c = rest(H.palm, r, { at: [k*(o.x ?? (seam ? 1.07 : .98)), k*(o.y ?? (seam ? .1 : .05))], off: o.off ?? (seam ? .010 : .0015) })
    a = [0, 1, 0]; thing = ball(c, r)
    const thumb = { ease: seam ? [40,20,5,10] : [20,15,5,10], from: [[20,20,5,10],[40,25,5,10],[55,20,10,15]],
      over: p => p[2]-c[2]+r*(seam ? .1 : .35) }
    const wants = H.digits.slice(1).map((d,i) => {
      if (i === 3) return {want:[0,0,0],ease:[6,22,24,14],free:[.3,.15,.12,.12]}
      return {want: seam ? [0,.1,2] : [.2,.6,1], free:[.45,.005,.004,.004]}
    })
    angles = grasp(H,thing,{spread:seam ? [-2,2,1,6] : [-5,4,6,6],wants,thumb}).angles
  } else {
    const size = clamp(o.size ?? 30,15,70)
    r = T.r ?? (() => size/2000)
    const from = o.from ?? T.way?.from ?? T.long/2
    // Interpolate between solutions on this hand, then re-seat the thumb.
    // Independent searches at each millimetre can jump between local minima.
    const anchors = Array.from({length:12},(_,i) => 15+i*5)
    if (o.tool === 'bar' && !anchors.includes(size)) {
      const hi = anchors.findIndex(n => n > size), lo = hi-1
      const t = (size-anchors[lo])/(anchors[hi]-anchors[lo])
      const [l,u] = [lo,hi].map(i => plan(b,{...o,size:anchors[i]}))
      const mix = (v,w) => v.map((x,i) => x+(w[i]-x)*t)
      a = unit(mix(l.a,u.a)); c = mix(l.thing.c,u.thing.c)
      angles = l.angles.map((x,i) => mix(x,u.angles[i]))
    } else {
      const scaled = r(from)*2/k
      // A long palm seats the bat closer to the thumb web.
      const long = o.tool === 'bat' ? clamp((k-.082)/.024,0,1) : 0
      const x = o.x ?? .9-.15*long+.05*clamp((scaled-.5)/.38,0,1)
      ;({c,a} = lay(H.palm,r,{at:[k*x,0],slant:o.slant ?? 12-3*long,along:from}))
      // Allow for the motion of the web at the base of the fingers on a narrow handle.
      c[2] += .00025 - Math.max(0,.065-.18*scaled)*Math.max(0,k-.076)*2
      if (o.tool === 'bat' && from > T.way.from) c[2] -= .00045
    }
    thing = rod(c,a,u => r(u+from))
    thing.over = p => p[2]-thing.c[2]-a[2]*p[1]/a[1]
    const width = r(from)*2/k, spread = o.spread ?? [-5,4,9,12]
    const four = angles?.slice(1) ?? H.digits.slice(1).map((d,i) => {
      const s = spread[i], bend = 100/(1+width*3), x = [s,[18,30,32,20][i],bend,.6*bend]
      return close(d,thing,{from:[x,[s,10,30,15]],ease:x,free:[.4,.012,.01,.01]}).x
    })
    const thumb = oppose(H,thing,four,angles ? [angles[0]] : [[42,0,15,20],[60,5,0,15],[50,25,0,10],[32,18,10,25]],[52,10,10,18])
    angles = [padContact(H,thing,four,thumb),...four]; c = c.map((x,i) => x-a[i]*from)
  }
  const made = { ...o, thing, c, a, r, angles }
  made.gaps = touching(b,'L',made).gaps
  made.onFinger = T.kind === 'rod' && made.gaps[0][2] > GIVE
  kept.set(key,made); return made
}
/** Joint angles as a goniometer would show them (about): the bend at rest and the bend of the grip together. */
export function bends(b, angles) { return handOf(b, 'L').digits.map((d, i) => d.bent.map((x, n) => Math.round(x + angles[i][n + 1]))) }

/** The hands that have the thing. */
export const holders = h => !h ? [] : h.two ? [h.s, h.s === 'L' ? 'R' : 'L'] : [h.s]
/** How the hand `s` holds, or null. Of two hands the lower one sits at the knob, the upper one right above it. */
export function held(b, h, s) {
  if (!h || !b.flesh || !holders(h).includes(s)) return null; const o = { tool: h.tool }; if (h.way) o.way = h.way; if (TOOLS[h.tool].size) o.size = h.size
  if (h.two && s === h.s) o.from = Math.round((TOOLS[h.tool].way.from + breadth(b)) * 1000) / 1000; return plan(b, o)
}
/** Room that a closed hand takes on a handle. */
export function breadth(b) { const [, i, , , l] = handOf(b, 'L').digits; return i.joints[0][1] - l.joints[0][1] + i.thick[1] + l.thick[1] + .015 }
/** From the thing (its length along y, for a rod from its end; the palm on the side of -z) into the body at rest, for the hand s. */
export function seat(b, s, p) {
  const F = frame(b, s), y = line(F, p.a).normalize(), z = F.c[2].clone().addScaledVector(y, -F.c[2].dot(y)).normalize(); return new Matrix4().makeBasis(y.clone().cross(z), y, z).setPosition(out(F, p.c))
}
/** Where the thing is, for the pose that `b` shows. */
export function toolAt(b, h) { const s = h.by ?? h.s, p = held(b, h, s); return p && b.m[b.ix['wrist.' + s]].clone().multiply(seat(b, s, p)) }

/** Brings the hand `s` to a thing at T, turned by `roll` degrees round it. Returns what is missing: metres to the wrist's place, degrees beyond its ends. */
function bring(b, pose, s, T, p, roll, elbow) {
  const j = 'hand' + s, wr = b.ix['wrist.' + s], M = T.clone().multiply(new Matrix4().makeRotationY(roll * D)).multiply(seat(b, s, p).invert()), goal = b.H[wr].clone().applyMatrix4(M), q = new Q().setFromRotationMatrix(M).multiply(b.A[j])
  b.reach(pose, 'arm', s, goal, elbow ?? null); const w = pose.world(); pose.q[j].copy(w['foreArm' + s].invert().multiply(q)); const past = b.limits ? excess(j, pose.q[j], b.state(pose, j)) : 0; b.solve(pose)
  return { miss: b.at('wrist.' + s).distanceTo(goal), past, bent: 2 * Math.acos(clamp(Math.abs(pose.q[j].w), 0, 1)) / D }
}
const bad = r => r.miss * 3000 + r.past * 6 + r.bent * .15
const arms = [...'LR'].flatMap(s => ['upperArm','foreArm','hand'].map(j => j+s))
const other = s => s === 'L' ? 'R' : 'L'
const copyArm = (to,from,s) => {
  for (const j of arms) if (j.endsWith(s)) to.q[j].copy(from.q[j])
}
function legal(b,pose) {
  return b.excess(pose,arms)<.01 && !skinNear(b,-.0005).length &&
    !near(b,.0003).some(c => /upperArm|ulna|radius|hand/.test(c.a+c.b)) && !bumps(b,pose.tool).length
}
// Never leave an arm in a trial position or keep trial hits in the UI.
function attempt(b,pose,solve) {
  const limits = b.limits, hits = b.hits
  b.limits = true; b.hits = []
  try { return solve() }
  finally { b.limits = limits; b.hits = hits; b.solve(pose) }
}
/** Keep the leading hand fixed. Try its previous relative roll first. */
export function follow(b, pose, { fresh = false, by } = {}) {
  const h = pose.tool
  if (!h?.two) return true
  return attempt(b,pose,() => {
    const lead = by ?? h.by ?? h.s, s = other(lead), p = held(b,h,s)
    const roll = ((h.roll ?? 0)%360)*(lead === (h.by ?? h.s) ? 1 : -1)
    b.solve(pose)
    const T = toolAt(b,{...h,by:lead})
    if (b.excess(pose,arms.filter(j=>j.endsWith(lead)))>.009) return false
    const tries = fresh || h.roll === undefined ?
      Array.from({length:12},(_,i)=>roll+30*i) : [roll,roll-4,roll+4]
    for (const r of tries) {
      const t = pose.clone()
      t.tool.by = lead; t.tool.roll = r
      const x = bring(b,t,s,T,p,r)
      if (x.miss>.00025 || x.past>.009 || !legal(b,t)) continue
      copyArm(pose,t,s); h.by = lead; h.roll = r
      return true
    }
    return false
  })
}
export const stance = { at:[.12,-.06,.24], along:[.35,.85,-.35] }
/** Search each arm about the same fixed axis, then check the pair together.
 *  A failed offer does not change either arm. */
export function offer(b,pose,{at,along}=stance) {
  const h = pose.tool, k = b['side'+h.s], start = pose.clone()
  const rest = b.preset('stand')
  for (const j of arms) if (!pose.rules.lock[j]) start.q[j].copy(rest.q[j])
  const w = b.solve(start)
  const way = v => new V(k*v[0],v[1],v[2]).applyQuaternion(w.chest)
  const y = way(along).normalize(), z = way([0,0,1])
  z.addScaledVector(y,-z.dot(y)).normalize()
  const o = b.at('upperarm01.L').lerp(b.at('upperarm01.R'),.5).add(way(at))
  const T = new Matrix4().makeBasis(y.clone().cross(z),y,z).setPosition(o.addScaledVector(y,-held(b,h,h.s).from))
  return attempt(b,pose,() => {
    const choices = s => {
      b.solve(start)
      const pole = b.at('upperarm01.'+s).add(way([s === h.s ? .35 : -.35,-.35,-.05]))
      const p = held(b,h,s), list = []
      function sample(roll) {
        const t = start.clone(), r = bring(b,t,s,T,p,roll,pole)
        list.push({t,roll,...r,cost:bad(r)})
      }
      for (let r=-180; r<180; r+=45) sample(r)
      for (const step of [22.5,11.25,5.625]) {
        const center = list.sort((a,b)=>a.cost-b.cost)[0].roll
        sample(center-step); sample(center+step)
      }
      return list.filter(r=>r.past<.009 && r.miss<.0002).sort((a,b)=>a.cost-b.cost)
    }
    const top = choices(h.s), low = choices(other(h.s))
    for (const a of top) for (const c of low) {
      const t = a.t.clone()
      copyArm(t,c.t,other(h.s))
      t.tool.by = h.s; t.tool.roll = c.roll-a.roll
      b.solve(t)
      if (!legal(b,t)) continue
      for (const s of 'LR') copyArm(pose,t,s)
      Object.assign(h,t.tool)
      return a.cost+c.cost
    }
    return Infinity
  })
}
/** Which corners of the skin lie on the thing, and how deep the deepest one is. */
export function touching(b, s, p) {
  const H = handOf(b,s), cache = H.contacts ??= new WeakMap()
  if (cache.has(p)) return cache.get(p)
  // A vertex at the web can belong to two different fingers. Blend all
  // four bone weights here, including those on the palm side of the web.
  const {J,W} = b.flesh, maps = [], on = new Set()
  H.digits.forEach((d,i) => {
    const {turns,at} = bones(d,p.angles[i])
    turns.forEach((R,k) => {
      const m = new Matrix4().set(...R.slice(0,3),0,...R.slice(3,6),0,...R.slice(6),0,0,0,0,1)
      maps[b.ix['finger'+(i+1)+'-'+(k+1)+'.'+s]] = m.setPosition(new V(...at[k]).sub(new V(...d.joints[k]).applyMatrix4(m)))
    })
  })
  const u = new V(), v = new V(), w = new V()
  function measure(S, ids, parts) {
    const min = parts ? [1,1,1] : [1]
    ids.forEach((id,i) => {
      u.fromArray(S,3*i); v.set(0,0,0)
      for (let k = id*4; k < id*4+4; k++) if (W[k]) {
        const m = maps[J[k]]
        v.addScaledVector(m ? w.copy(u).applyMatrix4(m) : u,W[k]/255)
      }
      const gap = p.thing.depth(v.x,v.y,v.z), part = parts?.[i] ?? 0
      if (gap < GIVE) on.add(id)
      min[part] = Math.min(min[part],gap)
    })
    return min
  }
  const [palm] = measure(H.palm,H.palmId), gaps = H.digits.map(d => measure(d.skin,d.id,d.part))
  const result = { on, gaps, palm, deep: -Math.min(0,palm,...gaps.flat()) }
  cache.set(p,result)
  return result
}
/** Bends of a grip as one number, for the muscle that closes the fingers (muscle.js). */
export const asGrip = p => { const m = p.angles[2]; return clamp((m[1] + m[2] + m[3]) / 235, 0, 1) }
/** What the thing runs into: parts of the body that are not the holding hands, and the floor. */
export function bumps(b, h) {
  const T = toolAt(b, h); if (!T) return []; const I = T.clone().invert(), t = TOOLS[h.tool], out = new Set(), { J, W, P, id } = b.flesh, v = new V(), x = new V(), own = holders(h).map(s => 'hand' + s), r = t.kind === 'ball' ? null : t.r ?? (() => (h.size ?? 30) / 2000)
  const deep = p => r ? p.y < 0 || p.y > t.long ? 1 : Math.hypot(p.x, p.z) - r(p.y) : p.length() - t.r
  for (let i = 0; i < id.length; i++) { if (own.includes(id[i])) continue; x.set(0, 0, 0); for (let k = 0; k < 4; k++) { const w = W[i * 4 + k] / 255; if (w) x.addScaledVector(v.set(P[i * 3], P[i * 3 + 1], P[i * 3 + 2]).applyMatrix4(b.m[J[i * 4 + k]]), w) } if (deep(x.applyMatrix4(I)) < 0) out.add(id[i]) }
  if (b.soft) {
    skinNear(b)
    for (const part of trunkHits(b,h,I)) out.add(part)
  }
  const slope = Math.hypot(I.elements[4],I.elements[6])
  const low = r ? Math.min(...[0,.005,.011,t.long].map(y=>v.set(0,y,0).applyMatrix4(T).y-r(y)*slope)) : v.setFromMatrixPosition(T).y-t.r
  if (low < 0) out.add('floor')
  return [...out]
}
/** Called after skinNear has placed the tissue for the current solve. */
export function trunkHits(b,h,I = toolAt(b,h).invert()) {
  const t = TOOLS[h.tool], r = t.kind === 'ball' ? null : t.r ?? (() => (h.size ?? 30)/2000)
  const out = new Set(), v = new V()
  // The knob or a narrow handle can pass between surface vertices.
  // Use the same placed tissue as the arm tests, also inside the trunk.
  if (b.soft) {
    for (const name of ['belly','hip','chest','face']) {
      const a = b.soft[name].at
      for (let i=0;i<a.length;i+=4) {
        v.fromArray(a,i).applyMatrix4(I)
        const u = r ? clamp(v.y,0,t.long) : 0
        const gap = r ? Math.hypot(Math.max(0,Math.hypot(v.x,v.z)-r(u)),v.y-u) : v.length()-t.r
        if (gap<a[i+3]) { out.add(name); break }
      }
    }
  }
  return out
}
/** The shape of a thing for the 3D library T. */
export function shape(T, h) {
  const t = TOOLS[h.tool], g = new T.Group(), add = (geo, color, rough) => { const m = new T.Mesh(geo, new T.MeshStandardMaterial({ color, roughness: rough })); m.castShadow = m.receiveShadow = true; m.userData = { asset: 'tool/' + h.tool }; m.frustumCulled = false; g.add(m) }
  if (t.kind === 'ball') {
    add(new T.SphereGeometry(t.r, 48, 32), 0xf3f0e6, .55)
    // the seam: one closed line over the ball, a double row of stitches
    const A = .44, at = u => { const a = Math.PI / 2 - (Math.PI / 2 - A) * Math.cos(u), b = u / 2 + A * Math.sin(2 * u); const v = new V(Math.sin(a) * Math.cos(b), Math.sin(a) * Math.sin(b), Math.cos(a))
      if (h.way === 'seam') {
        // Tangent across the two distal pads. Mirror the ball with the hand.
        v.applyAxisAngle(new V(0,1,0),1.72).applyAxisAngle(new V(1,0,0),-.115)
        if (h.s === 'R') v.x *= -1
      }
      return v }, pts = Array.from({ length: 200 }, (_, i) => at(i / 200 * 4 * Math.PI).multiplyScalar(t.r-.0003))
    add(new T.TubeGeometry(new T.CatmullRomCurve3(pts, true), 400, .0007, 5, true), 0xb3202a, .7)
    const s = []; for (let i = 0; i < 108; i++) { const u = i / 108 * 4 * Math.PI, o = at(u), d = at(u + .01).sub(o).normalize(), n = d.clone().cross(o).normalize(); for (const k of [1, -1]) { const e = o.clone().multiplyScalar(1.004).addScaledVector(n, k * .075).addScaledVector(d, .04).normalize().multiplyScalar(t.r-.00015); s.push(new T.TubeGeometry(new T.LineCurve3(o.clone().multiplyScalar(t.r-.00015), e), 1, .00045, 4)) } }
    const n = s.reduce((a, x) => a + x.attributes.position.count, 0), P = new Float32Array(n * 3), N = new Float32Array(n * 3), F = []; let c = 0; for (const x of s) { P.set(x.attributes.position.array, c * 3); N.set(x.attributes.normal.array, c * 3); F.push(...[...x.index.array].map(i => i + c)); c += x.attributes.position.count }
    const q = new T.BufferGeometry(); q.setAttribute('position', new T.BufferAttribute(P, 3)); q.setAttribute('normal', new T.BufferAttribute(N, 3)); q.setIndex(F); add(q, 0xb3202a, .7); return g
  }
  const r = t.r ?? (() => (h.size ?? 30) / 2000), pts = [new T.Vector2(0, 0)]; for (let u = 0; u < t.long - .012; u += u < .03 ? .001 : .008) pts.push(new T.Vector2(r(u) - (u === 0 ? .003 : 0), u)); const e = t.long, R = r(e); for (let i = 0; i <= 6; i++) pts.push(new T.Vector2(R * Math.cos(i * Math.PI / 12), e - .012 + .012 * Math.sin(i * Math.PI / 12)))
  add(new T.LatheGeometry(pts, 48), h.tool === 'bat' ? 0xc59a63 : 0x8f989c, h.tool === 'bat' ? .5 : .4); return g
}
/** Points of the outside of a thing in the world, for the frame of a picture. */
export function ends(b, h) {
  if (!h) return []
  const T = toolAt(b,h), t = TOOLS[h.tool], box = []
  if (!T) return box
  const radius = t.kind === 'ball' ? t.r : t.r ? .032 : (h.size ?? 30)/2000
  for (const x of [-radius,radius]) for (const z of [-radius,radius])
    for (const y of t.long ? [0,t.long] : [-radius,radius]) box.push(new V(x,y,z).applyMatrix4(T))
  return box
}

// Spread the change of rotation across the inside of each knuckle. Keep
// opposite banks of a crease separate, but weld duplicates at UV seams.
export function fingerSkin(b, J, W, P, F) {
  // At the wrist crease, soften the change of weight around the midpoint
  // without moving either end or changing which bone owns a vertex.
  const wrist = b.bones.map(x=>x.name.startsWith('wrist'))
  const fore = b.bones.map(x=>x.name.startsWith('lowerarm02'))
  for (let i=0;i<W.length;i+=4) {
    let a, c
    for (let j=i;j<i+4;j++) if (W[j]) {
      if (wrist[J[j]]) a=j
      if (fore[J[j]]) c=j
    }
    if (a===undefined || c===undefined) continue
    const sum=W[a]+W[c], x=W[a]/sum
    const shift=Math.trunc(4*sum*x*(1-x)*(.5-x))
    W[a]+=shift; W[c]-=shift
  }
  const hand = b.bones.map(x => /^(wrist|finger)/.test(x.name))
  const used = new Set(), unique = new Map(), vertices = [], at = []
  for (let i = 0; i < P.length / 3; i++) {
    let j = 4*i
    for (let k = j+1; k < 4*i+4; k++) if (W[k] > W[j]) j = k
    if (!hand[J[j]]) continue
    const key = P[3*i] + '/' + P[3*i+1] + '/' + P[3*i+2]
    if (!unique.has(key)) {
      const v = { i, ids: [], edges: new Map() }
      vertices.push(v); unique.set(key, v)
      for (let k = 4*i; k < 4*i+4; k++) if (W[k]) used.add(J[k])
    }
    at[i] = unique.get(key)
    at[i].ids.push(i)
  }
  if (!vertices.length) return
  const bones = [...used], n = bones.length
  for (let f = 0; f < F.length; f += 3) for (let k = 0; k < 3; k++) {
    const a = at[F[f+k]], c = at[F[f+(k+1)%3]]
    if (!a || !c || a === c) continue
    const i = 3*a.i, j = 3*c.i, w = 1/Math.hypot(P[i]-P[j], P[i+1]-P[j+1], P[i+2]-P[j+2])
    a.edges.set(c,w); c.edges.set(a,w)
  }
  for (const v of vertices) {
    v.a = new Float32Array(n); v.b = new Float32Array(n)
    for (let k = 4*v.i; k < 4*v.i+4; k++) if (W[k]) v.a[bones.indexOf(J[k])] += W[k]
    v.near = [...v.edges]
    v.share = .65 / (v.near.reduce((sum,[,w]) => sum+w,0) || 1)
  }
  // The thumb shares a long web with the index. Do not spread its
  // motion as far as the tightly folded hinges of the four fingers.
  const thumb = bones.map(j => b.bones[j].name.startsWith('finger1'))
  for (let t = 0; t < 22; t++) {
    for (const v of vertices) {
      if (!v.near.length) continue
      if (t === 5) v.fixed = v.a.slice()
      for (let j = 0; j < n; j++) v.b[j] = .35*v.a[j]
      for (const [u,w] of v.near) for (let j = 0; j < n; j++) v.b[j] += u.a[j]*w*v.share
    }
    for (const v of vertices) if (v.near.length) { const a = v.a; v.a = v.b; v.b = a }
  }
  for (const v of vertices) {
    const {ids, a, fixed} = v
    if (!fixed || ids.some(i=>[0,1,2,3].some(k=>W[4*i+k] && !hand[J[4*i+k]]))) continue
    for (let j=0;j<n;j++) if (!hand[bones[j]]) fixed[j] = a[j] = 0
    const mix = Math.min(1, fixed.reduce((s,x,k) => s+(thumb[k]?x:0),0)/128)
    for (let k = 0; k < n; k++) a[k] += mix*(fixed[k]-a[k])
    const keys = Array.from(a.keys()).sort((i,j) => a[j]-a[i]).slice(0,4)
    const sum = keys.reduce((s,k) => s+a[k],0)
    // Leave the forearm blend and the heel of the palm alone.
    if (!keys.some(k => a[k] >= .5 && b.bones[bones[k]].name.startsWith('finger'))) continue
    for (const i of ids) {
      let left = 255
      for (let k = 3; k >= 0; k--) {
        J[4*i+k] = bones[keys[k]]
        W[4*i+k] = k ? Math.round(255*a[keys[k]]/sum) : left
        left -= W[4*i+k]
      }
    }
  }
}

// Pose changes are independent of the DOM so a refused grip leaves the
// previous frame intact, including its history and free hand.
export const occupied = (pose,s) => holders(pose.tool).includes(s)
export function syncGrip(body,pose) {
  for (const s of holders(pose.tool)) pose.grip[s] = asGrip(held(body,pose.tool,s))
}

// Preserve exact saved poses when they already fit, including after a flip.
export function fitHands(b,pose) {
  const h = pose.tool
  if (!h) return true
  syncGrip(b,pose)
  if (!h.two) return true
  b.solve(pose)
  if (Number.isFinite(h.roll)) {
    const s = holders(h).find(a => a !== (h.by ?? h.s))
    const target = toolAt(b,h).multiply(new T.Matrix4().makeRotationY(h.roll*Math.PI/180))
    const actual = b.m[b.ix['wrist.'+s]].clone().multiply(seat(b,s,held(b,h,s)))
    const close = actual.elements.every((v,i) => Math.abs(v-target.elements[i]) < (i<12 ? 1e-6 : .0003))
    if (close && legal(b,pose)) return true
    if (follow(b,pose)) return true
  }
  // A seated knee or the floor can occupy the usual batting position.
  return [stance, {at:[.15,.05,.18],along:stance.along},
    {at:[.14,.14,.22],along:[.3,.8,-.65]}, {at:[.13,-.06,.18],along:[.3,.8,-.65]},
    {at:[.16,.04,.12],along:stance.along}, {at:[.12,.18,.23],along:[.7,.35,-.4]}]
    .some(place=>Number.isFinite(offer(b,pose,place)))
}

export function takeTool(b,pose,h) {
  const p = pose.clone()
  p.tool = h && {...h}
  for (const s of holders(pose.tool)) if (!occupied(p,s)) p.grip[s] = p.fist[s] ? p.gripPercent(s) / 260 : .1
  if (!fitHands(b,p)) { b.solve(pose); return null }
  if (h && !h.two) {
    const s = h.s, rest = b.preset('stand'), arm = ['upperArm','foreArm','hand'].map(j=>j+s)
    if (arm.every(j=>p.q[j].angleTo(rest.q[j])<.001) && !p.girdle[s].some(Boolean)) {
      // Raise only a resting forearm. Keep an edited arm as the user put it.
      const j = 'foreArm'+s
      p.q[j].setFromAxisAngle(new T.Vector3(1,0,0),-100*Math.PI/180)
      b.enforce(p,[j]); b.solve(p)
      if (skinNear(b,-.0005).some(c=>c.a.endsWith(s)) || near(b).some(c=>c.a.endsWith(s))) p.q[j].copy(pose.q[j])
    }
  }
  b.solve(p)
  return p
}

export function readout(b,h,s) {
  const plan = held(b,h,s), contact = touching(b,s,plan), rows = bends(b,plan.angles)
  const parts = contact.gaps.map((g,i) => {
    const labels = i ? ['proximal','middle','distal'] : ['metacarpal','proximal','distal']
    const touch = labels.filter((_,k)=>g[k]<GIVE)
    return !touch.length && !i && plan.onFinger ? ['finger'] : touch
  })
  return { palm:contact.palm<GIVE, rows:rows.map((angles,i)=>[i,parts[i],
    ...(i ? angles : [angles[1],null,angles[2]])]) }
}
export function notice(b,h) {
  const hits = bumps(b,h)
  return hits.length ? [...new Set(hits)] : null
}

// One index buffer per person. The rest positions, skin weights and skeleton
// are shared with the skin whose vertex IDs were used to measure contact.
function patch(skin) {
  const g = new T.BufferGeometry()
  for (const name of ['position','skinIndex','skinWeight']) g.setAttribute(name,skin.geometry.attributes[name])
  g.setIndex(new T.BufferAttribute(new Uint16Array(skin.geometry.index.count),1))
  const m = new T.SkinnedMesh(g,new T.MeshBasicMaterial({ color:0x44ffe2, transparent:true, opacity:.58,
    side:T.DoubleSide, depthTest:false, depthWrite:false }))
  m.bind(skin.skeleton,new T.Matrix4())
  m.renderOrder = 8; m.frustumCulled = false; m.userData.contact = true
  return m
}
export function handView(scene) {
  const patches = new WeakMap()
  let model, key, highlight, active, previous
  function hide() {
    if (model) model.visible = false
    if (highlight) highlight.visible = false
  }
  function update(me,h,lit) {
    hide()
    if (!h) return
    const b = me.body, next = [h.tool,h.size,h.way,h.s].join('/')
    if (next !== key) {
      if (model) {
        scene.remove(model)
        for (const m of model.children) { m.geometry.dispose(); m.material.dispose() }
      }
      key = next; model = shape(T,h); model.matrixAutoUpdate = false; scene.add(model)
    }
    model.visible = true; model.matrix.copy(toolAt(b,h)); model.matrixWorldNeedsUpdate = true
    if (!lit) return
    const skin = me.parts[0]
    if (!patches.has(skin)) {
      const m = patch(skin)
      patches.set(skin,m); scene.add(m)
    }
    highlight = patches.get(skin)
    const g = highlight.geometry, signature = next+'/'+!!h.two
    g.setAttribute('position',skin.geometry.attributes.position)
    if (active !== skin || previous !== signature) {
      const on = new Set()
      for (const s of holders(h)) for (const i of touching(b,s,held(b,h,s)).on) on.add(i)
      const f = skin.geometry.index.array
      let n = 0
      for (let k=0;k<f.length;k+=3) if (on.has(f[k]) && on.has(f[k+1]) && on.has(f[k+2])) {
        g.index.array[n++] = f[k]; g.index.array[n++] = f[k+1]; g.index.array[n++] = f[k+2]
      }
      g.index.needsUpdate = true; g.setDrawRange(0,n)
      active = skin; previous = signature
    }
    highlight.visible = true
  }
  return { update, hide, get highlight() { return highlight } }
}

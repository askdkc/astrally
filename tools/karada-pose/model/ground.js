// What touches the floor, where the weight comes down, and what each contact carries. The floor is y = 0. Everything here is statics of a figure that
// stands still: no muscles, no movement, no shoes.
import { Vector3 as V } from 'three'

const D = Math.PI / 180, SOFT = .008, NEAR = .025 // metres (drawn): flesh that gives way under weight; a knee, hand or seat this close to the floor counts as resting on it, a foot does not
// Share of the body's weight and place of its centre between two points: de Leva 1996, table 4, middle of men and women. Two arms, two legs.
const MASS = [['head', 'head', 6.8, 0], ...[...'LR'].flatMap(s => [['upperarm01.' + s, 'lowerarm01.' + s, 2.63, .576], ['lowerarm01.' + s, 'wrist.' + s, 1.5, .457], ['wrist.' + s, 'finger3-1.' + s, .59, .77],
  ['upperleg01.' + s, 'lowerleg01.' + s, 14.47, .385], ['lowerleg01.' + s, 'foot.' + s, 4.57, .437], ['foot.' + s, 'toe2-1.' + s, 1.33, .4]])]
/** Centre of the body's weight for the pose that `b` shows. */
export function centre(b) {
  const at = new V(); let all = 0; const add = (p, w) => { at.addScaledVector(p, w); all += w }
  for (const [x, y, w, t] of MASS) add(x === 'head' ? b.carry('head', b.H[b.ix.head].clone().add(new V(0, .06, .02))) : b.at(x).lerp(b.at(y), t), w)
  const hips = b.at('upperleg01.L').lerp(b.at('upperleg01.R'), .5), t1 = b.at('v.T1').add(new V(0, 0, .03).applyQuaternion(b.R[b.ix.spine01])), chest = b.at('v.T8').add(new V(0, 0, .07).applyQuaternion(b.R[b.ix.spine01])), belly = b.at('v.L2').add(new V(0, 0, .06).applyQuaternion(b.R[b.ix['v.L2']]))
  add(chest.lerp(t1, .2), 15.7); add(belly, 15.5); add(hips.lerp(belly, .15), 11.8); return at.divideScalar(all)
}

/** Share of the length of a foot that can be used for leaning forwards and back: King 1994 (.60 +- .07 below the age of 60). Sideways the same (ours). */
export const USABLE = .6
const PART = [[/^(foot|heel|nav|cub|ray|tip|toe)/, 'foot'], [/^(wrist|finger|metacarpal|handturn)/, 'hand'], [/^(lowerarm|forearm|midarm)/, 'arm'], [/^(upperarm|armbone|shoulder|clavicle|bladebone|collarbone)/, 'shoulder'], [/^lowerleg/, 'shin'], [/^(upperleg|midleg)/, 'thigh'], [/^(root|pelvis|spine05|spine04)/, 'seat'], [/^(spine|breast|v\.)/, 'back']]
/** The skin as the floor meets it: `skin` = { J, W, P } as drawn, four bones for each corner. */
export function flesh(b, { J, W, P }) {
  const n = P.length / 3, id = Array.from({ length: n }, (_, i) => {
    let c = 0; for (let k = 1; k < 4; k++) if (W[i * 4 + k] > W[i * 4 + c]) c = k
    const name = b.bones[J[i * 4 + c]].name, part = PART.find(([r]) => r.test(name))?.[1] ?? 'head', s = P[i * 3] >= 0 ? 'L' : 'R'
    if (part === 'foot') return (P[i * 3 + 2] - b.H[b.ix['foot.' + s]].z > .045 ? 'fore' : 'heel') + s
    return /seat|back|head/.test(part) ? part : part + s
  })
  return { J, W, P, id }
}

const cross = (o, a, b) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
/** Convex outline of points [x, z]. */
export function hull(pts) {
  const p = [...pts].sort((a, b) => a[0] - b[0] || a[1] - b[1]); if (p.length < 3) return p
  const half = l => { const h = []; for (const q of l) { while (h.length > 1 && cross(h.at(-2), h.at(-1), q) <= 1e-12) h.pop(); h.push(q) } h.pop(); return h }
  return [...half(p), ...half(p.reverse())]
}
/** Distance from `q` to the edge of an outline, + = inside, and the nearest point of the edge. */
export function edge(h, q) {
  let d = Infinity, at = h[0], inside = h.length > 2
  h.forEach((a, i) => {
    const b = h[(i + 1) % h.length], u = [b[0] - a[0], b[1] - a[1]], l = u[0] ** 2 + u[1] ** 2, t = l ? Math.min(1, Math.max(0, ((q[0] - a[0]) * u[0] + (q[1] - a[1]) * u[1]) / l)) : 0, p = [a[0] + t * u[0], a[1] + t * u[1]], e = Math.hypot(q[0] - p[0], q[1] - p[1])
    if (cross(a, b, q) < 0) inside = false; if (e < d) { d = e; at = p }
  })
  return { d: inside ? d : -d, at }
}
const middle = h => { // centre of the area
  let A = 0, x = 0, z = 0; h.forEach((a, i) => { const b = h[(i + 1) % h.length], c = a[0] * b[1] - b[0] * a[1]; A += c; x += (a[0] + b[0]) * c; z += (a[1] + b[1]) * c })
  return Math.abs(A) < 1e-9 ? [0, 1].map(k => h.reduce((s, p) => s + p[k], 0) / h.length) : [x / 3 / A, z / 3 / A]
}

/** The places that touch the floor: [{ id, part, s, pts, at }], none if the figure is in the air. The body must have been solved. */
export function contacts(b) {
  const { J, W, P, id } = b.flesh, n = id.length, x = new Float32Array(n * 3); let lo = Infinity
  for (let i = 0; i < n; i++) {
    let X = 0, Y = 0, Z = 0; const a = P[i * 3], c = P[i * 3 + 1], e = P[i * 3 + 2]
    for (let k = i * 4; k < i * 4 + 4; k++) if (W[k]) { const m = b.m[J[k]].elements, w = W[k] / 255; X += w * (m[0] * a + m[4] * c + m[8] * e + m[12]); Y += w * (m[1] * a + m[5] * c + m[9] * e + m[13]); Z += w * (m[2] * a + m[6] * c + m[10] * e + m[14]) }
    x[i * 3] = X; x[i * 3 + 1] = Y; x[i * 3 + 2] = Z; if (Y < lo) lo = Y
  }
  if (lo > .03) return [] // up to 3 cm: the sole of a shoe
  const low = {}; for (let i = 0; i < n; i++) if (!(x[i * 3 + 1] >= low[id[i]])) low[id[i]] = x[i * 3 + 1]
  const by = {}; for (let i = 0; i < n; i++) if (x[i * 3 + 1] < (!/^(heel|fore)/.test(id[i]) && low[id[i]] < lo + NEAR ? low[id[i]] : lo) + SOFT) (by[id[i]] ??= []).push([x[i * 3], x[i * 3 + 2]])
  return Object.entries(by).map(([k, all]) => { const one = /[LR]$/.test(k), pts = hull(all); return { id: k, part: one ? k.slice(0, -1) : k, s: one ? k.at(-1) : '', pts, at: middle(pts) } })
}

/** What each contact carries (shares, sum 1), so that force and moments balance about `q` = [x, z]. Two feet side by side: how much is on the left and on
 *  the right, in front and behind, follows from statics alone. How it is split further is not determined: the most even split is taken (estimate). */
export function loads(at, q) {
  let on = at.map((_, i) => i); const out = at.map(() => 0)
  while (on.length) {
    const A = [0, 1, 2].map(() => [0, 0, 0, 0]), row = i => [1, (at[i][0] - q[0]) * 10, (at[i][1] - q[1]) * 10]
    for (const i of on) { const r = row(i); for (let a = 0; a < 3; a++) for (let c = 0; c < 3; c++) A[a][c] += r[a] * r[c] } A[0][3] = 1; for (let a = 0; a < 3; a++) A[a][a] += 1e-7
    for (let i = 0; i < 3; i++) { let p = i; for (let j = i; j < 3; j++) if (Math.abs(A[j][i]) > Math.abs(A[p][i])) p = j; [A[i], A[p]] = [A[p], A[i]]; for (let j = 0; j < 3; j++) if (j !== i) { const f = A[j][i] / A[i][i]; for (let c = i; c < 4; c++) A[j][c] -= f * A[i][c] } }
    const l = [0, 1, 2].map(i => A[i][3] / A[i][i]), w = on.map(i => row(i).reduce((s, v, k) => s + v * l[k], 0)), low = Math.min(...w)
    if (low >= -1e-6) { const sum = w.reduce((s, v) => s + v, 0); on.forEach((i, k) => { out[i] = Math.max(0, w[k]) / sum }); return out }
    on = on.filter((_, k) => w[k] !== low)
  }
  return out
}

/** Where the outline of support ends for someone who has to hold the pose: every foot (or hand ...) only in its middle part. */
const usable = list => {
  const by = {}; for (const c of list) (by[/heel|fore/.test(c.part) ? 'foot' + c.s : c.id] ??= []).push(...c.pts)
  return hull(Object.values(by).flatMap(pts => { const h = hull(pts), m = middle(h); return h.map(p => [0, 1].map(k => m[k] + (p[k] - m[k]) * USABLE)) }))
}
/** All about the pose that `b` shows: { com, list (contacts, with `load`), base, zone, state: 'air' | 'falls' | 'edge' | 'holds', margin (m), out: [x, z] }. */
export function support(b, list = contacts(b)) {
  const com = centre(b), q = [com.x, com.z]; if (!list.length) return { com, list, base: [], zone: [], state: 'air', margin: 0 }
  const base = hull(list.flatMap(c => c.pts)), zone = usable(list), e = edge(base, q), z = edge(zone, q), state = e.d < 0 ? 'falls' : z.d < -.004 ? 'edge' : 'holds'
  const w = state === 'falls' ? list.map(() => 0) : loads(list.map(c => c.at), q); return { com, list: list.map((c, i) => ({ ...c, load: w[i] })), base, zone, state, margin: e.d, out: [q[0] - e.at[0], q[1] - e.at[1]], goal: z.d < 0 ? z.at : q }
}

/** Brings the weight back over the standing feet: first the hips move, the feet stay; what is left the trunk does by leaning. `deep` = metres to go
 *  beyond the edge of the usable part. Changes the pose. Returns what is left (m), or null if anything but the feet touches the floor. */
export function balance(b, pose, deep = .003) {
  b.solve(pose); const list = contacts(b); if (!list.length || list.some(c => !/heel|fore/.test(c.part))) return null
  const pin = { ...pose.pin }, on = { L: false, R: false }; for (const c of list) on[c.s] = true
  const zone = usable(list), mid = middle(zone); let left = 0
  const miss = () => { b.solve(pose); const c = centre(b), q = [c.x, c.z], e = edge(zone, q); if (e.d >= 0) return left = 0, null; const u = [mid[0] - e.at[0], mid[1] - e.at[1]], l = Math.hypot(...u) || 1, k = Math.min(deep, l) / l; left = -e.d; return [e.at[0] + u[0] * k - q[0], e.at[1] + u[1] * k - q[1]] }
  pose.pin = on; const had = b.anchor; b.anchor = null
  for (let n = 0, last = Infinity; n < 10; n++) { const d = miss(); if (!d || left > last - 2e-4) break; last = left; b.planted(pose, () => { pose.root.x += d[0]; pose.root.z += d[1] }) }
  for (let n = 0, last = Infinity; n < 10; n++) {
    const d = miss(); if (!d || left > last - 2e-4) break; last = left; const f = new V(d[0], 0, d[1]), axis = new V(f.z, 0, -f.x), a = Math.min(8, axis.length() / .2 / D) // the trunk with arms and head, about two thirds of the weight, a good 30 cm above the hips
    if (a < .05) break; const w = pose.world(), turn = w.pelvis.clone().invert().multiply(w.chest.clone().premultiply(b.R[0].clone().setFromAxisAngle(axis.normalize(), a * D))); pose.q.chest.copy(turn); if (b.limits) b.enforce(pose, ['chest'])
  }
  miss(); b.anchor = had; pose.pin = pin; return left
}

// The standing foot: what its bones do under the ankle, and what they pass on to the leg and the pelvis.
// The sole stays on the ground. The heel bone tilts over the place where it stands, the arch rises or sinks, and the ankle goes along by a few millimetres.
import { Quaternion as Q, Vector3 as V } from 'three'

const D = Math.PI / 180, clamp = (x, a, b) => Math.min(b, Math.max(a, x)), smooth = (x, a, b) => { x = clamp((x - a) / (b - a), 0, 1); return x * x * (3 - 2 * x) }
/** How far a heel tilts on level ground, both ways (degrees, + = sole outwards). Khamis 2015 went up to 7 outwards; the rest is drawn. */
export const ROLL = 10
/** Degrees per degree of heel tilt, standing on both feet: shank inwards against the thigh, thigh inwards against the pelvis, pelvis forwards (Khamis 2015, 35 people,
 *  wedge of 20 degrees: heel 6.5, shank 4.85, thigh 3.56, pelvis 1.11). `lean`: pelvis down on the side of one tilted foot, as large against the forward tilt as in
 *  Pinto 2008 (1.46 to 1.57). Tilted the other way everything is taken to turn round (ours). */
export const SHARE = { shin: .75, thigh: .55, tip: .17, lean: .16 }
/** [forwards, lean to the right] of the pelvis for the tilt of the left and the right heel. One foot alone tips it nine tenths as far as both do (Pinto 2008). */
export function pelvisGoal(l, r) { const both = (a, b) => .9 * Math.max(a, b) + .1 * Math.min(a, b), p = x => Math.max(0, x); return [SHARE.tip * (both(p(l), p(r)) - both(p(-l), p(-r))), SHARE.lean * (r - l)] }
/** Millimetres by which toes bent up lift the arch (at the navicular): 0.21 a degree standing, 0.19 without load, measured up to about 30 degrees (Sichting 2021).
 *  Further up half as much (drawn). */
export const windlass = (up, loaded) => { up = Math.max(0, up); return (loaded ? .21 : .19) * (Math.min(up, 30) + .5 * Math.max(0, up - 30)) }
/** Millimetres by which a tilted heel lowers the arch: the navicular lies about 2 cm to the inside of the line the heel tilts over (worked out, not measured). */
export const sunk = roll => .35 * roll

const PARTS = ['heel', 'nav', 'cub', 'ray1', 'ray2', 'ray3', 'ray4', 'ray5', 'tip1', 'tip2', 'tip3', 'tip4', 'tip5'], RISE = { nav: 1, cub: .4, ray1: .9, ray2: .8, ray3: .65, ray4: .4, ray5: .3 }
/** Bones for the parts of the foot (`tip` = bones of a toe, which turn nearer to their own joint than the skin does), as names with their turning point at rest (rig.json, build_foot.mjs; left side in metres). */
export const footBones = rig => rig?.foot ? [...'LR'].flatMap(s => PARTS.map(n => { const [x, y, z] = rig.foot[n].at; return { name: `${n}.${s}`, foot: s, head: [s === 'L' ? x : -x, y, z] } })) : []

/** Movement of every part against the ground, in the axes of the rest shape, for a heel tilted by `roll` degrees and an arch raised by `rise` metres:
 *  { part: [turn, shift] }, and `ankle` = where the ankle goes. */
export function footShape(body, s, roll, rise) {
  const k = body['side' + s], f = body.rig.foot, yaw = body.A['foot' + s], fx = new V(1, 0, 0).applyQuaternion(yaw), fz = new V(0, 0, 1).applyQuaternion(yaw), up = y => new V(0, y, 0), at = n => new V(k * f[n].at[0], f[n].at[1], f[n].at[2])
  const tilt = new Q().setFromAxisAngle(fz, k * roll * D), arm = body.H[body.ix['foot.' + s]].clone().sub(at('heel')), over = arm.clone().applyQuaternion(tilt).sub(arm), out = { ankle: over.clone().add(up(rise / 2)) }
  out.heel = [new Q().setFromAxisAngle(fx, -Math.asin(clamp(RISE.cub * rise / f.heel.long, -.5, .5))).multiply(tilt), up(0)]
  out.nav = [new Q(), up(rise).addScaledVector(fx, over.dot(fx) / 2)]; out.cub = [new Q(), up(RISE.cub * rise)]
  for (let i = 1; i < 6; i++) out['ray' + i] = [new Q().setFromAxisAngle(fx, Math.asin(clamp(RISE['ray' + i] * rise / f['ray' + i].long, -.5, .5))), up(0)]
  return out
}
/** The skin under the ankle goes with the parts below it; the skin round the ankle stays with the ankle. A shoe (`shoe`) bends in one line
 *  across the toes; the weights it comes with leave half of its tip on the ground. Changes four indices and weights (0-255) per corner. */
export function footSkin(body, J, W, P, shoe) {
  const f = body.rig?.foot; if (!f) return
  const b = body.ix, of = new Map([...'LR'].flatMap(s => [b['foot.' + s], ...(shoe ? [...PARTS.map(n => b[n + '.' + s]), ...[1, 2, 3, 4, 5].map(n => b[`toe${n}-1.${s}`])] : [])].map(i => [i, s]))), hub = Object.fromEntries([...'LR'].map(s => [s, body.H[b['foot.' + s]]])), H = hub.L.y - body.floor0
  for (let i = 0; i < W.length; i += 4) {
    let c = 0; while (c < 4 && !(W[i + c] && of.has(J[i + c]))) c++; if (c > 3) continue
    const s = of.get(J[i + c]), k = body['side' + s], w = shoe ? [0, 1, 2, 3].reduce((a, n) => a + (of.has(J[i + n]) ? W[i + n] : 0), 0) : W[i + c], p = new V(P[i / 4 * 3], P[i / 4 * 3 + 1], P[i / 4 * 3 + 2]), z = p.z - hub[s].z, stay = smooth(p.y - body.floor0, .55 * H, 1.15 * H) * (1 - smooth(z, .02, .05))
    const heel = 1 - smooth(z, -.01, .03), ray = smooth(z, .02, .05), out = clamp((k * p.x - f.ray1.at[0]) / (f.ray5.at[0] - f.ray1.at[0]), 0, 1), list = [], bend = body.H[b['toe2-1.' + s]].z - hub[s].z, tip = shoe ? smooth(z, bend - .02, bend + .015) : 0, add = (n, x) => { x *= n === 'toe2-1' ? 1 : 1 - tip; if (x > .01) list.push([b[n + '.' + s], x * w]) }
    add('toe2-1', tip)
    add('foot', stay); add('heel', (1 - stay) * heel); const mid = (1 - stay) * (1 - heel) * (1 - ray), fore = (1 - stay) * ray * (1 - heel); add('nav', mid * (1 - out)); add('cub', mid * out)
    add('ray1', fore * clamp(1 - 2 * out, 0, 1)); add('ray3', fore * (1 - Math.abs(2 * out - 1))); add('ray5', fore * clamp(2 * out - 1, 0, 1))
    for (let n = 0; n < 4; n++) if (shoe ? !of.has(J[i + n]) && W[i + n] : n !== c && W[i + n]) list.push([J[i + n], W[i + n]])
    list.sort((x, y) => y[1] - x[1]); const top = list.slice(0, 4), sum = top.reduce((a, x) => a + x[1], 0); let left = 255
    for (let n = 3; n >= 0; n--) { const x = top[n]; J[i + n] = x ? x[0] : 0; W[i + n] = n ? x ? Math.round(x[1] / sum * 255) : 0 : left; left -= W[i + n] }
  }
}

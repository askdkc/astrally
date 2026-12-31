// How a hand closes round a thing. Knows no body, no page and no 3D library: joints, axes, ends and skin of a hand go in, joint angles and depths come out, so any
// hand can use it. Lengths in metres, angles in degrees. A hand lives in its own numbers: x along the middle finger, y to the side of the thumb, z out of the palm.
// (Left and right hand have the same numbers; what is mirrored is the way from them into the world.)
//
//   hand  = { digits: [thumb, index, middle, ring, little], palm: [x, y, z, ...] }
//   digit = { joints: [p1, p2, p3], axes: [a, b, c, c], low: [4], high: [4], skin: [x, y, z, ...], weights: [palm, 1, 2, 3, ...], part: [0..2, ...] }
//           The first bone turns about a and then b, the second about c on top of that, the third about c again.
//   thing = { depth(p): how far the point p lies above its surface (negative = inside) }
// The hand stands still and presses with no force: skin gives way by GIVE at most and nothing goes deeper. No friction, no weight, no strength.

const D = Math.PI / 180
export const GIVE = .0015 // metres of flesh that give way at a finger pad or in the palm (ours)
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]], dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2], unit = a => { const l = Math.hypot(...a) || 1; return a.map(x => x / l) }
/** Turn about the unit axis a, as nine numbers row by row. */
export function turn(a, deg) {
  const c = Math.cos(deg * D), s = Math.sin(deg * D), t = 1 - c, [x, y, z] = a
  return [t * x * x + c, t * x * y - s * z, t * x * z + s * y, t * x * y + s * z, t * y * y + c, t * y * z - s * x, t * x * z - s * y, t * y * z + s * x, t * z * z + c]
}
const mul = (A, B) => { const o = Array(9); for (let r = 0; r < 3; r++) for (let c = 0; c < 3; c++) o[r * 3 + c] = A[r * 3] * B[c] + A[r * 3 + 1] * B[c + 3] + A[r * 3 + 2] * B[c + 6]; return o }
const put = (R, p, o) => [R[0] * p[0] + R[1] * p[1] + R[2] * p[2] + o[0], R[3] * p[0] + R[4] * p[1] + R[5] * p[2] + o[1], R[6] * p[0] + R[7] * p[1] + R[8] * p[2] + o[2]]
const less = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]]
/** The three turns of a digit for four angles, and where its joints go. */
export function bones(d, x) {
  const [a, b, c] = d.axes, [p, q, r] = d.joints, R1 = mul(turn(a, x[0]), turn(b, x[1])), R2 = mul(R1, turn(c, x[2])), R3 = mul(R2, turn(c, x[3])), o2 = put(R1, less(q, p), p), o3 = put(R2, less(r, q), o2)
  return { turns: [R1, R2, R3], at: [p, o2, o3], tip: d.tip && put(R3, less(d.tip, r), o3) }
}
/** The skin of a digit for four angles. */
export function skin(d, x, out = new Float64Array(d.skin.length)) {
  const { turns: [A, B, C], at: [p, q, r] } = bones(d, x), [jp, jq, jr] = d.joints, S = d.skin, W = d.weights
  // rest place of the joint taken out once: matrix times point plus a shift
  const sa = put(A, jp.map(v => -v), p), sb = put(B, jq.map(v => -v), q), sc = put(C, jr.map(v => -v), r)
  for (let i = 0, k = 0; i < S.length; i += 3, k += 4) {
    const x = S[i], y = S[i + 1], z = S[i + 2], w = W[k], a = W[k + 1], b = W[k + 2], c = W[k + 3]
    for (let n = 0, m = 0; n < 3; n++, m += 3) out[i + n] = w * S[i + n] + a * (A[m] * x + A[m + 1] * y + A[m + 2] * z + sa[n]) + b * (B[m] * x + B[m + 1] * y + B[m + 2] * z + sb[n]) + c * (C[m] * x + C[m + 1] * y + C[m + 2] * z + sc[n])
  }
  return out
}
/** Distance of the nearest skin of each of the three bones from the thing. */
export function gaps(d, x, thing, buf) { const P = skin(d, x, buf), g = [1, 1, 1]; for (let i = 0, k = 0; k < d.part.length; i += 3, k++) { const h = thing.depth(P[i], P[i + 1], P[i + 2]); if (h < g[d.part[k]]) g[d.part[k]] = h } return g }

/** A ball. */
export const ball = (c, r) => ({ c, r, depth: (x, y, z) => Math.hypot(x - c[0], y - c[1], z - c[2]) - r })
/** Something round and long: `r(u)` = its radius at u metres along the axis `a` from the point `c`. */
export const rod = (c, a, r) => ({ c, a, r, depth: (x, y, z) => { x -= c[0]; y -= c[1]; z -= c[2]; const u = x * a[0] + y * a[1] + z * a[2]; return Math.sqrt(Math.max(0, x * x + y * y + z * z - u * u)) - r(u) } })
/** Two things at once. */
export const both = (...t) => ({ depth: (x, y, z) => { let m = 1; for (const s of t) { const h = s.depth(x, y, z); if (h < m) m = h } return m } })
/** A closed finger as the thumb feels it: three tapering bones with flesh round them. */
export function finger(d, x) {
  const { at, tip } = bones(d, x), P = [...at, tip ?? at[2]], R = d.thick
  return { depth: (x, y, z) => { let m = 1; for (let i = 0; i < 3; i++) { const a = P[i], b = P[i + 1], u = less(b, a), v = [x - a[0], y - a[1], z - a[2]], t = Math.max(0, Math.min(1, dot(u, v) / (dot(u, u) || 1))), h = Math.hypot(v[0] - t * u[0], v[1] - t * u[1], v[2] - t * u[2]) - R[i]; if (h < m) m = h } return m } }
}

/** Looks for the lowest cost by going along one angle after the other, with smaller and smaller steps. */
function search(cost, x, low, high, first = 16) {
  x = x.map((v, i) => Math.min(high[i], Math.max(low[i], v))); let best = cost(x)
  for (let step = first; step > .2; step /= 2) for (let n = 0; n < 12; n++) {
    let moved = false
    for (let i = 0; i < x.length; i++) for (const s of [step, -step]) { const v = Math.min(high[i], Math.max(low[i], x[i] + s)); if (v === x[i]) continue; const y = x.slice(); y[i] = v; const c = cost(y); if (c < best - 1e-9) { best = c; x = y; moved = true; break } }
    if (!moved) break
  }
  return { x, cost: best }
}
/** Closes one digit on the thing: each bone comes as near as it can, none goes deeper than GIVE. `want` = how much each of the three bones matters, `ease` =
 *  the angles it would rather have, `free` = how willingly each angle leaves them. */
export function close(d, thing, { want = [1, 1, 1], from = [[0, 20, 40, 25]], ease = null, free = [.02, 0, 0, 0], low = d.low, high = d.high, over = null } = {}) {
  const buf = new Float64Array(d.skin.length), rest = ease ?? [0, 0, 0, 0]
  const cost = x => {
    const g = gaps(d, x, thing, buf); let c = 0
    for (let i = 0; i < 3; i++) { const mm = g[i] * 1000; c += mm > 0 ? want[i] * Math.min(mm, 12 + mm * .2) ** 2 : 0; const deep = -mm - GIVE * 700; if (deep > 0) c += 60 * deep * deep + 20 * deep }
    for (let i = 0; i < 4; i++) c += free[i] * (x[i] - rest[i]) ** 2
    if (over) { const e = over(bones(d, x).tip) * 1000; if (e < 0) c += 4 * e * e } // the thumb belongs on the far side of the thing
    // the last two joints share the same tendon: they bend together
    const odd = x[3] - .6 * x[2]; return c + .004 * odd * odd
  }
  let best = null; for (const f of from) { const r = search(cost, f, low, high); if (!best || r.cost < best.cost) best = r }
  // whatever is still deeper than allowed is opened again, the last joint first
  const x = best.x; for (let n = 0; n < 60; n++) { const g = gaps(d, x, thing, buf), k = g.findIndex(v => v < -GIVE); if (k < 0) break; const i = [1, 2, 3][k]; x[i] = Math.max(low[i], x[i] - .5) ; if (x[i] === low[i]) { if (k && x[1] > low[1]) x[1] -= .5; else break } }
  return { x, gaps: gaps(d, x, thing, buf) }
}
/** Lays a long thing in the palm: through the place `at` = [x, y], turned by `slant` degrees out of the line across the hand (its thumb side towards the finger
 *  tips), tilted so that it lies as deep as the palm lets it. */
export function lay(palm, r, { at: [x, y], slant = 0, along = 0 }) {
  const flat = [Math.sin(slant * D), Math.cos(slant * D), 0]; let best = null
  for (let tilt = -30; tilt <= 30; tilt++) {
    const a = [flat[0] * Math.cos(tilt * D), flat[1] * Math.cos(tilt * D), Math.sin(tilt * D)], side = unit(cross(a, [0, 0, 1])), up = cross(side, a); let z = -1
    for (let i = 0; i < palm.length; i += 3) { // height of the axis over (x, y) at which this point of the palm is GIVE deep
      const p = [palm[i] - x, palm[i + 1] - y, palm[i + 2]], v = dot(p, side), u = dot(p, a), R = r(u + along) - GIVE; if (Math.abs(v) >= R || Math.abs(u) > .06) continue
      z = Math.max(z, (dot(p, up) + Math.sqrt(R * R - v * v)) / up[2])
    }
    if (z > -1 && (!best || z < best.z)) best = { z, a, tilt }
  }
  return { c: [x, y, best.z], a: best.a, tilt: best.tilt }
}
/** Lays a ball in the palm over [x, y]; `off` = metres of air between ball and palm. */
export function rest(palm, r, { at: [x, y], off = 0 }) { let z = -1; const R = r - GIVE; for (let i = 0; i < palm.length; i += 3) { const d2 = (palm[i] - x) ** 2 + (palm[i + 1] - y) ** 2; if (d2 < R * R) z = Math.max(z, palm[i + 2] + Math.sqrt(R * R - d2)) } return [x, y, z + off] }

/** Closes the four fingers and then the thumb. `spread` = turn of each finger sideways, `wants`, `thumb` = what matters for each. */
export function grasp(hand, thing, { spread = [0, 0, 0, 0], wants = [], thumb = {}, firm = .05, starts } = {}) {
  let last = null // a finger would rather bend like its neighbour
  const four = hand.digits.slice(1).map((d, i) => { const s = spread[i]; return last = close(d, thing, { from: [...(starts ?? [[30, 40, 25], [60, 70, 40], [5, 20, 10]]).map(x => [s, ...x]), ...(last ? [[s, ...last.x.slice(1)]] : [])], ease: [s, ...(last ? last.x.slice(1) : [0, 0, 0])], free: last ? [firm, .01, .006, .006] : [firm, 0, 0, 0], ...wants[i] }) })
  const wall = both(thing, ...hand.digits.slice(1).map((d, i) => finger(d, four[i].x))), t = hand.digits[0]
  const first = close(t, wall, { want: [0, .3, 1], from: [[20, 0, 10, 10], [50, 0, 20, 30], [80, -10, 20, 30], [50, 20, 0, 0], [70, -20, 40, 50]], ease: [45, 0, 15, 20], free: [.01, .01, .004, .004], over: thing.over, ...thumb })
  const own = gaps(t, first.x, thing)
  return { angles: [first.x, ...four.map(f => f.x)], gaps: [own, ...four.map(f => f.gaps)], onFinger: Math.max(...own.map((g, i) => Math.min(1, g) - first.gaps[i])) > .002 }
}

// Closest distance between finite bone segments. After projecting on both
// lines, clamp to the rectangle of allowed parameters, including parallel axes.
function boneGap(p, q, a, b) {
  const u = less(q,p), v = less(b,a), w = less(p,a)
  const A = dot(u,u), B = dot(u,v), C = dot(v,v), D = dot(u,w), E = dot(v,w)
  const clamp = t => Math.max(0,Math.min(1,t)), det = A*C-B*B
  let s = det > 1e-18 ? clamp((B*E-C*D)/det) : 0
  const t = clamp((B*s+E)/(C||1))
  s = clamp((B*t-D)/(A||1))
  const x = w[0]+s*u[0]-t*v[0], y = w[1]+s*u[1]-t*v[1], z = w[2]+s*u[2]-t*v[2]
  return Math.sqrt(x*x+y*y+z*z)
}
export function segments(d, x) {
  const {at,tip} = bones(d,x)
  return {p:[...at,tip], r:d.thick}
}
export function betweenDigits(a, b, first = 0) {
  let gap = Infinity
  for (let i = first; i < 3; i++) for (let j = 0; j < 3; j++)
    gap = Math.min(gap, boneGap(a.p[i],a.p[i+1],b.p[j],b.p[j+1])-a.r[i]-b.r[j])
  return gap
}

/** The last thumb pad may rest on the handle or across the two leading
 *  fingers. Keep the contact target separate from the other obstacles. */
export function oppose(hand, thing, four, starts, ease) {
  const d = hand.digits[0], buf = new Float64Array(d.skin.length)
  const fingers = four.map((x,i) => segments(hand.digits[i+1],x))
  const cost = x => {
    const thumb = segments(d,x), g = gaps(d,x,thing,buf)
    const outside = thing.over(thumb.p[3])*1000
    const across = Math.min(betweenDigits(thumb,fingers[0],2),betweenDigits(thumb,fingers[1],2))*1000
    const touch = Math.min(across,g[2]*1000)
    const clash = Math.min(...fingers.map(f => betweenDigits(thumb,f)))*1000
    const deep = Math.min(...g)*1000
    return 100*Math.min(0,deep+1)**2 + 100*Math.min(0,clash+1)**2 +
      8*Math.min(0,outside-3)**2 + 4*(touch+.45)**2 +
      .012*(x[0]-ease[0])**2 + .01*(x[1]-ease[1])**2 +
      .004*((x[2]-ease[2])**2+(x[3]-ease[3])**2) + .06*Math.max(0,g[1]*1000)**2
  }
  let best
  for (const x of starts) {
    const result = search(cost,x,d.low,d.high,8)
    if (!best || result.cost < best.cost) best = result
  }
  return best.x
}

// Capsules bridge sparse vertices. Where the thumb is supported by a finger,
// bring the nearest pair of actual skin points together as well.
export function padContact(hand, thing, four, thumb) {
  const d = hand.digits[0], buf = skin(d,thumb)
  if (gaps(d,thumb,thing,buf)[2] <= GIVE) return thumb
  const fingers = four.map((x,i) => segments(hand.digits[i+1],x))
  let nearest = Infinity, k, target
  for (let n = 1; n <= 2; n++) {
    const p = skin(hand.digits[n],four[n-1])
    for (let i = 0; i < buf.length; i += 3) if (d.part[i/3] === 2)
      for (let j = 0; j < p.length; j += 3) {
        const r = (buf[i]-p[j])**2+(buf[i+1]-p[j+1])**2+(buf[i+2]-p[j+2])**2
        if (r < nearest) { nearest = r; k = i; target = p.slice(j,j+3) }
      }
  }
  if (nearest < .001**2) return thumb
  return search(x => {
    const a = segments(d,x), g = gaps(d,x,thing,buf)
    const clash = Math.min(...fingers.map(f => betweenDigits(a,f)))
    const gap = (buf[k]-target[0])**2+(buf[k+1]-target[1])**2+(buf[k+2]-target[2])**2
    return 1e6*(gap+100*Math.min(0,clash+.00185,...g.map(v => v+.001),thing.over(a.p[3])-.003)**2)
      + .001*x.reduce((s,v,i) => s+(v-thumb[i])**2,0)
  },thumb,d.low,d.high,2).x
}

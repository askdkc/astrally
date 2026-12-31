// How far each joint goes, in degrees, and where the number comes from. Used only while the switch for joint limits is on.
// sure: 'ref' = published reference value · 'measured' = mean of a study · 'guess' = estimated for the model
import { Quaternion as Q, Vector3 as V, Euler } from 'three'

const D = Math.PI / 180, DOWN = new V(0, -1, 0), clamp = (x, a, b) => Math.min(b, Math.max(a, x))
export const SOURCES = {
  nasa: { url: 'https://standards.nasa.gov/system/files/tmp/MSIS%20NASA-STD-3000-V1_0.pdf' },
  cdc: { url: 'https://archive.cdc.gov/www_cdc_gov/ncbddd/jointrom/index.html' },
  cdcStudy: { url: 'https://pubmed.ncbi.nlm.nih.gov/21070485/' },
  cfr: { url: 'https://www.ecfr.gov/current/title-38/chapter-I/part-4/subpart-B/subject-group-ECFRd3005f7d828ea7b/section-4.71a' },
  youdas: { url: 'https://doi.org/10.1519/JSC.0b013e31815f5b7d' },
  hall: { url: 'https://doi.org/10.1016/j.jsams.2016.11.001' },
  cervUp: { url: 'https://doi.org/10.1097/01.brs.0000116998.55056.3c' },
  cervLow: { url: 'https://doi.org/10.1097/01.brs.0000147806.31675.6b' },
  thorTurn: { url: 'https://doi.org/10.1097/BRS.0b013e318267254b' },
  thorSide: { url: 'https://doi.org/10.1016/j.spinee.2013.11.054' },
  lumTurn: { url: 'https://doi.org/10.1007/s00586-007-0373-3' },
  bend: { url: 'https://doi.org/10.1016/j.clinbiomech.2013.10.021' },
  esola: { url: 'https://doi.org/10.1097/00007632-199601010-00017' },
  burnett: { url: 'https://doi.org/10.1016/j.math.2007.01.016' },
  murray: { url: 'https://doi.org/10.1016/s0268-0033(01)00115-2' },
  ludewig: { url: 'https://doi.org/10.2106/JBJS.G.01483' },
  ludewig04: { url: 'https://doi.org/10.2519/jospt.2004.34.3.140' },
  shirai: { url: 'https://doi.org/10.1016/j.jbiomech.2024.112019' },
  roren: { url: 'https://doi.org/10.1186/s12891-024-08093-7' },
  kebaetse: { url: 'https://doi.org/10.1016/s0003-9993(99)90088-6' },
  narimani: { url: 'https://doi.org/10.1016/j.jbiomech.2018.01.017' },
  yildirim: { url: 'https://doi.org/10.4274/balkanmedj.2017.1517' },
  dillen: { url: 'https://pubmed.ncbi.nlm.nih.gov/10871142/' },
  digiovanni: { url: 'https://doi.org/10.2106/00004623-200206000-00010' },
  chan: { url: 'https://doi.org/10.1016/j.fas.2018.04.002' },
  michelson: { url: 'https://doi.org/10.1016/j.fas.2020.07.007' },
  goldmann: { url: 'https://doi.org/10.1111/j.1469-7580.2012.01524.x' },
  franko: { url: 'https://doi.org/10.1016/j.jbiomech.2011.04.025' },
  knutson: { url: 'https://doi.org/10.1016/s0021-9290(00)00159-7' },
  han: { url: 'https://doi.org/10.1589/jpts.27.441' },
  arkel: { url: 'https://doi.org/10.1016/j.jbiomech.2015.09.002' },
  khamis: { url: 'https://doi.org/10.1515/hukin-2015-0037' },
  pinto: { url: 'https://doi.org/10.1016/j.math.2007.06.004' },
  sichting: { url: 'https://doi.org/10.1371/journal.pone.0249965' },
  wang: { url: 'https://doi.org/10.1016/s0021-9290(98)00098-0' },
  browne: { url: 'https://doi.org/10.1302/0301-620X.72B5.2211768' },
  mccully: { url: 'https://doi.org/10.1016/j.jse.2005.05.003' },
  edmondston: { url: 'https://doi.org/10.1016/j.jmpt.2007.01.010' },
  neckTurn: { url: 'https://doi.org/10.1080/10669817.2018.1527565' },
  nawoczenski: { url: 'https://doi.org/10.2106/00004623-199903000-00009' },
  hemmerich: { url: 'https://doi.org/10.1002/jor.20114' }
}
// Shared ends in degrees. The third field of a row overrides its group's evidence.
export const ROM = { neckBack: 65, neckTurn: 80, shoulderBack: 60, ulna: 43, hipBack: 17, knee: 135, kneeExtension: 1, plantar: 55 }
export const FINGER_ENDS = { mp: [0, 90], pip: [0, 100], dip: [0, 80], thumb: { mp: [-20, 40], ip: [-10, 50] } }
const guess = { sure: 'guess', from: [] }
const reference = (...from) => ({ sure: 'ref', from })
const nasa = reference('nasa'), cdc = reference('cdc')
const fingerRows = Object.entries({
  mp: FINGER_ENDS.mp, pip: FINGER_ENDS.pip, dip: FINGER_ENDS.dip,
  thumbMp: FINGER_ENDS.thumb.mp, thumbIp: FINGER_ENDS.thumb.ip
}).flatMap(([joint, [lo, hi]]) => [['finger.' + joint + '.extension', Math.abs(lo)], ['finger.' + joint + '.flexion', hi]])
export const LIMITS = {
  neck: { name: 'neck', rows: [['bend', 60], ['extend', ROM.neckBack], ['lateral', 50], ['rotate', ROM.neckTurn, reference('nasa', 'cfr')]], sure: 'ref', from: ['nasa', 'cfr', 'cervUp', 'cervLow', 'neckTurn'] },
  trunk: { name: 'trunk', rows: [['bend', 45], ['extend', 30, reference('cfr')], ['lateral', 50], ['rotate', 40]], sure: 'guess', from: ['cfr', 'narimani', 'thorTurn', 'thorSide', 'lumTurn', 'bend', 'esola', 'burnett', 'edmondston'] },
  shoulder: { name: 'shoulder', rows: [['forwardRaise', 180], ['sideRaise', 180], ['back', ROM.shoulderBack], ['horizontalIn', 135, guess], ['horizontalBack', 30, guess], ['external', 60, guess], ['internal', 80, guess]], sure: 'ref', from: ['nasa', 'shirai', 'roren', 'kebaetse', 'mccully', 'wang', 'browne'] },
  girdle: { name: 'girdle', rows: [['shrug', 20], ['lower', 10], ['protract', 20], ['girdleBack', 20]], sure: 'guess', from: ['ludewig04', 'ludewig'] },
  elbow: { name: 'elbow', rows: [['flexion', 145], ['extension', 5, cdc]], sure: 'ref', from: ['nasa', 'cdc'] },
  wrist: { name: 'forearmWrist', rows: [['pronation', 90], ['supination', 90], ['wristFlex', 90], ['wristExt', 70], ['ulnar', ROM.ulna], ['radial', 25]], sure: 'ref', from: ['nasa'] },
  hip: { name: 'hip', rows: [['bentKnee', 125], ['straightKnee', 90, guess], ['back', ROM.hipBack, cdc], ['abduct', 45], ['adduct', 20, guess], ['externalStraight', 51, reference('han')], ['internalStraight', 47, reference('han')], ['hipRotation', 43, reference('han')]], sure: 'ref', from: ['nasa', 'cdc', 'youdas', 'murray', 'han', 'arkel'] },
  knee: { name: 'knee', rows: [['flexion', ROM.knee], ['deepKnee', 150, guess], ['extension', ROM.kneeExtension, cdc]], sure: 'ref', from: ['nasa', 'hemmerich', 'cdc'] },
  ankle: { name: 'ankle', rows: [['dorsiStraight', 13, reference('digiovanni')], ['dorsiBent', 20, reference('digiovanni')], ['loadedStraight', 34], ['loadedBent', 40, reference('hall')], ['plantar', ROM.plantar, nasa], ['inversion', 30], ['eversion', 20], ['inward', 20], ['outward', 10]], sure: 'guess', from: ['nasa', 'hall', 'digiovanni', 'chan'] },
  fingers: { name: 'fingers', rows: fingerRows, sure: 'guess', from: ['franko', 'knutson'] },
  tread: { name: 'tread', rows: [['eversionHeel', 10], ['inversionHeel', 10]], sure: 'guess', from: ['khamis', 'pinto'] },
  toes: { name: 'toes', rows: [['toeUp', 60], ['flexion', 35]], sure: 'guess', from: ['nawoczenski', 'michelson', 'sichting'] }
}

const along = (t, x) => { let i = 1; while (i < t.length - 1 && x > t[i][0]) i++; const [a, b] = [t[i - 1], t[i]]; return a[1] + (b[1] - a[1]) * clamp((x - a[0]) / (b[0] - a[0]), 0, 1) }
// Shoulder. The arm's height is measured from hanging (0) to overhead (180); its heading from sideways (0) to forwards (90), further = across the
// body, negative = behind. For each height: how far back and how far across it goes.
const BACK = [[0, -180], [12, -180], [20, -100], [ROM.shoulderBack, -90], [90, -30], [164, -30], [168, -42], [170, -53], [172, -88], [173, -180]], ACROSS = [[0, 180], [12, 180], [20, 135], [150, 135], [172, 180]]
// Below level keep the original zero and ends. Above it blend to a frame based at the TOP, where heading is undefined.
// With the elbow bent, zero there points inwards and 10 degrees back. Centre the last 100 degrees at +35 (estimated).
export const OVERHEAD_TURN = 35
const OVERHEAD_ZERO = 100, outer = OVERHEAD_TURN + 50, inner = 50 - OVERHEAD_TURN
const OUT_FRONT = [[0, 60], [90, 0], [150, outer]], IN_FRONT = [[0, 80], [90, 140], [150, 25], [180, inner]]
const OUT = [[0, 60], [90, 90], [150, outer]], IN = [[0, 80], [90, 70], [150, 25], [180, inner]]
const UP = new V(0, 1, 0), OVER = new Q(0, 0, 1, 0) // sideways raise through 180

// Hip by its bend (counted from the trunk): how far it opens and closes, how far it turns out and in. Turning at 0 and 90: Han 2015; opening at 0: NASA range.
// The rest is drawn after van Arkel 2015: widest at 60 to 90, narrow at both ends, towards inwards when stretched and towards outwards when bent.
const HIP_OPEN = [[-ROM.hipBack, 35], [0, 45], [60, 60], [90, 60], [125, 45]], HIP_CLOSE = [[-ROM.hipBack, 12], [0, 20], [60, 25], [90, 25], [125, 15]]
const HIP_OUT = [[-ROM.hipBack, 30], [0, 51], [90, 43], [125, 40]], HIP_IN = [[-ROM.hipBack, 38], [0, 47], [90, 43], [125, 20]]
/** [closing, opening] of a hip bent by `bend`. */
export const hipSide = bend => [along(HIP_CLOSE, bend), along(HIP_OPEN, bend)]
/** [inwards, outwards]: how far it turns, bent by `bend` and opened by `side`. Wide open or crossed over, less is left (amount drawn). */
export const hipTurn = (bend, side) => {
  const [close, open] = hipSide(bend), x = Math.min(1, side > 0 ? side / open : -side / close) ** 2, [a, b] = side > 0 ? [.5, .25] : [.45, .45]
  return [along(HIP_IN, bend) * (1 - a * x), along(HIP_OUT, bend) * (1 - b * x)]
}
/** Order of the neck's angles: bent, leaned, then turned about the neck itself, as the flexion-rotation test does it. The trunk turns about the upright (YXZ). */
export const NOD = 'XZY'
/** The hip as it is measured: bent, then opened, then turned about the thigh itself (degrees). Turned = 0 with the thigh forwards and wide open: the shin still
 *  hangs straight down. `split` would call that same position turned by as much as the leg is opened. */
export const hipOf = (q, k) => { const e = new Euler().setFromQuaternion(q, 'XZY'); return [-e.x / D, k * e.z / D, k * e.y / D] }
export const hipAt = (bend, side, turned, k) => new Q().setFromEuler(new Euler(-bend * D, k * turned * D, k * side * D, 'XZY'))
/** [inwards, outwards]: how far the arm turns at this height and heading. */
export const armTurn = (up, head) => { const w = clamp(head / 90, 0, 1), mix = (a, b) => along(a, up) * (1 - w) + along(b, up) * w; return [mix(IN, IN_FRONT), mix(OUT, OUT_FRONT)] }

/** Bend of a hinge (elbow, knee) in degrees, also beyond 90. */
export const bendOf = q => { const a = 2 * Math.atan2(q.x, q.w) / D; return a > 180 ? a - 360 : a < -180 ? a + 360 : a }
const turn = (x, y, z, order = 'YXZ') => new Q().setFromEuler(new Euler(x * D, y * D, z * D, order))
/** Splits a limb's rotation into where it points and how far it is turned about itself (degrees, about +Y). */
export function split(q) {
  const dir = DOWN.clone().applyQuaternion(q), swing = new Q().setFromUnitVectors(DOWN, dir), t = swing.invert().multiply(q)
  let a = 2 * Math.atan2(t.y, t.w) / D; if (a > 180) a -= 360; if (a < -180) a += 360
  return { dir, turned: a }
}
export const join = (dir, turned) => new Q().setFromUnitVectors(DOWN, dir).multiply(new Q().setFromAxisAngle(new V(0, 1, 0), turned * D))

// At the top, raising along heading h has already turned the forearm by 2h. Unwind that while heading is still defined.
// Transport the same overhead frame down to every direction in the upper cap, including across the pole.
function armZero(dir, up, head, k) {
  if (up >= 150) return new Q().setFromUnitVectors(UP, dir).multiply(OVER).multiply(turn(0, k * OVERHEAD_ZERO, 0))
  return join(dir, k * (OVERHEAD_ZERO - 2 * head) * Math.max(0, (up - 90) / 60))
}
const height = dir => Math.atan2(Math.hypot(dir.x, dir.z), -dir.y) / D
const heading = (dir, k) => Math.atan2(dir.z, k * dir.x) / D
/** Shoulder rotation relative to the chest, positive outwards on either side. No change to PoseFrame or split/join. */
export function armOf(q, k) {
  const dir = DOWN.clone().applyQuaternion(q), up = height(dir), head = heading(dir, k)
  const t = armZero(dir, up, head, k).invert().multiply(q)
  // q and -q denote the same arm. Avoid a spurious negative zero at the front, where the outer end is zero.
  const sign = t.w < 0 ? -1 : 1
  const turned = 2 * Math.atan2(k * sign * t.y, sign * t.w) / D
  return { dir, up, head, turned: Math.abs(turned) < 1e-10 ? 0 : turned }
}
export const armAt = (dir, turned, k) => armZero(dir, height(dir), heading(dir, k), k).multiply(turn(0, k * turned, 0))

export const armHeading = (up, plane) => along(plane === 'back' ? BACK : ACROSS, up)

/** How high the arm goes at this heading (degrees, 0 sideways, 90 forwards), starting from the height it has now. */
export function armTop(head, up, high) {
  // going up, the arm may drift a little to the side
  const ease = head > -45 && head < 135 ? 25 : 0, fits = e => head + ease >= along(BACK, e) && head - ease <= along(ACROSS, e); let e = Math.min(up, high)
  while (e < high && fits(e + 1)) e++
  return Math.min(e, high)
}
const NAMES = { head: 'neck', chest: 'trunk', upperArm: 'shoulder', foreArm: 'elbow', hand: 'wrist', thigh: 'hip', shin: 'knee', foot: 'ankle', toes: 'toes' }
/** How far a thigh bends against the pelvis; `cap` counts from the trunk, with the pelvis' share, as 125 does. `by` = the muscles (muscle.js): the hamstrings stop it
 *  before the joint does if the knee is straight. */
export const hipTop = (by, knee, tilt, cap = Infinity) => Math.max(0, Math.min(125 - tilt, by.hipTop(knee), cap - tilt))
/** How far it goes back: the rectus femoris stops it if the knee is bent far. */
export const hipBack = (by, knee) => Math.min(ROM.hipBack, by.hipBack(knee))
/** Both ends of the knee. The end of the joint itself, or before it the muscles that cross the hip as well; `hip` is left out if the hip moves too. */
export const kneeEnds = (by, { hip, loaded, cap = Infinity }) => { const most = Math.min(loaded ? 150 : ROM.knee, cap, hip === undefined ? 150 : by.kneeMost(hip)); return [Math.min(most, hip === undefined ? -ROM.kneeExtension : by.kneeLeast(hip)), most] }
/** Brings one joint inside its limits. `knee` = bend of the knee on that side, `loaded` = the foot stands on the floor.
 *  `tilt` = what the pelvis already adds to a raised leg, `high` = how far the arm goes up with the back as it is.
 *  `give` = how far a tilted heel has turned the leg inwards over the foot: the foot may point outwards by as much more.
 *  Set by the user: `lock` = the joint stays at this rotation, `cap` = its main movement ends here (degrees), `part` = only this part of the trunk moves,
 *  as { share: [bending forwards, back, turning, leaning], held: what the other part keeps }.
 *  `by` = the muscles that cross two joints, `hip` = bend of the hip for the knee, `most` = asks how far the triceps lets the elbow bend.
 *  Returns the rotation and what was in the way, as [joint, movement, degrees]. */
export function within(joint, q, { knee = 0, loaded = false, tilt = 0, high = 180, by, hip, ankle = 0, give = 0, most, lock, cap = Infinity, part } = {}) {
  const k = /R$/.test(joint) ? -1 : 1, j = joint.replace(/[LR]$/, ''), hits = []
  if (lock) return { q: lock.clone(), hits: q.angleTo(lock) > .3 * D ? [[NAMES[j] ?? '', 'locked', null]] : [] }
  const cut = (v, lo, hi, name, less, more) => { const c = clamp(v, lo, hi); if (Math.abs(c - v) > .3) hits.push([name, v > hi ? more : less, Math.round(Math.abs(v > hi ? hi : lo))]); return c }
  const box = (name, x, y, z) => { const e = new Euler().setFromQuaternion(q, 'YXZ'); return turn(cut(e.x / D, ...x.slice(0, 2), name, ...x.slice(2)), k * cut(k * e.y / D, ...y.slice(0, 2), name, ...y.slice(2)), k * cut(k * e.z / D, ...z.slice(0, 2), name, ...z.slice(2))) }
  // the spine has less left for turning when it is bent to its end, and less for side bending when it is turned
  const spine = (name, fore, back, twist, side, loss, lossBack, leans) => {
    const order = j === 'head' ? NOD : 'YXZ', e = new Euler().setFromQuaternion(q, order), [hx, hy, hz] = part?.held ?? [0, 0, 0], g = part?.share ?? [1, 1, 1, 1]; fore *= g[0]; back *= g[1]; twist *= g[2]; side *= g[3]
    const x = cut(e.x / D - hx, -back, fore, name, 'extend', 'bend'), f = (x / (x > 0 ? fore : back)) ** 2
    const most = twist * (1 - (x > 0 ? loss : lossBack) * f), y = cut(e.y / D - hy, -most, most, f > .1 ? name + 'Bent' : name, 'rotate', 'rotate'), t = (y / most) ** 2, lean = side * (1 - .3 * f) * leans(Math.sqrt(t))
    return turn(x + hx, y + hy, cut(e.z / D - hz, -lean, lean, f + t > .1 ? name + 'Combined' : name, 'lateral', 'lateral') + hz, order)
  }
  let out
  if (j === 'pelvis') return { q, hits }
  if (j === 'head') out = spine('neck', 60, ROM.neckBack, ROM.neckTurn, 50, 1 - 45 / ROM.neckTurn, .25, t => 1 - .45 * clamp((t * ROM.neckTurn - 38) / (ROM.neckTurn - 38), 0, 1))
  else if (j === 'chest') out = spine('trunk', 45, 30, 40, 50, .35, .1, t => Math.sqrt(1 - .5 * t * t))
  else if (j === 'foreArm') out = turn(cut(bendOf(q), -Math.min(145, cap, bendOf(q) < -100 && most ? most() : 145), 5, 'elbow', 'flexion', 'extension'), 0, 0)
  else if (j === 'shin') out = turn(cut(bendOf(q), ...kneeEnds(by, { hip, loaded, cap }), 'knee', 'extension', 'flexion'), 0, 0)
  else if (j === 'hand') out = box('wrist', [-25, ROM.ulna, 'radial', 'ulnar'], [-90, 90, 'palm', 'palm'], [-90, 70, 'wristFlex', 'wristExt'])
  else if (j === 'toes') out = box('toes', [-Math.max(-35, Math.min(60, by.toeUp(ankle, loaded))), 35, 'toeUp', 'flexion'], [0, 0, 'twist', 'twist'], [0, 0, 'lateral', 'lateral'])
  else if (j === 'foot') {
    const bent = clamp(knee / 30, 0, 1)
    out = box('ankle', [-Math.min(loaded ? 40 : 20, by.ankleUp(knee, loaded), cap), ROM.plantar, 'dorsi', 'plantar'], [-20 - 20 * bent + Math.min(0, give), 10 + 20 * bent + Math.max(0, give), 'inward', 'outward'], [-30, 20, 'inversion', 'eversion'])
  } else if (j === 'thigh') {
    const [flex, side, turned] = hipOf(q, k), f = cut(flex, -hipBack(by, knee), hipTop(by, knee, tilt, cap), 'hip', 'back', 'flexion')
    for (const h of hits) if (h[1] === 'flexion') h[2] += Math.round(tilt) // said as it is measured, from the trunk
    const [close, open] = hipSide(f + tilt), a = cut(side, -close, open, 'hip', 'adduct', 'abduct'), [inwards, outwards] = hipTurn(f + tilt, a)
    out = hipAt(f, a, cut(turned, -inwards, outwards, 'hipHere', 'internal', 'external'), k)
  } else {
    high = Math.min(high, cap)
    const { dir, turned, up, head } = armOf(q, k)
    let u = up, h = head
    const nearest = e => { // the closest allowed heading at height e, and how far from the wanted direction it is
      const lo = along(BACK, e), hi = along(ACROSS, e); let g = head
      if (g < lo || g > hi) { const far = (a, b) => { const d = Math.abs(a - b) % 360; return Math.min(d, 360 - d) }; g = far(g, lo) < far(g, hi) ? lo : hi }
      return [Math.cos(up * D) * Math.cos(e * D) + Math.sin(up * D) * Math.sin(e * D) * Math.cos((g - head) * D), g]
    }
    if (up > high + 1e-8 || Math.abs(nearest(up)[1] - head) > 1e-8) {
      let best = -2; const look = e => { if (e < 0 || e > high) return; const [c, g] = nearest(e); if (c > best) { best = c; u = e; h = g } }
      for (let e = 0; e <= high; e += 6) look(e); look(high)
      for (let w = 3; w > .02; w /= 2) { const c = u; look(c - w); look(c + w) }
      if (Math.acos(clamp(best, -1, 1)) / D > .3) hits.push(up > high && u > high - 1 ? ['shoulder', high < 175 && cap > high ? 'raiseHere' : 'raise', Math.round(high)] : ['shoulder', head < 0 && head > -180 && Math.abs(h) < 101 ? 'back' : 'across', null])
    }
    // Carry the elbow along the shortest arc if the direction itself had to change.
    let at = q, angle = turned
    if (u !== up || h !== head) {
      const to = new V(k * Math.sin(u * D) * Math.cos(h * D), -Math.cos(u * D), Math.sin(u * D) * Math.sin(h * D))
      at = new Q().setFromUnitVectors(dir, to).multiply(q); angle = armOf(at, k).turned
    }
    const [inwards, outwards] = armTurn(u, h), t = cut(angle, -inwards, outwards, u > 30 ? 'shoulderHere' : 'shoulder', 'internal', 'external')
    out = t === angle ? at.clone() : at.clone().multiply(turn(0, k * (t - angle), 0))
  }
  return { q: out, hits }
}
// Total changes from the hanging arm, including the rise and retraction that follow the arm.
export const COLLAR = { up: 25, back: 29 }
// Blend into the end over the last few degrees with a quadratic tangent at both ends (estimated).
export function easeEnd(x, end, width = 2) {
  if (x <= end - width) return x
  if (x >= end + width) return end
  return end - (end + width - x) ** 2 / (4 * width)
}
/** [up, forwards] in degrees. The basic range applies even with limits off.
 *  With limits on, allow for the rib fit: estimated extra lift with a stiff shoulder
 *  and 30% more rise per degree of shrug at full blade rotation. */
export function girdleWithin([up, fore], blade, more = 0, share = 0) {
  up = clamp(up, -10, 20); fore = clamp(fore, -20, 20)
  if (blade) {
    const room = (COLLAR.up - blade.lift - more * .6) / (1 + .3 * share)
    if (up > 0) up = room <= 0 ? 0 : easeEnd(up, room, Math.min(2, room))
    if (fore < 0) fore = -easeEnd(-fore, COLLAR.back - blade.back)
  }
  return [up, fore]
}
/** Degrees by which a joint is outside its limits. */
export const excess = (joint, q, state) => q.angleTo(within(joint, q, state).q) / D

// Pose.from intentionally normalizes and fills defaults. Validate untrusted data first.
import { JOINTS, Pose } from './pose.js'
import { TOOLS } from './hold.js'

export const maxBytes = 64 * 1024
const sides = ['L', 'R']
function check(ok) {
  if (!ok) throw Error('frame.invalid')
}
function fields(value, keys, optional = []) {
  check(value && typeof value === 'object' && !Array.isArray(value))
  check(keys.every(k => Object.hasOwn(value, k)))
  check(Object.keys(value).every(k => keys.includes(k) || optional.includes(k)))
}
const number = (x, min, max) => check(Number.isFinite(x) && x >= min && x <= max)
function vector(a, n, range, unit = false) {
  check(Array.isArray(a) && a.length === n)
  for (const x of a) number(x, -range, range)
  if (unit) check(Math.abs(Math.hypot(...a) - 1) < .0001)
}
function girdle(a) {
  vector(a, 2, 20)
  number(a[0], -10, 20)
}
function rules({ lock, cap }) {
  const ends = { upperArm: [30, 180], foreArm: [0, 145], thigh: [0, 125], shin: [0, 150], foot: [0, 40] }
  fields(cap, [], sides.flatMap(s => Object.keys(ends).map(j => j + s)))
  for (const [key, v] of Object.entries(cap)) number(v, ...ends[key.slice(0, -1)])
  fields(lock, [], ['head', 'thorax', 'lumbar', 'bladeL', 'bladeR', ...JOINTS.filter(j => /[LR]$/.test(j) && !j.startsWith('toes'))])
  for (const [key, v] of Object.entries(lock)) {
    if (key.startsWith('blade')) {
      fields(v, ['arm', 'girdle'])
      vector(v.arm, 3, 1.0001, true)
      girdle(v.girdle)
    } else if (key === 'thorax' || key === 'lumbar') vector(v, 3, 360)
    else vector(v, 4, 1.0001, true)
  }
}
function tool(t) {
  fields(t, ['tool', 's'], ['by', 'way', 'size', 'two', 'roll'])
  check(typeof t.tool === 'string' && Object.hasOwn(TOOLS, t.tool) && sides.includes(t.s))
  if ('by' in t) check(sides.includes(t.by))
  if ('two' in t) check(typeof t.two === 'boolean' && (!t.two || t.tool === 'bat'))
  if ('way' in t) check(t.tool === 'ball' && ['seam', 'palm'].includes(t.way))
  if ('roll' in t) number(t.roll, -3600, 3600)
  if (t.tool === 'bar') number(t.size, ...TOOLS.bar.size)
  else check(!('size' in t))
}
export function readFrame(p) {
  if (p?.format !== 'pose-frame/1') throw Error('frame.format')
  fields(p, ['format', 'root', 'q', 'contacts', 'grip', 'source'], ['t', 'girdle', 'tread', 'auto', 'rules', 'tool', 'fist', 'handShape'])
  if ('handShape' in p) {
    fields(p.handShape, [], sides)
    for (const name of Object.values(p.handShape)) check(typeof name === 'string')
  }
  if ('t' in p) number(p.t, 0, 1e7)
  vector(p.root, 3, 10)
  fields(p.q, JOINTS)
  for (const q of Object.values(p.q)) vector(q, 4, 1.0001, true)
  fields(p.contacts, ['footL', 'footR'])
  fields(p.grip, sides)
  for (const k of ['girdle', 'tread', 'fist']) if (k in p) fields(p[k], sides)
  for (const s of sides) {
    check(typeof p.contacts['foot' + s] === 'boolean')
    number(p.grip[s], 0, 1)
    if (p.fist) number(p.fist[s], 0, 1)
    if (p.girdle) girdle(p.girdle[s])
    if (p.tread) vector(p.tread[s], 2, 45)
  }
  if ('auto' in p) {
    fields(p.auto, [], Object.keys(new Pose().auto))
    for (const v of Object.values(p.auto)) number(v, -180, 180)
  }
  if ('rules' in p) { fields(p.rules, ['lock', 'cap']); rules(p.rules) }
  if ('tool' in p) tool(p.tool)
  check(Array.isArray(p.source) && p.source.length === 1 && typeof p.source[0] === 'string' && /^(pose|lib)\/[a-z0-9]+$/.test(p.source[0]))
  return Pose.from(p)
}

export function readSaved(row) {
  fields(row, ['id', 'name', 'pose', 'limits', 'autoOff', 'who'])
  check(typeof row.id === 'string' && /^mine-\d+$/.test(row.id))
  check(typeof row.name === 'string' && row.name.trim() && row.name.length <= 48)
  check(['woman', 'man'].includes(row.who) && ['on', 'off'].includes(row.limits))
  check(typeof row.autoOff === 'boolean' && (!row.autoOff || row.limits === 'off'))
  readFrame(row.pose)
  return row
}

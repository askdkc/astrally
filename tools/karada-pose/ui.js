// A small screen for model/figure.js: poses, handles, sliders, pictures.
import * as T from 'three'
import { OrbitControls } from './vendor/OrbitControls.js'
import { light } from './model/skin.js'
import { Figure, HANDLES } from './model/figure.js'
import { readFrame, maxBytes } from './model/frame.js'
import { hands } from './hand-words.js'
import { WORDS } from './words.js'
import { ICONS } from './icons.js'

const $ = id => document.getElementById(id), V = T.Vector3
const el = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e }
const store = { get: k => { try { return localStorage.getItem('karada-pose-' + k) } catch { return null } }, set: (k, v) => { try { localStorage.setItem('karada-pose-' + k, v) } catch {} } }
const file = name => new URL('data/' + name, import.meta.url)
const hashes = {}, waiting = new Map(), read = name => { if (!waiting.has(name)) waiting.set(name, fetch(file(name)).then(r => { if (!r.ok) throw Error(name); if (!/^(body-|bones-|rig)/.test(name)) return r.json()
    return r.arrayBuffer().then(buf => {
      hashes[name] = crypto.subtle?.digest('SHA-256', buf)
      return JSON.parse(new TextDecoder().decode(buf))
    }) }).catch(e => { waiting.delete(name); throw e })); return waiting.get(name) }

const asked = new URLSearchParams(location.search).get('lang') ?? store.get('lang') ?? (navigator.language?.startsWith('ja') ? 'ja' : 'en')
let lang = asked === 'ja' ? 'ja' : 'en', w = WORDS[lang], figure, look = 'doll', part = null, rows = [], small
const bare = id => id.replace(/[LR]$/, ''), partName = id => id === bare(id) ? w.parts[id] : w.side(id.at(-1), w.parts[bare(id)])

// ---------- scene
const stage = $('stage'), canvas = $('view'), marks = $('marks')
let gl
try { gl = new T.WebGLRenderer({ canvas, antialias: true, alpha: true }) } catch (e) { $('loading').textContent = w.noGL; throw e }
gl.setClearColor(0, 0); gl.shadowMap.enabled = true; gl.shadowMap.type = T.PCFSoftShadowMap
const world = () => { const s = new T.Scene(), sun = new T.DirectionalLight(0xfff7ec, 2.1); s.add(new T.HemisphereLight(0xffffff, 0xa4a4a8, 1.6), sun, sun.target); s.userData.sun = sun; return s }
const scene = world(), sun = scene.userData.sun, cam = new T.PerspectiveCamera(30, 1, .1, 60)
sun.castShadow = true; sun.shadow.mapSize.set(2048, 2048); sun.shadow.bias = -.0004; sun.shadow.normalBias = .012; Object.assign(sun.shadow.camera, { left: -1.8, right: 1.8, top: 2.2, bottom: -1.8, near: .5, far: 12 })
const floor = new T.Mesh(new T.PlaneGeometry(14, 14).rotateX(-Math.PI / 2), new T.ShadowMaterial({ opacity: .25 })); floor.receiveShadow = true; scene.add(floor)
cam.position.set(1.9, 1.2, 4)
const orbit = new OrbitControls(cam, canvas); orbit.target.set(0, .8, 0); orbit.minDistance = 1; orbit.maxDistance = 14; orbit.maxPolarAngle = Math.PI * .62; orbit.addEventListener('change', () => refresh())
let queued = false
const refresh = () => { if (!queued) { queued = true; requestAnimationFrame(draw) } }
function paint(s,c) {
  figure.render([s===scene?figure:small.figure], () => gl.render(s,c))
}
function draw() {
  queued = false; if (!figure) return
  figure.update(); light(sun, cam, figure.body.at('root'), JSON.stringify([figure, figure.who, look, figure.body.skinSheet.revision, figure.relief?.progress, figure.relief?.axilla]), refresh); paint(scene, cam); drawMarks()
  if (!figure.requested) {
    const f=figure, before=()=>f.relief?.progress+' '+f.relief?.axilla
    let was
    f.requested=true
    requestAnimationFrame(()=>import('./model/detail.js').then(m=>m.load(f,read,file,hashes,()=>{
      if (figure!==f) return
      refresh()
      if (f.relief?.progress===1 && was!==before()) {
        was=before()
        pictures.clear()
        for (const c of $('list').querySelectorAll('canvas')) see.observe(c)
      }
    })).catch(()=>{}))
  }
}
const screen = p => { const q = p.clone().project(cam); return { x: (q.x + 1) / 2 * stage.clientWidth, y: (1 - q.y) / 2 * stage.clientHeight, z: q.z } }
function drawMarks() {
  const c = marks.getContext('2d'), r = marks.width / stage.clientWidth; c.setTransform(r, 0, 0, r, 0, 0); c.clearRect(0, 0, 9999, 9999)
  for (const h of HANDLES) {
    const p = screen(h.at(figure.body)), on = h.id === part, all = h.id === 'pelvis' // this one carries the whole body
    c.beginPath(); c.arc(p.x, p.y, on ? 9 : h.small ? 5 : all ? 8 : 6.5, 0, 7); c.fillStyle = all ? '#f08c00' : on ? '#2456c7' : 'rgba(255,255,255,.75)'; c.fill(); c.lineWidth = 2; c.strokeStyle = on ? '#fff' : 'rgba(29,31,35,.7)'; c.stroke()
  }
}
/** Places a camera so that all points fit; `share` = part of the picture they may fill. */
function fit(c, dir, pts, share) {
  c.position.copy(dir); c.lookAt(0, 0, 0); c.updateMatrixWorld()
  const right = new V().setFromMatrixColumn(c.matrixWorld, 0), up = new V().setFromMatrixColumn(c.matrixWorld, 1), v = new V(), y = Math.tan(c.fov * Math.PI / 360) * share, x = y * c.aspect
  let l = -Infinity, r = l, a = l, b = l, near = l
  for (let i = 0; i < pts.length; i += 3) { v.fromArray(pts, i); const z = v.dot(dir), h = v.dot(right) / x, k = v.dot(up) / y; l = Math.max(l, z - h); r = Math.max(r, z + h); a = Math.max(a, z - k); b = Math.max(b, z + k); near = Math.max(near, z) }
  const far = Math.max((l + r) / 2, (a + b) / 2, near + c.near + .02), at = new V().addScaledVector(right, (r - l) * x / 2).addScaledVector(up, (b - a) * y / 2).addScaledVector(dir, new T.Box3().setFromArray(pts).getCenter(v).dot(dir))
  c.position.copy(at).addScaledVector(dir, far - at.dot(dir)); c.lookAt(at); c.updateMatrixWorld(); return at
}
const facing = view => new V().setFromSphericalCoords(1, Math.PI / 2 - .14, view * Math.PI / 180)
let home = null
const tight = () => stage.clientHeight < 220 // room for the figure alone, see style.css
function frame(view) {
  const dir = view === undefined ? cam.position.clone().sub(orbit.target).normalize() : facing(view)
  orbit.target.copy(fit(cam, dir, figure.points(3), tight() ? .88 : Math.max(.5, 1 - 130 / stage.clientHeight))); orbit.update(); refresh()
  home = { at: orbit.target.clone(), far: cam.position.distanceTo(orbit.target) }
}
// A view that was moved closer or aside stays as it is when the space changes.
const moved = () => home && (home.at.distanceTo(orbit.target) > .01 || Math.abs(cam.position.distanceTo(orbit.target) / home.far - 1) > .02)
new ResizeObserver(() => {
  const W = stage.clientWidth, H = stage.clientHeight; if (!W || !H) return
  const r = Math.min(devicePixelRatio, 2); gl.setPixelRatio(r); gl.setSize(W, H, false); marks.width = W * r; marks.height = H * r; cam.aspect = W / H; cam.setViewOffset(W, H, 0, tight() ? 0 : 26, W, H) // the buttons need the lowest strip
  if (figure) { moved() ? refresh() : frame(); draw() }
}).observe(stage)

// ---------- history
let past = [], future = [], before = null, mirrored = false
// Keep old #id links. Overrides refer to the hands after mirroring.
function link() {
  const p=figure.pose, id=p.source[0], url=new URL(location.href), q=url.searchParams
  const row=list.poses.find(r=>r.id===id)
  if (!row) return
  const edited=p.handShape.L || p.handShape.R || p.fist.L || p.fist.R || row.fist || row.handShape
  url.hash=id
  if (edited || q.has('hands')) q.set('hands',p.handKey())
  if (mirrored) q.set('mirror','1')
  else q.delete('mirror')
  try { if (location.href!==url.href) history.replaceState(null,'',url) } catch {}
}
const snap = () => JSON.stringify(figure)
const checkpoint = () => ({data:snap(),mirrored})
const begin = () => { before ??= checkpoint() }
function commit() {
  const now = snap(); if (before && (before.data !== now || before.mirrored !== mirrored)) { past.push(before); if (past.length > 60) past.shift(); future = [] }
  const was=before && JSON.parse(before.data)
  before = null; store.set('pose', now); buttons()
  if (was && (location.hash || was.fist || figure.pose.fist.L || figure.pose.fist.R || mirrored)) link()
}
const change = f => { begin(); f(); commit(); values(); refresh() }
const buttons = () => { $('undo').disabled = !past.length; $('redo').disabled = !future.length }
function step(a, b) {
  if (!a.length) return
  b.push(checkpoint())
  const saved=a.pop()
  mirrored=saved.mirrored
  figure.open(JSON.parse(saved.data))
  store.set('pose', snap()); link(); buttons(); chosen(); values(); refresh()
}
$('undo').onclick = () => step(past, future); $('redo').onclick = () => step(future, past)
addEventListener('keydown', e => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z' && e.target.type !== 'search') { e.preventDefault(); e.shiftKey ? step(future, past) : step(past, future) } })
$('flip').onclick = () => change(() => { figure.mirror(); mirrored=!mirrored; if (part) choose(part.replace(/[LR]$/, c => c === 'L' ? 'R' : 'L')) })
$('reset').onclick = () => { change(() => { mirrored=false; figure.setPose({ key: 'stand' }) }); chosen(); frame() }

let quiet = 0
function note(text) { $('note').textContent = text; $('note').hidden = !text; clearTimeout(quiet); if (text) quiet = setTimeout(() => note(''), 3000) }
const HANDLE_OF = { neck: 'head', thorax: 'chest', lumbar: 'chest', upperArm: 'shoulder', girdle: 'shoulder', blade: 'shoulder', foreArm: 'elbow', thigh: 'hip', shin: 'knee' }
function stops() { const j = figure.stops[0]; if (!j) return note(''); const s = /[a-z][LR]$/.test(j) ? j.at(-1) : '', b = s ? j.slice(0, -1) : j, id = (HANDLE_OF[b] ?? b) + s; if (w.parts[bare(id)]) note(w.stop(partName(id))) }

// ---------- taking hold of the figure
const ray = new T.Raycaster(); let drag = null
const at = e => { const b = stage.getBoundingClientRect(); return { x: e.clientX - b.left, y: e.clientY - b.top } }
const onPlane = (e, plane) => { const p = at(e); ray.setFromCamera(new T.Vector2(p.x / stage.clientWidth * 2 - 1, 1 - p.y / stage.clientHeight * 2), cam); return ray.ray.intersectPlane(plane, new V()) }
stage.addEventListener('pointerdown', e => {
  if (!figure || drag || tight() || e.target !== canvas || e.button || !e.isPrimary) return
  const p = at(e), most = e.pointerType === 'mouse' ? 16 : 28; let best, near = 1e9
  for (const h of HANDLES) { const q = screen(h.at(figure.body)), d = Math.hypot(q.x - p.x, q.y - p.y); if (d < most && d + q.z * 40 < near) { near = d + q.z * 40; best = h } }
  if (!best) return
  e.stopImmediatePropagation(); orbit.enabled = false; canvas.setPointerCapture(e.pointerId)
  const from = best.at(figure.body), plane = new T.Plane().setFromNormalAndCoplanarPoint(cam.getWorldDirection(new V()), from)
  drag = { id: best.id, pointer: e.pointerId, plane, off: from.clone().sub(onPlane(e, plane) ?? from), x: p.x, y: p.y, on: false }; choose(best.id)
}, true)
let ahead = null
addEventListener('pointermove', e => {
  if (drag?.pointer !== e.pointerId) return
  const p = at(e); if (!drag.on && Math.hypot(p.x - drag.x, p.y - drag.y) < 5) return
  if (!drag.on) { drag.on = true; begin() }
  const go = ahead === null; ahead = onPlane(e, drag.plane)?.add(drag.off) ?? ahead
  if (go && ahead) requestAnimationFrame(() => { const to = ahead; ahead = null; if (!drag || !to) return; figure.drag(drag.id, to); stops(); values(); refresh() })
})
const drop = e => { if (drag?.pointer !== e.pointerId) return; if (drag.on) { if (ahead) figure.drag(drag.id, ahead); commit(); values(); refresh() } ahead = drag = null; orbit.enabled = true }
addEventListener('pointerup', drop); addEventListener('pointercancel', drop)
canvas.addEventListener('contextmenu', e => e.preventDefault())

// ---------- sliders
let turns = [], showHands
const handOpen = $('handOpen'), handPicker = $('handPicker')
const handText = key => hands[lang][key]
function closeHands() {
  handPicker.hidden = true
  handOpen.setAttribute('aria-expanded',false)
}
handOpen.onclick = async () => {
  if (!handPicker.hidden) return closeHands()
  const {picker}=await import('./model/hand-picker.js')
  showHands ??= picker(handPicker,{
    choose: s => choose('hand'+s),
    apply: name => change(() => figure.pose.selectHand(part.at(-1),name)),
    close: () => { closeHands(); handOpen.focus() }
  })
  if (!part?.startsWith('hand')) choose('handR')
  handPicker.hidden=false
  handOpen.setAttribute('aria-expanded',true)
  values()
  handPicker.scrollIntoView({block:'start'})
}
function choose(id) { part = id; $('part').value = id ?? ''; sliders(); refresh() }
function sliders() {
  turns = part ? figure.controls(part).map(c => {
    const out = el('output'), input = el('input', { type: 'range', min: Math.round(c.min), max: Math.round(c.max), step: c.step ?? 1 }), unit = c.name === 'grip' ? '%' : '°'
    const show = skip => { const v = Math.round(c.get()); if (!skip) input.value = c.step ? c.get() : v; out.textContent = (v || 0) + unit; input.setAttribute('aria-valuetext', out.textContent) }
    input.oninput = () => { begin(); figure.body.hits = []; c.set(+input.value); stops(); values(input); refresh() }; input.onchange = () => { commit(); values() }
    return { input, show, label: el('label', { className: 'turn' }, el('span', { textContent: w.turns[c.name] }), out, input) }
  }) : []
  if (part?.startsWith('hand')) {
    const s = part.at(-1), label = el('button', { type: 'button', textContent: handText('fist') })
    label.onclick = () => change(() => { figure.pose.selectHand(s,figure.pose.handName(s)==='fist'?'':'fist') })
    turns.push({ label, show: () => label.setAttribute('aria-pressed', figure.pose.handName(s)==='fist') })
  }
  $('sliders').replaceChildren(...turns.map(t => t.label)); values(); $('hint').hidden = !!part
}
const values = skip => {
  turns.forEach(t => t.show(t.input === skip))
  if (!part?.startsWith('hand')) closeHands()
  const s=part?.at(-1), selected=part?.startsWith('hand') && figure.pose.handName(s)
  handOpen.textContent=[handText('open'),selected && handText(selected)].filter(Boolean).join(' · ')
  if (!handPicker.hidden) showHands(figure.hands?.picker(figure,null) ?? figure,figure.pose,s,handText)
}
$('part').onchange = e => choose(e.target.value || null)
$('limits').onchange = e => { change(() => { figure.limits = e.target.checked }); sliders() }

// ---------- body and skeleton
function set(id, names, now, pick) { $(id).replaceChildren(...names.map(n => { const b = el('button', { type: 'button', textContent: w[n], onclick: () => pick(n) }); b.setAttribute('aria-pressed', n === now); return b })) }
function sets() { set('who', ['woman', 'man'], figure.who, n => n !== figure.who && person(n)); set('look', ['doll', 'bones'], look, n => dress(n)) }
async function dress(n) {
  try { if (n === 'bones') await figure.addBones(read) } catch { return note(w.failed) }
  look = n; figure.skin.visible = n === 'doll'; if (figure.bones) figure.bones.visible = n === 'bones'; sets(); refresh()
}
const people = {}
let handKit // one set for the whole visit: the new hands, or the plain ones if they cannot be read
const load = async who => {
  const [f, kit] = await Promise.all([Figure.load(who, read), handKit ??= Promise.all([import('./model/hands.js'), read('hands.json')]).then(([m, d]) => m.create(m.validate(d))).catch(e => { console.warn(e); return null })])
  f.useHands(kit); return f
}
async function person(who) {
  note(figure ? w.loading : '')
  try { people[who] ??= await load(who) } catch (e) { if (!figure) throw e; return note(w.failed) }
  note(''); const old = figure, frame = old && snap(); figure = people[who]
  if (old) { scene.remove(old.mesh); figure.body.limits = old.limits; figure.open(JSON.parse(frame)); figure.toFloor() }
  scene.add(figure.mesh); small = null; pictures.clear(); await dress(look); sliders(); if (old) { past = []; future = []; buttons(); fill() }
}

// ---------- shelf
const fold = s => s.normalize('NFKC').toLowerCase().replace(/[ァ-ヶ]/g, c => String.fromCharCode(c.charCodeAt(0) - 96))
let list = { names: { sport: {}, scene: {} }, poses: [] }, found = [], current = null
const kinds = top => top === 'sports' ? list.names.sport : top === 'daily' ? list.names.scene : top === 'dance' ? list.names.dance : null
const inTop = (r, top) => !top || r.top === top || r.also?.includes(top)
const inKind = (r, top, kind) => !kind || (top === 'sports' || top === 'dance' ? r.sub?.includes(kind) : top === 'daily' ? r.scene?.includes(kind) : r.cat === kind)
const picked = { top: '', kind: '' }, svg = (n, o) => { const e = document.createElementNS('http://www.w3.org/2000/svg', n); for (const k in o) e.setAttribute(k, o[k]); return e }
/** A category button: the icon says it at a glance, the word says it exactly. Pressing the chosen one again clears it. */
function tile(slot, [value, text]) {
  const b = el('button', { type: 'button' }), [box, body, line, fill_] = ICONS[value] ?? []
  if (box) { const s = svg('svg', { viewBox: box, 'aria-hidden': true }); s.append(svg('path', { d: body, class: 'body' }), svg('path', { d: line, class: 'line' }), svg('path', { d: fill_, class: 'prop' })); b.append(s) }
  b.append(el('span', { textContent: text })); b.setAttribute('aria-pressed', picked[slot] === value); b.dataset.value = value
  b.onclick = () => { picked[slot] = picked[slot] === value ? '' : value; if (slot === 'top') { picked.kind = ''; $('kinds').scrollLeft = 0 } choices(); fill(); $(slot === 'top' ? 'tops' : 'kinds').querySelector(`[data-value="${value}"]`)?.focus({ preventScroll: true }) }
  return b
}
function choices() {
  const { top, kind } = picked, option = ([v, t]) => el('option', { value: v, textContent: t })
  $('tops').replaceChildren(...Object.entries(w.tops).map(e => tile('top', e)))
  const names = kinds(top), some = names ? Object.entries(names).map(([k, n]) => [k, n[lang][0].toUpperCase() + n[lang].slice(1)]) : top ? Object.entries(w.cats) : []
  const many = some.filter(([k]) => list.poses.some(r => inTop(r, top) && inKind(r, top, k)))
  if (!many.some(([k]) => k === kind)) picked.kind = ''
  $('kinds').replaceChildren(...many.map(e => tile('kind', e))); $('kinds').hidden = many.length < 2
  $('part').replaceChildren(...[['', w.choose], ...HANDLES.map(h => [h.id, partName(h.id)])].map(option)); $('part').value = part ?? ''
}
const pictures = new Map(), PAGE = 60
let shown = 0, more = null, jobs = []
function fill() {
  const { top, kind } = picked, words = fold($('search').value).split(/\s+/).filter(Boolean)
  found = list.poses.filter(r => inTop(r, top) && inKind(r, top, kind) && words.every(x => (r.fold ??= fold([r.ja, r.en, r.words].join(' '))).includes(x)))
  $('count').textContent = found.length ? w.count(found.length) : w.none; $('list').replaceChildren(); shown = 0; jobs = []; page()
}
function page() {
  const next = found.slice(shown, shown + PAGE); shown += next.length
  $('list').append(...next.map(r => {
    const c = el('canvas', { width: 200, height: 200 }), b = el('button', { type: 'button', onclick: () => take(r) }, c, el('span', { textContent: r[lang] }))
    if (r.missing) b.append(el('small', { textContent: w.missing(r.missing[lang]) }))
    b.dataset.id = r.id; b.setAttribute('aria-pressed', r.id === current); c.row = r; see.observe(c); return b
  }))
  more?.disconnect(); if (shown < found.length) { more = new IntersectionObserver(e => e[0].isIntersecting && page(), { root: $('poses'), rootMargin: '400px' }); more.observe($('list').lastElementChild) }
}
const see = new IntersectionObserver(all => { for (const e of all) { const i = jobs.indexOf(e.target); if (e.isIntersecting && i < 0) jobs.push(e.target); else if (!e.isIntersecting && i >= 0) jobs.splice(i, 1) } work() }, { root: $('poses') })
let working = false
function work() {
  if (working || !figure) return; working = true
  requestAnimationFrame(() => { working = false; if (drag) return void setTimeout(work, 300); const c = jobs.shift(); if (!c) return; if (c.isConnected) { see.unobserve(c); picture(c) } work() })
}
/** A small picture of a pose, drawn once with a second body. */
function picture(c) {
  const { row } = c
  if (!pictures.has(row.id)) {
    if (!small) { small = { figure: figure.twin(), scene: world(), cam: new T.PerspectiveCamera(30, 1, .05, 60) }; small.scene.add(small.figure.mesh) }
    const { figure: f, scene: s, cam: k } = small, was = figure.skin.visible; figure.skin.visible = true
    f.setPose(row, { quick: true }); f.update(); figure.skin.visible = was
    fit(k, facing(row.view), f.points(9), .9); f.update(); light(s.userData.sun, k, f.body.at('root')); pictures.set(row.id, shoot(s, k, 200, 200))
    if (pictures.size > 400) pictures.delete(pictures.keys().next().value)
  }
  c.getContext('2d').drawImage(pictures.get(row.id), 0, 0)
}
function take(r, query) {
  change(() => {
    mirrored=query?.get('mirror')==='1'
    figure.setPose(r,{mirror:mirrored})
    if (query?.has('hands')) figure.pose.readHands(query.get('hands'))
  })
  link(); note(''); chosen(); frame(r.view)
}
function chosen() { const id = figure.pose.source[0]; current = id; for (const b of $('list').children) b.setAttribute('aria-pressed', b.dataset.id === id) }
$('search').oninput = fill

// ---------- saving
function shoot(s, c, W, H, white) {
  const t = new T.WebGLRenderTarget(W, H, { samples: 4, colorSpace: T.SRGBColorSpace }), px = new Uint8Array(W * H * 4)
  gl.setRenderTarget(t); gl.clear(); paint(s, c); gl.readRenderTargetPixels(t, 0, 0, W, H, px); gl.setRenderTarget(null); t.dispose()
  const o = el('canvas', { width: W, height: H }), x = o.getContext('2d'), im = x.createImageData(W, H)
  for (let y = 0; y < H; y++) im.data.set(px.subarray((H - 1 - y) * W * 4, (H - y) * W * 4), y * W * 4)
  for (let i = 0; i < im.data.length; i += 4) { const a = im.data[i + 3]; if (a && a < 255) for (let k = 0; k < 3; k++) im.data[i + k] = Math.min(255, im.data[i + k] * 255 / a) }
  x.putImageData(im, 0, 0); if (white) { x.globalCompositeOperation = 'destination-over'; x.fillStyle = '#fff'; x.fillRect(0, 0, W, H) }
  return o
}
const save = (blob, name) => { const a = el('a', { href: URL.createObjectURL(blob), download: name }); a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 9999) }
const portrait = () => { figure.update(); const c = new T.PerspectiveCamera(30, .75, .05, 60); fit(c, cam.position.clone().sub(orbit.target).normalize(), figure.points(2), .88); figure.update(); light(sun, c, figure.body.at('root')); return c }
$('png').onclick = () => { const c = portrait(); floor.visible = false; const o = shoot(scene, c, 1536, 2048, $('white').checked); floor.visible = true; refresh(); o.toBlob(b => save(b, 'pose.png')) }
$('stick').onclick = async () => (await import('./stick.js')).stick(figure, portrait, el, refresh, save)
$('json').onclick = () => save(new Blob([JSON.stringify(figure)], { type: 'application/json' }), 'pose.json')
$('open').onclick = () => $('file').click()
$('file').onchange = async e => {
  const f = e.target.files[0]; e.target.value = ''; if (!f) return
  try { if (f.size > maxBytes) throw 0; const p = JSON.parse(await f.text()); readFrame(p); delete p.tool; change(() => { mirrored=false; figure.open(p) }); chosen(); frame() } catch { note(w.badFile) }
}

// ---------- words and tabs
function speak() {
  w = WORDS[lang]; document.documentElement.lang = lang; $('lang').textContent = w.other; $('lang').lang = lang === 'ja' ? 'en' : 'ja'
  for (const e of document.querySelectorAll('[data-t]')) e.textContent = w[e.dataset.t]
  for (const e of document.querySelectorAll('[data-aria]')) e.setAttribute('aria-label', w[e.dataset.aria])
  for (const e of document.querySelectorAll('[data-ph]')) e.placeholder = w[e.dataset.ph]
  choices(); if (figure) { sets(); sliders(); fill() }
}
$('lang').onclick = () => { lang = lang === 'ja' ? 'en' : 'ja'; store.set('lang', lang); speak() }
const TABS = ['poses', 'adjust', 'save']
const tab = id => { for (const t of TABS) { $(t).hidden = t !== id; $('tab-' + t).setAttribute('aria-selected', t === id); $('tab-' + t).tabIndex = t === id ? 0 : -1 } }
TABS.forEach((t, i) => { $('tab-' + t).onclick = () => tab(t); $('tab-' + t).onkeydown = e => { const d = { ArrowRight: 1, ArrowLeft: 2 }[e.key]; if (d) { const n = TABS[(i + d) % 3]; tab(n); $('tab-' + n).focus() } } })

globalThis.karadaPose = { get figure() { return figure }, HANDLES, screen, refresh, take } // for trying things out in the console

// ---------- on a phone: the panel's grip and its tabs drag the panel up and down
const main = document.querySelector('main'), aside = document.querySelector('aside'), upright = matchMedia('(max-width: 760px) and (orientation: portrait)'), HALF = 45
function panel(to) {
  aside.style.setProperty('--panel', Math.min(100, Math.max(0, to)) + '%') // style.css keeps it within its limits
  $('grip').setAttribute('aria-valuenow', Math.round(share()))
}
const share = () => 100 * aside.offsetHeight / main.clientHeight, low = () => aside.offsetHeight < 130
let pull = null, pulled = false
for (const e of [$('grip'), document.querySelector('nav')]) {
  e.addEventListener('pointerdown', p => { pulled = false; if (upright.matches && p.isPrimary && !p.button) pull = { id: p.pointerId, y: p.clientY, h: aside.offsetHeight, on: false } })
  e.addEventListener('click', c => { if (pulled) { c.stopPropagation(); c.preventDefault(); pulled = false } else if (upright.matches && (e.id === 'grip' || low())) panel(e.id !== 'grip' || low() || share() > HALF + 5 ? HALF : 100) }, true)
}
addEventListener('pointermove', p => {
  if (p.pointerId !== pull?.id) return
  const d = pull.y - p.clientY; if (!pull.on && Math.abs(d) < 6) return
  pull.on = pulled = true; panel(100 * (pull.h + d) / main.clientHeight)
})
for (const t of ['pointerup', 'pointercancel']) addEventListener(t, p => { if (p.pointerId === pull?.id) { if (pull.on && low()) panel(0); pull = null } })
$('grip').onkeydown = e => { const to = { ArrowUp: share() + 5, ArrowDown: share() - 5, Home: 0, End: 100 }[e.key]; if (to !== undefined) { e.preventDefault(); panel(to) } }

// ---------- start
speak(); tab('poses'); buttons(); $('loading').textContent = w.loading
try {
  await person('woman')
  const old = store.get('pose'); if (old && !location.hash) try { const p = JSON.parse(old); readFrame(p); figure.open(p) } catch {}
  $('loading').remove(); frame(28); list = await read('poses.json')
  await figure.hands?.rows(list.poses.filter(r => r.angles).map(r => ({ source: r.id, angles: r.angles, fist: r.fist, handShape: r.handShape }))).catch(() => {}); refresh() // small repairs of single poses
  choices(); fill()
  const go = () => { const r = list.poses.find(r => r.id === decodeURIComponent(location.hash.slice(1))); if (r) take(r,new URLSearchParams(location.search)); else chosen() }
  addEventListener('hashchange', go); go()
} catch (e) { console.error(e); if ($('loading')) $('loading').textContent = w.failed; else note(w.failed) }

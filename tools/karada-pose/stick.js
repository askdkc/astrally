import { Vector3 as V } from 'three'
/** The 18-point stick figure that pose-guided picture tools read (points and colours of the common COCO layout). */
export function stick(figure, portrait, el, refresh, save) {
  const c = portrait(), W = 768, H = 1024, b = figure.body, head = (x, y, z) => b.carry('head', b.H[b.ix.head].clone().add(new V(x, y, z))), sides = names => ['R', 'L'].flatMap(s => names.map(n => b.at(n + s)))
  const pts = [head(0, .055, .135), b.at('upperarm01.L').lerp(b.at('upperarm01.R'), .5), ...sides(['upperarm01.', 'lowerarm01.', 'wrist.']), ...sides(['upperleg01.', 'lowerleg01.', 'foot.']), head(-.032, .09, .115), head(.032, .09, .115), head(-.075, .07, .02), head(.075, .07, .02)]
  const turn = figure.pose.world().head, to = c.position.clone().sub(b.at('head')).normalize(), f = new V(0, 0, 1).applyQuaternion(turn).dot(to), l = new V(1, 0, 0).applyQuaternion(turn).dot(to), seen = pts.map(() => true); seen[0] = f > -.15; seen[14] = f > .05 && l < .75; seen[15] = f > .05 && l > -.75; seen[16] = l < .45; seen[17] = l > -.45
  const colour = i => `hsl(${i * 20} 100% 50%)`, limbs = [[1, 2], [1, 5], [2, 3], [3, 4], [5, 6], [6, 7], [1, 8], [8, 9], [9, 10], [1, 11], [11, 12], [12, 13], [1, 0], [0, 14], [14, 16], [0, 15], [15, 17]]
  const o = el('canvas', { width: W, height: H }), x = o.getContext('2d'), q = pts.map(p => { const v = p.clone().project(c); return [(v.x + 1) / 2 * W, (1 - v.y) / 2 * H] }); x.fillRect(0, 0, W, H); x.lineCap = 'round'; x.lineWidth = 9; x.globalAlpha = .6
  limbs.forEach(([a, b], i) => { if (seen[a] && seen[b]) { x.strokeStyle = colour(i); x.beginPath(); x.moveTo(...q[a]); x.lineTo(...q[b]); x.stroke() } }); x.globalAlpha = 1
  q.forEach(([a, b], i) => { if (seen[i]) { x.fillStyle = colour(i); x.beginPath(); x.arc(a, b, 6, 0, 7); x.fill() } }); refresh(); o.toBlob(b => save(b, 'pose-stick.png'))
}

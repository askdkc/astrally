// How the vertebrae share a movement of trunk and neck. One number per joint, from below; only the proportions count.
// `known` says where a row comes from: 'measured' = one value per joint in a study, 'total' = only the sum of the region is from a study, 'drawn' = ours.
// Turning: thoracic joints Fujimori 2012 (13 people, T1 against L1 24.9 degrees), lumbar 1.2 to 1.7 per joint Fujii 2007 (10 people),
//   neck Ishii 2004 (two studies, 10 and 15 people). Side bending: thoracic joints Fujimori 2014 (15 men, 15.6 degrees); the rest is drawn.
// Bending: lumbar 60 of 68 degrees Tafazzol 2014; lower lumbar joints a little more than the upper ones, L5/S1 more in bending back Pearcy 1984.
// All abstracts only, most of them lying down. People differ a lot.
export const TRUNK_BONES = ['L5', 'L4', 'L3', 'L2', 'L1', 'T12', 'T11', 'T10', 'T9', 'T8', 'T7', 'T6', 'T5', 'T4', 'T3', 'T2', 'T1'], NECK_BONES = ['C7', 'C6', 'C5', 'C4', 'C3', 'C2', 'C1', 'skull']
const to = (sum, ...a) => { const s = a.reduce((x, y) => x + y); return a.map(x => x * sum / s) }
export const TRUNK = {
  fore: { known: 'total', by: [...to(60, 1.12, 1.08, 1, .93, .87), ...to(8, 1.3, 1.3, 1, .8, .6, .5, .5, .5, .5, .4, .3, .3)] },
  back: { known: 'drawn', by: [...to(35, 1.6, 1, .9, .8, .7), ...to(15, 1.6, 1.6, 1.3, 1, .8, .6, .6, .6, .6, .5, .4, .4)] },
  turn: { known: 'measured', by: [...to(8.1, 1, 1, 1, 1, 1), ...to(24.9, .5, 1.3, 2.6, 2.7, 2.5, 2.3, 1.9, 1.8, 1.6, 1.4, 1.6, 1.2)] },
  side: { known: 'measured', by: [...to(19.9, .5, .9, 1.2, 1.2, 1.2), ...to(15.6, 2.2, 2.3, 1.8, 1.6, 1.3, 1.7, 1.1, .8, .9, 1.4, 1.3, 1.4)] } // lumbar part drawn
}
export const NECK = {
  fore: { known: 'drawn', by: to(100, 7, 12, 14, 13, 11, 8, 15, 20) }, back: { known: 'drawn', by: to(100, 7, 12, 14, 13, 11, 8, 15, 20) },
  turn: { known: 'measured', by: [1.5, 1.6, 4, 4.6, 4.5, 2.2, 36.2, 1.7] }, side: { known: 'drawn', by: to(100, 9, 14, 16, 16, 12, 8, 13, 12) }
}
/** Share that has happened after each joint, from below. */
export const upTo = row => { const all = row.by.reduce((a, b) => a + b); let s = 0; return row.by.map(x => (s += x) / all) }
/** Whether the share of joint `n` for this movement (0 bend, 1 turn, 2 lean) was measured joint by joint. */
export const measured = (n, i) => i === 1 || i === 2 && n[0] === 'T'

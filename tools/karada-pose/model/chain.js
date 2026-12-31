// How joints share one movement. Separate from limits.js on purpose: how a movement is shared out and how far a joint goes are different data.
// Bowing while standing: lumbar spine to hips 1.9 : 1, 0.9 : 1 and 0.4 : 1 over 0-30, 30-60 and 60-90 degrees; 41.6 and 69.4 degrees at the end
// (Esola 1996, mean of 41 people, 20 of them with back pain in the past; doi 10.1097/00007632-199601010-00017). Between these points the line is ours.
// The study leaves out the thoracic spine: here the whole trunk takes the lumbar part. Tafazzol 2014 (8 men) found more from the back, 2.5 : 1 to 1.3 : 1.
const BOW = [[-90, -25.2], [0, 0], [30, 30 / 2.9], [60, 30 / 2.9 + 30 / 1.9], [90, 30 / 2.9 + 30 / 1.9 + 30 / 1.4], [111, 69.4], [180, 138.4]] // [trunk, pelvis]; leaning back is drawn
/** Tilt of the pelvis when the trunk leans forwards by `a` degrees. */
export const pelvisOf = a => { let i = 1; while (i < BOW.length - 1 && a > BOW[i][0]) i++; const [p, q] = [BOW[i - 1], BOW[i]]; return p[1] + (q[1] - p[1]) * (a - p[0]) / (q[0] - p[0]) }
/** Share of the pelvis in a step from a to b. */
export const pelvisShare = (a, b) => Math.abs(b - a) < 1e-6 ? (pelvisOf(a + .01) - pelvisOf(a - .01)) / .02 : (pelvisOf(b) - pelvisOf(a)) / (b - a)

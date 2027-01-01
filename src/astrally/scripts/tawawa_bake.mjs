import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {readFileSync, writeFileSync} from 'node:fs';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {createContext, Script} from 'node:vm';

const [output, preset, frameCount, override] = process.argv.slice(2);
const checkout = override || fileURLToPath(new URL('./tawawa_vendor/', import.meta.url));
const frames = Number(frameCount);
const revision = 'f0e52b96778b6b9a628893f040261b98a58e9bd0';
const hashes = {
  'assets/model-data.js': '88ecc26685c8948a30c20e98e48fe6f38e0b8e5ff27088fdf402c85fc21cdeef',
  'src/shared/math.js': 'c5cfd1e75a00fa03ff83f2b3cc084e67cc980616e1afcbbb3350fb01e854fcd0',
  'src/physics/state.js': 'ca3bf2588f20e5805448e8fddd1cb6acb7e4826f154f174f6898d96d691c1b58',
  'src/physics/patch.js': '52fe3cbadbee0c75728fc0f300fdba4dfa8334d8afaa3d41cdb52a154d667eb9',
  'src/physics/solver.js': 'e6f837fa687818b305e7778f500043287997f8bd7653c880779647fa9b7c0171',
  'src/physics/contact.js': '13d88b33833c0c6fdce98aeefcbd7ff020b38f8887c1845d8e25055f6c11707f',
  'src/rig/shoulder.js': '3ce18b1a7a9796405d7dc413205de524f8e8fadb6cb0adc7d0b060b39476443f',
  'src/input/animation.js': 'a875183b57ab8217de0bbbddfc5bd9ff87c4390cfb18d07cc6157c7e8a122753',
};
const sha256 = bytes => createHash('sha256').update(bytes).digest('hex');
const sources = {};
for (const [filename, expected] of Object.entries(hashes)) {
  const bytes = readFileSync(join(checkout, filename));
  assert.equal(sha256(bytes), expected, `Tawawa input differs from ${revision}: ${filename}`);
  sources[filename] = bytes.toString('utf8');
}

// Standalone solver inputs follow upstream's headless smoke test.
// Tawawa Engine software is MIT licensed. See the adjacent license notice.
const shoulder = sources['src/rig/shoulder.js'];
const solver = new Script([
  sources['assets/model-data.js'],
  sources['src/shared/math.js'],
  sources['src/physics/state.js'],
  ...shoulder.match(/^const (?:CLAV_X|SH_X|ELB_X)\b.*$/gm),
  shoulder.match(/function smoothstep\([^]*?\n\}/)[0],
  shoulder.match(/const armCaps = \[[\s\S]*?\n\];/)[0],
  sources['src/physics/patch.js'],
  sources['src/physics/solver.js'],
  sources['src/physics/contact.js'],
  sources['src/input/animation.js'],
].join('\n'), {filename: 'tawawa-headless.js'});

const run = new Script(`(() => {
  const patches = [patchL, patchR];
  const vertices = patches.flatMap(patch => Array.from(patch.inner));
  const stride = vertices.length * 3;
  const samples = new Float64Array(frames * stride);
  const h = 1 / 720;
  const damp = Math.exp(-4.6 * h);
  const relativeDamp = Math.exp(-11.2 * h);
  const gravity = [0, -9.81, 0];
  const interaction = {active: false};
  globalThis.state = {
    anim: 'walk', animSpeed: 1, poseRotX: 0, poseRotZ: 0, gMag: 9.81, sensorOn: false,
  };
  globalThis._animOut = {gL: [0,0,0], gR: [0,0,0], visPos: [0,0,0], visRot: [0,0,0]};
  let minimumVolume = Infinity;
  let maxDisplacement = 0;

  for (let frame = 0; frame < frames; frame++) {
    for (let substep = 0; substep < 12; substep++) {
      const time = (frame * 12 + substep) * h;
      const drive = preset === 'walk' ? computeAnimationForces(time) : null;
      stepPatchV14_4(patchL, 0, 0, 1, drive ? drive.gL : gravity, null, null,
                    interaction, h, damp, relativeDamp, 0, 0, 1, null, null);
      stepPatchV14_4(patchR, 0, 0, 1, drive ? drive.gR : gravity, null, null,
                    interaction, h, damp, relativeDamp, 0, 0, 1, null, null);
      resolveBreastContact(patchL, patchR, 1, h, null, null, null);
      minimumVolume = Math.min(minimumVolume, patchL.lastVol, patchR.lastVol);
    }

    let offset = frame * stride;
    for (const vertex of vertices) {
      const i = vertex * 3;
      const dx = X[i] - V0_REST[i];
      const dy = X[i + 1] - V0_REST[i + 1];
      const dz = X[i + 2] - V0_REST[i + 2];
      samples[offset++] = dx;
      samples[offset++] = dy;
      samples[offset++] = dz;
      maxDisplacement = Math.max(maxDisplacement, Math.hypot(dx, dy, dz));
    }
  }
  return {vertices, leftCount: patchL.nIn, samples, minimumVolume, maxDisplacement};
})()`, {filename: 'tawawa-bake.js'});

function bake() {
  const context = createContext({atob, frames, preset});
  solver.runInContext(context, {timeout: 10_000});
  const clip = run.runInContext(context, {timeout: 120_000});
  assert.ok(Number.isFinite(clip.minimumVolume) && clip.minimumVolume > 0, 'Invalid patch volume');
  assert.ok(Number.isFinite(clip.maxDisplacement) && clip.maxDisplacement > 0, 'Invalid displacement');
  const bytes = Buffer.alloc(clip.samples.length * 8);
  for (let i = 0; i < clip.samples.length; i++) {
    bytes.writeDoubleLE(clip.samples[i], i * 8);
  }
  return {...clip, bytes};
}

const now = () => process.hrtime.bigint();
const elapsed = start => Number(now() - start);
const solveNs = [];
const firstStart = now();
const clip = bake();
solveNs.push(elapsed(firstStart));
for (let i = 0; i < 2; i++) {
  const start = now();
  const fresh = bake();
  solveNs.push(elapsed(start));
  assert.deepEqual(Array.from(fresh.vertices), Array.from(clip.vertices));
  assert.ok(fresh.bytes.equals(clip.bytes), 'Fresh Tawawa solves disagree');
}

const file = join(output, 'displacements.f64le');
writeFileSync(file, clip.bytes, {flag: 'wx'});
const replayNs = [];
for (let i = 0; i < 21; i++) {
  const start = now();
  assert.ok(readFileSync(file).equals(clip.bytes), 'Reopened Tawawa cache differs from fresh solve');
  replayNs.push(elapsed(start));
}
const geometry = createContext({atob});
solver.runInContext(geometry, {timeout: 10_000});
const mesh = new Script('({rest: Array.from(V0_REST), triangles: Array.from(F)})')
  .runInContext(geometry, {timeout: 10_000});
writeFileSync(join(output, 'rest.json'), JSON.stringify(mesh), {flag: 'wx'});

console.log(JSON.stringify({
  schema: 'astrally.tawawa-reference/1',
  revision,
  source_sha256: hashes,
  mesh_attribution: {
    title: 'basemash_female_facetypeC',
    author: 'HyeonE',
    source: 'https://sketchfab.com/3d-models/basemash-female-facetypec-1d2ccc938e2445098d4077130d7ef8d3',
    license: 'https://creativecommons.org/licenses/by/4.0/',
    changes: 'Tawawa torso processing and Astrally displacement bake',
  },
  node: process.version,
  platform: process.platform,
  architecture: process.arch,
  preset,
  frames,
  fps: 60,
  solver_hz: 720,
  first_sample_seconds: 1 / 60,
  unit: 'm',
  encoding: 'f64le',
  order: 'frame, vertex, xyz',
  vertices: clip.vertices,
  left_vertex_count: clip.leftCount,
  minimum_patch_volume_m3: clip.minimumVolume,
  max_displacement_m: clip.maxDisplacement,
  bytes: clip.bytes.length,
  sha256: sha256(clip.bytes),
  exact_reopens: replayNs.length,
  solve_ns: solveNs,
  warm_file_replay_ns: replayNs,
}));

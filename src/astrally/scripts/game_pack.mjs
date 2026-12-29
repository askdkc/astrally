// Lossless meshopt packing of the single static mesh exported by the Blender worker.
import {createRequire} from 'node:module';
import {readFile} from 'node:fs/promises';
import {join} from 'node:path';
import {createHash} from 'node:crypto';
import assert from 'node:assert/strict';

const [tools, work] = process.argv.slice(2);
const load = createRequire(join(tools, 'package.json'));
const {NodeIO, VERSION} = load('@gltf-transform/core');
const {ALL_EXTENSIONS, EXTMeshoptCompression} = load('@gltf-transform/extensions');
const {MeshoptEncoder, MeshoptDecoder} = await import(load.resolve('meshoptimizer'));
await Promise.all([MeshoptEncoder.ready, MeshoptDecoder.ready]);
const io = new NodeIO().registerExtensions(ALL_EXTENSIONS).registerDependencies({
  'meshopt.encoder': MeshoptEncoder, 'meshopt.decoder': MeshoptDecoder,
});
const hash = data => createHash('sha256').update(data).digest('hex');

function measure(document) {
  const root = document.getRoot();
  assert.equal(root.listMeshes().length, 1);
  const mesh = root.listMeshes()[0];
  const nodes = root.listNodes().filter(node => node.getMesh());
  assert.equal(nodes.length, 1);
  const materials = root.listMaterials();
  let triangles = 0;
  const primitives = mesh.listPrimitives().map(p => {
    assert.equal(p.getMode(), 4);
    const attrs = {};
    for (const key of p.listSemantics()) {
      const a = p.getAttribute(key);
      attrs[key] = [a.getType(), a.getComponentType(), a.getNormalized(), hash(a.getArray())];
    }
    const n = p.getAttribute('POSITION').getCount();
    const indices = Uint32Array.from(p.getIndices().getArray());
    assert.equal(indices.length % 3, 0);
    // Meshopt may cycle a triangle's corners. Retain order and winding.
    for (let i = 0; i < indices.length; i += 3) {
      const a = indices[i], b = indices[i+1], c = indices[i+2];
      assert(Math.max(a,b,c) < n && a !== b && b !== c && c !== a);
      if (b < a && b < c) indices.set([b,c,a],i);
      if (c < a && c < b) indices.set([c,a,b],i);
    }
    triangles += indices.length / 3;
    return {attrs, indices:hash(indices), material:materials.indexOf(p.getMaterial())};
  });
  return {triangles, primitives, node:nodes[0].getName(), matrix:nodes[0].getWorldMatrix(),
          materials:materials.map(m=>m.getName()), images:root.listTextures().map(t=>hash(t.getImage()))};
}

const raw = await readFile(join(work,'raw.glb'));
const doc = await io.readBinary(raw);
const before = measure(doc);
doc.createExtension(EXTMeshoptCompression).setRequired(true);
const path = join(work,'asset.glb');
await io.write(path,doc);
const bytes = await readFile(path);
const json = JSON.parse(bytes.subarray(20,20+bytes.readUInt32LE(12)).toString());
assert(json.extensionsRequired.includes('EXT_meshopt_compression'));
assert(json.bufferViews.some(view=>view.extensions?.EXT_meshopt_compression));
const after = measure(await io.readBinary(bytes));
assert.deepEqual(after,before);
console.log(JSON.stringify({
  version: VERSION,
  codec: 'EXT_meshopt_compression',
  decoded: after,
  sha256: {'raw.glb': hash(raw), 'asset.glb': hash(bytes)},
}));

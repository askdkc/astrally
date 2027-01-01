const nVerts = META.nVerts;
const V0_REST = new Float64Array(b64ToF32(META.pos));
const V0 = new Float64Array(V0_REST);
const F = b64ToU16(META.idx);
const X = new Float64Array(V0);
const V = new Float64Array(nVerts * 3);
const RIB_P = META.ribParams;
const BREAST_BASE_VOL = META.breastBaseVol;


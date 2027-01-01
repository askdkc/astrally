function initPatch(p) {
  const inner = new Int32Array(p.inner);
  const nIn = inner.length;
  const inner3 = new Int32Array(nIn);
  for (let i = 0; i < nIn; i++) inner3[i] = inner[i] * 3;
  const g2l = new Int32Array(nVerts).fill(-1);
  for (let i = 0; i < nIn; i++) g2l[inner[i]] = i;
  const F_patch = new Int32Array(p.F_patch.flat());
  const edges = new Int32Array(p.edges.flat());
  const hinges = new Int32Array(p.hinges.flat());
  const lobes0 = new Float64Array(p.lobes0.flat());
  let meanArea0 = 0;
  for (let i = 0; i < nIn; i++) meanArea0 += p.area_in[i];
  meanArea0 /= Math.max(1, nIn);

  // Precomputed flat index arrays for hot loops (including *3 local offsets)
  const nFP = (F_patch.length / 3) | 0;
  const fA3 = new Int32Array(nFP), fB3 = new Int32Array(nFP), fC3 = new Int32Array(nFP);
  const fLa = new Int32Array(nFP), fLb = new Int32Array(nFP), fLc = new Int32Array(nFP);
  const fLa3 = new Int32Array(nFP), fLb3 = new Int32Array(nFP), fLc3 = new Int32Array(nFP);
  const triCr0 = new Float64Array(nFP);
  const triMap = new Map();
  for (let k = 0; k < nFP; k++) {
    const a = F_patch[k * 3], b = F_patch[k * 3 + 1], c = F_patch[k * 3 + 2];
    const a3 = a * 3, b3 = b * 3, c3 = c * 3;
    fA3[k] = a3; fB3[k] = b3; fC3[k] = c3;
    const e1x = V0[b3] - V0[a3], e1y = V0[b3 + 1] - V0[a3 + 1], e1z = V0[b3 + 2] - V0[a3 + 2];
    const e2x = V0[c3] - V0[a3], e2y = V0[c3 + 1] - V0[a3 + 1], e2z = V0[c3 + 2] - V0[a3 + 2];
    const cx = e1y * e2z - e1z * e2y, cy = e1z * e2x - e1x * e2z, cz = e1x * e2y - e1y * e2x;
    triCr0[k] = Math.sqrt(cx * cx + cy * cy + cz * cz);
    const la = g2l[a], lb = g2l[b], lc = g2l[c];
    fLa[k] = la; fLb[k] = lb; fLc[k] = lc;
    fLa3[k] = la >= 0 ? la * 3 : -1;
    fLb3[k] = lb >= 0 ? lb * 3 : -1;
    fLc3[k] = lc >= 0 ? lc * 3 : -1;
    const s0 = a < b ? (a < c ? a : c) : (b < c ? b : c);
    const s2 = a > b ? (a > c ? a : c) : (b > c ? b : c);
    const s1 = a + b + c - s0 - s2;
    triMap.set((s0 * 2048 + s1) * 2048 + s2, k);
  }
  const triParity = (triIdx, p0, p1, p2) => {
    const a = F_patch[triIdx * 3], b = F_patch[triIdx * 3 + 1], c = F_patch[triIdx * 3 + 2];
    if ((p0 === a && p1 === b && p2 === c) || (p0 === b && p1 === c && p2 === a) || (p0 === c && p1 === a && p2 === b)) return 1;
    return -1;
  };
  const lookupTri = (p0, p1, p2) => {
    const s0 = p0 < p1 ? (p0 < p2 ? p0 : p2) : (p1 < p2 ? p1 : p2);
    const s2 = p0 > p1 ? (p0 > p2 ? p0 : p2) : (p1 > p2 ? p1 : p2);
    const s1 = p0 + p1 + p2 - s0 - s2;
    const t = triMap.get((s0 * 2048 + s1) * 2048 + s2);
    return t === undefined ? -1 : t;
  };

  const nE = edges.length >> 1;
  const eU3 = new Int32Array(nE), eV3 = new Int32Array(nE);
  const eLu = new Int32Array(nE), eLv = new Int32Array(nE);
  const eLu3 = new Int32Array(nE), eLv3 = new Int32Array(nE);
  const inEList = [];
  for (let k = 0; k < nE; k++) {
    const u = edges[k * 2], v = edges[k * 2 + 1];
    eU3[k] = u * 3; eV3[k] = v * 3;
    const lu = g2l[u], lv = g2l[v];
    eLu[k] = lu; eLv[k] = lv;
    eLu3[k] = lu >= 0 ? lu * 3 : -1;
    eLv3[k] = lv >= 0 ? lv * 3 : -1;
    if (lu >= 0 && lv >= 0) inEList.push(u * 3, v * 3, lu, lv);
  }
  const nInE = inEList.length >> 2;
  const inEU3 = new Int32Array(nInE), inEV3 = new Int32Array(nInE);
  const inELu = new Int32Array(nInE), inELv = new Int32Array(nInE);
  const inELu3 = new Int32Array(nInE), inELv3 = new Int32Array(nInE);
  for (let k = 0; k < nInE; k++) {
    inEU3[k] = inEList[k * 4]; inEV3[k] = inEList[k * 4 + 1];
    inELu[k] = inEList[k * 4 + 2]; inELv[k] = inEList[k * 4 + 3];
    inELu3[k] = inELu[k] * 3; inELv3[k] = inELv[k] * 3;
  }

  const nH = hinges.length >> 2;
  const hU3 = new Int32Array(nH), hV3 = new Int32Array(nH), hO03 = new Int32Array(nH), hO13 = new Int32Array(nH);
  const hLu = new Int32Array(nH), hLv = new Int32Array(nH), hLo0 = new Int32Array(nH), hLo1 = new Int32Array(nH);
  const hLu3 = new Int32Array(nH), hLv3 = new Int32Array(nH), hLo03 = new Int32Array(nH), hLo13 = new Int32Array(nH);
  const hTri0 = new Int32Array(nH), hTri1 = new Int32Array(nH);
  const hS0 = new Int8Array(nH), hS1 = new Int8Array(nH);
  const dot0 = new Float64Array(nH);
  const dot0Cap = new Float64Array(nH);
  const minDotArr = new Float64Array(nH);
  const imfBendMul = new Float64Array(nH);
  const hOppL0 = new Float64Array(nH);
  const hOppRatio = new Float64Array(nH);
  for (let hi = 0; hi < hinges.length; hi += 4) {
    const idx = hi >> 2;
    const hu = hinges[hi], hv = hinges[hi + 1], ho0 = hinges[hi + 2], ho1 = hinges[hi + 3];
    const u3 = hu * 3, v3 = hv * 3, o03 = ho0 * 3, o13 = ho1 * 3;
    hU3[idx] = u3; hV3[idx] = v3; hO03[idx] = o03; hO13[idx] = o13;
    const lu = g2l[hu], lv = g2l[hv], lo0 = g2l[ho0], lo1 = g2l[ho1];
    hLu[idx] = lu; hLv[idx] = lv; hLo0[idx] = lo0; hLo1[idx] = lo1;
    hLu3[idx] = lu >= 0 ? lu * 3 : -1;
    hLv3[idx] = lv >= 0 ? lv * 3 : -1;
    hLo03[idx] = lo0 >= 0 ? lo0 * 3 : -1;
    hLo13[idx] = lo1 >= 0 ? lo1 * 3 : -1;
    const t0 = lookupTri(hu, hv, ho0);
    const t1 = lookupTri(hu, ho1, hv);
    hTri0[idx] = t0; hTri1[idx] = t1;
    hS0[idx] = t0 >= 0 ? triParity(t0, hu, hv, ho0) : 1;
    hS1[idx] = t1 >= 0 ? triParity(t1, hu, ho1, hv) : 1;

    const ex = V0[v3] - V0[u3], ey = V0[v3 + 1] - V0[u3 + 1], ez = V0[v3 + 2] - V0[u3 + 2];
    const a0x = V0[o03] - V0[u3], a0y = V0[o03 + 1] - V0[u3 + 1], a0z = V0[o03 + 2] - V0[u3 + 2];
    const a1x = V0[o13] - V0[u3], a1y = V0[o13 + 1] - V0[u3 + 1], a1z = V0[o13 + 2] - V0[u3 + 2];
    const c0x = ey * a0z - ez * a0y, c0y = ez * a0x - ex * a0z, c0z = ex * a0y - ey * a0x;
    const c1x = a1y * ez - a1z * ey, c1y = a1z * ex - a1x * ez, c1z = a1x * ey - a1y * ex;
    const l0 = Math.sqrt(c0x * c0x + c0y * c0y + c0z * c0z) || 1e-12;
    const l1 = Math.sqrt(c1x * c1x + c1y * c1y + c1z * c1z) || 1e-12;
    const d0h = clamp((c0x * c1x + c0y * c1y + c0z * c1z) / (l0 * l1), -1, 1);
    dot0[idx] = d0h;
    dot0Cap[idx] = Math.min(0.88, d0h);
    hOppL0[idx] = Math.hypot(V0[o03] - V0[o13], V0[o03 + 1] - V0[o13 + 1], V0[o03 + 2] - V0[o13 + 2]);
    const isImf = 0.5 * (V0[u3 + 1] + V0[v3 + 1]) < -0.018;
    const isMedial = 0.5 * (Math.abs(V0[u3]) + Math.abs(V0[v3])) < 0.044;
    imfBendMul[idx] = isImf ? 0.10 : isMedial ? 0.14 : 1.0;
    if (isImf) {
      minDotArr[idx] = -0.64;
      hOppRatio[idx] = 0.48;
    } else if (isMedial) {
      minDotArr[idx] = -0.60;
      hOppRatio[idx] = 0.48;
    } else {
      const restAng = Math.acos(d0h);
      const maxAng = Math.min(1.98, Math.max(0.88, restAng + 0.45));
      minDotArr[idx] = Math.cos(maxAng);
      hOppRatio[idx] = 0.56;
    }
  }
  // Intra-patch 1-ring adjacency bitset & rest distance matrix for zero-allocation self-collision
  const scWords = (nIn + 31) >> 5;
  const scAdj1 = new Uint32Array(nIn * scWords);
  for (let i = 0; i < nIn; i++) scAdj1[i * scWords + (i >> 5)] |= (1 << (i & 31));
  for (let k = 0; k < nFP; k++) {
    const la = fLa[k], lb = fLb[k], lc = fLc[k];
    if (la >= 0 && lb >= 0) { scAdj1[la * scWords + (lb >> 5)] |= (1 << (lb & 31)); scAdj1[lb * scWords + (la >> 5)] |= (1 << (la & 31)); }
    if (lb >= 0 && lc >= 0) { scAdj1[lb * scWords + (lc >> 5)] |= (1 << (lc & 31)); scAdj1[lc * scWords + (lb >> 5)] |= (1 << (lb & 31)); }
    if (lc >= 0 && la >= 0) { scAdj1[lc * scWords + (la >> 5)] |= (1 << (la & 31)); scAdj1[la * scWords + (lc >> 5)] |= (1 << (lc & 31)); }
  }
  const scRestD0 = new Float32Array(nIn * nIn);
  for (let i = 0; i < nIn; i++) {
    const vi = inner3[i];
    const xi = V0[vi], yi = V0[vi + 1], zi = V0[vi + 2];
    for (let j = i + 1; j < nIn; j++) {
      const vj = inner3[j];
      const d = Math.hypot(xi - V0[vj], yi - V0[vj + 1], zi - V0[vj + 2]);
      scRestD0[i * nIn + j] = d;
      scRestD0[j * nIn + i] = d;
    }
  }
  const scOrder = new Int32Array(nIn);
  for (let i = 0; i < nIn; i++) scOrder[i] = i;
  const wIn = new Float64Array(p.w_in);
  const wIn15 = new Float64Array(nIn);
  const kCollar = new Float64Array(p.k_collar);
  const wNipple = new Float64Array(p.w_nipple);
  const nippleIdxList = [], collarIdxList = [];
  const ribClear = new Float64Array(nIn);
  const imfV = new Uint8Array(nIn);
  for (let i = 0; i < nIn; i++) {
    wIn15[i] = wIn[i] * Math.sqrt(wIn[i]);
    if (wNipple[i] > 1e-4) nippleIdxList.push(i);
    const vi = inner3[i];
    const x = V0[vi], y = V0[vi + 1], z = V0[vi + 2];
    if (Math.abs(x) < 0.045) kCollar[i] *= 0.25;
    if (kCollar[i] > 1e-4) collarIdxList.push(i);
    imfV[i] = (y < -0.022 || Math.abs(x) < 0.042) ? 1 : 0;
    const Rx = Math.max(0.05, RIB_P[0] + RIB_P[1] * y);
    const Rz = Math.max(0.04, RIB_P[2] + RIB_P[3] * y);
    const Zc = RIB_P[4] + RIB_P[5] * y;
    const ux = x / Rx, uz = (z - Zc) / Rz, r = Math.sqrt(ux * ux + uz * uz) || 1e-12;
    const gx = ux / (Rx * r), gz = uz / (Rz * r);
    const gy = -(ux * ux * RIB_P[1] / Rx + uz * uz * RIB_P[3] / Rz + uz * RIB_P[5] / Rz) / r;
    const d0 = (r - 1.0) / (Math.sqrt(gx * gx + gy * gy + gz * gz) || 1e-12);
    ribClear[i] = Math.min(0.002, d0 - 0.0005);
  }
  const massSkinArr = new Float64Array(p.mass_skin);
  let sumM0 = 0, sumMW0 = 0;
  for (let i = 0; i < nIn; i++) { sumM0 += massSkinArr[i]; sumMW0 += massSkinArr[i] * wIn[i]; }
  const invAvgW = sumMW0 > 1e-8 ? (sumM0 / sumMW0) : 1.0;
  const cMEffConst = new Float64Array(nIn);
  return {
    side: p.side, apexIdx: p.apex_idx, inner, inner3, nIn, g2l, F_patch,
    nFP, fA3, fB3, fC3, fLa, fLb, fLc, fLa3, fLb3, fLc3,
    nE, eU3, eV3, eLu, eLv, eLu3, eLv3, nInE, inEU3, inEV3, inELu, inELv, inELu3, inELv3,
    nH, hU3, hV3, hO03, hO13, hLu, hLv, hLo0, hLo1, hLu3, hLv3, hLo03, hLo13,
    hTri0, hTri1, hS0, hS1,
    nippleIdx: new Int32Array(nippleIdxList),
    collarIdx: new Int32Array(collarIdxList),
    wIn, wIn15, kCollar,
    wEdge: new Float64Array(p.w_edge),
    edges, L0: new Float64Array(p.L0), hinges, dot0, dot0Cap, minDotArr, imfBendMul, ribClear, imfV,
    vol0: p.vol0, massSkin: massSkinArr, meanArea0, _invAvgW: invAvgW,
    G_base0: new Float64Array(p.G_base),
    G_base: new Float64Array(p.G_base),
    lobes0Rest: new Float64Array(lobes0),
    lobes0, lp: new Float64Array(lobes0), lvel: new Float64Array(6 * 3),
    lobeMass: new Float64Array(p.lobe_mass), lobeRadius: new Float64Array(p.lobe_radius),
    ductEdges: new Int32Array(p.duct_edges.flat()), L0_ducts: new Float64Array(p.L0_ducts),
    nl1: new Int32Array(p.nl1), nl2: new Int32Array(p.nl2),
    L0_c1: new Float64Array(p.L0_c1), L0_c2: new Float64Array(p.L0_c2),
    cutOrder: new Float64Array(p.cut_order),
    wNipple, L0_nipple: new Float64Array(p.L0_nipple),
    H0_in: new Float64Array(p.H0_in), lastVol: p.vol0,
    bufGrav: new Float64Array(nIn * 3), bufAreaN: new Float64Array(nIn * 3),
    bufFI: new Float64Array(nIn * 3),
    bufKDiag: new Float64Array(nIn), bufCDiag: new Float64Array(nIn),
    bufFL: new Float64Array(6 * 3), bufKL: new Float64Array(6), bufCL: new Float64Array(6),
    bufMEff: cMEffConst, bufXPrev: new Float64Array(nIn * 3),
    bufDvAcc: new Float64Array(nIn * 3), bufDXf: new Float64Array(nIn * 3), bufGradV: new Float64Array(nIn * 3),
    _rodDX: new Float64Array(nIn * 3), _rodHit: new Int32Array(nIn),
    _foldHit: new Int32Array(nIn),
    hOppL0, hOppRatio, _cHingeMinOpp: new Float64Array(nH),
    _scWords: scWords, _scAdj1: scAdj1, _scRestD0: scRestD0, _scOrder: scOrder,
    _scDX: new Float64Array(nIn * 3), _scHit: new Int32Array(nIn),
    _scTriMask: new Uint8Array(nIn), _scTriSev: new Float64Array(nIn), _scLapDeg: new Int32Array(nIn),
    _triOrder: Int32Array.from({ length: nFP }, (_, i) => i),
    _triMinX: new Float64Array(nFP), _triMaxX: new Float64Array(nFP),
    _triMinY: new Float64Array(nFP), _triMaxY: new Float64Array(nFP),
    _triMinZ: new Float64Array(nFP), _triMaxZ: new Float64Array(nFP),
    _scEdgeScale: 1.0,
    bufTriNx: new Float64Array(nFP), bufTriNy: new Float64Array(nFP), bufTriNz: new Float64Array(nFP),
    bufTriInvL: new Float64Array(nFP), triCr0,
    _activeFoldH: new Int32Array(nH),
    _activeDegenT: new Int32Array(nFP),
    _cTriMinCr2: new Float64Array(nFP),
    _contactFlag: new Uint8Array(nIn),
    // Per-parameter cached arrays (recomputed only when cooperStretch/cooperCut/sizeScale/firmness changes)
    _pStretch: -1, _pCut: -1, _pSize: -1, _pFirm: -1,
    _cAlive: new Float64Array(nIn), _cL1_0: new Float64Array(nIn), _cL1Rest: new Float64Array(nIn),
    _cL2Rest: new Float64Array(nIn), _cLmax: new Float64Array(nIn), _cGelF: new Float64Array(nIn),
    _cCurvMem: new Float64Array(nIn), _cH0eff: new Float64Array(nIn),
    _cInvMGrav: new Float64Array(nIn), _cMEffConst: cMEffConst,
    _cInvMEff: new Float64Array(nIn), _cInvMVol: new Float64Array(nIn), _cInvMContact: new Float64Array(nIn),
    _cLrEdge: new Float64Array(nE), _cInvLrEdge: new Float64Array(nE),
    _cEdgeMinL2: new Float64Array(nE), _cEdgeMaxL2: new Float64Array(nE),
    _cEdgeMinL: new Float64Array(nE), _cEdgeMaxL: new Float64Array(nE),
    _cVelLapW: new Float64Array(nInE),
    _cLobeMass: new Float64Array(6), _cLobeRad: new Float64Array(6),
    _sLin: 1, _sGland: 1, _sGland3: 1, _sNipDuct: 1, _hydroScale: 1, _gravScale: 1, _cCollarMul: 1,
    _volTarget: p.vol0, _volTargetEff: p.vol0, _stFactor: 1, _sLin15: 1, _gammaPos: 0, _gammaConc: 0,
    _toeStrain: 0.34, _maxPocket: 0.05
  };
}

const patchL = initPatch(META.patchL);
const patchR = initPatch(META.patchR);


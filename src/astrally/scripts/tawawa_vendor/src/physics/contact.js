// Bilateral Left <-> Right Breast Contact & Momentum Transfer (No Midline Wall!)
// =====================================================================
function makeContactScratch(p) {
  const nT = p.nFP;
  const actList = [];
  for (let t = 0; t < nT; t++) {
    const la = p.fLa[t], lb = p.fLb[t], lc = p.fLc[t];
    const wa = la >= 0 ? p.wIn[la] : 0;
    const wb = lb >= 0 ? p.wIn[lb] : 0;
    const wc = lc >= 0 ? p.wIn[lc] : 0;
    if (wa > 0.12 || wb > 0.12 || wc > 0.12) actList.push(t);
  }
  const mA = actList.length;
  return {
    actList: new Int32Array(actList),
    nCand: 0,
    candTri: new Int32Array(mA),
    nx: new Float64Array(mA), ny: new Float64Array(mA), nz: new Float64Array(mA),
    planeD: new Float64Array(mA),
    minX: new Float64Array(mA), maxX: new Float64Array(mA),
    minY: new Float64Array(mA), maxY: new Float64Array(mA),
    minZ: new Float64Array(mA), maxZ: new Float64Array(mA),
    cMinY: 1e9, cMaxY: -1e9, cMinZ: 1e9, cMaxZ: -1e9,
    hitVerts: new Int32Array(p.nIn),
    nHits: 0,
    cNormX: 0, cNormY: 0, cNormZ: 0, cAreaW: 0, cPushW: 0
  };
}
const cScratchL = makeContactScratch(patchL);
const cScratchR = makeContactScratch(patchR);
const cpOut = new Float64Array(6); // qx, qy, qz, u, v, w

function closestPtOnTri(px, py, pz, ax, ay, az, bx, by, bz, cx, cy, cz) {
  const abx = bx-ax, aby = by-ay, abz = bz-az;
  const acx = cx-ax, acy = cy-ay, acz = cz-az;
  const apx = px-ax, apy = py-ay, apz = pz-az;
  const d1 = abx*apx + aby*apy + abz*apz;
  const d2 = acx*apx + acy*apy + acz*apz;
  if (d1 <= 0 && d2 <= 0) { cpOut[0]=ax; cpOut[1]=ay; cpOut[2]=az; cpOut[3]=1; cpOut[4]=0; cpOut[5]=0; return; }
  const bpx = px-bx, bpy = py-by, bpz = pz-bz;
  const d3 = abx*bpx + aby*bpy + abz*bpz;
  const d4 = acx*bpx + acy*bpy + acz*bpz;
  if (d3 >= 0 && d4 <= d3) { cpOut[0]=bx; cpOut[1]=by; cpOut[2]=bz; cpOut[3]=0; cpOut[4]=1; cpOut[5]=0; return; }
  const vc = d1*d4 - d3*d2;
  if (vc <= 0 && d1 >= 0 && d3 <= 0) {
    const v = d1 / (d1 - d3);
    cpOut[0]=ax+v*abx; cpOut[1]=ay+v*aby; cpOut[2]=az+v*abz; cpOut[3]=1-v; cpOut[4]=v; cpOut[5]=0; return;
  }
  const cpx = px-cx, cpy = py-cy, cpz = pz-cz;
  const d5 = abx*cpx + aby*cpy + abz*cpz;
  const d6 = acx*cpx + acy*cpy + acz*cpz;
  if (d6 >= 0 && d5 <= d6) { cpOut[0]=cx; cpOut[1]=cy; cpOut[2]=cz; cpOut[3]=0; cpOut[4]=0; cpOut[5]=1; return; }
  const vb = d5*d2 - d1*d6;
  if (vb <= 0 && d2 >= 0 && d6 <= 0) {
    const w = d2 / (d2 - d6);
    cpOut[0]=ax+w*acx; cpOut[1]=ay+w*acy; cpOut[2]=az+w*acz; cpOut[3]=1-w; cpOut[4]=0; cpOut[5]=w; return;
  }
  const va = d3*d6 - d5*d4;
  if (va <= 0 && (d4 - d3) >= 0 && (d5 - d6) >= 0) {
    const w = (d4 - d3) / ((d4 - d3) + (d5 - d6));
    cpOut[0]=bx+w*(cx-bx); cpOut[1]=by+w*(cy-by); cpOut[2]=bz+w*(cz-bz); cpOut[3]=0; cpOut[4]=1-w; cpOut[5]=w; return;
  }
  const denom = 1.0 / (va + vb + vc);
  const v = vb * denom, w = vc * denom, u = 1.0 - v - w;
  cpOut[0]=ax+v*abx+w*acx; cpOut[1]=ay+v*aby+w*acy; cpOut[2]=az+v*abz+w*acz;
  cpOut[3]=u; cpOut[4]=v; cpOut[5]=w;
}

function clampVel3(idx) {
  const vx = V[idx], vy = V[idx + 1], vz = V[idx + 2];
  const vm2 = vx * vx + vy * vy + vz * vz;
  if (vm2 > 9.0) { const s = 3.0 / Math.sqrt(vm2); V[idx] = vx * s; V[idx + 1] = vy * s; V[idx + 2] = vz * s; }
}

function resolveOneSideContact(pA, pB, sB, selfBoundX, oppBoundX, clear, doVel, reuseCands, invH) {
  const sideA = pA.side; // -1 for L, +1 for R
  const fA3B = pB.fA3, fB3B = pB.fB3, fC3B = pB.fC3;
  const fLaB = pB.fLa, fLbB = pB.fLb, fLcB = pB.fLc;
  const candTri = sB.candTri;
  const nxArr = sB.nx, nyArr = sB.ny, nzArr = sB.nz, planeDArr = sB.planeD;
  const minXArr = sB.minX, maxXArr = sB.maxX, minYArr = sB.minY, maxYArr = sB.maxY, minZArr = sB.minZ, maxZArr = sB.maxZ;
  let nCand = sB.nCand;

  if (!reuseCands) {
    sB.cNormX = 0; sB.cNormY = 0; sB.cNormZ = 0; sB.cAreaW = 0; sB.cPushW = 0;
    const actList = sB.actList, nAct = actList.length;
    nCand = 0;
    let cMinY = 1e9, cMaxY = -1e9, cMinZ = 1e9, cMaxZ = -1e9;
    // Pack candidate triangles densely into sequential arrays for L1-cache streaming
    for (let ai = 0; ai < nAct; ai++) {
      const t = actList[ai];
      const ia = fA3B[t], ib = fB3B[t], ic = fC3B[t];
      const ax = X[ia], bx = X[ib], cx = X[ic];
      const mnX = ax < bx ? (ax < cx ? ax : cx) : (bx < cx ? bx : cx);
      const mxX = ax > bx ? (ax > cx ? ax : cx) : (bx > cx ? bx : cx);
      if (sideA < 0 ? (mnX > selfBoundX + 0.018) : (mxX < selfBoundX - 0.018)) continue;
      const ay = X[ia + 1], az = X[ia + 2];
      const by = X[ib + 1], bz = X[ib + 2];
      const cy = X[ic + 1], cz = X[ic + 2];
      const ux = bx - ax, uy = by - ay, uz = bz - az, vx = cx - ax, vy = cy - ay, vz = cz - az;
      const crx = uy * vz - uz * vy, cry = uz * vx - ux * vz, crz = ux * vy - uy * vx;
      const cr2 = crx * crx + cry * cry + crz * crz;
      if (cr2 < 1e-13) continue;
      const invNl = 1.0 / Math.sqrt(cr2);
      const nx = crx * invNl, ny = cry * invNl, nz = crz * invNl;
      if (nx * sideA < -0.15) continue;
      const mnY = ay < by ? (ay < cy ? ay : cy) : (by < cy ? by : cy);
      const mxY = ay > by ? (ay > cy ? ay : cy) : (by > cy ? by : cy);
      const mnZ = az < bz ? (az < cz ? az : cz) : (bz < cz ? bz : cz);
      const mxZ = az > bz ? (az > cz ? az : cz) : (bz > cz ? bz : cz);
      if (mnY < cMinY) cMinY = mnY; if (mxY > cMaxY) cMaxY = mxY;
      if (mnZ < cMinZ) cMinZ = mnZ; if (mxZ > cMaxZ) cMaxZ = mxZ;
      candTri[nCand] = t;
      nxArr[nCand] = nx; nyArr[nCand] = ny; nzArr[nCand] = nz;
      planeDArr[nCand] = nx * ax + ny * ay + nz * az;
      minXArr[nCand] = mnX; maxXArr[nCand] = mxX;
      minYArr[nCand] = mnY; maxYArr[nCand] = mxY;
      minZArr[nCand] = mnZ; maxZArr[nCand] = mxZ;
      nCand++;
    }
    sB.nCand = nCand;
    sB.cMinY = cMinY; sB.cMaxY = cMaxY; sB.cMinZ = cMinZ; sB.cMaxZ = cMaxZ;
  }
  if (nCand === 0) { if (!reuseCands) sB.nHits = 0; return false; }

  let anyHit = false;
  const inner3A = pA.inner3, wInA = pA.wIn, invMA = pA._cInvMContact;
  const invMB = pB._cInvMContact;
  const hitVerts = sB.hitVerts;
  const softClear = 0.008; // 8 mm subcutaneous fat cushion onset for smooth momentum transfer
  const invSoftSpan = 1.0 / (softClear - clear);
  const padYZ = 0.018, padX = 0.030;
  const slabMinY = sB.cMinY - padYZ, slabMaxY = sB.cMaxY + padYZ;
  const slabMinZ = sB.cMinZ - padYZ, slabMaxZ = sB.cMaxZ + padYZ;
  const count = reuseCands ? sB.nHits : pA.nIn;
  let newHits = 0;
  let cNormX = 0, cNormY = 0, cNormZ = 0, cAreaW = 0, cPushW = 0;

  for (let idx = 0; idx < count; idx++) {
    const li = reuseCands ? hitVerts[idx] : idx;
    if (!reuseCands && wInA[li] < 0.08) continue;
    const vi = inner3A[li];
    const px = X[vi], py = X[vi + 1], pz = X[vi + 2];
    if (!reuseCands) {
      if (sideA < 0 ? (px < oppBoundX - 0.018) : (px > oppBoundX + 0.018)) continue;
      if (py < slabMinY || py > slabMaxY || pz < slabMinZ || pz > slabMaxZ) continue;
    }

    let bestCi = -1, bestD2 = 0.030 * 0.030;
    let bqx = 0, bqy = 0, bqz = 0, bu = 0, bv = 0, bw = 0;
    for (let ci = 0; ci < nCand; ci++) {
      if (py < minYArr[ci] - padYZ || py > maxYArr[ci] + padYZ) continue;
      if (pz < minZArr[ci] - padYZ || pz > maxZArr[ci] + padYZ) continue;
      if (px < minXArr[ci] - padX  || px > maxXArr[ci] + padX)  continue;
      const pd = px * nxArr[ci] + py * nyArr[ci] + pz * nzArr[ci] - planeDArr[ci];
      if (pd * pd >= bestD2) continue;
      const dxB = px < minXArr[ci] ? (minXArr[ci] - px) : (px > maxXArr[ci] ? (px - maxXArr[ci]) : 0);
      const dyB = py < minYArr[ci] ? (minYArr[ci] - py) : (py > maxYArr[ci] ? (py - maxYArr[ci]) : 0);
      const dzB = pz < minZArr[ci] ? (minZArr[ci] - pz) : (pz > maxZArr[ci] ? (pz - maxZArr[ci]) : 0);
      if (dxB * dxB + dyB * dyB + dzB * dzB >= bestD2) continue;

      const t = candTri[ci];
      const ia = fA3B[t], ib = fB3B[t], ic = fC3B[t];
      closestPtOnTri(px, py, pz, X[ia], X[ia + 1], X[ia + 2], X[ib], X[ib + 1], X[ib + 2], X[ic], X[ic + 1], X[ic + 2]);
      const dx = px - cpOut[0], dy = py - cpOut[1], dz = pz - cpOut[2];
      const d2 = dx * dx + dy * dy + dz * dz;
      if (d2 < bestD2) {
        bestD2 = d2; bestCi = ci;
        bqx = cpOut[0]; bqy = cpOut[1]; bqz = cpOut[2];
        bu = cpOut[3]; bv = cpOut[4]; bw = cpOut[5];
      }
    }
    if (bestCi < 0) continue;

    const nx = nxArr[bestCi], ny = nyArr[bestCi], nz = nzArr[bestCi];
    const d = (px - bqx) * nx + (py - bqy) * ny + (pz - bqz) * nz;
    if (d >= softClear || d <= -0.045) continue;
    const tang2 = bestD2 - d * d;
    if (tang2 > 0.018 * 0.018) continue;

    const wp = invMA[li];
    const bestT = candTri[bestCi];
    const la = fLaB[bestT], lb = fLbB[bestT], lc = fLcB[bestT];
    const wa = la >= 0 ? invMB[la] : 0;
    const wb = lb >= 0 ? invMB[lb] : 0;
    const wc = lc >= 0 ? invMB[lc] : 0;
    const wTot = wp + bu * bu * wa + bv * bv * wb + bw * bw * wc;
    if (wTot < 1e-12) continue;

    const ia3 = fA3B[bestT], ib3 = fB3B[bestT], ic3 = fC3B[bestT];
    const isHard = d < clear;
    const sSoft = isHard ? 1.0 : (softClear - d) * invSoftSpan;
    if (doVel) {
      const cw = sSoft * wInA[li];
      cNormX += nx * cw; cNormY += ny * cw; cNormZ += nz * cw;
      cAreaW += cw;
    }

    if (isHard) {
      if (!reuseCands) hitVerts[newHits++] = li;
      anyHit = true;
      const pen = clear - d;
      const effPen = pen < 0.0055 ? pen : 0.0055;
      const lam = (0.50 * effPen) / wTot;
      X[vi]     += lam * wp * nx;
      X[vi + 1] += lam * wp * ny;
      X[vi + 2] += lam * wp * nz;
      if (la >= 0) { const s = lam * bu * wa; X[ia3] -= s * nx; X[ia3 + 1] -= s * ny; X[ia3 + 2] -= s * nz; }
      if (lb >= 0) { const s = lam * bv * wb; X[ib3] -= s * nx; X[ib3 + 1] -= s * ny; X[ib3 + 2] -= s * nz; }
      if (lc >= 0) { const s = lam * bw * wc; X[ic3] -= s * nx; X[ic3 + 1] -= s * ny; X[ic3 + 2] -= s * nz; }
      if (doVel) cPushW += effPen * wInA[li];
    }

    if (doVel) {
      const vqx = bu * V[ia3] + bv * V[ib3] + bw * V[ic3];
      const vqy = bu * V[ia3 + 1] + bv * V[ib3 + 1] + bw * V[ic3 + 1];
      const vqz = bu * V[ia3 + 2] + bv * V[ib3 + 2] + bw * V[ic3 + 2];
      const rvx = V[vi] - vqx, rvy = V[vi + 1] - vqy, rvz = V[vi + 2] - vqz;
      const vn = rvx * nx + rvy * ny + rvz * nz;
      if (vn < 0) {
        const jn = -(1.08 * vn * sSoft) / wTot;
        V[vi] += jn * wp * nx; V[vi + 1] += jn * wp * ny; V[vi + 2] += jn * wp * nz;
        if (la >= 0) { const s = jn * bu * wa; V[ia3] -= s * nx; V[ia3 + 1] -= s * ny; V[ia3 + 2] -= s * nz; }
        if (lb >= 0) { const s = jn * bv * wb; V[ib3] -= s * nx; V[ib3 + 1] -= s * ny; V[ib3 + 2] -= s * nz; }
        if (lc >= 0) { const s = jn * bw * wc; V[ic3] -= s * nx; V[ic3 + 1] -= s * ny; V[ic3 + 2] -= s * nz; }
        if (isHard) {
          const vtx = rvx - vn * nx, vty = rvy - vn * ny, vtz = rvz - vn * nz;
          const jt = -0.14 / wTot;
          V[vi] += jt * wp * vtx; V[vi + 1] += jt * wp * vty; V[vi + 2] += jt * wp * vtz;
          if (la >= 0) { const s = jt * bu * wa; V[ia3] -= s * vtx; V[ia3 + 1] -= s * vty; V[ia3 + 2] -= s * vtz; clampVel3(ia3); }
          if (lb >= 0) { const s = jt * bv * wb; V[ib3] -= s * vtx; V[ib3 + 1] -= s * vty; V[ib3 + 2] -= s * vtz; clampVel3(ib3); }
          if (lc >= 0) { const s = jt * bw * wc; V[ic3] -= s * vtx; V[ic3 + 1] -= s * vty; V[ic3 + 2] -= s * vtz; clampVel3(ic3); }
        }
        clampVel3(vi);
      }
    }
  }
  if (!reuseCands) {
    sB.nHits = newHits;
    sB.cNormX = cNormX; sB.cNormY = cNormY; sB.cNormZ = cNormZ;
    sB.cAreaW = cAreaW; sB.cPushW = cPushW;
  }
  return anyHit;
}

const _bulkComL = new Float64Array(4); // vx, vy, vz, mTot
const _bulkComR = new Float64Array(4);
function computePatchBulkCOM(p, out4) {
  const nIn = p.nIn, inner3 = p.inner3, wIn = p.wIn, mEff = p._cMEffConst, cLobeMass = p._cLobeMass, lvel = p.lvel;
  let mTot = 0, px = 0, py = 0, pz = 0;
  for (let i = 0; i < nIn; i++) {
    const mw = mEff[i] * wIn[i], vi = inner3[i];
    mTot += mw; px += mw * V[vi]; py += mw * V[vi + 1]; pz += mw * V[vi + 2];
  }
  for (let li = 0; li < 6; li++) {
    const ml = cLobeMass[li], o = li * 3;
    mTot += ml; px += ml * lvel[o]; py += ml * lvel[o + 1]; pz += ml * lvel[o + 2];
  }
  const invM = 1.0 / Math.max(1e-6, mTot);
  out4[0] = px * invM; out4[1] = py * invM; out4[2] = pz * invM; out4[3] = mTot;
}

function addPatchBulkVel(p, dvx, dvy, dvz) {
  const nIn = p.nIn, inner3 = p.inner3, wIn = p.wIn, lvel = p.lvel;
  for (let i = 0; i < nIn; i++) {
    const vi = inner3[i], wi = wIn[i];
    V[vi] += dvx * wi; V[vi + 1] += dvy * wi; V[vi + 2] += dvz * wi;
  }
  for (let li = 0; li < 6; li++) {
    const o = li * 3;
    lvel[o] += dvx; lvel[o + 1] += dvy; lvel[o + 2] += dvz;
  }
}

function resolveBreastContact(pL, pR, sizeScale, h, glassPlane = null, sideGlass = null, rod = null) {
  const invH = 1.0 / h;
  // 1. Bilateral mammary lobe-to-lobe soft fat-envelope collision & momentum exchange
  const mLA = pL._cLobeMass, rLA = pL._cLobeRad;
  const mRA = pR._cLobeMass, rRA = pR._cLobeRad;
  const fatPad = 0.010 * Math.cbrt(sizeScale); // Subcutaneous fat thickness around medial lobes
  for (let i = 0; i < 6; i++) {
    const o1 = i * 3;
    const w1 = 1.0 / mLA[i];
    const r1 = rLA[i];
    for (let j = 0; j < 6; j++) {
      const o2 = j * 3;
      const dx = pL.lp[o1] - pR.lp[o2];
      const dy = pL.lp[o1 + 1] - pR.lp[o2 + 1];
      const dz = pL.lp[o1 + 2] - pR.lp[o2 + 2];
      const rHard = r1 + rRA[j] - 0.003;
      const rSoft = rHard + fatPad;
      const d2 = dx * dx + dy * dy + dz * dz;
      if (d2 < rSoft * rSoft) {
        const dist = Math.sqrt(d2);
        const nx = dist > 1e-6 ? dx / dist : -1.0;
        const ny = dist > 1e-6 ? dy / dist : 0.0;
        const nz = dist > 1e-6 ? dz / dist : 0.0;
        const w2 = 1.0 / mRA[j];
        if (dist < rHard) {
          const pen = Math.min(0.006, rHard - dist);
          const lam = (0.50 * pen) / (w1 + w2);
          pL.lp[o1] += lam * w1 * nx; pL.lp[o1 + 1] += lam * w1 * ny; pL.lp[o1 + 2] += lam * w1 * nz;
          pR.lp[o2] -= lam * w2 * nx; pR.lp[o2 + 1] -= lam * w2 * ny; pR.lp[o2 + 2] -= lam * w2 * nz;
        }
        const sSoft = dist < rHard ? 1.0 : (rSoft - dist) / fatPad;
        const vn = (pL.lvel[o1] - pR.lvel[o2]) * nx + (pL.lvel[o1 + 1] - pR.lvel[o2 + 1]) * ny + (pL.lvel[o1 + 2] - pR.lvel[o2 + 2]) * nz;
        if (vn < 0) {
          const imp = -(1.25 * vn * sSoft) / (w1 + w2);
          pL.lvel[o1] += imp * w1 * nx; pL.lvel[o1 + 1] += imp * w1 * ny; pL.lvel[o1 + 2] += imp * w1 * nz;
          pR.lvel[o2] -= imp * w2 * nx; pR.lvel[o2 + 1] -= imp * w2 * ny; pR.lvel[o2 + 2] -= imp * w2 * nz;
        }
      }
    }
  }

  // 2. Fast X-axis AABB early-out for skin meshes (with soft cushion margin)
  let maxXL = -1e9, minXR = 1e9;
  const inL = pL.inner3, inR = pR.inner3;
  for (let i = 0; i < pL.nIn; i++) { const x = X[inL[i]]; if (x > maxXL) maxXL = x; }
  for (let i = 0; i < pR.nIn; i++) { const x = X[inR[i]]; if (x < minXR) minXR = x; }
  const clear = 0.0004;
  if (maxXL + 0.012 < minXR) return;

  // 3. Symmetric 2-pass XPBD vertex-triangle bilateral contact + full-mass two-body momentum transfer
  let anyHit = false;
  if (resolveOneSideContact(pL, pR, cScratchR, maxXL, minXR, clear, true, false, invH)) anyHit = true;
  if (resolveOneSideContact(pR, pL, cScratchL, minXR, maxXL, clear, true, false, invH)) anyHit = true;

  // Full-mass action-reaction two-body collision across the cleavage contact plane:
  // transfers real bulk momentum (M_L <-> M_R) when breasts collide or press against each other!
  const totAreaW = cScratchR.cAreaW + cScratchL.cAreaW;
  if (totAreaW > 0.02) {
    // Average normal pointing from R -> L (outward from R, so L->R motion has vn < 0)
    let nx = cScratchR.cNormX - cScratchL.cNormX;
    let ny = cScratchR.cNormY - cScratchL.cNormY;
    let nz = cScratchR.cNormZ - cScratchL.cNormZ;
    const nLen = Math.sqrt(nx * nx + ny * ny + nz * nz);
    if (nLen > 1e-6) {
      nx /= nLen; ny /= nLen; nz /= nLen;
      computePatchBulkCOM(pL, _bulkComL);
      computePatchBulkCOM(pR, _bulkComR);
      const vn = (_bulkComL[0] - _bulkComR[0]) * nx + (_bulkComL[1] - _bulkComR[1]) * ny + (_bulkComL[2] - _bulkComR[2]) * nz;
      const wL = 1.0 / _bulkComL[3], wR = 1.0 / _bulkComR[3];
      const couple = Math.min(1.0, totAreaW * 0.45);
      // 1) Normal collision impulse (viscoelastic restitution e = 0.25 -> strictly dissipative, never explodes!)
      let jN = 0;
      if (vn < 0) jN = -(1.25 * vn * couple) / (wL + wR);
      // 2) Sustained compression push transfer (only while actively pressing together, zero static-hold energy injection)
      const pushW = cScratchR.cPushW + cScratchL.cPushW;
      if (pushW > 1e-5 && vn < -0.004) {
        const approachW = smoothstep(-0.004, -0.045, vn);
        const vPush = Math.min(0.08, pushW * 12.0) * approachW;
        jN += (vPush * 0.12) / (wL + wR);
      }
      if (jN > 1e-7) {
        const dvL = Math.min(0.35, jN * wL);
        const dvR = Math.min(0.35, jN * wR);
        addPatchBulkVel(pL,  dvL * nx,  dvL * ny,  dvL * nz);
        addPatchBulkVel(pR, -dvR * nx, -dvR * ny, -dvR * nz);
      }
      // 3) Subtle tangential shear drag along cleavage plane (vertical rub transfers slight Y energy too!)
      const rvx = _bulkComL[0] - _bulkComR[0], rvy = _bulkComL[1] - _bulkComR[1], rvz = _bulkComL[2] - _bulkComR[2];
      const vtx = rvx - vn * nx, vty = rvy - vn * ny, vtz = rvz - vn * nz;
      const kShear = 0.045 * couple / (wL + wR);
      addPatchBulkVel(pL, -kShear * wL * vtx, -kShear * wL * vty, -kShear * wL * vtz);
      addPatchBulkVel(pR,  kShear * wR * vtx,  kShear * wR * vty,  kShear * wR * vtz);
    }
  }

  if (anyHit) {
    if (cScratchL.nHits > 0) resolveOneSideContact(pR, pL, cScratchL, minXR, maxXL, clear, false, true, invH);
    if (cScratchR.nHits > 0) resolveOneSideContact(pL, pR, cScratchR, maxXL, minXR, clear, false, true, invH);
    const hasSG = sideGlass !== null && typeof sideGlass === 'object';
    const hasR = rod !== null;
    const patches = [pL, pR];
    for (let pi = 0; pi < 2; pi++) {
      const pp = patches[pi], inP = pp.inner3, rcP = pp.ribClear;
      if (hasR) patchRodSolidContact(pp, rod, false, null);
      for (let i = 0; i < pp.nIn; i++) {
        const vi = inP[i];
        if (hasSG && X[vi + 2] > 0.075) {
          const dSL = (X[vi] - sideGlass.lx) * sideGlass.lnx + (X[vi + 1] - sideGlass.ly) * sideGlass.lny + (X[vi + 2] - sideGlass.lz) * sideGlass.lnz;
          if (dSL > 0) { X[vi] -= dSL * sideGlass.lnx; X[vi + 1] -= dSL * sideGlass.lny; X[vi + 2] -= dSL * sideGlass.lnz; }
          const dSR = (X[vi] - sideGlass.rx) * sideGlass.rnx + (X[vi + 1] - sideGlass.ry) * sideGlass.rny + (X[vi + 2] - sideGlass.rz) * sideGlass.rnz;
          if (dSR > 0) { X[vi] -= dSR * sideGlass.rnx; X[vi + 1] -= dSR * sideGlass.rny; X[vi + 2] -= dSR * sideGlass.rnz; }
        }
        if (glassPlane !== null) {
          const dG = (X[vi] - glassPlane.px) * glassPlane.nx + (X[vi + 1] - glassPlane.py) * glassPlane.ny + (X[vi + 2] - glassPlane.pz) * glassPlane.nz;
          if (dG > 0) { X[vi] -= dG * glassPlane.nx; X[vi + 1] -= dG * glassPlane.ny; X[vi + 2] -= dG * glassPlane.nz; }
        }
        projectRibcage3D(X, vi, rcP[i], null);
      }
    }
  }
}

// =====================================================================

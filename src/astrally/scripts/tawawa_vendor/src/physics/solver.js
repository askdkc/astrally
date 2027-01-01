const vNrmBuf = new Float64Array(nVerts * 3);
const ngABuf = new Float64Array(nVerts * 3);

function ribcageDist3D(x, y, z) {
  const Rx = Math.max(0.05, RIB_P[0] + RIB_P[1] * y);
  const Rz = Math.max(0.04, RIB_P[2] + RIB_P[3] * y);
  const Zc = RIB_P[4] + RIB_P[5] * y;
  const ux = x / Rx, uz = (z - Zc) / Rz;
  const r = Math.sqrt(ux * ux + uz * uz) || 1e-12;
  const gx = ux / (Rx * r), gz = uz / (Rz * r);
  const gy = -(ux * ux * RIB_P[1] / Rx + uz * uz * RIB_P[3] / Rz + uz * RIB_P[5] / Rz) / r;
  const gn = Math.sqrt(gx * gx + gy * gy + gz * gz) || 1e-12;
  return (r - 1.0) / gn;
}

function projectRibcage3D(arr, idx3, minClear, velArr) {
  const x = arr[idx3], y = arr[idx3 + 1], z = arr[idx3 + 2];
  const Rx = Math.max(0.05, RIB_P[0] + RIB_P[1] * y);
  const Rz = Math.max(0.04, RIB_P[2] + RIB_P[3] * y);
  const Zc = RIB_P[4] + RIB_P[5] * y;
  const ux = x / Rx, uz = (z - Zc) / Rz;
  const r2 = ux * ux + uz * uz;
  // Fast skip when clearly outside ribcage
  if (r2 > 1.25) return false;
  const r = Math.sqrt(r2) || 1e-12;
  const gx = ux / (Rx * r), gz = uz / (Rz * r);
  const gy = -(ux * ux * RIB_P[1] / Rx + uz * uz * RIB_P[3] / Rz + uz * RIB_P[5] / Rz) / r;
  const gn = Math.sqrt(gx * gx + gy * gy + gz * gz) || 1e-12;
  const dist = (r - 1.0) / gn;
  if (dist < minClear) {
    const invGn = 1.0 / gn;
    const unx = gx * invGn, uny = gy * invGn, unz = gz * invGn;
    const push = minClear - dist;
    arr[idx3] += push * unx; arr[idx3 + 1] += push * uny; arr[idx3 + 2] += push * unz;
    if (velArr) {
      const vn = velArr[idx3] * unx + velArr[idx3 + 1] * uny + velArr[idx3 + 2] * unz;
      if (vn < 0) {
        velArr[idx3] -= vn * unx; velArr[idx3 + 1] -= vn * uny; velArr[idx3 + 2] -= vn * unz;
      }
    }
    return true;
  }
  return false;
}

// Precomputed anterior ribcage guard points so a tilted glass plane physically stops
// flush against the chest wall rather than slicing inside the ribcage and tearing the mesh.
const GLASS_RIB_GUARDS = (() => {
  const ys = [-0.055, -0.025, 0.005, 0.045, 0.085];
  const ths = [-0.85, -0.45, 0.0, 0.45, 0.85];
  const arr = new Float64Array(ys.length * ths.length * 4);
  let k = 0;
  for (let yi = 0; yi < ys.length; yi++) {
    const y = ys[yi];
    const Rx = Math.max(0.05, RIB_P[0] + RIB_P[1] * y);
    const Rz = Math.max(0.04, RIB_P[2] + RIB_P[3] * y);
    const Zc = RIB_P[4] + RIB_P[5] * y;
    for (let ti = 0; ti < ths.length; ti++) {
      const th = ths[ti];
      arr[k++] = Rx * Math.sin(th);
      arr[k++] = y;
      arr[k++] = Zc + Rz * Math.cos(th);
      arr[k++] = (Math.abs(th) < 0.2 && y < -0.03) ? 0.0018 : 0.0065;
    }
  }
  return arr;
})();

function computeSafeGlassPlane(glassPct, glassPitchDeg, glassYawDeg, glassFric, sizeScale, outObj) {
  if (!(glassPct > 0)) return null;
  const sLinNow = Math.cbrt(sizeScale);
  const glassZMax = 0.185 + Math.max(0, (sLinNow - 1.0) * 0.145);
  let glassZ = glassZMax - (glassPct / 100) * (glassZMax - 0.105);
  const gp = glassPitchDeg * Math.PI / 180;
  const gy = glassYawDeg * Math.PI / 180;
  const nx = Math.cos(gp) * Math.sin(gy);
  const ny = -Math.sin(gp);
  const nz = Math.cos(gp) * Math.cos(gy);
  const py = 0.01;
  if (nz > 0.15) {
    const invNz = 1.0 / nz;
    let minPz = glassZ;
    for (let k = 0; k < GLASS_RIB_GUARDS.length; k += 4) {
      const gx = GLASS_RIB_GUARDS[k], gyG = GLASS_RIB_GUARDS[k + 1], gz = GLASS_RIB_GUARDS[k + 2], cl = GLASS_RIB_GUARDS[k + 3];
      const reqPz = gz + (cl + gx * nx + (gyG - py) * ny) * invNz;
      if (reqPz > minPz) minPz = reqPz;
    }
    glassZ = minPz;
  }
  outObj.px = 0; outObj.py = py; outObj.pz = glassZ;
  outObj.nx = nx; outObj.ny = ny; outObj.nz = nz;
  outObj.mu = glassFric;
  outObj.rStep = null; outObj.tStep = null;
  return outObj;
}

// Analytic Three.js 'XYZ' Euler rotation matrix + Fixture <-> Torso-Local rigid-body transform
// Decouples world-fixed front/side glass & rod from dynamic torso animation and shake-pad dragging
function buildEulerXYZ(rx, ry, rz, out9) {
  const a = Math.cos(rx), b = Math.sin(rx);
  const c = Math.cos(ry), d = Math.sin(ry);
  const e = Math.cos(rz), f = Math.sin(rz);
  out9[0] = c * e;              out9[1] = -c * f;             out9[2] = d;
  out9[3] = a * f + b * d * e;  out9[4] = a * e - b * d * f;  out9[5] = -b * c;
  out9[6] = b * f - a * d * e;  out9[7] = b * e + a * d * f;  out9[8] = a * c;
}

const _fixXform = {
  Rpose: new Float64Array(9),
  Rbody: new Float64Array(9),
  Rfb:   new Float64Array([1,0,0, 0,1,0, 0,0,1]),
  tfb:   new Float64Array(3),
  RfbPrev: new Float64Array([1,0,0, 0,1,0, 0,0,1]),
  tfbPrev: new Float64Array(3),
  Rstep: new Float64Array([1,0,0, 0,1,0, 0,0,1]),
  tstep: new Float64Array(3),
  hasPrev: false
};

function updateFixToBodyTransform(poseX, poseZ, bodyTx, bodyTy, bodyTz, bodyRx, bodyRy, bodyRz, fx) {
  if (fx.hasPrev) {
    fx.RfbPrev.set(fx.Rfb);
    fx.tfbPrev.set(fx.tfb);
  }
  const Rp = fx.Rpose, Rb = fx.Rbody, Rfb = fx.Rfb, tfb = fx.tfb;
  buildEulerXYZ(poseX, 0, poseZ, Rp);
  buildEulerXYZ(bodyRx, bodyRy, bodyRz, Rb);
  // Rfb = Rb^T * Rp
  for (let r = 0; r < 3; r++) {
    for (let c = 0; c < 3; c++) {
      Rfb[r * 3 + c] = Rb[0 * 3 + r] * Rp[0 * 3 + c] + Rb[1 * 3 + r] * Rp[1 * 3 + c] + Rb[2 * 3 + r] * Rp[2 * 3 + c];
    }
  }
  // tfb = -Rb^T * [bodyTx, bodyTy, bodyTz]
  tfb[0] = -(Rb[0] * bodyTx + Rb[3] * bodyTy + Rb[6] * bodyTz);
  tfb[1] = -(Rb[1] * bodyTx + Rb[4] * bodyTy + Rb[7] * bodyTz);
  tfb[2] = -(Rb[2] * bodyTx + Rb[5] * bodyTy + Rb[8] * bodyTz);

  if (!fx.hasPrev) {
    fx.RfbPrev.set(Rfb);
    fx.tfbPrev.set(tfb);
    fx.hasPrev = true;
  }
  // Step delta: maps a fixed fixture point's prev torso-local coords -> current torso-local coords
  // Rstep = Rfb * RfbPrev^T,  tstep = tfb - Rstep * tfbPrev
  const Rst = fx.Rstep, tst = fx.tstep, Rpv = fx.RfbPrev, tpv = fx.tfbPrev;
  for (let r = 0; r < 3; r++) {
    const r3 = r * 3;
    for (let c = 0; c < 3; c++) {
      const c3 = c * 3;
      Rst[r3 + c] = Rfb[r3] * Rpv[c3] + Rfb[r3 + 1] * Rpv[c3 + 1] + Rfb[r3 + 2] * Rpv[c3 + 2];
    }
  }
  tst[0] = tfb[0] - (Rst[0] * tpv[0] + Rst[1] * tpv[1] + Rst[2] * tpv[2]);
  tst[1] = tfb[1] - (Rst[3] * tpv[0] + Rst[4] * tpv[1] + Rst[5] * tpv[2]);
  tst[2] = tfb[2] - (Rst[6] * tpv[0] + Rst[7] * tpv[1] + Rst[8] * tpv[2]);
}

function transformGlassPlaneToBody(fixPlane, fx, outPlane) {
  const R = fx.Rfb, t = fx.tfb;
  const fpx = fixPlane.px, fpy = fixPlane.py, fpz = fixPlane.pz;
  const fnx = fixPlane.nx, fny = fixPlane.ny, fnz = fixPlane.nz;
  let px = R[0] * fpx + R[1] * fpy + R[2] * fpz + t[0];
  let py = R[3] * fpx + R[4] * fpy + R[5] * fpz + t[1];
  let pz = R[6] * fpx + R[7] * fpy + R[8] * fpz + t[2];
  const nx = R[0] * fnx + R[1] * fny + R[2] * fnz;
  const ny = R[3] * fnx + R[4] * fny + R[5] * fnz;
  const nz = R[6] * fnx + R[7] * fny + R[8] * fnz;

  // Ensure moving torso ribcage never slices through the fixed glass plane
  let yieldDist = 0.0;
  if (nz > 0.15) {
    for (let k = 0; k < GLASS_RIB_GUARDS.length; k += 4) {
      const pen = (GLASS_RIB_GUARDS[k] - px) * nx + (GLASS_RIB_GUARDS[k + 1] - py) * ny + (GLASS_RIB_GUARDS[k + 2] - pz) * nz + GLASS_RIB_GUARDS[k + 3];
      if (pen > yieldDist) yieldDist = pen;
    }
    if (yieldDist > 0) {
      px += yieldDist * nx; py += yieldDist * ny; pz += yieldDist * nz;
    }
  }
  outPlane.px = px; outPlane.py = py; outPlane.pz = pz;
  outPlane.nx = nx; outPlane.ny = ny; outPlane.nz = nz;
  outPlane.mu = fixPlane.mu;
  outPlane.rStep = fx.Rstep; outPlane.tStep = fx.tstep;
  outPlane.yieldDist = yieldDist;
  return outPlane;
}

function transformSideGlassToBody(squeezeX, mu, fx, outSide) {
  const R = fx.Rfb, t = fx.tfb;
  const py = 0.01, pz = 0.18;
  // Left glass plane: (-squeezeX, 0.01, 0.18), outward normal (-1, 0, 0)
  outSide.lx = R[0] * (-squeezeX) + R[1] * py + R[2] * pz + t[0];
  outSide.ly = R[3] * (-squeezeX) + R[4] * py + R[5] * pz + t[1];
  outSide.lz = R[6] * (-squeezeX) + R[7] * py + R[8] * pz + t[2];
  outSide.lnx = -R[0]; outSide.lny = -R[3]; outSide.lnz = -R[6];
  // Right glass plane: (+squeezeX, 0.01, 0.18), outward normal (+1, 0, 0)
  outSide.rx = R[0] * squeezeX + R[1] * py + R[2] * pz + t[0];
  outSide.ry = R[3] * squeezeX + R[4] * py + R[5] * pz + t[1];
  outSide.rz = R[6] * squeezeX + R[7] * py + R[8] * pz + t[2];
  outSide.rnx = R[0]; outSide.rny = R[3]; outSide.rnz = R[6];
  outSide.mu = mu;
  outSide.rStep = fx.Rstep; outSide.tStep = fx.tstep;
  return outSide;
}

function computeRodEndpointsFix(pos, dir, len, pitchRad, out6) {
  // At pitch=0 (horiz/vert/diag), rod is centered on pos; for pitch>0 (poke), tip A stays at exact depth pos[2] while handle extends toward +Z
  const backLen = 0.5 * len * Math.cos(pitchRad);
  const ax = pos[0] - backLen * dir[0];
  const ay = pos[1] - backLen * dir[1];
  const az = pos[2];
  out6[0] = ax; out6[1] = ay; out6[2] = az;
  out6[3] = ax + len * dir[0]; out6[4] = ay + len * dir[1]; out6[5] = az + len * dir[2];
}

function transformRodToBody(axF, ayF, azF, bxF, byF, bzF, radius, mu, fx, prevBody, outRod) {
  const R = fx.Rfb, t = fx.tfb;
  let ax = R[0] * axF + R[1] * ayF + R[2] * azF + t[0];
  let ay = R[3] * axF + R[4] * ayF + R[5] * azF + t[1];
  let az = R[6] * axF + R[7] * ayF + R[8] * azF + t[2];
  let bx = R[0] * bxF + R[1] * byF + R[2] * bzF + t[0];
  let by = R[3] * bxF + R[4] * byF + R[5] * bzF + t[1];
  let bz = R[6] * bxF + R[7] * byF + R[8] * bzF + t[2];

  // Ribcage clearance guard: keep 15mm compressed fascia/skin cushion between rod surface and bone so skin always fits cleanly behind rod
  const minClear = radius + 0.015;
  let shX = 0, shY = 0, shZ = 0, maxPush = 0;
  for (let s = 0; s <= 12; s++) {
    const f = s / 12.0;
    const qx = ax + (bx - ax) * f, qy = ay + (by - ay) * f, qz = az + (bz - az) * f;
    const Rx = Math.max(0.05, RIB_P[0] + RIB_P[1] * qy);
    const Rz = Math.max(0.04, RIB_P[2] + RIB_P[3] * qy);
    const Zc = RIB_P[4] + RIB_P[5] * qy;
    const ux = qx / Rx, uz = (qz - Zc) / Rz;
    const r2 = ux * ux + uz * uz;
    if (r2 > 2.4) continue;
    const r = Math.sqrt(r2) || 1e-12;
    const gx = ux / (Rx * r), gz = uz / (Rz * r);
    const gy = -(ux * ux * RIB_P[1] / Rx + uz * uz * RIB_P[3] / Rz + uz * RIB_P[5] / Rz) / r;
    const gn = Math.sqrt(gx * gx + gy * gy + gz * gz) || 1e-12;
    const dist = (r - 1.0) / gn;
    if (dist < minClear) {
      const push = minClear - dist;
      if (push > maxPush) {
        maxPush = push;
        const invGn = push / gn;
        shX = gx * invGn; shY = gy * invGn; shZ = gz * invGn;
      }
    }
  }
  if (maxPush > 0) {
    ax += shX; ay += shY; az += shZ;
    bx += shX; by += shY; bz += shZ;
  }
  // Map clamped shift back to fixture coords so visual rod matches clamped physics rod exactly
  outRod.shiftFixX = R[0] * shX + R[3] * shY + R[6] * shZ;
  outRod.shiftFixY = R[1] * shX + R[4] * shY + R[7] * shZ;
  outRod.shiftFixZ = R[2] * shX + R[5] * shY + R[8] * shZ;

  outRod.ax = ax; outRod.ay = ay; outRod.az = az;
  outRod.bx = bx; outRod.by = by; outRod.bz = bz;
  const abx = bx - ax, aby = by - ay, abz = bz - az;
  outRod.abx = abx; outRod.aby = aby; outRod.abz = abz;
  outRod.invAb2 = 1.0 / Math.max(1e-10, abx * abx + aby * aby + abz * abz);
  outRod.r = radius;
  outRod.mu = mu;
  if (prevBody && prevBody.valid) {
    outRod.dAx = ax - prevBody.ax; outRod.dAy = ay - prevBody.ay; outRod.dAz = az - prevBody.az;
    outRod.dBx = bx - prevBody.bx; outRod.dBy = by - prevBody.by; outRod.dBz = bz - prevBody.bz;
  } else {
    outRod.dAx = 0; outRod.dAy = 0; outRod.dAz = 0;
    outRod.dBx = 0; outRod.dBy = 0; outRod.dBz = 0;
  }
  const pad = radius + 0.032;
  outRod.minX = (ax < bx ? ax : bx) - pad; outRod.maxX = (ax > bx ? ax : bx) + pad;
  outRod.minY = (ay < by ? ay : by) - pad; outRod.maxY = (ay > by ? ay : by) + pad;
  outRod.minZ = (az < bz ? az : bz) - pad; outRod.maxZ = (az > bz ? az : bz) + pad;
  if (prevBody) {
    prevBody.ax = ax; prevBody.ay = ay; prevBody.az = az;
    prevBody.bx = bx; prevBody.by = by; prevBody.bz = bz;
    prevBody.valid = true;
  }
  return outRod;
}

// Project a single point (e.g. mammary lobe) outside the thin rod capsule with normal velocity transfer
function projectRodOnPoint(arr, o, rod, extraRadius, velArr, invH) {
  const px = arr[o], py = arr[o + 1], pz = arr[o + 2];
  if (px < rod.minX - extraRadius || px > rod.maxX + extraRadius ||
      py < rod.minY - extraRadius || py > rod.maxY + extraRadius ||
      pz < rod.minZ - extraRadius || pz > rod.maxZ + extraRadius) return false;
  let t = ((px - rod.ax) * rod.abx + (py - rod.ay) * rod.aby + (pz - rod.az) * rod.abz) * rod.invAb2;
  if (t < 0) t = 0; else if (t > 1) t = 1;
  const qx = rod.ax + t * rod.abx, qy = rod.ay + t * rod.aby, qz = rod.az + t * rod.abz;
  const dx = px - qx, dy = py - qy, dz = pz - qz;
  const rEff = rod.r + extraRadius;
  const d2 = dx * dx + dy * dy + dz * dz;
  if (d2 >= rEff * rEff) return false;
  let nx, ny, nz, dist;
  if (d2 > 1e-10) {
    dist = Math.sqrt(d2);
    const invD = 1.0 / dist;
    nx = dx * invD; ny = dy * invD; nz = dz * invD;
  } else {
    dist = 0; nx = 0; ny = 0; nz = 1;
  }
  const push = Math.min(rEff - dist, 0.008);
  arr[o] += push * nx; arr[o + 1] += push * ny; arr[o + 2] += push * nz;
  if (velArr) {
    const rvx = (rod.dAx + t * (rod.dBx - rod.dAx)) * invH;
    const rvy = (rod.dAy + t * (rod.dBy - rod.dAy)) * invH;
    const rvz = (rod.dAz + t * (rod.dBz - rod.dAz)) * invH;
    const vRelN = (velArr[o] - rvx) * nx + (velArr[o + 1] - rvy) * ny + (velArr[o + 2] - rvz) * nz;
    if (vRelN < 0) {
      velArr[o] -= vRelN * nx; velArr[o + 1] -= vRelN * ny; velArr[o + 2] -= vRelN * nz;
    }
  }
  return true;
}

// Solid-Breast Anti-Penetration Rod Solver (Averaged & Strictly Bounded):
// Treats the breast as a SOLID volume between the anterior chest wall and skin surface [B -> P].
// All vertex/edge/triangle contributions accumulate into _rodDX/_rodHit with bounded weights <= 1.0
// (NEVER dividing by boundary mask wIn!), then average and clamp per vertex so boundary rims can NEVER explode.
function patchRodSolidContact(p, rod, applyFric, xPrev) {
  const nIn = p.nIn, inner3 = p.inner3, wIn = p.wIn, contactFlag = p._contactFlag;
  const rodDX = p._rodDX, rodHit = p._rodHit;
  rodDX.fill(0); rodHit.fill(0);

  const ox = p.G_base[0], oy = p.G_base[1];
  const rP0 = RIB_P[0], rP1 = RIB_P[1], rP2 = RIB_P[2], rP3 = RIB_P[3], rP4 = RIB_P[4], rP5 = RIB_P[5];
  const rAx = rod.ax, rAy = rod.ay, rAz = rod.az;
  const rAbx = rod.abx, rAby = rod.aby, rAbz = rod.abz;
  const rInvAb2 = rod.invAb2, rAb2 = 1.0 / rInvAb2;
  const rEff = rod.r + 0.0005, rEff2 = rEff * rEff;
  const rMu = rod.mu || 0;
  const rDAx = rod.dAx, rDAy = rod.dAy, rDAz = rod.dAz;
  const rDBx = rod.dBx, rDBy = rod.dBy, rDBz = rod.dBz;
  const minX = rod.minX, maxX = rod.maxX, minY = rod.minY, maxY = rod.maxY, minZ = rod.minZ, maxZ = rod.maxZ;

  // 1) Solid-ray vertex containment: [chestRoot B -> skin vertex P] vs rod segment [A, B_rod]
  for (let i = 0; i < nIn; i++) {
    const wi = wIn[i];
    if (wi <= 0.01) continue;
    const vi = inner3[i];
    const px = X[vi], py = X[vi + 1], pz = X[vi + 2];
    const bx = clamp(px, ox - 0.11, ox + 0.11);
    const by = clamp(py, oy - 0.14, oy + 0.09);
    if ((px < minX && bx < minX) || (px > maxX && bx > maxX) ||
        (py < minY && by < minY) || (py > maxY && by > maxY)) continue;

    const RxB = Math.max(0.05, rP0 + rP1 * by);
    const RzB = Math.max(0.04, rP2 + rP3 * by);
    const ZcB = rP4 + rP5 * by;
    const uxB = clamp(bx / RxB, -0.92, 0.92);
    const bz = ZcB + RzB * Math.sqrt(Math.max(0.04, 1.0 - uxB * uxB));
    if ((pz < minZ && bz < minZ) || (pz > maxZ && bz > maxZ)) continue;

    const dxR = px - bx, dyR = py - by, dzR = pz - bz;
    const L2 = dxR * dxR + dyR * dyR + dzR * dzR;
    if (L2 < 2.5e-5) continue;

    const wx = bx - rAx, wy = by - rAy, wz = bz - rAz;
    const b = dxR * rAbx + dyR * rAby + dzR * rAbz;
    const d = dxR * wx + dyR * wy + dzR * wz;
    const e = rAbx * wx + rAby * wy + rAbz * wz;
    const denom = L2 * rAb2 - b * b;
    let sN, tN;
    if (denom > 1e-10) {
      sN = clamp((b * e - rAb2 * d) / denom, 0, 1);
      tN = clamp((b * sN + e) * rInvAb2, 0, 1);
      sN = clamp((b * tN - d) / L2, 0, 1);
    } else {
      sN = 1.0;
      tN = clamp((b + e) * rInvAb2, 0, 1);
    }
    const qx = rAx + tN * rAbx, qy = rAy + tN * rAby, qz = rAz + tN * rAbz;
    const cx = bx + sN * dxR - qx, cy = by + sN * dyR - qy, cz = bz + sN * dzR - qz;
    const d2 = cx * cx + cy * cy + cz * cz;
    if (d2 >= rEff2) continue;

    const L = Math.sqrt(L2), invL = 1.0 / L;
    const uDx = dxR * invL, uDy = dyR * invL, uDz = dzR * invL;
    const wR = wi < 0.08 ? (wi / 0.08) : 1.0;
    const pDot = (px - qx) * uDx + (py - qy) * uDy + (pz - qz) * uDz;
    let rnx = 0, rny = 0, rnz = 0, pushR = 0;

    // Continuous smooth blend across BOTH sN (brink of solid-ray penetration) and pDot (rod equator)
    // eliminates binary cliff trembling when skin hovers right on the verge of penetrating the rod!
    const aS = sN >= 0.995 ? 0.0 : (sN <= 0.92 ? 1.0 : smoothstep(0.995, 0.92, sN));
    const aP = pDot <= -0.15 * rEff ? 0.0 : (pDot >= 0.25 * rEff ? 1.0 : smoothstep(-0.15 * rEff, 0.25 * rEff, pDot));
    const alphaIn = aS > aP ? aS : aP;

    if (alphaIn < 0.999 && d2 > 1e-10) {
      const dist = Math.sqrt(d2), invD = 1.0 / dist;
      const pOut = Math.min((rEff - dist) * wR, 0.010) * (1.0 - alphaIn);
      let dmx = cx * invD * pOut;
      let dmy = cy * invD * pOut;
      let dmz = cz * invD * pOut;
      if (alphaIn > 1e-4) {
        const qBx = qx - bx, qBy = qy - by, qBz = qz - bz;
        const sQ = qBx * uDx + qBy * uDy + qBz * uDz;
        const exP = qBx - sQ * uDx, eyP = qBy - sQ * uDy, ezP = qBz - sQ * uDz;
        const perp2 = exP * exP + eyP * eyP + ezP * ezP;
        if (perp2 < rEff2 && sQ > 0) {
          const sTgt = Math.max(0.005, sQ - Math.sqrt(rEff2 - perp2));
          if (L > sTgt) {
            const dRet = L - sTgt;
            const perp = Math.sqrt(perp2);
            const dSide = rEff - perp;
            const wSide = (perp > 0.58 * rEff && dRet > 1e-6) ? smoothstep(0.58 * rEff, 0.86 * rEff, perp) * smoothstep(0.85, 1.35, dRet / Math.max(1e-6, dSide)) : 0.0;
            if (wSide > 1e-4 && perp > 1e-6) {
              const pS = Math.min(dSide * wR, 0.009) * alphaIn * wSide / perp;
              dmx -= exP * pS; dmy -= eyP * pS; dmz -= ezP * pS;
            }
            if (wSide < 0.999) {
              const pIn = Math.min(dRet * wR, 0.012) * alphaIn * (1.0 - wSide);
              dmx -= uDx * pIn; dmy -= uDy * pIn; dmz -= uDz * pIn;
            }
          }
        }
      }
      const pLen = Math.sqrt(dmx * dmx + dmy * dmy + dmz * dmz);
      if (pLen > 1e-7) {
        pushR = pLen;
        const invP = 1.0 / pLen;
        rnx = dmx * invP; rny = dmy * invP; rnz = dmz * invP;
      }
    } else {
      const qBx = qx - bx, qBy = qy - by, qBz = qz - bz;
      const sQ = qBx * uDx + qBy * uDy + qBz * uDz;
      const exP = qBx - sQ * uDx, eyP = qBy - sQ * uDy, ezP = qBz - sQ * uDz;
      const perp2 = exP * exP + eyP * eyP + ezP * ezP;
      if (perp2 < rEff2 && sQ > 0) {
        const sTgt = Math.max(0.005, sQ - Math.sqrt(rEff2 - perp2));
        if (L > sTgt) {
          const dRet = L - sTgt;
          const perp = Math.sqrt(perp2);
          const dSide = rEff - perp;
          const wSide = (perp > 0.58 * rEff && dRet > 1e-6) ? smoothstep(0.58 * rEff, 0.86 * rEff, perp) * smoothstep(0.85, 1.35, dRet / Math.max(1e-6, dSide)) : 0.0;
          let dmx = 0, dmy = 0, dmz = 0;
          if (wSide > 1e-4 && perp > 1e-6) {
            const pS = Math.min(dSide * wR, 0.009) * wSide / perp;
            dmx -= exP * pS; dmy -= eyP * pS; dmz -= ezP * pS;
          }
          if (wSide < 0.999) {
            const pIn = Math.min(dRet * wR, 0.014) * (1.0 - wSide);
            dmx -= uDx * pIn; dmy -= uDy * pIn; dmz -= uDz * pIn;
          }
          const pLen = Math.sqrt(dmx * dmx + dmy * dmy + dmz * dmz);
          if (pLen > 1e-7) {
            pushR = pLen;
            const invP = 1.0 / pLen;
            rnx = dmx * invP; rny = dmy * invP; rnz = dmz * invP;
          }
        }
      }
    }
    if (pushR > 1e-7) {
      const o = i * 3;
      let dmx = pushR * rnx, dmy = pushR * rny, dmz = pushR * rnz;
      if (applyFric && rMu > 1e-4 && xPrev) {
        const rqX = rDAx + tN * (rDBx - rDAx);
        const rqY = rDAy + tN * (rDBy - rDAy);
        const rqZ = rDAz + tN * (rDBz - rDAz);
        const dx = (px + dmx - xPrev[o]) - rqX;
        const dy = (py + dmy - xPrev[o + 1]) - rqY;
        const dz = (pz + dmz - xPrev[o + 2]) - rqZ;
        const dn = dx * rnx + dy * rny + dz * rnz;
        const tx = dx - dn * rnx, ty = dy - dn * rny, tz = dz - dn * rnz;
        const tLen = Math.sqrt(tx * tx + ty * ty + tz * tz);
        if (tLen > 1e-8) {
          const maxGrip = Math.min(0.88 * rMu, (rMu * 2.4 * pushR) / tLen);
          dmx -= tx * maxGrip; dmy -= ty * maxGrip; dmz -= tz * maxGrip;
        }
      }
      rodDX[o] += dmx; rodDX[o + 1] += dmy; rodDX[o + 2] += dmz;
      rodHit[i]++;
    }
  }

  // 2) Edge-to-Rod & Midpoint Solid-Ray Anti-Bridging (strictly bounded weights <= 1.0, never dividing by boundary mask!)
  const nE = p.nE, eU3 = p.eU3, eV3 = p.eV3, eLu = p.eLu, eLv = p.eLv;
  for (let ei = 0; ei < nE; ei++) {
    const u = eU3[ei], v = eV3[ei];
    const ux = X[u], uy = X[u + 1], uz = X[u + 2];
    const vx = X[v], vy = X[v + 1], vz = X[v + 2];
    const mx = 0.5 * (ux + vx), my = 0.5 * (uy + vy), mz = 0.5 * (uz + vz);
    const bx = clamp(mx, ox - 0.11, ox + 0.11);
    const by = clamp(my, oy - 0.14, oy + 0.09);
    if ((ux < minX && vx < minX && bx < minX) || (ux > maxX && vx > maxX && bx > maxX) ||
        (uy < minY && vy < minY && by < minY) || (uy > maxY && vy > maxY && by > maxY)) continue;

    const ex = vx - ux, ey = vy - uy, ez = vz - uz;
    const wx = ux - rAx, wy = uy - rAy, wz = uz - rAz;
    const aE = ex * ex + ey * ey + ez * ez;
    const bE = ex * rAbx + ey * rAby + ez * rAbz;
    const dE = ex * wx + ey * wy + ez * wz;
    const eE = rAbx * wx + rAby * wy + rAbz * wz;
    const denomE = aE * rAb2 - bE * bE;
    let sE, tE;
    if (denomE > 1e-10) {
      sE = clamp((bE * eE - rAb2 * dE) / denomE, 0, 1);
      tE = clamp((bE * sE + eE) * rInvAb2, 0, 1);
      sE = clamp((bE * tE - dE) / Math.max(1e-10, aE), 0, 1);
    } else {
      sE = 0.5;
      tE = clamp((bE * 0.5 + eE) * rInvAb2, 0, 1);
    }
    const pex = ux + sE * ex, pey = uy + sE * ey, pez = uz + sE * ez;
    const qex = rAx + tE * rAbx, qey = rAy + tE * rAby, qez = rAz + tE * rAbz;
    const dex = pex - qex, dey = pey - qey, dez = pez - qez;
    const d2E = dex * dex + dey * dey + dez * dez;

    const RxB = Math.max(0.05, rP0 + rP1 * by);
    const RzB = Math.max(0.04, rP2 + rP3 * by);
    const ZcB = rP4 + rP5 * by;
    const uxB = clamp(bx / RxB, -0.92, 0.92);
    const bz = ZcB + RzB * Math.sqrt(Math.max(0.04, 1.0 - uxB * uxB));

    const lu = eLu[ei], lv = eLv[ei];
    const bu0 = lu >= 0 ? (wIn[lu] < 0.08 ? wIn[lu] / 0.08 : 1.0) : 0;
    const bv0 = lv >= 0 ? (wIn[lv] < 0.08 ? wIn[lv] / 0.08 : 1.0) : 0;
    // Pure geometric weights (bounded <= 1.0!) multiplied by boundary mask — ZERO tiny denominator!
    const wuE = (1.0 - sE) * bu0, wvE = sE * bv0;

    if (d2E < rEff2 && d2E > 1e-12) {
      const rxE = pex - bx, ryE = pey - by, rzE = pez - bz;
      const rLen = Math.sqrt(rxE * rxE + ryE * ryE + rzE * rzE) || 1e-6;
      const uDx = rxE / rLen, uDy = ryE / rLen, uDz = rzE / rLen;
      const pDot = dex * uDx + dey * uDy + dez * uDz;
      let nx = 0, ny = 0, nz = 0;
      const alphaIn = pDot <= -0.12 * rEff ? 0.0 : (pDot >= 0.22 * rEff ? 1.0 : smoothstep(-0.12 * rEff, 0.22 * rEff, pDot));
      if (alphaIn < 0.999) {
        const dist = Math.sqrt(d2E), push = Math.min(rEff - dist, 0.008) * (1.0 - alphaIn) / dist;
        nx += dex * push; ny += dey * push; nz += dez * push;
      }
      if (alphaIn > 0.001) {
        const qBx = qex - bx, qBy = qey - by, qBz = qez - bz;
        const sQ = qBx * uDx + qBy * uDy + qBz * uDz;
        const exP = qBx - sQ * uDx, eyP = qBy - sQ * uDy, ezP = qBz - sQ * uDz;
        const perp2 = exP * exP + eyP * eyP + ezP * ezP;
        if (perp2 < rEff2 && sQ > 0) {
          const sTgt = Math.max(0.005, sQ - Math.sqrt(rEff2 - perp2));
          if (rLen > sTgt) {
            const dRet = rLen - sTgt;
            const perp = Math.sqrt(perp2);
            const dSide = rEff - perp;
            const wSide = (perp > 0.58 * rEff && dRet > 1e-6) ? smoothstep(0.58 * rEff, 0.86 * rEff, perp) * smoothstep(0.85, 1.35, dRet / Math.max(1e-6, dSide)) : 0.0;
            if (wSide > 1e-4 && perp > 1e-6) {
              const pS = Math.min(dSide, 0.008) * alphaIn * wSide / perp;
              nx -= exP * pS; ny -= eyP * pS; nz -= ezP * pS;
            }
            if (wSide < 0.999) {
              const push = Math.min(dRet, 0.012) * alphaIn * (1.0 - wSide);
              nx -= uDx * push; ny -= uDy * push; nz -= uDz * push;
            }
          }
        }
      }
      if (wuE > 0.01) { const o = lu * 3; rodDX[o] += nx * wuE; rodDX[o + 1] += ny * wuE; rodDX[o + 2] += nz * wuE; rodHit[lu]++; }
      if (wvE > 0.01) { const o = lv * 3; rodDX[o] += nx * wvE; rodDX[o + 1] += ny * wvE; rodDX[o + 2] += nz * wvE; rodHit[lv]++; }
    }

    // 2b) Solid chest-ray [B -> edge point P_e] anti-bridge check (C1 silhouette parting)
    if (!((pez < minZ && bz < minZ) || (pez > maxZ && bz > maxZ))) {
      const dxR = pex - bx, dyR = pey - by, dzR = pez - bz;
      const L2 = dxR * dxR + dyR * dyR + dzR * dzR;
      if (L2 > 2.5e-5) {
        const wrx = bx - rAx, wry = by - rAy, wrz = bz - rAz;
        const bR = dxR * rAbx + dyR * rAby + dzR * rAbz;
        const dR = dxR * wrx + dyR * wry + dzR * wrz;
        const eR = rAbx * wrx + rAby * wry + rAbz * wrz;
        const denR = L2 * rAb2 - bR * bR;
        let sR, tR;
        if (denR > 1e-10) {
          sR = clamp((bR * eR - rAb2 * dR) / denR, 0, 1);
          tR = clamp((bR * sR + eR) * rInvAb2, 0, 1);
          sR = clamp((bR * tR - dR) / L2, 0, 1);
        } else {
          sR = 1.0;
          tR = clamp((bR + eR) * rInvAb2, 0, 1);
        }
        if (sR < 0.998) {
          const qx = rAx + tR * rAbx, qy = rAy + tR * rAby, qz = rAz + tR * rAbz;
          const cx = bx + sR * dxR - qx, cy = by + sR * dyR - qy, cz = bz + sR * dzR - qz;
          if (cx * cx + cy * cy + cz * cz < rEff2) {
            const L = Math.sqrt(L2), invL = 1.0 / L;
            const uDx = dxR * invL, uDy = dyR * invL, uDz = dzR * invL;
            const qBx = qx - bx, qBy = qy - by, qBz = qz - bz;
            const sQ = qBx * uDx + qBy * uDy + qBz * uDz;
            const exP = qBx - sQ * uDx, eyP = qBy - sQ * uDy, ezP = qBz - sQ * uDz;
            const perp2 = exP * exP + eyP * eyP + ezP * ezP;
            if (perp2 < rEff2 && sQ > 0) {
              const sTgt = Math.max(0.005, sQ - Math.sqrt(rEff2 - perp2));
              if (L > sTgt) {
                const fadeSR = sR <= 0.93 ? 1.0 : smoothstep(0.998, 0.93, sR);
                const dRet = L - sTgt;
                const perp = Math.sqrt(perp2);
                const dSide = rEff - perp;
                const wSide = (perp > 0.58 * rEff && dRet > 1e-6) ? smoothstep(0.58 * rEff, 0.86 * rEff, perp) * smoothstep(0.85, 1.35, dRet / Math.max(1e-6, dSide)) : 0.0;
                let pxE = 0, pyE = 0, pzE = 0;
                if (wSide > 1e-4 && perp > 1e-6) {
                  const pS = Math.min(dSide, 0.009) * fadeSR * wSide / perp;
                  pxE -= exP * pS; pyE -= eyP * pS; pzE -= ezP * pS;
                }
                if (wSide < 0.999) {
                  const pIn = Math.min(dRet, 0.014) * fadeSR * (1.0 - wSide);
                  pxE -= uDx * pIn; pyE -= uDy * pIn; pzE -= uDz * pIn;
                }
                const ku = bu0 * (0.35 + 0.65 * (1.0 - sE));
                const kv = bv0 * (0.35 + 0.65 * sE);
                if (ku > 0.01) { const o = lu * 3; rodDX[o] += pxE * ku; rodDX[o + 1] += pyE * ku; rodDX[o + 2] += pzE * ku; rodHit[lu]++; }
                if (kv > 0.01) { const o = lv * 3; rodDX[o] += pxE * kv; rodDX[o + 1] += pyE * kv; rodDX[o + 2] += pzE * kv; rodHit[lv]++; }
              }
            }
          }
        }
      }
    }
  }

  // 3) Exact Triangle-Face Protection: Moller-Trumbore rod-axis piercing rescue + centroid solid-ray + tip poke dimpling
  const nFP = p.nFP, fA3 = p.fA3, fB3 = p.fB3, fC3 = p.fC3, fLa = p.fLa, fLb = p.fLb, fLc = p.fLc;
  const invLen = Math.sqrt(rInvAb2);
  const dux = rAbx * invLen, duy = rAby * invLen, duz = rAbz * invLen;

  for (let k = 0; k < nFP; k++) {
    const ia = fA3[k], ib = fB3[k], ic = fC3[k];
    const ax = X[ia], ay = X[ia + 1], az = X[ia + 2];
    const bx = X[ib], by = X[ib + 1], bz = X[ib + 2];
    const cx = X[ic], cy = X[ic + 1], cz = X[ic + 2];
    const gmx = (ax + bx + cx) * (1.0 / 3.0), gmy = (ay + by + cy) * (1.0 / 3.0), gmz = (az + bz + cz) * (1.0 / 3.0);
    const rbx = clamp(gmx, ox - 0.11, ox + 0.11);
    const rby = clamp(gmy, oy - 0.14, oy + 0.09);
    if ((ax < minX && bx < minX && cx < minX && rbx < minX) || (ax > maxX && bx > maxX && cx > maxX && rbx > maxX) ||
        (ay < minY && by < minY && cy < minY && rby < minY) || (ay > maxY && by > maxY && cy > maxY && rby > maxY)) continue;

    const la = fLa[k], lb = fLb[k], lc = fLc[k];
    const wa0 = la >= 0 ? (wIn[la] < 0.08 ? wIn[la] / 0.08 : 1.0) : 0;
    const wb0 = lb >= 0 ? (wIn[lb] < 0.08 ? wIn[lb] / 0.08 : 1.0) : 0;
    const wc0 = lc >= 0 ? (wIn[lc] < 0.08 ? wIn[lc] / 0.08 : 1.0) : 0;

    const e1x = bx - ax, e1y = by - ay, e1z = bz - az;
    const e2x = cx - ax, e2y = cy - ay, e2z = cz - az;
    const RxB = Math.max(0.05, rP0 + rP1 * rby);
    const RzB = Math.max(0.04, rP2 + rP3 * rby);
    const ZcB = rP4 + rP5 * rby;
    const uxB = clamp(rbx / RxB, -0.92, 0.92);
    const rbz = ZcB + RzB * Math.sqrt(Math.max(0.04, 1.0 - uxB * uxB));

    // 3a) Exact Moller-Trumbore check: if rod centerline pierces this triangle, push vertices strictly behind rod (feathered margin)
    const hx = rAby * e2z - rAbz * e2y, hy = rAbz * e2x - rAbx * e2z, hz = rAbx * e2y - rAby * e2x;
    const detMT = e1x * hx + e1y * hy + e1z * hz;
    if (Math.abs(detMT) > 1e-10) {
      const invMT = 1.0 / detMT;
      const sxM = rAx - ax, syM = rAy - ay, szM = rAz - az;
      const uM = invMT * (sxM * hx + syM * hy + szM * hz);
      if (uM >= -0.05 && uM <= 1.05) {
        const qxM = syM * e1z - szM * e1y, qyM = szM * e1x - sxM * e1z, qzM = sxM * e1y - syM * e1x;
        const vM = invMT * (rAbx * qxM + rAby * qyM + rAbz * qzM);
        if (vM >= -0.05 && uM + vM <= 1.05) {
          const tM = invMT * (e2x * qxM + e2y * qyM + e2z * qzM);
          if (tM >= 0 && tM <= 1) {
            const minB = Math.min(uM, vM, 1.0 - uM - vM);
            const fadeMT = minB >= 0.05 ? 1.0 : smoothstep(-0.05, 0.05, minB);
            if (fadeMT > 1e-3) {
              const hitX = rAx + tM * rAbx, hitY = rAy + tM * rAby, hitZ = rAz + tM * rAbz;
              const dHx = hitX - rbx, dHy = hitY - rby, dHz = hitZ - rbz;
              const invHL = 1.0 / (Math.sqrt(dHx * dHx + dHy * dHy + dHz * dHz) || 1e-6);
              const uDx = dHx * invHL, uDy = dHy * invHL, uDz = dHz * invHL;
              const push = Math.min(rEff + 0.004, 0.014) * fadeMT;
              if (wa0 > 0.01) { const o = la * 3, sc = -push * wa0; rodDX[o] += uDx * sc; rodDX[o + 1] += uDy * sc; rodDX[o + 2] += uDz * sc; rodHit[la]++; }
              if (wb0 > 0.01) { const o = lb * 3, sc = -push * wb0; rodDX[o] += uDx * sc; rodDX[o + 1] += uDy * sc; rodDX[o + 2] += uDz * sc; rodHit[lb]++; }
              if (wc0 > 0.01) { const o = lc * 3, sc = -push * wc0; rodDX[o] += uDx * sc; rodDX[o + 1] += uDy * sc; rodDX[o + 2] += uDz * sc; rodHit[lc]++; }
            }
          }
        }
      }
    }

    // 3b) Centroid solid chest-ray [B -> centroid] vs rod (C1 silhouette parting)
    if (!((gmz < minZ && rbz < minZ) || (gmz > maxZ && rbz > maxZ))) {
      const dxR = gmx - rbx, dyR = gmy - rby, dzR = gmz - rbz;
      const L2 = dxR * dxR + dyR * dyR + dzR * dzR;
      if (L2 > 2.5e-5) {
        const wrx = rbx - rAx, wry = rby - rAy, wrz = rbz - rAz;
        const bR = dxR * rAbx + dyR * rAby + dzR * rAbz;
        const dR = dxR * wrx + dyR * wry + dzR * wrz;
        const eR = rAbx * wrx + rAby * wry + rAbz * wrz;
        const denR = L2 * rAb2 - bR * bR;
        let sR, tR;
        if (denR > 1e-10) {
          sR = clamp((bR * eR - rAb2 * dR) / denR, 0, 1);
          tR = clamp((bR * sR + eR) * rInvAb2, 0, 1);
          sR = clamp((bR * tR - dR) / L2, 0, 1);
        } else {
          sR = 1.0;
          tR = clamp((bR + eR) * rInvAb2, 0, 1);
        }
        if (sR < 0.998) {
          const qx = rAx + tR * rAbx, qy = rAy + tR * rAby, qz = rAz + tR * rAbz;
          const cxR = rbx + sR * dxR - qx, cyR = rby + sR * dyR - qy, czR = rbz + sR * dzR - qz;
          if (cxR * cxR + cyR * cyR + czR * czR < rEff2) {
            const L = Math.sqrt(L2), invL = 1.0 / L;
            const uDx = dxR * invL, uDy = dyR * invL, uDz = dzR * invL;
            const qBx = qx - rbx, qBy = qy - rby, qBz = qz - rbz;
            const sQ = qBx * uDx + qBy * uDy + qBz * uDz;
            const exP = qBx - sQ * uDx, eyP = qBy - sQ * uDy, ezP = qBz - sQ * uDz;
            const perp2 = exP * exP + eyP * eyP + ezP * ezP;
            if (perp2 < rEff2 && sQ > 0) {
              const sTgt = Math.max(0.005, sQ - Math.sqrt(rEff2 - perp2));
              if (L > sTgt) {
                const fadeSR = sR <= 0.93 ? 1.0 : smoothstep(0.998, 0.93, sR);
                const dRet = L - sTgt;
                const perp = Math.sqrt(perp2);
                const dSide = rEff - perp;
                const wSide = (perp > 0.58 * rEff && dRet > 1e-6) ? smoothstep(0.58 * rEff, 0.86 * rEff, perp) * smoothstep(0.85, 1.35, dRet / Math.max(1e-6, dSide)) : 0.0;
                let pxT = 0, pyT = 0, pzT = 0;
                if (wSide > 1e-4 && perp > 1e-6) {
                  const pS = Math.min(dSide, 0.009) * fadeSR * wSide / perp;
                  pxT -= exP * pS; pyT -= eyP * pS; pzT -= ezP * pS;
                }
                if (wSide < 0.999) {
                  const pIn = Math.min(dRet, 0.014) * fadeSR * (1.0 - wSide);
                  pxT -= uDx * pIn; pyT -= uDy * pIn; pzT -= uDz * pIn;
                }
                if (wa0 > 0.01) { const o = la * 3; rodDX[o] += pxT * wa0; rodDX[o + 1] += pyT * wa0; rodDX[o + 2] += pzT * wa0; rodHit[la]++; }
                if (wb0 > 0.01) { const o = lb * 3; rodDX[o] += pxT * wb0; rodDX[o + 1] += pyT * wb0; rodDX[o + 2] += pzT * wb0; rodHit[lb]++; }
                if (wc0 > 0.01) { const o = lc * 3; rodDX[o] += pxT * wc0; rodDX[o + 1] += pyT * wc0; rodDX[o + 2] += pzT * wc0; rodHit[lc]++; }
              }
            }
          }
        }
      }
    }

    // 3c) Tip-to-triangle-face dimpling for Poke mode (C1 smooth fade across align/bary/depth boundaries)
    const crx = e1y * e2z - e1z * e2y, cry = e1z * e2x - e1x * e2z, crz = e1x * e2y - e1y * e2x;
    const cr2 = crx * crx + cry * cry + crz * crz;
    if (cr2 < 1e-12) continue;
    const invCr = 1.0 / Math.sqrt(cr2);
    const fnx = crx * invCr, fny = cry * invCr, fnz = crz * invCr;
    const alignTip = fnx * dux + fny * duy + fnz * duz;
    if (alignTip < 0.25) continue;
    const sDist = (rAx - ax) * fnx + (rAy - ay) * fny + (rAz - az) * fnz;
    if (sDist >= rEff || sDist < -(rEff + 0.045)) continue;
    const px = rAx - sDist * fnx, py = rAy - sDist * fny, pz = rAz - sDist * fnz;
    const vpx = px - ax, vpy = py - ay, vpz = pz - az;
    const d00 = e1x * e1x + e1y * e1y + e1z * e1z;
    const d01 = e1x * e2x + e1y * e2y + e1z * e2z;
    const d11 = e2x * e2x + e2y * e2y + e2z * e2z;
    const d20 = vpx * e1x + vpy * e1y + vpz * e1z;
    const d21 = vpx * e2x + vpy * e2y + vpz * e2z;
    const det = d00 * d11 - d01 * d01;
    if (Math.abs(det) < 1e-14) continue;
    const invDet = 1.0 / det;
    const bv = (d11 * d20 - d01 * d21) * invDet;
    const bw = (d00 * d21 - d01 * d20) * invDet;
    const bu = 1.0 - bv - bw;
    const minB3c = Math.min(bu, bv, bw);
    if (minB3c < -0.20) continue;

    const fadeAlign = alignTip >= 0.58 ? 1.0 : smoothstep(0.25, 0.58, alignTip);
    const fadeBary  = minB3c >= 0.08 ? 1.0 : smoothstep(-0.20, 0.08, minB3c);
    const fadeDepth = sDist >= -(rEff + 0.014) ? 1.0 : smoothstep(-(rEff + 0.045), -(rEff + 0.014), sDist);
    const pen = Math.min(rEff - sDist, 0.0085) * fadeAlign * fadeBary * fadeDepth;
    if (pen <= 1e-6) continue;
    const ka = clamp(bu, 0.15, 1.0) * wa0, kb = clamp(bv, 0.15, 1.0) * wb0, kc = clamp(bw, 0.15, 1.0) * wc0;
    if (ka > 0.01) { const o = la * 3, sc = -pen * ka; rodDX[o] += fnx * sc; rodDX[o + 1] += fny * sc; rodDX[o + 2] += fnz * sc; rodHit[la]++; }
    if (kb > 0.01) { const o = lb * 3, sc = -pen * kb; rodDX[o] += fnx * sc; rodDX[o + 1] += fny * sc; rodDX[o + 2] += fnz * sc; rodHit[lb]++; }
    if (kc > 0.01) { const o = lc * 3, sc = -pen * kc; rodDX[o] += fnx * sc; rodDX[o + 1] += fny * sc; rodDX[o + 2] += fnz * sc; rodHit[lc]++; }
  }

  // 4) Single averaged, strictly capped apply pass with exact rod-velocity-matched inelastic xPrev absorption:
  //    real rod motion (rStep) transfers true momentum, while excess geometric anti-penetration snaps
  //    are absorbed into xPrev so near-penetration NEVER injects 720Hz jitter or abnormal momentum kicks!
  for (let i = 0; i < nIn; i++) {
    const cnt = rodHit[i];
    if (cnt === 0) continue;
    const vi = inner3[i], o = i * 3;
    const invC = 1.0 / cnt;
    let dx = rodDX[o] * invC, dy = rodDX[o + 1] * invC, dz = rodDX[o + 2] * invC;
    let d2 = dx * dx + dy * dy + dz * dz;
    if (d2 > 1.44e-4) { // hard cap 12mm per pass
      const sc = 0.012 / Math.sqrt(d2);
      dx *= sc; dy *= sc; dz *= sc;
      d2 = 1.44e-4;
    }
    const nx = X[vi] + dx, ny = X[vi + 1] + dy, nz = X[vi + 2] + dz;
    X[vi] = nx; X[vi + 1] = ny; X[vi + 2] = nz;
    contactFlag[i]++;
    if (xPrev && d2 > 1e-10) {
      const tHit = clamp(((nx - rAx) * rAbx + (ny - rAy) * rAby + (nz - rAz) * rAbz) * rInvAb2, 0, 1);
      const rsx = rDAx + tHit * (rDBx - rDAx);
      const rsy = rDAy + tHit * (rDBy - rDAy);
      const rsz = rDAz + tHit * (rDBz - rDAz);
      const invD = 1.0 / Math.sqrt(d2);
      const ux = dx * invD, uy = dy * invD, uz = dz * invD;
      // 1) Strictly contracting normal-rebound kill relative to rod's true velocity rStep:
      //    never overshoots when X_final == xPrev, while killing artificial bounce off a static/slow rod!
      const relX = (nx - xPrev[o]) - rsx, relY = (ny - xPrev[o + 1]) - rsy, relZ = (nz - xPrev[o + 2]) - rsz;
      const vn = relX * ux + relY * uy + relZ * uz;
      if (vn > 0) {
        const kN = 0.88 * vn;
        xPrev[o]     += kN * ux;
        xPrev[o + 1] += kN * uy;
        xPrev[o + 2] += kN * uz;
      }
      // 2) Smooth contracting damping on large geometric retractions (> 1.5mm) toward (X - rStep)
      if (d2 > 2.25e-6) {
        const damp = Math.min(0.75, (Math.sqrt(d2) - 0.0015) * 95.0);
        const tgtX = nx - rsx, tgtY = ny - rsy, tgtZ = nz - rsz;
        xPrev[o]     += (tgtX - xPrev[o])     * damp;
        xPrev[o + 1] += (tgtY - xPrev[o + 1]) * damp;
        xPrev[o + 2] += (tgtZ - xPrev[o + 2]) * damp;
      }
    }
  }
}

// v14.36 Operator-Split Physics Step (Stabilized & Optimized):
//   A) True 1G Gravity & Hydrostatic acceleration (single-pass mathematically exact)
//   B) Internal Elastic Forces (shared triangle normals for Hinge + Young-Laplace, implicit damping cDiag)
//   C) Momentum-Conserving High-Frequency Velocity Laplacian (precomputed mass-normalized weights)
//   D) XPBD 2-pass Active-Set Anti-Fold + Volume Projection + Strain Limiter + Smooth Contacts + NaN Guard
function projectArmCapsules(arr, o, margin, wFactor, refX, refY, refZ, velArr) {
  let hit = false;
  for (let c = 0; c < 2; c++) {
    const cap = armCaps[c];
    const px = arr[o], py = arr[o + 1], pz = arr[o + 2];
    // Fast capsule AABB reject (margin <= 0.03 covers lobes too)
    if (px < cap.minX - margin || px > cap.maxX + margin ||
        py < cap.minY - margin || py > cap.maxY + margin ||
        pz < cap.minZ - margin || pz > cap.maxZ + margin) continue;
    const abx = cap.abx, aby = cap.aby, abz = cap.abz;
    let tSeg = ((px - cap.ax) * abx + (py - cap.ay) * aby + (pz - cap.az) * abz) * cap.invAb2;
    if (tSeg < 0.08) tSeg = 0.08; else if (tSeg > 1.0) tSeg = 1.0;
    const qx = cap.ax + tSeg * abx, qy = cap.ay + tSeg * aby, qz = cap.az + tSeg * abz;
    const dxA = px - qx, dyA = py - qy, dzA = pz - qz;
    const rA = cap.r0 + (cap.r1 - cap.r0) * tSeg + margin;
    const dA2 = dxA * dxA + dyA * dyA + dzA * dzA;
    if (dA2 < rA * rA) {
      const dA = Math.sqrt(dA2);
      hit = true;
      // Sternum/cleavage-side escape vector perpendicular to arm axis prevents trapping between arm and ribcage
      const rx0 = refX - qx, ry0 = refY - qy, rz0 = refZ - qz;
      const rDot = (rx0 * abx + ry0 * aby + rz0 * abz) * cap.invAb2;
      const rpx = rx0 - rDot * abx, rpy = ry0 - rDot * aby, rpz = rz0 - rDot * abz;
      const rpLen = Math.sqrt(rpx * rpx + rpy * rpy + rpz * rpz);
      const invR = 1.0 / (rpLen || 1.0);
      const ex = rpx * invR, ey = rpy * invR, ez = rpz * invR;

      let nx, ny, nz;
      if (dA < 1e-5) {
        nx = ex; ny = ey; nz = ez;
      } else {
        const invD = 1.0 / dA;
        const rnx = dxA * invD, rny = dyA * invD, rnz = dzA * invD;
        // Continuous C1 blend toward medial/anterior escape (eliminates discontinuous vertex-splitting spikes!)
        let bEsc = 0.0;
        if (rpLen > 1e-5) {
          const align = rnx * ex + rny * ey + rnz * ez;
          bEsc = 1.0 - smoothstep(-0.15, 0.40, align);
          if (rnz < 0.15) {
            const bBack = Math.min(0.65, (0.15 - rnz) * 0.85);
            if (bBack > bEsc) bEsc = bBack;
          }
        }
        nx = rnx * (1.0 - bEsc) + ex * bEsc;
        ny = rny * (1.0 - bEsc) + ey * bEsc;
        nz = rnz * (1.0 - bEsc) + ez * bEsc;
        const invN = 1.0 / (Math.sqrt(nx * nx + ny * ny + nz * nz) || 1.0);
        nx *= invN; ny *= invN; nz *= invN;
      }
      // Compute displacement along continuous escape normal and clamp per-pass jump for mesh integrity
      const curProj = dxA * nx + dyA * ny + dzA * nz;
      const rawPush = Math.max(0.0, rA - curProj) * wFactor;
      const push = rawPush < 0.0045 ? rawPush : 0.0045;
      const dpx = nx * push;
      arr[o]     += dpx;
      arr[o + 1] += ny * push;
      arr[o + 2] += nz * push + Math.abs(dpx) * 0.20;

      if (velArr) {
        const vn = velArr[o] * nx + velArr[o + 1] * ny + velArr[o + 2] * nz;
        if (vn < 0) {
          velArr[o] -= vn * nx; velArr[o + 1] -= vn * ny; velArr[o + 2] -= vn * nz;
        }
      }
    }
  }
  return hit;
}

function syncPatchParams(p, cooperStretch, cooperCut, sizeScale, firmness = 1.0) {
  if (p._pStretch === cooperStretch && p._pCut === cooperCut && p._pSize === sizeScale && p._pFirm === firmness) return;
  const firstInit = p._pSize < 0;
  p._pStretch = cooperStretch;
  p._pCut = cooperCut;
  p._pSize = sizeScale;
  p._pFirm = firmness;

  const sLin = Math.cbrt(sizeScale);
  const isSmall = sizeScale < 1.0;
  // Fixed-base dome surface grows faster than sLin (~sizeScale^0.44) when volume scales up; compensate skin rest area so large breasts drape under gravity rather than ballooning rigidly
  const sEdge = isSmall ? sLin : Math.pow(sizeScale, 0.44);
  const sGland = isSmall ? sLin : Math.pow(sizeScale, 0.33);
  p._sLin = sLin;
  p._sGland = sGland;
  p._sGland3 = Math.max(0.22, sizeScale);
  p._sNipDuct = isSmall ? Math.pow(sizeScale, 0.24) : sLin;
  // Hydrostatic force (rho * g*h * dA) already scales naturally as L * L^2 = sizeScale; do not double-scale for large sizes
  p._hydroScale = isSmall ? Math.pow(sizeScale, 1.4) : 1.0;
  p._gravScale = isSmall ? (0.42 + 0.58 * sizeScale) : 1.0;
  p._cCollarMul = 1.0 - 0.45 * cooperCut;
  p._volTarget = Math.max(p.vol0 * 0.20, p.vol0 + (sizeScale - 1.0) * BREAST_BASE_VOL);
  if (firstInit) p._volTargetEff = p._volTarget;
  const fHi = firmness > 1.0 ? (firmness - 1.0) : 0.0;
  p._stFactor = (1.0 - 0.55 * cooperStretch) * (1.0 + 0.35 * fHi);
  // Skin thickness does not grow with breast volume -> bending & surface tension must NOT stiffen proportionally to volume (preserves physical Bond number Bo = rho*g*R^2/gamma!)
  p._sLin15 = isSmall ? (sLin * Math.sqrt(sLin)) : (1.0 + 0.12 * (sLin - 1.0));
  const surfAreaScale = isSmall ? (sLin * sLin) : Math.pow(sLin, 0.55);
  const meanArea = p.meanArea0 * surfAreaScale;
  const fSurf = 0.35 + 0.65 * Math.min(firmness, 1.65);
  p._gammaPos = 24.0 * meanArea * 120.0 * fSurf;
  p._gammaConc = 340.0 * meanArea * 120.0 * fSurf;
  p._toeStrain = 0.34 + 0.05 * Math.max(0, sLin - 1.0) + 0.16 * Math.max(cooperStretch, 0.75 * cooperCut);
  p._maxPocket = (0.060 + 0.140 * Math.max(cooperCut, 0.6 * cooperStretch)) * sEdge;

  const nIn = p.nIn, inner3 = p.inner3, wIn = p.wIn, wIn15 = p.wIn15, massSkin = p.massSkin, cutOrder = p.cutOrder;
  const L0_c1 = p.L0_c1, L0_c2 = p.L0_c2, H0_in = p.H0_in;
  const cAlive = p._cAlive, cL1_0 = p._cL1_0, cL1Rest = p._cL1Rest, cL2Rest = p._cL2Rest;
  const cLmax = p._cLmax, cGelF = p._cGelF, cCurvMem = p._cCurvMem, cH0eff = p._cH0eff;
  const cInvMGrav = p._cInvMGrav, cMEff = p._cMEffConst;
  const cInvMEff = p._cInvMEff, cInvMVol = p._cInvMVol, cInvMContact = p._cInvMContact;
  const stMul1 = 0.92 + 0.34 * cooperStretch;
  const stMul2 = 0.94 + 0.34 * cooperStretch;
  const stGel = 1.0 - 0.5 * cooperStretch;
  const invAvgW = p._invAvgW;

  for (let i = 0; i < nIn; i++) {
    const wi = wIn[i];
    const sLoc = 1.0 + (sLin - 1.0) * wi;
    const thr = 1.0 - cutOrder[i];
    const alive = clamp(1.0 - (cooperCut - thr) / 0.22, 0, 1);
    cAlive[i] = alive;
    const l10 = L0_c1[i] * sLoc;
    // Smoothly shorten Cooper's ligaments when firmness > 1.0 (stronger in upper pole), staying in equilibrium with adipose gel
    const upperW = smoothstep(-0.025, 0.055, V0[inner3[i] + 1]);
    const firmLenMul = clamp(1.0 - fHi * (0.030 + 0.080 * upperW), 0.86, 1.0);
    cL1_0[i] = l10 * (0.45 + 0.55 * firmLenMul);
    cL1Rest[i] = l10 * stMul1 * firmLenMul;
    cL2Rest[i] = L0_c2[i] * sLoc * stMul2 * firmLenMul;
    // Keep internal lobes contained inside the skin pouch even when Cooper's ligaments are cut (pure internal skin<->lobe tether transfers full lobe weight to skin)
    cLmax[i] = l10 * (1.50 + 0.55 * (1.0 - alive) + 0.35 * cooperStretch);
    cGelF[i] = (0.22 + 0.78 * alive * stGel) * firmness;
    cCurvMem[i] = 0.55 * (0.20 + 0.80 * alive * stGel);
    cH0eff[i] = isSmall ? (H0_in[i] * sLin) : (H0_in[i] / Math.pow(sLin, 0.65));
    // True adipose mass conservation: total patch mass scales strictly linearly with volume (sizeScale)
    const mScale = Math.max(0.22, isSmall ? (1.0 + (sizeScale - 1.0) * wi) : (1.0 + (sizeScale - 1.0) * wi * invAvgW));
    const mi = massSkin[i] * mScale;
    cInvMGrav[i] = 1.0 / (mi * 1.35);
    cMEff[i] = mi;
    const invMi = 1.0 / mi;
    cInvMEff[i] = invMi;
    cInvMVol[i] = wIn15[i] * invMi;
    cInvMContact[i] = wi * invMi;
  }
  for (let li = 0; li < 6; li++) {
    p._cLobeMass[li] = p.lobeMass[li] * p._sGland3;
    p._cLobeRad[li] = p.lobeRadius[li] * sGland;
  }
  const nE = p.nE, wEdge = p.wEdge, L0 = p.L0;
  const cLr = p._cLrEdge, cInvLr = p._cInvLrEdge;
  const cMinL = p._cEdgeMinL, cMaxL = p._cEdgeMaxL, cMinL2 = p._cEdgeMinL2, cMaxL2 = p._cEdgeMaxL2;
  const maxStretchRatio = 1.58 + 0.18 * Math.max(cooperStretch, cooperCut);
  const minCompressRatio = 0.54;
  for (let ei = 0; ei < nE; ei++) {
    const we = wEdge[ei];
    const lr = Math.max(1e-4, L0[ei] * (1.0 + (sEdge - 1.0) * we) * (1.0 - 0.025 * we));
    cLr[ei] = lr;
    cInvLr[ei] = 1.0 / lr;
    const mn = lr * minCompressRatio;
    const mx = lr * maxStretchRatio;
    cMinL[ei] = mn; cMaxL[ei] = mx;
    cMinL2[ei] = mn * mn; cMaxL2[ei] = mx * mx;
  }
  // Precompute stability-guaranteed momentum-conserving velocity Laplacian edge weights
  const nInE = p.nInE, inELu = p.inELu, inELv = p.inELv, cVLW = p._cVelLapW;
  const alphaHF = 0.062;
  const sumW = p.bufKDiag; sumW.fill(0);
  for (let k = 0; k < nInE; k++) {
    const lu = inELu[k], lv = inELv[k];
    const mu = cMEff[lu], mv = cMEff[lv];
    const w = alphaHF * (mu * mv) / (mu + mv);
    cVLW[k] = w;
    sumW[lu] += w;
    sumW[lv] += w;
  }
  // Cap per-edge weight so sum_j(w_ij) / m_i <= 0.72 for every vertex (guarantees unconditional spectral stability)
  for (let k = 0; k < nInE; k++) {
    const lu = inELu[k], lv = inELv[k];
    const rU = sumW[lu] * cInvMEff[lu];
    const rV = sumW[lv] * cInvMEff[lv];
    const rMax = rU > rV ? rU : rV;
    if (rMax > 0.72) cVLW[k] *= (0.72 / rMax);
  }
  // Precompute minimum safe triangle double-area squared for active degenerate-triangle guard
  const nFP = p.nFP, triCr0 = p.triCr0, cTriMinCr2 = p._cTriMinCr2;
  const areaScale = (isSmall ? (sLin * sLin) : (1.0 + 0.55 * (sEdge * sEdge - 1.0))) * 0.25;
  for (let k = 0; k < nFP; k++) {
    const m = triCr0[k] * areaScale;
    cTriMinCr2[k] = m * m;
  }
  // Precompute scaled minimum hinge opposite-vertex span (zero-dead-zone anti-fold barrier)
  const nH = p.nH, hOppL0 = p.hOppL0, hOppRatio = p.hOppRatio, cHingeMinOpp = p._cHingeMinOpp;
  const hLo0 = p.hLo0, hLo1 = p.hLo1;
  const sOpp = isSmall ? sLin : (1.0 + 0.72 * (sEdge - 1.0));
  p._scEdgeScale = sOpp;
  for (let hi = 0; hi < nH; hi++) {
    const lo0 = hLo0[hi], lo1 = hLo1[hi];
    const wAvg = 0.5 * ((lo0 >= 0 ? wIn[lo0] : 0) + (lo1 >= 0 ? wIn[lo1] : 0));
    const sH = 1.0 + (sOpp - 1.0) * wAvg;
    cHingeMinOpp[hi] = hOppL0[hi] * sH * hOppRatio[hi];
  }
}

// --- Stage A: Exact 1G Gravity/Inertia + Zero-Net-Force Pure Hydrostatic Deformation ---
function patchStepGravity(p, gVec, h) {
  const nFP = p.nFP, fA3 = p.fA3, fB3 = p.fB3, fC3 = p.fC3;
  const fLa3 = p.fLa3, fLb3 = p.fLb3, fLc3 = p.fLc3;
  const ox = p.G_base[0], oy = p.G_base[1], oz = p.G_base[2];
  const gxV = gVec[0], gyV = gVec[1], gzV = gVec[2];
  // Pure internal adipose hydrostatic redistribution (zero-net-force projected using open-surface area reference pressure)
  const rhoHydro = 380.0;
  const hydroCoeff = (rhoHydro * p._hydroScale) / 6.0;
  const fHyd = p.bufGrav; fHyd.fill(0);
  const areaN = p.bufAreaN; areaN.fill(0);

  for (let k = 0; k < nFP; k++) {
    const ia = fA3[k], ib = fB3[k], ic = fC3[k];
    const ax = X[ia] - ox, ay = X[ia + 1] - oy, az = X[ia + 2] - oz;
    const bx = X[ib] - ox, by = X[ib + 1] - oy, bz = X[ib + 2] - oz;
    const cx = X[ic] - ox, cy = X[ic + 1] - oy, cz = X[ic + 2] - oz;
    const bcx = by * cz - bz * cy, bcy = bz * cx - bx * cz, bcz = bx * cy - by * cx;
    const cax = cy * az - cz * ay, cay = cz * ax - cx * az, caz = cx * ay - cy * ax;
    const abx = ay * bz - az * by, aby = az * bx - ax * bz, abz = ax * by - ay * bx;
    const gdot = 0.25 * ((ax + bx + cx) * gxV + (ay + by + cy) * gyV + (az + bz + cz) * gzV);

    const fpRaw = hydroCoeff * gdot;
    const oa = fLa3[k], ob = fLb3[k], oc = fLc3[k];
    if (oa >= 0) {
      fHyd[oa] += fpRaw * bcx; fHyd[oa + 1] += fpRaw * bcy; fHyd[oa + 2] += fpRaw * bcz;
      areaN[oa] += bcx; areaN[oa + 1] += bcy; areaN[oa + 2] += bcz;
    }
    if (ob >= 0) {
      fHyd[ob] += fpRaw * cax; fHyd[ob + 1] += fpRaw * cay; fHyd[ob + 2] += fpRaw * caz;
      areaN[ob] += cax; areaN[ob + 1] += cay; areaN[ob + 2] += caz;
    }
    if (oc >= 0) {
      fHyd[oc] += fpRaw * abx; fHyd[oc + 1] += fpRaw * aby; fHyd[oc + 2] += fpRaw * abz;
      areaN[oc] += abx; areaN[oc + 1] += aby; areaN[oc + 2] += abz;
    }
  }

  // Choose reference hydrostatic pressure p0 so net force along the open-patch area normal is identically zero
  // (eliminates spurious outward +Z blast when large breasts hang below G_base)
  const nIn = p.nIn, inner3 = p.inner3, wIn = p.wIn, mEff = p._cMEffConst, cInvMEff = p._cInvMEff;
  let rawFx = 0, rawFy = 0, rawFz = 0, totAx = 0, totAy = 0, totAz = 0, sumMW = 0;
  for (let i = 0; i < nIn; i++) {
    const o = i * 3, wi = wIn[i];
    rawFx += fHyd[o] * wi; rawFy += fHyd[o + 1] * wi; rawFz += fHyd[o + 2] * wi;
    totAx += areaN[o] * wi; totAy += areaN[o + 1] * wi; totAz += areaN[o + 2] * wi;
    sumMW += mEff[i] * wi;
  }
  const aTot2 = totAx * totAx + totAy * totAy + totAz * totAz;
  const p0 = aTot2 > 1e-12 ? (rawFx * totAx + rawFy * totAy + rawFz * totAz) / aTot2 : 0.0;

  let sumFx = 0, sumFy = 0, sumFz = 0;
  for (let i = 0; i < nIn; i++) {
    const o = i * 3, wi = wIn[i];
    const fx = (fHyd[o]     - p0 * areaN[o])     * wi;
    const fy = (fHyd[o + 1] - p0 * areaN[o + 1]) * wi;
    const fz = (fHyd[o + 2] - p0 * areaN[o + 2]) * wi;
    fHyd[o] = fx; fHyd[o + 1] = fy; fHyd[o + 2] = fz;
    sumFx += fx; sumFy += fy; sumFz += fz;
  }
  const invSumMW = 1.0 / Math.max(1e-8, sumMW);
  const corrAx = sumFx * invSumMW, corrAy = sumFy * invSumMW, corrAz = sumFz * invSumMW;
  const hG = h * p._gravScale;
  const hgX = hG * gxV, hgY = hG * gyV, hgZ = hG * gzV;
  const hCorrX = h * corrAx, hCorrY = h * corrAy, hCorrZ = h * corrAz;

  for (let i = 0; i < nIn; i++) {
    const vi = inner3[i], o = i * 3, wi = wIn[i], hInvM = h * cInvMEff[i];
    V[vi]     += wi * (hgX - hCorrX) + fHyd[o]     * hInvM;
    V[vi + 1] += wi * (hgY - hCorrY) + fHyd[o + 1] * hInvM;
    V[vi + 2] += wi * (hgZ - hCorrZ) + fHyd[o + 2] * hInvM;
  }
  const lvel = p.lvel;
  for (let li = 0; li < 6; li++) {
    const o = li * 3;
    lvel[o] += hgX; lvel[o + 1] += hgY; lvel[o + 2] += hgZ;
  }
}

// --- Stage B1-B3: Mammary Gland Tree, Cooper's Ligaments, Adipose Gel, Collar & Skin Membrane Edges ---
function patchStepGlandCooperEdges(p, firmness, invH) {
  const fI = p.bufFI; fI.fill(0);
  const kDiag = p.bufKDiag; kDiag.fill(0);
  const cDiag = p.bufCDiag; cDiag.fill(0);
  const fL = p.bufFL; fL.fill(0);
  const kL = p.bufKL; kL.fill(0);
  const cL = p.bufCL; cL.fill(0);

  const lp = p.lp, lvel = p.lvel, cLobeMass = p._cLobeMass, cLobeRad = p._cLobeRad;
  const sGland = p._sGland, sNipDuct = p._sNipDuct;

  // 1. Mammary gland tree
  const ductEdges = p.ductEdges, L0_ducts = p.L0_ducts;
  const kDuct = 72.0 * (0.40 + 0.60 * firmness), cDuct = 0.85;
  for (let d = 0; d < ductEdges.length; d += 2) {
    const u = ductEdges[d], v = ductEdges[d + 1];
    const u3 = u * 3, v3 = v * 3;
    const dx = lp[u3] - lp[v3], dy = lp[u3 + 1] - lp[v3 + 1], dz = lp[u3 + 2] - lp[v3 + 2];
    const L = Math.sqrt(dx * dx + dy * dy + dz * dz) || 1e-6;
    const invL = 1.0 / L;
    const nx = dx * invL, ny = dy * invL, nz = dz * invL;
    const vrel = (lvel[u3] - lvel[v3]) * nx + (lvel[u3 + 1] - lvel[v3 + 1]) * ny + (lvel[u3 + 2] - lvel[v3 + 2]) * nz;
    const sDuct = (u === 0) ? sNipDuct : sGland;
    const mPair = (cLobeMass[u] * cLobeMass[v]) / (cLobeMass[u] + cLobeMass[v]);
    const cEff = Math.min(cDuct, 0.45 * mPair * invH);
    const fmag = kDuct * (L - L0_ducts[d >> 1] * sDuct) + cEff * vrel;
    const fx = fmag * nx, fy = fmag * ny, fz = fmag * nz;
    fL[u3] -= fx; fL[u3 + 1] -= fy; fL[u3 + 2] -= fz;
    fL[v3] += fx; fL[v3 + 1] += fy; fL[v3 + 2] += fz;
    kL[u] += kDuct; kL[v] += kDuct;
  }

  const inner3 = p.inner3, mEff = p._cMEffConst;
  const nippleIdx = p.nippleIdx, wNipple = p.wNipple, L0_nipple = p.L0_nipple;
  for (let ni = 0; ni < nippleIdx.length; ni++) {
    const i = nippleIdx[ni];
    const wn = wNipple[i];
    const vi = inner3[i], o = i * 3;
    const dx = X[vi] - lp[0], dy = X[vi + 1] - lp[1], dz = X[vi + 2] - lp[2];
    const L = Math.sqrt(dx * dx + dy * dy + dz * dz) || 1e-6;
    const invL = 1.0 / L;
    const nx = dx * invL, ny = dy * invL, nz = dz * invL;
    const kn = 18.0 * wn, cn = Math.min(0.04 * wn, 0.40 * mEff[i] * invH);
    const vrel = (V[vi] - lvel[0]) * nx + (V[vi + 1] - lvel[1]) * ny + (V[vi + 2] - lvel[2]) * nz;
    const fmag = kn * (L - L0_nipple[i] * sNipDuct) + cn * vrel;
    const fx = fmag * nx, fy = fmag * ny, fz = fmag * nz;
    fI[o] -= fx; fI[o + 1] -= fy; fI[o + 2] -= fz;
    fL[0] += fx; fL[1] += fy; fL[2] += fz;
    kDiag[i] += kn; kL[0] += kn;
  }

  // 2. Cooper's ligaments (Lobe <-> Skin) + Adipose Gel Cushion
  const nIn = p.nIn, wIn = p.wIn, nl1 = p.nl1, nl2 = p.nl2;
  const cAlive = p._cAlive, cL1_0 = p._cL1_0, cL1Rest = p._cL1Rest, cL2Rest = p._cL2Rest;
  const cLmax = p._cLmax, cGelF = p._cGelF, stFactor = p._stFactor;
  for (let i = 0; i < nIn; i++) {
    const vi = inner3[i], o = i * 3, wi = wIn[i];
    const alive = cAlive[i];
    const l1 = nl1[i], n13 = l1 * 3;
    const dx = X[vi] - lp[n13], dy = X[vi + 1] - lp[n13 + 1], dz = X[vi + 2] - lp[n13 + 2];
    const L1 = Math.sqrt(dx * dx + dy * dy + dz * dz) || 1e-6;
    const invL1 = 1.0 / L1;
    const nx = dx * invL1, ny = dy * invL1, nz = dz * invL1;
    const L1_0 = cL1_0[i], L1Rest = cL1Rest[i];
    const vrel1 = (V[vi] - lvel[n13]) * nx + (V[vi + 1] - lvel[n13 + 1]) * ny + (V[vi + 2] - lvel[n13 + 2]) * nz;
    const cCoop = Math.min((0.055 + 0.055 * alive) * wi, 0.35 * mEff[i] * invH);
    let fNet = cCoop * vrel1;
    let kAdd = 0;
    if (L1 > L1Rest && alive > 1e-4) {
      const k1 = 30.0 * stFactor * alive * wi;
      fNet += k1 * (L1 - L1Rest);
      kAdd += k1;
    }
    const comp1 = (L1_0 * 0.96 - L1) * wi;
    if (comp1 > 0) {
      const cStrain = Math.min(2.5, comp1 / (L1_0 > 0.015 ? L1_0 : 0.015));
      const kGel = (20.0 + 60.0 * cStrain) * wi * cGelF[i];
      fNet -= kGel * comp1;
      kAdd += kGel;
    }
    const rL = cLobeRad[l1];
    if (wi > 0.25 && L1 < rL) { fNet -= 100.0 * (rL - L1); kAdd += 100.0; }
    const Lmax = cLmax[i];
    if (L1 > Lmax) { const ke = 22.0 * wi; fNet += ke * (L1 - Lmax); kAdd += ke; }
    const fx = fNet * nx, fy = fNet * ny, fz = fNet * nz;
    fI[o] -= fx; fI[o + 1] -= fy; fI[o + 2] -= fz;
    fL[n13] += fx; fL[n13 + 1] += fy; fL[n13 + 2] += fz;
    if (kAdd > 0) { kDiag[i] += kAdd; kL[l1] += kAdd; }

    if (alive > 1e-4) {
      const l2 = nl2[i], n23 = l2 * 3;
      const d2x = X[vi] - lp[n23], d2y = X[vi + 1] - lp[n23 + 1], d2z = X[vi + 2] - lp[n23 + 2];
      const L2Rest = cL2Rest[i];
      const L2_2 = d2x * d2x + d2y * d2y + d2z * d2z;
      if (L2_2 > L2Rest * L2Rest) {
        const L2 = Math.sqrt(L2_2);
        const k2 = 15.0 * stFactor * alive * wi;
        const fmag = k2 * (L2 - L2Rest) / L2;
        fI[o] -= fmag * d2x; fI[o + 1] -= fmag * d2y; fI[o + 2] -= fmag * d2z;
        fL[n23] += fmag * d2x; fL[n23 + 1] += fmag * d2y; fL[n23 + 2] += fmag * d2z;
        kDiag[i] += k2; kL[l2] += k2;
      }
    }
  }
  const collarIdx = p.collarIdx, kCollar = p.kCollar, colMul = p._cCollarMul;
  for (let ci = 0; ci < collarIdx.length; ci++) {
    const i = collarIdx[ci];
    const vi = inner3[i], o = i * 3, kcCol = kCollar[i] * colMul;
    fI[o]     -= kcCol * (X[vi]     - V0[vi]);
    fI[o + 1] -= kcCol * (X[vi + 1] - V0[vi + 1]);
    fI[o + 2] -= kcCol * (X[vi + 2] - V0[vi + 2]);
    kDiag[i] += kcCol;
  }

  const ox = p.G_base[0], oy = p.G_base[1], oz = p.G_base[2];
  const lobes0 = p.lobes0, maxPocket = p._maxPocket, maxPocket2 = maxPocket * maxPocket;
  for (let li = 0; li < 6; li++) {
    const o = li * 3;
    const rx = ox + (lobes0[o]     - ox) * sGland;
    const ry = oy + (lobes0[o + 1] - oy) * sGland;
    const rz = oz + (lobes0[o + 2] - oz) * sGland;
    const dpx = lp[o] - rx, dpy = lp[o + 1] - ry, dpz = lp[o + 2] - rz;
    const dpr2 = dpx * dpx + dpy * dpy + dpz * dpz;
    if (dpr2 > maxPocket2) {
      const dpr = Math.sqrt(dpr2);
      const fp = 35.0 * (dpr - maxPocket) / dpr;
      fL[o] -= fp * dpx; fL[o + 1] -= fp * dpy; fL[o + 2] -= fp * dpz;
      kL[li] += 35.0;
    }
  }

  // 3. Skin Membrane Edges (with nonlinear-regime-only viscous damping to kill stiff crease ringing)
  const nE = p.nE, eU3 = p.eU3, eV3 = p.eV3, eLu = p.eLu, eLv = p.eLv, eLu3 = p.eLu3, eLv3 = p.eLv3;
  const cLrEdge = p._cLrEdge, cInvLrEdge = p._cInvLrEdge, toeStrain = p._toeStrain;
  const fElast = 0.50 + 0.50 * firmness;
  const kToe = 0.38 * fElast, kJ = 120.0, kComp = 0.42 * fElast;
  for (let ei = 0; ei < nE; ei++) {
    const u = eU3[ei], v = eV3[ei];
    const dx = X[u] - X[v], dy = X[u + 1] - X[v + 1], dz = X[u + 2] - X[v + 2];
    const L = Math.sqrt(dx * dx + dy * dy + dz * dz);
    const Lsafe = L > 1e-5 ? L : 1e-5;
    const Lr = cLrEdge[ei], invLr = cInvLrEdge[ei];
    const strain = (L - Lr) * invLr;
    const lu = eLu[ei], lv = eLv[ei];
    let fmag, ke, cNL = 0;
    if (strain >= 0) {
      const exRaw = strain > toeStrain ? strain - toeStrain : 0;
      const ex = exRaw < 1.5 ? exRaw : (1.5 + 0.5 * (exRaw - 1.5));
      fmag = (kToe * strain + kJ * ex * ex) / Lsafe;
      ke = (kToe + 2.0 * kJ * ex) * invLr;
      if (ex > 0) cNL = 0.045 * ex;
    } else {
      const cexRaw = -strain > 0.32 ? -strain - 0.32 : 0;
      const cex = cexRaw < 0.65 ? cexRaw : 0.65;
      fmag = (kComp * strain - 14.0 * cex * cex) / Lsafe;
      ke = (kComp + 28.0 * cex) * invLr;
      if (cex > 0) cNL = 0.025 * cex;
    }
    if (cNL > 0) {
      const mu = lu >= 0 ? mEff[lu] : 1e6;
      const mv = lv >= 0 ? mEff[lv] : 1e6;
      const mPair = (mu * mv) / (mu + mv);
      const cEff = Math.min(cNL, 0.32 * mPair * invH);
      const vrel = ((V[u] - V[v]) * dx + (V[u + 1] - V[v + 1]) * dy + (V[u + 2] - V[v + 2]) * dz) / (Lsafe * Lsafe);
      fmag += cEff * vrel;
      if (lu >= 0) cDiag[lu] += cEff;
      if (lv >= 0) cDiag[lv] += cEff;
    }
    const ou = eLu3[ei], ov = eLv3[ei];
    const fx = fmag * dx, fy = fmag * dy, fz = fmag * dz;
    if (ou >= 0) { fI[ou] -= fx; fI[ou + 1] -= fy; fI[ou + 2] -= fz; kDiag[lu] += ke; }
    if (ov >= 0) { fI[ov] += fx; fI[ov + 1] += fy; fI[ov + 2] += fz; kDiag[lv] += ke; }
  }
}

// --- Stage B4-B5: Shared Triangle Normals + Hinge Bending + Young-Laplace Curvature ---
// Returns packed active counts: (nActiveDegen << 16) | nActiveFold
function patchStepSurfaceBendCurv(p, firmness) {
  const nIn = p.nIn, inner3 = p.inner3, nFP = p.nFP;
  const fA3 = p.fA3, fB3 = p.fB3, fC3 = p.fC3;
  const triNx = p.bufTriNx, triNy = p.bufTriNy, triNz = p.bufTriNz, triInvL = p.bufTriInvL;
  const cTriMinCr2 = p._cTriMinCr2, activeDegenT = p._activeDegenT;
  let nActiveDegen = 0;

  for (let i = 0; i < nIn; i++) {
    const vi = inner3[i];
    vNrmBuf[vi] = 0; vNrmBuf[vi + 1] = 0; vNrmBuf[vi + 2] = 0;
    ngABuf[vi] = 0; ngABuf[vi + 1] = 0; ngABuf[vi + 2] = 0;
  }
  for (let k = 0; k < nFP; k++) {
    const ia = fA3[k], ib = fB3[k], ic = fC3[k];
    const ax = X[ia], ay = X[ia + 1], az = X[ia + 2];
    const bx = X[ib], by = X[ib + 1], bz = X[ib + 2];
    const cx = X[ic], cy = X[ic + 1], cz = X[ic + 2];
    const ux = bx - ax, uy = by - ay, uz = bz - az;
    const vx = cx - ax, vy = cy - ay, vz = cz - az;
    const crx = uy * vz - uz * vy, cry = uz * vx - ux * vz, crz = ux * vy - uy * vx;
    const cr2 = crx * crx + cry * cry + crz * crz;
    if (cr2 < cTriMinCr2[k]) activeDegenT[nActiveDegen++] = k;
    const invL = 1.0 / Math.sqrt(cr2 + 1e-12);
    const ntx = crx * invL, nty = cry * invL, ntz = crz * invL;
    triNx[k] = ntx; triNy[k] = nty; triNz[k] = ntz;
    triInvL[k] = invL;
    vNrmBuf[ia] += crx; vNrmBuf[ia + 1] += cry; vNrmBuf[ia + 2] += crz;
    vNrmBuf[ib] += crx; vNrmBuf[ib + 1] += cry; vNrmBuf[ib + 2] += crz;
    vNrmBuf[ic] += crx; vNrmBuf[ic + 1] += cry; vNrmBuf[ic + 2] += crz;
    const bcx = bx - cx, bcy = by - cy, bcz = bz - cz;
    const cax = cx - ax, cay = cy - ay, caz = cz - az;
    const abx = ax - bx, aby = ay - by, abz = az - bz;
    ngABuf[ia] += nty * bcz - ntz * bcy; ngABuf[ia + 1] += ntz * bcx - ntx * bcz; ngABuf[ia + 2] += ntx * bcy - nty * bcx;
    ngABuf[ib] += nty * caz - ntz * cay; ngABuf[ib + 1] += ntz * cax - ntx * caz; ngABuf[ib + 2] += ntx * cay - nty * cax;
    ngABuf[ic] += nty * abz - ntz * aby; ngABuf[ic + 1] += ntz * abx - ntx * abz; ngABuf[ic + 2] += ntx * aby - nty * abx;
  }

  // Hinge Bending (uses shared unit normals -> zero redundant cross/sqrt!)
  const fI = p.bufFI, kDiag = p.bufKDiag;
  const nH = p.nH, hTri0 = p.hTri0, hTri1 = p.hTri1, hS0 = p.hS0, hS1 = p.hS1;
  const hU3 = p.hU3, hV3 = p.hV3, hO03 = p.hO03, hO13 = p.hO13;
  const hLu = p.hLu, hLv = p.hLv, hLo0 = p.hLo0, hLo1 = p.hLo1;
  const hLu3 = p.hLu3, hLv3 = p.hLv3, hLo03 = p.hLo03, hLo13 = p.hLo13;
  const dot0Cap = p.dot0Cap, minDotArr = p.minDotArr, imfBendMul = p.imfBendMul;
  const activeFoldH = p._activeFoldH;
  let nActiveFold = 0;
  const kBendBaseScale = p._sLin15 * (0.50 + 0.50 * firmness);

  for (let hIdx = 0; hIdx < nH; hIdx++) {
    const t0 = hTri0[hIdx], t1 = hTri1[hIdx];
    const s0Sign = hS0[hIdx], s1Sign = hS1[hIdx];
    const n0x = triNx[t0] * s0Sign, n0y = triNy[t0] * s0Sign, n0z = triNz[t0] * s0Sign;
    const n1x = triNx[t1] * s1Sign, n1y = triNy[t1] * s1Sign, n1z = triNz[t1] * s1Sign;
    const dot = n0x * n1x + n0y * n1y + n0z * n1z;
    if (dot < minDotArr[hIdx] + 0.05) activeFoldH[nActiveFold++] = hIdx;

    const bendEx = dot0Cap[hIdx] > dot ? (dot0Cap[hIdx] - dot) : 0;
    const kBend = (0.00085 + 0.009 * bendEx) * imfBendMul[hIdx] * kBendBaseScale;
    const u3 = hU3[hIdx], v3 = hV3[hIdx], o03 = hO03[hIdx], o13 = hO13[hIdx];
    const ux0 = X[u3], uy0 = X[u3 + 1], uz0 = X[u3 + 2];
    const ex = X[v3] - ux0, ey = X[v3 + 1] - uy0, ez = X[v3 + 2] - uz0;
    const a0x = X[o03] - ux0, a0y = X[o03 + 1] - uy0, a0z = X[o03 + 2] - uz0;
    const a1x = X[o13] - ux0, a1y = X[o13 + 1] - uy0, a1z = X[o13 + 2] - uz0;

    const invL0 = triInvL[t0], invL1 = triInvL[t1];
    const invL0Eff = invL0 < 1.2e5 ? invL0 : 1.2e5;
    const invL1Eff = invL1 < 1.2e5 ? invL1 : 1.2e5;
    const s0 = -kBend * invL0Eff, s1 = -kBend * invL1Eff;
    const d0x = s0 * (n1x - dot * n0x), d0y = s0 * (n1y - dot * n0y), d0z = s0 * (n1z - dot * n0z);
    const d1x = s1 * (n0x - dot * n1x), d1y = s1 * (n0y - dot * n1y), d1z = s1 * (n0z - dot * n1z);
    const gex = (a0y * d0z - a0z * d0y) + (d1y * a1z - d1z * a1y);
    const gey = (a0z * d0x - a0x * d0z) + (d1z * a1x - d1x * a1z);
    const gez = (a0x * d0y - a0y * d0x) + (d1x * a1y - d1y * a1x);
    const ga0x = d0y * ez - d0z * ey, ga0y = d0z * ex - d0x * ez, ga0z = d0x * ey - d0y * ex;
    const ga1x = ey * d1z - ez * d1y, ga1y = ez * d1x - ex * d1z, ga1z = ex * d1y - ey * d1x;
    const kb = 0.35 * kBend * (ex * ex + ey * ey + ez * ez) * (invL0Eff * invL0Eff + invL1Eff * invL1Eff);
    const ov = hLv3[hIdx], oo0 = hLo03[hIdx], oo1 = hLo13[hIdx], ou = hLu3[hIdx];
    if (ov >= 0)  { fI[ov]  -= gex;  fI[ov + 1]  -= gey;  fI[ov + 2]  -= gez;  kDiag[hLv[hIdx]]  += kb; }
    if (oo0 >= 0) { fI[oo0] -= ga0x; fI[oo0 + 1] -= ga0y; fI[oo0 + 2] -= ga0z; kDiag[hLo0[hIdx]] += kb; }
    if (oo1 >= 0) { fI[oo1] -= ga1x; fI[oo1 + 1] -= ga1y; fI[oo1 + 2] -= ga1z; kDiag[hLo1[hIdx]] += kb; }
    if (ou >= 0)  { fI[ou]  += gex + ga0x + ga1x; fI[ou + 1] += gey + ga0y + ga1y; fI[ou + 2] += gez + ga0z + ga1z; kDiag[hLu[hIdx]] += kb; }
  }

  // Normal-only Young-Laplace + Anti-Flatness Turgor
  const wIn = p.wIn, imfV = p.imfV, cH0eff = p._cH0eff, cCurvMem = p._cCurvMem;
  const gammaPos = p._gammaPos, gammaConc = p._gammaConc;
  for (let i = 0; i < nIn; i++) {
    const vi = inner3[i], o = i * 3, wi = wIn[i];
    const vnx = vNrmBuf[vi], vny = vNrmBuf[vi + 1], vnz = vNrmBuf[vi + 2];
    const invVnl = 1.0 / Math.sqrt(vnx * vnx + vny * vny + vnz * vnz + 1e-14);
    const nx = vnx * invVnl, ny = vny * invVnl, nz = vnz * invVnl;
    const gx = 0.5 * ngABuf[vi], gy = 0.5 * ngABuf[vi + 1], gz = 0.5 * ngABuf[vi + 2];
    const hN = gx * nx + gy * ny + gz * nz;
    const isImfV = imfV[i] === 1;
    const H0eff = cH0eff[i];
    const hFlat = isImfV ? 0 : Math.max(0, hN - 0.35 * (H0eff < 0 ? H0eff : 0));
    const hConc = isImfV ? 0 : Math.max(0, hN - (H0eff > 0 ? H0eff : 0));
    let fN = (gammaPos * (hN - cCurvMem[i] * H0eff) + 0.35 * gammaConc * hFlat + gammaConc * hConc) * wi;
    const fNCap = 12.0 * (0.3 + wi);
    if (fN > fNCap) fN = fNCap; else if (fN < -fNCap) fN = -fNCap;
    const ts = 0.12 * gammaPos * wi;
    fI[o]     += fN * nx + ts * (gx - hN * nx);
    fI[o + 1] += fN * ny + ts * (gy - hN * ny);
    fI[o + 2] += fN * nz + ts * (gz - hN * nz);
    kDiag[i] += (gammaPos + (hFlat > 0 ? 0.35 * gammaConc : 0) + (hConc > 0 ? gammaConc : 0)) * 3.5 * wi;
  }
  return (nActiveDegen << 16) | nActiveFold;
}

// --- Stage B6 + C: Touch, Bra Support, Implicit Velocity Update, Velocity Laplacian & Lobes ---
function patchStepTouchBraAndIntegrate(p, sizeScale, touch, braSupport, braGather, braShAnc, h, damp, dampRel, rod = null, invH = 0) {
  const nIn = p.nIn, inner3 = p.inner3, wIn = p.wIn, side = p.side;
  const fI = p.bufFI, kDiag = p.bufKDiag, cDiag = p.bufCDiag;
  const fL = p.bufFL, kL = p.bufKL, cL = p.bufCL;
  const lp = p.lp, lvel = p.lvel, cLobeMass = p._cLobeMass, cLobeRad = p._cLobeRad;
  const ox = p.G_base[0], oy = p.G_base[1], oz = p.G_base[2];

  // Interactive touch spring-damper (implicit damping via cDiag/cL)
  if (touch && touch.active && touch.side === side && touch.weights) {
    const tx = touch.target[0], ty = touch.target[1], tz = touch.target[2];
    const tw = touch.weights, toff = touch.offsets;
    const kTouchBase = 175.0, cTouchBase = 1.65;
    for (let i = 0; i < nIn; i++) {
      const wt = tw[i];
      if (wt > 1e-4) {
        const vi = inner3[i], o = i * 3;
        const kT = kTouchBase * wt;
        fI[o]     += kT * (tx + toff[o]     - X[vi]);
        fI[o + 1] += kT * (ty + toff[o + 1] - X[vi + 1]);
        fI[o + 2] += kT * (tz + toff[o + 2] - X[vi + 2]);
        kDiag[i]  += kT;
        cDiag[i]  += cTouchBase * wt;
      }
    }
    if (touch.lobeWeights) {
      const lw = touch.lobeWeights, loff = touch.lobeOffsets;
      for (let li = 0; li < 6; li++) {
        const wt = lw[li];
        if (wt > 1e-4) {
          const o = li * 3, kTL = 48.0 * wt;
          fL[o]     += kTL * (tx + loff[o]     - lp[o]);
          fL[o + 1] += kTL * (ty + loff[o + 1] - lp[o + 1]);
          fL[o + 2] += kTL * (tz + loff[o + 2] - lp[o + 2]);
          kL[li]    += kTL;
          cL[li]    += 0.55 * wt;
        }
      }
    }
  }

  // Biomechanically coupled bra support
  if ((braSupport > 1e-4 || braGather > 1e-4) && typeof BRA !== 'undefined') {
    const bSup = braSupport || 0.0;
    const bGat = braGather || 0.0;
    if (!p._braMaskInit) {
      p._braMaskInit = true;
      p._braCupMask = new Float64Array(nIn);
      p._braWireW   = new Float64Array(nIn);
      p._braStrapW  = new Float64Array(nIn);
      p._braLatW    = new Float64Array(nIn);
      p._braStrapL0 = new Float64Array(nIn);
      const ancRest = new Float64Array(3);
      BRA.getShoulderAnchor(side, ancRest);
      const actList = [];
      for (let i = 0; i < nIn; i++) {
        const vi = inner3[i];
        const rx = V0_REST[vi], ry = V0_REST[vi + 1], rz = V0_REST[vi + 2];
        const phi = Math.atan2(Math.abs(rx), Math.max(1e-4, rz - 0.015));
        const yT = BRA.braTopY(phi), yB = BRA.braBotY(phi);
        const mask = smoothstep(yT + 0.004, yT - 0.006, ry) * smoothstep(yB - 0.008, yB + 0.004, ry);
        p._braCupMask[i] = mask;
        const vCup = clamp((ry - yB) / Math.max(0.02, yT - yB), 0, 1);
        p._braWireW[i] = mask * smoothstep(0.64, 0.10, vCup);
        p._braLatW[i] = mask * smoothstep(0.035, 0.105, Math.abs(rx));
        const angDist = Math.abs(phi - 0.24 * Math.PI);
        p._braStrapW[i] = mask * smoothstep(0.25, 0.85, vCup) * Math.exp(-(angDist * angDist) / (0.18 * 0.18));
        const dxS = ancRest[0] - rx, dyS = ancRest[1] - ry, dzS = ancRest[2] - rz;
        p._braStrapL0[i] = Math.sqrt(dxS * dxS + dyS * dyS + dzS * dzS);
        if (mask >= 1e-4 && wIn[i] >= 0.04) actList.push(i);
      }
      p._braActIdx = new Int32Array(actList);
    }

    const sLinB = p._sLin, massBoost = Math.max(1.0, sizeScale);
    const cupMask = p._braCupMask, wireW = p._braWireW, latW = p._braLatW, strapW = p._braStrapW, strapL0 = p._braStrapL0;
    const braActIdx = p._braActIdx;
    let shX, shY, shZ;
    if (braShAnc) {
      shX = braShAnc[0]; shY = braShAnc[1]; shZ = braShAnc[2];
    } else {
      const shAnc = p._braShAnc || (p._braShAnc = new Float64Array(3));
      BRA.getShoulderAnchor(side, shAnc);
      shX = shAnc[0]; shY = shAnc[1]; shZ = shAnc[2];
    }

    const kWire  = 46.0 * bSup * massBoost;
    const kCup   = 18.0 * bSup * Math.sqrt(massBoost);
    const kStrap = 26.0 * bSup * Math.sqrt(massBoost);
    const kGat   = 16.0 * bGat * massBoost;
    const cFab   = 0.12 * bSup;
    const gatherX = -side * (0.002 * bSup + 0.022 * bGat) * sLinB;
    const gatherZ = 0.007 * bGat * sLinB;
    const wireLiftY = (0.0085 * bSup + 0.004 * bGat) * sLinB;
    const cupPlayX = 0.007 * sLinB; // Natural lateral play inside cup before outer side-panel engages
    const strapLenMul = 1.0 - 0.035 * bSup;

    for (let bi = 0; bi < braActIdx.length; bi++) {
      const i = braActIdx[bi];
      const mCup = cupMask[i], wi = wIn[i];
      const vi = inner3[i], o = i * 3;
      const sLoc = 1.0 + (sLinB - 1.0) * wi;
      const px = X[vi], py = X[vi + 1], pz = X[vi + 2];
      const txRest = ox + (V0[vi]  - ox) * sLoc;
      const tx = txRest + gatherX * wi;
      const ty = oy + (V0[vi + 1] - oy) * sLoc + wireLiftY * wi;
      const tz = oz + (V0[vi + 2] - oz) * sLoc + gatherZ * wi;

      const ww = wireW[i] * wi;
      if (ww > 1e-4 && bSup > 1e-4) {
        const sagY = ty - py;
        if (sagY > 0) { const kw = kWire * ww; fI[o + 1] += kw * sagY; kDiag[i] += kw; }
        // Underwire lateral rim prevents spillover past natural chest border without stacking onto gatherX
        const wireOut = (px - txRest) * side;
        if (wireOut > 0) { const kwL = kWire * 0.28 * ww; fI[o] -= side * kwL * wireOut; kDiag[i] += kwL; }
      }
      if (bGat > 1e-4) {
        const lw = (0.30 * mCup + 0.70 * latW[i]) * wi;
        const latErr = (px - tx) * side;
        if (latErr > 0) { const kg = kGat * lw; fI[o] -= side * kg * latErr; fI[o + 2] += kg * latErr * 0.25; kDiag[i] += kg; }
      }
      if (bSup > 1e-4) {
        const dxC = px - tx, dzC = pz - tz;
        const outZ = dzC > 0 ? dzC : 0;
        const latCupEx = dxC * side - cupPlayX;
        const kc = kCup * mCup * wi;
        if (latCupEx > 0) { const kcX = kc * 0.32; fI[o] -= side * kcX * latCupEx; kDiag[i] += kcX; }
        fI[o + 2] -= kc * outZ;
        kDiag[i]  += kc;
        cDiag[i]  += cFab * mCup * wi;

        const sw = strapW[i] * wi;
        if (sw > 1e-4) {
          const sx = shX - px, sy = shY - py, sz = shZ - pz;
          const sLen = Math.sqrt(sx * sx + sy * sy + sz * sz) || 1e-6;
          const lRest = strapL0[i] * strapLenMul;
          if (sLen > lRest) {
            const ks = kStrap * sw;
            const fmag = ks * (sLen - lRest) / sLen;
            fI[o] += fmag * sx; fI[o + 1] += fmag * sy; fI[o + 2] += fmag * sz;
            kDiag[i] += ks;
          }
        }
      }
    }

    // Internal lobes are primarily carried by skin/Cooper coupling; keep only gentle underwire lift support
    // (no direct rigid lateral pinning of internal glands to world coordinates)
    const lobes0 = p.lobes0, sGland = p._sGland;
    const kLobeWire = 16.0 * bSup * massBoost, cLobeFab = 0.05 * bSup;
    for (let li = 0; li < 6; li++) {
      const o = li * 3;
      const ry = oy + (lobes0[o + 1] - oy) * sGland + wireLiftY * 0.85;
      const sagY = ry - lp[o + 1];
      if (sagY > 0 && bSup > 1e-4) { fL[o + 1] += kLobeWire * sagY; kL[li] += kLobeWire; }
      if (bSup > 1e-4) cL[li] += cLobeFab;
    }
  }

  // COM-split unconditionally stable diagonal implicit velocity update
  const mEff = p._cMEffConst, cInvMEff = p._cInvMEff;
  let mTot = 0, cmVx = 0, cmVy = 0, cmVz = 0;
  for (let i = 0; i < nIn; i++) {
    const mi = mEff[i], vi = inner3[i];
    mTot += mi; cmVx += mi * V[vi]; cmVy += mi * V[vi + 1]; cmVz += mi * V[vi + 2];
  }
  for (let li = 0; li < 6; li++) {
    const ml = cLobeMass[li], o = li * 3;
    mTot += ml; cmVx += ml * lvel[o]; cmVy += ml * lvel[o + 1]; cmVz += ml * lvel[o + 2];
  }
  const invMTot = 1.0 / mTot;
  cmVx *= invMTot; cmVy *= invMTot; cmVz *= invMTot;
  const cmVxD = cmVx * damp, cmVyD = cmVy * damp, cmVzD = cmVz * damp;
  const h2 = h * h;

  // COM-split unconditionally stable symplectic velocity update (zero artificial relative-velocity damping!)
  const xPrev = p.bufXPrev;
  for (let i = 0; i < nIn; i++) {
    const vi = inner3[i], o = i * 3, mi = mEff[i];
    xPrev[o] = X[vi]; xPrev[o + 1] = X[vi + 1]; xPrev[o + 2] = X[vi + 2];
    const mK = mi + h2 * kDiag[i];
    const invD = 1.0 / (mK + h * cDiag[i]);
    const mKDR = mK * dampRel;
    V[vi]     = (mK * cmVxD + mKDR * (V[vi]     - cmVx) + h * fI[o])     * invD;
    V[vi + 1] = (mK * cmVyD + mKDR * (V[vi + 1] - cmVy) + h * fI[o + 1]) * invD;
    V[vi + 2] = (mK * cmVzD + mKDR * (V[vi + 2] - cmVz) + h * fI[o + 2]) * invD;
  }

  // Stage C: Momentum-Conserving High-Frequency Velocity Laplacian
  const dvAcc = p.bufDvAcc; dvAcc.fill(0);
  const nInE = p.nInE, inEU3 = p.inEU3, inEV3 = p.inEV3, inELu3 = p.inELu3, inELv3 = p.inELv3, cVelLapW = p._cVelLapW;
  for (let k = 0; k < nInE; k++) {
    const u3 = inEU3[k], v3 = inEV3[k], w = cVelLapW[k];
    const dvx = w * (V[v3] - V[u3]), dvy = w * (V[v3 + 1] - V[u3 + 1]), dvz = w * (V[v3 + 2] - V[u3 + 2]);
    const lu3 = inELu3[k], lv3 = inELv3[k];
    dvAcc[lu3] += dvx; dvAcc[lu3 + 1] += dvy; dvAcc[lu3 + 2] += dvz;
    dvAcc[lv3] -= dvx; dvAcc[lv3 + 1] -= dvy; dvAcc[lv3 + 2] -= dvz;
  }
  let pMinX = 1e9, pMaxX = -1e9, pMinY = 1e9, pMaxY = -1e9, pMinZ = 1e9, pMaxZ = -1e9;
  for (let i = 0; i < nIn; i++) {
    const vi = inner3[i], o = i * 3, invM = cInvMEff[i];
    let vx = V[vi] + dvAcc[o] * invM;
    let vy = V[vi + 1] + dvAcc[o + 1] * invM;
    let vz = V[vi + 2] + dvAcc[o + 2] * invM;
    const vm2 = vx * vx + vy * vy + vz * vz;
    if (vm2 > 9.0) { const s = 3.0 / Math.sqrt(vm2); vx *= s; vy *= s; vz *= s; }
    V[vi] = vx; V[vi + 1] = vy; V[vi + 2] = vz;
    const nx = X[vi] + h * vx, ny = X[vi + 1] + h * vy, nz = X[vi + 2] + h * vz;
    X[vi] = nx; X[vi + 1] = ny; X[vi + 2] = nz;
    if (nx < pMinX) pMinX = nx; if (nx > pMaxX) pMaxX = nx;
    if (ny < pMinY) pMinY = ny; if (ny > pMaxY) pMaxY = ny;
    if (nz < pMinZ) pMinZ = nz; if (nz > pMaxZ) pMaxZ = nz;
  }

  // Integrate mammary lobes + capsule/ribcage/lobe-lobe incompressibility
  for (let li = 0; li < 6; li++) {
    const ml = cLobeMass[li], o = li * 3;
    const mKL = ml + h2 * kL[li];
    const invD = 1.0 / (mKL + h * cL[li]);
    const mKLDR = mKL * dampRel;
    let vx = (mKL * cmVxD + mKLDR * (lvel[o]     - cmVx) + h * fL[o])     * invD;
    let vy = (mKL * cmVyD + mKLDR * (lvel[o + 1] - cmVy) + h * fL[o + 1]) * invD;
    let vz = (mKL * cmVzD + mKLDR * (lvel[o + 2] - cmVz) + h * fL[o + 2]) * invD;
    const vm2 = vx * vx + vy * vy + vz * vz;
    if (vm2 > 9.0) { const s = 3.0 / Math.sqrt(vm2); vx *= s; vy *= s; vz *= s; }
    lvel[o] = vx; lvel[o + 1] = vy; lvel[o + 2] = vz;
    lp[o] += h * vx; lp[o + 1] += h * vy; lp[o + 2] += h * vz;
    projectArmCapsules(lp, o, cLobeRad[li] * 0.58, 1.0, 0.0, oy, oz + 0.055, lvel);
    if (rod !== null) projectRodOnPoint(lp, o, rod, cLobeRad[li] * 0.52, lvel, invH);
    projectRibcage3D(lp, o, cLobeRad[li] * 0.72, lvel);
  }
  for (let a = 0; a < 6; a++) {
    const oa = a * 3, ra = cLobeRad[a];
    for (let b = a + 1; b < 6; b++) {
      const ob = b * 3, rMin = (ra + cLobeRad[b]) * 0.78;
      const dx = lp[oa] - lp[ob], dy = lp[oa + 1] - lp[ob + 1], dz = lp[oa + 2] - lp[ob + 2];
      const d2 = dx * dx + dy * dy + dz * dz;
      if (d2 < rMin * rMin && d2 > 1e-10) {
        const d = Math.sqrt(d2), push = 0.18 * (rMin - d) / d;
        lp[oa] += dx * push; lp[oa + 1] += dy * push; lp[oa + 2] += dz * push;
        lp[ob] -= dx * push; lp[ob + 1] -= dy * push; lp[ob + 2] -= dz * push;
      }
    }
  }

  const cap0 = armCaps[0], cap1 = armCaps[1], padP = 0.015;
  return !(pMaxX + padP < cap0.minX || pMinX - padP > cap0.maxX ||
           pMaxY + padP < cap0.minY || pMinY - padP > cap0.maxY ||
           pMaxZ + padP < cap0.minZ || pMinZ - padP > cap0.maxZ) ||
         !(pMaxX + padP < cap1.minX || pMinX - padP > cap1.maxX ||
           pMaxY + padP < cap1.minY || pMinY - padP > cap1.maxY ||
           pMaxZ + padP < cap1.minZ || pMinZ - padP > cap1.maxZ);
}

// Lightweight XPBD edge strain limiter (zero-sqrt early-out for healthy edges; optional inelastic xPrev absorption)
function patchLimitEdgeStrain(p, stiff, maxStep, xPrev = null, absorb = 0) {
  const nE = p.nE, eU3 = p.eU3, eV3 = p.eV3, eLu = p.eLu, eLv = p.eLv;
  const cEdgeMinL2 = p._cEdgeMinL2, cEdgeMaxL2 = p._cEdgeMaxL2;
  const cEdgeMinL = p._cEdgeMinL, cEdgeMaxL = p._cEdgeMaxL, cInvMEff = p._cInvMEff;
  let anyViol = false;
  for (let ei = 0; ei < nE; ei++) {
    const u = eU3[ei], v = eV3[ei];
    const dx = X[u] - X[v], dy = X[u + 1] - X[v + 1], dz = X[u + 2] - X[v + 2];
    const d2 = dx * dx + dy * dy + dz * dz;
    if (d2 >= cEdgeMinL2[ei] && d2 <= cEdgeMaxL2[ei]) continue;
    const lu = eLu[ei], lv = eLv[ei];
    const wu = lu >= 0 ? cInvMEff[lu] : 0;
    const wv = lv >= 0 ? cInvMEff[lv] : 0;
    const wSum = wu + wv;
    if (wSum < 1e-12) continue;
    const L = Math.sqrt(d2);
    if (L < 1e-7) continue;
    anyViol = true;
    const target = d2 < cEdgeMinL2[ei] ? cEdgeMinL[ei] : cEdgeMaxL[ei];
    let corr = stiff * (L - target) / wSum;
    const maxC = maxStep * wSum;
    if (corr > maxC) corr = maxC; else if (corr < -maxC) corr = -maxC;
    const f = corr / L;
    if (lu >= 0) {
      const s = f * wu;
      X[u] -= s * dx; X[u + 1] -= s * dy; X[u + 2] -= s * dz;
      if (xPrev && absorb > 0) { const o = lu * 3; xPrev[o] += (X[u] - xPrev[o]) * absorb; xPrev[o + 1] += (X[u + 1] - xPrev[o + 1]) * absorb; xPrev[o + 2] += (X[u + 2] - xPrev[o + 2]) * absorb; }
    }
    if (lv >= 0) {
      const s = f * wv;
      X[v] += s * dx; X[v + 1] += s * dy; X[v + 2] += s * dz;
      if (xPrev && absorb > 0) { const o = lv * 3; xPrev[o] += (X[v] - xPrev[o]) * absorb; xPrev[o + 1] += (X[v + 1] - xPrev[o + 1]) * absorb; xPrev[o + 2] += (X[v + 2] - xPrev[o + 2]) * absorb; }
    }
  }
  return anyViol;
}

// Full-patch degenerate/sliver triangle altitude recovery (fast early-out; strictly contracting xPrev damping)
function patchRescueSliverTriangles(p, xPrev = null) {
  const nFP = p.nFP, cTriMinCr2 = p._cTriMinCr2, wIn = p.wIn;
  const fA3 = p.fA3, fB3 = p.fB3, fC3 = p.fC3, fLa = p.fLa, fLb = p.fLb, fLc = p.fLc;
  const gxB = p.G_base[0], gyB = p.G_base[1], gzB = p.G_base[2];
  for (let k = 0; k < nFP; k++) {
    const ia = fA3[k], ib = fB3[k], ic = fC3[k];
    const ax = X[ia], ay = X[ia + 1], az = X[ia + 2];
    const bx = X[ib], by = X[ib + 1], bz = X[ib + 2];
    const cx = X[ic], cy = X[ic + 1], cz = X[ic + 2];
    const abx = bx - ax, aby = by - ay, abz = bz - az;
    const acx = cx - ax, acy = cy - ay, acz = cz - az;
    const crx = aby * acz - abz * acy, cry = abz * acx - abx * acz, crz = abx * acy - aby * acx;
    const cr2 = crx * crx + cry * cry + crz * crz;
    const minCr2 = cTriMinCr2[k];
    if (cr2 >= minCr2) continue;

    // Identify longest edge and push its opposite apex (and gently base) to restore healthy altitude
    const lAB2 = abx * abx + aby * aby + abz * abz;
    const lAC2 = acx * acx + acy * acy + acz * acz;
    const bcx = cx - bx, bcy = cy - by, bcz = cz - bz;
    const lBC2 = bcx * bcx + bcy * bcy + bcz * bcz;
    let p0, p1, pOpp, l0, l1, lOpp;
    if (lAB2 >= lAC2 && lAB2 >= lBC2) { p0 = ia; p1 = ib; pOpp = ic; l0 = fLa[k]; l1 = fLb[k]; lOpp = fLc[k]; }
    else if (lAC2 >= lBC2)            { p0 = ia; p1 = ic; pOpp = ib; l0 = fLa[k]; l1 = fLc[k]; lOpp = fLb[k]; }
    else                              { p0 = ib; p1 = ic; pOpp = ia; l0 = fLb[k]; l1 = fLc[k]; lOpp = fLa[k]; }

    const ex = X[p1] - X[p0], ey = X[p1 + 1] - X[p0 + 1], ez = X[p1 + 2] - X[p0 + 2];
    const e2 = ex * ex + ey * ey + ez * ez;
    if (e2 < 1e-10) continue;
    const ox = X[pOpp] - X[p0], oy = X[pOpp + 1] - X[p0 + 1], oz = X[pOpp + 2] - X[p0 + 2];
    const tProj = (ox * ex + oy * ey + oz * ez) / e2;
    let hx = ox - tProj * ex, hy = oy - tProj * ey, hz = oz - tProj * ez;
    let hLen = Math.sqrt(hx * hx + hy * hy + hz * hz);
    const eLen = Math.sqrt(e2);
    const targetH = Math.sqrt(minCr2) / eLen;
    if (hLen < targetH) {
      if (hLen < 1e-6) {
        // Collinear fallback: lift perpendicular to edge in outward base-to-vertex direction
        const rx = X[pOpp] - gxB, ry = X[pOpp + 1] - gyB, rz = X[pOpp + 2] - gzB;
        const rDot = (rx * ex + ry * ey + rz * ez) / e2;
        hx = rx - rDot * ex; hy = ry - rDot * ey; hz = rz - rDot * ez;
        hLen = Math.sqrt(hx * hx + hy * hy + hz * hz);
        if (hLen < 1e-6) continue;
      }
      const mOpp = lOpp >= 0 ? (wIn[lOpp] < 0.08 ? wIn[lOpp] / 0.08 : 1.0) : 0;
      const m0   = l0   >= 0 ? (wIn[l0]   < 0.08 ? wIn[l0]   / 0.08 : 1.0) : 0;
      const m1   = l1   >= 0 ? (wIn[l1]   < 0.08 ? wIn[l1]   / 0.08 : 1.0) : 0;
      const push = Math.min(0.0024, 0.45 * (targetH - hLen)) / hLen;
      if (mOpp > 0.01) {
        const s = push * 0.72 * mOpp;
        X[pOpp] += hx * s; X[pOpp + 1] += hy * s; X[pOpp + 2] += hz * s;
        if (xPrev) { const o = lOpp * 3; xPrev[o] += (X[pOpp] - xPrev[o]) * 0.55; xPrev[o + 1] += (X[pOpp + 1] - xPrev[o + 1]) * 0.55; xPrev[o + 2] += (X[pOpp + 2] - xPrev[o + 2]) * 0.55; }
      }
      if (m0 > 0.01) {
        const s = -push * 0.14 * m0;
        X[p0] += hx * s; X[p0 + 1] += hy * s; X[p0 + 2] += hz * s;
        if (xPrev) { const o = l0 * 3; xPrev[o] += (X[p0] - xPrev[o]) * 0.35; xPrev[o + 1] += (X[p0 + 1] - xPrev[o + 1]) * 0.35; xPrev[o + 2] += (X[p0 + 2] - xPrev[o + 2]) * 0.35; }
      }
      if (m1 > 0.01) {
        const s = -push * 0.14 * m1;
        X[p1] += hx * s; X[p1 + 1] += hy * s; X[p1 + 2] += hz * s;
        if (xPrev) { const o = l1 * 3; xPrev[o] += (X[p1] - xPrev[o]) * 0.35; xPrev[o + 1] += (X[p1 + 1] - xPrev[o + 1]) * 0.35; xPrev[o + 2] += (X[p1 + 2] - xPrev[o + 2]) * 0.35; }
      }
    }
  }
}

// Dead-Zone-Free Full-Patch Anti-Fold Solver:
// Combines bounded dihedral relaxation + opposite-vertex hinge-span separation so 180-deg hairpin
// folds (where dihedral gradient n1 - dot*n0 vanishes!) are cleanly unfolded with zero explosion.
function patchEnforceAntiFold(p, maxStep, xPrev) {
  const nH = p.nH, nIn = p.nIn, inner3 = p.inner3, wIn = p.wIn;
  const minDotArr = p.minDotArr, cHingeMinOpp = p._cHingeMinOpp;
  const hU3 = p.hU3, hV3 = p.hV3, hO03 = p.hO03, hO13 = p.hO13;
  const hLu = p.hLu, hLv = p.hLv, hLo0 = p.hLo0, hLo1 = p.hLo1;
  const hLu3 = p.hLu3, hLv3 = p.hLv3, hLo03 = p.hLo03, hLo13 = p.hLo13;
  const dXf = p.bufDXf, foldHit = p._foldHit;
  const gxB = p.G_base[0], gyB = p.G_base[1], gzB = p.G_base[2];
  let anyFold = false;
  dXf.fill(0); foldHit.fill(0);

  for (let hIdx = 0; hIdx < nH; hIdx++) {
    const u3 = hU3[hIdx], v3 = hV3[hIdx], o03 = hO03[hIdx], o13 = hO13[hIdx];
    const ux0 = X[u3], uy0 = X[u3 + 1], uz0 = X[u3 + 2];
    const ex = X[v3] - ux0, ey = X[v3 + 1] - uy0, ez = X[v3 + 2] - uz0;
    const a0x = X[o03] - ux0, a0y = X[o03 + 1] - uy0, a0z = X[o03 + 2] - uz0;
    const a1x = X[o13] - ux0, a1y = X[o13 + 1] - uy0, a1z = X[o13 + 2] - uz0;
    const c0x = ey * a0z - ez * a0y, c0y = ez * a0x - ex * a0z, c0z = ex * a0y - ey * a0x;
    const c1x = a1y * ez - a1z * ey, c1y = a1z * ex - a1x * ez, c1z = a1x * ey - a1y * ex;
    const l0_2 = c0x * c0x + c0y * c0y + c0z * c0z;
    const l1_2 = c1x * c1x + c1y * c1y + c1z * c1z;
    if (l0_2 < 1e-13 || l1_2 < 1e-13) continue;
    const c0c1 = c0x * c1x + c0y * c1y + c0z * c1z;
    const minDot = minDotArr[hIdx];
    if (minDot <= 0 && c0c1 >= 0) continue;
    const l0 = Math.sqrt(l0_2), l1 = Math.sqrt(l1_2);
    if (c0c1 >= minDot * l0 * l1) continue;

    anyFold = true;
    const invL0 = 1.0 / l0, invL1 = 1.0 / l1;
    const n0x = c0x * invL0, n0y = c0y * invL0, n0z = c0z * invL0;
    const n1x = c1x * invL1, n1y = c1y * invL1, n1z = c1z * invL1;
    const dot = c0c1 * invL0 * invL1;
    const viol = minDot - dot;

    const lu = hLu[hIdx], lv = hLv[hIdx], lo0 = hLo0[hIdx], lo1 = hLo1[hIdx];
    const mU  = lu  >= 0 ? (wIn[lu]  < 0.08 ? wIn[lu]  / 0.08 : 1.0) : 0;
    const mV  = lv  >= 0 ? (wIn[lv]  < 0.08 ? wIn[lv]  / 0.08 : 1.0) : 0;
    const mO0 = lo0 >= 0 ? (wIn[lo0] < 0.08 ? wIn[lo0] / 0.08 : 1.0) : 0;
    const mO1 = lo1 >= 0 ? (wIn[lo1] < 0.08 ? wIn[lo1] / 0.08 : 1.0) : 0;
    const ou = hLu3[hIdx], ov = hLv3[hIdx], oo0 = hLo03[hIdx], oo1 = hLo13[hIdx];

    // 1) Dihedral unfolding gradient (bounded by boundary mask mX <= 1.0, never dividing by tiny wIn)
    const d0x = (n1x - dot * n0x) * invL0, d0y = (n1y - dot * n0y) * invL0, d0z = (n1z - dot * n0z) * invL0;
    const d1x = (n0x - dot * n1x) * invL1, d1y = (n0y - dot * n1y) * invL1, d1z = (n0z - dot * n1z) * invL1;
    const go0x = d0y * ez - d0z * ey, go0y = d0z * ex - d0x * ez, go0z = d0x * ey - d0y * ex;
    const go1x = ey * d1z - ez * d1y, go1y = ez * d1x - ex * d1z, go1z = ex * d1y - ey * d1x;
    const gvx = (a0y * d0z - a0z * d0y) + (d1y * a1z - d1z * a1y);
    const gvy = (a0z * d0x - a0x * d0z) + (d1z * a1x - d1x * a1z);
    const gvz = (a0x * d0y - a0y * d0x) + (d1x * a1y - d1y * a1x);
    const gux = -(gvx + go0x + go1x), guy = -(gvy + go0y + go1y), guz = -(gvz + go0z + go1z);
    const den = mU  * (gux  * gux  + guy  * guy  + guz  * guz) +
                mV  * (gvx  * gvx  + gvy  * gvy  + gvz  * gvz) +
                mO0 * (go0x * go0x + go0y * go0y + go0z * go0z) +
                mO1 * (go1x * go1x + go1y * go1y + go1z * go1z) + 1e-4;
    const lamF = (dot < -0.50 ? 0.42 : 0.28) * viol / den;
    if (mU  > 0.01) { const s = lamF * mU;  dXf[ou]  += s * gux;  dXf[ou + 1]  += s * guy;  dXf[ou + 2]  += s * guz;  foldHit[lu]++; }
    if (mV  > 0.01) { const s = lamF * mV;  dXf[ov]  += s * gvx;  dXf[ov + 1]  += s * gvy;  dXf[ov + 2]  += s * gvz;  foldHit[lv]++; }
    if (mO0 > 0.01) { const s = lamF * mO0; dXf[oo0] += s * go0x; dXf[oo0 + 1] += s * go0y; dXf[oo0 + 2] += s * go0z; foldHit[lo0]++; }
    if (mO1 > 0.01) { const s = lamF * mO1; dXf[oo1] += s * go1x; dXf[oo1 + 1] += s * go1y; dXf[oo1 + 2] += s * go1z; foldHit[lo1]++; }

    // 2) Zero-Dead-Zone Opposite-Vertex Span Separation (breaks 180-deg flat fold lock!)
    const dxO = X[o03] - X[o13], dyO = X[o03 + 1] - X[o13 + 1], dzO = X[o03 + 2] - X[o13 + 2];
    const dOpp2 = dxO * dxO + dyO * dyO + dzO * dzO;
    const minOpp = cHingeMinOpp[hIdx];
    if (dOpp2 < minOpp * minOpp) {
      const dOpp = Math.sqrt(dOpp2);
      let sx, sy, sz;
      if (dOpp > 1e-4) {
        const invO = 1.0 / dOpp;
        sx = dxO * invO; sy = dyO * invO; sz = dzO * invO;
      } else {
        sx = n0x + n1x; sy = n0y + n1y; sz = n0z + n1z;
        let sl = Math.sqrt(sx * sx + sy * sy + sz * sz);
        if (sl < 1e-4) {
          sx = ux0 + 0.5 * ex - gxB; sy = uy0 + 0.5 * ey - gyB; sz = uz0 + 0.5 * ez - gzB;
          sl = Math.sqrt(sx * sx + sy * sy + sz * sz) || 1.0;
        }
        sx /= sl; sy /= sl; sz /= sl;
      }
      const pushO = Math.min(maxStep, 0.62 * (minOpp - dOpp));
      if (mO0 > 0.01) { const s =  0.5 * pushO * mO0; dXf[oo0] += sx * s; dXf[oo0 + 1] += sy * s; dXf[oo0 + 2] += sz * s; foldHit[lo0]++; }
      if (mO1 > 0.01) { const s = -0.5 * pushO * mO1; dXf[oo1] += sx * s; dXf[oo1 + 1] += sy * s; dXf[oo1 + 2] += sz * s; foldHit[lo1]++; }

      // On deep hairpin folds (dot < -0.68), gently relax the pinched crease edge toward opposite-vertex midpoint
      if (dot < -0.68) {
        const cxM = 0.5 * (X[o03] + X[o13]) - (ux0 + 0.5 * ex);
        const cyM = 0.5 * (X[o03 + 1] + X[o13 + 1]) - (uy0 + 0.5 * ey);
        const czM = 0.5 * (X[o03 + 2] + X[o13 + 2]) - (uz0 + 0.5 * ez);
        const cLen = Math.sqrt(cxM * cxM + cyM * cyM + czM * czM);
        if (cLen > 1e-5) {
          const lift = Math.min(maxStep * 0.45, 0.24 * cLen) / cLen;
          if (mU > 0.01) { const s = lift * mU; dXf[ou] += cxM * s; dXf[ou + 1] += cyM * s; dXf[ou + 2] += czM * s; foldHit[lu]++; }
          if (mV > 0.01) { const s = lift * mV; dXf[ov] += cxM * s; dXf[ov + 1] += cyM * s; dXf[ov + 2] += czM * s; foldHit[lv]++; }
        }
      }
    }
  }

  if (anyFold) {
    const maxS2 = maxStep * maxStep;
    for (let i = 0; i < nIn; i++) {
      const cnt = foldHit[i];
      if (cnt === 0) continue;
      const o = i * 3, invC = 1.0 / cnt;
      let dx = dXf[o] * invC, dy = dXf[o + 1] * invC, dz = dXf[o + 2] * invC;
      const dm2 = dx * dx + dy * dy + dz * dz;
      if (dm2 > 1e-16) {
        if (dm2 > maxS2) { const s = maxStep / Math.sqrt(dm2); dx *= s; dy *= s; dz *= s; }
        const vi = inner3[i];
        const nx = X[vi] + dx, ny = X[vi + 1] + dy, nz = X[vi + 2] + dz;
        X[vi] = nx; X[vi + 1] = ny; X[vi + 2] = nz;
        // Strictly contracting xPrev damping toward X (can never invert sign or inject energy!)
        if (xPrev && dm2 > 1e-8) {
          const damp = Math.min(0.68, Math.sqrt(dm2) * 180.0);
          xPrev[o]     += (nx - xPrev[o])     * damp;
          xPrev[o + 1] += (ny - xPrev[o + 1]) * damp;
          xPrev[o + 2] += (nz - xPrev[o + 2]) * damp;
        }
      }
    }
  }
  return anyFold;
}

// Fast Intra-Patch Self-Collision & Exact Triangle-Triangle Un-Piercing Solver (Zero-Allocation):
//   (1) Non-adjacent (hop >= 2) vertex-vertex thickness cushion (X-sweep, rest-distance safe)
//   (2) Exact X-sweep non-adjacent triangle-triangle Moller-Trumbore edge-piercing resolver:
//       zero false positives on convex domes or concave bowls; catches large-triangle edge crossings
//       and cleanly withdraws the piercing endpoint back to the outward (+N) side of the pierced face.
function _unpierceEdgeVsTri(p0, p1, lp0, lp1, ia, ib, ic, la, lb, lc, fnx, fny, fnz, wIn, scDX, scHit) {
  const ax = X[ia], ay = X[ia + 1], az = X[ia + 2];
  const e1x = X[ib] - ax, e1y = X[ib + 1] - ay, e1z = X[ib + 2] - az;
  const e2x = X[ic] - ax, e2y = X[ic + 1] - ay, e2z = X[ic + 2] - az;
  const p0x = X[p0], p0y = X[p0 + 1], p0z = X[p0 + 2];
  const dx = X[p1] - p0x, dy = X[p1 + 1] - p0y, dz = X[p1 + 2] - p0z;
  const hx = dy * e2z - dz * e2y, hy = dz * e2x - dx * e2z, hz = dx * e2y - dy * e2x;
  const det = e1x * hx + e1y * hy + e1z * hz;
  if (det > -1e-12 && det < 1e-12) return 0;
  const inv = 1.0 / det;
  const sx = p0x - ax, sy = p0y - ay, sz = p0z - az;
  const u = inv * (sx * hx + sy * hy + sz * hz);
  if (u <= 0.001 || u >= 0.999) return 0;
  const qx = sy * e1z - sz * e1y, qy = sz * e1x - sx * e1z, qz = sx * e1y - sy * e1x;
  const v = inv * (dx * qx + dy * qy + dz * qz);
  if (v <= 0.001 || u + v >= 0.999) return 0;
  const t = inv * (e2x * qx + e2y * qy + e2z * qz);
  if (t <= 0.001 || t >= 0.999) return 0;

  // Exact piercing hit! Always withdraw the SHALLOWER endpoint (minimum-displacement un-crossing)
  // with smooth barycentric feathering so grazing touches never trigger a binary sawtooth bounce.
  const s0 = sx * fnx + sy * fny + sz * fnz;
  const s1 = (X[p1] - ax) * fnx + (X[p1 + 1] - ay) * fny + (X[p1 + 2] - az) * fnz;
  if (s0 * s1 >= 0) return 0;
  const a0 = Math.abs(s0), a1 = Math.abs(s1);
  let lTip, sTip, sign;
  if (a0 <= a1) { lTip = lp0; sTip = a0; sign = s0 < 0 ? 1.0 : -1.0; }
  else          { lTip = lp1; sTip = a1; sign = s1 < 0 ? 1.0 : -1.0; }

  const minB = Math.min(u, v, 1.0 - u - v, t, 1.0 - t);
  const fadeB = minB >= 0.04 ? 1.0 : smoothstep(0.001, 0.04, minB);
  const pen = Math.min(0.0030, (sTip * 0.65 + 0.00045) * fadeB);
  const mTip = lTip >= 0 ? (wIn[lTip] < 0.08 ? wIn[lTip] / 0.08 : 1.0) : 0;
  const ma = la >= 0 ? (wIn[la] < 0.08 ? wIn[la] / 0.08 : 1.0) : 0;
  const mb = lb >= 0 ? (wIn[lb] < 0.08 ? wIn[lb] / 0.08 : 1.0) : 0;
  const mc = lc >= 0 ? (wIn[lc] < 0.08 ? wIn[lc] / 0.08 : 1.0) : 0;
  const wA = clamp(1.0 - u - v, 0.15, 1.0) * ma;
  const wB = clamp(u, 0.15, 1.0) * mb;
  const wC = clamp(v, 0.15, 1.0) * mc;
  const fTip = mTip > 0.05 ? (0.58 * sign) : 0.0;
  const fTri = mTip > 0.05 ? (-0.42 * sign) : (-0.82 * sign);
  if (fTip !== 0) {
    const o = lTip * 3, sp = fTip * pen * mTip;
    scDX[o] += fnx * sp; scDX[o + 1] += fny * sp; scDX[o + 2] += fnz * sp; scHit[lTip]++;
  }
  if (wA > 0.01) { const o = la * 3, st = fTri * pen * wA; scDX[o] += fnx * st; scDX[o + 1] += fny * st; scDX[o + 2] += fnz * st; scHit[la]++; }
  if (wB > 0.01) { const o = lb * 3, st = fTri * pen * wB; scDX[o] += fnx * st; scDX[o + 1] += fny * st; scDX[o + 2] += fnz * st; scHit[lb]++; }
  if (wC > 0.01) { const o = lc * 3, st = fTri * pen * wC; scDX[o] += fnx * st; scDX[o + 1] += fny * st; scDX[o + 2] += fnz * st; scHit[lc]++; }
  return clamp((sTip * 200.0 + 0.12) * fadeB, 0.02, 1.0);
}

function patchResolveSelfCollision(p, xPrev, forceTriCheck) {
  const nIn = p.nIn, nFP = p.nFP, inner3 = p.inner3, wIn = p.wIn;
  const scOrder = p._scOrder, scAdj1 = p._scAdj1, scWords = p._scWords, scRestD0 = p._scRestD0;
  const scDX = p._scDX, scHit = p._scHit, contactFlag = p._contactFlag;
  const fA3 = p.fA3, fB3 = p.fB3, fC3 = p.fC3, fLa = p.fLa, fLb = p.fLb, fLc = p.fLc;

  // Insertion sort inner vertices by X (nearly sorted frame-to-frame -> ~O(nIn))
  for (let a = 1; a < nIn; a++) {
    const key = scOrder[a];
    const kx = X[inner3[key]];
    let b = a - 1;
    while (b >= 0 && X[inner3[scOrder[b]]] > kx) {
      scOrder[b + 1] = scOrder[b];
      b--;
    }
    scOrder[b + 1] = key;
  }

  const sEdge = p._scEdgeScale;
  const dSelfBase = clamp(0.0072 * sEdge, 0.0044, 0.0098);
  let anySelf = false;
  let cleared = false;

  // 1) Non-adjacent (hop >= 2) vertex-vertex thickness cushion
  for (let a = 0; a < nIn; a++) {
    const i = scOrder[a], vi = inner3[i];
    const xi = X[vi], yi = X[vi + 1], zi = X[vi + 2];
    const rowAdj = i * scWords, rowRest = i * nIn;
    const mi = wIn[i] < 0.08 ? wIn[i] / 0.08 : 1.0;
    for (let b = a + 1; b < nIn; b++) {
      const j = scOrder[b], vj = inner3[j];
      const dx = X[vj] - xi;
      if (dx >= dSelfBase) break;
      const dy = X[vj + 1] - yi;
      if (dy >= dSelfBase || dy <= -dSelfBase) continue;
      const dz = X[vj + 2] - zi;
      if (dz >= dSelfBase || dz <= -dSelfBase) continue;
      if (scAdj1[rowAdj + (j >> 5)] & (1 << (j & 31))) continue;
      const rScaled = scRestD0[rowRest + j] * sEdge;
      const dMin = rScaled * 0.45 < dSelfBase ? (rScaled * 0.45) : dSelfBase;
      const d2 = dx * dx + dy * dy + dz * dz;
      if (d2 < dMin * dMin && d2 > 1e-12) {
        if (!cleared) { scDX.fill(0); scHit.fill(0); cleared = true; }
        const d = Math.sqrt(d2);
        const pen = Math.min(0.0045, 0.65 * (dMin - d)) / d;
        const mj = wIn[j] < 0.08 ? wIn[j] / 0.08 : 1.0;
        if (mi > 0.01) { const o = i * 3, s = -0.5 * pen * mi; scDX[o] += dx * s; scDX[o + 1] += dy * s; scDX[o + 2] += dz * s; scHit[i]++; }
        if (mj > 0.01) { const o = j * 3, s =  0.5 * pen * mj; scDX[o] += dx * s; scDX[o + 1] += dy * s; scDX[o + 2] += dz * s; scHit[j]++; }
        anySelf = true;
      }
    }
  }

  // 2) Exact X-sweep non-adjacent triangle-triangle self-intersection resolver
  if (anySelf || forceTriCheck) {
    const tOrder = p._triOrder;
    const tMinX = p._triMinX, tMaxX = p._triMaxX;
    const tMinY = p._triMinY, tMaxY = p._triMaxY;
    const tMinZ = p._triMinZ, tMaxZ = p._triMaxZ;
    const tNx = p.bufTriNx, tNy = p.bufTriNy, tNz = p.bufTriNz;

    for (let k = 0; k < nFP; k++) {
      const ia = fA3[k], ib = fB3[k], ic = fC3[k];
      const ax = X[ia], ay = X[ia + 1], az = X[ia + 2];
      const bx = X[ib], by = X[ib + 1], bz = X[ib + 2];
      const cx = X[ic], cy = X[ic + 1], cz = X[ic + 2];
      tMinX[k] = ax < bx ? (ax < cx ? ax : cx) : (bx < cx ? bx : cx);
      tMaxX[k] = ax > bx ? (ax > cx ? ax : cx) : (bx > cx ? bx : cx);
      tMinY[k] = ay < by ? (ay < cy ? ay : cy) : (by < cy ? by : cy);
      tMaxY[k] = ay > by ? (ay > cy ? ay : cy) : (by > cy ? by : cy);
      tMinZ[k] = az < bz ? (az < cz ? az : cz) : (bz < cz ? bz : cz);
      tMaxZ[k] = az > bz ? (az > cz ? az : cz) : (bz > cz ? bz : cz);
      const e1x = bx - ax, e1y = by - ay, e1z = bz - az;
      const e2x = cx - ax, e2y = cy - ay, e2z = cz - az;
      const crx = e1y * e2z - e1z * e2y, cry = e1z * e2x - e1x * e2z, crz = e1x * e2y - e1y * e2x;
      const cr2 = crx * crx + cry * cry + crz * crz;
      if (cr2 > 1e-13) {
        const inv = 1.0 / Math.sqrt(cr2);
        tNx[k] = crx * inv; tNy[k] = cry * inv; tNz[k] = crz * inv;
      } else {
        tNx[k] = 0; tNy[k] = 0; tNz[k] = 0;
      }
    }

    // Insertion sort triangles by tMinX (nearly sorted frame-to-frame)
    for (let a = 1; a < nFP; a++) {
      const key = tOrder[a];
      const kx = tMinX[key];
      let b = a - 1;
      while (b >= 0 && tMinX[tOrder[b]] > kx) {
        tOrder[b + 1] = tOrder[b];
        b--;
      }
      tOrder[b + 1] = key;
    }

    const scTriMask = p._scTriMask, scTriSev = p._scTriSev;
    let anyTri = false, maxSev = 0;

    for (let a = 0; a < nFP; a++) {
      const i = tOrder[a];
      const iMaxX = tMaxX[i], iMinY = tMinY[i], iMaxY = tMaxY[i], iMinZ = tMinZ[i], iMaxZ = tMaxZ[i];
      const ia = fA3[i], ib = fB3[i], ic = fC3[i];
      const ila = fLa[i], ilb = fLb[i], ilc = fLc[i];
      const inx = tNx[i], iny = tNy[i], inz = tNz[i];
      const iHasN = (inx !== 0 || iny !== 0 || inz !== 0);
      for (let b = a + 1; b < nFP; b++) {
        const j = tOrder[b];
        if (tMinX[j] > iMaxX) break;
        if (tMaxY[j] < iMinY || tMinY[j] > iMaxY || tMaxZ[j] < iMinZ || tMinZ[j] > iMaxZ) continue;
        const ja = fA3[j], jb = fB3[j], jc = fC3[j];
        if (ia === ja || ia === jb || ia === jc || ib === ja || ib === jb || ib === jc || ic === ja || ic === jb || ic === jc) continue;
        if (!cleared) { scDX.fill(0); scHit.fill(0); cleared = true; }
        const jla = fLa[j], jlb = fLb[j], jlc = fLc[j];
        const jnx = tNx[j], jny = tNy[j], jnz = tNz[j];
        let pairSev = 0, sTmp = 0;
        if (jnx !== 0 || jny !== 0 || jnz !== 0) {
          sTmp = _unpierceEdgeVsTri(ia, ib, ila, ilb, ja, jb, jc, jla, jlb, jlc, jnx, jny, jnz, wIn, scDX, scHit); if (sTmp > pairSev) pairSev = sTmp;
          sTmp = _unpierceEdgeVsTri(ib, ic, ilb, ilc, ja, jb, jc, jla, jlb, jlc, jnx, jny, jnz, wIn, scDX, scHit); if (sTmp > pairSev) pairSev = sTmp;
          sTmp = _unpierceEdgeVsTri(ic, ia, ilc, ila, ja, jb, jc, jla, jlb, jlc, jnx, jny, jnz, wIn, scDX, scHit); if (sTmp > pairSev) pairSev = sTmp;
        }
        if (iHasN) {
          sTmp = _unpierceEdgeVsTri(ja, jb, jla, jlb, ia, ib, ic, ila, ilb, ilc, inx, iny, inz, wIn, scDX, scHit); if (sTmp > pairSev) pairSev = sTmp;
          sTmp = _unpierceEdgeVsTri(jb, jc, jlb, jlc, ia, ib, ic, ila, ilb, ilc, inx, iny, inz, wIn, scDX, scHit); if (sTmp > pairSev) pairSev = sTmp;
          sTmp = _unpierceEdgeVsTri(jc, ja, jlc, jla, ia, ib, ic, ila, ilb, ilc, inx, iny, inz, wIn, scDX, scHit); if (sTmp > pairSev) pairSev = sTmp;
        }
        if (pairSev > 0) {
          if (!anyTri) { scTriMask.fill(0); scTriSev.fill(0); anyTri = true; }
          if (pairSev > maxSev) maxSev = pairSev;
          anySelf = true;
          if (ila >= 0) { scTriMask[ila] = 1; if (pairSev > scTriSev[ila]) scTriSev[ila] = pairSev; }
          if (ilb >= 0) { scTriMask[ilb] = 1; if (pairSev > scTriSev[ilb]) scTriSev[ilb] = pairSev; }
          if (ilc >= 0) { scTriMask[ilc] = 1; if (pairSev > scTriSev[ilc]) scTriSev[ilc] = pairSev; }
          if (jla >= 0) { scTriMask[jla] = 1; if (pairSev > scTriSev[jla]) scTriSev[jla] = pairSev; }
          if (jlb >= 0) { scTriMask[jlb] = 1; if (pairSev > scTriSev[jlb]) scTriSev[jlb] = pairSev; }
          if (jlc >= 0) { scTriMask[jlc] = 1; if (pairSev > scTriSev[jlc]) scTriSev[jlc] = pairSev; }
        }
      }
    }

    // Apply normal un-piercing + VV separation first (inelastic xPrev absorption)
    if (anySelf) {
      for (let i = 0; i < nIn; i++) {
        const cnt = scHit[i];
        if (cnt === 0) continue;
        const vi = inner3[i], o = i * 3, invC = 1.0 / cnt;
        let dx = scDX[o] * invC, dy = scDX[o + 1] * invC, dz = scDX[o + 2] * invC;
        const d2 = dx * dx + dy * dy + dz * dz;
        if (d2 > 5.625e-5) {
          const s = 0.0075 / Math.sqrt(d2);
          dx *= s; dy *= s; dz *= s;
        }
        const nx = X[vi] + dx, ny = X[vi + 1] + dy, nz = X[vi + 2] + dz;
        X[vi] = nx; X[vi + 1] = ny; X[vi + 2] = nz;
        contactFlag[i]++;
        if (xPrev && d2 > 1e-10) {
          const dampX = Math.min(0.75, Math.sqrt(d2) * 180.0);
          xPrev[o]     += (nx - xPrev[o])     * dampX;
          xPrev[o + 1] += (ny - xPrev[o + 1]) * dampX;
          xPrev[o + 2] += (nz - xPrev[o + 2]) * dampX;
        }
      }
    }

    // Targeted 1-ring topological Laplacian unfolding scaled continuously by piercing severity
    // (eliminates binary sawtooth chatter on grazing touches while still fully untangling deep folds!)
    if (anyTri) {
      const lapAcc = p.bufDXf, lapDeg = p._scLapDeg;
      const nE = p.nE, eU3 = p.eU3, eV3 = p.eV3, eLu = p.eLu, eLv = p.eLv;
      // Propagate damped severity into immediate 1-ring halo (flag=2)
      for (let ei = 0; ei < nE; ei++) {
        const lu = eLu[ei], lv = eLv[ei];
        if (lu >= 0 && lv >= 0) {
          if (scTriMask[lu] === 1 && scTriMask[lv] !== 1) {
            scTriMask[lv] = 2;
            const hs = scTriSev[lu] * 0.65;
            if (hs > scTriSev[lv]) scTriSev[lv] = hs;
          } else if (scTriMask[lv] === 1 && scTriMask[lu] !== 1) {
            scTriMask[lu] = 2;
            const hs = scTriSev[lv] * 0.65;
            if (hs > scTriSev[lu]) scTriSev[lu] = hs;
          }
        }
      }
      const nSweeps = maxSev > 0.42 ? 2 : 1;
      for (let it = 0; it < nSweeps; it++) {
        lapAcc.fill(0); lapDeg.fill(0);
        for (let ei = 0; ei < nE; ei++) {
          const lu = eLu[ei], lv = eLv[ei];
          const u3 = eU3[ei], v3 = eV3[ei];
          if (lu >= 0 && scTriMask[lu]) {
            const o = lu * 3;
            lapAcc[o] += X[v3]; lapAcc[o + 1] += X[v3 + 1]; lapAcc[o + 2] += X[v3 + 2];
            lapDeg[lu]++;
          }
          if (lv >= 0 && scTriMask[lv]) {
            const o = lv * 3;
            lapAcc[o] += X[u3]; lapAcc[o + 1] += X[u3 + 1]; lapAcc[o + 2] += X[u3 + 2];
            lapDeg[lv]++;
          }
        }
        for (let i = 0; i < nIn; i++) {
          const fl = scTriMask[i];
          if (!fl) continue;
          const deg = lapDeg[i];
          if (deg === 0) continue;
          const sev = scTriSev[i];
          if (sev < 1e-4) continue;
          const vi = inner3[i], o = i * 3, invD = 1.0 / deg;
          const mask = wIn[i] < 0.08 ? wIn[i] / 0.08 : 1.0;
          const alpha = (fl === 1 ? 0.34 : 0.14) * sev * mask;
          let dx = (lapAcc[o]     * invD - X[vi])     * alpha;
          let dy = (lapAcc[o + 1] * invD - X[vi + 1]) * alpha;
          let dz = (lapAcc[o + 2] * invD - X[vi + 2]) * alpha;
          const d2 = dx * dx + dy * dy + dz * dz;
          const cap = 0.0008 + 0.0020 * sev;
          if (d2 > cap * cap) {
            const s = cap / Math.sqrt(d2);
            dx *= s; dy *= s; dz *= s;
          }
          const nx = X[vi] + dx, ny = X[vi + 1] + dy, nz = X[vi + 2] + dz;
          X[vi] = nx; X[vi + 1] = ny; X[vi + 2] = nz;
          contactFlag[i]++;
          if (xPrev && d2 > 1e-10) {
            const dmp = (fl === 1 ? 0.65 : 0.35) * Math.min(1.0, 0.35 + 0.65 * sev);
            xPrev[o]     += (nx - xPrev[o])     * dmp;
            xPrev[o + 1] += (ny - xPrev[o + 1]) * dmp;
            xPrev[o + 2] += (nz - xPrev[o + 2]) * dmp;
          }
        }
      }
    }
    p._hadSelf = anyTri;
    return anySelf;
  }
  p._hadSelf = false;

  if (anySelf) {
    for (let i = 0; i < nIn; i++) {
      const cnt = scHit[i];
      if (cnt === 0) continue;
      const vi = inner3[i], o = i * 3, invC = 1.0 / cnt;
      let dx = scDX[o] * invC, dy = scDX[o + 1] * invC, dz = scDX[o + 2] * invC;
      const d2 = dx * dx + dy * dy + dz * dz;
      if (d2 > 5.625e-5) {
        const s = 0.0075 / Math.sqrt(d2);
        dx *= s; dy *= s; dz *= s;
      }
      const nx = X[vi] + dx, ny = X[vi + 1] + dy, nz = X[vi + 2] + dz;
      X[vi] = nx; X[vi + 1] = ny; X[vi + 2] = nz;
      contactFlag[i]++;
      if (xPrev && d2 > 1e-10) {
        const dampX = Math.min(0.75, Math.sqrt(d2) * 180.0);
        xPrev[o]     += (nx - xPrev[o])     * dampX;
        xPrev[o + 1] += (ny - xPrev[o + 1]) * dampX;
        xPrev[o + 2] += (nz - xPrev[o + 2]) * dampX;
      }
    }
  }
  return anySelf;
}

// --- Stage D: XPBD 2-pass Anti-Fold + Self-Collision + Volume + Strain Limiter + Contacts + Safe Velocity ---
function patchStepXPBD(p, glassPlane, squeezeX, armNearAny, h, invH, nActiveFold, nActiveDegen, rod = null) {
  const nIn = p.nIn, inner3 = p.inner3, nFP = p.nFP;
  const fA3 = p.fA3, fB3 = p.fB3, fC3 = p.fC3, fLa3 = p.fLa3, fLb3 = p.fLb3, fLc3 = p.fLc3;
  const ox = p.G_base[0], oy = p.G_base[1], oz = p.G_base[2];
  const alphaVol = 2.0e-9 / (h * h);
  const gradV = p.bufGradV, xPrev = p.bufXPrev;
  const cInvMVol = p._cInvMVol, wIn = p.wIn, ribClear = p.ribClear;
  const contactFlag = p._contactFlag;
  contactFlag.fill(0);

  // Smoothly track target volume on abrupt slider jumps (e.g. 0.3x -> 3.2x)
  const volGoal = p._volTarget;
  let volTarget = p._volTargetEff;
  const maxVolStep = Math.max(volTarget, volGoal) * 0.045;
  const dVol = volGoal - volTarget;
  if (dVol > maxVolStep) volTarget += maxVolStep;
  else if (dVol < -maxVolStep) volTarget -= maxVolStep;
  else volTarget = volGoal;
  p._volTargetEff = volTarget;

  const rP0 = RIB_P[0], rP1 = RIB_P[1], rP2 = RIB_P[2], rP3 = RIB_P[3], rP4 = RIB_P[4], rP5 = RIB_P[5];
  const hasGlass = glassPlane !== null;
  const hasSqueeze = squeezeX !== null;
  const isSideObj = hasSqueeze && typeof squeezeX === 'object';
  const hasRod = rod !== null;

  const gpx = hasGlass ? glassPlane.px : 0, gpy = hasGlass ? glassPlane.py : 0, gpz = hasGlass ? glassPlane.pz : 0;
  const gnx = hasGlass ? glassPlane.nx : 0, gny = hasGlass ? glassPlane.ny : 0, gnz = hasGlass ? glassPlane.nz : 1;
  const gMu = hasGlass ? (glassPlane.mu || 0) : 0;
  const gRst = hasGlass ? glassPlane.rStep : null, gTst = hasGlass ? glassPlane.tStep : null;

  const sLx = isSideObj ? squeezeX.lx : 0, sLy = isSideObj ? squeezeX.ly : 0, sLz = isSideObj ? squeezeX.lz : 0;
  const sLnx = isSideObj ? squeezeX.lnx : -1, sLny = isSideObj ? squeezeX.lny : 0, sLnz = isSideObj ? squeezeX.lnz : 0;
  const sRx = isSideObj ? squeezeX.rx : 0, sRy = isSideObj ? squeezeX.ry : 0, sRz = isSideObj ? squeezeX.rz : 0;
  const sRnx = isSideObj ? squeezeX.rnx : 1, sRny = isSideObj ? squeezeX.rny : 0, sRnz = isSideObj ? squeezeX.rnz : 0;
  const sMu = isSideObj ? (squeezeX.mu || 0) : 0;
  const sRst = isSideObj ? squeezeX.rStep : null, sTst = isSideObj ? squeezeX.tStep : null;
  const hasRigids = hasGlass || hasSqueeze || hasRod || armNearAny;
  let hadFold = nActiveFold > 0 || !!p._hadFold;

  for (let vp = 0; vp < 2; vp++) {
    // 1) Dead-Zone-Free Full-Patch Anti-Fold Dihedral + Opposite-Span Relaxation
    if (hadFold || hasRigids) {
      hadFold = patchEnforceAntiFold(p, 0.0040, xPrev);
    }

    // 2) Full-Patch Degenerate/Sliver Triangle Rescue
    if (nActiveDegen > 0 || hadFold || hasRigids) {
      patchRescueSliverTriangles(p, xPrev);
    }

    // 3) XPBD Volume Projection
    let vol6 = 0;
    gradV.fill(0);
    for (let k = 0; k < nFP; k++) {
      const ia = fA3[k], ib = fB3[k], ic = fC3[k];
      const ax = X[ia] - ox, ay = X[ia + 1] - oy, az = X[ia + 2] - oz;
      const bx = X[ib] - ox, by = X[ib + 1] - oy, bz = X[ib + 2] - oz;
      const cx = X[ic] - ox, cy = X[ic + 1] - oy, cz = X[ic + 2] - oz;
      const bcx = by * cz - bz * cy, bcy = bz * cx - bx * cz, bcz = bx * cy - by * cx;
      const cax = cy * az - cz * ay, cay = cz * ax - cx * az, caz = cx * ay - cy * ax;
      const abx = ay * bz - az * by, aby = az * bx - ax * bz, abz = ax * by - ay * bx;
      vol6 += ax * bcx + ay * bcy + az * bcz;
      const oa = fLa3[k], ob = fLb3[k], oc = fLc3[k];
      if (oa >= 0) { gradV[oa] += bcx; gradV[oa + 1] += bcy; gradV[oa + 2] += bcz; }
      if (ob >= 0) { gradV[ob] += cax; gradV[ob + 1] += cay; gradV[ob + 2] += caz; }
      if (oc >= 0) { gradV[oc] += abx; gradV[oc + 1] += aby; gradV[oc + 2] += abz; }
    }
    const volCurr = vol6 * (1.0 / 6.0);
    let denomV36 = alphaVol * 36.0;
    for (let i = 0; i < nIn; i++) {
      const o = i * 3;
      const gx = gradV[o], gy = gradV[o + 1], gz = gradV[o + 2];
      denomV36 += cInvMVol[i] * (gx * gx + gy * gy + gz * gz);
    }
    const volErr = (volCurr > 0 ? volCurr : 0) - volTarget;
    const lam6 = (-6.0 * volErr) / denomV36;
    for (let i = 0; i < nIn; i++) {
      const vi = inner3[i], o = i * 3;
      const lw = lam6 * cInvMVol[i];
      let dx = lw * gradV[o], dy = lw * gradV[o + 1], dz = lw * gradV[o + 2];
      const dm2 = dx * dx + dy * dy + dz * dz;
      if (dm2 > 1.6e-5) { const s = 0.0040 / Math.sqrt(dm2); dx *= s; dy *= s; dz *= s; }
      X[vi] += dx; X[vi + 1] += dy; X[vi + 2] += dz;
    }

    // 4) Pre-contact Strain Limiter
    patchLimitEdgeStrain(p, 0.42, 0.0028);

    // 5) Contact Projections (Squeeze/Side Glass, Front Glass, Thin Rod, Arm, Ribcage)
    for (let i = 0; i < nIn; i++) {
      const vi = inner3[i], o = i * 3;
      let px = X[vi], py = X[vi + 1], pz = X[vi + 2];

      if (hasSqueeze) {
        const RxS = Math.max(0.05, rP0 + rP1 * py);
        const RzS = Math.max(0.04, rP2 + rP3 * py);
        const ZcS = rP4 + rP5 * py;
        const uxS = px / RxS, uzS = (pz - ZcS) / RzS;
        const rS = Math.sqrt(uxS * uxS + uzS * uzS) || 1e-12;
        const gxS = uxS / (RxS * rS), gzS = uzS / (RzS * rS);
        const gyS = -(uxS * uxS * rP1 / RxS + uzS * uzS * rP3 / RzS + uzS * rP5 / RzS) / rS;
        const dRib = (rS - 1.0) / (Math.sqrt(gxS * gxS + gyS * gyS + gzS * gzS) || 1e-12);
        const tRib = clamp((dRib - 0.012) / 0.016, 0, 1);
        const sRib = tRib * tRib * (3 - 2 * tRib);
        const tAnt = clamp((pz - 0.070) / 0.022, 0, 1);
        const sAnt = tAnt * tAnt * (3 - 2 * tAnt);
        const wSq = sRib * sAnt * wIn[i];
        if (wSq > 1e-4) {
          if (isSideObj) {
            // World-fixed left & right glass planes transformed into torso-local space
            const dSL = (px - sLx) * sLnx + (py - sLy) * sLny + (pz - sLz) * sLnz;
            const dSR = (px - sRx) * sRnx + (py - sRy) * sRny + (pz - sRz) * sRnz;
            let hitSide = 0, pushS = 0, snx = 0, sny = 0, snz = 0;
            if (dSL > 0 && dSL >= dSR) { hitSide = 1; pushS = dSL * wSq; snx = sLnx; sny = sLny; snz = sLnz; }
            else if (dSR > 0)          { hitSide = 2; pushS = dSR * wSq; snx = sRnx; sny = sRny; snz = sRnz; }
            if (hitSide !== 0) {
              if (pushS > 0.0045) pushS = 0.0045;
              px -= pushS * snx; py -= pushS * sny; pz -= pushS * snz;
              pz += pushS * 0.20 * sRib;
              X[vi] = px; X[vi + 1] = py; X[vi + 2] = pz;
              contactFlag[i]++;
              if (vp === 0 && sMu > 1e-4) {
                let xpv0 = xPrev[o], xpv1 = xPrev[o + 1], xpv2 = xPrev[o + 2];
                if (sRst) {
                  const nx0 = sRst[0] * xpv0 + sRst[1] * xpv1 + sRst[2] * xpv2 + sTst[0];
                  const nx1 = sRst[3] * xpv0 + sRst[4] * xpv1 + sRst[5] * xpv2 + sTst[1];
                  const nx2 = sRst[6] * xpv0 + sRst[7] * xpv1 + sRst[8] * xpv2 + sTst[2];
                  xpv0 = nx0; xpv1 = nx1; xpv2 = nx2;
                }
                const dx = px - xpv0, dy = py - xpv1, dz = pz - xpv2;
                const dn = dx * snx + dy * sny + dz * snz;
                const tx = dx - dn * snx, ty = dy - dn * sny, tz = dz - dn * snz;
                const tLen = Math.sqrt(tx * tx + ty * ty + tz * tz);
                if (tLen > 1e-8) {
                  const muEff = sMu * 0.65;
                  const maxGrip = Math.min(0.85 * muEff, (muEff * 2.4 * pushS) / tLen);
                  px -= tx * maxGrip; py -= ty * maxGrip; pz -= tz * maxGrip;
                  X[vi] = px; X[vi + 1] = py; X[vi + 2] = pz;
                }
              }
            }
          } else {
            const targetX = clamp(px, -squeezeX, squeezeX);
            if (targetX !== px) {
              let dxSq = (targetX - px) * wSq;
              if (dxSq > 0.004) dxSq = 0.004; else if (dxSq < -0.004) dxSq = -0.004;
              px += dxSq;
              pz += Math.abs(dxSq) * 0.22 * sRib;
              X[vi] = px; X[vi + 2] = pz;
              contactFlag[i]++;
            }
          }
        }
      }

      if (hasGlass) {
        const dG = (px - gpx) * gnx + (py - gpy) * gny + (pz - gpz) * gnz;
        if (dG > 0) {
          // Cap single-pass glass push to prevent explosive snapping if glass plane jumps abruptly
          const pushG = dG < 0.008 ? dG : 0.008;
          px -= pushG * gnx; py -= pushG * gny; pz -= pushG * gnz;
          X[vi] = px; X[vi + 1] = py; X[vi + 2] = pz;
          contactFlag[i]++;
          if (vp === 1) {
            // Strictly contracting normal-rebound kill on glass pass-1 (kills static glass buzz without fake kick!)
            const vnG = (px - xPrev[o]) * (-gnx) + (py - xPrev[o + 1]) * (-gny) + (pz - xPrev[o + 2]) * (-gnz);
            if (vnG > 0) {
              const ag = vnG * 0.85;
              xPrev[o] -= ag * gnx; xPrev[o + 1] -= ag * gny; xPrev[o + 2] -= ag * gnz;
            }
          } else if (gMu > 1e-4) {
            // Map xPrev through glass surface step motion so friction resists TRUE slip relative to world-fixed glass!
            let xpv0 = xPrev[o], xpv1 = xPrev[o + 1], xpv2 = xPrev[o + 2];
            if (gRst) {
              const nx0 = gRst[0] * xpv0 + gRst[1] * xpv1 + gRst[2] * xpv2 + gTst[0];
              const nx1 = gRst[3] * xpv0 + gRst[4] * xpv1 + gRst[5] * xpv2 + gTst[1];
              const nx2 = gRst[6] * xpv0 + gRst[7] * xpv1 + gRst[8] * xpv2 + gTst[2];
              xpv0 = nx0; xpv1 = nx1; xpv2 = nx2;
            }
            const dx = px - xpv0, dy = py - xpv1, dz = pz - xpv2;
            const dn = dx * gnx + dy * gny + dz * gnz;
            const tx = dx - dn * gnx, ty = dy - dn * gny, tz = dz - dn * gnz;
            const tLen = Math.sqrt(tx * tx + ty * ty + tz * tz);
            if (tLen > 1e-8) {
              // Coulomb friction using pass-0 true normal penetration (bounded < 1 so never infinite glue)
              const maxGrip = Math.min(0.92 * gMu, (gMu * 2.8 * pushG) / tLen);
              px -= tx * maxGrip; py -= ty * maxGrip; pz -= tz * maxGrip;
              X[vi] = px; X[vi + 1] = py; X[vi + 2] = pz;
            }
          }
        }
      }

      if (armNearAny && wIn[i] > 0.01) {
        const wArm = wIn[i] < 0.06 ? (wIn[i] / 0.06) : 1.0;
        const refY = 0.5 * (py + oy);
        const refZ = Math.max(oz + 0.050, pz + 0.020);
        if (projectArmCapsules(X, vi, 0.001, wArm, 0.0, refY, refZ, null)) {
          px = X[vi]; py = X[vi + 1]; pz = X[vi + 2];
          contactFlag[i]++;
          xPrev[o]     = xPrev[o]     * 0.5 + px * 0.5;
          xPrev[o + 1] = xPrev[o + 1] * 0.5 + py * 0.5;
          xPrev[o + 2] = xPrev[o + 2] * 0.5 + pz * 0.5;
        }
      }

      // Inline fast 3D Ribcage projection
      const Rx = Math.max(0.05, rP0 + rP1 * py);
      const Rz = Math.max(0.04, rP2 + rP3 * py);
      const Zc = rP4 + rP5 * py;
      const ux = px / Rx, uz = (pz - Zc) / Rz;
      const r2 = ux * ux + uz * uz;
      if (r2 <= 1.25) {
        const r = Math.sqrt(r2) || 1e-12;
        const gx = ux / (Rx * r), gz = uz / (Rz * r);
        const gy = -(ux * ux * rP1 / Rx + uz * uz * rP3 / Rz + uz * rP5 / Rz) / r;
        const gn = Math.sqrt(gx * gx + gy * gy + gz * gz) || 1e-12;
        const dist = (r - 1.0) / gn;
        const mc = ribClear[i];
        if (dist < mc) {
          const invGn = 1.0 / gn;
          const unx = gx * invGn, uny = gy * invGn, unz = gz * invGn;
          const push = mc - dist;
          const nxR = px + push * unx, nyR = py + push * uny, nzR = pz + push * unz;
          X[vi] = nxR; X[vi + 1] = nyR; X[vi + 2] = nzR;
          contactFlag[i]++;
          // Strictly contracting outward-rebound kill on ribcage bone (never acts as trampoline, never kicks inward)
          const vnR = (nxR - xPrev[o]) * unx + (nyR - xPrev[o + 1]) * uny + (nzR - xPrev[o + 2]) * unz;
          if (vnR > 0) {
            const ar = vnR * 0.85;
            xPrev[o] += ar * unx; xPrev[o + 1] += ar * uny; xPrev[o + 2] += ar * unz;
          }
        }
      }
    }

    // 5b) Solid-Breast Anti-Penetration Rod Contact (vertex-ray + edge-ray anti-bridging + triangle-piercing rescue + tip dimple)
    if (hasRod) {
      patchRodSolidContact(p, rod, vp === 0, xPrev);
      const rodHit = p._rodHit;
      for (let i = 0; i < nIn; i++) {
        const vi = inner3[i];
        if (projectRibcage3D(X, vi, ribClear[i], null)) {
          contactFlag[i]++;
          const o = i * 3;
          const dmpR = rodHit[i] > 0 ? 0.65 : 0.35;
          xPrev[o]     += (X[vi]     - xPrev[o])     * dmpR;
          xPrev[o + 1] += (X[vi + 1] - xPrev[o + 1]) * dmpR;
          xPrev[o + 2] += (X[vi + 2] - xPrev[o + 2]) * dmpR;
        }
      }
    }

    // 6) Intra-Patch Self-Collision + Post-Contact Anti-Fold & Strain Limiter + Final Obstacle Guard
    if (vp === 0 && p._hadSelf) {
      patchResolveSelfCollision(p, xPrev, true);
    }
    if (vp === 1) {
      let postMoved = patchResolveSelfCollision(p, xPrev, hasRigids || hadFold || !!p._hadSelf);
      if (postMoved || hasRigids || hadFold) {
        const f2 = patchEnforceAntiFold(p, 0.0036, xPrev);
        if (f2) { postMoved = true; hadFold = true; }
        patchRescueSliverTriangles(p, xPrev);
        if (patchLimitEdgeStrain(p, 0.48, 0.0025, xPrev, 0.45)) postMoved = true;
      }
      if (postMoved) {
        if (hasRod) patchRodSolidContact(p, rod, false, xPrev);
        for (let i = 0; i < nIn; i++) {
          const vi = inner3[i], o = i * 3;
          let clamped = false;
          if (hasGlass) {
            const dG = (X[vi] - gpx) * gnx + (X[vi + 1] - gpy) * gny + (X[vi + 2] - gpz) * gnz;
            if (dG > 0) { X[vi] -= dG * gnx; X[vi + 1] -= dG * gny; X[vi + 2] -= dG * gnz; clamped = true; }
          }
          if (isSideObj && X[vi + 2] > 0.075) {
            const dSL = (X[vi] - sLx) * sLnx + (X[vi + 1] - sLy) * sLny + (X[vi + 2] - sLz) * sLnz;
            if (dSL > 0) { X[vi] -= dSL * sLnx; X[vi + 1] -= dSL * sLny; X[vi + 2] -= dSL * sLnz; clamped = true; }
            const dSR = (X[vi] - sRx) * sRnx + (X[vi + 1] - sRy) * sRny + (X[vi + 2] - sRz) * sRnz;
            if (dSR > 0) { X[vi] -= dSR * sRnx; X[vi + 1] -= dSR * sRny; X[vi + 2] -= dSR * sRnz; clamped = true; }
          }
          if (projectRibcage3D(X, vi, ribClear[i], null)) { contactFlag[i]++; clamped = true; }
          if (clamped) {
            // Strictly contracting damping on post-step obstacle re-clamp (zero buzz, zero sign inversion!)
            xPrev[o]     += (X[vi]     - xPrev[o])     * 0.55;
            xPrev[o + 1] += (X[vi + 1] - xPrev[o + 1]) * 0.55;
            xPrev[o + 2] += (X[vi + 2] - xPrev[o + 2]) * 0.55;
          }
        }
      }
      p._hadFold = hadFold || postMoved;
    }
    p.lastVol = volCurr > 0 ? volCurr : 0;
  }

  // Final XPBD velocity derivation + pinched-contact jitter damping + NaN/Infinity & runaway safeguard
  for (let i = 0; i < nIn; i++) {
    const vi = inner3[i], o = i * 3;
    let x0 = X[vi], x1 = X[vi + 1], x2 = X[vi + 2];
    if (!Number.isFinite(x0) || !Number.isFinite(x1) || !Number.isFinite(x2)) {
      X[vi] = xPrev[o]; X[vi + 1] = xPrev[o + 1]; X[vi + 2] = xPrev[o + 2];
      V[vi] = 0; V[vi + 1] = 0; V[vi + 2] = 0;
      continue;
    }
    const rdx = x0 - ox, rdy = x1 - oy, rdz = x2 - oz;
    const rd2 = rdx * rdx + rdy * rdy + rdz * rdz;
    if (rd2 > 0.1156) { // hard physical bound 0.34 m from breast base
      const sc = 0.34 / Math.sqrt(rd2);
      x0 = ox + rdx * sc; x1 = oy + rdy * sc; x2 = oz + rdz * sc;
      X[vi] = x0; X[vi + 1] = x1; X[vi + 2] = x2;
      V[vi] = 0; V[vi + 1] = 0; V[vi + 2] = 0;
      continue;
    }
    let vx = (x0 - xPrev[o])     * invH;
    let vy = (x1 - xPrev[o + 1]) * invH;
    let vz = (x2 - xPrev[o + 2]) * invH;
    const cf = contactFlag[i];
    if (cf >= 2) {
      const cDamp = cf >= 3 ? 0.42 : 0.68;
      vx *= cDamp; vy *= cDamp; vz *= cDamp;
    }
    const vm2 = vx * vx + vy * vy + vz * vz;
    if (vm2 > 9.0) { const s = 3.0 / Math.sqrt(vm2); vx *= s; vy *= s; vz *= s; }
    V[vi] = vx; V[vi + 1] = vy; V[vi + 2] = vz;
  }
}

function stepPatchV14_4(p, cooperStretch, cooperCut, sizeScale, gVec, glassPlane, squeezeX, touch, h, damp, dampRel, braSupport, braGather, firmness = 1.0, braShAnc = null, rod = null) {
  syncPatchParams(p, cooperStretch, cooperCut, sizeScale, firmness);
  const invH = 1.0 / h;
  patchStepGravity(p, gVec, h);
  patchStepGlandCooperEdges(p, firmness, invH);
  const packed = patchStepSurfaceBendCurv(p, firmness);
  const armNearAny = patchStepTouchBraAndIntegrate(p, sizeScale, touch, braSupport, braGather, braShAnc, h, damp, dampRel, rod, invH);
  patchStepXPBD(p, glassPlane, squeezeX, armNearAny, h, invH, packed & 0xffff, packed >>> 16, rod);
}


// =====================================================================

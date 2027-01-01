function computeAnimationForces(t) {
  let axL = 0, ayL = 0, azL = 0;
  let axR = 0, ayR = 0, azR = 0;
  let vx = 0, vy = 0, vz = 0, rx = 0, ry = 0, rz = 0;

  const impScale = clamp(state.animSpeed, 0.45, 1.8);
  if (state.anim === 'walk') {
    // Relaxed natural walk (1.15 Hz stride): torso vertical bob + lateral weight shift & counter-rotation
    // For harmonic torso motion x(t) = A*sin(w*t), inertial accel -x''(t) = +A*w^2*sin(w*t) (in phase with torso peak)
    const w = 2 * Math.PI * 1.15;
    const s1 = Math.sin(w * t), c1 = Math.cos(w * t);
    const sH = Math.sin(0.5 * w * t);
    const s3H = Math.sin(1.5 * w * t);
    vy = 0.010 * s1;
    vx = 0.008 * sH;
    ry = 0.060 * sH;
    rz = -0.038 * sH;
    ayL = 5.2 * s1 + 1.5 * sH;
    ayR = 5.2 * s1 - 1.5 * sH;
    axL = axR = (3.4 * sH + 0.9 * s3H) * impScale;
    azL = 2.0 * c1 + 1.0 * sH; azR = -2.0 * c1 - 1.0 * sH;
  } else if (state.anim === 'run') {
    // Relaxed jog (1.65 Hz): landing impact + alternating lateral stride shift & torso yaw inertia
    const freq = 1.65, w = 2 * Math.PI * freq;
    const ph = (t * freq) % 1.0;
    const imp = ph < 0.20 ? -16.5 * impScale * Math.sin((ph / 0.20) * Math.PI) : 4.6;
    const alt = Math.sin(0.5 * w * t);
    const alt3 = Math.sin(1.5 * w * t);
    vy = 0.018 * Math.sin(w * t);
    vx = 0.009 * alt;
    rx = 0.05; ry = 0.09 * alt; rz = -0.050 * alt;
    ayL = imp + 2.6 * alt;
    ayR = imp - 2.6 * alt;
    axL = axR = (4.8 * alt + 1.4 * alt3) * impScale;
    azL = 3.6 * alt; azR = -3.6 * alt;
  } else if (state.anim === 'jump') {
    // Jump with generous 0.90s dwell after landing so all 3-4 damped bounces play out cleanly!
    const period = 1.60;
    const ph = (t % period) / period;
    let ay = 0, yVis = 0;
    if (ph < 0.08) {
      const u = ph / 0.08;
      ay = -11.0 * impScale * Math.sin(u * Math.PI);
      yVis = -0.014 * Math.sin(u * Math.PI);
    } else if (ph < 0.34) {
      const u = (ph - 0.08) / 0.26;
      ay = 9.81; // 0G airtime!
      yVis = 0.058 * 4.0 * u * (1.0 - u);
    } else if (ph < 0.44) {
      const u = (ph - 0.34) / 0.10;
      ay = -24.0 * impScale * Math.sin(u * Math.PI); // Crisp landing impact
      yVis = -0.020 * Math.sin(u * Math.PI);
    } else {
      // Free dwell phase (0.90s): pure elastic after-bounce!
      ay = 0; yVis = 0;
    }
    ayL = ayR = ay;
    vy = yVis;
  } else if (state.anim === 'stairs') {
    // Distinct left/right alternating step impacts + lateral weight transfer (1.25s full cycle)
    const period = 1.25;
    const phL = (t % period) / period;
    const phR = ((t + period * 0.5) % period) / period;
    const impL = phL < 0.14 ? -18.0 * impScale * Math.sin((phL / 0.14) * Math.PI) : 0.0;
    const impR = phR < 0.14 ? -18.0 * impScale * Math.sin((phR / 0.14) * Math.PI) : 0.0;
    ayL = impL + 0.30 * impR;
    ayR = impR + 0.30 * impL;
    const s = Math.sin(2 * Math.PI * t / period);
    vx = 0.008 * s;
    vy = -0.012 * Math.abs(Math.cos(Math.PI * t / period));
    rz = -0.055 * s; ry = 0.065 * s; rx = 0.04;
    axL = axR = 4.2 * s * impScale;
    azL = 2.8 * s; azR = -2.8 * s;
  } else if (state.anim === 'twist') {
    // Deliberate 1.50s torso twist: at left turnaround (ry < 0, vx < 0), torso accelerates +X -> inertia swings breast -X!
    const w = 2 * Math.PI / 1.50;
    const s = Math.sin(w * t), c = Math.cos(w * t);
    // Sharpen turnaround slightly with sin + 0.25*sin(3wt) -> -d^2/dt^2 gives -(s - 0.25*sin(3wt)) shape
    const jerk = s + 0.25 * Math.sin(3 * w * t);
    ry = -0.25 * s; vx = -0.018 * s; rz = -0.06 * s;
    axL = axR = -9.5 * jerk * impScale;
    azL = +4.0 * jerk * impScale; azR = -4.0 * jerk * impScale;
    ayL = 2.2 * c; ayR = -2.2 * c;
  } else if (state.anim === 'breath') {
    const w = 2 * Math.PI / 4.2;
    const s = Math.sin(w * t);
    ayL = ayR = 2.2 * s;
    azL = azR = 1.8 * s;
    vy = 0.007 * s; rx = -0.03 * s;
  }

  // Rotate gravity consistently with BOTH posture angle and dynamic animation torso tilt (rx, rz)
  const totX = state.poseRotX + rx;
  const totZ = state.poseRotZ + rz;
  const cX = Math.cos(totX), sX = Math.sin(totX);
  const cZ = Math.cos(totZ), sZ = Math.sin(totZ);
  let gBx = -state.gMag * cX * sZ, gBy = -state.gMag * cX * cZ, gBz = state.gMag * sX;
  if (state.sensorOn && state.sensorTilt && state.sCount > 3 && state.sGravityValid) {
    const sg0 = state.sGrav[0], sg1 = state.sGrav[1], sg2 = state.sGrav[2];
    const gm = Math.sqrt(sg0 * sg0 + sg1 * sg1 + sg2 * sg2) || 9.81;
    const sc = 9.81 / gm;
    gBx = sg0 * sc; gBy = sg1 * sc; gBz = sg2 * sc;
  }

  // Hardware sensor shake
  if (state.sensorOn && state.sCount > 0) {
    axL += state.sLin[0]; axR += state.sLin[0];
    ayL += state.sLin[1]; ayR += state.sLin[1];
    azL += state.sLin[2]; azR += state.sLin[2];
    vx += clamp(-state.sLin[0] * 0.0008, -0.025, 0.025);
    vy += clamp(-state.sLin[1] * 0.0008, -0.025, 0.025);
    vz += clamp(-state.sLin[2] * 0.0008, -0.025, 0.025);
  }

  // Virtual shake pad acceleration & torso shift are integrated continuously inside the 720 Hz substep loop
  _animOut.gL[0] = clamp(gBx + axL, -42, 42);
  _animOut.gL[1] = clamp(gBy + ayL, -48, 48);
  _animOut.gL[2] = clamp(gBz + azL, -42, 42);
  _animOut.gR[0] = clamp(gBx + axR, -42, 42);
  _animOut.gR[1] = clamp(gBy + ayR, -48, 48);
  _animOut.gR[2] = clamp(gBz + azR, -42, 42);
  _animOut.visPos[0] = vx; _animOut.visPos[1] = vy; _animOut.visPos[2] = vz;
  _animOut.visRot[0] = rx; _animOut.visRot[1] = ry; _animOut.visRot[2] = rz;
  return _animOut;
}


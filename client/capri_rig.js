/**
 * Full-Body Studio Trigger Anime 3D Capri Rig (Project Capricorn — Cyberpunk: Edgerunners 2)
 * Faithful to CDPR Official Capri Cosplay Guide (Pages 2–8) and Anime Keyframes:
 *   - Unified 1024x1024 high-DPI Studio Trigger vector anime head (razor-sharp flat cel-shaded colors,
 *     ZERO blurry gradients, sweeping black bangs overlapping the sleek tilted neon-green visor,
 *     iconic concentric neon-green + cobalt-blue + pure-white ringed cat-eyes, exact anime X-wink,
 *     Page-7 Soulkiller multi-eye burst, petite V-chin with live lip-synced `▽` smile / cat-zigzag / fang grin)
 *   - Architectural Studio Trigger hot-pink hair with real carved negative-space cutouts, glossy cel-shaded
 *     white top-right specular facets + crisp ink-spray halftone speckles, directional purple offset rim,
 *     black shoulder shadow spikes, and floating hair shards
 *   - Slender elongated anime full body (Pages 4–5), exact Page-8 taskbar-perched sitting pose, walk-in
 *     from screen right, hand/arm grab-and-dangle pendulum physics, gravity bounce, and 12+ animations.
 */
import * as THREE from 'three';

function createCelSpeckleHairTexture(baseHex = '#ff044f', speckleHex = '#ffffff') {
  const S = 1024;
  const c = document.createElement('canvas');
  c.width = S;
  c.height = S;
  const ctx = c.getContext('2d');

  // Punchy deep Studio Trigger hot-pink/crimson base (Cosplay Guide Pages 3, 5, 8)
  ctx.fillStyle = baseHex;
  ctx.fillRect(0, 0, S, S);

  // Crisp Studio Trigger pure-white cel-shaded diagonal top-right specular facet planes (Pages 3 & 5!)
  // Diagonal angle matches the natural top-right rim light with ZERO harsh vertical seam!
  ctx.fillStyle = '#fff6f9';
  ctx.beginPath();
  ctx.moveTo(S * 0.52, 0);
  ctx.lineTo(S * 0.98, 0);
  ctx.lineTo(S * 0.86, S * 0.42);
  ctx.lineTo(S * 0.64, S * 0.24);
  ctx.lineTo(S * 0.36, S * 0.34);
  ctx.closePath();
  ctx.fill();

  ctx.beginPath();
  ctx.moveTo(S * 0.14, S * 0.06);
  ctx.lineTo(S * 0.34, 0);
  ctx.lineTo(S * 0.22, S * 0.24);
  ctx.lineTo(S * 0.08, S * 0.20);
  ctx.closePath();
  ctx.fill();

  // Break the specular highlight edges cleanly back into pink via crisp ink-spray speckles
  let seed = 2077;
  const rand = () => {
    seed = (seed * 16807) % 2147483647;
    return (seed - 1) / 2147483646;
  };

  ctx.fillStyle = baseHex;
  for (let i = 0; i < 4200; i++) {
    const x = S * (0.08 + rand() * 0.88);
    const y = S * (0.02 + Math.pow(rand(), 1.15) * 0.38);
    const r = 0.9 + rand() * 3.4;
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    ctx.fill();
  }

  // Crisp organic paint-splatter white halftone dots across the hair (denser near upper-right facets,
  // rich graphic splatter across the body of the hair — exact Page 3, 5, 8 ink-spray texture!)
  ctx.fillStyle = speckleHex;
  for (let i = 0; i < 7800; i++) {
    const x = rand() * S;
    const yNorm = Math.pow(rand(), 1.35);
    const y = yNorm * S;
    const sizeRoll = rand();
    const r = sizeRoll > 0.96 ? (2.4 + rand() * 2.4) : (0.65 + rand() * 1.45);
    ctx.globalAlpha = yNorm < 0.42 ? 0.96 : 0.82;
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    ctx.fill();
  }
  // Extra crisp white splatter clusters sweeping diagonally along the mid-upper crown (Page 8 highlight!)
  for (let i = 0; i < 2200; i++) {
    const t = rand();
    const x = S * (0.18 + t * 0.68 + (rand() - 0.5) * 0.14);
    const y = S * (0.06 + (1 - t * 0.6) * 0.34 + (rand() - 0.5) * 0.12);
    const r = 0.8 + rand() * 2.2;
    ctx.globalAlpha = 0.95;
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.globalAlpha = 1;

  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.anisotropy = 4;
  tex.wrapS = THREE.ClampToEdgeWrapping;
  tex.wrapT = THREE.ClampToEdgeWrapping;
  return tex;
}

function createBodyPinkTexture(baseHex = '#ff044f') {
  const c = document.createElement('canvas');
  c.width = 512;
  c.height = 512;
  const ctx = c.getContext('2d');
  ctx.fillStyle = baseHex;
  ctx.fillRect(0, 0, 512, 512);

  let seed = 4242;
  const rand = () => {
    seed = (seed * 16807) % 2147483647;
    return (seed - 1) / 2147483646;
  };
  ctx.fillStyle = '#ffffff';
  for (let i = 0; i < 110; i++) {
    ctx.globalAlpha = 0.35 + rand() * 0.45;
    ctx.beginPath();
    ctx.arc(rand() * 512, rand() * 512, 0.7 + rand() * 1.0, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.globalAlpha = 1;
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.wrapS = THREE.ClampToEdgeWrapping;
  tex.wrapT = THREE.ClampToEdgeWrapping;
  return tex;
}

/**
 * Unified 1024x1024 High-DPI Studio Trigger Anime Head Canvas.
 * Renders Capri's ENTIRE head unit in one crisp seamless cel layer:
 *   - Jet-black spiky anime bangs + iconic sweeping upper-right spike + delicate purple rim highlight
 *   - Compact tilted neon-green visor band (NO tall boxy forehead, NO forehead clipping bar!)
 *   - 100% FLAT RAZOR-SHARP graphic Studio Trigger eyes: winged cat-eye black socket -> thin crisp
 *     neon-green outer ring -> black ring -> vivid flat cobalt-blue iris -> pure white pupil!
 *   - Exact anime X-wink (from Capri keyframe!), Page-7 multi-eye Soulkiller flash, and live
 *     lip-synced mouth (`▽` cute anime smile, thin crisp cat-zigzag `\/\/\/`, wide Page-6 fang grin!)
 */
function createAnimeHeadCanvas(palette) {
  const S = 1024;
  const canvas = document.createElement('canvas');
  canvas.width = S;
  canvas.height = S;
  const ctx = canvas.getContext('2d');
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.anisotropy = 4;

  const green = palette.visor_green || '#19ff5e';
  const black = palette.body_black || '#07060d';
  const purple = palette.outline_purple || '#7d20ff';
  const cobalt = '#0078ff';
  const pink = palette.hair_pink || '#ff044f';

  function drawHeadSilhouettePath(dx = 0, dy = 0) {
    ctx.beginPath();
    // Iconic Studio Trigger spiky black head + petite V-chin contour (traced from anime keyframes & Pages 2, 3, 6, 8!)
    ctx.moveTo(222 + dx, 488 + dy);          // Left temple base
    ctx.lineTo(354 + dx, 250 + dy);          // Steep left crown spike
    ctx.lineTo(436 + dx, 434 + dy);          // Forehead valley left
    ctx.lineTo(548 + dx, 286 + dy);          // Center-upper sharp anime spike
    ctx.lineTo(564 + dx, 424 + dy);          // Valley before long sweep
    ctx.lineTo(958 + dx, 148 + dy);          // Iconic LONG needle-sharp sweeping upper-right spike!
    ctx.lineTo(754 + dx, 444 + dy);          // Right temple tuck
    ctx.lineTo(942 + dx, 434 + dy);          // Dramatic secondary horizontal-right cheek spike!
    ctx.lineTo(732 + dx, 578 + dy);          // Under right cheek spike
    ctx.lineTo(768 + dx, 636 + dy);          // Tiny sharp lower-right wisp
    ctx.lineTo(688 + dx, 668 + dy);          // Right jawline
    ctx.lineTo(498 + dx, 842 + dy);          // Cute petite pointed anime V-chin!
    ctx.lineTo(272 + dx, 706 + dy);          // Left jawline
    ctx.lineTo(148 + dx, 646 + dy);          // Sharp left cheek hair spike
    ctx.lineTo(234 + dx, 560 + dy);          // Left temple indent
    ctx.closePath();
  }

  function drawOpenTriggerEye(cx, cy, rx, ry, sideSign, px, py, blinkScale, angryTilt) {
    ctx.save();
    ctx.translate(cx, cy);
    // Subtle natural tilt matching Capri's tilted green visor + expressive angry tilt
    ctx.rotate(-0.08 + angryTilt * sideSign * -0.18);

    // 1. Sharp Studio Trigger cat-eye black socket with razor-crisp outer wing lash (ZERO blurry edges!)
    ctx.fillStyle = black;
    ctx.beginPath();
    if (sideSign < 0) {
      // Viewer-left eye: bold pointed upper-left wing lash + crisp tiny upper-right inner flick (matches reference!)
      ctx.moveTo(-rx * 1.24, -ry * 0.42);
      ctx.lineTo(-rx * 0.48, -ry * 0.96);
      ctx.lineTo(rx * 0.52, -ry * 0.88);
      ctx.lineTo(rx * 1.16, -ry * 1.06); // iconic sharp inner-top lash flick!
      ctx.lineTo(rx * 0.94, -ry * 0.30);
      ctx.quadraticCurveTo(rx * 1.04, ry * 0.46, rx * 0.56, ry * 0.88);
      ctx.quadraticCurveTo(-rx * 0.14, ry * 1.02, -rx * 0.88, ry * 0.72);
      ctx.quadraticCurveTo(-rx * 1.06, ry * 0.16, -rx * 1.24, -ry * 0.42);
    } else {
      // Viewer-right eye: sweeping sharp upper-right wing lash!
      ctx.moveTo(rx * 1.34, -ry * 0.56);
      ctx.lineTo(rx * 0.48, -ry * 0.98);
      ctx.lineTo(-rx * 0.54, -ry * 0.86);
      ctx.lineTo(-rx * 1.04, -ry * 0.92);
      ctx.lineTo(-rx * 0.92, -ry * 0.24);
      ctx.quadraticCurveTo(-rx * 1.02, ry * 0.48, -rx * 0.54, ry * 0.88);
      ctx.quadraticCurveTo(rx * 0.16, ry * 1.02, rx * 0.90, ry * 0.68);
      ctx.quadraticCurveTo(rx * 1.08, ry * 0.10, rx * 1.34, -ry * 0.56);
    }
    ctx.closePath();
    ctx.fill();

    // 2. Signature flat graphic concentric rings (EXACT Cosplay Guide Pages 2, 3, 6, 7, 8 & reference!)
    //    Black socket -> CRISP THIN NEON-GREEN RING -> CRISP BLACK RING -> FLAT COBALT BLUE IRIS -> PURE WHITE PUPIL!
    const r = Math.min(rx, ry) * 0.80;
    const ox = px * r * 0.20;
    const oy = py * r * 0.14;

    // Crisp thin neon-green ring
    ctx.beginPath();
    ctx.arc(ox * 0.35, oy * 0.35, r * 0.98, 0, Math.PI * 2);
    ctx.fillStyle = green;
    ctx.fill();

    // Clean jet-black ring
    ctx.beginPath();
    ctx.arc(ox * 0.40, oy * 0.40, r * 0.86, 0, Math.PI * 2);
    ctx.fillStyle = black;
    ctx.fill();

    // Solid FLAT electric cobalt-blue anime iris (NO muddy gradient!)
    ctx.beginPath();
    ctx.arc(ox * 0.55, oy * 0.55, r * 0.70, 0, Math.PI * 2);
    ctx.fillStyle = cobalt;
    ctx.fill();

    // Razor-sharp pure white circular pupil
    ctx.beginPath();
    ctx.arc(ox * 0.90, oy * 0.90, r * 0.31, 0, Math.PI * 2);
    ctx.fillStyle = '#ffffff';
    ctx.fill();

    // 3. Crisp cel blink eyelid (snaps smoothly down in visor green with sharp angled black lash!)
    if (blinkScale > 0.02) {
      const lidY = -ry * 1.25 + ry * 2.38 * blinkScale;
      ctx.fillStyle = green;
      ctx.fillRect(-rx * 1.55, -ry * 1.30, rx * 3.1, lidY + ry * 1.30);
      ctx.fillStyle = black;
      ctx.beginPath();
      ctx.moveTo(-rx * 1.22, lidY + 8);
      ctx.quadraticCurveTo(0, lidY - 16, rx * 1.22, lidY + 4);
      ctx.quadraticCurveTo(0, lidY + 12, -rx * 1.22, lidY + 8);
      ctx.closePath();
      ctx.fill();
    }
    ctx.restore();
  }

  function drawExactAnimeWink(cx, cy, rx, ry) {
    // EXACT iconic bold graphic curved X-wink from Maxi's uploaded anime keyframe!
    ctx.save();
    ctx.translate(cx, cy);
    ctx.rotate(-0.09);
    ctx.fillStyle = black;

    // Bold sweeping curved closed-eye crescent arch (thick dramatic anime line, needle-sharp tips!)
    ctx.beginPath();
    ctx.moveTo(-rx * 1.24, ry * 0.52);
    ctx.quadraticCurveTo(-rx * 0.04, -ry * 0.48, rx * 1.18, ry * 0.14);
    ctx.quadraticCurveTo(rx * 0.06, -ry * 0.02, -rx * 1.24, ry * 0.52);
    ctx.closePath();
    ctx.fill();

    // Bold sharp crossing top lash spike (exact anime reference X-wink!)
    ctx.beginPath();
    ctx.moveTo(-rx * 0.28, -ry * 0.92);
    ctx.lineTo(rx * 0.14, -ry * 0.10);
    ctx.lineTo(rx * 0.42, ry * 0.42);
    ctx.lineTo(-rx * 0.10, -ry * 0.02);
    ctx.closePath();
    ctx.fill();
    ctx.restore();
  }

  function drawMultiEyes(elapsed) {
    // Exact Cosplay Guide Page 7 Soulkiller multi-eye swarm across the neon-green visor!
    const spots = [
      [285, 498, 38, 13, 0.28], [462, 480, 34, 12, -0.22], [588, 520, 44, 15, 0.20],
      [712, 482, 34, 12, -0.26], [312, 628, 32, 11, -0.18], [678, 616, 36, 13, 0.24],
      [496, 626, 28, 10, 0.10],
    ];
    for (const [x, y, rx, ry, rot] of spots) {
      const jx = Math.sin(elapsed * 38 + x) * 3.5;
      const jy = Math.cos(elapsed * 34 + y) * 2.5;
      ctx.save();
      ctx.translate(x + jx, y + jy);
      ctx.rotate(rot);
      ctx.fillStyle = black;
      ctx.beginPath();
      ctx.moveTo(-rx, 0);
      ctx.quadraticCurveTo(0, -ry, rx, 0);
      ctx.quadraticCurveTo(0, ry, -rx, 0);
      ctx.closePath();
      ctx.fill();
      ctx.fillStyle = cobalt;
      ctx.beginPath();
      ctx.arc(0, 0, ry * 0.68, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = '#ffffff';
      ctx.beginPath();
      ctx.arc(0, 0, ry * 0.28, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }
  }

  function drawMouth(open, mood, anim, talking, wink, elapsed) {
    ctx.save();
    ctx.translate(498, 728);
    ctx.rotate(-0.07);

    const isZigzag = !talking && (
      wink || mood === 'thinking' || mood === 'angry' || mood === 'sad'
      || anim === 'annoyed' || anim === 'thinking' || anim === 'sleepy'
    );
    const isFangGrin = (talking && open > 0.34) || anim === 't3_hack' || anim === 'mischievous_grin' || anim === 'thrown';

    if (isZigzag) {
      // Exact anime keyframe & Page 3/5 ultra-crisp delicate pure-white cat-zigzag (`\/\/\/`)
      ctx.strokeStyle = '#ffffff';
      ctx.lineWidth = 7.5;
      ctx.lineCap = 'round';
      ctx.lineJoin = 'miter';
      ctx.beginPath();
      const pts = [[-96, 4], [-56, -9], [-18, 9], [18, -10], [56, 8], [98, -7]];
      pts.forEach(([x, y], i) => {
        const w = Math.sin(elapsed * 24 + i * 1.4) * open * 16;
        if (i === 0) ctx.moveTo(x, y + w); else ctx.lineTo(x, y + w);
      });
      ctx.stroke();
    } else if (isFangGrin) {
      // Exact Cosplay Guide Page 6 exuberant sharp-toothed Studio Trigger diamond fang-grin!
      const h = 58 + open * 52;
      const w = 104 + open * 20;
      ctx.fillStyle = '#ffffff';
      ctx.beginPath();
      ctx.moveTo(-w, -10);
      ctx.lineTo(-w * 0.38, -2);
      ctx.lineTo(-w * 0.26, 18); // crisp left fang
      ctx.lineTo(-w * 0.14, -4);
      ctx.lineTo(w * 0.22, -6);
      ctx.lineTo(w * 0.36, 16);  // crisp right fang
      ctx.lineTo(w * 0.48, -8);
      ctx.lineTo(w, -20);
      ctx.lineTo(6, h);          // sharp Studio Trigger geometric V-chin smile!
      ctx.closePath();
      ctx.fill();
    } else {
      // Exact Cosplay Guide Page 2 & Page 8 dainty petite asymmetric white anime triangle smile (`▽`)!
      const h = talking ? (34 + open * 68) : 48;
      const w = talking ? (56 + open * 36) : 54;
      ctx.fillStyle = '#ffffff';
      ctx.beginPath();
      ctx.moveTo(-w, -6);
      ctx.lineTo(w * 1.06, -16); // playful cheeky upward smirk on viewer-right!
      ctx.lineTo(6, h);
      ctx.closePath();
      ctx.fill();
    }
    ctx.restore();
  }

  function render({ px = 0, py = 0, blink = 0, wink = false, multiEyes = false, open = 0, mood = 'happy', anim = 'idle_sit', talking = false, elapsed = 0 } = {}) {
    ctx.clearRect(0, 0, S, S);

    // 1. Directional offset electric-purple Studio Trigger rim along lower-left jaw & spikes (NO boxy top bar!)
    drawHeadSilhouettePath(-11, 10);
    ctx.fillStyle = purple;
    ctx.fill();

    // 2. Main jet-black spiky anime head silhouette (face + cheeks + V-chin + sweeping black bangs)
    drawHeadSilhouettePath(0, 0);
    ctx.fillStyle = black;
    ctx.fill();

    // 3. Compact tilted acid neon-green visor band wrapping snugly across her eyes (Pages 2, 3, 6, 8 & reference!)
    //    Notice how sleek & fitted it is — zero tall empty forehead!
    ctx.save();
    ctx.fillStyle = green;
    ctx.beginPath();
    ctx.moveTo(260, 480);
    ctx.lineTo(446, 466);
    ctx.lineTo(494, 594); // sharp forehead bang V-notch dipping cleanly between her eyes!
    ctx.lineTo(582, 456);
    ctx.lineTo(736, 444);
    ctx.lineTo(702, 636);
    ctx.lineTo(496, 654);
    ctx.lineTo(262, 660);
    ctx.closePath();
    ctx.fill();

    // Clip eyes neatly inside the sleek visor band!
    ctx.clip();

    // 4. Huge Expressive Flat Cel-Shaded Studio Trigger Eyes filling the visor!
    const angryTilt = (mood === 'angry' || anim === 'annoyed') ? 1 : 0;
    const manicScale = (anim === 't3_hack' || anim === 'mischievous_grin' || anim === 'thrown') ? 1.12 : 1.0;

    // Viewer-left eye (prominent & cute)
    drawOpenTriggerEye(376, 568, 92 * manicScale, 86 * manicScale, -1, px, py, blink, angryTilt);

    // Viewer-right eye (either sleek matching cobalt eye OR exact reference X-wink!)
    if (wink && !multiEyes) {
      drawExactAnimeWink(612, 558, 94, 78);
    } else {
      const rScale = (anim === 't3_hack' || anim === 'mischievous_grin') ? 0.90 : 0.96;
      drawOpenTriggerEye(608, 552, 86 * rScale, 80 * rScale, 1, px, py, blink, angryTilt);
    }

    if (multiEyes) {
      drawMultiEyes(elapsed);
    }
    ctx.restore();

    // 5. Razor-sharp sleek jet-black center anime bang slicing cleanly DOWN between her eyes!
    //    (Matches Maxi's reference photo & Cosplay Guide Pages 3 & 8 — pure sleek black bang, super cute & clean!)
    ctx.fillStyle = black;
    ctx.beginPath();
    ctx.moveTo(434, 400);
    ctx.lineTo(492, 608); // razor-pointed bang tip dipping naturally between both eyes!
    ctx.lineTo(592, 400);
    ctx.closePath();
    ctx.fill();

    // Subtle crisp left-edge temple lock cutting neatly across outer-left corner of visor (exact reference photo!)
    ctx.fillStyle = black;
    ctx.beginPath();
    ctx.moveTo(234, 446);
    ctx.lineTo(318, 442);
    ctx.lineTo(260, 566);
    ctx.closePath();
    ctx.fill();

    // 6. Cute authentic Capri mouth on her petite pointed black V-chin!
    drawMouth(open, mood, anim, talking, wink, elapsed);

    tex.needsUpdate = true;
  }

  render();
  return { texture: tex, render };
}

function shapeFromPath(segs, holes = []) {
  const shape = new THREE.Shape();
  segs.forEach((seg, i) => {
    if (i === 0) shape.moveTo(seg[0], seg[1]);
    else if (seg[0] === 'q') shape.quadraticCurveTo(seg[1], seg[2], seg[3], seg[4]);
    else shape.lineTo(seg[0], seg[1]);
  });
  shape.closePath();

  for (const holePts of holes) {
    const hole = new THREE.Path();
    holePts.forEach((pt, i) => {
      if (i === 0) hole.moveTo(pt[0], pt[1]);
      else hole.lineTo(pt[0], pt[1]);
    });
    hole.closePath();
    shape.holes.push(hole);
  }
  return shape;
}

function buildGeo(segs, depth, uvBounds = null, holes = []) {
  const geo = new THREE.ExtrudeGeometry(shapeFromPath(segs, holes), { depth, bevelEnabled: false, curveSegments: 12 });
  geo.translate(0, 0, -depth / 2);
  const pos = geo.attributes.position;
  const uv = geo.attributes.uv;
  if (uvBounds) {
    const { minX, maxX, minY, maxY } = uvBounds;
    const dx = Math.max(0.001, maxX - minX);
    const dy = Math.max(0.001, maxY - minY);
    for (let i = 0; i < pos.count; i++) {
      uv.setXY(
        i,
        THREE.MathUtils.clamp((pos.getX(i) - minX) / dx, 0.004, 0.996),
        THREE.MathUtils.clamp((pos.getY(i) - minY) / dy, 0.004, 0.996),
      );
    }
  } else {
    geo.computeBoundingBox();
    const bb = geo.boundingBox;
    const dx = Math.max(0.001, bb.max.x - bb.min.x);
    const dy = Math.max(0.001, bb.max.y - bb.min.y);
    for (let i = 0; i < pos.count; i++) {
      uv.setXY(i, (pos.getX(i) - bb.min.x) / dx, (pos.getY(i) - bb.min.y) / dy);
    }
  }
  uv.needsUpdate = true;
  return geo;
}

function expandPath(segs, pad) {
  const pts = segs.map((s) => (s[0] === 'q' ? [s[3], s[4]] : [s[0], s[1]]));
  let cx = 0, cy = 0;
  for (const [x, y] of pts) { cx += x; cy += y; }
  cx /= pts.length; cy /= pts.length;
  const push = (x, y) => {
    const dx = x - cx, dy = y - cy;
    const len = Math.hypot(dx, dy) || 1;
    return [x + (dx / len) * pad, y + (dy / len) * pad];
  };
  return segs.map((s) => {
    if (s[0] === 'q') {
      const [ncx, ncy] = push(s[1], s[2]);
      const [nx, ny] = push(s[3], s[4]);
      return ['q', ncx, ncy, nx, ny];
    }
    return push(s[0], s[1]);
  });
}

function makePiece(segs, depth, frontMat, outlineMat, {
  z = 0,
  outlinePad = 0.015,
  outlineOffset = null,
  uvBounds = null,
  holes = [],
  hitPart = null,
} = {}) {
  const group = new THREE.Group();
  const mesh = new THREE.Mesh(buildGeo(segs, depth, uvBounds, holes), frontMat);
  mesh.position.z = z;
  if (hitPart) mesh.userData.hitPart = hitPart;
  group.add(mesh);

  if (outlineMat) {
    if (outlineOffset) {
      // Crisp directional Studio Trigger cel drop-rim (Pages 3, 5, 8 exact sharp edge!)
      const rimMesh = new THREE.Mesh(buildGeo(segs, depth * 0.72, null, holes), outlineMat);
      rimMesh.position.set(outlineOffset[0], outlineOffset[1], z - 0.028);
      if (hitPart) rimMesh.userData.hitPart = hitPart;
      group.add(rimMesh);
    } else if (outlinePad > 0) {
      const outMesh = new THREE.Mesh(buildGeo(expandPath(segs, outlinePad), depth * 0.72, null, holes), outlineMat);
      outMesh.position.z = z - 0.024;
      if (hitPart) outMesh.userData.hitPart = hitPart;
      group.add(outMesh);
    }
  }
  return group;
}

function createCuteAnimeHand(mat, outlineMat, sideSign, hitPart) {
  const hand = new THREE.Group();
  hand.add(makePiece([
    [-0.032 * sideSign, 0.012], [0.038 * sideSign, 0.008],
    [0.048 * sideSign, -0.068], [-0.028 * sideSign, -0.064],
  ], 0.032, mat, outlineMat, { outlinePad: 0.010, hitPart }));
  const fingers = [
    [[-0.022, -0.030], [-0.118, -0.068], [-0.104, -0.090], [-0.018, -0.054]],
    [[-0.015, -0.058], [-0.082, -0.205], [-0.056, -0.214], [0.000, -0.064]],
    [[0.006, -0.064], [-0.008, -0.232], [0.018, -0.232], [0.025, -0.064]],
    [[0.025, -0.064], [0.058, -0.208], [0.080, -0.194], [0.040, -0.058]],
    [[0.039, -0.052], [0.112, -0.152], [0.128, -0.132], [0.048, -0.040]],
  ];
  for (const pts of fingers) {
    hand.add(makePiece(pts.map(([x, y]) => [x * sideSign, y]), 0.018, mat, outlineMat, { outlinePad: 0.008, hitPart }));
  }
  return hand;
}

export function createCapriRig(appearance = {}, animConfig = {}) {
  const root = new THREE.Group();

  const pinkHex = appearance.hair_pink || '#ff044f';
  const greenHex = appearance.visor_green || '#19ff5e';
  const purpleHex = appearance.outline_purple || '#7d20ff';
  const blackHex = appearance.body_black || '#07060d';

  const hairTex = createCelSpeckleHairTexture(pinkHex, appearance.hair_speckle || '#ffffff');
  const bodyPinkTex = createBodyPinkTexture(pinkHex);
  const headCanvas = createAnimeHeadCanvas(appearance);

  const matHairPink = new THREE.MeshBasicMaterial({ map: hairTex });
  const matBodyPink = new THREE.MeshBasicMaterial({ map: bodyPinkTex });
  const matSolidPink = new THREE.MeshBasicMaterial({ color: pinkHex });
  const matBlack = new THREE.MeshBasicMaterial({ color: blackHex });
  const matGreen = new THREE.MeshBasicMaterial({ color: greenHex });
  const matPurple = new THREE.MeshBasicMaterial({ color: purpleHex });
  const matPinstripe = new THREE.MeshBasicMaterial({ color: appearance.pinstripe_pink || '#ff2a70' });
  const matHead = new THREE.MeshBasicMaterial({ map: headCanvas.texture, transparent: true, alphaTest: 0.04 });

  // Authentic Page-5 Studio Trigger proportions:
  // feet y=0 | hips y=2.50 | shoulders y=3.40 | head center y=3.84 | top of sweeping hair spires y=5.95
  const pelvis = new THREE.Group();
  pelvis.position.set(0, 2.50, 0);
  root.add(pelvis);

  // ── 1. SLEEK DIAGONAL ANIME MINI-WRAP / HIPS (Page 4 & 5) ──
  pelvis.add(makePiece([
    [-0.28, 0.13], [0.02, 0.16], [0.21, 0.10],
    [0.31, -0.35], [0.14, -0.24], [0.03, -0.10],
    [-0.14, 0.06], [-0.26, -0.02],
  ], 0.12, matBlack, matPurple, { z: 0.03, outlinePad: 0.015, hitPart: 'torso' }));

  for (let i = 0; i < 6; i++) {
    const x0 = -0.19 + i * 0.072;
    pelvis.add(makePiece([
      [x0, 0.11], [x0 + 0.009, 0.11], [x0 + 0.092, -0.24 + i * 0.018], [x0 + 0.083, -0.24 + i * 0.018],
    ], 0.01, matPinstripe, null, { z: 0.098, hitPart: 'torso' }));
  }

  // ── 2. SLENDER STUDIO TRIGGER HOURGLASS TORSO (Pages 5 & 8) ─
  const torso = new THREE.Group();
  torso.position.set(0, 0.10, 0);
  pelvis.add(torso);

  // Lower sleek pink hip-waist flare
  torso.add(makePiece([
    [-0.27, 0.03], [0.19, 0.02],
    [0.09, 0.41], [-0.07, 0.41],
  ], 0.12, matBodyPink, matPurple, { z: 0.01, outlinePad: 0.015, hitPart: 'torso' }));

  // Sharp neon-green waist cutout accent (Page 5 & 8)
  torso.add(makePiece([
    [-0.19, 0.19], [-0.04, 0.40], [-0.08, 0.16],
  ], 0.035, matGreen, null, { z: 0.08, hitPart: 'torso' }));

  // Upper slender pink bodice
  torso.add(makePiece([
    [-0.17, 0.85], [0.19, 0.86],
    [0.14, 0.48], [0.04, 0.36],
    [-0.05, 0.37], [-0.14, 0.50],
  ], 0.13, matBodyPink, matPurple, { z: 0.02, outlinePad: 0.015, hitPart: 'torso' }));

  // Sleek Studio Trigger bodice angular waist cutouts & collarbone trim (Pages 5 & 8 — refined, not clunky!)
  torso.add(makePiece([
    [-0.17, 0.62], [-0.07, 0.50], [-0.15, 0.39], [-0.18, 0.52],
  ], 0.025, matBlack, null, { z: 0.092, hitPart: 'torso' }));
  torso.add(makePiece([
    [0.17, 0.64], [0.05, 0.46], [0.14, 0.36], [0.18, 0.54],
  ], 0.025, matBlack, null, { z: 0.092, hitPart: 'torso' }));
  torso.add(makePiece([
    [-0.08, 0.85], [0.09, 0.86], [0.02, 0.72],
  ], 0.025, matBlack, null, { z: 0.092, hitPart: 'torso' }));
  torso.add(makePiece([
    [-0.05, 0.44], [0.06, 0.25], [0.01, 0.23], [-0.08, 0.41],
  ], 0.025, matBlack, null, { z: 0.092, hitPart: 'torso' }));

  // Delicate slender anime neck with pink throat band (Pages 5 & 8)
  const neck = new THREE.Group();
  neck.position.set(0.01, 0.86, 0.02);
  torso.add(neck);
  neck.add(makePiece([
    [-0.044, -0.02], [0.044, -0.02], [0.036, 0.32], [-0.036, 0.32],
  ], 0.07, matBlack, matPurple, { outlinePad: 0.012, hitPart: 'head' }));
  neck.add(makePiece([
    [-0.026, 0.06], [0.028, 0.08], [0.018, 0.15], [-0.026, 0.13],
  ], 0.02, matSolidPink, null, { z: 0.044, hitPart: 'head' }));

  // ── 3. VIEWER-LEFT ARM (Neon-Green Shoulder -> Slender Black Arm -> Clawed Hand) ─
  const rightShoulder = new THREE.Group();
  rightShoulder.position.set(-0.16, 0.81, 0.02);
  torso.add(rightShoulder);

  rightShoulder.add(makePiece([
    [0.04, 0.06], [-0.12, 0.04], [-0.23, -0.17], [-0.09, -0.27], [0.04, -0.07],
  ], 0.09, matGreen, matPurple, { z: 0.02, outlinePad: 0.014, hitPart: 'right_arm' }));

  rightShoulder.add(makePiece([
    [-0.11, -0.18], [-0.20, -0.14], [-0.39, -0.52], [-0.31, -0.55],
  ], 0.072, matBlack, matPurple, { outlinePad: 0.013, hitPart: 'right_arm' }));

  const rightElbow = new THREE.Group();
  rightElbow.position.set(-0.35, -0.53, 0);
  rightShoulder.add(rightElbow);
  rightElbow.add(makePiece([
    [0.034, 0.028], [-0.040, -0.012], [-0.31, -0.47], [-0.24, -0.50],
  ], 0.064, matBlack, matPurple, { outlinePad: 0.012, hitPart: 'right_arm' }));

  const rightHand = createCuteAnimeHand(matBlack, matPurple, -1, 'right_hand');
  rightHand.position.set(-0.27, -0.48, 0.01);
  rightElbow.add(rightHand);

  // ── 4. VIEWER-RIGHT ARM (Hot-Pink Arm w/ Black Bicep Stripe -> Pink Hand) ─
  const leftShoulder = new THREE.Group();
  leftShoulder.position.set(0.17, 0.81, 0.02);
  torso.add(leftShoulder);

  leftShoulder.add(makePiece([
    [-0.03, 0.06], [0.11, 0.04], [0.20, -0.55], [0.11, -0.56], [-0.01, -0.11],
  ], 0.08, matBodyPink, matPurple, { outlinePad: 0.014, hitPart: 'left_arm' }));

  leftShoulder.add(makePiece([
    [0.03, -0.13], [0.14, -0.18], [0.16, -0.28], [0.05, -0.22],
  ], 0.025, matBlack, null, { z: 0.046, hitPart: 'left_arm' }));

  const leftElbow = new THREE.Group();
  leftElbow.position.set(0.15, -0.55, 0);
  leftShoulder.add(leftElbow);
  leftElbow.add(makePiece([
    [-0.038, 0.02], [0.040, 0.02], [0.15, -0.52], [0.075, -0.53],
  ], 0.064, matBodyPink, matPurple, { outlinePad: 0.012, hitPart: 'left_arm' }));

  const leftHand = createCuteAnimeHand(matSolidPink, matPurple, 1, 'left_hand');
  leftHand.position.set(0.11, -0.51, 0.01);
  leftElbow.add(leftHand);

  // ── 5. VIEWER-LEFT LEG (Green Pentagon Thigh -> Sleek Black Stiletto + Green Shards, Page 4!) ─
  const rightHip = new THREE.Group();
  rightHip.position.set(-0.15, -0.01, 0);
  pelvis.add(rightHip);

  rightHip.add(makePiece([
    [-0.10, 0.06], [0.05, 0.04], [0.15, -0.28], [0.11, -0.66],
    [-0.11, -0.45], [-0.13, -0.18],
  ], 0.11, matGreen, matPurple, { z: 0.01, outlinePad: 0.014, hitPart: 'body' }));

  rightHip.add(makePiece([
    [-0.10, -0.43], [0.11, -0.60], [0.09, -1.24], [-0.03, -1.24], [-0.09, -0.82],
  ], 0.10, matBlack, matPurple, { outlinePad: 0.014, hitPart: 'body' }));

  const rightKnee = new THREE.Group();
  rightKnee.position.set(0.03, -1.23, 0);
  rightHip.add(rightKnee);

  // Sleek Studio Trigger sculpted calf + razor-pointed stiletto heel (Page 4!)
  rightKnee.add(makePiece([
    [-0.055, 0.04], [0.058, 0.02], [0.14, -0.34], [0.09, -0.68],
    [0.06, -1.04], [0.12, -1.20], [0.04, -1.06], [-0.05, -1.27],
    [-0.05, -0.88], [-0.01, -0.40],
  ], 0.082, matBlack, matPurple, { outlinePad: 0.014, hitPart: 'body' }));

  const rightShinShards = new THREE.Group();
  rightShinShards.add(makePiece([
    [-0.42, 0.02], [-0.25, -0.10], [-0.13, -1.04], [-0.28, -0.48],
  ], 0.032, matGreen, matPurple, { z: -0.06, outlineOffset: [-0.022, -0.016] }));
  rightShinShards.add(makePiece([
    [-0.48, -0.64], [-0.32, -0.48], [-0.22, -1.16], [-0.37, -0.92],
  ], 0.032, matGreen, matPurple, { z: -0.05, outlineOffset: [-0.020, -0.016] }));
  rightKnee.add(rightShinShards);

  // ── 6. VIEWER-RIGHT LEG (Hot-Pink Twin-Band Thigh -> Sleek Pink Stiletto + Pink Shard, Page 4!) ─
  const leftHip = new THREE.Group();
  leftHip.position.set(0.10, -0.03, 0);
  pelvis.add(leftHip);

  leftHip.add(makePiece([
    [-0.05, 0.02], [0.14, 0.06], [0.21, -0.52], [0.18, -1.23],
    [0.06, -1.23], [-0.02, -0.54],
  ], 0.10, matBodyPink, matPurple, { outlinePad: 0.014, hitPart: 'body' }));

  leftHip.add(makePiece([
    [-0.01, -0.25], [0.16, -0.15], [0.18, -0.25], [0.01, -0.35],
  ], 0.022, matBlack, null, { z: 0.058, hitPart: 'body' }));
  leftHip.add(makePiece([
    [0.02, -0.50], [0.19, -0.41], [0.20, -0.51], [0.03, -0.60],
  ], 0.022, matBlack, null, { z: 0.058, hitPart: 'body' }));

  const leftKnee = new THREE.Group();
  leftKnee.position.set(0.12, -1.22, 0);
  leftHip.add(leftKnee);

  leftKnee.add(makePiece([
    [-0.052, 0.04], [0.058, 0.02], [0.14, -0.38], [0.12, -0.74],
    [0.19, -1.26], [0.09, -1.12], [0.03, -0.78], [-0.03, -0.30],
  ], 0.082, matBodyPink, matPurple, { outlinePad: 0.014, hitPart: 'body' }));

  const leftShinShard = makePiece([
    [0.30, -0.56], [0.56, -0.06], [0.34, -1.14], [0.23, -0.96],
  ], 0.032, matSolidPink, matPurple, { z: -0.06, outlineOffset: [0.022, -0.018] });
  leftKnee.add(leftShinShard);

  // ── 7. ARCHITECTURAL STUDIO TRIGGER PINK HAIR + UNIFIED HIGH-DPI ANIME HEAD (Pages 2, 3, 5, 6, 8!) ─
  const headGroup = new THREE.Group();
  headGroup.position.set(0.0, 0.34, 0.03);
  neck.add(headGroup);

  const hairGroup = new THREE.Group();
  hairGroup.position.set(-0.02, 0.02, -0.16);
  headGroup.add(hairGroup);

  // Exact Page-3 & Page-5 angular cyberpunk graffiti hair silhouette — razor-straight faceted slabs
  // with arched inner neck clearance (NO horizontal shelf behind her chin!) and ONE sleek upper-right cutout slash!
  const triggerHairOuter = [
    [-1.12, -0.52], [-1.36, -0.12], [-1.72, 0.62], [-1.32, 0.96],
    [-1.56, 1.48], [-1.18, 1.62], [-0.72, 2.34], [-0.62, 2.26],
    [-0.98, 1.56], [-0.40, 1.98], [0.02, 2.08], [-0.26, 2.38],
    [0.36, 2.46], [0.08, 2.04], [0.76, 2.22], [1.06, 1.84],
    [1.12, 1.44], [1.34, 2.40], [1.44, 1.38], [1.42, 0.72],
    [1.62, 0.88], [1.44, -0.18], [1.28, -0.48], [1.22, -0.04],
    [1.04, -0.94], [0.92, -0.18], [0.68, -0.54], [0.54, 0.04],
    [0.34, 0.30], [-0.34, 0.30], [-0.52, 0.04], [-0.74, -0.54], [-0.94, -0.12],
  ];

  // ONE sleek asymmetric Studio Trigger diagonal negative-space slash in the upper-right hair (Pages 3 & 5!)
  const triggerHairHoles = [
    [
      [0.64, 1.38], [0.96, 1.82], [1.04, 1.18], [0.80, 1.00],
    ],
  ];

  const hairUvBounds = { minX: -1.75, maxX: 1.65, minY: -0.96, maxY: 2.50 };

  hairGroup.add(makePiece(triggerHairOuter, 0.20, matHairPink, matPurple, {
    z: -0.04,
    outlineOffset: [-0.044, -0.036],
    uvBounds: hairUvBounds,
    holes: triggerHairHoles,
    hitPart: 'head',
  }));

  // Deep jet-black shadow spikes hanging beneath her pink cheek locks (Page 3 & 5 detail!)
  hairGroup.add(makePiece([
    [-1.16, -0.04], [-0.98, -0.82], [-0.74, -0.18],
  ], 0.08, matBlack, matPurple, { z: -0.10, outlineOffset: [-0.022, -0.018] }));
  hairGroup.add(makePiece([
    [-0.72, -0.16], [-0.52, -0.68], [-0.36, -0.14],
  ], 0.07, matBlack, matPurple, { z: -0.10, outlineOffset: [-0.018, -0.016] }));
  hairGroup.add(makePiece([
    [0.58, -0.14], [0.84, -0.80], [1.02, -0.14],
  ], 0.08, matBlack, matPurple, { z: -0.10, outlineOffset: [0.020, -0.018] }));

  // Razor-sharp floating Studio Trigger hair shards (Pages 3, 5, 8!)
  const floatingHairShards = [];
  const shardSpecs = [
    { pts: [[-1.78, 0.98], [-1.52, 1.72], [-1.46, 1.24]], phase: 0.2 },
    { pts: [[-0.10, 2.48], [0.56, 2.34], [0.16, 2.26]], phase: 1.1 },
    { pts: [[1.48, 1.22], [1.80, 1.90], [1.56, 0.92]], phase: 2.0 },
    { pts: [[1.46, -0.32], [1.62, 0.14], [1.52, -0.86]], phase: 3.1 },
    { pts: [[-1.50, -0.26], [-1.36, -0.78], [-1.58, -0.58]], phase: 4.3 },
    { pts: [[0.84, 1.88], [1.14, 2.38], [1.02, 1.82]], phase: 5.2 },
  ];
  for (const spec of shardSpecs) {
    const sh = makePiece(spec.pts, 0.045, matHairPink, matPurple, {
      z: 0.02, outlineOffset: [-0.022, -0.018], uvBounds: hairUvBounds,
    });
    sh.userData.phase = spec.phase;
    hairGroup.add(sh);
    floatingHairShards.push(sh);
  }

  // Unified high-DPI Studio Trigger anime head plane (face + visor + eyes + chin + sweeping black bangs!)
  // Sized 1.44 x 1.44 so her sweeping upper-right black spike extends dramatically across the pink hair
  // while keeping her anime face crisp, cute, prominent, and 100% seam-free!
  const headMesh = new THREE.Mesh(new THREE.PlaneGeometry(1.44, 1.44), matHead);
  headMesh.position.set(0.04, 0.20, 0.16);
  headMesh.userData.hitPart = 'head';
  headGroup.add(headMesh);

  // Netrunner T3 Hack Electric Lightning Burst
  const hackBurstGroup = new THREE.Group();
  hackBurstGroup.visible = false;
  for (let i = 0; i < 6; i++) {
    const boltMat = i % 2 === 0 ? matGreen : matSolidPink;
    const angle = (i / 6) * Math.PI * 2;
    const bolt = makePiece([
      [0, 0], [0.36, 0.10], [0.22, 0.24], [0.78, 0.40], [0.28, 0.16], [0.42, 0.04],
    ], 0.02, boltMat, matPurple, { z: -0.05, outlineOffset: [-0.016, -0.014] });
    bolt.position.set(Math.cos(angle) * 0.44, 2.90 + Math.sin(angle) * 0.56, 0.05);
    bolt.rotation.z = angle;
    hackBurstGroup.add(bolt);
  }
  root.add(hackBurstGroup);

  // ── Animation State Machine ────────────────────────────────
  let currentAnim = 'walk_in';
  let animElapsed = 0;
  let idleSeconds = 0;
  let blinkTimer = 2.6;
  let blinkAmt = 0;
  let idleWinkTimer = 7.5;
  let idleWinkRem = 0;
  let swingAngle = 0;
  let swingVel = 0;
  let spinAngle = 0;
  let spinVel = 0;
  let airVx = 0;
  let airVy = 0;
  let bounceRecoil = 0;
  let teleportBurstRem = 0;
  let grabbedPart = null;
  let dragVx = 0;

  function triggerTeleportFlash(sec = 0.38) {
    teleportBurstRem = Math.max(teleportBurstRem, sec);
  }

  let snapNextFrame = false;

  function normalizeAngle(rad) {
    return Math.atan2(Math.sin(rad), Math.cos(rad));
  }

  function setAnimation(name, snap = false) {
    if (!name) return;
    currentAnim = name;
    animElapsed = 0;
    if (snap) snapNextFrame = true;
    if (name !== 'sleepy') idleSeconds = 0;
  }

  function startGrab(part) {
    grabbedPart = part;
    currentAnim = part.includes('hand') ? 'grabbed_hand' : 'grabbed_arm';
    pelvis.rotation.z = normalizeAngle(pelvis.rotation.z);
    swingAngle = pelvis.rotation.z;
    swingVel = 0;
    spinAngle = 0;
    spinVel = 0;
    airVx = 0;
    airVy = 0;
    bounceRecoil = 0;
    animElapsed = 0;
    idleSeconds = 0;
  }

  function startThrow(vx, vy) {
    const spinGain = animConfig.grab_drag?.spin_gain ?? 0.0042;
    grabbedPart = null;
    currentAnim = 'thrown';
    animElapsed = 0;
    idleSeconds = 0;
    airVx = vx;
    airVy = vy;
    spinAngle = normalizeAngle(pelvis.rotation.z);
    const baseSpin = -vx * spinGain + (vx >= 0 ? -1 : 1) * Math.min(2.5, Math.abs(vy) * spinGain * 0.25);
    spinVel = THREE.MathUtils.clamp(baseSpin, -14.0, 14.0);
    bounceRecoil = 0;
  }

  function setAirVelocity(vx, vy) {
    airVx = vx;
    airVy = vy;
  }

  function onBounce(surface, vx, vy) {
    const spinGain = animConfig.grab_drag?.spin_gain ?? 0.0042;
    airVx = vx;
    airVy = vy;
    bounceRecoil = 1.0;
    if (surface === 'wall') {
      spinVel = THREE.MathUtils.clamp(-spinVel * 0.65 - vx * spinGain * 0.45, -14.0, 14.0);
    } else if (surface === 'ceiling') {
      spinVel = THREE.MathUtils.clamp(-spinVel * 0.55 - vx * spinGain * 0.35, -12.0, 12.0);
    } else {
      spinVel = THREE.MathUtils.clamp(spinVel * 0.45 - vx * spinGain * 0.5, -10.0, 10.0);
    }
  }

  function endGrab() {
    grabbedPart = null;
    pelvis.rotation.z = normalizeAngle(pelvis.rotation.z);
    swingAngle = 0;
    swingVel = 0;
    spinAngle = 0;
    spinVel = 0;
    airVx = 0;
    airVy = 0;
    bounceRecoil = 0;
    currentAnim = 'landing';
    animElapsed = 0;
  }

  function setDragVelocity(vx) { dragVx = vx; }
  function lerp(a, b, t) { return a + (b - a) * Math.min(1, t); }

  function update(dt, elapsed, {
    mouthLevel = 0,
    mood = 'happy',
    state = 'dormant',
    pointerNormX = 0,
    pointerNormY = 0,
    talking = false,
    forceWink = false,
  } = {}) {
    animElapsed += dt;
    if (['idle_sit', 'idle_stand'].includes(currentAnim) && !talking) {
      idleSeconds += dt;
      if (idleSeconds > (animConfig.idle?.sleepy_after_idle_sec ?? 240)) currentAnim = 'sleepy';
    } else {
      idleSeconds = 0;
    }

    const s = snapNextFrame ? 1.0 : Math.min(1, dt * 11);
    snapNextFrame = false;
    const jawGain = animConfig.lipsync?.jaw_open_gain ?? 1.45;

    let pelvisY = 2.50, pelvisRotZ = 0, pelvisRotY = 0;
    let torsoRotX = 0, torsoRotZ = 0;
    let rHipX = 0, rHipZ = 0.04, rKneeX = 0, rKneeZ = 0;
    let lHipX = 0, lHipZ = -0.04, lKneeX = 0, lKneeZ = 0;
    let rShZ = 0.0, rElbZ = 0.0, rShX = 0;
    let lShZ = 0.0, lElbZ = 0.0, lShX = 0;
    let headRotX = 0, headRotY = 0, headRotZ = -0.08;

    if (currentAnim === 'walk_in') {
      const f = (animConfig.entrance?.stride_frequency ?? 7.4) * elapsed;
      const stride = Math.sin(f);
      const strideOpp = Math.sin(f + Math.PI);
      pelvisY = 2.50 + Math.abs(Math.cos(f)) * 0.14;
      pelvisRotY = -0.36;
      torsoRotZ = stride * 0.07;
      rHipZ = -0.15 + stride * 0.36;
      rKneeZ = Math.max(0, stride) * 0.44;
      lHipZ = 0.08 + strideOpp * 0.36;
      lKneeZ = Math.max(0, strideOpp) * 0.44;
      rShZ = -0.22 + strideOpp * 0.44;
      lShZ = 0.22 + stride * 0.44;
      headRotY = 0.24;
      headRotZ = -0.07 + Math.sin(f) * 0.06;
    } else if (currentAnim === 'idle_sit') {
      // EXACT Cosplay Guide Page-8 perched sitting pose on the taskbar!
      // Viewer-left green thigh tucked flat horizontally to viewer-left along the taskbar ledge + black shin folded cleanly back;
      // Viewer-right pink leg angled gracefully outward-right & dangling gently over the edge!
      const swSpeed = animConfig.idle?.sit_leg_swing_speed ?? 1.85;
      const swAmp = animConfig.idle?.sit_leg_swing_amp ?? 0.14;
      const swing = Math.sin(elapsed * swSpeed) * swAmp;
      pelvisY = 1.44 + Math.sin(elapsed * 2.0) * 0.022;
      pelvisRotZ = -0.02;
      torsoRotZ = 0.03 + Math.sin(elapsed * 0.9) * 0.02;
      rHipZ = -1.48; rKneeZ = 2.86;
      lHipZ = 1.16; lKneeZ = -1.78 - swing;
      rShZ = 0.48; rElbZ = 0.62;
      lShZ = -0.32; lElbZ = -0.62;
      headRotZ = -0.09 + Math.sin(elapsed * 0.9) * 0.04;
    } else if (currentAnim === 'idle_stand') {
      // Exact Cosplay Guide Page-5 chic confident stance
      pelvisY = 2.50 + Math.sin(elapsed * 2.0) * 0.022;
      pelvisRotZ = -0.04;
      torsoRotZ = 0.05 + Math.sin(elapsed * 1.1) * 0.02;
      rHipZ = 0.03; lHipZ = -0.07;
      rShZ = -0.44 + Math.sin(elapsed * 1.4) * 0.035; rElbZ = -0.08;
      lShZ = 0.14 - Math.sin(elapsed * 1.4) * 0.03; lElbZ = -0.06;
      headRotZ = -0.09 + Math.sin(elapsed * 0.9) * 0.03;
    } else if (currentAnim === 'grabbed_hand' || currentAnim === 'grabbed_arm') {
      const k = animConfig.grab_drag?.pendulum_stiffness ?? 18.0;
      const d = animConfig.grab_drag?.pendulum_damping ?? 0.88;
      const targetAngle = THREE.MathUtils.clamp(-dragVx * 0.00055, -0.50, 0.50);
      swingVel = (swingVel + (targetAngle - swingAngle) * k * dt) * Math.pow(d, dt * 60);
      swingAngle += swingVel * dt;

      pelvisY = 2.34;
      pelvisRotZ = swingAngle;
      torsoRotZ = swingAngle * 0.38;
      const kick = Math.sin(elapsed * (animConfig.grab_drag?.dangle_kick_speed ?? 9.5)) * (animConfig.grab_drag?.dangle_kick_amp ?? 0.38);
      rHipZ = -0.22 + kick * 0.4; rKneeZ = 0.42 + Math.abs(kick) * 0.45;
      lHipZ = 0.22 - kick * 0.4; lKneeZ = -0.42 - Math.abs(Math.cos(elapsed * 9.5)) * 0.45;

      if (grabbedPart === 'right_hand' || grabbedPart === 'right_arm') {
        rShZ = -2.28; rElbZ = 0.18; lShZ = 0.50 + kick * 0.22; lElbZ = 0.22;
      } else {
        lShZ = 2.28; lElbZ = -0.18; rShZ = -0.50 - kick * 0.22; rElbZ = -0.22;
      }
      headRotZ = -swingAngle * 0.55;
      dragVx *= 0.82;
    } else if (currentAnim === 'thrown') {
      spinVel *= Math.pow(0.992, dt * 60);
      spinAngle += spinVel * dt;
      if (bounceRecoil > 0) bounceRecoil = Math.max(0, bounceRecoil - dt * 5.2);

      const flail = Math.sin(elapsed * 18.0);
      const flailOpp = Math.cos(elapsed * 16.5);
      pelvisY = 2.38 - bounceRecoil * 0.24;
      pelvisRotZ = spinAngle;
      torsoRotZ = THREE.MathUtils.clamp(-airVx * 0.00018, -0.28, 0.28) + flail * 0.12;
      rHipZ = -0.34 + flail * 0.52;
      rKneeZ = 0.65 + Math.abs(flail) * 0.55;
      lHipZ = 0.34 + flailOpp * 0.52;
      lKneeZ = -0.65 - Math.abs(flailOpp) * 0.55;
      rShZ = -2.10 + flail * 0.45;
      rElbZ = 0.32 + Math.abs(flail) * 0.25;
      lShZ = 2.10 - flailOpp * 0.45;
      lElbZ = -0.32 - Math.abs(flailOpp) * 0.25;
      headRotZ = THREE.MathUtils.clamp(spinVel * 0.04, -0.35, 0.35) + flail * 0.08;
      swingAngle = THREE.MathUtils.clamp(-airVx * 0.0004, -0.65, 0.65);
    } else if (currentAnim === 'landing') {
      const p = Math.min(1, animElapsed / (animConfig.grab_drag?.landing_bounce_sec ?? 0.45));
      const squash = Math.sin(p * Math.PI);
      pelvisY = 2.38 - squash * 0.52;
      rHipZ = -0.42 * squash; rKneeZ = 0.84 * squash;
      lHipZ = 0.42 * squash; lKneeZ = -0.84 * squash;
      rShZ = -0.58 * squash; lShZ = 0.58 * squash;
      if (p >= 1) setAnimation('idle_sit');
    } else if (currentAnim === 'head_click') {
      const p = Math.min(1, animElapsed / (animConfig.reactions?.head_click_sec ?? 0.55));
      const bump = Math.sin(p * Math.PI);
      pelvisY = 1.56 - bump * 0.08;
      rHipZ = -1.52; rKneeZ = 2.66; lHipZ = 1.06; lKneeZ = -1.56;
      rShZ = 0.46 - bump * 0.38; lShZ = -0.30 + bump * 0.28;
      headRotZ = 0.20 * bump - 0.08;
      if (p >= 1) setAnimation('idle_sit');
    } else if (currentAnim === 'headpat') {
      const p = Math.min(1, animElapsed / (animConfig.reactions?.headpat_sec ?? 1.05));
      const nuzzle = Math.sin(p * Math.PI * 3) * (1 - p * 0.4);
      const dip = Math.sin(p * Math.PI);
      pelvisY = 1.48 - dip * 0.06;
      rHipZ = -1.48; rKneeZ = 2.86; lHipZ = 1.16; lKneeZ = -1.78 - nuzzle * 0.22;
      torsoRotZ = nuzzle * 0.08;
      rShZ = 0.62 + dip * 0.16; rElbZ = 0.85;
      lShZ = -0.52 - dip * 0.16; lElbZ = -0.85;
      headRotZ = -0.06 + nuzzle * 0.22;
      headRotX = 0.08 * dip;
      if (p >= 1) setAnimation('idle_sit');
    } else if (currentAnim === 'poke_torso') {
      const p = Math.min(1, animElapsed / (animConfig.reactions?.poke_react_sec ?? 0.85));
      const recoil = Math.sin(p * Math.PI * 2) * (1 - p);
      pelvisY = 1.56;
      rHipZ = -1.52; rKneeZ = 2.66; lHipZ = 1.06; lKneeZ = -1.56;
      torsoRotZ = recoil * 0.20;
      rShZ = -0.80 * Math.abs(recoil); lShZ = 0.80 * Math.abs(recoil);
      if (p >= 1) setAnimation('idle_sit');
    } else if (currentAnim === 'happy_hop' || currentAnim === 'wave') {
      const p = Math.min(1, animElapsed / (animConfig.reactions?.happy_hop_sec ?? 1.1));
      const hop = Math.abs(Math.sin(p * Math.PI * 2)) * 0.36;
      pelvisY = 2.50 + hop;
      rShZ = -2.18 + Math.sin(elapsed * 18) * 0.28; rElbZ = 0.22;
      lShZ = 0.30;
      headRotZ = -0.09 + Math.sin(elapsed * 10) * 0.10;
      if (p >= 1 && !talking) setAnimation('idle_sit');
    } else if (currentAnim === 'listening') {
      pelvisY = 1.62;
      rHipZ = -1.48; rKneeZ = 2.60; lHipZ = 1.02; lKneeZ = -1.50;
      torsoRotX = 0.12; headRotZ = 0.12;
      rShZ = -0.24; rElbZ = -0.40; lShZ = 0.26; lElbZ = 0.40;
    } else if (currentAnim === 'thinking') {
      pelvisY = 1.82 + Math.sin(elapsed * 2.6) * 0.08;
      rHipZ = -1.40; rKneeZ = 2.48; lHipZ = 0.94; lKneeZ = -1.38;
      headRotZ = -0.14; rShZ = 0.80; rElbZ = 1.30; lShZ = -0.26;
    } else if (currentAnim === 't3_hack') {
      pelvisY = 2.62 + Math.sin(elapsed * 8) * 0.06;
      rShZ = -1.16; rElbZ = -0.10; lShZ = 1.16; lElbZ = 0.10;
      rHipZ = -0.15; lHipZ = 0.15;
      if (animElapsed > (animConfig.reactions?.t3_hack_burst_sec ?? 1.8) && !talking) setAnimation('idle_sit');
    } else if (currentAnim === 'glitch_eyes' || currentAnim === 'mischievous_grin') {
      pelvisY = 1.60 + Math.sin(elapsed * 3) * 0.04;
      rHipZ = -1.52; rKneeZ = 2.66; lHipZ = 1.06; lKneeZ = -1.56;
      headRotZ = -0.08 + Math.sin(elapsed * 7) * 0.07;
      rShZ = -0.38; lShZ = 0.38;
      if (animElapsed > 2.2 && !talking) setAnimation('idle_sit');
    } else if (currentAnim === 'annoyed') {
      pelvisY = 2.50;
      rShZ = 0.48; rElbZ = 1.12; lShZ = -0.48; lElbZ = -1.12;
      headRotZ = -0.13;
      if (animElapsed > 2.4 && !talking) setAnimation('idle_sit');
    } else if (currentAnim === 'sleepy') {
      pelvisY = 1.50 + Math.sin(elapsed * 1.1) * 0.02;
      rHipZ = -1.52; rKneeZ = 2.66; lHipZ = 1.06; lKneeZ = -1.56;
      headRotX = 0.20 + Math.sin(elapsed * 1.1) * 0.05; headRotZ = 0.16;
    }

    if (talking) {
      const g = Math.min(1, mouthLevel * 1.4);
      rShZ -= g * 0.24 * Math.sin(elapsed * 7.5);
      lShZ += g * 0.24 * Math.cos(elapsed * 6.8);
      headRotZ += Math.sin(elapsed * 6.5) * g * 0.06;
      pelvisY += g * 0.04;
    }

    if (currentAnim !== 'walk_in' && currentAnim !== 'sleepy') {
      headRotY += THREE.MathUtils.clamp(pointerNormX * 0.24, -0.32, 0.32);
      headRotX += THREE.MathUtils.clamp(-pointerNormY * 0.12, -0.18, 0.18);
    }

    pelvis.position.y = lerp(pelvis.position.y, pelvisY, s);
    pelvis.rotation.z = currentAnim === 'thrown' ? pelvisRotZ : lerp(pelvis.rotation.z, pelvisRotZ, s);
    pelvis.rotation.y = lerp(pelvis.rotation.y, pelvisRotY, s);
    torso.rotation.x = lerp(torso.rotation.x, torsoRotX, s);
    torso.rotation.z = lerp(torso.rotation.z, torsoRotZ, s);

    rightHip.rotation.x = lerp(rightHip.rotation.x, rHipX, s);
    rightHip.rotation.z = lerp(rightHip.rotation.z, rHipZ, s);
    rightKnee.rotation.x = lerp(rightKnee.rotation.x, rKneeX, s);
    rightKnee.rotation.z = lerp(rightKnee.rotation.z, rKneeZ, s);

    leftHip.rotation.x = lerp(leftHip.rotation.x, lHipX, s);
    leftHip.rotation.z = lerp(leftHip.rotation.z, lHipZ, s);
    leftKnee.rotation.x = lerp(leftKnee.rotation.x, lKneeX, s);
    leftKnee.rotation.z = lerp(leftKnee.rotation.z, lKneeZ, s);

    rightShoulder.rotation.z = lerp(rightShoulder.rotation.z, rShZ, s);
    rightShoulder.rotation.x = lerp(rightShoulder.rotation.x, rShX, s);
    rightElbow.rotation.z = lerp(rightElbow.rotation.z, rElbZ, s);

    leftShoulder.rotation.z = lerp(leftShoulder.rotation.z, lShZ, s);
    leftShoulder.rotation.x = lerp(leftShoulder.rotation.x, lShX, s);
    leftElbow.rotation.z = lerp(leftElbow.rotation.z, lElbZ, s);

    headGroup.rotation.x = lerp(headGroup.rotation.x, headRotX, s);
    headGroup.rotation.y = lerp(headGroup.rotation.y, headRotY, s);
    headGroup.rotation.z = lerp(headGroup.rotation.z, headRotZ, s);

    // Floating hair cloud & shin energy shards
    const hfSpeed = animConfig.idle?.hair_float_speed ?? 1.5;
    const hfAmp = animConfig.idle?.hair_float_amp ?? 0.04;
    hairGroup.position.y = 0.02 + Math.sin(elapsed * hfSpeed) * hfAmp;
    hairGroup.rotation.z = Math.sin(elapsed * hfSpeed * 0.7) * 0.018 - swingAngle * 0.35;

    for (const sh of floatingHairShards) {
      sh.position.y = Math.sin(elapsed * 2.2 + sh.userData.phase) * 0.075;
      sh.rotation.z = Math.sin(elapsed * 1.6 + sh.userData.phase) * 0.06;
    }
    rightShinShards.position.y = Math.sin(elapsed * 2.1) * 0.065;
    leftShinShard.position.y = Math.sin(elapsed * 2.1 + 1.5) * 0.065;

    // Auto-blink + playful occasional anime X-wink!
    blinkTimer -= dt;
    if (blinkTimer <= 0) {
      blinkAmt = 1.0;
      const bMin = animConfig.idle?.blink_min_seconds ?? 2.2;
      const bMax = animConfig.idle?.blink_max_seconds ?? 5.4;
      blinkTimer = bMin + Math.random() * (bMax - bMin);
    }
    if (blinkAmt > 0) blinkAmt = Math.max(0, blinkAmt - dt * 8.0);
    const blinkVal = currentAnim === 'sleepy' ? 0.78 : Math.sin(blinkAmt * Math.PI);

    if (idleWinkRem > 0) {
      idleWinkRem = Math.max(0, idleWinkRem - dt);
    } else if (['idle_sit', 'idle_stand'].includes(currentAnim) && !talking) {
      idleWinkTimer -= dt;
      if (idleWinkTimer <= 0) {
        idleWinkRem = 1.6;
        idleWinkTimer = 9.0 + Math.random() * 8.0;
      }
    }

    const showWink = (forceWink || idleWinkRem > 0 || mood === 'mischievous' || currentAnim === 'head_click' || currentAnim === 'headpat')
      && currentAnim !== 'glitch_eyes' && currentAnim !== 't3_hack';
    const showMultiEyes = (currentAnim === 'glitch_eyes' || currentAnim === 't3_hack' || state === 'synthesizing');
    const open = Math.min(1.0, mouthLevel * jawGain);

    headCanvas.render({
      px: THREE.MathUtils.clamp(pointerNormX, -1, 1),
      py: THREE.MathUtils.clamp(-pointerNormY, -1, 1),
      blink: blinkVal,
      wink: showWink,
      multiEyes: showMultiEyes,
      open,
      mood,
      anim: currentAnim,
      talking,
      elapsed,
    });

    if (teleportBurstRem > 0) teleportBurstRem = Math.max(0, teleportBurstRem - dt);
    hackBurstGroup.visible = (currentAnim === 't3_hack' || state === 'dispatching' || teleportBurstRem > 0);
    if (hackBurstGroup.visible) {
      const boost = teleportBurstRem > 0 ? 1.38 : 1.0;
      hackBurstGroup.rotation.z = Math.sin(elapsed * (teleportBurstRem > 0 ? 42 : 22)) * (teleportBurstRem > 0 ? 0.55 : 0.16);
      hackBurstGroup.scale.setScalar((0.92 + Math.sin(elapsed * 28) * 0.14) * boost);
    }
  }

  return {
    root,
    parts: { pelvis, torso, headGroup, hairGroup, rightShoulder, rightHand, leftShoulder, leftHand, rightHip, leftHip },
    getAnimation: () => currentAnim,
    setAnimation,
    startGrab,
    startThrow,
    setAirVelocity,
    onBounce,
    triggerTeleportFlash,
    endGrab,
    setDragVelocity,
    update,
  };
}

// Living background. Cost model:
//  - deep layer (nebulae + celestial body) rendered once per theme/resize at reduced
//    resolution; breathing is a compositor-only CSS animation;
//  - black-hole disk rendered once, rotated by a CSS animation (compositor);
//  - stars: dirty-rect twinkle at a capped frame rate; rAF stops entirely when hidden.

const QUALITY = {
  high: { fps: 30, deepScale: 0.6, starDpr: 1.5, starMul: 1, blobs: 26 },
  medium: { fps: 20, deepScale: 0.45, starDpr: 1, starMul: 0.8, blobs: 18 },
  low: { fps: 12, deepScale: 0.35, starDpr: 1, starMul: 0.5, blobs: 10 },
};

function rng(seed) {
  let s = seed >>> 0 || 1;
  return () => { s ^= s << 13; s ^= s >>> 17; s ^= s << 5; return ((s >>> 0) % 100000) / 100000; };
}
function hashStr(str) { let h = 2166136261; for (let i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 16777619); } return h >>> 0; }

function parseColor(c) {
  const m = /^#([0-9a-f]{3,8})$/i.exec(c || '');
  if (m) {
    let hx = m[1];
    if (hx.length <= 4) hx = hx.split('').map((x) => x + x).join('');
    return [parseInt(hx.slice(0, 2), 16), parseInt(hx.slice(2, 4), 16), parseInt(hx.slice(4, 6), 16)];
  }
  const f = /rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)/i.exec(c || '');
  return f ? [Number(f[1]), Number(f[2]), Number(f[3])] : [255, 255, 255];
}
const rgba = (c, a) => { const [r, g, b] = parseColor(c); return `rgba(${r},${g},${b},${Math.max(0, Math.min(1, a)).toFixed(3)})`; };

export function createAmbience(container) {
  const deep = document.createElement('canvas');
  deep.className = 'amb-deep ambient-anim';
  const diskWrap = document.createElement('div');
  diskWrap.className = 'amb-disk-wrap';
  const disk = document.createElement('canvas');
  disk.className = 'amb-disk ambient-anim';
  diskWrap.appendChild(disk);
  const hole = document.createElement('canvas');
  hole.className = 'amb-hole';
  const stars = document.createElement('canvas');
  stars.className = 'amb-stars';
  const light = document.createElement('div');
  light.className = 'amb-light ambient-anim';
  const vignette = document.createElement('div');
  vignette.className = 'amb-vignette';
  container.replaceChildren(deep, diskWrap, hole, stars, light, vignette);

  let theme = null;
  let quality = 'high';
  let animated = true;
  let reduced = false;
  let activity = 'foreground'; // foreground | background | hidden
  let illum = 1;
  let W = 0, H = 0;
  let starList = [];
  let raf = 0;
  let lastFrame = 0;
  let lastFull = 0;
  const sprites = new Map();
  const sctx = stars.getContext('2d');
  let sDpr = 1;

  function q() { return QUALITY[quality] || QUALITY.high; }

  function sprite(tint) {
    if (sprites.has(tint)) return sprites.get(tint);
    const c = document.createElement('canvas');
    c.width = c.height = 32;
    const g = c.getContext('2d');
    const grad = g.createRadialGradient(16, 16, 0, 16, 16, 16);
    grad.addColorStop(0, rgba(tint, 1));
    grad.addColorStop(0.18, rgba(tint, 0.85));
    grad.addColorStop(0.45, rgba(tint, 0.18));
    grad.addColorStop(1, rgba(tint, 0));
    g.fillStyle = grad;
    g.fillRect(0, 0, 32, 32);
    sprites.set(tint, c);
    return c;
  }

  function renderDeep() {
    if (!theme) return;
    const s = q().deepScale;
    const w = Math.max(2, Math.round(W * s)), h = Math.max(2, Math.round(H * s));
    deep.width = w; deep.height = h;
    const g = deep.getContext('2d');
    const P = theme.palette;
    const A = theme.atmosphere;
    const L = theme.light;
    // base: void with a faint gradient toward the light
    const rad = ((L.from_deg ?? 0) * Math.PI) / 180;
    const lx = L.radial ? 0 : Math.sin(rad), ly = L.radial ? 0 : -Math.cos(rad);
    const base = g.createLinearGradient(w / 2 - lx * w / 2, h / 2 - ly * h / 2, w / 2 + lx * w / 2, h / 2 + ly * h / 2);
    base.addColorStop(0, P.void);
    base.addColorStop(1, P.void_2);
    g.fillStyle = base;
    g.fillRect(0, 0, w, h);
    const R = rng(hashStr(`${theme.palette.void}${W}x${H}`));
    const m = Math.min(w, h);
    g.globalCompositeOperation = 'lighter';
    for (const n of A.nebulae) {
      const cx = n.x * w, cy = n.y * h, r = n.r * Math.max(w, h);
      const grad = g.createRadialGradient(cx, cy, 0, cx, cy, r);
      grad.addColorStop(0, rgba(n.color, n.alpha));
      grad.addColorStop(0.55, rgba(n.color, n.alpha * 0.35));
      grad.addColorStop(1, rgba(n.color, 0));
      g.fillStyle = grad;
      g.fillRect(0, 0, w, h);
      // cloudy structure: soft blobs
      for (let i = 0; i < q().blobs; i++) {
        const a = R() * Math.PI * 2, d = Math.pow(R(), 0.7) * r * 0.85;
        const bx = cx + Math.cos(a) * d, by = cy + Math.sin(a) * d * 0.7;
        const br = r * (0.08 + R() * 0.22);
        const bg = g.createRadialGradient(bx, by, 0, bx, by, br);
        bg.addColorStop(0, rgba(n.color, n.alpha * (0.25 + R() * 0.35)));
        bg.addColorStop(1, rgba(n.color, 0));
        g.fillStyle = bg;
        g.beginPath(); g.arc(bx, by, br, 0, Math.PI * 2); g.fill();
      }
    }
    const b = A.body;
    if (b && b.type === 'star') {
      const cx = b.x * w, cy = b.y * h;
      const halo = g.createRadialGradient(cx, cy, 0, cx, cy, b.halo_r * m);
      halo.addColorStop(0, rgba(b.halo, 0.55 * b.intensity));
      halo.addColorStop(0.08, rgba(b.halo, 0.22 * b.intensity));
      halo.addColorStop(0.35, rgba(b.halo, 0.06 * b.intensity));
      halo.addColorStop(1, rgba(b.halo, 0));
      g.fillStyle = halo;
      g.fillRect(0, 0, w, h);
      const core = g.createRadialGradient(cx, cy, 0, cx, cy, b.radius * m);
      core.addColorStop(0, rgba(b.color, 1 * b.intensity));
      core.addColorStop(0.6, rgba(b.color, 0.7 * b.intensity));
      core.addColorStop(1, rgba(b.halo, 0));
      g.fillStyle = core;
      g.beginPath(); g.arc(cx, cy, b.radius * m, 0, Math.PI * 2); g.fill();
      // faint diffraction rays toward the hull
      g.strokeStyle = rgba(b.color, 0.05 * b.intensity);
      g.lineWidth = Math.max(1, m * 0.002);
      for (let i = 0; i < 4; i++) {
        const a = (i * Math.PI) / 4 + 0.2;
        g.beginPath(); g.moveTo(cx - Math.cos(a) * m * 0.9, cy - Math.sin(a) * m * 0.9); g.lineTo(cx + Math.cos(a) * m * 0.9, cy + Math.sin(a) * m * 0.9); g.stroke();
      }
    } else if (b && b.type === 'blackhole') {
      const cx = b.x * w, cy = b.y * h;
      const glow = g.createRadialGradient(cx, cy, b.radius * m, cx, cy, b.radius * m * 9);
      glow.addColorStop(0, rgba(b.disk, 0.12 * b.intensity));
      glow.addColorStop(0.3, rgba(b.disk, 0.04 * b.intensity));
      glow.addColorStop(1, rgba(b.disk, 0));
      g.fillStyle = glow;
      g.fillRect(0, 0, w, h);
    }
    g.globalCompositeOperation = 'source-over';
    renderBlackHole();
  }

  function renderBlackHole() {
    const b = theme && theme.atmosphere.body;
    if (!b || b.type !== 'blackhole') { diskWrap.hidden = true; hole.hidden = true; return; }
    diskWrap.hidden = false; hole.hidden = false;
    const m = Math.min(W, H);
    const rr = b.radius * m;
    const size = Math.round(rr * 9);
    const dpr = Math.min(1.5, window.devicePixelRatio || 1) * (quality === 'low' ? 0.6 : 1);
    disk.width = disk.height = Math.round(size * dpr);
    Object.assign(diskWrap.style, { left: `${b.x * W - size / 2}px`, top: `${b.y * H - size / 2}px`, width: `${size}px`, height: `${size}px`, transform: `scaleY(${b.tilt})` });
    disk.style.setProperty('--disk-dur', `${b.rotation_s}s`);
    const g = disk.getContext('2d');
    g.scale(dpr, dpr);
    const c = size / 2;
    const R = rng(7);
    g.globalCompositeOperation = 'lighter';
    const ring = g.createRadialGradient(c, c, rr * 1.15, c, c, c);
    ring.addColorStop(0, rgba(b.lensing, 0.0));
    ring.addColorStop(0.05, rgba(b.lensing, 0.55 * b.intensity));
    ring.addColorStop(0.25, rgba(b.disk, 0.32 * b.intensity));
    ring.addColorStop(0.6, rgba(b.disk, 0.08 * b.intensity));
    ring.addColorStop(1, rgba(b.disk, 0));
    g.fillStyle = ring;
    g.beginPath(); g.arc(c, c, c, 0, Math.PI * 2); g.fill();
    // angular streaks give the rotation something to show
    for (let i = 0; i < 90; i++) {
      const a0 = R() * Math.PI * 2, len = 0.2 + R() * 0.8;
      const r0 = rr * (1.3 + R() * 2.4);
      g.strokeStyle = rgba(R() > 0.5 ? b.lensing : b.disk, (0.05 + R() * 0.12) * b.intensity);
      g.lineWidth = 0.6 + R() * 1.6;
      g.beginPath(); g.arc(c, c, r0, a0, a0 + len); g.stroke();
    }
    g.globalCompositeOperation = 'source-over';
    // static hole overlay: shadow + photon ring + lensed arc
    const hs = Math.round(rr * 5);
    hole.width = hole.height = Math.round(hs * dpr);
    Object.assign(hole.style, { left: `${b.x * W - hs / 2}px`, top: `${b.y * H - hs / 2}px`, width: `${hs}px`, height: `${hs}px` });
    const hg = hole.getContext('2d');
    hg.scale(dpr, dpr);
    const hc = hs / 2;
    const arc = hg.createRadialGradient(hc, hc, rr * 0.9, hc, hc, rr * 1.9);
    arc.addColorStop(0, rgba(b.lensing, 0));
    arc.addColorStop(0.18, rgba(b.lensing, 0.5 * b.intensity));
    arc.addColorStop(0.45, rgba(b.disk, 0.12 * b.intensity));
    arc.addColorStop(1, rgba(b.disk, 0));
    hg.fillStyle = arc;
    hg.beginPath(); hg.arc(hc, hc, rr * 1.9, 0, Math.PI * 2); hg.fill();
    hg.fillStyle = '#000';
    hg.beginPath(); hg.arc(hc, hc, rr, 0, Math.PI * 2); hg.fill();
    hg.strokeStyle = rgba(b.lensing, 0.75 * b.intensity);
    hg.lineWidth = Math.max(0.8, rr * 0.035);
    hg.beginPath(); hg.arc(hc, hc, rr * 1.04, 0, Math.PI * 2); hg.stroke();
  }

  function buildStars() {
    if (!theme) return;
    const S = theme.atmosphere.stars;
    const count = Math.round((W * H) / 9000 * S.density * q().starMul);
    const R = rng(hashStr(`stars${W}x${H}${theme.palette.signal}`));
    starList = [];
    for (let i = 0; i < count; i++) {
      const big = R() > 0.93;
      starList.push({
        x: R() * W, y: R() * H,
        r: big ? 1.2 + R() * 1.1 : 0.35 + R() * 0.75,
        base: (0.25 + R() * 0.6) * S.brightness * (big ? 1 : 0.85),
        tint: S.tint[Math.floor(R() * S.tint.length)],
        period: (S.twinkle_s[0] + R() * (S.twinkle_s[1] - S.twinkle_s[0])) * 1000,
        phase: R() * Math.PI * 2,
        amp: R() > 0.8 ? 0.85 : 0.4,
        last: -1,
      });
    }
  }

  function starAlpha(s, t) {
    if (!animated || reduced) return s.base * (0.35 + 0.65 * illum);
    const w = 0.5 + 0.5 * Math.sin((2 * Math.PI * t) / s.period + s.phase);
    const tw = 1 - s.amp + s.amp * w * w;
    return s.base * tw * (0.35 + 0.65 * illum);
  }

  function drawStar(s, a) {
    const size = s.r * 6;
    sctx.globalAlpha = Math.max(0, Math.min(1, a));
    sctx.drawImage(sprite(s.tint), s.x - size / 2, s.y - size / 2, size, size);
  }

  function fullStars(t) {
    sctx.setTransform(sDpr, 0, 0, sDpr, 0, 0);
    sctx.clearRect(0, 0, W, H);
    for (const s of starList) { const a = starAlpha(s, t); s.last = a; drawStar(s, a); }
    sctx.globalAlpha = 1;
  }

  function frame(now) {
    raf = 0;
    if (activity === 'hidden' || !animated || reduced) return;
    const fps = activity === 'background' ? 8 : q().fps;
    if (now - lastFrame >= 1000 / fps - 1) {
      lastFrame = now;
      sctx.setTransform(sDpr, 0, 0, sDpr, 0, 0);
      if (now - lastFull > 20000) { fullStars(now); lastFull = now; }
      else {
        for (const s of starList) {
          const a = starAlpha(s, now);
          if (Math.abs(a - s.last) < 0.015) continue;
          const size = s.r * 6 + 2;
          sctx.clearRect(s.x - size / 2, s.y - size / 2, size, size);
          drawStar(s, a);
          s.last = a;
        }
        sctx.globalAlpha = 1;
      }
    }
    raf = requestAnimationFrame(frame);
  }

  function schedule() {
    const play = animated && !reduced && activity !== 'hidden';
    container.closest('html')?.style.setProperty('--amb-play', play ? 'running' : 'paused');
    if (play && !raf) raf = requestAnimationFrame(frame);
    if (!play && raf) { cancelAnimationFrame(raf); raf = 0; }
  }

  function resize() {
    W = Math.max(1, window.innerWidth); H = Math.max(1, window.innerHeight);
    sDpr = Math.min(q().starDpr, window.devicePixelRatio || 1);
    stars.width = Math.round(W * sDpr); stars.height = Math.round(H * sDpr);
    renderDeep();
    buildStars();
    fullStars(performance.now());
  }

  let resizeTimer = null;
  window.addEventListener('resize', () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(resize, 160); });

  return {
    setTheme(t) { theme = t; resize(); schedule(); },
    setQuality(qq) { if (QUALITY[qq] && qq !== quality) { quality = qq; if (theme) resize(); } },
    setAnimated(v) { animated = !!v; if (theme) fullStars(performance.now()); schedule(); },
    setReducedMotion(v) { reduced = !!v; if (theme) fullStars(performance.now()); schedule(); },
    setActivity(a) { activity = a; schedule(); },
    setIllumination(x) { illum = x; if (!animated || reduced || activity === 'hidden') { if (theme) fullStars(performance.now()); } },
    get activity() { return activity; },
    get starCount() { return starList.length; },
  };
}

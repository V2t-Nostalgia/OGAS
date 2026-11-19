// Tactile light: the console under the pointer catches a soft glint where the
// pointer is, and the space beyond the glass shifts a few pixels (parallax).
// Cost: one rAF-throttled pointermove handler; it writes custom properties on
// the hovered console and on #ambience only (never on the document root, which
// would restyle the whole bridge).

export function createTactileLight({ ambience = document.getElementById('ambience'), enabled = () => true } = {}) {
  let raf = 0;
  let last = null;
  let current = null;

  function clear(el) { if (el) { el.style.removeProperty('--mx'); el.style.removeProperty('--my'); } }

  function frame() {
    raf = 0;
    const e = last;
    if (!e) return;
    if (!enabled()) { clear(current); current = null; if (ambience) { ambience.style.removeProperty('--px'); ambience.style.removeProperty('--py'); } return; }
    const el = e.target && e.target.closest ? e.target.closest('.console') : null;
    if (current && current !== el) clear(current);
    current = el;
    if (el) {
      const r = el.getBoundingClientRect();
      el.style.setProperty('--mx', `${Math.round(e.clientX - r.left)}px`);
      el.style.setProperty('--my', `${Math.round(e.clientY - r.top)}px`);
    }
    if (ambience) {
      ambience.style.setProperty('--px', ((e.clientX / Math.max(1, window.innerWidth)) - 0.5).toFixed(3));
      ambience.style.setProperty('--py', ((e.clientY / Math.max(1, window.innerHeight)) - 0.5).toFixed(3));
    }
  }

  const onMove = (e) => { last = e; if (!raf) raf = requestAnimationFrame(frame); };
  const onLeave = () => { clear(current); current = null; };
  document.addEventListener('pointermove', onMove, { passive: true });
  document.documentElement.addEventListener('pointerleave', onLeave);
  return { dispose() { document.removeEventListener('pointermove', onMove); document.documentElement.removeEventListener('pointerleave', onLeave); cancelAnimationFrame(raf); } };
}

"use strict";

// Runs in the measured renderer. Hidden tab bodies can still contain loading
// placeholders. The overlay shares its empty and loading styles, so use its
// actual poll state instead of sending extra requests from the main window.
module.exports = function settle({ cap, tab, slices = [] }) {
  function pending() {
    if (tab) {
      const state = window.__ogasOverlay.S;
      if (tab === "notices" && !state.eventsAt && !state.eventsError) return "events";
      if (tab === "tasks") {
        if (!state.plansAt && !state.plansError) return "plans";
        if (!state.executions) return "executions";
      }
      return null;
    }
    const page = document.querySelector(".page:not([hidden])");
    if (!page) return "page";
    const loading = [...page.querySelectorAll(".state.loading")].find(el => el.checkVisibility({ visibilityProperty: true }));
    return loading ? loading.textContent.trim().slice(0, 80) || "loading" : null;
  }

  const t0 = performance.now();
  return new Promise((resolve) => {
    let mutations = 0;
    let lastChange = performance.now();
    const mo = new MutationObserver((recs) => {
      for (const r of recs) {
        for (const n of [...r.addedNodes || [], ...r.removedNodes || []]) {
          if (n.nodeType === 1) { mutations++; lastChange = performance.now(); }
        }
      }
    });
    mo.observe(document.body, { subtree: true, childList: true });
    const iv = setInterval(() => {
      const quiet = performance.now() - lastChange;
      const elapsed = performance.now() - t0;
      const loadingLeft = pending();
      if ((!loadingLeft && quiet >= 4000 && elapsed >= 5000) || elapsed >= cap) {
        clearInterval(iv); mo.disconnect();
        const detail = {};
        for (const key of slices) {
          const slice = window.__ogasBridge.store.get(key);
          detail[key] = slice.data != null ? "data" : slice.error ? slice.error.message : slice.loading ? "fetching" : "empty";
        }
        resolve({ ready: !loadingLeft, loadingLeft, elapsedMs: Math.round(elapsed),
          mutations, timedOut: elapsed >= cap, slices: detail });
      }
    }, 500);
  });
};

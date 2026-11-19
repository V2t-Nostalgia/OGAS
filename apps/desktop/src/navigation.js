"use strict";

// Node's WHATWG URL reports a null origin for custom schemes. Compare the
// explicit app authority instead, permitting only reload/hash of this document.
function sameAppDocument(targetUrl, currentUrl) {
  try {
    const target = new URL(targetUrl);
    const current = new URL(currentUrl);
    return [target, current].every(url => url.protocol === "ogas:" && url.host === "app" && !url.username && !url.password)
      && target.pathname === current.pathname && target.search === current.search;
  } catch { return false; }
}
module.exports = { sameAppDocument };

/* PolyOffice Studio — Lightweight Frontend Diagnostics Ring Buffer (Zero Dependencies) */
(() => {
  'use strict';

  const MAX_ENTRIES = 60;
  const diag = {
    count: 0,
    byScope: Object.create(null),
    recent: [],
    record(scope, err) {
      this.count += 1;
      const key = String(scope || 'ui');
      this.byScope[key] = (this.byScope[key] || 0) + 1;
      const msg = err && typeof err === 'object'
        ? String(err.message || err.name || err)
        : (err !== undefined && err !== null ? String(err) : '');
      this.recent.push({
        ts: Date.now(),
        scope: key,
        msg: msg.slice(0, 240),
      });
      if (this.recent.length > MAX_ENTRIES) {
        this.recent.splice(0, this.recent.length - MAX_ENTRIES);
      }
      if (typeof window !== 'undefined' && window.__PO_DEBUG_DIAG__ && typeof console !== 'undefined' && console.debug) {
        console.debug(`[PolyOffice:${key}]`, msg);
      }
    },
    reset() {
      this.count = 0;
      this.byScope = Object.create(null);
      this.recent.length = 0;
    },
  };

  window.__poDiag = diag;
  window.poDiag = (scope, err) => diag.record(scope, err);
})();

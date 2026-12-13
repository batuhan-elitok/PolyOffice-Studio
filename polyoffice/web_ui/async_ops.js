/* PolyOffice Studio — Concurrency-Safe Client Async Operation Tracker (Zero Dependencies, Node-Testable) */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.POAsyncOps = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  let seq = 0;

  function genReqId(kind) {
    seq += 1;
    const rnd = Math.random().toString(36).slice(2, 8);
    return `${String(kind || 'op').slice(0, 6)}-${Date.now().toString(36)}-${seq}-${rnd}`;
  }

  function createTracker(opts = {}) {
    const maxHistory = Math.max(4, Number(opts.maxHistory || 80));
    const activeByKind = {}; // kind -> { reqId, serverId, kind, project, chatId, autoLaunch, status, startedAt }
    const historyOrder = []; // oldest -> newest keys
    const historyMap = new Map(); // reqId or serverId -> { status, reqId, serverId }
    const cancelledReqIds = new Set();

    function _remember(key, record) {
      if (!key) return;
      if (!historyMap.has(key)) {
        historyOrder.push(key);
      }
      historyMap.set(key, record);
      while (historyOrder.length > maxHistory) {
        const oldKey = historyOrder.shift();
        historyMap.delete(oldKey);
        cancelledReqIds.delete(oldKey);
      }
    }

    function _matchesActive(cur, serverId, clientRequestId) {
      if (!cur) return false;
      const cid = String(clientRequestId || '').trim();
      const sid = String(serverId || '').trim();
      // If event carries client_request_id, it MUST match cur.reqId exactly (prevents cross-tab hijacking!)
      if (cid) {
        return cid === cur.reqId;
      }
      // Fallback when older/external event has no client_request_id: only match when serverId is already bound!
      if (sid && cur.serverId) {
        return sid === cur.serverId;
      }
      return false;
    }

    function begin({ kind, project = '', chatId = '', autoLaunch = false, meta = null } = {}) {
      const k = String(kind || 'op');
      const reqId = genReqId(k);
      const op = {
        reqId,
        serverId: '',
        kind: k,
        project: String(project || ''),
        chatId: String(chatId || ''),
        autoLaunch: Boolean(autoLaunch),
        status: 'pending',
        startedAt: Date.now(),
        meta: meta || null,
      };
      activeByKind[k] = op;
      return op;
    }

    function active(kind) {
      return activeByKind[String(kind || 'op')] || null;
    }

    function bindServerId(kind, reqId, serverId) {
      const k = String(kind || 'op');
      const rid = String(reqId || '').trim();
      const sid = String(serverId || '').trim();
      if (rid && cancelledReqIds.has(rid)) {
        _remember(sid, { status: 'cancelled', reqId: rid, serverId: sid });
        return { bound: false, alreadyFinalized: true, shouldCancelServer: Boolean(sid), serverId: sid };
      }
      if ((rid && historyMap.has(rid)) || (sid && historyMap.has(sid))) {
        if (sid && !historyMap.has(sid) && rid && historyMap.has(rid)) {
          _remember(sid, historyMap.get(rid));
        }
        return { bound: false, alreadyFinalized: true, shouldCancelServer: false, serverId: sid };
      }
      const cur = activeByKind[k];
      if (!cur || cur.reqId !== rid) {
        return { bound: false, alreadyFinalized: false, shouldCancelServer: false, serverId: sid };
      }
      cur.serverId = sid;
      if (cur.status === 'pending') cur.status = 'running';
      return { bound: true, alreadyFinalized: false, shouldCancelServer: false, serverId: sid };
    }

    function cancelActive(kind) {
      const k = String(kind || 'op');
      const cur = activeByKind[k];
      if (!cur) return null;
      delete activeByKind[k];
      cancelledReqIds.add(cur.reqId);
      const rec = { status: 'cancelled', reqId: cur.reqId, serverId: cur.serverId };
      _remember(cur.reqId, rec);
      if (cur.serverId) _remember(cur.serverId, rec);
      return cur;
    }

    function handleEvent({ kind, phase, serverId = '', clientRequestId = '' } = {}) {
      const k = String(kind || 'op');
      const ph = String(phase || '');
      const sid = String(serverId || '').trim();
      const cid = String(clientRequestId || '').trim();

      // Reject events for already-finalized or already-cancelled requests
      if ((cid && (cancelledReqIds.has(cid) || historyMap.has(cid))) || (sid && historyMap.has(sid))) {
        return { matched: false, duplicate: true, autoLaunch: false, op: null };
      }

      const cur = activeByKind[k];
      if (!_matchesActive(cur, sid, cid)) {
        return { matched: false, duplicate: false, autoLaunch: false, op: null };
      }

      if (sid && !cur.serverId) {
        cur.serverId = sid;
      }

      if (ph === 'delta') {
        cur.status = 'streaming';
        return { matched: true, duplicate: false, autoLaunch: false, op: cur };
      }

      if (ph === 'done' || ph === 'error' || ph === 'cancelled') {
        const autoLaunch = ph === 'done' && Boolean(cur.autoLaunch);
        cur.status = ph === 'done' ? 'completed' : ph;
        delete activeByKind[k];
        const rec = { status: cur.status, reqId: cur.reqId, serverId: cur.serverId || sid };
        _remember(cur.reqId, rec);
        if (rec.serverId) _remember(rec.serverId, rec);
        return { matched: true, duplicate: false, autoLaunch, op: cur };
      }

      return { matched: false, duplicate: false, autoLaunch: false, op: null };
    }

    function historySize() {
      return historyMap.size;
    }

    return {
      begin,
      active,
      bindServerId,
      cancelActive,
      handleEvent,
      historySize,
    };
  }

  return { createTracker, genReqId };
});

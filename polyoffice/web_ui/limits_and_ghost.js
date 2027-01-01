/* PolyOffice Studio — Real-Time Topbar Limits Popover & Context-Grounded Ghost Prompt Module (v2.38.0)
 * Extracted cleanly from app.js for modularity.
 */
(function () {
  'use strict';

  function createLimitsAndGhost(ctx) {
    const {
      $,
      esc,
      curLang,
      state,
      api,
      toast,
      fmtNum,
      autoSizeGoalInput,
      closeTopbarMore,
      updateTopbarQuotaAndCounts,
      syncComposerLinkChips,
    } = ctx;

    let limitsOpen = false;
    let limitsRefreshing = false;
    let limitsAutoTimer = null;
    let ghostText = '';
    let ghostDismissedForChat = '';
    let ghostReqSeq = 0;

    // =========================================================================
    // 1. REAL-TIME TOPBAR LIMITS POPOVER
    // =========================================================================
    function parsePct(raw) {
      const m = String(raw || '').match(/(\d+(?:\.\d+)?)/);
      if (!m) return null;
      const v = Number(m[1]);
      return Number.isFinite(v) ? Math.max(0, Math.min(100, Math.round(v))) : null;
    }

    function pctTone(pct) {
      if (pct === null) return 'muted';
      if (pct >= 50) return 'ok';
      if (pct >= 20) return 'warn';
      return 'danger';
    }

    function fmtAgo(epochSec) {
      const ts = Number(epochSec || 0);
      if (!ts) return curLang() === 'en' ? 'Not checked yet' : 'Henüz sorgulanmadı';
      const diff = Math.max(0, Math.floor(Date.now() / 1000) - ts);
      if (diff < 10) return curLang() === 'en' ? 'Just now' : 'Az önce';
      if (diff < 60) return curLang() === 'en' ? `${diff}s ago` : `${diff}sn önce`;
      const mins = Math.floor(diff / 60);
      if (mins < 60) return curLang() === 'en' ? `${mins}m ago` : `${mins}dk önce`;
      return curLang() === 'en' ? `${Math.floor(mins / 60)}h ago` : `${Math.floor(mins / 60)}s önce`;
    }

    function prettyWindowLabel(bucket, win) {
      const b = String(bucket || '').trim();
      const w = String(win || '').trim();
      const wl = w.toLowerCase();
      const isEn = curLang() === 'en';
      let shortW = w;
      if (wl.includes('five') || wl.includes('5 saat') || wl.includes('5h')) {
        shortW = isEn ? '5h Window' : '5 Saatlik';
      } else if (wl.includes('week') || wl.includes('hafta') || wl.includes('7d')) {
        shortW = isEn ? 'Weekly' : 'Haftalık';
      } else if (wl.includes('day') || wl.includes('gün')) {
        shortW = isEn ? 'Daily' : 'Günlük';
      }
      return b && b.toLowerCase() !== shortW.toLowerCase() ? `${b} · ${shortW}` : (shortW || b || 'Limit');
    }

    function buildRowsFromState() {
      if (state.liveQuotas && Array.isArray(state.liveQuotas.accounts)) {
        return state.liveQuotas;
      }
      const accounts = (state.bootstrap?.accounts || []).filter((a) => a.kind !== 'mock');
      let latest = 0;
      const rows = [];
      const seenIdx = new Map();
      for (const a of accounts) {
        const h = a.health || {};
        const chk = Number(h.quota_checked_at || h.checked_at || 0);
        if (chk > latest) latest = chk;
        const email = String(a.bound_email || '').trim();
        const row = {
          account_id: a.id,
          label: a.label,
          bound_email: email,
          kind: a.kind,
          kind_short: a.kind_short || a.kind,
          is_paid_api: Boolean(a.is_paid_api),
          healthy: h.ok,
          usage: Array.isArray(h.usage) ? h.usage : [],
          daily_calls: Number(a.today?.calls || 0),
          max_daily_calls: Number(a.max_daily_calls || 0),
          daily_tokens: Number(a.today?.tokens || 0),
          daily_usd: Number(a.today?.usd || 0),
          max_daily_usd: Number(a.max_daily_usd || 0),
          checked_at: chk,
        };
        const dkey = email ? `${a.kind}|${email.toLowerCase()}` : '';
        if (dkey && seenIdx.has(dkey)) {
          const prev = rows[seenIdx.get(dkey)];
          prev.daily_calls += row.daily_calls;
          prev.daily_tokens += row.daily_tokens;
          if ((row.usage.length && !prev.usage.length) || (row.checked_at > prev.checked_at && row.usage.length)) {
            prev.usage = row.usage;
            prev.checked_at = row.checked_at;
          }
          continue;
        }
        if (dkey) seenIdx.set(dkey, rows.length);
        rows.push(row);
      }
      return { accounts: rows, checked_at: latest };
    }

    function syncTopbarLimitsTrigger() {
      const btn = $('btnTopbarLimits');
      const dot = $('topbarLimitsDot');
      const lbl = $('topbarLimitsLbl');
      if (!btn || !lbl) return;
      const snap = buildRowsFromState();
      const isEn = curLang() === 'en';
      let minPct = null;
      for (const acc of snap.accounts || []) {
        const rows = Array.isArray(acc.usage) ? acc.usage : [];
        for (const r of rows) {
          const p = parsePct(r?.remaining);
          if (p !== null && (minPct === null || p < minPct)) {
            minPct = p;
          }
        }
      }
      if (minPct !== null) {
        lbl.textContent = `${minPct}%`;
        if (dot) dot.className = `limits-btn-dot tone-${pctTone(minPct)}`;
        btn.title = isEn
          ? `Live Remaining Limits (min ${minPct}%) — click to view all`
          : `Anlık Kalan Limit (en düşük ${minPct}%) — detay için tıkla`;
      } else {
        lbl.textContent = isEn ? 'Limits' : 'Limit';
        if (dot) dot.className = 'limits-btn-dot tone-muted';
        btn.title = isEn ? 'Live Account & Quota Limits' : 'Anlık Hesap & Kota Limitleri';
      }
    }

    function renderLimitsPopover() {
      syncTopbarLimitsTrigger();
      const body = $('topbarLimitsBody');
      if (!body) return;
      const snap = buildRowsFromState();
      const isEn = curLang() === 'en';
      if ($('tlmTitle')) $('tlmTitle').textContent = isEn ? 'Live Limits' : 'Anlık Limitler';
      if ($('tlmUpdatedAt')) {
        $('tlmUpdatedAt').textContent = limitsRefreshing
          ? (isEn ? 'Refreshing…' : 'Yenileniyor…')
          : fmtAgo(snap.checked_at);
      }
      if ($('btnRefreshLimitsNow')) {
        $('btnRefreshLimitsNow').classList.toggle('is-spinning', limitsRefreshing);
      }

      const accs = snap.accounts || [];
      if (!accs.length) {
        body.innerHTML = `<div class="tlm-empty">${isEn ? 'No connected accounts yet.' : 'Henüz bağlı hesap yok.'}</div>`;
        return;
      }

      body.innerHTML = accs
        .map((acc) => {
          const email = acc.bound_email || acc.label || '';
          const rows = Array.isArray(acc.usage) ? acc.usage : [];
          const barsHtml = rows.length
            ? rows
                .map((r) => {
                  const pct = parsePct(r.remaining);
                  const tone = pctTone(pct);
                  const resetTxt = String(r.reset_at || '').trim();
                  return `
                    <div class="tlm-bar-row">
                      <div class="tlm-bar-top">
                        <span class="tlm-bar-lbl">${esc(prettyWindowLabel(r.bucket, r.window))}</span>
                        <span class="tlm-bar-val tone-${tone}">${esc(r.remaining || '—')}</span>
                      </div>
                      <div class="tlm-track"><div class="tlm-fill tone-${tone}" style="width:${pct ?? 0}%;"></div></div>
                      ${resetTxt ? `<div class="tlm-reset">${esc(resetTxt)}</div>` : ''}
                    </div>`;
                })
                .join('')
            : `<div class="tlm-no-quota">${
                acc.max_daily_calls > 0
                  ? `${isEn ? 'Today' : 'Bugün'}: <strong>${fmtNum(acc.daily_calls)}</strong> / ${fmtNum(acc.max_daily_calls)} ${isEn ? 'calls' : 'çağrı'}${acc.daily_tokens ? ` · ${fmtNum(acc.daily_tokens)} tok` : ''}`
                  : (isEn ? 'Live quota window not reported yet' : 'Canlı kota penceresi henüz raporlanmadı')
              }</div>`;

          const footerStats =
            rows.length && (acc.daily_calls > 0 || acc.daily_tokens > 0)
              ? `<div class="tlm-acc-foot">${isEn ? 'Today' : 'Bugün'}: ${fmtNum(acc.daily_calls)} ${isEn ? 'calls' : 'çağrı'} · ${fmtNum(acc.daily_tokens)} tok</div>`
              : '';

          return `
            <div class="tlm-acc-card">
              <div class="tlm-acc-head">
                <span class="tlm-acc-name" title="${esc(email)}">${esc(email)}</span>
                <span class="tlm-acc-kind">${esc(acc.kind_short || acc.kind)}</span>
              </div>
              ${barsHtml}
              ${footerStats}
            </div>`;
        })
        .join('');
    }

    function applyQuotaSnapshot(snap) {
      if (!snap || typeof snap !== 'object') return;
      state.liveQuotas = snap;
      // Sync fresh usage rows back into state.bootstrap.accounts so Providers screen & badges stay 100% consistent
      if (Array.isArray(state.bootstrap?.accounts) && Array.isArray(snap.accounts)) {
        const byId = new Map(snap.accounts.map((a) => [a.account_id, a]));
        for (const acc of state.bootstrap.accounts) {
          const fresh = byId.get(acc.id);
          if (!fresh) continue;
          acc.health = acc.health || {};
          if (Array.isArray(fresh.usage) && fresh.usage.length) {
            acc.health.usage = fresh.usage;
          }
          if (fresh.checked_at) {
            acc.health.checked_at = fresh.checked_at;
            acc.health.quota_checked_at = fresh.checked_at;
          }
        }
      }
      if (typeof updateTopbarQuotaAndCounts === 'function') updateTopbarQuotaAndCounts();
      renderLimitsPopover();
    }

    async function refreshLiveQuotasNow({ force = true, silent = false } = {}) {
      if (limitsRefreshing) return;
      limitsRefreshing = true;
      renderLimitsPopover();
      try {
        const snap = await api('/api/quota/refresh', { method: 'POST', body: { force: Boolean(force) } });
        applyQuotaSnapshot(snap);
      } catch (err) {
        if (!silent) toast(err.message || 'Kota yenilenemedi.', 'warn', 3000);
      } finally {
        limitsRefreshing = false;
        renderLimitsPopover();
      }
    }

    function setLimitsMenuOpen(open) {
      const menu = $('topbarLimitsMenu');
      const btn = $('btnTopbarLimits');
      if (!menu || !btn) return;
      limitsOpen = Boolean(open);
      if (limitsOpen && typeof closeTopbarMore === 'function') {
        closeTopbarMore();
      }
      menu.classList.toggle('is-open', limitsOpen);
      menu.setAttribute('aria-hidden', limitsOpen ? 'false' : 'true');
      btn.setAttribute('aria-expanded', limitsOpen ? 'true' : 'false');
      if (limitsOpen) {
        renderLimitsPopover();
        const snap = buildRowsFromState();
        const ageSec = snap.checked_at ? Math.floor(Date.now() / 1000) - Number(snap.checked_at) : 9999;
        // If older than 12s, immediately refresh live quotas in the background
        if (ageSec >= 12 && state.bootstrap?.enabled) {
          refreshLiveQuotasNow({ force: true, silent: true });
        }
      }
    }

    function startLiveQuotaAutoPoll() {
      if (limitsAutoTimer) clearInterval(limitsAutoTimer);
      limitsAutoTimer = setInterval(() => {
        if (document.hidden) return;
        const net = String(state.policy?.network_mode || 'default').toLowerCase();
        if (net === 'offline' || net === 'limit') return;
        if (!state.bootstrap?.enabled) return;
        refreshLiveQuotasNow({ force: false, silent: true });
      }, 60000);
    }

    // =========================================================================
    // 2. STYLE-MATCHED GHOST NEXT-PROMPT PREDICTION (Tab to accept)
    // =========================================================================
    function renderGhostOverlay() {
      const wrap = $('composerTextareaWrap');
      const overlay = $('composerGhostOverlay');
      const textEl = $('composerGhostText');
      const inp = $('goalInput');
      if (!overlay || !textEl || !inp) return;
      const hasTyped = Boolean((inp.value || '').length > 0);
      const show = Boolean(ghostText && !hasTyped && ghostDismissedForChat !== (state.activeChatId || ''));
      if (show) {
        textEl.textContent = ghostText;
        overlay.classList.remove('hidden');
        if (wrap) wrap.classList.add('has-ghost');
      } else {
        overlay.classList.add('hidden');
        if (wrap) wrap.classList.remove('has-ghost');
      }
    }

    function clearGhostPrompt({ dismiss = false } = {}) {
      ghostText = '';
      if (dismiss) ghostDismissedForChat = state.activeChatId || '';
      renderGhostOverlay();
    }

    function acceptGhostPrompt() {
      const inp = $('goalInput');
      if (!inp || !ghostText || (inp.value || '').length > 0) return false;
      const accepted = ghostText;
      ghostText = '';
      renderGhostOverlay();
      inp.value = accepted;
      inp.focus();
      try {
        inp.setSelectionRange(accepted.length, accepted.length);
      } catch (_e) { if (window.poDiag) window.poDiag('limits_and_ghost', _e); }
      if (typeof autoSizeGoalInput === 'function') autoSizeGoalInput();
      if (typeof syncComposerLinkChips === 'function') syncComposerLinkChips();
      return true;
    }

    function hasActiveGhostPrompt() {
      const inp = $('goalInput');
      return Boolean(ghostText && inp && !(inp.value || '').length && ghostDismissedForChat !== (state.activeChatId || ''));
    }

    async function refreshGhostPrompt(chatId = state.activeChatId) {
      const cid = String(chatId || '').trim();
      if (!cid || !state.project) {
        clearGhostPrompt();
        return;
      }
      // Stay completely silent for the first 5 user turns while learning real conversation context
      const activeMsgs = Array.isArray(state.activeChat?.messages) ? state.activeChat.messages : [];
      if (state.activeChat?.id === cid) {
        const userTurns = activeMsgs.filter((m) => m && m.role === 'user' && String(m.content || '').trim()).length;
        if (userTurns < 5) {
          clearGhostPrompt();
          return;
        }
      }
      ghostDismissedForChat = '';
      const seq = ++ghostReqSeq;
      try {
        const res = await api(`/api/chats/${encodeURIComponent(cid)}/suggest-next`, {
          method: 'POST',
          body: {
            project: state.project,
            work_mode: state.workMode || 'chat',
            language: curLang(),
          },
        });
        if (seq !== ghostReqSeq || cid !== state.activeChatId) return;
        ghostText = String(res?.suggestion || '').trim();
        renderGhostOverlay();
      } catch {
        if (seq === ghostReqSeq) clearGhostPrompt();
      }
    }

    let desktopSettings = { close_to_tray: true, start_with_windows: false, supported: true };

    function renderDesktopSettingsUI() {
      const btnTray = $('btnToggleCloseToTray');
      const stTray = $('tmmCloseTrayState');
      const btnStart = $('btnToggleStartWithWindows');
      const stStart = $('tmmStartupState');
      const onLbl = curLang() === 'en' ? 'On' : 'Açık';
      const offLbl = curLang() === 'en' ? 'Off' : 'Kapalı';
      if (btnTray && stTray) {
        const on = Boolean(desktopSettings.close_to_tray);
        btnTray.classList.toggle('active', on);
        stTray.textContent = on ? onLbl : offLbl;
      }
      if (btnStart && stStart) {
        const on = Boolean(desktopSettings.start_with_windows);
        btnStart.classList.toggle('active', on);
        stStart.textContent = on ? onLbl : offLbl;
      }
    }

    async function loadDesktopSettings() {
      try {
        const res = await api('/api/desktop/settings');
        if (res && typeof res === 'object') {
          desktopSettings = { ...desktopSettings, ...res };
          renderDesktopSettingsUI();
        }
      } catch (_e) { if (window.poDiag) window.poDiag('limits_and_ghost', _e); }
    }

    async function saveDesktopSetting(patch, okMsg) {
      try {
        const res = await api('/api/desktop/settings', { method: 'POST', body: patch });
        if (res && typeof res === 'object') {
          desktopSettings = { ...desktopSettings, ...res };
          renderDesktopSettingsUI();
          if (okMsg) toast(okMsg, 'ok', 2800);
        }
      } catch (err) {
        toast(err.message || 'Masaüstü ayarı güncellenemedi.', 'err', 4000);
      }
    }

    function bindUI() {
      if ($('btnToggleCloseToTray')) {
        $('btnToggleCloseToTray').onclick = (e) => {
          e.stopPropagation();
          const next = !desktopSettings.close_to_tray;
          saveDesktopSetting(
            { close_to_tray: next },
            next ? 'Kapatınca sağ alt sistem tepsisinde açık kalacak.' : 'Pencere kapatıldığında uygulama tamamen kapanacak.'
          );
        };
      }
      if ($('btnToggleStartWithWindows')) {
        $('btnToggleStartWithWindows').onclick = (e) => {
          e.stopPropagation();
          const next = !desktopSettings.start_with_windows;
          saveDesktopSetting(
            { start_with_windows: next },
            next ? 'Windows açılışında sistem tepsisinde otomatik başlayacak.' : 'Windows ile otomatik başlatma kapatıldı.'
          );
        };
      }
      if ($('btnDesktopQuit')) {
        $('btnDesktopQuit').onclick = async (e) => {
          e.stopPropagation();
          try {
            await api('/api/desktop/quit', { method: 'POST', body: {} });
            toast('PolyOffice tamamen kapatılıyor…', 'ok', 2000);
            setTimeout(() => { try { window.close(); } catch (_e) { if (window.poDiag) window.poDiag('limits_and_ghost', _e); } }, 250);
          } catch (err) {
            toast(err.message || 'Kapatma başarısız.', 'err', 3500);
          }
        };
      }
      if ($('btnTopbarMore')) {
        $('btnTopbarMore').addEventListener('click', () => loadDesktopSettings());
      }
      loadDesktopSettings();
      if ($('btnTopbarLimits')) {
        $('btnTopbarLimits').onclick = (e) => {
          e.stopPropagation();
          setLimitsMenuOpen(!limitsOpen);
        };
      }
      if ($('btnRefreshLimitsNow')) {
        $('btnRefreshLimitsNow').onclick = (e) => {
          e.stopPropagation();
          refreshLiveQuotasNow({ force: true, silent: false });
        };
      }
      document.addEventListener('click', (e) => {
        if (!limitsOpen) return;
        if (e.target.closest('#topbarLimitsWrap')) return;
        setLimitsMenuOpen(false);
      });
      document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && limitsOpen) {
          setLimitsMenuOpen(false);
        }
      });
      const inp = $('goalInput');
      if (inp) {
        inp.addEventListener('input', () => {
          if ((inp.value || '').length > 0) {
            // Immediately vanish the ghost suggestion as soon as user starts typing anything
            clearGhostPrompt({ dismiss: true });
          } else {
            renderGhostOverlay();
          }
        });
        inp.addEventListener('keydown', (e) => {
          if (e.key === 'Escape' && hasActiveGhostPrompt()) {
            e.preventDefault();
            clearGhostPrompt({ dismiss: true });
          }
        });
      }
      startLiveQuotaAutoPoll();
    }

    return {
      bindUI,
      renderDesktopSettingsUI,
      renderLimitsPopover,
      syncTopbarLimitsTrigger,
      applyQuotaSnapshot,
      refreshLiveQuotasNow,
      setLimitsMenuOpen,
      refreshGhostPrompt,
      clearGhostPrompt,
      acceptGhostPrompt,
      hasActiveGhostPrompt,
    };
  }

  window.PolyOfficeModules = window.PolyOfficeModules || {};
  window.PolyOfficeModules.createLimitsAndGhost = createLimitsAndGhost;
})();

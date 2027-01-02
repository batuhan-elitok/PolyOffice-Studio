/* PolyOffice Studio — Self-Contained v2.49 Hub Wiring (0 lines added to app.js) */
(() => {
  'use strict';

  async function localApi(path, opts = {}) {
    const method = opts.method || 'GET';
    const headers = { 'X-PolyOffice-Client': 'studio' };
    let body;
    if (opts.body !== undefined) {
      headers['Content-Type'] = 'application/json';
      body = JSON.stringify(opts.body);
    }
    const resp = await fetch(path, { method, headers, body, credentials: 'same-origin' });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.error || `HTTP ${resp.status}`);
    }
    return data;
  }

  function localToast(msg, kind = 'info', ms = 2600) {
    const stack = document.getElementById('toastStack');
    if (!stack) return;
    const el = document.createElement('div');
    el.className = `toast ${kind === 'err' ? 'toast-err' : kind === 'ok' ? 'toast-ok' : kind === 'warn' ? 'toast-warn' : ''}`;
    el.textContent = String(msg || '');
    stack.appendChild(el);
    setTimeout(() => { el.remove(); }, ms);
  }

  function localOpenModal(title, bodyHtml, footerHtml) {
    const bd = document.getElementById('modalBackdrop');
    const mt = document.getElementById('modalTitle');
    const mb = document.getElementById('modalBody');
    const mf = document.getElementById('modalFooter');
    if (!bd || !mb) return;
    if (mt) mt.textContent = title || '';
    mb.innerHTML = bodyHtml || '';
    if (mf) mf.innerHTML = Array.isArray(footerHtml) ? '' : (footerHtml || '');
    bd.classList.remove('hidden');
  }

  function curLang() {
    return window.PO_I18N && typeof window.PO_I18N.getLang === 'function' ? window.PO_I18N.getLang() : 'tr';
  }

  function closeTopbarMenu() {
    const m = document.getElementById('topbarMoreMenu');
    const b = document.getElementById('btnTopbarMore');
    if (m) {
      m.classList.remove('is-open');
      m.setAttribute('aria-hidden', 'true');
    }
    if (b) b.setAttribute('aria-expanded', 'false');
  }

  function getActiveProjectProxy() {
    return {
      get project() {
        const el = document.getElementById('statusProject') || document.querySelector('.sb-folder.is-active .sb-folder-name');
        return (el?.textContent || '').trim() || 'Workspace';
      },
    };
  }

  function boot() {
    const stateProxy = getActiveProjectProxy();
    const modelHub = window.POModelHubView
      ? window.POModelHubView.create({ api: localApi, toast: localToast, openModal: localOpenModal, curLang })
      : null;
    const creativeStudio = window.POCreativeStudioView
      ? window.POCreativeStudioView.create({ api: localApi, state: stateProxy, toast: localToast, openModal: localOpenModal, curLang })
      : null;

    const btnMH = document.getElementById('btnModelHub');
    if (btnMH && modelHub) {
      btnMH.onclick = () => {
        closeTopbarMenu();
        modelHub.openModelHubModal();
      };
    }
    const btnCS = document.getElementById('btnCreativeStudio');
    if (btnCS && creativeStudio) {
      btnCS.onclick = () => {
        closeTopbarMenu();
        creativeStudio.openCreativeStudioModal('image');
      };
    }

    if (window.POCapabilityCard) {
      const cap = window.POCapabilityCard.create({
        api: localApi,
        toast: localToast,
        curLang,
        onOpenConnectors: () => document.getElementById('btnConnectors')?.click(),
        onOpenCreativeStudio: (tab) => creativeStudio && creativeStudio.openCreativeStudioModal(tab || 'image'),
        onOpenAutomations: (seedPrompt) => {
          document.getElementById('btnAutomations')?.click();
          if (seedPrompt) {
            setTimeout(() => {
              const p = document.getElementById('_autoPrompt');
              if (p && !p.value.trim()) p.value = seedPrompt;
            }, 180);
          }
        },
        onMcpUpdated: () => {
          const agBtn = document.querySelector('[data-view="agent"].active');
          if (agBtn) agBtn.click();
        },
      });
      cap.bindInput(document.getElementById('goalInput'));
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();

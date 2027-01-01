/* PolyOffice Studio — 3-Step First-Run Onboarding Wizard */
(() => {
  'use strict';

  const STORAGE_KEY = 'po_onboarding_done_v1';

  function escHtml(s) {
    return String(s ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function create(ctx) {
    const { state, openModal, closeModal, setView, toast, curLang } = ctx;

    function markDone() {
      try {
        localStorage.setItem(STORAGE_KEY, '1');
      } catch (err) {
        if (window.poDiag) window.poDiag('onboarding', err);
      }
    }

    function openOnboardingModal() {
      const isEn = curLang() === 'en';
      const accounts = (state.bootstrap?.accounts || []).filter((a) => a.kind !== 'mock');
      const liveSummary = accounts.length
        ? accounts.map((a) => escHtml(a.label || a.kind)).slice(0, 4).join(' · ')
        : (isEn ? 'Mock offline mode active (connect Antigravity, Codex, Claude, or Ollama in Models)' : 'Çevrimdışı Mock hazır (Model sekmesinden Antigravity, Codex, Claude veya Ollama bağlayabilirsin)');
      const brainCount = Number(state.brainStats?.active || 0);
      const proj = escHtml(state.project || 'Workspace');

      const html = `
        <div class="po-onb-steps">
          <div class="po-onb-card">
            <div class="po-onb-step-head"><span class="po-onb-num">1</span> ${isEn ? 'AI Providers & Models' : 'Yapay Zeka Sağlayıcıları'}</div>
            <div class="po-onb-desc">${liveSummary}</div>
            <div><button type="button" class="btn btn-ghost" id="_onbOpenProviders">${isEn ? 'Open Models & Accounts' : 'Model & Hesap Ayarları'}</button></div>
          </div>
          <div class="po-onb-card">
            <div class="po-onb-step-head"><span class="po-onb-num">2</span> ${isEn ? 'Workspace & 2nd Brain' : 'Çalışma Alanı & 2. Beyin'}</div>
            <div class="po-onb-desc">${isEn ? `Active project: <strong>${proj}</strong> · Active 2nd Brain notes: <strong>${brainCount}</strong>.` : `Aktif proje: <strong>${proj}</strong> · Aktif 2. Beyin notu: <strong>${brainCount}</strong>.`}</div>
            <div><button type="button" class="btn btn-ghost" id="_onbOpenBrain">${isEn ? 'Inspect 2nd Brain' : "2. Beyin'i Gör"}</button></div>
          </div>
          <div class="po-onb-card">
            <div class="po-onb-step-head"><span class="po-onb-num">3</span> ${isEn ? 'First Agent Task & Shortcuts' : 'İlk Görev & Kısayollar'}</div>
            <div class="po-onb-desc">${isEn ? 'Try <code>/verify</code> for live browser checks, <code>/juri</code> for rubric audits, or open <strong>⏰ Automations</strong> from the <code>⋮</code> menu.' : 'Canlı doğrulama için <code>/verify</code>, puanlı değerlendirme için <code>/juri</code> veya sağ üst <code>⋮</code> menüsünden <strong>⏰ Otomasyonlar</strong> kullanabilirsin.'}</div>
          </div>
          <div class="po-onb-foot">
            <span class="muted-sm">${isEn ? 'Reopen anytime from the ⋮ menu.' : 'İstediğin zaman sağ üst ⋮ menüsünden tekrar açabilirsin.'}</span>
            <button type="button" class="btn btn-primary" id="_onbFinishBtn">${isEn ? 'Start Working →' : 'Başla →'}</button>
          </div>
        </div>`;

      openModal(isEn ? '✨ Welcome to PolyOffice Studio' : '✨ PolyOffice Studio — Hızlı Başlangıç', html, []);
      setTimeout(() => {
        const pBtn = document.getElementById('_onbOpenProviders');
        if (pBtn) pBtn.onclick = () => { markDone(); closeModal(); setView('providers'); };
        const bBtn = document.getElementById('_onbOpenBrain');
        if (bBtn) bBtn.onclick = () => { markDone(); closeModal(); setView('brain'); };
        const fBtn = document.getElementById('_onbFinishBtn');
        if (fBtn) {
          fBtn.onclick = () => {
            markDone();
            closeModal();
            if (toast) toast(isEn ? 'Workspace ready.' : 'Çalışma alanı hazır.', 'ok');
          };
        }
      }, 0);
    }

    function maybeShowFirstRun() {
      try {
        if (localStorage.getItem(STORAGE_KEY) === '1') return;
        const isLive = Boolean(state.bootstrap?.live_mode);
        const chats = state.chats || [];
        if (isLive && chats.length === 0) {
          openOnboardingModal();
        }
      } catch (err) {
        if (window.poDiag) window.poDiag('onboarding', err);
      }
    }

    return { openOnboardingModal, maybeShowFirstRun };
  }

  window.POOnboardingWizard = { create };
})();

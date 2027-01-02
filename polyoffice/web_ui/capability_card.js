/* PolyOffice Studio — Zero-Friction 1-Click Capability Resolver Banner */
(() => {
  'use strict';

  function escHtml(s) {
    return String(s ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function create({ api, toast, curLang, onOpenConnectors, onOpenCreativeStudio, onOpenAutomations, onMcpUpdated }) {
    let timer = null;
    let dismissed = new Set();
    let lastPrompt = '';

    function getHost() {
      let host = document.getElementById('poCapabilityStrip');
      if (host) return host;
      const dockInner = document.querySelector('.chat-composer-inner');
      if (!dockInner) return null;
      host = document.createElement('div');
      host.id = 'poCapabilityStrip';
      host.className = 'po-cap-strip hidden';
      dockInner.insertBefore(host, dockInner.firstChild);
      return host;
    }

    function render(suggestions) {
      const host = getHost();
      if (!host) return;
      const isEn = Boolean(curLang && curLang() === 'en');
      const items = (suggestions || []).filter((s) => s && !dismissed.has(s.id));
      if (!items.length) {
        host.classList.add('hidden');
        host.innerHTML = '';
        return;
      }
      host.innerHTML = items.map((s) => {
        const title = isEn ? s.title_en : s.title_tr;
        const desc = isEn ? s.desc_en : s.desc_tr;
        const btnLbl = s.kind === 'mcp'
          ? (s.status === 'disabled' ? (isEn ? 'Enable Now' : 'Şimdi Aç') : (isEn ? '1-Click Setup' : 'Tek Tıkla Kur'))
          : (isEn ? 'Open' : 'Aç');
        const missing = Array.isArray(s.missing_secrets) ? s.missing_secrets : [];
        const secInputHtml = missing.slice(0, 2).map((k) =>
          `<input type="password" class="input po-cap-sec-input" data-cap-sec-key="${escHtml(k)}" placeholder="🔐 ${escHtml(k)}" />`
        ).join('');
        return `
          <div class="po-cap-card" data-cap-id="${escHtml(s.id)}">
            <div class="po-cap-main">
              <span class="po-cap-title">⚡ ${escHtml(title)}</span>
              <span class="po-cap-desc">${escHtml(desc)}</span>
            </div>
            <div class="po-cap-actions">
              ${secInputHtml}
              <button type="button" class="btn btn-sm btn-primary po-cap-go" data-cap-id="${escHtml(s.id)}">${escHtml(btnLbl)}</button>
              <button type="button" class="btn btn-sm btn-ghost po-cap-dismiss" data-cap-id="${escHtml(s.id)}" title="${isEn ? 'Dismiss' : 'Kapat'}">✕</button>
            </div>
          </div>`;
      }).join('');
      host.classList.remove('hidden');

      host.querySelectorAll('.po-cap-dismiss').forEach((b) => {
        b.onclick = () => {
          dismissed.add(b.dataset.capId);
          render(items.filter((x) => x.id !== b.dataset.capId));
        };
      });

      host.querySelectorAll('.po-cap-go').forEach((b) => {
        b.onclick = async () => {
          const item = items.find((x) => x.id === b.dataset.capId);
          if (!item) return;
          if (item.kind === 'connector') {
            dismissed.add(item.id);
            render([]);
            if (onOpenConnectors) onOpenConnectors();
            return;
          }
          if (item.kind === 'automation_modal') {
            dismissed.add(item.id);
            const seedPrompt = lastPrompt;
            render([]);
            if (onOpenAutomations) onOpenAutomations(seedPrompt);
            return;
          }
          if (item.kind === 'studio_modal') {
            dismissed.add(item.id);
            render([]);
            const wantVideo = /(?:video|veo|kling|klip)/i.test(lastPrompt);
            if (onOpenCreativeStudio) onOpenCreativeStudio(wantVideo ? 'video' : 'image');
            return;
          }
          if (item.kind === 'mcp') {
            b.disabled = true;
            try {
              const cardEl = b.closest('.po-cap-card');
              const env_secrets = {};
              cardEl?.querySelectorAll('.po-cap-sec-input').forEach((secIn) => {
                if (secIn && secIn.value.trim() && secIn.dataset.capSecKey) {
                  env_secrets[secIn.dataset.capSecKey] = secIn.value.trim();
                }
              });
              if (item.status === 'disabled' && item.server_id) {
                await api(`/api/mcp/servers/${encodeURIComponent(item.server_id)}/update`, {
                  method: 'POST',
                  body: { enabled: true, env_secrets },
                });
              } else {
                const pr = item.preset || {};
                await api('/api/mcp/servers', {
                  method: 'POST',
                  body: {
                    name: pr.name || item.title_tr,
                    transport: pr.transport || 'stdio',
                    command: pr.command || 'npx',
                    args: pr.args || [],
                    url: pr.url || '',
                    env_secrets,
                    description: pr.description || '',
                    read_only: true,
                    enabled: true,
                  },
                });
              }
              dismissed.add(item.id);
              render([]);
              if (onMcpUpdated) onMcpUpdated();
              toast(isEn ? `${item.title_en} enabled!` : `${item.title_tr} hazır ve aktif!`, 'ok', 3200);
            } catch (err) {
              if (window.poDiag) window.poDiag('capability_card', err);
              toast(err.message || (isEn ? 'Activation failed.' : 'Etkinleştirme başarısız.'), 'err');
              b.disabled = false;
            }
          }
        };
      });
    }

    async function inspect(promptText) {
      const txt = String(promptText || '').trim();
      if (txt.length < 5) {
        render([]);
        return;
      }
      if (txt === lastPrompt) return;
      lastPrompt = txt;
      try {
        const res = await api('/api/capabilities/resolve', { method: 'POST', body: { prompt: txt } });
        render(res.suggestions || []);
      } catch (err) {
        if (window.poDiag) window.poDiag('capability_card', err);
      }
    }

    function bindInput(inputEl) {
      if (!inputEl || inputEl.dataset.poCapBound) return;
      inputEl.dataset.poCapBound = '1';
      const clearStrip = () => {
        if (timer) clearTimeout(timer);
        lastPrompt = '';
        render([]);
      };
      inputEl.addEventListener('input', () => {
        if (timer) clearTimeout(timer);
        const val = inputEl.value;
        if (val.trim().length < 5) {
          clearStrip();
          return;
        }
        timer = setTimeout(() => inspect(val), 420);
      });
      inputEl.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey) {
          setTimeout(() => { if (!inputEl.value.trim()) clearStrip(); }, 60);
        }
      });
      ['btnSendDirectChat', 'btnSendAgent', 'btnQuickPlan', 'btnAutoPlan'].forEach((bid) => {
        document.getElementById(bid)?.addEventListener('click', () => {
          setTimeout(() => { if (!inputEl.value.trim()) clearStrip(); }, 80);
        });
      });
    }

    return { bindInput, inspect, render };
  }

  window.POCapabilityCard = { create };
})();

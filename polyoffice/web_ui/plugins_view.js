/* PolyOffice Studio — Drop-in Tool Plugins Manager Modal (zero deps) */
(() => {
  'use strict';

  function escHtml(s) {
    return String(s ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function create(ctx) {
    const { api, state, toast, openModal, curLang } = ctx;

    async function openPluginsModal() {
      const isEn = curLang() === 'en';
      const proj = state.project || state.currentProject || 'Workspace';
      let plugins = [];
      try {
        const res = await api(`/api/plugins?project=${encodeURIComponent(proj)}`);
        plugins = res.plugins || [];
      } catch (err) {
        if (window.poDiag) window.poDiag('plugins_view', err);
        toast(err.message || (isEn ? 'Could not load plugins.' : 'Eklentiler okunamadı.'), 'err');
        return;
      }

      const listHtml = plugins.length
        ? plugins.map((p) => {
            const stBadge = p.enabled
              ? `<span class="pill ok">${isEn ? 'ENABLED' : 'AKTİF'}</span>`
              : `<span class="pill">${isEn ? 'DISABLED' : 'KAPALI'}</span>`;
            const target = p.runner === 'http_json' ? `${p.method || 'POST'} ${p.url}` : (p.argv || []).join(' ');
            const delBtn = p.scope === 'global'
              ? `<button type="button" class="btn btn-ghost po-plug-del" data-pid="${escHtml(p.id)}" title="${isEn ? 'Delete' : 'Sil'}">✕</button>`
              : '';
            return `
              <div class="po-auto-row" data-pid="${escHtml(p.id)}">
                <div class="po-auto-info">
                  <div class="po-auto-title"><strong>${escHtml(p.name)}</strong> <code class="mono">${escHtml(p.tool_name)}</code> ${stBadge}</div>
                  <div class="po-auto-meta">${escHtml(p.description)} · ${escHtml(p.runner)} · ${escHtml(p.scope)}</div>
                  <div class="po-auto-last mono">${escHtml(target)}</div>
                </div>
                <div class="po-auto-btns">
                  <button type="button" class="btn btn-ghost po-plug-toggle" data-pid="${escHtml(p.id)}" data-next="${p.enabled ? '0' : '1'}">${p.enabled ? (isEn ? 'Disable' : 'Kapat') : (isEn ? 'Enable' : 'Aç')}</button>
                  ${delBtn}
                </div>
              </div>`;
          }).join('')
        : `<div class="empty-hint">${isEn ? 'No drop-in plugins yet. Add a JSON tool below (starts disabled by default, SSRF & argv guarded).' : 'Henüz ekli eklenti yok. Aşağıdan yeni JSON araç eklentisi ekleyebilirsin (güvenlik gereği kapalı başlar, SSRF ve argv korumalıdır).'}</div>`;

      const html = `
        <div class="po-auto-wrap">
          <div class="po-auto-list">${listHtml}</div>
          <hr class="po-auto-sep" />
          <div class="po-auto-form">
            <div class="po-auto-form-title">${isEn ? 'Add Drop-in Tool Plugin' : 'Yeni Eklenti Ekle'}</div>
            <div class="po-auto-grid">
              <input id="_plugId" class="input" placeholder="${isEn ? 'ID (e.g. weather_api)' : 'Kimlik (ör. hava_durumu)'}" />
              <input id="_plugName" class="input" placeholder="${isEn ? 'Display Name' : 'Görünen Ad'}" />
              <select id="_plugRunner" class="input">
                <option value="http_json">HTTP JSON (REST / Webhook)</option>
                <option value="command_template">${isEn ? 'Local Command (argv)' : 'Yerel Komut (argv)'}</option>
              </select>
              <input id="_plugTarget" class="input" placeholder="${isEn ? 'https://api.example.com/tool or python,-c,print(1)' : 'https://api.ornek.com/arac veya python,-c,print(1)'}" />
            </div>
            <input id="_plugDesc" class="input" placeholder="${isEn ? 'Short description for AI Agent…' : 'AI Ajanı için kısa açıklama…'}" />
            <div class="po-auto-form-actions">
              <button type="button" id="_plugCreateBtn" class="btn btn-primary">${isEn ? '+ Add Plugin (Disabled)' : '+ Eklenti Ekle (Kapalı Başlar)'}</button>
            </div>
          </div>
        </div>`;

      openModal(isEn ? '🧩 Drop-in Tool Plugins' : '🧩 Eklenti Yöneticisi', html, []);

      const root = document.getElementById('modalBody');
      if (!root) return;
      root.querySelectorAll('.po-plug-toggle').forEach((b) => {
        b.onclick = async () => {
          try {
            await api(`/api/plugins/${encodeURIComponent(b.dataset.pid)}/toggle`, {
              method: 'POST',
              body: { enabled: b.dataset.next === '1' },
            });
            openPluginsModal();
          } catch (err) {
            if (window.poDiag) window.poDiag('plugins_view', err);
            toast(err.message, 'err');
          }
        };
      });
      root.querySelectorAll('.po-plug-del').forEach((b) => {
        b.onclick = async () => {
          try {
            await api(`/api/plugins/${encodeURIComponent(b.dataset.pid)}`, { method: 'DELETE' });
            toast(isEn ? 'Plugin deleted.' : 'Eklenti silindi.', 'ok');
            openPluginsModal();
          } catch (err) {
            if (window.poDiag) window.poDiag('plugins_view', err);
            toast(err.message, 'err');
          }
        };
      });
      const runnerSel = document.getElementById('_plugRunner');
      const targetEl = document.getElementById('_plugTarget');
      const syncPlugTarget = () => {
        if (!runnerSel || !targetEl) return;
        targetEl.placeholder = runnerSel.value === 'command_template'
          ? (isEn ? 'Comma-separated argv (e.g. python,-c,print(1))' : 'Virgülle ayrılmış argv (ör. python,-c,print(1))')
          : (isEn ? 'Endpoint URL (e.g. https://api.example.com/tool)' : 'Uç nokta URL (ör. https://api.ornek.com/arac)');
      };
      if (runnerSel) {
        runnerSel.onchange = syncPlugTarget;
        syncPlugTarget();
      }
      const crBtn = document.getElementById('_plugCreateBtn');
      if (crBtn) {
        crBtn.onclick = async () => {
          const runner = runnerSel?.value || 'http_json';
          const pid = (document.getElementById('_plugId')?.value || '').trim();
          const rawTarget = (targetEl?.value || '').trim();
          if (!pid) {
            toast(isEn ? 'Enter a plugin ID (e.g. weather_api).' : 'Eklenti kimliği girin (ör. hava_durumu).', 'err');
            return;
          }
          if (!rawTarget) {
            toast(
              runner === 'http_json'
                ? (isEn ? 'Enter an HTTPS endpoint URL.' : 'Geçerli bir HTTPS uç nokta URL\'si girin.')
                : (isEn ? 'Enter comma-separated command arguments.' : 'Virgülle ayrılmış komut argümanları girin.'),
              'err'
            );
            return;
          }
          const payload = {
            id: pid,
            name: (document.getElementById('_plugName')?.value || '').trim(),
            description: (document.getElementById('_plugDesc')?.value || '').trim(),
            runner,
          };
          if (runner === 'http_json') {
            payload.url = rawTarget;
            payload.method = 'POST';
          } else {
            payload.argv = rawTarget.split(',').map((x) => x.trim()).filter(Boolean);
          }
          try {
            await api('/api/plugins', { method: 'POST', body: payload });
            toast(isEn ? 'Plugin added (disabled by default).' : 'Eklenti eklendi (varsayılan kapalı).', 'ok');
            openPluginsModal();
          } catch (err) {
            if (window.poDiag) window.poDiag('plugins_view', err);
            toast(err.message, 'err');
          }
        };
      }
    }

    return { openPluginsModal };
  }

  window.POPluginsView = { create };
})();

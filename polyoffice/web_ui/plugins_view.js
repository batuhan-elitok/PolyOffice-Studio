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
      let presets = [];
      let secrets = [];
      try {
        const [res, sRes] = await Promise.all([
          api(`/api/plugins?project=${encodeURIComponent(proj)}`),
          api('/api/secrets').catch(() => ({ secrets: [] })),
        ]);
        plugins = res.plugins || [];
        presets = res.presets || [];
        secrets = sRes.secrets || [];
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

      const presetsHtml = presets.length
        ? `<div class="po-auto-presets">${presets.map((pr) => `<button type="button" class="btn btn-ghost po-plug-preset" data-prid="${escHtml(pr.id)}" title="${escHtml(pr.description || '')}">+ ${escHtml(pr.name)}</button>`).join('')}</div>`
        : '';

      const html = `
        <div class="po-auto-wrap">
          ${presetsHtml}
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
            <input id="_plugAuthHdr" class="input mono" placeholder="${isEn ? 'Optional Auth Header (e.g. Bearer {{secret:GITHUB_PERSONAL_ACCESS_TOKEN}})' : 'İsteğe bağlı Yetki Başlığı (ör. Bearer {{secret:GITHUB_PERSONAL_ACCESS_TOKEN}})'}" />
            <input id="_plugDesc" class="input" placeholder="${isEn ? 'Short description for AI Agent…' : 'AI Ajanı için kısa açıklama…'}" />
            <div class="po-auto-form-actions">
              <button type="button" id="_plugCreateBtn" class="btn btn-primary">${isEn ? '+ Add Plugin (Disabled)' : '+ Eklenti Ekle (Kapalı Başlar)'}</button>
            </div>
          </div>
          <details class="po-git-wt-det">
            <summary>🔐 ${isEn ? `DPAPI Secret Vault (${secrets.length} saved · {{secret:NAME}})` : `DPAPI Gizli Anahtar Kasası (${secrets.length} kayıt · {{secret:AD}})`}</summary>
            ${secrets.length ? `<div class="po-media-caps" style="margin-top:6px;">${secrets.map((s) => `<span class="pill ok">🔐 ${escHtml(s.name)} <button type="button" class="btn btn-sm btn-ghost po-sec-del" data-sk="${escHtml(s.name)}" title="${isEn ? 'Delete' : 'Sil'}" style="padding:0 4px;min-height:0;">✕</button></span>`).join('')}</div>` : ''}
            <div class="po-git-commit-bar" style="margin-top:6px;">
              <input id="_plugSecName" class="input mono" placeholder="GITHUB_PERSONAL_ACCESS_TOKEN" />
              <input id="_plugSecVal" type="password" class="input mono" placeholder="ghp_... / sk-..." />
              <button type="button" id="_plugSecSave" class="btn btn-ghost">${isEn ? 'Save' : 'Kaydet'}</button>
            </div>
          </details>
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
          const authHdr = (document.getElementById('_plugAuthHdr')?.value || '').trim();
          if (runner === 'http_json') {
            payload.url = rawTarget;
            payload.method = 'POST';
            if (authHdr) payload.headers = { Authorization: authHdr };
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
      root.querySelectorAll('.po-plug-preset').forEach((b) => {
        b.onclick = async () => {
          const pr = presets.find((x) => x.id === b.dataset.prid);
          if (!pr) return;
          try {
            await api('/api/plugins', { method: 'POST', body: pr });
            toast(isEn ? 'Preset plugin added.' : 'Hazır eklenti eklendi.', 'ok');
            openPluginsModal();
          } catch (err) {
            if (window.poDiag) window.poDiag('plugins_view', err);
            toast(err.message, 'err');
          }
        };
      });
      const secSave = document.getElementById('_plugSecSave');
      if (secSave) {
        secSave.onclick = async () => {
          const name = (document.getElementById('_plugSecName')?.value || '').trim();
          const value = (document.getElementById('_plugSecVal')?.value || '').trim();
          if (!name || !value) {
            toast(isEn ? 'Enter secret name and value.' : 'Anahtar adı ve değerini girin.', 'warn');
            return;
          }
          try {
            await api('/api/secrets', { method: 'POST', body: { name, value, description: 'Plugin secret' } });
            toast(isEn ? 'Secret saved in DPAPI vault.' : 'Anahtar DPAPI kasasına şifreli kaydedildi.', 'ok');
            openPluginsModal();
          } catch (err) {
            if (window.poDiag) window.poDiag('plugins_view', err);
            toast(err.message, 'err');
          }
        };
      }
      root.querySelectorAll('.po-sec-del').forEach((b) => {
        b.onclick = async () => {
          try {
            await api(`/api/secrets/${encodeURIComponent(b.dataset.sk)}`, { method: 'DELETE' });
            toast(isEn ? 'Secret deleted.' : 'Gizli anahtar silindi.', 'ok');
            openPluginsModal();
          } catch (err) {
            if (window.poDiag) window.poDiag('plugins_view', err);
            toast(err.message, 'err');
          }
        };
      });
    }

    return { openPluginsModal };
  }

  window.POPluginsView = { create };
})();

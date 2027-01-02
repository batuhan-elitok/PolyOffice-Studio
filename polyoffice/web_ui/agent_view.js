/* PolyOffice Studio — Screen 8: Universal Agent, PC Allowlisted Folders, MCP & Undo Backups Module (v2.36.0)
 * Extracted cleanly from app.js for maintainability.
 */
(function () {
  'use strict';

  function createAgentView(ctx) {
    const {
      $,
      api,
      closeModal,
      confirmModal,
      curLang,
      esc,
      fmtTime,
      loadFiles,
      openModal,
      renderChatThread,
      setView,
      state,
      syncProjectFolderAndAccessUI,
      t,
      toast,
    } = ctx;

    // =========================================================================
    // SCREEN 8: UNIVERSAL AGENT, PC ALLOWLISTED FOLDERS & 1-CLICK UNDO BACKUPS
    // =========================================================================
    function getScopedAgentRootIds(chatId) {
      const cid = chatId || state.activeChatId || '__default__';
      const allIds = (state.agentRoots || []).map((r) => r.id);
      const raw = state.chatAgentRootScope[cid];
      if (!Array.isArray(raw)) return allIds; // Explicit snapshot of currently registered roots (never null)
      const valid = new Set(allIds);
      return raw.filter((id) => valid.has(id));
    }

    function updateAgentCounters() {
      const roots = state.agentRoots || [];
      const cnt = roots.length;
      const scoped = getScopedAgentRootIds(state.activeChatId);
      if ($('agentRootsDockLabel')) {
        if (cnt === 0) {
          $('agentRootsDockLabel').textContent = t('sb.pc_folders_pill', { n: 0 });
        } else if (Array.isArray(scoped) && scoped.length === 0) {
          $('agentRootsDockLabel').textContent = t('agent.scope_only_proj');
        } else if (Array.isArray(scoped) && scoped.length < cnt) {
          $('agentRootsDockLabel').textContent = t('agent.scope_subset', { k: scoped.length, n: cnt });
        } else {
          $('agentRootsDockLabel').textContent = t('sb.pc_folders_pill', { n: cnt });
        }
      }
      if ($('btnAgentRootsDock')) {
        $('btnAgentRootsDock').classList.toggle('needs-root', cnt === 0);
      }
      if ($('agentRootsCountPill')) {
        $('agentRootsCountPill').textContent = curLang() === 'en' ? `${cnt} Folders` : `${cnt} Klasör`;
      }
    }

    function openAgentRootScopeModal() {
      const roots = state.agentRoots || [];
      if (!roots.length) {
        setView('agent');
        return;
      }
      const cid = state.activeChatId || '__default__';
      const curScope = getScopedAgentRootIds(cid);
      const activeSet = new Set(curScope);
      const rowsHtml = roots
        .map(
          (r) => `
          <label class="chip-toggle" style="display:flex;align-items:center;justify-content:space-between;gap:10px;padding:8px 10px;margin-bottom:6px;width:100%;box-sizing:border-box;">
            <span style="display:inline-flex;align-items:center;gap:8px;min-width:0;">
              <input type="checkbox" class="agent-scope-chk" value="${esc(r.id)}" ${activeSet.has(r.id) ? 'checked' : ''} />
              <span style="min-width:0;overflow:hidden;text-overflow:ellipsis;">
                <strong>${esc(r.label)}</strong>
                <span class="muted-sm mono" style="display:block;font-size:11px;word-break:break-all;">${esc(r.path)}</span>
              </span>
            </span>
            <span class="pill ${r.read_only ? 'pill-amber' : 'pill-emerald'}" style="flex-shrink:0;">${r.read_only ? 'RO' : 'RW'}</span>
          </label>`
        )
        .join('');
      openModal(
        t('agent.scope_modal_title'),
        `<p class="hint-text" style="margin:0 0 10px;">${esc(t('agent.scope_modal_desc'))}</p>
         <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px;">
           <button type="button" class="btn btn-sm btn-ghost" id="_scopeAll">${esc(t('agent.scope_all'))}</button>
           <button type="button" class="btn btn-sm btn-ghost" id="_scopeNone">${esc(t('agent.scope_none'))}</button>
           <button type="button" class="btn btn-sm btn-secondary" id="_scopeManage">${esc(t('agent.scope_manage'))}</button>
         </div>
         <div id="_scopeList">${rowsHtml}</div>`,
        `<button type="button" class="btn btn-ghost" id="_scopeCancel">${esc(t('modal.cancel'))}</button>
         <button type="button" class="btn btn-primary" id="_scopeSave">${esc(t('agent.scope_save'))}</button>`
      );
      if ($('_scopeCancel')) $('_scopeCancel').onclick = closeModal;
      if ($('_scopeAll')) {
        $('_scopeAll').onclick = () => document.querySelectorAll('.agent-scope-chk').forEach((c) => { c.checked = true; });
      }
      if ($('_scopeNone')) {
        $('_scopeNone').onclick = () => document.querySelectorAll('.agent-scope-chk').forEach((c) => { c.checked = false; });
      }
      if ($('_scopeManage')) {
        $('_scopeManage').onclick = () => {
          closeModal();
          setView('agent');
        };
      }
      if ($('_scopeSave')) {
        $('_scopeSave').onclick = () => {
          const picked = Array.from(document.querySelectorAll('.agent-scope-chk'))
            .filter((c) => c.checked)
            .map((c) => c.value);
          state.chatAgentRootScope[cid] = picked;
          updateAgentCounters();
          closeModal();
        };
      }
    }

    function openPendingRestoreReviewModal(review) {
      if (!review) return;
      const isEn = curLang() === 'en';
      const links = review.pending_project_links || {};
      const linkEntries = Object.entries(links);
      const pendingMode = String(review.pending_access_mode || '');
      const linksHtml = linkEntries.length
        ? `<div style="margin:10px 0;">
             <strong style="font-size:12.5px;">📁 ${isEn ? 'Restored External PC Folder Links (Not Mounted Yet):' : 'Yedekten Gelen Harici PC Klasörü Bağlantıları (Henüz Bağlanmadı):'}</strong>
             <div style="margin-top:6px;display:flex;flex-direction:column;gap:6px;">
               ${linkEntries
                 .map(
                   ([proj, spec]) => `
                   <label style="display:flex;align-items:flex-start;gap:8px;padding:7px 9px;border-radius:8px;background:var(--bg-void);border:1px solid var(--border-subtle);font-size:12px;">
                     <input type="checkbox" class="_revLinkChk" value="${esc(proj)}" ${spec.exists ? '' : 'disabled'} />
                     <div style="min-width:0;flex:1;">
                       <div><strong>${esc(proj)}</strong> ${spec.exists ? `<span class="pill pill-emerald">${isEn ? 'Found on disk' : 'Diskte bulundu'}</span>` : `<span class="pill pill-red">${isEn ? 'Missing / moved' : 'Yol bulunamadı / taşınmış'}</span>`}</div>
                       <div class="muted-sm mono" style="word-break:break-all;margin-top:2px;">${esc(spec.path)}</div>
                     </div>
                   </label>`
                 )
                 .join('')}
             </div>
           </div>`
        : '';
      const modeHtml = pendingMode
        ? `<label class="chip-toggle" style="margin-top:8px;display:inline-flex;">
             <input type="checkbox" id="_revAcceptMode" />
             <span>⚡ ${isEn ? `Re-enable previous access mode (${pendingMode}) — currently clamped to Safe Mode` : `Önceki erişim modunu yeniden aç (${pendingMode}) — güvenlik gereği Korumalı Modda açıldı`}</span>
           </label>`
        : '';

      openModal(
        isEn ? '🛡 Review Restored Permissions' : '🛡 Geri Yüklenen İzinleri Gözden Geçir',
        `<div style="font-size:12.5px;line-height:1.5;">
           <p style="margin:0 0 8px;">${isEn
             ? 'Your chats, memories, and Second Brain notes are ready. For safety, restored external folder links and elevated access modes stay paused until you approve them on this profile.'
             : 'Sohbetlerin, hafızan ve 2. Beyin notların hazır. Güvenlik gereği yedekten gelen harici PC klasör bağlantıları ve geniş erişim modu sen bu profilde onaylayana kadar kapalı tutulur.'}</p>
           ${linksHtml}
           ${modeHtml}
         </div>`,
        `<button type="button" class="btn btn-ghost" id="_revDismiss">${isEn ? 'Keep Safe & Dismiss' : 'Korumalı Kal & Kapat'}</button>
         <button type="button" class="btn btn-primary" id="_revApply">${isEn ? 'Apply Selected' : 'Seçilenleri Onayla'}</button>`
      );
      const submitReview = async (applySelected) => {
        const accept_links = applySelected
          ? Array.from(document.querySelectorAll('._revLinkChk:checked')).map((el) => el.value)
          : [];
        const accept_access_mode = applySelected && Boolean($('_revAcceptMode')?.checked);
        try {
          const res = await api('/api/profile/review-restored', {
            method: 'POST',
            body: { accept_links, accept_access_mode },
          });
          closeModal();
          state.projectLinks = res.project_links || state.projectLinks;
          state.activeProjectFolder = state.projectLinks[state.project] || '';
          syncProjectFolderAndAccessUI({ syncToggles: true });
          await loadFiles();
          toast(isEn ? 'Restored permissions updated.' : 'Geri yüklenen izin tercihleri uygulandı.', 'ok', 4000);
        } catch (err) {
          toast(err.message, 'err', 5500);
        }
      };
      if ($('_revDismiss')) $('_revDismiss').onclick = () => submitReview(false);
      if ($('_revApply')) $('_revApply').onclick = () => submitReview(true);
    }

    function openExportProfileModal() {
      const isEn = curLang() === 'en';
      const links = state.projectLinks || {};
      const linkedEntries = Object.entries(links).filter(([, p]) => Boolean(p));
      const linkedHtml = linkedEntries.length
        ? `<div class="notice-banner" style="margin-top:8px;font-size:12px;">
             <strong>📁 ${isEn ? 'Linked External PC Folders (Links Only — Files NOT Copied):' : 'Bağlı Harici PC Klasörleri (Sadece Bağlantı — Dosyalar Kopyalanmaz):'}</strong>
             <ul style="margin:6px 0 0;padding-left:18px;">
               ${linkedEntries.map(([proj, path]) => `<li><strong>${esc(proj)}</strong>: <code>${esc(path)}</code></li>`).join('')}
             </ul>
             <div class="muted-sm" style="margin-top:4px;">${isEn ? 'Your real PC repositories stay safely on disk and are excluded from the profile ZIP.' : 'Gerçek PC kod klasörlerin diskte güvenle kalır; profil ZIP’ine yalnızca yol bağlantıları kaydedilir.'}</div>
           </div>`
        : '';
      openModal(
        isEn ? '📦 Safe Profile Backup Scope' : '📦 Güvenli Profil Yedeği Kapsamı',
        `<div style="font-size:12.5px;line-height:1.55;">
           <div style="margin-bottom:8px;">
             <strong style="color:#6ee7b7;">✓ ${isEn ? 'Included in Backup ZIP (SHA-256 verified):' : 'Yedek ZIP İçine Dahil Edilenler (SHA-256 doğrulamalı):'}</strong>
             <ul style="margin:5px 0 0;padding-left:18px;">
               <li>${isEn ? 'Projects, approved Skills, chats, shared project memory & Team DAG jobs' : 'Projeler, onaylı Skill’ler, sohbet geçmişi, ortak hafıza ve Ekip DAG görevleri'}</li>
               <li>${isEn ? 'Second Brain Markdown notes (credential-screened)' : '2. Beyin Markdown notları (sır/anahtar taramalı)'}</li>
               <li>${isEn ? 'App-managed workspace files (`workspaces/`) & user attachments' : 'Uygulama içi yönetilen çalışma alanı dosyaları (`workspaces/`) ve dosya ekleri'}</li>
               <li>${isEn ? 'Model/Token/Internet policy & linked folder metadata (`project_links.json`)' : 'Model/Token/İnternet politikası ve proje klasör bağlantıları (`project_links.json`)'}</li>
             </ul>
           </div>
           <div>
             <strong style="color:#fde68a;">🛡 ${isEn ? 'Excluded for Security & Size:' : 'Güvenlik ve Boyut İçin Hariç Tutulanlar:'}</strong>
             <ul style="margin:5px 0 0;padding-left:18px;">
               <li>${isEn ? 'API keys, Windows DPAPI credential vault, OAuth sessions & LAN PINs' : 'API anahtarları, DPAPI şifre kasası, OAuth oturumları ve LAN PIN kodları'}</li>
               <li>${isEn ? 'File contents of linked external PC repositories (disk folders stay untouched)' : 'Bağlı harici PC klasörlerinin dosya içerikleri (klasörler diskte kalır)'}</li>
             </ul>
           </div>
           ${linkedHtml}
         </div>`,
        `<button type="button" class="btn btn-ghost" id="_expBakCancel">${isEn ? 'Cancel' : 'Vazgeç'}</button>
         <button type="button" class="btn btn-primary" id="_expBakGo">📦 ${isEn ? 'Download Backup ZIP' : 'Yedeği İndir (.zip)'}</button>`
      );
      if ($('_expBakCancel')) $('_expBakCancel').onclick = closeModal;
      if ($('_expBakGo')) {
        $('_expBakGo').onclick = async () => {
          closeModal();
          await downloadSafeProfileBackup();
        };
      }
    }

    async function downloadSafeProfileBackup() {
      try {
        const resp = await fetch('/api/profile/export', { method: 'GET', credentials: 'same-origin' });
        if (!resp.ok) {
          let msg = `HTTP ${resp.status}`;
          try {
            const j = await resp.json();
            if (j?.error) msg = j.error;
          } catch (_) { if (window.poDiag) window.poDiag('agent_view', _); }
          throw new Error(msg);
        }
        const blob = await resp.blob();
        const cd = resp.headers.get('Content-Disposition') || '';
        const m = cd.match(/filename="([^"]+)"/);
        const fname = m ? m[1] : `polyoffice-profile-backup.zip`;
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = fname;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 5000);
        toast(t('models.export_backup_ok'), 'ok', 4200);
      } catch (err) {
        toast(err.message || String(err), 'err', 5000);
      }
    }

    async function uploadAndRestoreProfileBackup(file) {
      if (!file) return;
      try {
        const buf = await file.arrayBuffer();
        const bytes = new Uint8Array(buf);
        let binary = '';
        const chunk = 0x8000;
        for (let i = 0; i < bytes.length; i += chunk) {
          binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
        }
        const data_b64 = btoa(binary);
        const baseName = String(file.name || 'restored').replace(/\.zip$/i, '');
        const res = await api('/api/profile/restore', {
          method: 'POST',
          body: { data_b64, profile_name: baseName },
        });
        const extCnt = Object.keys(res.linked_external_folders || {}).length;
        const extNote = extCnt
          ? (curLang() === 'en' ? ` · ${extCnt} linked PC folder ref(s) preserved` : ` · ${extCnt} bağlı PC klasörü bağlantısı korundu`)
          : '';
        toast(`${t('models.restore_backup_ok')} (${res.files_restored} dosya → ${res.destination}${extNote})`, 'ok', 8000);
      } catch (err) {
        toast(err.message || 'Profil yedeği geri yüklenemedi.', 'err', 7000);
      }
    }

    async function undoAgentBackup(backupId, opts = {}) {
      if (!backupId) return;
      const isEn = curLang() === 'en';
      try {
        const res = await api(`/api/agent/backups/${encodeURIComponent(backupId)}/undo`, {
          method: 'POST',
          body: { force: Boolean(opts.force), save_copy: Boolean(opts.save_copy) },
        });
        if (res.result?.action === 'saved_copy') {
          toast(
            isEn
              ? `Backup saved separately without overwriting your file: ${res.result.copy_path}`
              : `Yedek, güncel dosyanı ezmeden ayrı kaydedildi: ${res.result.copy_path}`,
            'ok',
            5500
          );
        } else {
          state.undoneBackupIds[backupId] = true;
          toast(
            isEn
              ? `Change undone: ${res.result?.path || backupId}`
              : `Değişiklik geri alındı: ${res.result?.path || backupId}`,
            'ok',
            4200
          );
        }
        renderChatThread();
        if (state.view === 'agent') await loadAgentScreen();
        if (state.view === 'files') await loadFiles();
      } catch (err) {
        if (err.status === 409 && err.data?.conflict) {
          const d = err.data;
          const canSaveCopy = Boolean(d.existed_before);
          openModal(
            isEn ? 'Undo Conflict — Newer Edits Detected' : 'Geri Al Çakışması — Daha Yeni Değişiklik Var',
            `
              <p style="margin:0 0 10px;">
                ${isEn
                  ? 'This file was modified (or recreated) after the Agent action. Undoing directly would erase your newer edits.'
                  : 'Bu dosya Agent işleminden sonra değiştirilmiş (veya yeniden oluşturulmuş). Doğrudan geri almak sonradan yaptığın düzenlemeleri silebilir.'}
              </p>
              <div class="mono" style="padding:8px 10px;border-radius:8px;background:var(--bg-void);border:1px solid var(--border-subtle);font-size:11.5px;word-break:break-all;margin-bottom:10px;">${esc(d.path || '')}</div>
              <p class="muted-sm" style="margin:0;">
                ${canSaveCopy
                  ? (isEn ? 'You can safely save the backup as a separate sibling file, or force-restore the old version.' : 'Mevcut dosyanı koruyarak yedeği ayrı dosya olarak kaydedebilir ya da yine de eski sürüme dönebilirsin.')
                  : (isEn ? 'Since this file was newly created by the Agent and later edited by you, forcing Undo will delete your edited file.' : 'Bu dosya Agent tarafından sıfırdan oluşturulup sonradan düzenlendiği için zorla Geri Al yapmak güncel dosyanı silecektir.')}
              </p>
            `,
            `
              <button type="button" class="btn btn-ghost" id="_ucCancel">${esc(t('turn.cancel_btn'))}</button>
              ${canSaveCopy ? `<button type="button" class="btn btn-emerald" id="_ucCopy">${isEn ? 'Save Backup Copy (Safe)' : 'Yedeği Ayrı Kaydet (Güvenli)'}</button>` : ''}
              <button type="button" class="btn btn-danger" id="_ucForce">${isEn ? 'Force Undo Anyway' : 'Yine de Geri Al'}</button>
            `
          );
          $('_ucCancel').onclick = closeModal;
          if ($('_ucCopy')) {
            $('_ucCopy').onclick = async () => {
              closeModal();
              await undoAgentBackup(backupId, { save_copy: true });
            };
          }
          $('_ucForce').onclick = async () => {
            closeModal();
            await undoAgentBackup(backupId, { force: true });
          };
          return;
        }
        toast(err.message, 'err', 5500);
      }
    }

    async function loadAgentScreen() {
      try {
        const [rRes, bRes, aRes, mRes] = await Promise.all([
          api('/api/agent/roots'),
          api('/api/agent/backups'),
          api('/api/agent/audit'),
          api('/api/mcp/servers'),
        ]);
        state.agentRoots = rRes.roots || [];
        state.agentBackups = bRes.backups || [];
        state.agentAudit = aRes.audit || [];
        state.mcpServers = mRes.servers || [];
        state.mcpPresets = mRes.presets || [];
        for (const b of state.agentBackups) {
          if (b.undone) state.undoneBackupIds[b.id] = true;
        }
        updateAgentCounters();
        renderAgentRoots();
        renderMcpServers();
        renderAgentBackups();
        renderAgentAudit();
      } catch (err) {
        toast(err.message, 'err');
      }
    }

    function openAddMcpModal(preset) {
      const p = preset || {};
      const isEn = curLang() === 'en';
      const defTransport = (p.transport || 'stdio').toLowerCase() === 'http' ? 'http' : 'stdio';
      const defArgs = Array.isArray(p.args) ? p.args.join(' ') : '';
      const reqEnv = Array.isArray(p.required_env) ? p.required_env : [];
      const envPlaceholder = reqEnv.length
        ? reqEnv.map((k) => `${k}=`).join('\n')
        : 'GITHUB_PERSONAL_ACCESS_TOKEN=';
      openModal(
        isEn ? '🔌 Add MCP Server (Stdio / Remote HTTP)' : '🔌 MCP Sunucusu Ekle (Stdio / Uzak HTTP)',
        `<div class="form-field">
          <label>${isEn ? 'Server Name' : 'Sunucu Adı'}</label>
          <input id="mcpAddName" class="input-dark" value="${esc(p.name || '')}" placeholder="${isEn ? 'e.g. Google Drive MCP' : 'ör. Google Drive MCP'}" />
        </div>
        <div class="form-field">
          <label>${isEn ? 'Transport' : 'Bağlantı Türü'}</label>
          <select id="mcpAddTransport" class="input-dark">
            <option value="stdio" ${defTransport === 'stdio' ? 'selected' : ''}>${isEn ? 'Local Stdio (npx / uvx / python / node)' : 'Yerel Stdio (npx / uvx / python / node)'}</option>
            <option value="http" ${defTransport === 'http' ? 'selected' : ''}>${isEn ? 'Remote Streamable HTTP (HTTPS)' : 'Uzak Streamable HTTP (HTTPS)'}</option>
          </select>
        </div>
        <div id="mcpStdioFields" class="${defTransport === 'http' ? 'hidden' : ''}">
          <div class="form-field">
            <label>${isEn ? 'Command (Executable)' : 'Komut (Executable)'}</label>
            <input id="mcpAddCmd" class="input-dark mono" value="${esc(p.command || 'npx')}" placeholder="npx / uvx / python / node" />
          </div>
          <div class="form-field">
            <label>${isEn ? 'Arguments (space-separated)' : 'Argümanlar (boşlukla ayrılmış)'}</label>
            <input id="mcpAddArgs" class="input-dark mono" value="${esc(defArgs)}" placeholder="-y @modelcontextprotocol/server-memory" />
          </div>
          <div class="form-field">
            <label>🔐 ${isEn ? 'Encrypted Env Secrets (KEY=VALUE per line, saved in DPAPI vault)' : 'Şifreli Ortam Anahtarları (her satır KEY=DEĞER, DPAPI kasasında saklanır)'}</label>
            <textarea id="mcpAddEnvSecrets" class="input-dark mono" rows="2" placeholder="${esc(envPlaceholder)}">${reqEnv.length ? esc(reqEnv.map((k) => `${k}=`).join('\n')) : ''}</textarea>
          </div>
        </div>
        <div id="mcpHttpFields" class="${defTransport === 'http' ? '' : 'hidden'}">
          <div class="form-field">
            <label>${isEn ? 'Remote MCP URL (HTTPS)' : 'Uzak MCP Adresi (HTTPS)'}</label>
            <input id="mcpAddUrl" class="input-dark mono" value="${esc(p.url || '')}" placeholder="https://mcp.example.com/mcp" />
          </div>
          <div class="form-field">
            <label>🔐 ${isEn ? 'Bearer Token (optional, saved in DPAPI vault)' : 'Bearer Token (isteğe bağlı, DPAPI kasasında saklanır)'}</label>
            <input id="mcpAddAuthToken" type="password" class="input-dark mono" placeholder="sk-... / ghp_..." />
          </div>
        </div>
        <div class="form-field">
          <label>${isEn ? 'Description (optional)' : 'Açıklama (isteğe bağlı)'}</label>
          <input id="mcpAddDesc" class="input-dark" value="${esc(p.description || '')}" placeholder="${isEn ? 'What does this MCP provide?' : 'Ne işe yarar?'}" />
        </div>
        <label class="chip-toggle chip-compact" style="margin-top:6px;">
          <input type="checkbox" id="mcpAddReadOnly" checked />
          <span>${isEn ? 'Start Read-Only (Recommended · locks write/delete tools)' : 'Salt-Okunur Başlat (Önerilen · yazma/silme araçlarını kilitler)'}</span>
        </label>`,
        `<button type="button" class="btn btn-ghost" id="_mcpCancel">${isEn ? 'Cancel' : 'Vazgeç'}</button><button type="button" class="btn btn-primary" id="_mcpSave">${isEn ? 'Add' : 'Ekle'}</button>`
      );
      const trSel = $('mcpAddTransport');
      if (trSel) {
        trSel.onchange = () => {
          const isHttp = trSel.value === 'http';
          $('mcpStdioFields')?.classList.toggle('hidden', isHttp);
          $('mcpHttpFields')?.classList.toggle('hidden', !isHttp);
        };
      }
      $('mcpAddName')?.focus();
      if ($('_mcpCancel')) $('_mcpCancel').onclick = closeModal;
      const submitMcp = async () => {
        const name = ($('mcpAddName')?.value || '').trim();
        const transport = ($('mcpAddTransport')?.value || 'stdio').trim();
        const command = ($('mcpAddCmd')?.value || '').trim();
        const args = ($('mcpAddArgs')?.value || '').trim();
        const url = ($('mcpAddUrl')?.value || '').trim();
        const auth_token = ($('mcpAddAuthToken')?.value || '').trim();
        const description = ($('mcpAddDesc')?.value || '').trim();
        const read_only = Boolean($('mcpAddReadOnly')?.checked);
        const env_secrets = {};
        const rawEnv = ($('mcpAddEnvSecrets')?.value || '').trim();
        if (rawEnv) {
          rawEnv.split(/\r?\n/).forEach((ln) => {
            const idx = ln.indexOf('=');
            if (idx > 0) {
              const k = ln.slice(0, idx).trim();
              const v = ln.slice(idx + 1).trim();
              if (k && v) env_secrets[k] = v;
            }
          });
        }
        if (!name || (transport === 'stdio' && !command) || (transport === 'http' && !url)) {
          toast(isEn ? 'Server name and command/URL are required.' : 'Sunucu adı ve komut/URL zorunludur.', 'warn');
          return;
        }
        try {
          const res = await api('/api/mcp/servers', {
            method: 'POST',
            body: { name, transport, command, args, url, auth_token, env_secrets, description, read_only, enabled: true },
          });
          closeModal();
          state.mcpServers = res.servers || [];
          renderMcpServers();
          toast(`${isEn ? 'MCP server added:' : 'MCP sunucusu eklendi:'} ${name}`, 'ok');
        } catch (err) {
          toast(err.message, 'err', 6000);
        }
      };
      if ($('_mcpSave')) $('_mcpSave').onclick = submitMcp;
      ['mcpAddName', 'mcpAddCmd', 'mcpAddArgs', 'mcpAddUrl', 'mcpAddDesc'].forEach((fid) => {
        if ($(fid)) {
          $(fid).onkeydown = (e) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              submitMcp();
            }
          };
        }
      });
    }

    function renderMcpServers() {
      const grid = $('mcpServersGrid');
      const preRow = $('mcpPresetsRow');
      const pill = $('mcpServersCountPill');
      if (pill) pill.textContent = curLang() === 'en' ? `${state.mcpServers.length} Servers` : `${state.mcpServers.length} Sunucu`;
      if (preRow) {
        const isEnPr = curLang() === 'en';
        const presets = state.mcpPresets || [];
        preRow.innerHTML =
          `<button type="button" class="mcp-preset-btn" id="_btnGoogleOAuthWiz" title="${isEnPr ? 'Guided loopback OAuth setup for Gmail, Drive & Calendar (DPAPI)' : 'Gmail, Drive ve Takvim için tarayıcıdan rehberli OAuth kurulumu (DPAPI)'}">🔑 ${isEnPr ? 'Google OAuth Wizard' : 'Google OAuth Sihirbazı'}</button>` +
          presets
            .map(
              (pr) =>
                `<button type="button" class="mcp-preset-btn" data-mcp-preset="${esc(pr.id)}" title="${esc(pr.description || '')}">+ ${esc(pr.name)}</button>`
            )
            .join('');
        preRow.querySelectorAll('[data-mcp-preset]').forEach((b) => {
          b.onclick = () => {
            const pr = presets.find((x) => x.id === b.dataset.mcpPreset);
            if (pr) openAddMcpModal(pr);
          };
        });
        const goBtn = $('_btnGoogleOAuthWiz');
        if (goBtn) {
          goBtn.onclick = async () => {
            const st = await api('/api/oauth/google/status').catch(() => ({}));
            openModal(
              isEnPr ? '🔑 Google Workspace OAuth Wizard (Gmail / Drive / Calendar)' : '🔑 Google Workspace OAuth Sihirbazı (Gmail / Drive / Takvim)',
              `<div class="po-auto-wrap">
                 <div class="po-media-caps">
                   <span class="pill ${st.has_client ? 'ok' : ''}">Client ID/Secret: ${st.has_client ? (isEnPr ? 'Saved (DPAPI)' : 'Kasada Hazır') : (isEnPr ? 'Not set' : 'Tanımsız')}</span>
                   <span class="pill ${st.has_refresh_token ? 'ok' : ''}">Refresh Token: ${st.has_refresh_token ? (isEnPr ? 'Connected' : 'Bağlı') : (isEnPr ? 'Not connected' : 'Bağlı değil')}</span>
                 </div>
                 <p class="hint-text" style="margin:6px 0;">${isEnPr
                   ? 'Paste your Google Cloud Desktop OAuth credentials.json (or Client ID + Secret once). PolyOffice opens Google login in your browser, catches the local callback, and encrypts the token in Windows DPAPI.'
                   : 'Google Cloud Desktop OAuth <code>credentials.json</code> içeriğini (veya Client ID + Secret) bir kez yapıştır. PolyOffice tarayıcıda Google girişini açar, yerel dönüşü yakalar ve tokenı Windows DPAPI kasasına şifreli kaydeder.'}</p>
                 <textarea id="_goCredJson" class="input mono" rows="4" placeholder='{"installed":{"client_id":"...","client_secret":"..."}}'></textarea>
                 <div class="po-auto-grid" style="margin-top:6px;">
                   <input id="_goCid" class="input mono" placeholder="Client ID (opsiyonel)" />
                   <input id="_goCsec" type="password" class="input mono" placeholder="Client Secret (opsiyonel)" />
                 </div>
                 <div class="po-auto-form-actions" style="margin-top:8px;">
                   <button type="button" id="_goStartBtn" class="btn btn-primary">🌐 ${isEnPr ? 'Start Google Browser Sign-In' : 'Tarayıcıdan Google Girişini Başlat'}</button>
                 </div>
               </div>`,
              []
            );
            const sb = $('_goStartBtn');
            if (sb) {
              sb.onclick = async () => {
                sb.disabled = true;
                try {
                  const res = await api('/api/oauth/google/start', {
                    method: 'POST',
                    body: {
                      credentials_json: ($('_goCredJson')?.value || '').trim(),
                      client_id: ($('_goCid')?.value || '').trim(),
                      client_secret: ($('_goCsec')?.value || '').trim(),
                      services: ['gmail', 'gdrive', 'gcalendar'],
                    },
                  });
                  toast(res.status?.message || (isEnPr ? 'Browser OAuth opened!' : 'Tarayıcıda Google girişi açıldı!'), 'ok', 5000);
                } catch (err) {
                  toast(err.message, 'err');
                  sb.disabled = false;
                }
              };
            }
          };
        }
      }
      if (!grid) return;
      if (!state.mcpServers.length) {
        const isEnMcp = curLang() === 'en';
        grid.innerHTML = `
          <div class="empty-blueprint" style="grid-column:1/-1;">
            <div class="empty-icon">🔌</div>
            <div class="empty-title">${isEnMcp ? 'No MCP Plugin Servers Added Yet' : 'Henüz MCP Eklenti Sunucusu Eklenmedi'}</div>
            <div class="empty-desc">${isEnMcp ? 'Click a preset above or <strong>+ Add MCP Server</strong> to attach a local Python/Node stdio MCP server.' : 'Yukarıdaki hazır şablonlardan birine tıkla veya <strong>+ MCP Sunucusu Ekle</strong> ile kendi yerel Python/Node MCP sunucunu bağla.'}</div>
          </div>`;
        return;
      }
      grid.innerHTML = state.mcpServers
        .map((s) => {
          const tools = Array.isArray(s.tools) ? s.tools : [];
          const toolsHtml = tools.length
            ? `<div class="mcp-tools-chips">${tools
                .slice(0, 12)
                .map(
                  (tl) =>
                    `<span class="mcp-tool-chip ${tl.mutating ? 'is-mut' : ''}" title="${esc(tl.description || '')}">${tl.mutating ? '✎ ' : ''}${esc(tl.name)}</span>`
                )
                .join('')}${tools.length > 12 ? `<span class="muted-sm">+${tools.length - 12}</span>` : ''}</div>`
            : `<div class="muted-sm" style="margin-top:6px;">${s.last_error ? `⚠ ${esc(s.last_error)}` : 'Araçları görmek için "🔍 Araçları Tara"ya tıkla.'}</div>`;
          const isHttpSrv = (s.transport || 'stdio') === 'http';
          const cmdLine = isHttpSrv ? (s.url || '') : `${s.command} ${(s.args || []).join(' ')}`.trim();
          const secCount = Object.keys(s.env_secret_refs || {}).length + (s.auth_secret_ref ? 1 : 0);
          const secBadge = secCount ? `<span class="pill pill-emerald">🔐 ${secCount}</span>` : '';
          const trBadge = isHttpSrv ? `<span class="pill pill-sky">HTTP</span>` : '';
          return `
            <div class="agent-root-card">
              <div class="agent-root-head">
                <span class="agent-root-title">🔌 ${esc(s.name)}</span>
                <div style="display:inline-flex;gap:5px;flex-wrap:wrap;">
                  ${trBadge}
                  ${secBadge}
                  <span class="pill ${s.enabled ? 'pill-emerald' : 'pill-muted'}">${s.enabled ? 'AKTİF' : 'PASİF'}</span>
                  <span class="pill ${s.read_only ? 'pill-amber' : 'pill-sky'}">${s.read_only ? 'SALT-OKUNUR' : 'YAZMA AÇIK'}</span>
                </div>
              </div>
              <div class="agent-root-path mono">${esc(cmdLine)}</div>
              ${toolsHtml}
              <div class="agent-root-foot" style="margin-top:10px;">
                <button type="button" class="btn btn-sm btn-secondary" data-mcp-disc="${esc(s.id)}">🔍 Araçları Tara</button>
                <div style="display:inline-flex;gap:5px;flex-wrap:wrap;">
                  <button type="button" class="btn btn-sm btn-ghost" data-mcp-ro="${esc(s.id)}">${s.read_only ? 'Yazmaya Aç' : 'Salt-Okunur'}</button>
                  <button type="button" class="btn btn-sm btn-ghost" data-mcp-en="${esc(s.id)}">${s.enabled ? 'Kapat' : 'Aç'}</button>
                  <button type="button" class="btn btn-sm btn-danger" data-mcp-del="${esc(s.id)}">Sil</button>
                </div>
              </div>
            </div>`;
        })
        .join('');

      grid.querySelectorAll('[data-mcp-disc]').forEach((btn) => {
        btn.onclick = async () => {
          const sid = btn.dataset.mcpDisc;
          btn.disabled = true;
          btn.textContent = '⏳ Taranıyor…';
          try {
            const res = await api(`/api/mcp/servers/${encodeURIComponent(sid)}/discover`, { method: 'POST', body: {} });
            state.mcpServers = res.servers || [];
            renderMcpServers();
            toast(`${res.server?.name}: ${(res.server?.tools || []).length} araç keşfedildi.`, 'ok');
          } catch (err) {
            toast(err.message, 'err', 6500);
            await loadAgentScreen();
          }
        };
      });
      grid.querySelectorAll('[data-mcp-ro]').forEach((btn) => {
        btn.onclick = async () => {
          const s = state.mcpServers.find((x) => x.id === btn.dataset.mcpRo);
          if (!s) return;
          if (s.read_only) {
            const ok = await confirmModal(
              'MCP Sunucusu İçin Yazma İzni Ver',
              `<p><strong>${esc(s.name)}</strong> sunucusundaki yazma/değişiklik araçları Agent kullanımına açılsın mı?</p>`,
              'Yazmaya Aç',
              'btn-primary'
            );
            if (!ok) return;
          }
          const res = await api(`/api/mcp/servers/${encodeURIComponent(s.id)}/update`, {
            method: 'POST',
            body: { read_only: !s.read_only },
          });
          state.mcpServers = res.servers || [];
          renderMcpServers();
        };
      });
      grid.querySelectorAll('[data-mcp-en]').forEach((btn) => {
        btn.onclick = async () => {
          const s = state.mcpServers.find((x) => x.id === btn.dataset.mcpEn);
          if (!s) return;
          const res = await api(`/api/mcp/servers/${encodeURIComponent(s.id)}/update`, {
            method: 'POST',
            body: { enabled: !s.enabled },
          });
          state.mcpServers = res.servers || [];
          renderMcpServers();
        };
      });
      grid.querySelectorAll('[data-mcp-del]').forEach((btn) => {
        btn.onclick = async () => {
          const s = state.mcpServers.find((x) => x.id === btn.dataset.mcpDel);
          if (!s) return;
          const ok = await confirmModal('MCP Sunucusunu Sil', `<p><strong>${esc(s.name)}</strong> listeden kaldırılsın mı?</p>`, 'Sil', 'btn-danger');
          if (!ok) return;
          const res = await api(`/api/mcp/servers/${encodeURIComponent(s.id)}`, { method: 'DELETE' });
          state.mcpServers = res.servers || [];
          renderMcpServers();
        };
      });
    }

    function renderAgentRoots() {
      const grid = $('agentRootsGrid');
      if (!grid) return;
      if (!state.agentRoots.length) {
        grid.innerHTML = `
          <div class="empty-blueprint" style="grid-column:1/-1;">
            <div class="empty-icon">📁</div>
            <div class="empty-title">${curLang() === 'en' ? 'No External PC Folders Added Yet' : 'Henüz İzinli PC Klasörü Eklenmedi'}</div>
            <div class="empty-desc">${curLang() === 'en' ? 'Use <strong>📂 Browse</strong> above or enter a full folder path to grant Agent access to specific project directories.' : "Yukarıdan <strong>📂 Gözat</strong> ile veya tam klasör yolunu yazarak Agent'ın çalışabileceği proje klasörlerini ekle. Sadece buraya eklediğin klasörlere erişebilir."}</div>
          </div>`;
        return;
      }
      grid.innerHTML = state.agentRoots
        .map(
          (r) => `
          <div class="agent-root-card">
            <div class="agent-root-head">
              <span class="agent-root-title">📁 ${esc(r.label)}</span>
              <span class="pill ${r.read_only ? 'pill-amber' : 'pill-emerald'}">${r.read_only ? 'SALT-OKUNUR' : 'OKU + YAZ (Yedekli)'}</span>
            </div>
            <div class="agent-root-path mono">${esc(r.path)}</div>
            <div class="agent-root-foot">
              <span class="muted-sm">${r.exists ? '✓ Klasör erişilebilir' : '⚠ Klasör bulunamadı'}</span>
              <div style="display:inline-flex;gap:6px;">
                <button type="button" class="btn btn-sm btn-ghost" data-ar-toggle="${esc(r.id)}">${r.read_only ? 'Yazmaya Aç' : 'Salt-Okunur Yap'}</button>
                <button type="button" class="btn btn-sm btn-danger" data-ar-del="${esc(r.id)}">Kaldır</button>
              </div>
            </div>
          </div>`
        )
        .join('');

      grid.querySelectorAll('[data-ar-toggle]').forEach((btn) => {
        btn.onclick = async () => {
          const r = state.agentRoots.find((x) => x.id === btn.dataset.arToggle);
          if (!r) return;
          const willEnableWrite = Boolean(r.read_only);
          if (willEnableWrite) {
            const isEn = curLang() === 'en';
            const ok = await confirmModal(
              isEn ? 'Enable Write Access for Folder' : 'Klasör İçin Yazma İzni Ver',
              `<p style="margin:0 0 8px;">${isEn ? 'Grant the Universal Agent write permission (with automatic backups) for:' : 'Evrensel Agent’a bu klasörde yazma/düzenleme izni (otomatik yedekli) verilsin mi?'}</p>
               <div style="padding:8px 10px;border-radius:8px;background:var(--bg-void);border:1px solid var(--border-subtle);margin-bottom:6px;">
                 <strong>${esc(r.label)}</strong>
                 <div class="mono muted-sm" style="margin-top:3px;word-break:break-all;">${esc(r.path)}</div>
               </div>`,
              isEn ? 'Enable Write' : 'Yazmaya Aç',
              'btn-primary'
            );
            if (!ok) return;
          }
          await api(`/api/agent/roots/${encodeURIComponent(r.id)}/update`, {
            method: 'POST',
            body: { read_only: !r.read_only },
          });
          await loadAgentScreen();
          toast(`${r.label}: ${!r.read_only ? 'Salt-Okunur' : 'Oku+Yaz (Yedekli)'} yapıldı.`, 'ok');
        };
      });
      grid.querySelectorAll('[data-ar-del]').forEach((btn) => {
        btn.onclick = async () => {
          const r = state.agentRoots.find((x) => x.id === btn.dataset.arDel);
          if (!r) return;
          await api(`/api/agent/roots/${encodeURIComponent(r.id)}`, { method: 'DELETE' });
          await loadAgentScreen();
          toast(`İzin kaldırıldı: ${r.label}`, 'ok');
        };
      });
    }

    function formatColoredDiff(diffText) {
      return String(diffText || '(Değişiklik özeti yok)')
        .split('\n')
        .map((ln) => {
          let cls = 'diff-ctx';
          if (ln.startsWith('@@')) cls = 'diff-hunk';
          else if (ln.startsWith('+') && !ln.startsWith('+++')) cls = 'diff-add';
          else if (ln.startsWith('-') && !ln.startsWith('---')) cls = 'diff-del';
          return `<div class="${cls}">${esc(ln)}</div>`;
        })
        .join('');
    }

    function renderAgentBackups() {
      const list = $('agentBackupsList');
      if ($('agentBackupsCountPill')) {
        const activeCnt = state.agentBackups.filter((b) => !b.undone).length;
        $('agentBackupsCountPill').textContent = curLang() === 'en'
          ? `${activeCnt} Active / ${state.agentBackups.length} Total`
          : `${activeCnt} Aktif / ${state.agentBackups.length} Toplam`;
      }
      if (!list) return;
      if (!state.agentBackups.length) {
        list.innerHTML = `<div class="empty-inline">${curLang() === 'en' ? 'No PC files edited by Agent yet. Automatic Undo backups will appear here.' : 'Henüz Agent tarafından düzenlenmiş PC dosyası yok. Her düzenlemede otomatik yedek burada listelenir.'}</div>`;
        return;
      }
      list.innerHTML = state.agentBackups
        .map(
          (b) => `
          <div class="agent-backup-card ${b.undone ? 'is-undone' : ''}">
            <div class="agent-backup-top">
              <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
                <span class="pill ${b.undone ? 'pill-muted' : 'pill-emerald'}">${esc(b.op)}</span>
                <strong class="mono" style="font-size:12px;word-break:break-all;">${esc(b.path)}</strong>
                <span class="muted-sm">· ${esc(b.model || 'Agent')} · ${fmtTime(b.created_at)}</span>
              </div>
              <button type="button" class="btn btn-sm ${b.undone ? 'btn-ghost' : 'btn-secondary'}" data-sbak-undo="${esc(b.id)}" ${b.undone ? 'disabled' : ''}>${b.undone ? '✓ Geri Alındı' : '↶ Geri Al (Undo)'}</button>
            </div>
            ${b.diff_text ? `<details><summary class="muted-sm" style="cursor:pointer;font-weight:600;">Diff Görüntüle</summary><div class="agent-diff-pre mono">${formatColoredDiff(b.diff_text)}</div></details>` : ''}
          </div>`
        )
        .join('');

      list.querySelectorAll('[data-sbak-undo]').forEach((btn) => {
        btn.onclick = () => undoAgentBackup(btn.dataset.sbakUndo);
      });
    }

    function renderAgentAudit() {
      const wrap = $('agentAuditTable');
      if (!wrap) return;
      if (!state.agentAudit.length) {
        wrap.innerHTML = `<div class="empty-inline">${curLang() === 'en' ? 'No audit log entries yet.' : 'Henüz denetim kaydı yok.'}</div>`;
        return;
      }
      wrap.innerHTML = `
        <table class="data-table">
          <thead><tr><th>Saat</th><th>Araç</th><th>Durum</th><th>Hedef Yol</th><th>Detay</th><th>Model</th></tr></thead>
          <tbody>
            ${state.agentAudit
              .slice(0, 50)
              .map(
                (a) => `
                <tr>
                  <td class="mono" style="white-space:nowrap;">${fmtTime(a.created_at)}</td>
                  <td class="mono" style="white-space:nowrap;">${esc(a.tool)}</td>
                  <td><span class="pill ${a.status === 'ok' ? 'pill-emerald' : 'pill-red'}">${a.status === 'ok' ? 'OK' : 'ENGELLENDİ'}</span></td>
                  <td class="mono" style="max-width:300px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${esc(a.target_path)}">${esc(a.target_path)}</td>
                  <td>${esc(a.detail)}</td>
                  <td class="mono">${esc(a.model || '—')}</td>
                </tr>`
              )
              .join('')}
          </tbody>
        </table>`;
    }

    return {
      getScopedAgentRootIds,
      updateAgentCounters,
      openAgentRootScopeModal,
      openPendingRestoreReviewModal,
      openExportProfileModal,
      uploadAndRestoreProfileBackup,
      undoAgentBackup,
      loadAgentScreen,
      openAddMcpModal,
      renderMcpServers,
      renderAgentRoots,
      renderAgentBackups,
      renderAgentAudit,
    };
  }

  window.PolyOfficeModules = window.PolyOfficeModules || {};
  window.PolyOfficeModules.createAgentView = createAgentView;
})();

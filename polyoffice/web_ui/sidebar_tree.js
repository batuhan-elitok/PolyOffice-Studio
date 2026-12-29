/* PolyOffice Studio — Codex-Style Nested Folder Tree, Drag-and-Drop & Folder Lifecycle (v2.32.0)
 * Extracted from app.js for modularity:
 * - Recursive nested folder tree with Global everyday folder
 * - HTML5 Drag-and-Drop: move chats across folders, nest folders inside folders, promote to root
 * - Full Folder Management: Create, Move, Rename, and Safe Delete (preserving 2nd Brain & PC files)
 */
(function () {
  'use strict';

  function createSidebarTree(ctx) {
    const {
      $,
      esc,
      t,
      curLang,
      state,
      api,
      toast,
      openModal,
      closeModal,
      confirmModal,
      loadBootstrap,
      renderDraft,
      renderWorkspaceEditor,
      renderPendingAttachments,
      selectChat,
      createNewChat,
      openRenameChatModal,
      closeMobileDrawers,
      setView,
    } = ctx;

    let activeDrag = null; // { kind: 'chat', chatId, fromFolder } | { kind: 'folder', folderName }

    function isFolderDescendant(ancestor, candidate) {
      let cur = candidate;
      const seen = new Set();
      while (cur && !seen.has(cur)) {
        if (cur === ancestor) return true;
        seen.add(cur);
        cur = state.projectParents?.[cur] || '';
      }
      return false;
    }

    async function switchProjectFolder(targetProj, { preferredChatId = null, createChat = false, initialMode = null } = {}) {
      if (!targetProj) return false;
      if (targetProj !== state.project && state.openFile?.dirty) {
        const ok = await confirmModal(
          'Kaydedilmemiş Değişiklikler',
          `<p><strong>${esc(state.openFile.path)}</strong> dosyasında kaydedilmemiş değişiklikler var. Klasör değiştirilsin mi?</p>`,
          'Kaydetmeden Değiştir',
          'btn-danger'
        );
        if (!ok) {
          if ($('projectSelect')) $('projectSelect').value = state.project;
          return false;
        }
      }
      state.draft = null;
      state.openFile = null;
      state.currentJobId = null;
      state.activeChatId = preferredChatId || null;
      state.activeChat = null;
      state.pendingAttachments = [];
      // Clear stale Advisor state immediately on top-level folder switch so another project's Advisor never lingers
      state.observerAdvisors = [];
      state.observerThreads = [];
      state.observerMessages = [];
      state.activeObserverAdvisorId = '';
      state.activeObserverThreadId = '';
      state.collapsedFolders[targetProj] = false;
      renderPendingAttachments();
      await loadBootstrap(targetProj);
      renderDraft();
      renderWorkspaceEditor();
      if (createChat) {
        await createNewChat(initialMode, targetProj);
      } else if (preferredChatId && state.activeChatId !== preferredChatId) {
        await selectChat(preferredChatId, { silent: false });
      }
      return true;
    }

    async function loadChats(preferredId = null) {
      if (!state.project) return;
      try {
        const res = await api(`/api/chats?all=1&project=${encodeURIComponent(state.project)}`);
        if (res.project_chats && typeof res.project_chats === 'object') {
          state.projectChats = res.project_chats;
          state.chats = res.project_chats[state.project] || [];
        } else {
          state.chats = res.chats || [];
          state.projectChats[state.project] = state.chats;
        }
      } catch {
        const res = await api(`/api/chats?project=${encodeURIComponent(state.project)}`);
        state.chats = res.chats || [];
        state.projectChats[state.project] = state.chats;
      }
      renderChatList();
      if (preferredId && state.chats.some((c) => c.id === preferredId)) {
        state.activeChatId = preferredId;
      } else if (!state.activeChatId || !state.chats.some((c) => c.id === state.activeChatId)) {
        if (state.chats[0]) await selectChat(state.chats[0].id, { silent: true });
      }
    }

    function openCreateFolderModal(defaultParent = '') {
      const isEn = curLang() === 'en';
      const globalName = state.globalProjectName || 'Global';
      const allProjs = (state.bootstrap?.projects || []).map((p) => p.name).filter((n) => n && n !== globalName);
      const parentOpts = [
        `<option value="">${isEn ? '(Top Level / Root)' : '(Ana Dizin / Kök)'}</option>`,
        ...allProjs.map((p) => `<option value="${esc(p)}" ${p === defaultParent ? 'selected' : ''}>📁 ${esc(p)}</option>`),
      ].join('');

      openModal(
        defaultParent
          ? (isEn ? `Create Subfolder inside ${defaultParent}` : `${defaultParent} İçine Alt Klasör Oluştur`)
          : (isEn ? 'Create New Folder' : 'Yeni Klasör Oluştur'),
        `<div class="form-field">
           <label>${isEn ? 'Folder / Project Name' : 'Klasör / Proje Adı'}</label>
           <input id="npName" class="input-dark" placeholder="${isEn ? 'Folder name' : 'Klasör adı'}" />
         </div>
         <div class="form-field" style="margin-top:10px;">
           <label>${isEn ? 'Parent Folder (Optional — Nested Folders)' : 'Üst Klasör (Opsiyonel — İç İçe Klasör)'}</label>
           <select id="npParent" class="input-dark">${parentOpts}</select>
         </div>
         <div class="form-field" style="margin-top:10px;">
           <label>${isEn ? 'Link Real PC Folder (Optional)' : 'Gerçek PC Klasörü Bağla (Opsiyonel)'}</label>
           <div style="display:flex;gap:6px;">
             <input id="npLinkedPath" class="input-dark" style="flex:1;" placeholder="${isEn ? 'Local folder path (optional)' : 'Yerel klasör yolu (isteğe bağlı)'}" />
             <button type="button" class="btn btn-ghost btn-sm" id="_npPickFolder">📂 ${isEn ? 'Browse' : 'Seç'}</button>
           </div>
           <div class="muted" style="font-size:11px;margin-top:4px;">${isEn ? 'When linked, Files, Agent, Team & Advisor work directly on your real codebase with automatic Undo backups.' : 'Bağlandığında Dosyalar, Agent, Ekip ve Danışman doğrudan gerçek kod klasöründe otomatik Geri Al yedeğiyle çalışır.'}</div>
         </div>`,
        `<button class="btn btn-ghost" id="_npCancel">${isEn ? 'Cancel' : 'Vazgeç'}</button><button class="btn btn-primary" id="_npSave">${isEn ? 'Create' : 'Oluştur'}</button>`
      );
      $('npName').focus();
      $('_npCancel').onclick = closeModal;
      if ($('_npPickFolder')) {
        $('_npPickFolder').onclick = async () => {
          try {
            const p = await api('/api/agent/pick-folder', { method: 'POST', body: {} });
            if (p.path && $('npLinkedPath')) {
              $('npLinkedPath').value = p.path;
              if ($('npName') && !$('npName').value.trim()) {
                const segs = p.path.replace(/[/\\]+$/, '').split(/[/\\]/);
                $('npName').value = segs[segs.length - 1] || '';
              }
            }
          } catch (err) {
            toast(err.message, 'err');
          }
        };
      }
      const submitNewProject = async () => {
        const name = $('npName').value.trim();
        if (!name) return;
        const parent = ($('npParent')?.value || '').trim();
        const linked_path = ($('npLinkedPath')?.value || '').trim();
        try {
          await api('/api/projects', { method: 'POST', body: { name, parent, linked_path } });
          closeModal();
          state.draft = null;
          if (parent) state.collapsedFolders[parent] = false;
          state.collapsedFolders[name] = false;
          await loadBootstrap(name);
          renderDraft();
          toast(
            parent
              ? `${name} alt klasörü (${parent} altında) oluşturuldu.`
              : linked_path
                ? `${name} klasörü oluşturuldu ve PC klasörüne bağlandı.`
                : `Klasör oluşturuldu: ${name}`,
            'ok'
          );
        } catch (err) {
          toast(err.message, 'err');
        }
      };
      $('_npSave').onclick = submitNewProject;
      $('npName').onkeydown = (e) => {
        if (e.key === 'Enter') {
          e.preventDefault();
          submitNewProject();
        }
      };
    }

    function openMoveFolderModal(folderName) {
      const isEn = curLang() === 'en';
      const globalName = state.globalProjectName || 'Global';
      if (!folderName || folderName === globalName) return;
      const curParent = state.projectParents?.[folderName] || '';
      const candidates = (state.bootstrap?.projects || [])
        .map((p) => p.name)
        .filter((n) => n && n !== globalName && n !== folderName && !isFolderDescendant(folderName, n));
      const opts = [
        `<option value="" ${!curParent ? 'selected' : ''}>${isEn ? '(Top Level / Root)' : '(Ana Dizin / Kök)'}</option>`,
        ...candidates.map((c) => `<option value="${esc(c)}" ${c === curParent ? 'selected' : ''}>📁 ${esc(c)}</option>`),
      ].join('');
      openModal(
        isEn ? `Move Folder — ${folderName}` : `Klasörü Taşı — ${folderName}`,
        `<div class="form-field">
           <label>${isEn ? 'Parent Folder' : 'Hedef Üst Klasör'}</label>
           <select id="mvParentSel" class="input-dark">${opts}</select>
         </div>`,
        `<button class="btn btn-ghost" id="_mvCancel">${isEn ? 'Cancel' : 'Vazgeç'}</button><button class="btn btn-primary" id="_mvSave">${isEn ? 'Move' : 'Taşı'}</button>`
      );
      $('_mvCancel').onclick = closeModal;
      $('_mvSave').onclick = async () => {
        const targetParent = ($('mvParentSel')?.value || '').trim();
        await moveFolderToParent(folderName, targetParent);
        closeModal();
      };
    }

    async function moveFolderToParent(folderName, targetParent) {
      const globalName = state.globalProjectName || 'Global';
      if (!folderName || folderName === globalName || folderName === targetParent) return;
      if (targetParent && (targetParent === globalName || isFolderDescendant(folderName, targetParent))) {
        toast('Döngüsel veya geçersiz klasör taşıması engellendi.', 'err');
        return;
      }
      try {
        const res = await api('/api/projects/move', { method: 'POST', body: { project: folderName, parent: targetParent || '' } });
        state.projectParents = res.project_parents || {};
        if (targetParent) state.collapsedFolders[targetParent] = false;
        renderChatList();
        toast(targetParent ? `${folderName} → ${targetParent} altına taşındı.` : `${folderName} ana dizine taşındı.`, 'ok');
      } catch (err) {
        toast(err.message, 'err');
      }
    }

    async function moveChatToFolder(chatId, fromFolder, toFolder) {
      if (!chatId || !toFolder || fromFolder === toFolder) return;
      try {
        const res = await api(`/api/chats/${encodeURIComponent(chatId)}/move`, {
          method: 'POST',
          body: { from_project: fromFolder || '', to_project: toFolder },
        });
        if (res.project_chats && typeof res.project_chats === 'object') {
          state.projectChats = res.project_chats;
        }
        state.collapsedFolders[toFolder] = false;
        if (chatId === state.activeChatId && toFolder !== state.project) {
          await switchProjectFolder(toFolder, { preferredChatId: chatId });
        } else {
          state.chats = state.projectChats[state.project] || [];
          renderChatList();
        }
        toast(`Sohbet "${toFolder}" klasörüne taşındı.`, 'ok');
      } catch (err) {
        toast(err.message, 'err');
      }
    }

    function openRenameFolderModal(folderName) {
      const isEn = curLang() === 'en';
      const globalName = state.globalProjectName || 'Global';
      if (!folderName || folderName === globalName) return;
      openModal(
        isEn ? `Rename Folder — ${folderName}` : `Klasörü Yeniden Adlandır — ${folderName}`,
        `<div class="form-field">
           <label>${isEn ? 'New Folder Name' : 'Yeni Klasör Adı'}</label>
           <input id="rfName" class="input-dark" value="${esc(folderName)}" maxlength="80" />
           <div class="muted-sm" style="margin-top:6px;">${isEn ? 'All chats, sub-folders, linked PC path, and project 2nd Brain notes are preserved.' : 'Tüm sohbetler, alt klasörler, bağlı PC klasörü ve proje 2. Beyin notları korunarak taşınır.'}</div>
         </div>`,
        `<button class="btn btn-ghost" id="_rfCancel">${isEn ? 'Cancel' : 'Vazgeç'}</button><button class="btn btn-primary" id="_rfSave">${isEn ? 'Rename' : 'Kaydet'}</button>`
      );
      const inp = $('rfName');
      if (inp) {
        inp.focus();
        inp.select();
      }
      $('_rfCancel').onclick = closeModal;
      const submitRename = async () => {
        const nextName = ($('rfName')?.value || '').trim();
        if (!nextName || nextName === folderName) {
          closeModal();
          return;
        }
        try {
          const res = await api('/api/projects/rename', {
            method: 'POST',
            body: { old_name: folderName, new_name: nextName },
          });
          closeModal();
          if (state.collapsedFolders[folderName] !== undefined) {
            state.collapsedFolders[nextName] = state.collapsedFolders[folderName];
            delete state.collapsedFolders[folderName];
          }
          const targetReload = state.project === folderName ? nextName : state.project;
          await loadBootstrap(targetReload);
          renderDraft();
          toast(isEn ? `Folder renamed to "${nextName}".` : `Klasör "${nextName}" olarak yeniden adlandırıldı.`, 'ok');
        } catch (err) {
          toast(err.message, 'err');
        }
      };
      $('_rfSave').onclick = submitRename;
      if (inp) {
        inp.onkeydown = (e) => {
          if (e.key === 'Enter') {
            e.preventDefault();
            submitRename();
          }
        };
      }
    }

    async function openDeleteFolderModal(folderName) {
      const isEn = curLang() === 'en';
      const globalName = state.globalProjectName || 'Global';
      if (!folderName || folderName === globalName) return;
      const fChats = Array.isArray(state.projectChats?.[folderName]) ? state.projectChats[folderName].length : 0;
      const linkedPath = state.projectLinks?.[folderName] || '';
      const ok = await confirmModal(
        isEn ? `Delete Folder — ${folderName}` : `Klasörü Sil — ${folderName}`,
        `<p><strong>${esc(folderName)}</strong> klasörü ve içindeki <strong>${fChats}</strong> sohbet silinsin mi?</p>
         <p class="muted-sm">${
           linkedPath
             ? `Bağlı PC klasöründeki (${esc(linkedPath)}) gerçek dosyalarına KESİNLİKLE dokunulmaz, yalnızca bağlantı kaldırılır. `
             : ''
         }Alt klasörler üst dizine taşınır ve <strong>2. Beyin</strong> notların korunur.</p>`,
        isEn ? 'Delete Folder' : 'Klasörü Sil',
        'btn-danger'
      );
      if (!ok) return;
      try {
        const res = await api('/api/projects/delete', { method: 'POST', body: { name: folderName } });
        delete state.collapsedFolders[folderName];
        const nextProj = state.project === folderName ? (res.active_project || globalName) : state.project;
        state.draft = null;
        state.activeChatId = null;
        await loadBootstrap(nextProj);
        renderDraft();
        toast(isEn ? `Folder "${folderName}" deleted.` : `"${folderName}" klasörü silindi.`, 'ok');
      } catch (err) {
        toast(err.message, 'err');
      }
    }

    function renderChatList() {
      const list = $('chatList');
      if (!list) return;
      const isEn = curLang() === 'en';
      const isLan = Boolean(state.remote?.client_is_remote);
      const globalName = state.globalProjectName || 'Global';
      const rawProjs = Array.isArray(state.bootstrap?.projects) ? state.bootstrap.projects.map((p) => p.name).filter(Boolean) : [];
      const folderSet = new Set(rawProjs);
      if (state.project) folderSet.add(state.project);
      Object.keys(state.projectChats || {}).forEach((k) => {
        if (k) folderSet.add(k);
      });

      if (!folderSet.size) {
        list.innerHTML = `<div class="muted-sm" style="padding:12px;">${esc(t('sb.no_chats'))}</div>`;
        return;
      }

      const parentsMap = state.projectParents && typeof state.projectParents === 'object' ? state.projectParents : {};
      const childrenByParent = {};
      const roots = [];
      for (const fname of folderSet) {
        const p = fname !== globalName ? parentsMap[fname] : '';
        if (p && p !== fname && folderSet.has(p)) {
          if (!childrenByParent[p]) childrenByParent[p] = [];
          childrenByParent[p].push(fname);
        } else {
          roots.push(fname);
        }
      }
      const sortNames = (arr) =>
        arr.sort((a, b) => {
          if (a === globalName) return -1;
          if (b === globalName) return 1;
          return a.localeCompare(b, 'tr');
        });
      sortNames(roots);
      Object.values(childrenByParent).forEach(sortNames);

      const globeSvg = `<svg class="sb-f-ico" viewBox="0 0 16 16" fill="none" aria-hidden="true"><circle cx="8" cy="8" r="6" stroke="currentColor" stroke-width="1.3"/><path d="M2.4 8h11.2M8 2c1.7 1.7 2.5 3.7 2.5 6S9.7 12.3 8 14C6.3 12.3 5.5 10.3 5.5 8S6.3 3.7 8 2z" stroke="currentColor" stroke-width="1.2"/></svg>`;
      const folderSvg = `<svg class="sb-f-ico" viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M2 4.6A1.6 1.6 0 013.6 3h2.8l1.4 1.5h4.6A1.6 1.6 0 0114 6.1v5.3A1.6 1.6 0 0112.4 13H3.6A1.6 1.6 0 012 11.4V4.6z" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/></svg>`;
      const chevSvg = `<svg class="sb-f-chev" viewBox="0 0 12 12" fill="none" aria-hidden="true"><path d="M3 4.5L6 7.5L9 4.5" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>`;

      const renderFolderBranch = (fname, depth = 0, visited = new Set()) => {
        if (visited.has(fname)) return '';
        const nextVisited = new Set(visited);
        nextVisited.add(fname);
        const isGlobal = fname === globalName;
        const isCurrentFolder = fname === state.project;
        const folderChats = Array.isArray(state.projectChats?.[fname])
          ? state.projectChats[fname]
          : (isCurrentFolder ? state.chats : []);
        const childFolders = childrenByParent[fname] || [];
        const linkedPath = !isGlobal && state.projectLinks ? String(state.projectLinks[fname] || '').trim() : '';
        const collapsed = Boolean(state.collapsedFolders[fname]);
        const folderTitle = isGlobal
          ? (isEn ? 'Global — Everyday & general chats' : 'Global — Gündelik ve genel sohbetler')
          : linkedPath
            ? `${fname} · ${linkedPath}`
            : fname;

        const subFoldersHtml = collapsed
          ? ''
          : childFolders.map((cf) => renderFolderBranch(cf, depth + 1, nextVisited)).join('');

        const chatsHtml = collapsed
          ? ''
          : folderChats.length
            ? folderChats
                .map((c) => {
                  const isActive = isCurrentFolder && c.id === state.activeChatId;
                  const dotCls = c.mode === 'chat' ? 'dot-chat' : c.mode === 'agent' ? 'dot-agent' : 'dot-team';
                  const modeTxt = c.mode === 'chat' ? t('mode.chat') : c.mode === 'agent' ? t('mode.agent') : t('mode.team');
                  const tip = `${c.title} · ${modeTxt} · ${t('sb.msgs_n', { n: c.message_count || 0 })}`;
                  return `
                    <div class="sb-chat-row ${isActive ? 'active' : ''}" draggable="${isLan ? 'false' : 'true'}" data-cid="${esc(c.id)}" data-folder="${esc(fname)}" title="${esc(tip)}">
                      <span class="sb-chat-dot ${dotCls}"></span>
                      <span class="sb-chat-title">${c.pinned ? '📌 ' : ''}${esc(c.title)}</span>
                      <span class="sb-chat-actions">
                        <button type="button" class="sb-micro-btn" data-cact="rename" data-cid="${esc(c.id)}" data-folder="${esc(fname)}" title="${isEn ? 'Rename' : 'Yeniden Adlandır'}">✎</button>
                        <button type="button" class="sb-micro-btn is-del" data-cact="delete" data-cid="${esc(c.id)}" data-folder="${esc(fname)}" title="${isEn ? 'Delete Chat' : 'Sohbeti Sil'}">✕</button>
                      </span>
                    </div>`;
                })
                .join('')
            : childFolders.length
              ? ''
              : `<button type="button" class="sb-empty-start" data-fact="new-chat" data-folder="${esc(fname)}">${isGlobal ? (isEn ? '+ Start everyday chat' : '+ Gündelik sohbet başlat') : (isEn ? '+ Start first chat' : '+ İlk sohbeti başlat')}</button>`;

        const totalCount = folderChats.length + childFolders.length;
        return `
          <div class="sb-folder ${isCurrentFolder ? 'is-active' : ''} ${isGlobal ? 'is-global' : ''} ${depth > 0 ? 'is-subfolder' : ''} ${collapsed ? 'is-collapsed' : ''}" data-folder="${esc(fname)}" data-depth="${depth}">
            <div class="sb-folder-row" draggable="${(!isGlobal && !isLan) ? 'true' : 'false'}" data-ftoggle="${esc(fname)}" data-folder="${esc(fname)}" title="${esc(folderTitle)}">
              ${chevSvg}
              ${isGlobal ? globeSvg : folderSvg}
              <span class="sb-folder-name">${esc(fname)}</span>
              ${linkedPath ? `<span class="sb-folder-linked-dot" title="${esc(linkedPath)}"></span>` : ''}
              <span class="sb-folder-count">${totalCount}</span>
              <span class="sb-folder-actions">
                ${!isGlobal && !isLan ? `<button type="button" class="sb-micro-btn" data-fact="new-subfolder" data-folder="${esc(fname)}" title="${isEn ? `New subfolder in ${esc(fname)}` : `${esc(fname)} içine alt klasör`}">📁</button>` : ''}
                ${!isGlobal && !isLan ? `<button type="button" class="sb-micro-btn" data-fact="link-folder" data-folder="${esc(fname)}" title="${isEn ? 'Link PC Folder' : 'PC Klasörü Bağla'}">🔗</button>` : ''}
                <button type="button" class="sb-micro-btn" data-fact="new-chat" data-folder="${esc(fname)}" title="${isEn ? `New chat in ${esc(fname)}` : `${esc(fname)} içinde yeni sohbet`}">+</button>
              </span>
            </div>
            <div class="sb-folder-chats">${subFoldersHtml}${chatsHtml}</div>
          </div>`;
      };

      const rootDropHtml = !isLan
        ? `<div id="sbRootDropzone" class="sb-root-dropzone hidden">${isEn ? '⬆ Drop here to move folder to Top Level' : '⬆ Ana dizine (kök) taşımak için buraya bırak'}</div>`
        : '';

      list.innerHTML = rootDropHtml + roots.map((r) => renderFolderBranch(r, 0)).join('');

      const clearDragClasses = () => {
        activeDrag = null;
        list.querySelectorAll('.is-dragging, .is-drop-target').forEach((el) => {
          el.classList.remove('is-dragging', 'is-drop-target');
        });
        const rz = $('sbRootDropzone');
        if (rz) rz.classList.add('hidden');
      };

      // Drag-and-drop: Chat rows
      if (!isLan) {
        list.querySelectorAll('.sb-chat-row[draggable="true"]').forEach((el) => {
          el.addEventListener('dragstart', (ev) => {
            const cid = el.dataset.cid || '';
            const fromFolder = el.dataset.folder || '';
            activeDrag = { kind: 'chat', chatId: cid, fromFolder };
            el.classList.add('is-dragging');
            try {
              ev.dataTransfer.effectAllowed = 'move';
              ev.dataTransfer.setData('application/x-po-drag', JSON.stringify(activeDrag));
              ev.dataTransfer.setData('text/plain', cid);
            } catch (_e) { if (window.poDiag) window.poDiag('sidebar_tree', _e); }
          });
          el.addEventListener('dragend', clearDragClasses);
        });

        // Drag-and-drop: Folder rows (both draggable source for non-Global folders AND drop target for chats & folders)
        list.querySelectorAll('.sb-folder-row').forEach((row) => {
          const fname = row.dataset.folder || '';
          const isGlobal = fname === globalName;
          if (!isGlobal) {
            row.addEventListener('dragstart', (ev) => {
              activeDrag = { kind: 'folder', folderName: fname };
              row.classList.add('is-dragging');
              const rz = $('sbRootDropzone');
              if (rz && state.projectParents?.[fname]) rz.classList.remove('hidden');
              try {
                ev.dataTransfer.effectAllowed = 'move';
                ev.dataTransfer.setData('application/x-po-drag', JSON.stringify(activeDrag));
                ev.dataTransfer.setData('text/plain', fname);
              } catch (_e) { if (window.poDiag) window.poDiag('sidebar_tree', _e); }
            });
            row.addEventListener('dragend', clearDragClasses);
          }

          const parseDrag = (ev) => {
            if (activeDrag) return activeDrag;
            try {
              const raw = ev.dataTransfer?.getData('application/x-po-drag');
              if (raw) return JSON.parse(raw);
            } catch (_e) { if (window.poDiag) window.poDiag('sidebar_tree', _e); }
            return null;
          };

          const canAccept = (drag) => {
            if (!drag || !fname) return false;
            if (drag.kind === 'chat') return drag.fromFolder !== fname;
            if (drag.kind === 'folder') {
              return !isGlobal && drag.folderName !== fname && !isFolderDescendant(drag.folderName, fname);
            }
            return false;
          };

          row.addEventListener('dragover', (ev) => {
            const drag = parseDrag(ev);
            if (!canAccept(drag)) return;
            ev.preventDefault();
            try { ev.dataTransfer.dropEffect = 'move'; } catch (_e) { if (window.poDiag) window.poDiag('sidebar_tree', _e); }
            row.classList.add('is-drop-target');
          });
          row.addEventListener('dragleave', () => {
            row.classList.remove('is-drop-target');
          });
          row.addEventListener('drop', async (ev) => {
            ev.preventDefault();
            row.classList.remove('is-drop-target');
            const drag = parseDrag(ev);
            clearDragClasses();
            if (!canAccept(drag)) return;
            if (drag.kind === 'chat') {
              await moveChatToFolder(drag.chatId, drag.fromFolder, fname);
            } else if (drag.kind === 'folder') {
              await moveFolderToParent(drag.folderName, fname);
            }
          });
        });

        // Root dropzone to un-nest a subfolder back to top level
        const rootZone = $('sbRootDropzone');
        if (rootZone) {
          rootZone.addEventListener('dragover', (ev) => {
            if (activeDrag?.kind !== 'folder') return;
            ev.preventDefault();
            rootZone.classList.add('is-drop-target');
          });
          rootZone.addEventListener('dragleave', () => rootZone.classList.remove('is-drop-target'));
          rootZone.addEventListener('drop', async (ev) => {
            ev.preventDefault();
            const drag = activeDrag;
            clearDragClasses();
            if (drag?.kind === 'folder') {
              await moveFolderToParent(drag.folderName, '');
            }
          });
        }
      }

      list.querySelectorAll('[data-ftoggle]').forEach((row) => {
        row.onclick = () => {
          const fname = row.dataset.ftoggle;
          state.collapsedFolders[fname] = !state.collapsedFolders[fname];
          renderChatList();
        };
      });

      list.querySelectorAll('[data-fact="new-chat"]').forEach((btn) => {
        btn.onclick = async (e) => {
          e.stopPropagation();
          const fname = btn.dataset.folder;
          const defMode = fname === globalName ? 'chat' : null;
          await createNewChat(defMode, fname);
        };
      });

      list.querySelectorAll('[data-fact="new-subfolder"]').forEach((btn) => {
        btn.onclick = (e) => {
          e.stopPropagation();
          openCreateFolderModal(btn.dataset.folder || '');
        };
      });

      list.querySelectorAll('[data-fact="link-folder"]').forEach((btn) => {
        btn.onclick = async (e) => {
          e.stopPropagation();
          const fname = btn.dataset.folder;
          if (fname && fname !== state.project) {
            const ok = await switchProjectFolder(fname);
            if (!ok) return;
          }
          $('btnLinkProjectFolder')?.click();
        };
      });

      list.querySelectorAll('.sb-chat-row').forEach((el) => {
        el.onclick = async () => {
          const cid = el.dataset.cid;
          const fname = el.dataset.folder;
          if (fname && fname !== state.project) {
            await switchProjectFolder(fname, { preferredChatId: cid });
            closeMobileDrawers();
            setView('planner');
            return;
          }
          await selectChat(cid);
        };
      });

      list.querySelectorAll('[data-cact="rename"]').forEach((btn) => {
        btn.onclick = (e) => {
          e.stopPropagation();
          const fname = btn.dataset.folder || state.project;
          const pool = state.projectChats?.[fname] || state.chats;
          const ch = pool.find((x) => x.id === btn.dataset.cid);
          if (ch) openRenameChatModal(ch, fname);
        };
      });

      list.querySelectorAll('[data-cact="delete"]').forEach((btn) => {
        btn.onclick = async (e) => {
          e.stopPropagation();
          const fname = btn.dataset.folder || state.project;
          const pool = state.projectChats?.[fname] || state.chats;
          const ch = pool.find((x) => x.id === btn.dataset.cid);
          if (!ch) return;
          const ok = await confirmModal(
            'Sohbeti Sil',
            `<p><strong>${esc(ch.title)}</strong> sohbeti ve mesajları silinsin mi?</p><p class="muted-sm">Not: <strong>2. Beyin ve Ortak Hafıza</strong> kayıtları silinmez ve korunur.</p>`,
            'Sil',
            'btn-danger'
          );
          if (!ok) return;
          try {
            const res = await api(`/api/chats/${encodeURIComponent(ch.id)}?project=${encodeURIComponent(fname)}`, { method: 'DELETE' });
            state.projectChats[fname] = res.chats || [];
            if (fname === state.project) {
              state.chats = res.chats || [];
              if (state.activeChatId === ch.id && state.chats[0]) {
                await selectChat(state.chats[0].id, { silent: true });
              }
            }
            renderChatList();
            toast('Sohbet silindi (ortak hafıza korundu).', 'ok');
          } catch (err) {
            toast(err.message, 'err');
          }
        };
      });
    }

    return {
      switchProjectFolder,
      loadChats,
      openCreateFolderModal,
      openMoveFolderModal,
      openRenameFolderModal,
      openDeleteFolderModal,
      moveFolderToParent,
      moveChatToFolder,
      renderChatList,
    };
  }

  window.POSidebarTree = {
    create: createSidebarTree,
  };
})();

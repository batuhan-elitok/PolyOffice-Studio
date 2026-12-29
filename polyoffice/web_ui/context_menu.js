/* PolyOffice Studio — Native Region-Aware Right-Click Context Menu Module (v2.32.0)
 * Extracted from app.js for modularity:
 * - Distinct contextual menus for inputs, chat items, folders (including Rename & Delete),
 *   sidebar space, architecture nodes/tasks/canvas, messages, chat stage, topbar & views.
 */
(function () {
  'use strict';

  function createContextMenu(ctx) {
    const {
      $,
      esc,
      curLang,
      state,
      api,
      toast,
      copyPlainText,
      switchProjectFolder,
      selectChat,
      createNewChat,
      loadChats,
      renderChatList,
      openRenameChatModal,
      openCreateFolderModal,
      openMoveFolderModal,
      openRenameFolderModal,
      openDeleteFolderModal,
      openEditTaskDrawer,
      removeDraftTask,
      openEditMemberDrawer,
      openModelPicker,
      addDraftMember,
      addDraftTask,
      toggleMemberLock,
      removeDraftMember,
      openPolicyDrawer,
      setOfficeSubTab,
      openBrainNoteModal,
      openCompareModal,
      openRemoteAccessModal,
      loadBrain,
      loadFiles,
      openNewSkillModal,
    } = ctx;

    function closeContextMenu() {
      const menu = $('studioContextMenu');
      if (menu) menu.classList.add('hidden');
    }

    function setupContextMenu() {
      const menu = $('studioContextMenu');
      if (!menu) return;

      const closeAll = () => closeContextMenu();
      document.addEventListener('click', closeAll);
      window.addEventListener('blur', closeAll);
      window.addEventListener('resize', closeAll);
      document.addEventListener('scroll', closeAll, true);

      document.addEventListener('contextmenu', (e) => {
        e.preventDefault();
        const target = e.target;
        const isEn = curLang() === 'en';
        const isLan = Boolean(state.remote?.client_is_remote);
        const globalName = state.globalProjectName || 'Global';
        const isEditable = Boolean(
          target &&
            (target.tagName === 'TEXTAREA' ||
              (target.tagName === 'INPUT' && !['checkbox', 'radio', 'button', 'submit'].includes(target.type)))
        );
        const linkEl = target?.closest ? target.closest('a[href]') : null;

        let selectedText = '';
        if (isEditable) {
          const start = target.selectionStart ?? 0;
          const end = target.selectionEnd ?? 0;
          selectedText = (target.value || '').slice(start, end);
        } else {
          selectedText = String(window.getSelection?.() || '').trim();
        }

        const items = [];
        const addHeader = (label) => items.push({ type: 'header', label });
        const addItem = (label, kbd, action, disabled = false, danger = false) =>
          items.push({ type: 'item', label, kbd, action, disabled, danger });
        const addSep = () => {
          if (items.length && items[items.length - 1].type !== 'sep' && items[items.length - 1].type !== 'header') {
            items.push({ type: 'sep' });
          }
        };

        const sbChatRow = target?.closest ? target.closest('.sb-chat-row[data-cid]') : null;
        const sbFolderRow = target?.closest ? target.closest('.sb-folder-row[data-folder]') : null;
        const sbPane = target?.closest ? target.closest('#explorerPane') : null;
        const archTaskRow = target?.closest ? target.closest('[data-arch-task-id]') : null;
        const archMgrCard = target?.closest ? target.closest('[data-arch-role="manager"]') : null;
        const archSpecCard = target?.closest ? target.closest('[data-arch-role="specialist"]') : null;
        const archAdvCard = target?.closest ? target.closest('[data-arch-role="advisor"]') : null;
        const archCanvasEl = target?.closest ? target.closest('#officeSub-team, #archFlowCanvas') : null;
        const chatTurnEl = target?.closest ? target.closest('.chat-turn, .chat-turn-assistant, .chat-turn-user, .output-block') : null;
        const chatStageEl = target?.closest ? target.closest('#officeSub-chat, .chat-ws-header') : null;
        const topbarHit = target?.closest ? target.closest('.topbar') : null;

        if (isEditable) {
          addItem(isEn ? 'Cut' : 'Kes', 'Ctrl+X', async () => {
            if (!selectedText) return;
            await copyPlainText(selectedText);
            const s = target.selectionStart ?? 0;
            const en = target.selectionEnd ?? 0;
            target.value = target.value.slice(0, s) + target.value.slice(en);
            target.selectionStart = target.selectionEnd = s;
            target.dispatchEvent(new Event('input', { bubbles: true }));
          }, !selectedText);
          addItem(isEn ? 'Copy' : 'Kopyala', 'Ctrl+C', () => copyPlainText(selectedText), !selectedText);
          addItem(isEn ? 'Paste' : 'Yapıştır', 'Ctrl+V', async () => {
            try {
              const clip = await navigator.clipboard.readText();
              const s = target.selectionStart ?? target.value.length;
              const en = target.selectionEnd ?? target.value.length;
              target.value = target.value.slice(0, s) + clip + target.value.slice(en);
              target.selectionStart = target.selectionEnd = s + clip.length;
              target.dispatchEvent(new Event('input', { bubbles: true }));
              target.focus();
            } catch {
              toast('Yapıştırmak için Ctrl+V kullanın.', 'info', 2200);
            }
          });
          addItem(isEn ? 'Select All' : 'Tümünü Seç', 'Ctrl+A', () => { target.focus(); target.select(); });
          if (target.id === 'goalInput' && target.value.trim()) {
            addSep();
            addItem(isEn ? 'Clear Prompt' : 'Metni Temizle', '', () => {
              target.value = '';
              target.dispatchEvent(new Event('input', { bubbles: true }));
            });
          }
        } else if (sbChatRow) {
          // 1. Right-click on a Chat Item in Left Sidebar
          const cid = sbChatRow.dataset.cid;
          const fname = sbChatRow.dataset.folder || state.project;
          const pool = state.projectChats?.[fname] || state.chats || [];
          const ch = pool.find((x) => x.id === cid);
          addHeader(`${(ch?.title || 'Sohbet').slice(0, 34)}`);
          addItem(isEn ? '💬 Open Chat' : '💬 Sohbeti Aç', '', async () => {
            if (fname !== state.project) await switchProjectFolder(fname, { preferredChatId: cid });
            else await selectChat(cid);
          });
          addItem(isEn ? '✎ Rename Chat' : '✎ Yeniden Adlandır', '', () => {
            if (ch) openRenameChatModal(ch, fname);
          });
          if (ch) {
            addItem(ch.pinned ? (isEn ? '📌 Unpin Chat' : '📌 Sabitlemeyi Kaldır') : (isEn ? '📌 Pin to Top' : '📌 En Üste Sabitle'), '', async () => {
              try {
                await api(`/api/chats/${encodeURIComponent(ch.id)}/update`, {
                  method: 'POST',
                  body: { project: fname, pinned: !ch.pinned },
                });
                await loadChats(state.activeChatId);
              } catch (err) {
                toast(err.message, 'err');
              }
            });
          }
          addItem(isEn ? '⬇ Export Markdown (.md)' : '⬇ Markdown (.md) İndir', '', () => {
            window.open(`/api/chats/${encodeURIComponent(cid)}/export?project=${encodeURIComponent(fname)}`, '_blank', 'noopener');
          });
          addSep();
          addItem(isEn ? '✕ Delete Chat' : '✕ Sohbeti Sil', '', () => {
            const delBtn = sbChatRow.querySelector('[data-cact="delete"]');
            if (delBtn) delBtn.click();
          }, false, true);
        } else if (sbFolderRow) {
          // 2. Right-click on a Folder in Left Sidebar
          const fname = sbFolderRow.dataset.folder;
          const isGlobal = fname === globalName;
          const collapsed = Boolean(state.collapsedFolders[fname]);
          addHeader(`📁 ${fname}`);
          addItem(isEn ? '+ New Chat in Folder' : '+ Bu Klasörde Yeni Sohbet', '', () => {
            createNewChat(isGlobal ? 'chat' : null, fname);
          });
          if (!isGlobal && !isLan) {
            addItem(isEn ? '📁+ Create Subfolder Inside' : '📁+ İçine Alt Klasör Oluştur', '', () => {
              openCreateFolderModal(fname);
            });
            addItem(isEn ? '🔗 Link / Change PC Folder' : '🔗 PC Klasörü Bağla / Değiştir', '', async () => {
              if (fname !== state.project) {
                const ok = await switchProjectFolder(fname);
                if (!ok) return;
              }
              $('btnLinkProjectFolder')?.click();
            });
            addItem(isEn ? '✎ Rename Folder' : '✎ Klasörü Yeniden Adlandır', '', () => {
              openRenameFolderModal(fname);
            });
            addItem(isEn ? '↪ Move Folder…' : '↪ Üst Klasörü Değiştir…', '', () => {
              openMoveFolderModal(fname);
            });
          }
          addSep();
          addItem(collapsed ? (isEn ? '▾ Expand Folder' : '▾ Klasörü Genişlet') : (isEn ? '▸ Collapse Folder' : '▸ Klasörü Daralt'), '', () => {
            state.collapsedFolders[fname] = !collapsed;
            renderChatList();
          });
          if (!isGlobal && !isLan) {
            addSep();
            addItem(isEn ? '✕ Delete Folder' : '✕ Klasörü Sil', '', () => {
              openDeleteFolderModal(fname);
            }, false, true);
          }
        } else if (sbPane) {
          // 3. Right-click on Empty Space in Left Sidebar
          addHeader(isEn ? 'Folders & Chats' : 'Klasörler & Sohbetler');
          addItem(isEn ? '+ New Chat' : '+ Yeni Sohbet', '', () => createNewChat());
          if (!isLan) {
            addItem(isEn ? '📁+ New Folder' : '📁+ Yeni Klasör Oluştur', '', () => openCreateFolderModal(''));
          }
          addSep();
          addItem(isEn ? '▾ Expand All Folders' : '▾ Tüm Klasörleri Aç', '', () => {
            Object.keys(state.collapsedFolders).forEach((k) => { state.collapsedFolders[k] = false; });
            renderChatList();
          });
          addItem(isEn ? '▸ Collapse All Folders' : '▸ Tüm Klasörleri Kapat', '', () => {
            (state.bootstrap?.projects || []).forEach((p) => { state.collapsedFolders[p.name] = true; });
            renderChatList();
          });
        } else if (archTaskRow) {
          // 4. Right-click on a Task inside the Architecture Canvas
          const tid = archTaskRow.dataset.archTaskId;
          addHeader(`${isEn ? 'Task' : 'Görev'} · ${tid}`);
          addItem(isEn ? '✎ Edit Task & Arrows' : '✎ Görevi & Bağlantıları Düzenle', '', () => openEditTaskDrawer(tid));
          addSep();
          addItem(isEn ? '✕ Remove Task' : '✕ Görevi Kaldır', '', () => removeDraftTask(tid), false, true);
        } else if (archMgrCard) {
          // 5. Right-click on Manager AI node
          addHeader(isEn ? 'Manager AI' : 'Yönetici AI');
          addItem(isEn ? '⚙ Configure Manager Model' : '⚙ Yönetici Modelini Ayarla', '', () => {
            if (state.draft?.manager?.temp_id) openEditMemberDrawer(state.draft.manager.temp_id);
            else openModelPicker('manager', archMgrCard);
          });
          addItem(isEn ? '+ Add Sub-Team Specialist' : '+ Alt Ekip / Uzman Ekle', '', () => addDraftMember());
          addSep();
          addItem(isEn ? '⚡ Quick Plan' : '⚡ Hızlı Plan Oluştur', '', () => $('btnPlanLocal')?.click());
          addItem(isEn ? '✦ AI Plan' : '✦ Yönetici AI ile Planla', '', () => $('btnPlanAI')?.click());
        } else if (archSpecCard) {
          // 6. Right-click on Specialist node
          const mid = archSpecCard.dataset.memberId;
          const mem = state.draft?.members?.find((x) => x.temp_id === mid);
          addHeader(mem ? `${mem.name} (${mem.role})` : (isEn ? 'Specialist' : 'Alt Ekip'));
          addItem(isEn ? '⚙ Configure Model & Skills' : '⚙ Model, Efor & Skill Ayarla', '', () => openEditMemberDrawer(mid));
          addItem(isEn ? '+ Add Task to Specialist' : '+ Bu Uzmana Görev Ekle', '', () => addDraftTask(mid));
          if (mem) {
            addItem(mem.locked ? (isEn ? '🔓 Unlock' : '🔓 Kilidi Aç') : (isEn ? '🔒 Lock' : '🔒 Kilitle'), '', () => toggleMemberLock(mid));
          }
          addSep();
          addItem(isEn ? '✕ Remove from Team' : '✕ Uzmanı Ekipten Kaldır', '', () => removeDraftMember(mid), false, true);
        } else if (archAdvCard) {
          // 7. Right-click on Detached Advisor node
          addHeader(isEn ? 'Independent Advisor AI' : 'Bağımsız Danışman AI');
          addItem(isEn ? '⚙ Change Advisor Model' : '⚙ Danışman Modelini Değiştir', '', () => openModelPicker('observer', archAdvCard));
          addItem(isEn ? '👁 Toggle Advisor Panel' : '👁 Danışman Panelini Aç/Kapat', '', () => $('btnToggleObserver')?.click());
        } else if (archCanvasEl) {
          // 8. Right-click on Empty Space in Architecture Canvas
          addHeader(isEn ? 'Team & Architecture Canvas' : 'Ekip & Mimari Tuvali');
          addItem(isEn ? '+ Add Specialist' : '+ Alt Ekip / Uzman Ekle', '', () => addDraftMember());
          addItem(isEn ? '+ Add Task' : '+ Görev Ekle', '', () => addDraftTask());
          addSep();
          addItem(isEn ? '⚡ Quick Plan' : '⚡ Hızlı Plan', '', () => $('btnPlanLocal')?.click());
          addItem(isEn ? '✦ AI Plan' : '✦ AI Planla', '', () => $('btnPlanAI')?.click());
          addItem(isEn ? '⚙ Model Rules' : '⚙ Model Kuralları', '', openPolicyDrawer);
          addItem(isEn ? '← Back to Chat' : '← Sohbete Dön', '', () => setOfficeSubTab('chat'));
        } else if (chatTurnEl) {
          // 9. Right-click on a Message Bubble in Chat
          if (selectedText) {
            addItem(isEn ? 'Copy Selection' : 'Seçimi Kopyala', 'Ctrl+C', () => copyPlainText(selectedText));
            addItem(isEn ? '◈ Save Selection to 2nd Brain' : '◈ Seçimi 2. Beyin\'e Kaydet', '', () => {
              openBrainNoteModal({
                title: (state.activeChat?.title || 'Bilgi Notu').slice(0, 80),
                content: selectedText.slice(0, 3000),
                para: 'areas',
                scope: 'global',
              });
            });
            addItem(isEn ? '👁 Ask Advisor' : '👁 Danışman\'a Sor', '', () => {
              $('observerPane').classList.remove('hidden');
              $('btnToggleObserver')?.classList.add('active');
              $('observerInput').value = `Şu bölümü kısaca değerlendir:\n\n${selectedText.slice(0, 1500)}`;
              $('observerInput').dispatchEvent(new Event('input', { bubbles: true }));
              $('observerInput').focus();
            });
            addSep();
          }
          if (linkEl) {
            const href = linkEl.getAttribute('href') || '';
            if (/^https?:\/\//i.test(href)) {
              addItem(isEn ? 'Open Link' : 'Bağlantıyı Aç', '', () => window.open(href, '_blank', 'noopener,noreferrer'));
              addItem(isEn ? 'Copy Link' : 'Bağlantıyı Kopyala', '', () => copyPlainText(href));
              addSep();
            }
          }
          const copyBtn = chatTurnEl.querySelector('.copy-out-btn, [data-mact="copy"]');
          const distillBtn = chatTurnEl.querySelector('[data-mact="distill"]');
          const pinBtn = chatTurnEl.querySelector('[data-mact="pin"]');
          const retryBtn = chatTurnEl.querySelector('[data-mact="retry"]');
          const forkBtn = chatTurnEl.querySelector('[data-mact="fork"]');
          addItem(isEn ? '📋 Copy Message' : '📋 Mesajı Kopyala', '', () => {
            if (copyBtn) copyBtn.click();
            else copyPlainText(chatTurnEl.innerText || '');
          });
          if (distillBtn) addItem(isEn ? '◈ Distill to 2nd Brain' : '◈ 2. Beyin\'e Damıt', '', () => distillBtn.click());
          if (pinBtn) addItem(isEn ? '📌 Pin to Memory' : '📌 Hafızaya Sabitle', '', () => pinBtn.click());
          if (retryBtn || forkBtn) {
            addSep();
            if (retryBtn) addItem(isEn ? '↻ Regenerate Reply' : '↻ Yanıtı Tekrarla', '', () => retryBtn.click());
            if (forkBtn) addItem(isEn ? '⑂ Fork Branch Here' : '⑂ Buradan Dal Aç', '', () => forkBtn.click());
          }
        } else if (chatStageEl) {
          // 10. Right-click on Empty Chat Workspace Area
          addHeader(isEn ? 'Chat Workspace' : 'Sohbet Alanı');
          addItem(isEn ? '+ New Chat' : '+ Yeni Sohbet', '', () => createNewChat());
          addItem(isEn ? '🧩 Open Team & Architecture' : '🧩 Ekip & Mimari Ekranını Aç', '', () => setOfficeSubTab('team'));
          addItem(isEn ? '⚖ Compare Models' : '⚖ Modelleri Karşılaştır', '', () => openCompareModal($('goalInput')?.value || ''));
          if (state.activeChatId) {
            addItem(isEn ? '⬇ Export Chat (.md)' : '⬇ Sohbeti Dışa Aktar (.md)', '', () => $('btnExportActiveChat')?.click());
          }
          addSep();
          addItem(isEn ? '👁 Toggle Advisor Panel' : '👁 Danışman Panelini Aç/Kapat', '', () => $('btnToggleObserver')?.click());
          addItem(isEn ? '🔍 Search / Commands' : '🔍 Evrensel Arama', 'Ctrl+K', () => $('btnCmdPalette')?.click());
        } else if (topbarHit) {
          // 11. Right-click on Topbar
          addHeader('PolyOffice');
          addItem(isEn ? '🔍 Search / Commands' : '🔍 Evrensel Arama', 'Ctrl+K', () => $('btnCmdPalette')?.click());
          addItem(isEn ? '🌗 Cycle Theme' : '🌗 Tema Değiştir', '', () => $('btnThemeCycle')?.click());
          addItem(isEn ? '📱 Phone / Remote Access' : '📱 Telefon / Ev Dışı Erişim', '', () => openRemoteAccessModal());
          if (state.windowFrameless) {
            addSep();
            addItem(isEn ? 'Minimize' : 'Küçült', '', () => $('btnWinMin')?.click());
            addItem(state.windowMaximized ? (isEn ? 'Restore Window' : 'Pencereyi Küçült') : (isEn ? 'Maximize' : 'Ekranı Kapla'), '', () => $('btnWinMax')?.click());
          }
        } else {
          // 12. View-specific contextual menu
          if (selectedText) {
            addItem(isEn ? 'Copy Selection' : 'Seçimi Kopyala', 'Ctrl+C', () => copyPlainText(selectedText));
            addSep();
          }
          if (state.view === 'brain') {
            addHeader(isEn ? '2nd Brain Vault' : '2. Beyin Kasası');
            addItem(isEn ? '+ New Note' : '+ Yeni Bilgi Notu', '', () => $('btnNewBrainNote')?.click());
            addItem(isEn ? '↻ Refresh Vault' : '↻ Kasayı Yenile', '', () => loadBrain());
          } else if (state.view === 'files') {
            addHeader(isEn ? 'Project Files' : 'Proje Dosyaları');
            addItem(isEn ? '+ New File' : '+ Yeni Dosya', '', () => $('btnNewFile')?.click());
            addItem(isEn ? '↻ Refresh Files' : '↻ Dosyaları Yenile', '', () => loadFiles());
          } else if (state.view === 'skills') {
            addHeader(isEn ? 'Skill Center' : 'Skill Merkezi');
            addItem(isEn ? '+ New Skill' : '+ Yeni Skill Oluştur', '', () => openNewSkillModal());
          } else if (state.view === 'providers') {
            addHeader(isEn ? 'Models & Accounts' : 'Modeller & Hesaplar');
            addItem(isEn ? '⚙ Model & Effort Rules' : '⚙ Model & Efor Kuralları', '', openPolicyDrawer);
            addItem(isEn ? '↻ Refresh Models' : '↻ Modelleri Yenile', '', () => $('btnRefreshModels')?.click());
          } else {
            addHeader('PolyOffice');
            addItem(isEn ? '🔍 Search / Commands' : '🔍 Evrensel Arama', 'Ctrl+K', () => $('btnCmdPalette')?.click());
            addItem(isEn ? '+ New Chat' : '+ Yeni Sohbet', '', () => createNewChat());
            addItem(isEn ? '⚙ Model Rules' : '⚙ Model Kuralları', '', openPolicyDrawer);
          }
        }

        while (items.length && items[items.length - 1].type === 'sep') items.pop();

        menu.innerHTML = items
          .map((it, idx) =>
            it.type === 'sep'
              ? '<div class="ctx-sep"></div>'
              : it.type === 'header'
                ? `<div class="ctx-header">${esc(it.label)}</div>`
                : `<button type="button" class="ctx-item ${it.danger ? 'is-danger' : ''}" data-ctx-idx="${idx}" ${it.disabled ? 'disabled' : ''}>
                     <span class="ctx-item-label">${esc(it.label)}</span>
                     ${it.kbd ? `<span class="ctx-kbd">${esc(it.kbd)}</span>` : ''}
                   </button>`
          )
          .join('');

        menu.querySelectorAll('.ctx-item').forEach((btn) => {
          btn.onclick = (ev) => {
            ev.stopPropagation();
            const item = items[Number(btn.dataset.ctxIdx)];
            closeContextMenu();
            if (item && !item.disabled && item.action) item.action();
          };
        });

        menu.classList.remove('hidden');
        const rect = menu.getBoundingClientRect();
        const x = Math.min(e.clientX, window.innerWidth - rect.width - 10);
        const y = Math.min(e.clientY, window.innerHeight - rect.height - 10);
        menu.style.left = `${Math.max(8, x)}px`;
        menu.style.top = `${Math.max(8, y)}px`;
      });
    }

    return {
      closeContextMenu,
      setupContextMenu,
    };
  }

  window.POContextMenu = {
    create: createContextMenu,
  };
})();

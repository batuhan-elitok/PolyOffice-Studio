/* PolyOffice Studio — Screen 3: Workspace Explorer, Code Editor & AI Diff Workbench (v2.33.0)
 * Extracted from app.js for modularity.
 */
(function () {
  'use strict';

  function createFilesView(ctx) {
    const {
      $,
      esc,
      t,
      state,
      api,
      toast,
      openModal,
      closeModal,
      confirmModal,
      setView,
      formatRichText,
    } = ctx;

    async function loadFiles() {
      if (!state.project) return;
      try {
        const res = await api(`/api/files?project=${encodeURIComponent(state.project)}`);
        state.files = res.entries || [];
        renderExplorerTree();
      } catch {
        state.files = [];
        renderExplorerTree();
      }
    }

    function renderExplorerTree() {
      const tree = $('explorerTree');
      if (!tree) return;
      if (!state.files.length) {
        tree.innerHTML = `<div class="muted-sm" style="padding:8px;">${esc(t('sb.folder_empty'))}</div>`;
        return;
      }
      tree.innerHTML = state.files
        .map((f) => {
          const depth = f.path.split('/').length - 1;
          const name = f.path.split('/').pop();
          const isActive = state.openFile?.path === f.path;
          return `
            <div class="tree-item ${isActive ? 'active' : ''}" style="padding-left:${8 + depth * 12}px" data-path="${esc(f.path)}" data-dir="${f.is_dir ? '1' : '0'}">
              <span class="tree-icon">${f.is_dir ? '▸' : '◇'}</span>
              <span>${esc(name)}</span>
            </div>
          `;
        })
        .join('');

      tree.querySelectorAll('.tree-item').forEach((el) => {
        if (el.dataset.dir === '1') return;
        el.onclick = () => openWorkspaceFile(el.dataset.path);
      });
    }

    function renderExplorerArtifacts() {
      const arts = state.currentJob?.artifacts || [];
      const box = $('explorerArtifactsBox');
      if (!box) return;
      if (!arts.length) {
        box.classList.add('hidden');
        return;
      }
      box.classList.remove('hidden');
      $('explorerArtifactsList').innerHTML = arts
        .map(
          (a) => `
          <div class="tree-item" data-art-path="${esc(a.path)}">
            <span class="tree-icon" style="color:var(--accent-emerald);">✦</span>
            <span>${esc(a.path)}</span>
          </div>`
        )
        .join('');
      $('explorerArtifactsList').querySelectorAll('.tree-item').forEach((el) => {
        el.onclick = () => {
          state.artJobId = state.currentJob.id;
          state.artSelectedPath = el.dataset.artPath;
          setFilesMode('artifacts');
          setView('files');
        };
      });
    }

    async function openWorkspaceFile(relPath) {
      if (state.openFile?.dirty && state.openFile.path !== relPath) {
        const ok = await confirmModal(
          'Kaydedilmemiş Değişiklikler',
          `<p><strong>${esc(state.openFile.path)}</strong> dosyasında kaydedilmemiş değişiklikler var. Kaydetmeden geçilsin mi?</p>`,
          'Kaydetmeden Geç',
          'btn-danger'
        );
        if (!ok) return;
      }
      try {
        const data = await api(`/api/files/read?project=${encodeURIComponent(state.project)}&path=${encodeURIComponent(relPath)}`);
        state.openFile = { path: data.path, content: data.content, sha256: data.sha256, dirty: false };
        setFilesMode('workspace');
        setView('files');
        renderWorkspaceEditor();
        renderExplorerTree();
      } catch (err) {
        toast(err.message, 'err');
      }
    }

    function updateLineNumbers() {
      const lines = ($('codeEditor').value || '').split('\n').length;
      $('lineNumbers').textContent = Array.from({ length: Math.max(1, lines) }, (_, i) => i + 1).join('\n');
    }

    function renderWorkspaceEditor() {
      const f = state.openFile;
      if (!f) {
        $('editorBreadcrumb').textContent = 'Dosya seçilmedi';
        $('editorDirtyDot').classList.add('hidden');
        $('btnSaveFile').disabled = true;
        $('btnDeleteFile').disabled = true;
        $('editorEmpty').classList.remove('hidden');
        $('codeEditorWrap').classList.add('hidden');
        return;
      }
      $('editorBreadcrumb').textContent = `${state.project} / ${f.path}`;
      $('editorDirtyDot').classList.toggle('hidden', !f.dirty);
      $('btnSaveFile').disabled = !f.dirty;
      $('btnDeleteFile').disabled = false;
      $('editorEmpty').classList.add('hidden');
      $('codeEditorWrap').classList.remove('hidden');
      if ($('codeEditor').value !== f.content) {
        $('codeEditor').value = f.content;
      }
      updateLineNumbers();
    }

    async function saveWorkspaceFile() {
      const f = state.openFile;
      if (!f || !f.dirty) return;
      try {
        const res = await api('/api/files/save', {
          method: 'POST',
          body: { project: state.project, path: f.path, content: f.content, expected_sha: f.sha256 },
        });
        f.sha256 = res.sha256;
        f.dirty = false;
        renderWorkspaceEditor();
        toast(`Kaydedildi: ${f.path}`, 'ok');
      } catch (err) {
        toast(err.message, 'err', 5000);
      }
    }

    async function createWorkspaceEntry(isDir = false) {
      const title = isDir ? 'Yeni Klasör Oluştur' : 'Yeni Dosya Oluştur';
      openModal(
        title,
        `<div class="form-field">
           <label>${isDir ? 'Klasör yolu (örn: src/utils)' : 'Dosya yolu (örn: todo.py veya docs/plan.md)'}</label>
           <input id="newEntryPath" class="input-dark mono" placeholder="${isDir ? 'src' : 'app.py'}" />
         </div>`,
        `<button class="btn btn-ghost" id="_cCancel">Vazgeç</button>
         <button class="btn btn-primary" id="_cOk">Oluştur</button>`
      );
      $('newEntryPath').focus();
      $('_cCancel').onclick = closeModal;
      const submitCreate = async () => {
        const rel = $('newEntryPath').value.trim();
        if (!rel) return;
        try {
          await api('/api/files/create', { method: 'POST', body: { project: state.project, path: rel, is_dir: isDir } });
          closeModal();
          await loadFiles();
          if (!isDir) await openWorkspaceFile(rel);
          toast(`Oluşturuldu: ${rel}`, 'ok');
        } catch (err) {
          toast(err.message, 'err');
        }
      };
      $('_cOk').onclick = submitCreate;
      $('newEntryPath').onkeydown = (e) => {
        if (e.key === 'Enter') {
          e.preventDefault();
          submitCreate();
        }
      };
    }

    function setFilesMode(mode) {
      state.filesMode = mode;
      document.querySelectorAll('#filesModeToggle .seg-btn').forEach((b) => {
        b.classList.toggle('active', b.dataset.fmode === mode);
      });
      $('workspaceModePane').classList.toggle('hidden', mode !== 'workspace');
      $('wsEditorActions').classList.toggle('hidden', mode !== 'workspace');
      $('artifactsModePane').classList.toggle('hidden', mode !== 'artifacts');
      $('artDiffActions').classList.toggle('hidden', mode !== 'artifacts');
      if (mode === 'artifacts') renderArtifactsWorkbench();
    }

    async function renderArtifactsWorkbench() {
      const jobsWithArts = state.jobs.filter((j) => j.artifact_count > 0);
      const sel = $('artJobSelect');
      if (!jobsWithArts.length) {
        sel.innerHTML = '<option value="">Dosya üreten görev yok</option>';
        $('artFileList').innerHTML = '<div class="empty-inline">Henüz AI ajanlarının ürettiği aday dosya yok.</div>';
        $('diffFilePath').textContent = 'Aday dosya yok';
        $('diffViewer').innerHTML = '<div class="empty-inline" style="margin:20px;">Geliştirici/UX ajanları <code>&lt;&lt;&lt;FILE: yol&gt;&gt;&gt;</code> bloğu ürettiğinde burada satır satır Unified Diff ile inceleyebilirsin.</div>';
        return;
      }
      const chosenJobId = state.artJobId && jobsWithArts.some((j) => j.id === state.artJobId)
        ? state.artJobId
        : jobsWithArts[0].id;
      state.artJobId = chosenJobId;
      sel.innerHTML = jobsWithArts
        .map((j) => `<option value="${esc(j.id)}" ${j.id === chosenJobId ? 'selected' : ''}>${esc(j.id.slice(0, 8))} · ${j.artifact_count} dosya · ${esc(j.goal.slice(0, 34))}</option>`)
        .join('');

      const detail = await api(`/api/jobs/${encodeURIComponent(chosenJobId)}`);
      const arts = detail.artifacts || [];
      if (!state.artSelectedPath || !arts.some((a) => a.path === state.artSelectedPath)) {
        state.artSelectedPath = arts[0]?.path || null;
      }

      $('artFileList').innerHTML = arts
        .map(
          (a) => `
          <div class="art-item ${a.path === state.artSelectedPath ? 'active' : ''}" data-ap="${esc(a.path)}">
            <div class="art-item-top">
              <span class="mono art-item-path" title="${esc(a.path)}">${esc(a.path)}</span>
              <span class="pill ${a.published ? 'pill-emerald' : 'pill-amber'}">${a.published ? 'Uygulandı' : 'Aday'}</span>
            </div>
            <div class="muted-sm">${esc(a.agent_name)} · ${(a.bytes / 1024).toFixed(1)} KB</div>
          </div>`
        )
        .join('');

      $('artFileList').querySelectorAll('.art-item').forEach((el) => {
        el.onclick = () => {
          state.artSelectedPath = el.dataset.ap;
          renderArtifactsWorkbench();
        };
      });

      if (state.artSelectedPath) {
        await loadArtifactDiff(chosenJobId, state.artSelectedPath);
      }
    }

    async function loadArtifactDiff(jobId, relPath) {
      try {
        const data = await api(`/api/jobs/${encodeURIComponent(jobId)}/artifacts/${encodeURIComponent(relPath)}/diff`);
        state.artDiffData = data;
        $('diffFilePath').textContent = `${data.path} (${(data.bytes / 1024).toFixed(1)} KB · ${data.workspace_exists ? 'Güncelleme' : 'Yeni Dosya'})`;
        renderDiffContent();
      } catch (err) {
        toast(err.message, 'err');
      }
    }

    function setDiffView(mode) {
      state.diffView = mode;
      document.querySelectorAll('#diffViewToggle .seg-btn').forEach((x) => x.classList.toggle('active', x.dataset.dview === mode));
      renderDiffContent();
    }

    function renderDiffContent() {
      const d = state.artDiffData;
      if (!d) return;
      const viewer = $('diffViewer');
      if (state.diffView === 'preview') {
        const isDoc = /\.(md|markdown|txt)$/i.test(d.path || '');
        if (isDoc) {
          viewer.classList.remove('mono');
          viewer.innerHTML = `<div class="diff-preview-body">${formatRichText(d.content || '')}</div>`;
          return;
        }
        viewer.classList.add('mono');
        viewer.innerHTML = (d.content || '')
          .split('\n')
          .map((ln, idx) => `<div class="diff-line diff-ctx"><span class="muted-sm" style="display:inline-block;width:36px;">${idx + 1}</span>${esc(ln)}</div>`)
          .join('');
        return;
      }
      viewer.classList.add('mono');
      if (state.diffView === 'raw') {
        viewer.innerHTML = (d.content || '')
          .split('\n')
          .map((ln, idx) => `<div class="diff-line diff-ctx"><span class="muted-sm" style="display:inline-block;width:36px;">${idx + 1}</span>${esc(ln)}</div>`)
          .join('');
        return;
      }
      viewer.innerHTML = (d.diff || '(Değişiklik yok)')
        .split('\n')
        .map((ln) => {
          let cls = 'diff-ctx';
          if (ln.startsWith('@@')) cls = 'diff-hunk';
          else if (ln.startsWith('+') && !ln.startsWith('+++')) cls = 'diff-add';
          else if (ln.startsWith('-') && !ln.startsWith('---')) cls = 'diff-del';
          return `<div class="diff-line ${cls}">${esc(ln)}</div>`;
        })
        .join('');
    }

    async function publishArtifacts(allFiles = false) {
      if (!state.artJobId) return;
      const detail = await api(`/api/jobs/${encodeURIComponent(state.artJobId)}`);
      const paths = allFiles
        ? (detail.artifacts || []).map((a) => a.path)
        : state.artSelectedPath
        ? [state.artSelectedPath]
        : [];
      if (!paths.length) return toast('Uygulanacak dosya seçin.', 'warn');

      const ok = await confirmModal(
        'Dosyaları Projeye Uygula',
        `<p><strong>${paths.length}</strong> dosya <span class="mono">${esc(state.project)}</span> çalışma alanına atomik olarak yazılacak:</p>
         <div class="confirm-team-list mono">${paths.map((p) => `<div>• ${esc(p)}</div>`).join('')}</div>`,
        'Projeye Yaz',
        'btn-emerald'
      );
      if (!ok) return;

      try {
        const res = await api(`/api/jobs/${encodeURIComponent(state.artJobId)}/artifacts/publish`, {
          method: 'POST',
          body: { project: state.project, paths, confirmed: true },
        });
        toast(`${res.written.length} dosya projeye uygulandı!`, 'ok');
        await loadFiles();
        await renderArtifactsWorkbench();
      } catch (err) {
        toast(err.message, 'err', 5000);
      }
    }

    return {
      loadFiles,
      renderExplorerTree,
      renderExplorerArtifacts,
      openWorkspaceFile,
      renderWorkspaceEditor,
      updateLineNumbers,
      saveWorkspaceFile,
      createWorkspaceEntry,
      setFilesMode,
      renderArtifactsWorkbench,
      loadArtifactDiff,
      setDiffView,
      renderDiffContent,
      publishArtifacts,
    };
  }

  window.POFilesView = { create: createFilesView };
})();

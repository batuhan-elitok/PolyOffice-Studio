/* PolyOffice Studio — Git Diff, Stage, Commit, Branch & Worktree Manager Modal */
(() => {
  'use strict';

  function escHtml(s) {
    return String(s ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function renderColoredDiff(diffText, isEn) {
    const raw = String(diffText || '').trim();
    if (!raw) {
      return `<div class="empty-hint">${isEn ? 'No diff changes for this selection.' : 'Bu seçim için diff değişikliği yok.'}</div>`;
    }
    const lines = raw.split(/\r?\n/).slice(0, 600);
    const html = lines.map((ln) => {
      let cls = 'po-diff-ctx';
      if (ln.startsWith('+++') || ln.startsWith('---') || ln.startsWith('diff ')) cls = 'po-diff-hdr';
      else if (ln.startsWith('@@')) cls = 'po-diff-hunk';
      else if (ln.startsWith('+')) cls = 'po-diff-add';
      else if (ln.startsWith('-')) cls = 'po-diff-del';
      return `<div class="po-diff-line ${cls}">${escHtml(ln)}</div>`;
    }).join('');
    return `<div class="po-diff-view mono">${html}</div>`;
  }

  function create(ctx) {
    const { api, state, toast, openModal, curLang } = ctx;

    async function openGitModal(selectedPath = '', diffScope = 'auto') {
      const isEn = curLang() === 'en';
      const proj = state.project || state.currentProject || 'Workspace';
      let st = null;
      try {
        st = await api(`/api/git/status?project=${encodeURIComponent(proj)}`);
      } catch (err) {
        if (window.poDiag) window.poDiag('git_panel_view', err);
        toast(err.message || (isEn ? 'Could not read Git status.' : 'Git durumu okunamadı.'), 'err');
        return;
      }

      if (!st || !st.is_repo) {
        openModal(
          isEn ? '🔀 Git & Changes' : '🔀 Git & Değişiklikler',
          `<div class="empty-hint">${isEn ? 'Active project folder is not a Git repository yet:' : 'Aktif proje klasörü henüz bir Git deposu değil:'} <code class="mono">${escHtml(st?.root || proj)}</code></div>`,
          []
        );
        return;
      }

      const files = st.files || [];
      const stagedCount = files.filter((f) => f.staged).length;
      const unstagedCount = files.filter((f) => f.unstaged || f.untracked).length;
      const activeFile = selectedPath || (files[0]?.path || '');
      const activeRec = files.find((f) => f.path === activeFile) || null;
      const isBoth = Boolean(activeRec && activeRec.staged && activeRec.unstaged);
      const useStagedDiff = diffScope === 'staged'
        ? true
        : diffScope === 'unstaged'
          ? false
          : Boolean(activeRec && activeRec.staged && !activeRec.unstaged);
      let diffData = { diff: '', staged: useStagedDiff };
      if (activeFile || files.length) {
        try {
          diffData = await api(
            `/api/git/diff?project=${encodeURIComponent(proj)}&path=${encodeURIComponent(activeFile)}${useStagedDiff ? '&staged=1' : ''}`
          );
        } catch (err) {
          if (window.poDiag) window.poDiag('git_panel_view', err);
        }
      }

      const filesHtml = files.length
        ? files.map((f) => {
            const isSel = f.path === activeFile ? ' is-selected' : '';
            const badge = f.untracked ? '?' : (f.xy || 'M').trim();
            const both = Boolean(f.staged && f.unstaged);
            const stateCls = f.untracked ? 'is-untracked' : (f.staged && !f.unstaged ? 'is-staged' : 'is-unstaged');
            const stateTip = f.untracked
              ? (isEn ? 'Untracked file' : 'İzlenmeyen dosya')
              : both
                ? (isEn ? 'Staged + Unstaged changes' : 'Sahneli + Çalışma ağacı değişikliği')
                : (f.staged ? (isEn ? 'Staged' : 'Sahnelendi') : (isEn ? 'Modified' : 'Değiştirildi'));
            const stageBtns = both
              ? `<button type="button" class="btn btn-ghost po-git-stage-btn" data-gact="stage" data-gpath="${escHtml(f.path)}" title="${isEn ? 'Stage remaining changes' : 'Kalan değişiklikleri sahnele'}">+</button>`
                + `<button type="button" class="btn btn-ghost po-git-stage-btn" data-gact="unstage" data-gpath="${escHtml(f.path)}" title="${isEn ? 'Unstage' : 'Sahnelemeden çıkar'}">−</button>`
              : `<button type="button" class="btn btn-ghost po-git-stage-btn" data-gact="${f.staged ? 'unstage' : 'stage'}" data-gpath="${escHtml(f.path)}" title="${f.staged ? (isEn ? 'Unstage' : 'Sahnelemeden çıkar') : (isEn ? 'Stage' : 'Sahnele')}">${f.staged ? '−' : '+'}</button>`;
            return `
              <div class="po-git-file${isSel}" data-gpath="${escHtml(f.path)}">
                <span class="po-git-xy ${stateCls} mono" title="${escHtml(stateTip)}">${escHtml(badge)}</span>
                <span class="po-git-fname mono" title="${escHtml(f.path)}">${escHtml(f.path)}</span>
                <span class="po-git-row-btns">${stageBtns}</span>
              </div>`;
          }).join('')
        : `<div class="empty-hint">${isEn ? 'Working tree clean.' : 'Çalışma ağacı temiz.'}</div>`;

      const diffModeLbl = activeRec?.untracked
        ? (isEn ? 'Untracked' : 'İzlenmeyen')
        : (diffData.staged ? (isEn ? 'Staged' : 'Sahneli') : (isEn ? 'Unstaged' : 'Çalışma'));
      const diffHeaderHtml = activeFile
        ? `<div class="po-git-diff-hdr">
            <span class="mono po-git-diff-path" title="${escHtml(activeFile)}">${escHtml(activeFile)}</span>
            ${isBoth
              ? `<span class="po-git-diff-tabs">
                  <button type="button" class="btn btn-ghost po-git-scope-btn${!diffData.staged ? ' active' : ''}" data-gscope="unstaged">${isEn ? 'Unstaged' : 'Çalışma'}</button>
                  <button type="button" class="btn btn-ghost po-git-scope-btn${diffData.staged ? ' active' : ''}" data-gscope="staged">${isEn ? 'Staged' : 'Sahneli'}</button>
                </span>`
              : `<span class="pill mono">${escHtml(diffModeLbl)}</span>`}
          </div>`
        : '';

      const commitsHtml = (st.recent_commits || []).map((c) => `<div class="po-git-commit-row mono">${escHtml(c)}</div>`).join('');
      const commitLabel = stagedCount > 0
        ? (isEn ? `Commit Staged (${stagedCount})` : `Sahnelenenleri Commit (${stagedCount})`)
        : (isEn ? 'Commit All' : 'Tümünü Commit At');

      const wtHtml = (st.worktrees || []).map((w) => {
        const isSub = String(w.path || '').includes('.polyoffice_worktrees');
        const baseName = String(w.path || '').split(/[\\/]/).pop() || '';
        return `
          <div class="po-git-wt-row">
            <span class="mono">${escHtml(w.branch || w.head || 'HEAD')}</span>
            <span class="muted-sm mono">${escHtml(baseName)}</span>
            ${isSub ? `<button type="button" class="btn btn-ghost po-git-wt-del" data-wtname="${escHtml(baseName)}">✕</button>` : ''}
          </div>`;
      }).join('');

      const html = `
        <div class="po-git-wrap">
          <div class="po-git-topbar">
            <span class="pill ok mono">⎇ ${escHtml(st.branch || 'HEAD')}</span>
            <span class="muted-sm mono">↑${st.ahead || 0} ↓${st.behind || 0} · ${files.length} ${isEn ? 'changed' : 'değişiklik'}${stagedCount ? ` (${stagedCount} ${isEn ? 'staged' : 'sahneli'})` : ''}</span>
            <div class="po-git-top-actions">
              <input id="_gitNewBranch" class="input po-git-sm-input" placeholder="${isEn ? 'feat/new-branch' : 'feat/yeni-dal'}" />
              <button type="button" id="_gitBtnBranch" class="btn btn-ghost">${isEn ? '+ Branch' : '+ Dal'}</button>
              <button type="button" id="_gitBtnWt" class="btn btn-ghost">${isEn ? '+ Worktree' : '+ Worktree'}</button>
            </div>
          </div>

          <div class="po-git-split">
            <div class="po-git-list">${filesHtml}</div>
            <div class="po-git-diff-box">${diffHeaderHtml}${renderColoredDiff(diffData.diff, isEn)}</div>
          </div>

          <div class="po-git-commit-bar">
            <input id="_gitCommitMsg" class="input" placeholder="${isEn ? 'Commit message (e.g. feat: add git panel)' : 'Commit mesajı (ör. feat: git diff paneli eklendi)'}" />
            <button type="button" id="_gitStageAllBtn" class="btn btn-ghost" ${unstagedCount ? '' : 'disabled'}>${isEn ? 'Stage All' : 'Tümünü Ekle'}</button>
            <button type="button" id="_gitCommitBtn" class="btn btn-primary" ${files.length ? '' : 'disabled'}>${escHtml(commitLabel)}</button>
          </div>

          ${wtHtml ? `<details class="po-git-wt-det"><summary>${isEn ? 'Worktrees' : 'İzole Worktree\'ler'} (${(st.worktrees || []).length})</summary><div class="po-git-wt-list">${wtHtml}</div></details>` : ''}
          ${commitsHtml ? `<details class="po-git-wt-det"><summary>${isEn ? 'Recent Commits' : 'Son Commit\'ler'} (${(st.recent_commits || []).length})</summary><div class="po-git-wt-list">${commitsHtml}</div></details>` : ''}
        </div>`;

      openModal(isEn ? '🔀 Git Changes & Diff' : '🔀 Git & Değişiklikler', html, []);

      const root = document.getElementById('modalBody');
      if (!root) return;
      root.querySelectorAll('.po-git-file').forEach((row) => {
        row.onclick = (e) => {
          if (e.target.closest('button')) return;
          openGitModal(row.dataset.gpath || '', 'auto');
        };
      });
      root.querySelectorAll('.po-git-scope-btn').forEach((b) => {
        b.onclick = () => openGitModal(activeFile, b.dataset.gscope || 'auto');
      });
      root.querySelectorAll('.po-git-stage-btn').forEach((b) => {
        b.onclick = async () => {
          try {
            await api('/api/git/action', { method: 'POST', body: { project: proj, action: b.dataset.gact, path: b.dataset.gpath } });
            openGitModal(b.dataset.gpath || '');
          } catch (err) {
            if (window.poDiag) window.poDiag('git_panel_view', err);
            toast(err.message, 'err');
          }
        };
      });
      const stageAllBtn = document.getElementById('_gitStageAllBtn');
      if (stageAllBtn) {
        stageAllBtn.onclick = async () => {
          try {
            await api('/api/git/action', { method: 'POST', body: { project: proj, action: 'stage_all' } });
            toast(isEn ? 'All changes staged.' : 'Tüm değişiklikler sahnelendi.', 'ok');
            openGitModal(activeFile);
          } catch (err) {
            if (window.poDiag) window.poDiag('git_panel_view', err);
            toast(err.message, 'err');
          }
        };
      }
      const commitBtn = document.getElementById('_gitCommitBtn');
      if (commitBtn) {
        commitBtn.onclick = async () => {
          const msg = (document.getElementById('_gitCommitMsg')?.value || '').trim();
          if (!msg) {
            toast(isEn ? 'Enter a commit message.' : 'Commit mesajı girin.', 'err');
            return;
          }
          try {
            await api('/api/git/action', { method: 'POST', body: { project: proj, action: 'commit', message: msg, stage_all: stagedCount === 0 } });
            toast(isEn ? 'Commit created.' : 'Commit kaydedildi.', 'ok');
            openGitModal('');
          } catch (err) {
            if (window.poDiag) window.poDiag('git_panel_view', err);
            toast(err.message, 'err');
          }
        };
      }
      const brBtn = document.getElementById('_gitBtnBranch');
      if (brBtn) {
        brBtn.onclick = async () => {
          const br = (document.getElementById('_gitNewBranch')?.value || '').trim();
          if (!br) {
            toast(isEn ? 'Enter a branch name (e.g. feat/demo).' : 'Önce bir dal adı yazın (ör. feat/demo).', 'err');
            return;
          }
          try {
            await api('/api/git/action', { method: 'POST', body: { project: proj, action: 'create_branch', branch: br } });
            toast(`${isEn ? 'Switched to' : 'Yeni dal:'} ${br}`, 'ok');
            openGitModal('');
          } catch (err) {
            if (window.poDiag) window.poDiag('git_panel_view', err);
            toast(err.message, 'err');
          }
        };
      }
      const wtBtn = document.getElementById('_gitBtnWt');
      if (wtBtn) {
        wtBtn.onclick = async () => {
          const br = (document.getElementById('_gitNewBranch')?.value || '').trim();
          if (!br) {
            toast(isEn ? 'Enter a branch name for the new worktree.' : 'Yeni worktree için dal adı yazın.', 'err');
            return;
          }
          try {
            await api('/api/git/action', { method: 'POST', body: { project: proj, action: 'worktree_create', branch: br } });
            toast(`${isEn ? 'Worktree created:' : 'Worktree açıldı:'} ${br}`, 'ok');
            openGitModal('');
          } catch (err) {
            if (window.poDiag) window.poDiag('git_panel_view', err);
            toast(err.message, 'err');
          }
        };
      }
      root.querySelectorAll('.po-git-wt-del').forEach((b) => {
        b.onclick = async () => {
          try {
            await api('/api/git/action', { method: 'POST', body: { project: proj, action: 'worktree_remove', name: b.dataset.wtname } });
            toast(isEn ? 'Worktree removed.' : 'Worktree kaldırıldı.', 'ok');
            openGitModal('');
          } catch (err) {
            if (window.poDiag) window.poDiag('git_panel_view', err);
            toast(err.message, 'err');
          }
        };
      });
    }

    return { openGitModal };
  }

  window.POGitPanelView = { create };
})();

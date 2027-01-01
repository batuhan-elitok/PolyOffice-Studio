/* PolyOffice Studio — Ctrl+K Universal Command & Search Palette (v2.18.0)
 * Pure modular browser + Node-testable helper (zero build step, CSP `script-src 'self'` compliant).
 */
(function (root) {
  'use strict';

  function filterLocalCommands(commands, query) {
    const q = String(query || '').trim().toLowerCase();
    if (!q) return commands.slice(0, 12);
    return commands
      .filter((c) => {
        const hay = `${c.title || ''} ${c.subtitle || ''} ${c.keywords || ''}`.toLowerCase();
        return q.split(/\s+/).every((tok) => hay.includes(tok));
      })
      .slice(0, 10);
  }

  function flattenSearchResults(data, isEn) {
    const items = [];
    const d = data || {};
    for (const c of d.chats || []) {
      items.push({
        group: isEn ? 'Chats' : 'Sohbetler',
        icon: '💬',
        title: c.title || 'Sohbet',
        subtitle: c.snippet || c.project || '',
        kind: 'chat',
        payload: c,
      });
    }
    for (const n of d.brain || []) {
      items.push({
        group: isEn ? 'Second Brain' : '2. Beyin',
        icon: '◈',
        title: n.title || n.slug || 'Not',
        subtitle: `${n.scope === 'project' ? n.project : 'Global'} · ${n.snippet || ''}`,
        kind: 'brain',
        payload: n,
      });
    }
    for (const f of d.files || []) {
      items.push({
        group: isEn ? 'Files' : 'Dosyalar',
        icon: '📄',
        title: f.path,
        subtitle: f.project || '',
        kind: 'file',
        payload: f,
      });
    }
    for (const s of d.skills || []) {
      items.push({
        group: isEn ? 'Skills' : 'Skill Setleri',
        icon: '✦',
        title: s.name,
        subtitle: s.description || s.category || '',
        kind: 'skill',
        payload: s,
      });
    }
    for (const p of d.projects || []) {
      items.push({
        group: isEn ? 'Projects' : 'Projeler',
        icon: '📁',
        title: p.name,
        subtitle: isEn ? 'Switch project' : 'Projeye geç',
        kind: 'project',
        payload: p,
      });
    }
    return items;
  }

  function createPaletteController(deps) {
    const {
      esc,
      api,
      getProject,
      isEnglish,
      getCommands,
      onSelectResult,
    } = deps;

    let open = false;
    let items = [];
    let activeIdx = 0;
    let debounceTimer = null;
    let seq = 0;
    let lastFocus = null;

    function backdrop() {
      return document.getElementById('cmdPaletteBackdrop');
    }
    function inputEl() {
      return document.getElementById('cmdPaletteInput');
    }
    function listEl() {
      return document.getElementById('cmdPaletteList');
    }

    function render() {
      const host = listEl();
      if (!host) return;
      const isEn = Boolean(isEnglish());
      if (!items.length) {
        host.innerHTML = `<div class="empty-inline" style="padding:18px;">${esc(isEn ? 'No matching commands, chats, notes, or files.' : 'Eşleşen komut, sohbet, not veya dosya bulunamadı.')}</div>`;
        return;
      }
      let html = '';
      let lastGroup = '';
      items.forEach((it, idx) => {
        if (it.group && it.group !== lastGroup) {
          lastGroup = it.group;
          html += `<div class="cp-group-hdr">${esc(it.group)}</div>`;
        }
        html += `
          <button type="button" class="cp-item ${idx === activeIdx ? 'is-active' : ''}" data-cp-idx="${idx}" role="option">
            <span class="cp-ico">${esc(it.icon || '⌘')}</span>
            <span class="cp-main">
              <span class="cp-title">${esc(it.title)}</span>
              ${it.subtitle ? `<span class="cp-sub">${esc(it.subtitle)}</span>` : ''}
            </span>
            ${it.shortcut ? `<kbd class="cp-kbd">${esc(it.shortcut)}</kbd>` : ''}
          </button>`;
      });
      host.innerHTML = html;
      host.querySelectorAll('[data-cp-idx]').forEach((btn) => {
        btn.onmousedown = (ev) => {
          ev.preventDefault();
          runItem(Number(btn.dataset.cpIdx));
        };
      });
      const activeBtn = host.querySelector('.cp-item.is-active');
      if (activeBtn && typeof activeBtn.scrollIntoView === 'function') {
        activeBtn.scrollIntoView({ block: 'nearest' });
      }
    }

    function runItem(idx) {
      const it = items[idx];
      if (!it) return;
      close();
      try {
        if (it.kind === 'command' && typeof it.run === 'function') {
          it.run();
        } else if (typeof onSelectResult === 'function') {
          onSelectResult(it);
        }
      } catch (_e) { if (window.poDiag) window.poDiag('palette', _e); }
    }

    async function refresh(rawQ) {
      const q = String(rawQ || '').trim();
      const isEn = Boolean(isEnglish());
      const localCmds = filterLocalCommands(getCommands() || [], q).map((c) => ({
        group: isEn ? 'Quick Actions' : 'Hızlı Komutlar',
        kind: 'command',
        ...c,
      }));
      items = localCmds;
      activeIdx = 0;
      render();
      if (!q) return;

      const mySeq = ++seq;
      try {
        const proj = getProject() || '';
        const res = await api(`/api/search?q=${encodeURIComponent(q)}&project=${encodeURIComponent(proj)}&limit=20`);
        if (mySeq !== seq || !open) return;
        const remoteItems = flattenSearchResults(res, isEn);
        items = [...localCmds, ...remoteItems];
        activeIdx = 0;
        render();
      } catch (_e) { if (window.poDiag) window.poDiag('palette', _e); }
    }

    function openPalette(prefill) {
      const bd = backdrop();
      const inp = inputEl();
      if (!bd || !inp) return;
      lastFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
      open = true;
      bd.classList.remove('hidden');
      inp.value = String(prefill || '');
      inp.focus();
      inp.select();
      refresh(inp.value);
    }

    function close() {
      const bd = backdrop();
      open = false;
      if (debounceTimer) {
        clearTimeout(debounceTimer);
        debounceTimer = null;
      }
      if (bd) bd.classList.add('hidden');
      if (lastFocus && document.contains(lastFocus)) {
        try { lastFocus.focus(); } catch (_e) { if (window.poDiag) window.poDiag('palette', _e); }
      }
      lastFocus = null;
    }

    function bind() {
      const bd = backdrop();
      const inp = inputEl();
      if (!bd || !inp) return;
      bd.addEventListener('click', (e) => {
        if (e.target === bd) close();
      });
      inp.addEventListener('input', () => {
        const val = inp.value;
        if (debounceTimer) clearTimeout(debounceTimer);
        debounceTimer = setTimeout(() => refresh(val), 110);
      });
      inp.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') {
          e.preventDefault();
          close();
          return;
        }
        if (e.key === 'ArrowDown') {
          e.preventDefault();
          if (items.length) {
            activeIdx = (activeIdx + 1) % items.length;
            render();
          }
          return;
        }
        if (e.key === 'ArrowUp') {
          e.preventDefault();
          if (items.length) {
            activeIdx = (activeIdx - 1 + items.length) % items.length;
            render();
          }
          return;
        }
        if (e.key === 'Enter') {
          e.preventDefault();
          runItem(activeIdx);
        }
      });
      document.addEventListener('keydown', (e) => {
        if (open && e.key === 'Escape') {
          e.preventDefault();
          close();
          return;
        }
        if ((e.ctrlKey || e.metaKey) && String(e.key || '').toLowerCase() === 'k') {
          e.preventDefault();
          if (open) close();
          else openPalette('');
        }
      });
    }

    return { bind, open: openPalette, close, isOpen: () => open };
  }

  const exportsObj = {
    filterLocalCommands,
    flattenSearchResults,
    createPaletteController,
  };

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = exportsObj;
  }
  if (root) {
    root.PolyOfficePalette = exportsObj;
  }
})(typeof window !== 'undefined' ? window : globalThis);

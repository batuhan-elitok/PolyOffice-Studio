/* PolyOffice Studio — Inline Editable & Copyable Prompt Canvas Cards */
(() => {
  'use strict';

  function escHtml(s) {
    return String(s ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function statsText(val, isEn) {
    const s = String(val || '');
    const chars = s.length;
    const words = s.trim() ? s.trim().split(/\s+/).length : 0;
    return isEn ? `${chars} chars · ${words} words` : `${chars} kar · ${words} kelime`;
  }

  function autoResize(ta) {
    if (!ta) return;
    ta.style.height = 'auto';
    const next = Math.min(520, Math.max(88, ta.scrollHeight + 4));
    ta.style.height = `${next}px`;
  }

  function buildCanvasHtml(rawText, { isEn = false, title = '' } = {}) {
    const clean = String(rawText || '').replace(/^\n+|\n+$/g, '');
    const badge = title || (isEn ? 'Prompt Canvas' : 'Prompt Canvas');
    return `
      <div class="po-canvas-card" data-po-canvas="1">
        <div class="po-canvas-head">
          <span class="po-canvas-badge">✦ ${escHtml(badge)}</span>
          <span class="po-canvas-stats mono">${escHtml(statsText(clean, isEn))}</span>
          <div class="po-canvas-btns">
            <button type="button" class="po-canvas-btn" data-canvas-reset="1" title="${isEn ? 'Restore original' : 'İlk taslağa dön'}">↺ ${isEn ? 'Reset' : 'Sıfırla'}</button>
            <button type="button" class="po-canvas-btn" data-canvas-send="1" title="${isEn ? 'Insert into composer' : 'Mesaj kutusuna aktar'}">▶ ${isEn ? 'Use' : 'Gönder'}</button>
            <button type="button" class="po-canvas-btn is-primary" data-canvas-copy="1">📋 ${isEn ? 'Copy' : 'Kopyala'}</button>
          </div>
        </div>
        <textarea class="po-canvas-textarea" spellcheck="false" data-canvas-orig="${escHtml(clean)}">${escHtml(clean)}</textarea>
      </div>`;
  }

  function wireOneCard(card, storageKey, { toast, goalInput, autoSizeGoalInput, curLang } = {}) {
    if (!card || card.dataset.poCanvasWired) return;
    card.dataset.poCanvasWired = '1';
    const isEn = Boolean(curLang && curLang() === 'en');
    const ta = card.querySelector('.po-canvas-textarea');
    const statsEl = card.querySelector('.po-canvas-stats');
    const copyBtn = card.querySelector('[data-canvas-copy]');
    const resetBtn = card.querySelector('[data-canvas-reset]');
    const sendBtn = card.querySelector('[data-canvas-send]');
    if (!ta) return;

    const orig = ta.getAttribute('data-canvas-orig') ?? ta.value;
    if (storageKey) {
      try {
        const saved = sessionStorage.getItem(storageKey);
        if (saved !== null) ta.value = saved;
      } catch (err) {
        if (window.poDiag) window.poDiag('prompt_canvas', err);
      }
    }
    const sync = () => {
      autoResize(ta);
      if (statsEl) statsEl.textContent = statsText(ta.value, isEn);
      if (storageKey) {
        try {
          sessionStorage.setItem(storageKey, ta.value);
        } catch (err) {
          if (window.poDiag) window.poDiag('prompt_canvas', err);
        }
      }
    };
    ta.addEventListener('input', sync);
    autoResize(ta);
    if (statsEl) statsEl.textContent = statsText(ta.value, isEn);

    if (resetBtn) {
      resetBtn.onclick = () => {
        ta.value = orig;
        sync();
        if (toast) toast(isEn ? 'Restored original draft.' : 'İlk taslağa dönüldü.', 'ok', 2000);
      };
    }
    if (sendBtn) {
      sendBtn.onclick = () => {
        if (!goalInput) return;
        goalInput.value = ta.value;
        if (autoSizeGoalInput) autoSizeGoalInput();
        goalInput.focus();
        if (toast) toast(isEn ? 'Prompt loaded into input.' : 'Prompt mesaj kutusuna aktarıldı.', 'ok', 2200);
      };
    }
    if (copyBtn) {
      copyBtn.onclick = async () => {
        try {
          if (navigator.clipboard && navigator.clipboard.writeText) {
            await navigator.clipboard.writeText(ta.value);
          } else {
            ta.select();
            document.execCommand('copy');
          }
          const prev = copyBtn.textContent;
          copyBtn.textContent = isEn ? '✓ Copied!' : '✓ Kopyalandı!';
          setTimeout(() => { copyBtn.textContent = prev; }, 1600);
          if (toast) toast(isEn ? 'Edited prompt copied.' : 'Düzenlenen prompt kopyalandı.', 'ok', 2200);
        } catch (err) {
          if (window.poDiag) window.poDiag('prompt_canvas', err);
          if (toast) toast(isEn ? 'Copy failed.' : 'Kopyalama başarısız.', 'err');
        }
      };
    }
  }

  function wire(container, opts = {}) {
    if (!container) return;
    const isEn = Boolean(opts.curLang && opts.curLang() === 'en');

    // Auto-elevate assistant replies directly following a `/prompt` user message when the model omitted ```prompt fence
    const turns = Array.from(container.querySelectorAll('article.chat-turn-user, article.chat-turn-assistant'));
    for (let i = 1; i < turns.length; i += 1) {
      const prev = turns[i - 1];
      const cur = turns[i];
      if (!prev.classList.contains('chat-turn-user') || !cur.classList.contains('chat-turn-assistant')) continue;
      if (cur.querySelector('.po-canvas-card')) continue;
      const userTxt = (prev.querySelector('.chat-user-text, .chat-turn-body')?.textContent || '').trim();
      if (!/(?:^|\s)[/$]prompt(?:\s|$)/i.test(userTxt)) continue;
      const body = cur.querySelector('.chat-turn-body');
      if (!body || body.dataset.poCanvasPromoted) continue;
      const rawTxt = (body.innerText || '').trim();
      if (rawTxt.length >= 24) {
        body.dataset.poCanvasPromoted = '1';
        body.innerHTML = buildCanvasHtml(rawTxt, { isEn });
      }
    }

    // Wire all canvas cards
    container.querySelectorAll('.po-canvas-card').forEach((card, idx) => {
      const msgEl = card.closest('[data-msg-id]');
      const mid = msgEl ? msgEl.getAttribute('data-msg-id') : `b${idx}`;
      wireOneCard(card, `po_canvas_${mid}_${idx}`, opts);
    });

    // Wire 1-click "✦ Düzenle" promote button on standard code blocks
    container.querySelectorAll('[data-promote-canvas]').forEach((btn) => {
      if (btn.dataset.poPromoteWired) return;
      btn.dataset.poPromoteWired = '1';
      btn.onclick = () => {
        const wrap = btn.closest('.code-block-wrap');
        const codeEl = wrap?.querySelector('pre code');
        if (!wrap || !codeEl) return;
        const lang = (wrap.querySelector('.code-lang-tag')?.textContent || '').trim();
        const raw = codeEl.textContent || '';
        const holder = document.createElement('div');
        holder.innerHTML = buildCanvasHtml(raw, { isEn, title: lang && lang !== 'kod' ? `Canvas · ${lang}` : 'Prompt Canvas' });
        const card = holder.firstElementChild;
        wrap.replaceWith(card);
        wireOneCard(card, '', opts);
        card.querySelector('.po-canvas-textarea')?.focus();
      };
    });
  }

  window.POPromptCanvas = { buildCanvasHtml, wire };
})();

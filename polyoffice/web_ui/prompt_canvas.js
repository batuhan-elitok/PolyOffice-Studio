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

  function statsText(val, isEn, isCode = false) {
    const s = String(val || '');
    const chars = s.length;
    if (isCode) {
      const lines = s ? s.split(/\r?\n/).length : 0;
      return isEn ? `${lines} lines · ${chars} chars` : `${lines} satır · ${chars} kar`;
    }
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
    const isCode = card.getAttribute('data-canvas-kind') === 'code' || card.classList.contains('is-code-canvas');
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
      if (statsEl) statsEl.textContent = statsText(ta.value, isEn, isCode);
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
    if (statsEl) statsEl.textContent = statsText(ta.value, isEn, isCode);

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
        if (toast) toast(isEn ? 'Loaded into composer.' : 'Metin mesaj kutusuna aktarıldı.', 'ok', 2200);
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
          const msg = isCode
            ? (isEn ? 'Code copied.' : 'Kod kopyalandı.')
            : (isEn ? 'Edited draft copied.' : 'Düzenlenen metin kopyalandı.');
          if (toast) toast(msg, 'ok', 2200);
        } catch (err) {
          if (window.poDiag) window.poDiag('prompt_canvas', err);
          if (toast) toast(isEn ? 'Copy failed.' : 'Kopyalama başarısız.', 'err');
        }
      };
    }
  }

  function extractUserTurnText(userEl) {
    if (!userEl) return '';
    const explicit = userEl.querySelector('.chat-user-text, .chat-turn-body');
    if (explicit) return (explicit.textContent || '').trim();
    const parts = [];
    for (const child of Array.from(userEl.children || [])) {
      if (child.classList.contains('chat-turn-user-meta') || child.classList.contains('msg-attachments-row')) continue;
      const t = (child.textContent || '').trim();
      if (t) parts.push(t);
    }
    return parts.join('\n').trim() || (userEl.textContent || '').trim();
  }

  function wire(container, opts = {}) {
    if (!container) return;
    const isEn = Boolean(opts.curLang && opts.curLang() === 'en');

    // Auto-elevate assistant replies directly following prompt / WhatsApp / message / email / announcement / humanize requests
    // when the model returned plain prose without a fenced Canvas block
    const COPYABLE_REQ_RE = /(?:^|\s)[/$](?:prompt|humanize)(?:\s|$)|(?:^|[\s.,!?:;'"()\-])(?:wp(?:'?y[ea]|'?d[ea]n?)?|whatsapp(?:'?[ae])?|telegram(?:'?[ae])?|sms|e-?posta|mail|mesaj[ıiu]?|duyuru(?:su)?|caption|a[çc][ıi]klama|metin|taslak|prompt)[\s\S]{0,90}(?:yaz|olu[şs]tur|haz[ıi]rla|[çc]evir|d[üu]zenle|ver|at|g[öo]nder|[çc][ıi]kar|[üu]ret)/i;
    const turns = Array.from(container.querySelectorAll('.chat-turn-user, .chat-turn-assistant, .obs-msg.user, .obs-msg.assistant'));
    for (let i = 1; i < turns.length; i += 1) {
      const prev = turns[i - 1];
      const cur = turns[i];
      const isUser = prev.classList.contains('chat-turn-user') || prev.classList.contains('user');
      const isAsst = cur.classList.contains('chat-turn-assistant') || cur.classList.contains('assistant');
      if (!isUser || !isAsst) continue;
      if (cur.classList.contains('is-live') || cur.querySelector('.obs-live-head')) continue;
      if (cur.querySelector('.po-canvas-card')) continue;
      const userTxt = extractUserTurnText(prev);
      if (!COPYABLE_REQ_RE.test(userTxt)) continue;
      const body = cur.querySelector('.chat-turn-body, .obs-msg-body');
      if (!body || body.dataset.poCanvasPromoted) continue;
      const rawTxt = (body.innerText || body.textContent || '').trim();
      if (rawTxt.length >= 20) {
        let title = isEn ? 'Editable Draft' : 'Mesaj Taslağı';
        if (/(?:^|\s)[/$]prompt(?:\s|$)|\bprompt\b/i.test(userTxt)) title = 'Prompt Canvas';
        else if (/(?:^|[\s.,!?:;'"()\-])(?:wp(?:'?y[ea])?|whatsapp)/i.test(userTxt)) title = isEn ? 'WhatsApp Message' : 'WhatsApp Mesajı';
        else if (/(?:^|[\s.,!?:;'"()\-])(?:e-?posta|mail)/i.test(userTxt)) title = isEn ? 'Email Draft' : 'E-posta Taslağı';
        else if (/(?:^|[\s.,!?:;'"()\-])duyuru/i.test(userTxt)) title = isEn ? 'Announcement' : 'Duyuru Taslağı';
        else if (/(?:^|[\s.,!?:;'"()\-])(?:caption|a[çc][ıi]klama)/i.test(userTxt)) title = isEn ? 'Caption Draft' : 'Açıklama / Caption';
        body.dataset.poCanvasPromoted = '1';
        body.innerHTML = buildCanvasHtml(rawTxt, { isEn, title });
      }
    }

    // Wire all canvas cards
    container.querySelectorAll('.po-canvas-card').forEach((card, idx) => {
      const msgEl = card.closest('[data-msgid], [data-msg-id]');
      const mid = msgEl ? (msgEl.getAttribute('data-msgid') || msgEl.getAttribute('data-msg-id')) : `b${idx}`;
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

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

  function highlightCodeHtml(rawCode, langRaw) {
    const lang = String(langRaw || '').toLowerCase();
    const src = String(rawCode || '');
    const tokens = [];
    const stash = (cls, txt) => {
      const idx = tokens.length;
      tokens.push(`<span class="po-hl-${cls}">${escHtml(txt)}</span>`);
      return `\u0000HL${idx}\u0000`;
    };
    let s = src;
    // Comments & strings tokenized in a single left-to-right pass so URLs (//), hex (#), decrements (--),
    // and HTML comments inside attribute quotes are never corrupted or leaked as placeholders.
    if (lang === 'html' || lang === 'xml' || lang === 'svg') {
      s = s.replace(
        /(<!--[\s\S]*?-->)|(<\/?[a-zA-Z][a-zA-Z0-9:-]*)|(\s[a-zA-Z_:][-a-zA-Z0-9_:.]*(?==))|("[^"\r\n]*"|'[^'\r\n]*')/g,
        (m, cmtTok, tagTok, attrTok, strTok) => {
          if (cmtTok) return stash('cmt', m);
          if (tagTok) return stash('kw', m);
          if (strTok) return stash('str', m);
          if (attrTok) return ' ' + stash('attr', m.trim());
          return m;
        }
      );
    } else {
      const hashLangs = new Set(['py', 'python', 'sh', 'bash', 'zsh', 'shell', 'yaml', 'yml', 'toml', 'rb', 'ruby', 'perl', 'r', 'dockerfile', 'makefile', 'ini', 'conf', 'ps1', 'powershell']);
      const dashLangs = new Set(['sql', 'lua', 'haskell', 'hs', 'vhdl']);
      const cssLangs = new Set(['css', 'scss', 'less']);
      const cStyleLangs = new Set(['js', 'jsx', 'ts', 'tsx', 'mjs', 'cjs', 'json', 'jsonc', 'c', 'cc', 'cpp', 'cxx', 'h', 'hpp', 'java', 'cs', 'go', 'rs', 'rust', 'swift', 'kt', 'kotlin', 'php', 'verilog', 'sv', 'systemverilog', 'v', 'dart']);
      let cmtPat = '\\/\\*[\\s\\S]*?\\*\\/|\\/\\/[^\\n]*|^[ \\t]*#[^\\n]*';
      if (hashLangs.has(lang)) cmtPat = '#[^\\n]*';
      else if (dashLangs.has(lang)) cmtPat = '\\/\\*[\\s\\S]*?\\*\\/|--[^\\n]*';
      else if (cssLangs.has(lang)) cmtPat = lang === 'css' ? '\\/\\*[\\s\\S]*?\\*\\/' : '\\/\\*[\\s\\S]*?\\*\\/|\\/\\/[^\\n]*';
      else if (cStyleLangs.has(lang)) cmtPat = '\\/\\*[\\s\\S]*?\\*\\/|\\/\\/[^\\n]*';
      const strOrCmtRe = new RegExp(
        '("""[\\s\\S]*?"""|\'\'\'[\\s\\S]*?\'\'\'|"(?:\\\\.|[^"\\\\\\r\\n])*"|\'(?:\\\\.|[^\'\\\\\\r\\n])*\'|`(?:\\\\.|[^`\\\\])*`)|(' + cmtPat + ')',
        'gm'
      );
      s = s.replace(strOrCmtRe, (m, strTok) => stash(strTok !== undefined ? 'str' : 'cmt', m));
      s = escHtml(s);
      s = s.replace(/\b(def|class|return|import|from|as|if|elif|else|for|while|try|except|finally|with|async|await|yield|pass|break|continue|raise|lambda|in|is|not|and|or|None|True|False|function|const|let|var|export|default|new|switch|case|throw|catch|typeof|null|undefined|true|false|module|endmodule|wire|reg|logic|input|output|always|posedge|negedge|begin|end|assign|SELECT|FROM|WHERE|INSERT|UPDATE|DELETE|CREATE|TABLE|JOIN|ORDER|BY|GROUP|LIMIT)\b/g, '<span class="po-hl-kw">$1</span>');
      s = s.replace(/\b(\d+(?:\.\d+)?)\b/g, '<span class="po-hl-num">$1</span>');
      return s.replace(/\u0000HL(\d+)\u0000/g, (_, i) => tokens[Number(i)] || '');
    }
    s = escHtml(s);
    return s.replace(/\u0000HL(\d+)\u0000/g, (_, i) => tokens[Number(i)] || '');
  }

  function detectCodeLang(card) {
    const badge = (card?.querySelector('.po-canvas-badge')?.textContent || '').trim();
    const m = badge.match(/·\s*([a-zA-Z0-9_+-]+)/);
    return m ? m[1].toLowerCase() : '';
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
    const lineCount = String(ta.value || '').split(/\r?\n/).length;
    const isCodeTa = ta.classList.contains('is-code');
    const lineFloor = Math.min(520, lineCount * (isCodeTa ? 20 : 22) + (isCodeTa ? 34 : 28));
    const extra = isCodeTa || ta.scrollWidth > ta.clientWidth ? 18 : 6;
    const measured = ta.scrollHeight > 0 ? ta.scrollHeight + extra : 0;
    const next = Math.min(520, Math.max(96, lineFloor, measured));
    ta.style.height = `${next}px`;
  }

  function buildCanvasHtml(rawText, { isEn = false, title = '', isCode = false } = {}) {
    const clean = String(rawText || '').replace(/^\n+|\n+$/g, '');
    const badge = title || (isEn ? 'Prompt Canvas' : 'Prompt Canvas');
    const cardCls = isCode ? 'po-canvas-card is-code-canvas' : 'po-canvas-card';
    const kindAttr = isCode ? ' data-canvas-kind="code"' : '';
    const taCls = isCode ? 'po-canvas-textarea is-code' : 'po-canvas-textarea';
    return `
      <div class="${cardCls}" data-po-canvas="1"${kindAttr}>
        <div class="po-canvas-head">
          <span class="po-canvas-badge">✦ ${escHtml(badge)}</span>
          <span class="po-canvas-stats mono">${escHtml(statsText(clean, isEn, isCode))}</span>
          <div class="po-canvas-btns">
            <button type="button" class="po-canvas-btn" data-canvas-reset="1" title="${isEn ? 'Restore original' : 'İlk taslağa dön'}">↺ ${isEn ? 'Reset' : 'Sıfırla'}</button>
            <button type="button" class="po-canvas-btn" data-canvas-send="1" title="${isEn ? 'Insert into composer' : 'Mesaj kutusuna aktar'}">▶ ${isEn ? 'Use' : 'Gönder'}</button>
            <button type="button" class="po-canvas-btn is-primary" data-canvas-copy="1">📋 ${isEn ? 'Copy' : 'Kopyala'}</button>
          </div>
        </div>
        <textarea class="${taCls}" spellcheck="false" data-canvas-orig="${escHtml(clean)}">${escHtml(clean)}</textarea>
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
    if (typeof requestAnimationFrame === 'function') {
      requestAnimationFrame(() => autoResize(ta));
    }
    if (statsEl) statsEl.textContent = statsText(ta.value, isEn, isCode);

    // For code cards: add Syntax Highlight view toggle + sandboxed HTML/SVG Live Preview
    if (isCode) {
      const lang = detectCodeLang(card);
      const btnsBar = card.querySelector('.po-canvas-btns');
      if (btnsBar && !btnsBar.querySelector('[data-canvas-hl]')) {
        const hlBtn = document.createElement('button');
        hlBtn.type = 'button';
        hlBtn.className = 'po-canvas-btn';
        hlBtn.setAttribute('data-canvas-hl', '1');
        hlBtn.textContent = isEn ? '🎨 Highlight' : '🎨 Renkli';
        btnsBar.insertBefore(hlBtn, btnsBar.firstChild);

        const hlPre = document.createElement('pre');
        hlPre.className = 'po-canvas-hl-view hidden';
        card.appendChild(hlPre);

        let previewFrame = null;
        let previewBtn = null;
        if (lang === 'html' || lang === 'svg') {
          previewBtn = document.createElement('button');
          previewBtn.type = 'button';
          previewBtn.className = 'po-canvas-btn';
          previewBtn.setAttribute('data-canvas-preview', '1');
          previewBtn.textContent = isEn ? '▶ Preview' : '▶ Önizle';
          btnsBar.insertBefore(previewBtn, hlBtn.nextSibling);

          previewFrame = document.createElement('iframe');
          previewFrame.className = 'po-canvas-preview-frame hidden';
          previewFrame.setAttribute('sandbox', '');
          previewFrame.setAttribute('title', isEn ? 'Sandboxed Preview' : 'Korumalı Önizleme');
          card.appendChild(previewFrame);

          previewBtn.onclick = () => {
            const show = previewFrame.classList.contains('hidden');
            hlPre.classList.add('hidden');
            hlBtn.textContent = isEn ? '🎨 Highlight' : '🎨 Renkli';
            if (show) {
              const docHtml = lang === 'svg'
                ? `<!doctype html><html><body style="margin:0;display:flex;align-items:center;justify-content:center;min-height:100vh;background:#0f172a;">${ta.value}</body></html>`
                : ta.value;
              previewFrame.setAttribute('srcdoc', docHtml);
              previewFrame.classList.remove('hidden');
              ta.classList.add('hidden');
              previewBtn.textContent = isEn ? '✎ Code' : '✎ Kod';
            } else {
              previewFrame.classList.add('hidden');
              ta.classList.remove('hidden');
              previewBtn.textContent = isEn ? '▶ Preview' : '▶ Önizle';
            }
          };
        }

        hlBtn.onclick = () => {
          const show = hlPre.classList.contains('hidden');
          if (previewFrame) {
            previewFrame.classList.add('hidden');
            if (previewBtn) previewBtn.textContent = isEn ? '▶ Preview' : '▶ Önizle';
          }
          if (show) {
            hlPre.innerHTML = `<code>${highlightCodeHtml(ta.value, lang)}</code>`;
            hlPre.classList.remove('hidden');
            ta.classList.add('hidden');
            hlBtn.textContent = isEn ? '✎ Edit' : '✎ Düzenle';
          } else {
            hlPre.classList.add('hidden');
            ta.classList.remove('hidden');
            hlBtn.textContent = isEn ? '🎨 Highlight' : '🎨 Renkli';
            ta.focus();
          }
        };
      }
    }

    if (resetBtn) {
      resetBtn.textContent = `↺ ${isEn ? 'Reset' : 'Sıfırla'}`;
      resetBtn.onclick = () => {
        ta.value = orig;
        sync();
        if (toast) toast(isEn ? 'Restored original draft.' : 'İlk taslağa dönüldü.', 'ok', 2000);
      };
    }
    if (sendBtn) {
      sendBtn.textContent = `▶ ${isEn ? 'Use' : 'Gönder'}`;
      sendBtn.onclick = () => {
        if (!goalInput) return;
        goalInput.value = ta.value;
        if (autoSizeGoalInput) autoSizeGoalInput();
        goalInput.focus();
        if (toast) toast(isEn ? 'Loaded into composer.' : 'Metin mesaj kutusuna aktarıldı.', 'ok', 2200);
      };
    }
    if (copyBtn) {
      copyBtn.textContent = `📋 ${isEn ? 'Copy' : 'Kopyala'}`;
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
        const hasLang = Boolean(lang && lang !== 'kod');
        holder.innerHTML = buildCanvasHtml(raw, { isEn, title: hasLang ? `Kod · ${lang}` : 'Prompt Canvas', isCode: hasLang });
        const card = holder.firstElementChild;
        wrap.replaceWith(card);
        wireOneCard(card, '', opts);
        card.querySelector('.po-canvas-textarea')?.focus();
      };
    });
  }

  window.POPromptCanvas = { buildCanvasHtml, wire };
})();

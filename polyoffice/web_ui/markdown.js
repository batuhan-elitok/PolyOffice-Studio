/* PolyOffice Studio — Safe HTML Escaping, Markdown Renderer & Local SVG Allowlist
 * Pure browser + Node-testable module (zero build step, CSP `script-src 'self'` compliant).
 */
(function (root) {
  'use strict';

  function esc(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function activeLocale() {
    try {
      const lang = root.PO_I18N && typeof root.PO_I18N.getLang === 'function' ? root.PO_I18N.getLang() : '';
      return String(lang || '').toLowerCase().startsWith('en') ? 'en-US' : 'tr-TR';
    } catch {
      return 'tr-TR';
    }
  }

  function fmtNum(n) {
    return Number(n || 0).toLocaleString(activeLocale());
  }

  function fmtTime(ts) {
    if (!ts) return '—';
    const d = new Date(ts * 1000);
    return d.toLocaleString(activeLocale(), { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
  }

  function inferModelFamily(modelId, fallbackFamily) {
    const m = String(modelId || '').toLowerCase();
    if (m.startsWith('claude') || m.includes('sonnet') || m.includes('opus') || m.includes('haiku')) return 'anthropic';
    if (m.startsWith('gpt-') || m.startsWith('o1') || m.startsWith('o3') || m.startsWith('o4') || m.includes('codex')) return 'openai';
    if (m.startsWith('gemini')) return 'gemini';
    return fallbackFamily || 'mock';
  }

  function famClass(family) {
    const f = String(family || '').toLowerCase();
    if (f.includes('gemini') || f.includes('google') || f.includes('antigravity')) return 'fam-gemini';
    if (f.includes('anthropic') || f.includes('claude')) return 'fam-anthropic';
    if (f.includes('openai') || f.includes('codex') || f.includes('gpt')) return 'fam-openai';
    if (f.includes('ollama')) return 'fam-ollama';
    return 'fam-mock';
  }

  function famPillClass(family) {
    const c = famClass(family);
    if (c === 'fam-gemini') return 'pill-emerald';
    if (c === 'fam-anthropic') return 'pill-violet';
    if (c === 'fam-openai') return 'pill-sky';
    if (c === 'fam-ollama') return 'pill-amber';
    return 'pill-muted';
  }

  function statePillClass(st) {
    if (st === 'completed' || st === 'approved') return 'pill-emerald';
    if (st === 'running' || st === 'dispatching') return 'pill-sky';
    if (st === 'paused' || st === 'quota_paused' || st === 'needs_review' || st === 'lab') return 'pill-amber';
    if (st === 'failed' || st === 'uncertain' || st === 'cancelled' || st === 'rejected') return 'pill-red';
    return 'pill-muted';
  }

  function formatInlineMd(rawLine) {
    // Strictly escape HTML first so no raw tags or XSS can ever render
    let s = esc(rawLine);
    const tokens = [];
    const stash = (html) => {
      const idx = tokens.length;
      tokens.push(html);
      return `\u0000T${idx}\u0000`;
    };

    // 1. Inline code spans
    s = s.replace(/`([^`\n]+)`/g, (_, code) => stash(`<code class="md-code-inline">${code}</code>`));

    // 2. Markdown links [label](https://...) — strictly http/https only (never javascript:/data:)
    s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, label, url) =>
      stash(`<a class="md-link" href="${url}" target="_blank" rel="noopener noreferrer">${label}</a>`)
    );

    // 3. Bare http/https URLs
    s = s.replace(/(https?:\/\/[^\s<>"')]+)/g, (match) => {
      let clean = match;
      let trailing = '';
      while (/[.,;:!?]$/.test(clean)) {
        trailing = clean.slice(-1) + trailing;
        clean = clean.slice(0, -1);
      }
      return stash(`<a class="md-link" href="${clean}" target="_blank" rel="noopener noreferrer">${clean}</a>`) + trailing;
    });

    // 4. Bold (**text**) and italic (*text*)
    s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    s = s.replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, '$1<em>$2</em>');

    return s.replace(/\u0000T(\d+)\u0000/g, (_, idx) => tokens[Number(idx)] || '');
  }

  function renderMarkdownSegment(text) {
    const lines = String(text || '').replace(/\r\n/g, '\n').split('\n');
    const out = [];
    let i = 0;

    const isTableSep = (ln) => /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(ln);
    const parseTableRow = (ln) =>
      ln
        .trim()
        .replace(/^\|/, '')
        .replace(/\|$/, '')
        .split('|')
        .map((c) => c.trim());

    while (i < lines.length) {
      const raw = lines[i];
      const trimmed = raw.trim();

      if (!trimmed) {
        i += 1;
        continue;
      }

      // Horizontal rule
      if (/^([-*_]){3,}$/.test(trimmed)) {
        out.push('<hr class="md-hr" />');
        i += 1;
        continue;
      }

      // Headings (# / ## / ### / ####)
      const hMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
      if (hMatch) {
        const level = Math.min(3, hMatch[1].length);
        out.push(`<div class="md-h md-h${level}">${formatInlineMd(hMatch[2])}</div>`);
        i += 1;
        continue;
      }

      // Markdown pipe tables
      if (trimmed.includes('|') && i + 1 < lines.length && isTableSep(lines[i + 1])) {
        const headers = parseTableRow(trimmed);
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].trim() && lines[i].includes('|')) {
          rows.push(parseTableRow(lines[i]));
          i += 1;
        }
        const thHtml = headers.map((h) => `<th>${formatInlineMd(h)}</th>`).join('');
        const bodyHtml = rows
          .map((r) => `<tr>${headers.map((_, idx) => `<td>${formatInlineMd(r[idx] || '')}</td>`).join('')}</tr>`)
          .join('');
        out.push(`<div class="md-table-wrap"><table class="md-table"><thead><tr>${thHtml}</tr></thead><tbody>${bodyHtml}</tbody></table></div>`);
        continue;
      }

      // Blockquote
      if (/^>\s?/.test(trimmed)) {
        const qLines = [];
        while (i < lines.length && /^>\s?/.test(lines[i].trim())) {
          qLines.push(lines[i].trim().replace(/^>\s?/, ''));
          i += 1;
        }
        out.push(`<blockquote class="md-quote">${qLines.map((l) => formatInlineMd(l)).join('<br>')}</blockquote>`);
        continue;
      }

      // Unordered list
      if (/^[-*•]\s+/.test(trimmed)) {
        const items = [];
        while (i < lines.length && /^[-*•]\s+/.test(lines[i].trim())) {
          items.push(`<li>${formatInlineMd(lines[i].trim().replace(/^[-*•]\s+/, ''))}</li>`);
          i += 1;
        }
        out.push(`<ul class="md-list">${items.join('')}</ul>`);
        continue;
      }

      // Ordered list
      if (/^\d+[.)]\s+/.test(trimmed)) {
        const items = [];
        while (i < lines.length && /^\d+[.)]\s+/.test(lines[i].trim())) {
          items.push(`<li>${formatInlineMd(lines[i].trim().replace(/^\d+[.)]\s+/, ''))}</li>`);
          i += 1;
        }
        out.push(`<ol class="md-list">${items.join('')}</ol>`);
        continue;
      }

      // Regular paragraph (group consecutive plain text lines)
      const pLines = [];
      while (i < lines.length) {
        const cur = lines[i].trim();
        if (
          !cur ||
          /^(#{1,4})\s+/.test(cur) ||
          /^([-*_]){3,}$/.test(cur) ||
          /^>\s?/.test(cur) ||
          /^[-*•]\s+/.test(cur) ||
          /^\d+[.)]\s+/.test(cur) ||
          (cur.includes('|') && i + 1 < lines.length && isTableSep(lines[i + 1]))
        ) {
          break;
        }
        pLines.push(formatInlineMd(lines[i]));
        i += 1;
      }
      if (pLines.length) {
        out.push(`<p class="md-p">${pLines.join('<br>')}</p>`);
      }
    }
    return out.join('');
  }

  function _utf8ByteLen(str) {
    if (typeof Blob !== 'undefined') return new Blob([str]).size;
    if (typeof Buffer !== 'undefined') return Buffer.byteLength(String(str), 'utf8');
    return String(str).length;
  }

  function formatRichText(text) {
    // Safe formatting: fold <<<FILE:...>>> blocks cleanly + fenced code blocks + structured Markdown
    const fileBlocks = [];
    const withFoldedFiles = String(text || '').replace(
      /<<<FILE:\s*([^\r\n>]+?)\s*>>>\r?\n([\s\S]*?)\r?\n<<<END_FILE>>>/g,
      (_, fpath, fcontent) => {
        const idx = fileBlocks.length;
        const kb = (_utf8ByteLen(fcontent) / 1024).toFixed(1);
        fileBlocks.push(
          `<details class="md-file-card"><summary>📄 ${esc(fpath.trim())} (${kb} KB — içeriği göster)</summary><pre><code>${esc(fcontent)}</code></pre></details>`
        );
        return `\n\n\u0000FILEBLOCK_${idx}\u0000\n\n`;
      }
    );

    // Gracefully close an in-flight unclosed code fence during live streaming so code never flickers
    const fenceCount = (withFoldedFiles.match(/```/g) || []).length;
    const balancedSource = fenceCount % 2 === 1 ? `${withFoldedFiles}\n\`\`\`` : withFoldedFiles;

    const parts = balancedSource.split(/(```[\s\S]*?```)/g);
    const rendered = parts
      .map((part) => {
        if (part.startsWith('```') && part.endsWith('```')) {
          const langMatch = part.slice(3, -3).match(/^([a-zA-Z0-9_+-]*)\r?\n/);
          const lang = langMatch ? langMatch[1] : '';
          const inner = langMatch ? part.slice(3 + langMatch[0].length, -3) : part.slice(3, -3);
          const lowLang = lang.toLowerCase();
          const cleanInner = inner.replace(/^\n+|\n+$/g, '');
          const chars = cleanInner.length;
          const words = cleanInner.trim() ? cleanInner.trim().split(/\s+/).length : 0;
          const linesN = cleanInner ? cleanInner.split(/\r?\n/).length : 0;
          const proseLabels = {
            prompt: '✦ Prompt Canvas',
            canvas: '✦ Canvas',
            mesaj: '✦ Mesaj Taslağı',
            message: '✦ Mesaj Taslağı',
            whatsapp: '✦ WhatsApp Mesajı',
            wp: '✦ WhatsApp Mesajı',
            email: '✦ E-posta Taslağı',
            mail: '✦ E-posta Taslağı',
            duyuru: '✦ Duyuru Taslağı',
            caption: '✦ Açıklama / Caption',
            taslak: '✦ Metin Taslağı',
            draft: '✦ Metin Taslağı',
            text: '✦ Metin Canvas',
            txt: '✦ Metin Canvas',
          };
          if (proseLabels[lowLang]) {
            return `<div class="po-canvas-card" data-po-canvas="1"><div class="po-canvas-head"><span class="po-canvas-badge">${esc(proseLabels[lowLang])}</span><span class="po-canvas-stats mono">${chars} kar · ${words} kelime</span><div class="po-canvas-btns"><button type="button" class="po-canvas-btn" data-canvas-reset="1" title="İlk taslağa dön">↺ Sıfırla</button><button type="button" class="po-canvas-btn" data-canvas-send="1" title="Mesaj kutusuna aktar">▶ Gönder</button><button type="button" class="po-canvas-btn is-primary" data-canvas-copy="1">📋 Kopyala</button></div></div><textarea class="po-canvas-textarea" spellcheck="false" data-canvas-orig="${esc(cleanInner)}">${esc(cleanInner)}</textarea></div>`;
          }
          const codeBadge = lang ? `✦ Kod · ${lang}` : '✦ Kod / Metin';
          return `<div class="code-block-wrap"><div class="po-canvas-card is-code-canvas" data-po-canvas="1" data-canvas-kind="code"><div class="po-canvas-head"><span class="po-canvas-badge code-lang-tag">${esc(codeBadge)}</span><span class="po-canvas-stats mono">${linesN} satır · ${chars} kar</span><div class="po-canvas-btns"><button type="button" class="po-canvas-btn" data-canvas-reset="1" title="İlk haline dön">↺ Sıfırla</button><button type="button" class="po-canvas-btn" data-canvas-send="1" title="Mesaj kutusuna aktar">▶ Gönder</button><button type="button" class="po-canvas-btn is-primary code-copy-btn" data-canvas-copy="1">📋 Kopyala</button></div></div><textarea class="po-canvas-textarea is-code" spellcheck="false" data-canvas-orig="${esc(cleanInner)}">${esc(cleanInner)}</textarea></div></div>`;
        }
        return renderMarkdownSegment(part);
      })
      .join('');

    return rendered.replace(/<p class="md-p">\u0000FILEBLOCK_(\d+)\u0000<\/p>|\u0000FILEBLOCK_(\d+)\u0000/g, (_, a, b) => {
      const idx = Number(a ?? b);
      return fileBlocks[idx] || '';
    });
  }

  function sanitizeLocalQrSvg(svgStr) {
    // Allowlist sanitizer for locally generated QR SVG (permits ONLY <svg>, <g>, <rect>, <path>; zero scripts/events/URIs)
    const raw = String(svgStr || '').trim();
    if (!raw || !raw.startsWith('<svg') || !raw.endsWith('</svg>')) return '';
    if (/(<script|<foreignObject|<use|<iframe|<object|<embed|\bon[a-z]+\s*=|javascript:|data:)/i.test(raw)) {
      return '';
    }
    // Verify every tag name inside is strictly svg, g, rect, or path
    const tags = raw.match(/<\/?\s*([a-zA-Z0-9:-]+)/g) || [];
    for (const t of tags) {
      const name = t.replace(/^<\/?\s*/, '').toLowerCase();
      if (name !== 'svg' && name !== 'g' && name !== 'rect' && name !== 'path') return '';
    }
    return raw;
  }

  function extractUrls(text) {
    const raw = String(text || '');
    const seen = new Set();
    const out = [];
    const re = /https?:\/\/[^\s<>"')\]]+/gi;
    let m;
    while ((m = re.exec(raw)) !== null) {
      let clean = m[0];
      while (/[.,;:!?]$/.test(clean)) clean = clean.slice(0, -1);
      if (clean && !seen.has(clean)) {
        seen.add(clean);
        out.push(clean);
      }
    }
    return out;
  }

  function formatUserTextWithLinks(text) {
    // Antigravity-style luminous blue clickable links inside user chat bubbles (strictly HTML-escaped!)
    const s = esc(String(text || ''));
    const linked = s.replace(/(https?:\/\/[^\s<>"')\]]+)/gi, (match) => {
      let clean = match;
      let trailing = '';
      while (/[.,;:!?]$/.test(clean)) {
        trailing = clean.slice(-1) + trailing;
        clean = clean.slice(0, -1);
      }
      let shortLbl = clean.replace(/^https?:\/\//i, '');
      if (shortLbl.length > 56) shortLbl = shortLbl.slice(0, 53) + '…';
      return `<a class="md-link md-link-pill" href="${clean}" target="_blank" rel="noopener noreferrer" title="${clean}">🔗 ${shortLbl} ↗</a>${trailing}`;
    });
    return linked.replace(/\n/g, '<br>');
  }

  const api = {
    esc,
    fmtNum,
    fmtTime,
    inferModelFamily,
    famClass,
    famPillClass,
    statePillClass,
    formatInlineMd,
    renderMarkdownSegment,
    formatRichText,
    sanitizeLocalQrSvg,
    extractUrls,
    formatUserTextWithLinks,
  };

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.PolyOfficeMd = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);

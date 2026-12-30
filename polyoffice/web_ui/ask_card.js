/* PolyOffice Studio — Interactive Multiple-Choice Question Cards (`ask_question`) */
(() => {
  'use strict';

  function escHtml(s) {
    return String(s ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function isRecommendedOption(opt) {
    return /\((?:önerilen|recommended)\)/i.test(String(opt || ''));
  }

  function renderCardHtml(msgId, questions, { isEn = false, answeredSummary = '' } = {}) {
    if (!Array.isArray(questions) || !questions.length) return '';
    if (answeredSummary) {
      return `
        <div class="po-ask-card is-answered" data-ask-msgid="${escHtml(msgId)}">
          <div class="po-ask-head">
            <span class="po-ask-badge is-done">✓ ${isEn ? 'Selection Sent' : 'Seçim Gönderildi'}</span>
            <span class="po-ask-sub">${escHtml(answeredSummary)}</span>
          </div>
        </div>`;
    }
    const singleQuestion = questions.length === 1;
    const blocks = questions.map((q, qi) => {
      const qTxt = escHtml(q.question || '');
      const multi = Boolean(q.multi);
      const inputType = multi ? 'checkbox' : 'radio';
      const nameAttr = `po_ask_${escHtml(msgId)}_${qi}`;
      const opts = (q.options || []).map((opt, oi) => {
        const optRaw = String(opt || '');
        const rec = isRecommendedOption(optRaw);
        const cleanLbl = escHtml(optRaw.replace(/\s*\((?:önerilen|recommended)\)\s*/ig, ' ').trim() || optRaw);
        const optVal = escHtml(optRaw);
        const recBadge = rec
          ? `<span class="po-ask-rec">${isEn ? 'Recommended' : 'Önerilen'}</span>`
          : '';
        return `
          <label class="po-ask-opt" data-opt-index="${oi + 1}">
            <input type="${inputType}" name="${nameAttr}" value="${optVal}" data-qi="${qi}" data-oi="${oi}" />
            <span class="po-ask-num">${oi + 1}</span>
            <span class="po-ask-opt-txt">${cleanLbl}</span>
            ${recBadge}
          </label>`;
      }).join('');
      const multiHint = multi ? `<span class="po-ask-multi-pill">${isEn ? 'Multi-select' : 'Çoklu seçim'}</span>` : '';
      return `
        <div class="po-ask-q" data-qi="${qi}" data-multi="${multi ? '1' : '0'}" data-qtext="${qTxt}">
          <div class="po-ask-q-title">${qi + 1}. ${qTxt} ${multiHint}</div>
          <div class="po-ask-opts">${opts}</div>
          <input type="text" class="po-ask-other" data-qi="${qi}" placeholder="${isEn ? 'Other (optional custom answer)…' : 'Diğer (isteğe bağlı özel yanıt)…'}" />
        </div>`;
    }).join('');

    const keyHint = singleQuestion
      ? (isEn ? 'Keys 1–6 to pick · Enter to send' : '1–6 tuşları ile hızlı seç · Enter ile gönder')
      : (isEn ? 'Pick choices then click Submit' : 'Seçimlerini yapıp gönder');

    return `
      <div class="po-ask-card" data-ask-msgid="${escHtml(msgId)}" tabindex="0">
        <div class="po-ask-head">
          <span class="po-ask-badge">✦ ${isEn ? 'Interactive Selection' : 'Etkileşimli Seçim'}</span>
          <span class="po-ask-sub">${escHtml(keyHint)}</span>
        </div>
        ${blocks}
        <div class="po-ask-actions">
          <button type="button" class="btn btn-ghost po-ask-skip" data-ask-skip="${escHtml(msgId)}">
            ${isEn ? 'Skip / Type below' : 'Geç / Aşağıdan yaz'}
          </button>
          <button type="button" class="btn btn-primary po-ask-submit" data-ask-submit="${escHtml(msgId)}">
            ${isEn ? 'Submit & Continue →' : 'Gönder & Devam Et →'}
          </button>
        </div>
      </div>`;
  }

  function wireCards(container, { api, state, toast, loadChat, curLang } = {}) {
    if (!container) return;
    container.querySelectorAll('.po-ask-card').forEach((card) => {
      if (card.dataset.poAskCardWired) return;
      card.dataset.poAskCardWired = '1';

      // Visual selected state sync on change
      const syncSelectedStyles = () => {
        card.querySelectorAll('.po-ask-opt').forEach((lbl) => {
          const inp = lbl.querySelector('input');
          lbl.classList.toggle('is-selected', Boolean(inp && inp.checked));
        });
      };
      card.querySelectorAll('.po-ask-opt input').forEach((inp) => {
        inp.addEventListener('change', syncSelectedStyles);
      });

      // Keyboard shortcuts (1-6 quick select on single-question cards, Enter submits)
      card.addEventListener('keydown', (ev) => {
        if (card.classList.contains('is-answered')) return;
        const tag = (ev.target?.tagName || '').toLowerCase();
        if (ev.key === 'Enter' && tag !== 'button') {
          ev.preventDefault();
          card.querySelector('.po-ask-submit')?.click();
          return;
        }
        if (tag === 'input' && ev.target.type === 'text') return;
        if (/^[1-6]$/.test(ev.key) && card.querySelectorAll('.po-ask-q').length === 1) {
          const opt = card.querySelector(`.po-ask-opt[data-opt-index="${ev.key}"] input`);
          if (opt) {
            ev.preventDefault();
            if (opt.type === 'checkbox') opt.checked = !opt.checked;
            else opt.checked = true;
            syncSelectedStyles();
          }
        }
      });

      const skipBtn = card.querySelector('.po-ask-skip');
      if (skipBtn) {
        skipBtn.onclick = () => {
          card.classList.add('is-answered');
          const inp = document.getElementById('goalInput');
          if (inp) inp.focus();
        };
      }

      const btn = card.querySelector('.po-ask-submit');
      if (!btn || btn.dataset.poAskWired) return;
      btn.dataset.poAskWired = '1';
      btn.onclick = async () => {
        const msgId = btn.getAttribute('data-ask-submit') || '';
        if (!state?.activeChatId) return;
        const answers = [];
        card.querySelectorAll('.po-ask-q').forEach((qEl) => {
          const qText = qEl.getAttribute('data-qtext') || '';
          const multi = qEl.getAttribute('data-multi') === '1';
          const checked = [...qEl.querySelectorAll('input:checked')].map((el) => el.value);
          const otherVal = (qEl.querySelector('.po-ask-other')?.value || '').trim();
          if (otherVal) checked.push(otherVal);
          if (checked.length) {
            answers.push({ question: qText, answer: multi ? checked : checked[0] });
          }
        });
        const isEn = curLang && curLang() === 'en';
        if (!answers.length) {
          if (toast) toast(isEn ? 'Select at least one option first.' : 'Önce en az bir seçenek işaretle.', 'warn');
          return;
        }
        btn.disabled = true;
        btn.textContent = isEn ? 'Resuming…' : 'Devam ediyor…';
        try {
          await api(`/api/chats/${encodeURIComponent(state.activeChatId)}/agent/answer`, {
            method: 'POST',
            body: {
              project: state.project,
              message_id: msgId,
              answers,
              confirmed: true,
            },
          });
          const summaryTxt = answers.map((a) => Array.isArray(a.answer) ? a.answer.join(', ') : a.answer).join(' · ');
          card.classList.add('is-answered');
          card.innerHTML = `<div class="po-ask-head"><span class="po-ask-badge is-done">✓ ${isEn ? 'Selection Sent' : 'Seçim Gönderildi'}</span><span class="po-ask-sub">${escHtml(summaryTxt)}</span></div>`;
          if (toast) toast(isEn ? 'Answers sent — Agent resumed.' : 'Seçimler gönderildi — Agent kaldığı yerden devam ediyor.', 'ok');
          if (loadChat) await loadChat(state.activeChatId);
        } catch (err) {
          if (window.poDiag) window.poDiag('ask_card', err);
          if (toast) toast(err.message || 'Yanıt gönderilemedi.', 'err');
          btn.disabled = false;
          btn.textContent = isEn ? 'Submit & Continue →' : 'Gönder & Devam Et →';
        }
      };
    });
  }

  window.POAskCard = { renderCardHtml, wireCards };
})();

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

  function renderCardHtml(msgId, questions, { isEn = false } = {}) {
    if (!Array.isArray(questions) || !questions.length) return '';
    const blocks = questions.map((q, qi) => {
      const qTxt = escHtml(q.question || '');
      const multi = Boolean(q.multi);
      const inputType = multi ? 'checkbox' : 'radio';
      const nameAttr = `po_ask_${escHtml(msgId)}_${qi}`;
      const opts = (q.options || []).map((opt, oi) => {
        const optTxt = escHtml(opt);
        return `
          <label class="po-ask-opt">
            <input type="${inputType}" name="${nameAttr}" value="${optTxt}" data-qi="${qi}" data-oi="${oi}" />
            <span>${optTxt}</span>
          </label>`;
      }).join('');
      return `
        <div class="po-ask-q" data-qi="${qi}" data-multi="${multi ? '1' : '0'}" data-qtext="${qTxt}">
          <div class="po-ask-q-title">${qi + 1}. ${qTxt}</div>
          <div class="po-ask-opts">${opts}</div>
          <input type="text" class="po-ask-other" data-qi="${qi}" placeholder="${isEn ? 'Other (optional custom answer)…' : 'Diğer (isteğe bağlı özel yanıt)…'}" />
        </div>`;
    }).join('');

    return `
      <div class="po-ask-card" data-ask-msgid="${escHtml(msgId)}">
        <div class="po-ask-head">
          <span class="po-ask-badge">✦ ${isEn ? 'Interactive Selection' : 'Etkileşimli Seçim'}</span>
          <span class="po-ask-sub">${isEn ? 'Pick your choices to resume the Agent' : 'Agent\'ın devam etmesi için seçimini yap'}</span>
        </div>
        ${blocks}
        <div class="po-ask-actions">
          <button type="button" class="btn btn-primary po-ask-submit" data-ask-submit="${escHtml(msgId)}">
            ${isEn ? 'Submit & Continue →' : 'Gönder & Devam Et →'}
          </button>
        </div>
      </div>`;
  }

  function wireCards(container, { api, state, toast, loadChat, curLang } = {}) {
    if (!container) return;
    container.querySelectorAll('.po-ask-submit').forEach((btn) => {
      if (btn.dataset.poAskWired) return;
      btn.dataset.poAskWired = '1';
      btn.onclick = async () => {
        const card = btn.closest('.po-ask-card');
        const msgId = btn.getAttribute('data-ask-submit') || '';
        if (!card || !state?.activeChatId) return;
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
          card.classList.add('is-answered');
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

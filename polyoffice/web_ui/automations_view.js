/* PolyOffice Studio — Built-in Scheduled Automations Drawer / Modal */
(() => {
  'use strict';

  function escHtml(s) {
    return String(s ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function create(ctx) {
    const { api, state, toast, openModal, closeModal, curLang } = ctx;

    async function openAutomationsModal() {
      const isEn = curLang() === 'en';
      let jobs = [];
      try {
        const res = await api('/api/automations');
        jobs = res.automations || [];
      } catch (err) {
        if (window.poDiag) window.poDiag('automations_view', err);
        toast(err.message || 'Otomasyonlar okunamadı.', 'err');
        return;
      }

      const listHtml = jobs.length
        ? jobs.map((j) => {
            const schedTxt = j.schedule_type === 'interval_min'
              ? (isEn ? `Every ${j.interval_min} min` : `Her ${j.interval_min} dk`)
              : j.schedule_type === 'daily_hhmm'
                ? (isEn ? `Daily @ ${j.hhmm}` : `Her gün ${j.hhmm}`)
                : j.schedule_type === 'on_webhook'
                  ? (isEn ? `On Webhook (${j.event_filter || 'any'})` : `Webhook Olayı (${j.event_filter || 'tümü'})`)
                  : j.schedule_type === 'on_file_change'
                    ? (isEn ? `On File Change (${j.event_filter || 'workspace'})` : `Dosya Değişince (${j.event_filter || 'proje'})`)
                    : (isEn ? `Weekly @ ${j.hhmm}` : `Haftalık ${j.hhmm}`);
            const stBadge = j.enabled
              ? `<span class="pill ok">${isEn ? 'ENABLED' : 'AKTİF'}</span>`
              : `<span class="pill">${isEn ? 'DISABLED' : 'KAPALI'}</span>`;
            const lastInfo = j.last_summary
              ? `<div class="po-auto-last">${escHtml(j.last_status || '')}: ${escHtml(j.last_summary)}</div>`
              : '';
            return `
              <div class="po-auto-row" data-aid="${escHtml(j.id)}">
                <div class="po-auto-info">
                  <div class="po-auto-title"><strong>${escHtml(j.name)}</strong> ${stBadge}</div>
                  <div class="po-auto-meta">${escHtml(schedTxt)} · ${escHtml(j.mode || 'chat')} · ${escHtml(j.project || 'Workspace')}</div>
                  ${lastInfo}
                </div>
                <div class="po-auto-btns">
                  <button type="button" class="btn btn-ghost po-auto-toggle" data-aid="${escHtml(j.id)}">${j.enabled ? (isEn ? 'Disable' : 'Kapat') : (isEn ? 'Enable' : 'Aç')}</button>
                  <button type="button" class="btn btn-ghost po-auto-run" data-aid="${escHtml(j.id)}">▶ ${isEn ? 'Run' : 'Çalıştır'}</button>
                  <button type="button" class="btn btn-ghost po-auto-del" data-aid="${escHtml(j.id)}">✕</button>
                </div>
              </div>`;
          }).join('')
        : `<div class="empty-hint">${isEn ? 'No scheduled automations yet. Create one below (starts disabled by default).' : 'Henüz zamanlanmış otomasyon yok. Aşağıdan oluşturabilirsin (güvenlik gereği kapalı başlar).'}</div>`;

      const html = `
        <div class="po-auto-wrap">
          <div class="po-auto-list">${listHtml}</div>
          <hr class="po-auto-sep" />
          <div class="po-auto-form">
            <div class="po-auto-form-title">${isEn ? 'New Scheduled Automation' : 'Yeni Zamanlanmış Otomasyon'}</div>
            <div class="po-auto-presets">
              <button type="button" class="btn btn-ghost po-auto-preset" data-preset="github5">${isEn ? '⚡ GitHub Check (5m)' : '⚡ GitHub Kontrolü (5 dk)'}</button>
              <button type="button" class="btn btn-ghost po-auto-preset" data-preset="brainDaily">${isEn ? '◈ Daily 2nd Brain' : '◈ Günlük 2. Beyin'}</button>
              <button type="button" class="btn btn-ghost po-auto-preset" data-preset="testHourly">${isEn ? '🧪 Hourly Test Check' : '🧪 Saatlik Test Kontrolü'}</button>
            </div>
            <div class="po-auto-grid">
              <input id="_autoName" class="input" placeholder="${isEn ? 'Name (e.g. Daily repo check)' : 'Ad (ör. Günlük proje kontrolü)'}" />
              <select id="_autoSched" class="input">
                <option value="daily_hhmm">${isEn ? 'Daily at HH:MM' : 'Her gün (SS:DD)'}</option>
                <option value="interval_min">${isEn ? 'Interval (minutes)' : 'Aralıklı (dakika)'}</option>
                <option value="weekly">${isEn ? 'Weekdays at HH:MM' : 'Hafta içi (SS:DD)'}</option>
                <option value="on_webhook">${isEn ? 'On Webhook Event' : 'Webhook Olayı Gelince'}</option>
                <option value="on_file_change">${isEn ? 'On File Change' : 'Dosya Değişince'}</option>
              </select>
              <input id="_autoTime" class="input" value="09:00" placeholder="09:00 / 60" />
              <select id="_autoMode" class="input">
                <option value="chat">${isEn ? 'Chat' : 'Sohbet'}</option>
                <option value="agent">Agent</option>
                <option value="brain_sync">${isEn ? '2nd Brain Check' : '2. Beyin Kontrolü'}</option>
              </select>
            </div>
            <textarea id="_autoPrompt" class="input" rows="3" placeholder="${isEn ? 'Self-contained prompt to execute on schedule…' : 'Zamanı geldiğinde çalıştırılacak talimat…'}"></textarea>
            <div class="po-auto-form-actions">
              <button type="button" id="_autoCreateBtn" class="btn btn-primary">${isEn ? '+ Create (Disabled)' : '+ Oluştur (Kapalı Başlar)'}</button>
            </div>
          </div>
        </div>`;

      openModal(isEn ? '⏰ Scheduled Automations' : '⏰ Zamanlanmış Otomasyonlar', html, []);

      const wire = () => {
        const root = document.getElementById('modalBody');
        if (!root) return;
        root.querySelectorAll('.po-auto-toggle').forEach((b) => {
          b.onclick = async () => {
            try {
              await api(`/api/automations/${encodeURIComponent(b.dataset.aid)}/toggle`, { method: 'POST', body: {} });
              openAutomationsModal();
            } catch (err) {
              if (window.poDiag) window.poDiag('automations_view', err);
              toast(err.message, 'err');
            }
          };
        });
        root.querySelectorAll('.po-auto-run').forEach((b) => {
          b.onclick = async () => {
            b.disabled = true;
            try {
              const r = await api(`/api/automations/${encodeURIComponent(b.dataset.aid)}/run`, { method: 'POST', body: { async: false } });
              toast(r?.result?.summary || 'Otomasyon çalıştırıldı.', r?.result?.ok ? 'ok' : 'err');
              openAutomationsModal();
            } catch (err) {
              if (window.poDiag) window.poDiag('automations_view', err);
              toast(err.message, 'err');
              b.disabled = false;
            }
          };
        });
        root.querySelectorAll('.po-auto-del').forEach((b) => {
          b.onclick = async () => {
            try {
              await api(`/api/automations/${encodeURIComponent(b.dataset.aid)}`, { method: 'DELETE' });
              openAutomationsModal();
            } catch (err) {
              if (window.poDiag) window.poDiag('automations_view', err);
              toast(err.message, 'err');
            }
          };
        });
        const createBtn = document.getElementById('_autoCreateBtn');
        root.querySelectorAll('.po-auto-preset').forEach((pb) => {
          pb.onclick = () => {
            const p = pb.dataset.preset;
            const nEl = document.getElementById('_autoName');
            const sEl = document.getElementById('_autoSched');
            const tEl = document.getElementById('_autoTime');
            const mEl = document.getElementById('_autoMode');
            const prEl = document.getElementById('_autoPrompt');
            if (p === 'github5') {
              if (nEl) nEl.value = isEn ? 'GitHub Notifications (5 min)' : 'GitHub Bildirim Kontrolü (5 dk)';
              if (sEl) sEl.value = 'interval_min';
              if (tEl) tEl.value = '5';
              if (mEl) mEl.value = 'agent';
              if (prEl) prEl.value = isEn
                ? 'Run `gh api notifications` (read-only) and summarize only new unread GitHub mentions, PR reviews, or CI failures.'
                : 'Salt-okunur `gh api notifications` komutuyla okunmamış yeni GitHub bildirimlerini, PR yorumlarını veya CI hatalarını kısa özetle.';
            } else if (p === 'brainDaily') {
              if (nEl) nEl.value = isEn ? 'Daily 2nd Brain Health Check' : 'Günlük 2. Beyin Kontrolü';
              if (sEl) sEl.value = 'daily_hhmm';
              if (tEl) tEl.value = '09:30';
              if (mEl) mEl.value = 'brain_sync';
              if (prEl) prEl.value = '';
            } else if (p === 'testHourly') {
              if (nEl) nEl.value = isEn ? 'Hourly Project Test Check' : 'Saatlik Proje Test Kontrolü';
              if (sEl) sEl.value = 'interval_min';
              if (tEl) tEl.value = '60';
              if (mEl) mEl.value = 'agent';
              if (prEl) prEl.value = isEn
                ? 'Check git status and run targeted unit tests; report only failures concisely.'
                : 'Git durumunu kontrol edip hedefli birim testlerini çalıştır; yalnız hata varsa kısa raporla.';
            }
          };
        });
        if (createBtn) {
          createBtn.onclick = async () => {
            const name = (document.getElementById('_autoName')?.value || '').trim();
            const schedule_type = document.getElementById('_autoSched')?.value || 'daily_hhmm';
            const timeVal = (document.getElementById('_autoTime')?.value || '').trim();
            const mode = document.getElementById('_autoMode')?.value || 'chat';
            const prompt = (document.getElementById('_autoPrompt')?.value || '').trim();
            const payload = {
              name,
              schedule_type,
              mode,
              prompt,
              project: state.project || 'Workspace',
              enabled: false,
            };
            if (schedule_type === 'interval_min') {
              payload.interval_min = parseInt(timeVal, 10) || 60;
            } else if (schedule_type === 'on_webhook' || schedule_type === 'on_file_change') {
              payload.event_filter = timeVal;
            } else {
              payload.hhmm = timeVal || '09:00';
            }
            try {
              await api('/api/automations', { method: 'POST', body: payload });
              toast(isEn ? 'Automation created (disabled).' : 'Otomasyon oluşturuldu (kapalı).', 'ok');
              openAutomationsModal();
            } catch (err) {
              if (window.poDiag) window.poDiag('automations_view', err);
              toast(err.message, 'err');
            }
          };
        }
      };
      setTimeout(wire, 0);
    }

    return { openAutomationsModal };
  }

  window.POAutomationsView = { create };
})();

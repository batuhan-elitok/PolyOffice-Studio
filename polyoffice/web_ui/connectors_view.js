/* PolyOffice Studio — Official Webhook & Messaging Bot Connector Center */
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
    const { api, state, toast, openModal, curLang } = ctx;

    async function openConnectorsModal() {
      const isEn = curLang() === 'en';
      let connectors = [];
      let drafts = [];
      try {
        const res = await api('/api/connectors');
        connectors = res.connectors || [];
        drafts = res.drafts || [];
      } catch (err) {
        if (window.poDiag) window.poDiag('connectors_view', err);
        toast(err.message || (isEn ? 'Could not load connectors.' : 'Bağlayıcılar okunamadı.'), 'err');
        return;
      }

      const connHtml = connectors.length
        ? connectors.map((c) => {
            const st = c.enabled
              ? `<span class="pill ok">${isEn ? 'ACTIVE' : 'AKTİF'}</span>`
              : `<span class="pill">${isEn ? 'OFF' : 'KAPALI'}</span>`;
            const modeLbl = c.approval_mode === 'auto_reply'
              ? (isEn ? 'Auto-Reply' : 'Otomatik Yanıt')
              : (isEn ? 'Draft-First' : 'Önce Taslak Onayı');
            return `
              <div class="po-auto-row" data-cid="${escHtml(c.id)}">
                <div class="po-auto-info">
                  <div class="po-auto-title"><strong>${escHtml(c.name)}</strong> ${st}</div>
                  <div class="po-auto-meta">${escHtml(c.kind)} · ${escHtml(modeLbl)} · <code>${escHtml(c.webhook_path)}</code> · ${Number(c.events_received || 0)} ${isEn ? 'events' : 'olay'}</div>
                </div>
                <div class="po-auto-btns">
                  <button type="button" class="btn btn-ghost po-conn-toggle" data-cid="${escHtml(c.id)}">${c.enabled ? (isEn ? 'Disable' : 'Kapat') : (isEn ? 'Enable' : 'Aç')}</button>
                  <button type="button" class="btn btn-ghost po-conn-test" data-cid="${escHtml(c.id)}">🧪 ${isEn ? 'Test' : 'Test'}</button>
                  <button type="button" class="btn btn-ghost po-conn-del" data-cid="${escHtml(c.id)}">✕</button>
                </div>
              </div>`;
          }).join('')
        : `<div class="empty-hint">${isEn ? 'No webhook or messaging connectors yet. Add an official API connector below (starts OFF + Draft-First).' : 'Henüz webhook veya bot bağlayıcısı yok. Aşağıdan resmi API bağlayıcısı ekleyebilirsin (kapalı ve taslak onaylı başlar).'}</div>`;

      const pendingDrafts = drafts.filter((d) => d.status === 'pending_approval');
      const draftsHtml = pendingDrafts.length
        ? `<div class="po-conn-drafts">
            <div class="po-auto-form-title">${isEn ? `Pending AI Reply Drafts (${pendingDrafts.length})` : `Onay Bekleyen AI Yanıt Taslakları (${pendingDrafts.length})`}</div>
            ${pendingDrafts.map((d) => `
              <div class="po-auto-row" data-did="${escHtml(d.id)}">
                <div class="po-auto-info">
                  <div class="po-auto-title"><strong>${escHtml(d.connector_name)}</strong> · ${escHtml(d.sender)}</div>
                  <div class="po-auto-meta">${isEn ? 'Inbound:' : 'Gelen:'} ${escHtml(d.inbound_text)}</div>
                  <div class="po-auto-last">${isEn ? 'AI Draft:' : 'AI Taslağı:'} ${escHtml(d.reply_text)}</div>
                </div>
                <div class="po-auto-btns">
                  <button type="button" class="btn btn-primary po-draft-approve" data-did="${escHtml(d.id)}">✓ ${isEn ? 'Approve' : 'Onayla'}</button>
                  <button type="button" class="btn btn-ghost po-draft-reject" data-did="${escHtml(d.id)}">✕</button>
                </div>
              </div>`).join('')}
          </div>`
        : '';

      const html = `
        <div class="po-auto-wrap">
          <div class="po-auto-list">${connHtml}</div>
          ${draftsHtml}
          <hr class="po-auto-sep" />
          <div class="po-auto-form">
            <div class="po-auto-form-title">${isEn ? 'New Official Webhook / Bot Connector' : 'Yeni Resmi Webhook / Bot Bağlayıcısı'}</div>
            <div class="po-auto-presets">
              <button type="button" class="btn btn-ghost po-conn-preset" data-preset="telegram">✈ Telegram Bot</button>
              <button type="button" class="btn btn-ghost po-conn-preset" data-preset="whatsapp">💬 WhatsApp Business</button>
              <button type="button" class="btn btn-ghost po-conn-preset" data-preset="instagram">📸 Instagram Graph</button>
              <button type="button" class="btn btn-ghost po-conn-preset" data-preset="github">🐙 GitHub Webhook</button>
            </div>
            <div class="po-auto-grid">
              <input id="_connName" class="input" placeholder="${isEn ? 'Connector name' : 'Bağlayıcı adı'}" />
              <select id="_connKind" class="input">
                <option value="telegram_bot">${isEn ? 'Telegram Bot API (Official)' : 'Telegram Bot API (Resmi)'}</option>
                <option value="whatsapp_cloud">WhatsApp Business Cloud API (Meta)</option>
                <option value="instagram_graph">Instagram Graph API (Meta)</option>
                <option value="github_webhook">GitHub Webhook (HMAC-SHA256)</option>
                <option value="generic_webhook">Generic Webhook</option>
              </select>
              <select id="_connMode" class="input">
                <option value="draft_first">${isEn ? 'Draft-First Approval (Safe)' : 'Önce Taslak Onayı (Güvenli)'}</option>
                <option value="auto_reply">${isEn ? 'Auto-Reply' : 'Otomatik Yanıt'}</option>
              </select>
              <input id="_connEnv" class="input" placeholder="${isEn ? 'Token Env Var (e.g. TELEGRAM_BOT_TOKEN)' : 'Token Ortam Değ. (ör. TELEGRAM_BOT_TOKEN)'}" />
            </div>
            <textarea id="_connPrompt" class="input" rows="2" placeholder="${isEn ? 'AI reply instructions…' : 'Gelen mesaja AI yanıt talimatı…'}"></textarea>
            <div class="po-auto-form-actions">
              <button type="button" id="_connCreateBtn" class="btn btn-primary">${isEn ? '+ Add Connector (OFF)' : '+ Bağlayıcı Ekle (Kapalı Başlar)'}</button>
            </div>
          </div>
        </div>`;

      openModal(isEn ? '🔗 Webhooks & Messaging Bots' : '🔗 Bot & Webhook Bağlayıcıları', html, []);

      setTimeout(() => {
        const root = document.getElementById('modalBody');
        if (!root) return;
        root.querySelectorAll('.po-conn-preset').forEach((pb) => {
          pb.onclick = () => {
            const p = pb.dataset.preset;
            const n = document.getElementById('_connName');
            const k = document.getElementById('_connKind');
            const e = document.getElementById('_connEnv');
            const pr = document.getElementById('_connPrompt');
            if (p === 'telegram') {
              if (n) n.value = isEn ? 'Telegram Assistant Bot' : 'Telegram Asistan Bot';
              if (k) k.value = 'telegram_bot';
              if (e) e.value = 'TELEGRAM_BOT_TOKEN';
              if (pr) pr.value = isEn ? 'Draft a concise, natural reply to incoming Telegram messages.' : 'Gelen Telegram mesajına kısa, doğal Türkçe cevap taslağı hazırla.';
            } else if (p === 'whatsapp') {
              if (n) n.value = isEn ? 'WhatsApp Business Support' : 'WhatsApp Business Destek';
              if (k) k.value = 'whatsapp_cloud';
              if (e) e.value = 'WHATSAPP_CLOUD_TOKEN';
              if (pr) pr.value = isEn ? 'Draft a polite and clear reply for WhatsApp Business customers.' : 'Resmi WhatsApp Business müşterisine nazik ve net Türkçe yanıt taslağı hazırla.';
            } else if (p === 'instagram') {
              if (n) n.value = isEn ? 'Instagram DM Responder' : 'Instagram DM Yanıtlayıcı';
              if (k) k.value = 'instagram_graph';
              if (e) e.value = 'INSTAGRAM_GRAPH_TOKEN';
              if (pr) pr.value = isEn ? 'Draft a friendly and brief reply to Instagram DMs or comments.' : 'Instagram DM/yorum sorusuna samimi ve kısa bir yanıt taslağı hazırla.';
            } else if (p === 'github') {
              if (n) n.value = isEn ? 'GitHub Issue & PR Tracker' : 'GitHub Issue & PR Takip';
              if (k) k.value = 'github_webhook';
              if (e) e.value = '';
              if (pr) pr.value = isEn ? 'Summarize incoming GitHub PR/Issue comments and suggest the next action.' : 'Gelen GitHub PR/Issue yorumunu özetle ve önerilen aksiyonu yaz.';
            }
          };
        });
        root.querySelectorAll('.po-conn-toggle').forEach((b) => {
          b.onclick = async () => {
            try {
              await api(`/api/connectors/${encodeURIComponent(b.dataset.cid)}/toggle`, { method: 'POST', body: {} });
              openConnectorsModal();
            } catch (err) {
              if (window.poDiag) window.poDiag('connectors_view', err);
              toast(err.message, 'err');
            }
          };
        });
        root.querySelectorAll('.po-conn-test').forEach((b) => {
          b.onclick = async () => {
            b.disabled = true;
            try {
              const r = await api(`/api/connectors/${encodeURIComponent(b.dataset.cid)}/test`, {
                method: 'POST',
                body: { sender: isEn ? 'test_user' : 'test_kullanici', text: isEn ? 'Hello, what is the latest status?' : 'Merhaba, son durum nedir?' },
              });
              toast(
                r?.draft
                  ? (isEn ? 'Test message processed and draft created.' : 'Test mesajı işlendi ve taslak oluşturuldu.')
                  : (isEn ? 'Test completed.' : 'Test tamamlandı.'),
                'ok'
              );
              openConnectorsModal();
            } catch (err) {
              if (window.poDiag) window.poDiag('connectors_view', err);
              toast(err.message, 'err');
              b.disabled = false;
            }
          };
        });
        root.querySelectorAll('.po-conn-del').forEach((b) => {
          b.onclick = async () => {
            try {
              await api(`/api/connectors/${encodeURIComponent(b.dataset.cid)}`, { method: 'DELETE' });
              openConnectorsModal();
            } catch (err) {
              if (window.poDiag) window.poDiag('connectors_view', err);
              toast(err.message, 'err');
            }
          };
        });
        root.querySelectorAll('.po-draft-approve').forEach((b) => {
          b.onclick = async () => {
            try {
              const r = await api(`/api/connectors/drafts/${encodeURIComponent(b.dataset.did)}/decide`, { method: 'POST', body: { approve: true } });
              toast(r?.draft?.delivery_note || (isEn ? 'Draft approved.' : 'Taslak onaylandı.'), 'ok');
              openConnectorsModal();
            } catch (err) {
              if (window.poDiag) window.poDiag('connectors_view', err);
              toast(err.message, 'err');
            }
          };
        });
        root.querySelectorAll('.po-draft-reject').forEach((b) => {
          b.onclick = async () => {
            try {
              await api(`/api/connectors/drafts/${encodeURIComponent(b.dataset.did)}/decide`, { method: 'POST', body: { approve: false } });
              openConnectorsModal();
            } catch (err) {
              if (window.poDiag) window.poDiag('connectors_view', err);
              toast(err.message, 'err');
            }
          };
        });
        const createBtn = document.getElementById('_connCreateBtn');
        if (createBtn) {
          createBtn.onclick = async () => {
            const cname = (document.getElementById('_connName')?.value || '').trim();
            if (!cname) {
              toast(isEn ? 'Enter a connector name.' : 'Bağlayıcı adı girin.', 'err');
              return;
            }
            try {
              const r = await api('/api/connectors', {
                method: 'POST',
                body: {
                  name: cname,
                  kind: document.getElementById('_connKind')?.value || 'generic_webhook',
                  approval_mode: document.getElementById('_connMode')?.value || 'draft_first',
                  outbound_token_env: (document.getElementById('_connEnv')?.value || '').trim(),
                  system_prompt: (document.getElementById('_connPrompt')?.value || '').trim(),
                  project: state.project || state.currentProject || 'Workspace',
                },
              });
              toast(isEn ? `Connector created (${r?.connector?.webhook_path || ''}).` : `Bağlayıcı eklendi (${r?.connector?.webhook_path || ''}).`, 'ok');
              openConnectorsModal();
            } catch (err) {
              if (window.poDiag) window.poDiag('connectors_view', err);
              toast(err.message, 'err');
            }
          };
        }
      }, 0);
    }

    return { openConnectorsModal };
  }

  window.POConnectorsView = { create };
})();

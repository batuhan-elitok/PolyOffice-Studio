/* PolyOffice Studio — Screen 6: 2nd Brain Knowledge Vault, Graph & Distillation Module (v2.33.0)
 * Extracted from app.js for modularity.
 */
(function () {
  'use strict';

  function createBrainView(ctx) {
    const {
      $,
      esc,
      t,
      curLang,
      state,
      api,
      toast,
      openModal,
      closeModal,
      confirmModal,
      fmtTime,
      formatRichText,
      updateBrainCounters,
    } = ctx;

    async function loadBrain(selectId = null) {
      const q = ($('brainSearchInput')?.value || '').trim();
      const params = new URLSearchParams();
      if (state.project) params.set('project', state.project);
      if (state.brainPara) params.set('para', state.brainPara);
      if (state.brainScope) params.set('scope', state.brainScope);
      else params.set('all_projects', '1');
      if (q) params.set('q', q);
      if (state.brainPara === 'archives') params.set('archives', '1');
      try {
        const res = await api(`/api/brain/notes?${params.toString()}`);
        state.brainNotes = res.notes || [];
        state.brainStats = res.stats || state.brainStats;
        updateBrainCounters();
        if (selectId && state.brainNotes.some((n) => n.id === selectId)) {
          state.brainSelectedId = selectId;
        } else if (!state.brainSelectedId || !state.brainNotes.some((n) => n.id === state.brainSelectedId)) {
          state.brainSelectedId = state.brainNotes[0]?.id || null;
        }
        renderBrainNoteList();
        if (state.brainGraphMode) await renderBrainGraph();
        else renderBrainNoteDetail();
      } catch (err) {
        toast(err.message, 'err');
      }
    }

    function renderBrainNoteList() {
      const list = $('brainNoteList');
      if (!list) return;
      if (!state.brainNotes.length) {
        list.innerHTML = `
          <div class="empty-inline" style="text-align:center;padding:24px 14px;line-height:1.6;">
            <div style="font-size:22px;margin-bottom:6px;opacity:0.65;">◈</div>
            <strong>Henüz 2. Beyin notu yok</strong><br>
            <span class="muted-sm">"+ Yeni Not" ile Global veya Proje bazlı bilgi kartı oluştur ya da sohbet yanıtlarından <strong>◈ 2. Beyin'e Damıt</strong> ile tek tıkla aktar.</span>
          </div>`;
        return;
      }
      list.innerHTML = state.brainNotes
        .map((n) => {
          const isSel = n.id === state.brainSelectedId;
          const scopeTag = n.scope === 'global'
            ? '<span class="pill pill-emerald">🌐 Global</span>'
            : `<span class="pill pill-violet">📁 ${esc(n.project)}</span>`;
          const srcRaw = `${n.source_model || ''} ${n.source_chat_id || ''}`.toLowerCase();
          const srcTag = srcRaw.includes('codex')
            ? '<span class="pill pill-sky" title="Codex MCP üzerinden eklendi">Codex</span>'
            : srcRaw.includes('antigravity')
            ? '<span class="pill pill-sky" title="Antigravity MCP üzerinden eklendi">Antigravity</span>'
            : '';
          const linkTotal = (n.outgoing_links?.length || 0) + (n.backlinks?.length || 0);
          const tagsHtml = (n.tags || []).slice(0, 3).map((tg) => `<span class="brain-tag-chip">#${esc(tg)}</span>`).join('');
          const stBadge = n.status === 'stale'
            ? '<span class="pill pill-amber" title="Eskidi — otomatik enjeksiyondan hariç">⏳ Eskidi</span>'
            : n.status === 'rejected'
            ? '<span class="pill pill-rose" title="Reddedildi — otomatik enjeksiyondan hariç">✕ Reddedildi</span>'
            : n.visibility === 'private'
            ? '<span class="pill pill-amber" title="Gizli (private) — otomatik enjeksiyondan hariç">🔒 Özel</span>'
            : '';
          return `
            <div class="brain-note-card ${isSel ? 'active' : ''}" data-bnid="${esc(n.id)}" style="${n.status && n.status !== 'active' ? 'opacity:0.72;' : ''}">
              <div class="brain-note-card-top">
                <span class="brain-note-title">${n.pinned ? '📌 ' : ''}${esc(n.title)}</span>
                <span style="display:inline-flex;gap:4px;align-items:center;">
                  ${stBadge}
                  ${n.auto_learned ? `<span class="pill pill-emerald" title="Sohbetlerden otomatik öğrenildi">${esc(t('brain.auto_badge'))}${n.hits ? ` · ${n.hits}` : ''}</span>` : ''}
                  <span class="pill pill-muted">${esc(n.para_label)}</span>
                </span>
              </div>
              ${n.use_when ? `<div class="muted-sm" style="font-size:11px;margin:2px 0 4px;color:var(--accent-sky,#38bdf8);">🧭 ${esc(n.use_when)}</div>` : ''}
              <div class="brain-note-snippet">${esc(n.content.replace(/\s+/g, ' ').slice(0, 140))}</div>
              <div class="brain-note-foot">
                ${scopeTag}
                ${srcTag}
                ${tagsHtml}
                ${linkTotal ? `<span style="margin-left:auto;">🔗 ${linkTotal}</span>` : ''}
              </div>
            </div>`;
        })
        .join('');

      list.querySelectorAll('.brain-note-card').forEach((card) => {
        card.onclick = () => {
          state.brainSelectedId = card.dataset.bnid;
          state.brainGraphMode = false;
          if ($('brainGraphPane')) $('brainGraphPane').classList.add('hidden');
          if ($('brainNoteDetail')) $('brainNoteDetail').classList.remove('hidden');
          renderBrainNoteList();
          renderBrainNoteDetail();
        };
      });
    }

    function renderBrainNoteDetail() {
      const pane = $('brainNoteDetail');
      if (!pane) return;
      const note = state.brainNotes.find((n) => n.id === state.brainSelectedId);
      if (!note) {
        pane.innerHTML = `
          <div class="empty-blueprint" style="margin-top:40px;">
            <div class="empty-icon">◈</div>
            <div class="empty-title">Uygulama Geneli 2. Beyin Hazır</div>
            <div class="empty-desc">Buraya kaydettiğin notlar <strong>Obsidian uyumlu .md</strong> dosyaları olarak saklanır, SQLite FTS5 + <code>[[wikilink]]</code> grafiğiyle dizinlenir ve <strong>Ollama, LM Studio, Codex, Gemini, Claude</strong> dahil tüm modellerde yalnız ilgili 4–5 not seçilerek otomatik kullanılır.</div>
            <button type="button" id="_bCreateFirst" class="btn btn-primary" style="margin-top:12px;">+ İlk 2. Beyin Notunu Oluştur</button>
          </div>`;
        if ($('_bCreateFirst')) $('_bCreateFirst').onclick = () => openBrainNoteModal();
        return;
      }

      const scopePill = note.scope === 'global'
        ? '<span class="pill pill-emerald">🌐 Global (Tüm Uygulama &amp; Modeller)</span>'
        : `<span class="pill pill-violet">📁 Proje Özel: ${esc(note.project)}</span>`;
      const tagsHtml = (note.tags || []).map((tg) => `<span class="brain-tag-chip">#${esc(tg)}</span>`).join('');
      const outLinks = note.outgoing_links || [];
      const backLinks = note.backlinks || [];

      let bodyHtml = formatRichText(note.content);
      bodyHtml = bodyHtml.replace(/~~([^~<]+?)~~/g, '<del class="brain-superseded">$1</del>');
      bodyHtml = bodyHtml.replace(/\[\[([^\]<]+?)\]\]/g, (_, rawTarget) => {
        const clean = rawTarget.split('|')[0].trim();
        return `<button type="button" class="wikilink-btn" data-wlink="${esc(clean)}">[[${esc(rawTarget)}]]</button>`;
      });

      const statusPill = note.status === 'stale'
        ? '<span class="pill pill-amber">⏳ Eskidi (Enjeksiyondan Hariç)</span>'
        : note.status === 'rejected'
        ? '<span class="pill pill-rose">✕ Reddedildi (Enjeksiyondan Hariç)</span>'
        : note.visibility === 'private'
        ? '<span class="pill pill-amber">🔒 Özel (Otomatik Enjeksiyondan Hariç)</span>'
        : '<span class="pill pill-emerald">✓ Aktif Yön Notu</span>';

      pane.innerHTML = `
        <div class="brain-detail-header">
          <div>
            <h2 class="brain-detail-title">${note.pinned ? '📌 ' : ''}${esc(note.title)}</h2>
            <div class="brain-detail-meta">
              ${scopePill}
              ${statusPill}
              <span class="pill pill-sky">${esc(note.para_label)}</span>
              <span class="mono">[[${esc(note.slug)}]]</span>
              <span>·</span>
              <span class="mono">${esc(note.file_rel)}</span>
              ${note.source_model ? `<span>· Kaynak: ${esc(note.source_model)}</span>` : ''}
              <span>· ${fmtTime(note.updated_at)}</span>
            </div>
            ${note.use_when ? `<div class="muted-sm" style="margin-top:6px;font-size:12px;"><strong>🧭 Ne zaman aç:</strong> ${esc(note.use_when)}</div>` : ''}
            ${tagsHtml ? `<div style="display:flex;gap:5px;flex-wrap:wrap;margin-top:8px;">${tagsHtml}</div>` : ''}
          </div>
          <div style="display:inline-flex;gap:6px;flex-wrap:wrap;">
            <button type="button" id="btnBrainMoveScope" class="btn btn-sm btn-ghost" title="Notu Global ve aktif proje kapsamı arasında taşı">${note.scope === 'global' ? '📁 Bu Projeye Taşı' : "🌐 Global'e Taşı"}</button>
            <button type="button" id="btnBrainPinNote" class="btn btn-sm btn-ghost">${note.pinned ? '★ Sabitli' : '☆ Sabitle'}</button>
            <button type="button" id="btnBrainEditNote" class="btn btn-sm btn-secondary">✎ Düzenle</button>
            <button type="button" id="btnBrainDelNote" class="btn btn-sm btn-danger">Sil</button>
          </div>
        </div>

        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:10px 0 12px;padding:8px 10px;border-radius:10px;background:rgba(148,163,184,0.06);border:1px solid rgba(148,163,184,0.14);">
          <span class="muted-sm" style="font-size:12px;">Geçerlilik &amp; Hijyen:</span>
          ${
            note.status === 'active'
              ? `<button type="button" class="btn btn-xs btn-ghost" data-bfb="ok" title="Notun hâlâ güncel ve işe yarar olduğunu onayla">✓ Güncel${note.feedback_ok ? ` (${note.feedback_ok})` : ''}</button>
                 <button type="button" class="btn btn-xs btn-ghost" data-bfb="stale" title="Artık eskidi — silmeden otomatik enjeksiyondan çıkar">⏳ Eskidi</button>
                 <button type="button" class="btn btn-xs btn-ghost" data-bfb="wrong" title="Yanlış veya istenmeyen not — otomatik enjeksiyondan çıkar">✕ Reddet</button>`
              : `<button type="button" class="btn btn-xs btn-emerald" data-bfb="ok">↺ Yeniden Aktifleştir</button>
                 <span class="muted-sm" style="font-size:11px;">Bu not artık modellere otomatik enjekte edilmiyor.</span>`
          }
        </div>

        <div class="brain-detail-body output-block-body">${bodyHtml}</div>

        <div class="brain-links-box">
          <div class="brain-link-row">
            <span class="muted-sm" style="font-weight:700;">Giden [[Bağlantılar]] (${outLinks.length}):</span>
            ${
              outLinks.length
                ? outLinks.map((sl) => `<button type="button" class="wikilink-btn" data-wlink="${esc(sl)}">[[${esc(sl)}]]</button>`).join('')
                : '<span class="muted-sm">Not içine [[not-adi]] yazarak bilgi grafiğinde bağlantı kurabilirsin.</span>'
            }
          </div>
          <div class="brain-link-row">
            <span class="muted-sm" style="font-weight:700;">Gelen Backlink'ler (${backLinks.length}):</span>
            ${
              backLinks.length
                ? backLinks.map((bl) => `<button type="button" class="wikilink-btn" data-wlink-id="${esc(bl.id)}">← ${esc(bl.title)}</button>`).join('')
                : '<span class="muted-sm">Bu nota henüz başka nottan bağlantı verilmedi.</span>'
            }
          </div>
        </div>
      `;

      if ($('btnBrainMoveScope')) {
        $('btnBrainMoveScope').onclick = async () => {
          const targetScope = note.scope === 'global' ? 'project' : 'global';
          if (targetScope === 'project' && !state.project) {
            return toast('Önce aktif bir proje seçin.', 'warn');
          }
          try {
            await api(`/api/brain/notes/${encodeURIComponent(note.id)}/update`, {
              method: 'POST',
              body: { scope: targetScope, project: targetScope === 'project' ? state.project : '' },
            });
            await loadBrain(note.id);
            toast(
              targetScope === 'global'
                ? 'Not Global kapsama taşındı (tüm projelerde görünür).'
                : `Not '${state.project}' projesine taşındı.`,
              'ok'
            );
          } catch (err) {
            toast(err.message, 'err', 5000);
          }
        };
      }
      $('btnBrainPinNote').onclick = async () => {
        await api(`/api/brain/notes/${encodeURIComponent(note.id)}/update`, {
          method: 'POST',
          body: { pinned: !note.pinned },
        });
        await loadBrain(note.id);
        toast(note.pinned ? 'Sabitleme kaldırıldı.' : 'Not sabitlendi — ilgili modellerde her zaman öncelikli çekilecek.', 'ok');
      };
      $('btnBrainEditNote').onclick = () => openBrainNoteModal(note, true);
      $('btnBrainDelNote').onclick = async () => {
        const ok = await confirmModal(
          '2. Beyin Notunu Sil',
          `<p><strong>${esc(note.title)}</strong> notu ve <span class="mono">${esc(note.file_rel)}</span> dosyası kalıcı olarak silinsin mi?</p>`,
          'Sil',
          'btn-danger'
        );
        if (!ok) return;
        await api(`/api/brain/notes/${encodeURIComponent(note.id)}`, { method: 'DELETE' });
        state.brainSelectedId = null;
        await loadBrain();
        toast('2. Beyin notu silindi.', 'ok');
      };

      const jumpToLink = async (key) => {
        try {
          const res = await api(`/api/brain/note/${encodeURIComponent(key)}?project=${encodeURIComponent(state.project || '')}`);
          if (res.note) {
            state.brainPara = '';
            state.brainScope = '';
            document.querySelectorAll('#brainScopeToggle .seg-btn').forEach((b) => b.classList.toggle('active', b.dataset.bscope === ''));
            document.querySelectorAll('#brainParaToggle .sb-tab').forEach((b) => b.classList.toggle('active', b.dataset.bpara === ''));
            await loadBrain(res.note.id);
          }
        } catch {
          const ok = await confirmModal(
            'Bağlı Not Henüz Yok',
            `<p><span class="mono">[[${esc(key)}]]</span> adında bir not bulunamadı. Şimdi oluşturmak ister misin?</p>`,
            'Oluştur',
            'btn-primary'
          );
          if (ok) openBrainNoteModal({ title: key.replace(/-/g, ' '), slug: key, scope: note.scope, para: 'resources' });
        }
      };
      pane.querySelectorAll('[data-bfb]').forEach((btn) => {
        btn.onclick = async () => {
          const verdict = btn.dataset.bfb;
          try {
            await api(`/api/brain/notes/${encodeURIComponent(note.id)}/feedback`, {
              method: 'POST',
              body: { verdict },
            });
            await loadBrain(note.id);
            const msg =
              verdict === 'ok'
                ? 'Not aktif/güncel olarak işaretlendi.'
                : verdict === 'stale'
                ? 'Not eskidi olarak işaretlendi — artık modellere otomatik enjekte edilmeyecek.'
                : 'Not reddedildi — artık modellere otomatik enjekte edilmeyecek.';
            toast(msg, 'ok', 3400);
          } catch (err) {
            toast(err.message, 'err', 5000);
          }
        };
      });
      pane.querySelectorAll('[data-wlink]').forEach((b) => {
        b.onclick = () => jumpToLink(b.dataset.wlink);
      });
      pane.querySelectorAll('[data-wlink-id]').forEach((b) => {
        b.onclick = () => jumpToLink(b.dataset.wlinkId);
      });
    }

    async function renderBrainGraph() {
      const pane = $('brainGraphPane');
      if (!pane) return;
      let res;
      try {
        const gParams = new URLSearchParams();
        if (state.project) gParams.set('project', state.project);
        if (!state.brainScope) gParams.set('all_projects', '1');
        res = await api(`/api/brain/graph?${gParams.toString()}`);
      } catch (err) {
        pane.innerHTML = `<div class="empty-inline">Bilgi grafiği yüklenemedi: ${esc(err.message)}</div>`;
        return;
      }
      const nodes = res.nodes || [];
      const edges = res.edges || [];
      if (!nodes.length) {
        pane.innerHTML = '<div class="empty-inline">Grafiği görmek için en az 1 not oluşturun.</div>';
        return;
      }

      const W = 780;
      const H = 460;
      const cx = W / 2;
      const cy = H / 2;
      const radius = Math.min(W, H) * 0.36;
      const pos = new Map();
      nodes.forEach((n, idx) => {
        const ang = (2 * Math.PI * idx) / Math.max(1, nodes.length) - Math.PI / 2;
        const r = nodes.length === 1 ? 0 : radius * (idx % 2 === 0 ? 1 : 0.72);
        pos.set(n.id, { x: cx + Math.cos(ang) * r, y: cy + Math.sin(ang) * r });
      });

      const colorOf = (n) => (n.scope === 'global' ? '#34d399' : '#a78bfa');
      const edgesSvg = edges
        .map((e) => {
          const a = pos.get(e.source);
          const b = pos.get(e.target);
          if (!a || !b) return '';
          return `<line x1="${a.x.toFixed(1)}" y1="${a.y.toFixed(1)}" x2="${b.x.toFixed(1)}" y2="${b.y.toFixed(1)}" stroke="rgba(167,139,250,0.45)" stroke-width="1.6" />`;
        })
        .join('');
      const nodesSvg = nodes
        .map((n) => {
          const p = pos.get(n.id);
          const col = colorOf(n);
          const r = n.pinned ? 13 : 10;
          const lbl = n.title.length > 26 ? n.title.slice(0, 24) + '…' : n.title;
          return `
            <g class="bg-node" data-gnode="${esc(n.id)}" style="cursor:pointer;">
              <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="${r}" fill="${col}" fill-opacity="0.9" stroke="#0b0f19" stroke-width="2.2" />
              <text x="${p.x.toFixed(1)}" y="${(p.y + r + 16).toFixed(1)}" text-anchor="middle" fill="#f1f5f9" font-size="13" font-weight="600" font-family="sans-serif">${esc(lbl)}</text>
            </g>`;
        })
        .join('');

      pane.innerHTML = `
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:10px;flex-wrap:wrap;gap:8px;">
          <div class="muted-sm"><strong>Bilgi Grafiği:</strong> ${nodes.length} Not · ${edges.length} <code>[[wikilink]]</code> Bağlantısı (<span style="color:#34d399;">● Global</span> · <span style="color:#a78bfa;">● Proje</span>) — açmak için düğüme tıkla</div>
          <button type="button" id="_bgBack" class="btn btn-sm btn-ghost">← Not Görünümüne Dön</button>
        </div>
        <svg class="brain-graph-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="2. Beyin Bilgi Grafiği">
          ${edgesSvg}
          ${nodesSvg}
        </svg>`;

      $('_bgBack').onclick = () => {
        state.brainGraphMode = false;
        pane.classList.add('hidden');
        $('brainNoteDetail').classList.remove('hidden');
        renderBrainNoteDetail();
      };
      pane.querySelectorAll('[data-gnode]').forEach((g) => {
        g.onclick = () => {
          state.brainSelectedId = g.dataset.gnode;
          state.brainGraphMode = false;
          pane.classList.add('hidden');
          $('brainNoteDetail').classList.remove('hidden');
          renderBrainNoteList();
          renderBrainNoteDetail();
        };
      });
    }

    async function distillMessageToBrain(rawText, { fallbackTitle = 'Sohbet Özeti', source_chat_id = '', source_model = '' } = {}) {
      try {
        const res = await api('/api/brain/distill', {
          method: 'POST',
          body: { text: rawText, fallback_title: fallbackTitle },
        });
        const c = res.candidate || { title: fallbackTitle, content: rawText.slice(0, 1200), tags: [] };
        openBrainNoteModal({
          title: c.title,
          content: c.content,
          tags: c.tags,
          para: 'areas',
          scope: 'global',
          project: state.project,
          source_chat_id,
          source_model,
        });
      } catch {
        openBrainNoteModal({
          title: fallbackTitle,
          content: String(rawText || '').slice(0, 1200),
          para: 'inbox',
          scope: 'global',
          project: state.project,
          source_chat_id,
          source_model,
        });
      }
    }

    function openBrainNoteModal(prefill = {}, isEdit = false) {
      const buckets = state.bootstrap?.brain_para_buckets || [
        { id: 'inbox', label: 'Gelen Kutusu' },
        { id: 'projects', label: 'Projeler' },
        { id: 'areas', label: 'Alanlar' },
        { id: 'resources', label: 'Kaynaklar' },
        { id: 'archives', label: 'Arşiv' },
      ];
      const curPara = prefill.para || 'inbox';
      const curScope = prefill.scope || 'global';
      const curTags = Array.isArray(prefill.tags) ? prefill.tags.join(', ') : String(prefill.tags || '');

      openModal(
        isEdit ? '2. Beyin Notunu Düzenle' : '2. Beyin\'e Kalıcı Bilgi Ekle',
        `
          <p class="muted-sm" style="margin:0;">Notun <strong>Obsidian uyumlu .md</strong> olarak kaydedilir; <strong>Global</strong> seçersen tüm projelerde ve tüm modellerde (Ollama, Codex, Gemini, Claude, DeepSeek) ilgili sorularda otomatik hatırlanır.</p>
          <div class="form-field">
            <label>Başlık</label>
            <input id="bnTitle" class="input-dark" value="${esc(prefill.title || '')}" placeholder="Örn: Unity 6 URP & Input System Standartları" maxlength="140" />
          </div>
          <div class="form-row-2">
            <div class="form-field">
              <label>Kapsam</label>
              <select id="bnScope" class="select-dark">
                <option value="global" ${curScope === 'global' ? 'selected' : ''}>${curLang() === 'en' ? '🌐 Global (All Projects &amp; Models)' : '🌐 Global (Tüm Uygulama)'}</option>
                <option value="project" ${curScope === 'project' ? 'selected' : ''}>${curLang() === 'en' ? `📁 This Project (${esc(state.project || 'Active')})` : `📁 Yalnız Bu Proje (${esc(state.project || 'Aktif')})`}</option>
              </select>
            </div>
            <div class="form-field">
              <label>PARA Klasörü</label>
              <select id="bnPara" class="select-dark">
                ${buckets.map((b) => `<option value="${esc(b.id)}" ${b.id === curPara ? 'selected' : ''}>${esc(b.label)}</option>`).join('')}
              </select>
            </div>
          </div>
          <div class="form-field">
            <label>Ne zaman aç? (Yol Haritası yön ipucu — isteğe bağlı)</label>
            <input id="bnUseWhen" class="input-dark" value="${esc(prefill.use_when || '')}" placeholder="Örn: Arayüz tasarımı veya ton kararı verirken yön pusulası olarak aç" maxlength="160" />
          </div>
          <div class="form-field">
            <label>Etiketler (virgülle ayır — örn: unity, mimari, csharp)</label>
            <input id="bnTags" class="input-dark mono" value="${esc(curTags)}" placeholder="unity, mimari, performans" />
          </div>
          <div class="form-field">
            <label>İçerik (Markdown · başka notlara [[not-slug]] ile bağlanabilirsin)</label>
            <textarea id="bnBody" class="form-textarea" rows="8" placeholder="Kalıcı kural, mimari karar, öğrenilen ders veya referans özeti…">${esc(prefill.content || '')}</textarea>
          </div>
          <label class="chip-toggle">
            <input type="checkbox" id="bnPinned" ${prefill.pinned ? 'checked' : ''} />
            <span>📌 Çekirdek Bilgi olarak sabitle (her soruda öncelikli enjekte edilir)</span>
          </label>
        `,
        `<button class="btn btn-ghost" id="_bnCancel">Vazgeç</button>
         <button class="btn btn-primary" id="_bnSave">${isEdit ? 'Güncelle' : '2. Beyin\'e Kaydet'}</button>`
      );

      $('bnTitle').focus();
      $('_bnCancel').onclick = closeModal;
      $('_bnSave').onclick = async () => {
        const title = $('bnTitle').value.trim();
        const content = $('bnBody').value.trim();
        const scope = $('bnScope').value;
        const para = $('bnPara').value;
        const tags = $('bnTags').value.trim();
        const use_when = ($('bnUseWhen')?.value || '').trim();
        const pinned = $('bnPinned').checked;
        if (!title || !content) return toast('Başlık ve içerik gerekli.', 'warn');
        try {
          let res;
          if (isEdit && prefill.id) {
            const keepProj = scope === 'project' ? (prefill.project || state.project) : '';
            res = await api(`/api/brain/notes/${encodeURIComponent(prefill.id)}/update`, {
              method: 'POST',
              body: { title, content, scope, project: keepProj, para, tags, use_when, pinned },
            });
          } else {
            res = await api('/api/brain/notes', {
              method: 'POST',
              body: {
                title,
                content,
                scope,
                project: scope === 'project' ? state.project : '',
                para,
                tags,
                use_when,
                pinned,
                slug: prefill.slug || undefined,
                source_chat_id: prefill.source_chat_id || state.activeChatId || '',
                source_model: prefill.source_model || '',
              },
            });
          }
          state.brainStats = res.stats || state.brainStats;
          updateBrainCounters();
          closeModal();
          if (state.view === 'brain') await loadBrain(res.note?.id);
          toast(
            scope === 'global'
              ? `2. Beyin (Global) kaydedildi: ${res.note?.title || title}`
              : `2. Beyin (${state.project}) kaydedildi: ${res.note?.title || title}`,
            'ok',
            3600
          );
        } catch (err) {
          toast(err.message, 'err', 6000);
        }
      };
    }

    return {
      loadBrain,
      renderBrainNoteList,
      renderBrainNoteDetail,
      renderBrainGraph,
      distillMessageToBrain,
      openBrainNoteModal,
    };
  }

  window.POBrainView = { create: createBrainView };
})();

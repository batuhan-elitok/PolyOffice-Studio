/* PolyOffice Studio — Screen 4: Skill Center & Skill Lab Module (v2.33.0)
 * Extracted from app.js for modularity.
 */
(function () {
  'use strict';

  function stripSkillFrontmatterBody(content) {
    const lines = String(content || '').split(/\r?\n/);
    if (lines[0]?.trim() === '---') {
      const end = lines.slice(1).findIndex((l) => l.trim() === '---');
      if (end >= 0) return lines.slice(end + 2).join('\n').trim();
    }
    return String(content || '').trim();
  }

  function previewSkillSlug(raw) {
    const tr = { ç: 'c', ğ: 'g', ı: 'i', İ: 'i', ö: 'o', ş: 's', ü: 'u', Ç: 'c', Ğ: 'g', Ö: 'o', Ş: 's', Ü: 'u' };
    return String(raw || '')
      .replace(/[çğıİöşüÇĞÖŞÜ]/g, (c) => tr[c] || c)
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '')
      .slice(0, 64);
  }

  function createSkillsView(ctx) {
    const {
      $,
      esc,
      t,
      curLang,
      state,
      api,
      toast,
      openDrawer,
      closeDrawer,
      openModal,
      closeModal,
      confirmModal,
      loadBootstrap,
      statePillClass,
      stateLabel,
      SKILL_CAT_ORDER,
      skillCategoryLabel,
      toggleActiveChatSkill,
      setActiveChatSkills,
    } = ctx;

    async function loadSkills() {
      const res = await api('/api/skills');
      state.skills = res.skills || [];
      renderSkillsGrid();
    }

    function renderSkillsGrid() {
      const q = ($('skillSearch')?.value || '').trim().toLowerCase();
      const activeSet = new Set(state.activeChat?.skills || []);
      const baseList = state.skills.filter((s) => {
        if (state.skillFilter === 'approved' && (s.state !== 'approved' || s.archived)) return false;
        if (state.skillFilter === 'lab' && s.state !== 'lab') return false;
        if (state.skillFilter === 'archived' && !s.archived) return false;
        if (state.skillFilter === 'all' && s.archived) return false;
        if (q && !`${s.name} ${s.description} ${s.content}`.toLowerCase().includes(q)) return false;
        return true;
      });

      const catCounts = {};
      for (const s of baseList) {
        const c = SKILL_CAT_ORDER.includes(s.category) ? s.category : 'custom';
        catCounts[c] = (catCounts[c] || 0) + 1;
      }
      const catBar = $('skillCategoryBar');
      if (catBar) {
        const pills = [
          `<button type="button" class="skill-cat-pill ${state.skillCategory === 'all' ? 'active' : ''}" data-scat="all">${esc(t('skills.cat_all'))} <span class="skill-cat-count">${baseList.length}</span></button>`,
          ...SKILL_CAT_ORDER.filter((cid) => catCounts[cid] > 0 || state.skillCategory === cid).map(
            (cid) =>
              `<button type="button" class="skill-cat-pill ${state.skillCategory === cid ? 'active' : ''}" data-scat="${esc(cid)}">${esc(skillCategoryLabel(cid))} <span class="skill-cat-count">${catCounts[cid] || 0}</span></button>`
          ),
        ];
        catBar.innerHTML = pills.join('');
        catBar.querySelectorAll('[data-scat]').forEach((btn) => {
          btn.onclick = () => {
            state.skillCategory = btn.dataset.scat;
            renderSkillsGrid();
          };
        });
      }

      const list =
        state.skillCategory === 'all'
          ? baseList
          : baseList.filter((s) => (SKILL_CAT_ORDER.includes(s.category) ? s.category : 'custom') === state.skillCategory);

      const grid = $('skillsGrid');
      if (!grid) return;
      if (!list.length) {
        grid.innerHTML = `
          <div class="empty-blueprint">
            <div class="empty-icon">✦</div>
            <div class="empty-title">${curLang() === 'en' ? 'No Skills Found' : 'Gösterilecek Skill bulunamadı'}</div>
            <div class="empty-desc">${curLang() === 'en' ? 'Click <strong>Load 29 Superpowers &amp; Sample Skills</strong> or <strong>+ New Skill</strong> to add categorized coding, research, management, QA, and UX skills.' : "<strong>29 Superpowers &amp; Örnek Skill'i Yükle</strong> veya <strong>+ Yeni Skill</strong> ile kodlama, araştırma, yönetim, QA ve UX Skill'lerini ekleyebilirsin."}</div>
          </div>`;
        return;
      }

      const renderSkillCard = (s) => {
        const kb = ((s.utf8_bytes || 0) / 1024).toFixed(1);
        const inChat = !s.archived && s.state === 'approved' && activeSet.has(s.name);
        return `
          <div class="skill-card ${s.archived ? 'is-archived' : ''}" data-sid="${esc(s.id)}">
            <div class="skill-card-head">
              <span class="skill-card-name">${esc(s.name)}</span>
              <span style="display:inline-flex;gap:4px;flex-wrap:wrap;">
                ${inChat ? '<span class="pill pill-violet">✦ Active</span>' : ''}
                ${s.archived ? '<span class="pill pill-muted">Archived</span>' : `<span class="pill ${statePillClass(s.state)}">${esc(stateLabel(s.state))}</span>`}
                ${s.oversized ? '<span class="pill pill-amber">&gt;5.5 KB</span>' : ''}
              </span>
            </div>
            <div class="skill-card-desc">${esc(s.description || '—')}</div>
            <div class="skill-card-foot">
              <span>${esc(s.source)} · ${kb} KB</span>
              <span style="color:var(--accent-violet);font-weight:600;">${curLang() === 'en' ? 'Inspect →' : 'İncele →'}</span>
            </div>
          </div>`;
      };

      const grouped = new Map();
      for (const s of list) {
        const c = SKILL_CAT_ORDER.includes(s.category) ? s.category : 'custom';
        if (!grouped.has(c)) grouped.set(c, []);
        grouped.get(c).push(s);
      }

      grid.innerHTML = SKILL_CAT_ORDER.filter((cid) => grouped.has(cid))
        .map(
          (cid) => `
          <section class="skill-cat-section" data-cat-section="${esc(cid)}">
            <div class="skill-cat-head">
              <h3><span>${esc(skillCategoryLabel(cid))}</span> <span class="pill pill-muted">${grouped.get(cid).length}</span></h3>
            </div>
            <div class="skills-grid">
              ${grouped.get(cid).map(renderSkillCard).join('')}
            </div>
          </section>`
        )
        .join('');

      grid.querySelectorAll('.skill-card').forEach((c) => {
        c.onclick = () => openSkillDrawer(c.dataset.sid);
      });
    }

    function openSkillDrawer(sid) {
      const s = state.skills.find((x) => x.id === sid);
      if (!s) return;
      const rep = s.report || {};
      const kb = ((s.utf8_bytes || (s.content || '').length) / 1024).toFixed(2);
      const maxKb = ((s.max_skill_bytes || 5500) / 1024).toFixed(1);
      const failedChecks = Object.entries(rep.checks || {}).filter(([, ok]) => !ok).map(([k]) => k);
      const flags = rep.flags || [];
      const warnings = rep.warnings || [];
      const inChat = (state.activeChat?.skills || []).includes(s.name);

      const reportHtml = `
        <div class="skill-report-box">
          <div class="skill-report-meta">
            <span class="pill ${s.archived ? 'pill-muted' : statePillClass(s.state)}">${s.archived ? 'Arşivli' : esc(stateLabel(s.state))}</span>
            <span class="pill ${s.oversized ? 'pill-amber' : 'pill-sky'}">Boyut: ${kb} / ${maxKb} KB</span>
            ${s.digest ? `<span class="muted-sm mono">sha256:${esc(s.digest)}</span>` : ''}
          </div>
          ${failedChecks.length ? `<div class="skill-report-err">✕ Başarısız kontroller: <span class="mono">${esc(failedChecks.join(', '))}</span></div>` : ''}
          ${flags.length ? `<div class="skill-report-err">🛡 Güvenlik uyarısı (${flags.length} riskli kalıp yakalandı — otomatik onay engellendi)</div>` : ''}
          ${warnings.map((w) => `<div class="skill-report-warn">⚠ ${esc(w)}</div>`).join('')}
        </div>
      `;

      let footer = '<button class="btn btn-ghost" id="btnCloseSk">Kapat</button>';
      if (s.state === 'lab') {
        footer = `
          <button class="btn btn-danger" id="btnRejectSk">Reddet</button>
          <button class="btn btn-emerald" id="btnApproveSk">Onayla ve Aktifleştir</button>`;
      } else if (s.state === 'approved' && !s.archived) {
        footer = `
          <button class="btn btn-ghost" id="btnArchiveSk" style="margin-right:auto;">Arşivle</button>
          <button class="btn btn-secondary" id="btnReviseSk">✎ Yeni Sürüm</button>
          <button class="btn btn-primary" id="btnAttachSk">${inChat ? '✓ Sohbetten Çıkar' : '✦ Aktif Sohbete Ekle'}</button>`;
      } else if (s.archived) {
        footer = `
          <button class="btn btn-ghost" id="btnCloseSk">Kapat</button>
          <button class="btn btn-emerald" id="btnRestoreSk">Arşivden Çıkar</button>`;
      }

      openDrawer(
        s.name,
        `Durum: ${s.archived ? 'Arşivli' : stateLabel(s.state)} · Kaynak: ${s.source}`,
        `${reportHtml}<pre class="mono" style="background:var(--bg-void);padding:12px;border-radius:8px;border:1px solid var(--border-subtle);white-space:pre-wrap;font-size:12px;margin:0;">${esc(s.content)}</pre>`,
        footer
      );
      if ($('btnCloseSk')) $('btnCloseSk').onclick = closeDrawer;
      if ($('btnAttachSk')) {
        $('btnAttachSk').onclick = async () => {
          await toggleActiveChatSkill(s.name);
          closeDrawer();
          renderSkillsGrid();
        };
      }
      if ($('btnReviseSk')) {
        $('btnReviseSk').onclick = () => {
          closeDrawer();
          openNewSkillModal({ reviseSkill: s });
        };
      }
      if ($('btnArchiveSk')) {
        $('btnArchiveSk').onclick = async () => {
          const ok = await confirmModal(
            'Skill Sürümünü Arşivle',
            `<p><strong class="mono">${esc(s.name)}</strong> arşivlenecek ve yeni sohbet/plan seçimlerinde gizlenecek. İstediğin zaman "Arşivli" sekmesinden geri alabilirsin.</p>`,
            'Arşivle',
            'btn-danger'
          );
          if (!ok) return;
          try {
            const res = await api(`/api/skills/${encodeURIComponent(sid)}/archive`, {
              method: 'POST',
              body: { restore: false, confirmed: true },
            });
            state.skills = res.skills;
            closeDrawer();
            renderSkillsGrid();
            await loadBootstrap(state.project);
            toast(`Skill arşivlendi: ${s.name}`, 'ok');
          } catch (err) {
            toast(err.message, 'err', 6000);
          }
        };
      }
      if ($('btnRestoreSk')) {
        $('btnRestoreSk').onclick = async () => {
          try {
            const res = await api(`/api/skills/${encodeURIComponent(sid)}/archive`, {
              method: 'POST',
              body: { restore: true, confirmed: true },
            });
            state.skills = res.skills;
            closeDrawer();
            renderSkillsGrid();
            await loadBootstrap(state.project);
            toast(`Skill arşivden çıkarıldı: ${s.name}`, 'ok');
          } catch (err) {
            toast(err.message, 'err', 6000);
          }
        };
      }
      if ($('btnApproveSk')) {
        $('btnApproveSk').onclick = async () => {
          try {
            const res = await api(`/api/skills/${encodeURIComponent(sid)}/decide`, {
              method: 'POST',
              body: { approve: true, confirmed: true },
            });
            state.skills = res.skills;
            closeDrawer();
            renderSkillsGrid();
            await loadBootstrap(state.project);
            toast(`Skill onaylandı: ${s.name}`, 'ok');
          } catch (err) {
            toast(err.message, 'err', 6000);
          }
        };
      }
      if ($('btnRejectSk')) {
        $('btnRejectSk').onclick = async () => {
          const res = await api(`/api/skills/${encodeURIComponent(sid)}/decide`, {
            method: 'POST',
            body: { approve: false, confirmed: true },
          });
          state.skills = res.skills;
          closeDrawer();
          renderSkillsGrid();
          toast(`Skill reddedildi: ${s.name}`, 'warn');
        };
      }
    }

    async function loadSampleSkills() {
      try {
        const res = await api('/api/skills/load-samples', { method: 'POST', body: { project: state.project } });
        state.skills = res.skills;
        renderSkillsGrid();
        await loadBootstrap(state.project);
        toast(`${res.added} yeni örnek Skill onaylandı (toplam ${res.approved_count} onaylı).`, 'ok');
      } catch (err) {
        toast(err.message, 'err');
      }
    }

    function openNewSkillModal(opts = {}) {
      const attachToChat = Boolean(opts.attachToChat);
      const reviseSkill = opts.reviseSkill || null;
      let inputMode = 'form';

      const title = reviseSkill
        ? `Skill Yeni Sürüm · ${reviseSkill.name}`
        : attachToChat
        ? 'Yeni Skill Oluştur ve Sohbete Ekle'
        : 'Yeni Özel Skill Oluştur';

      const initBody = reviseSkill ? stripSkillFrontmatterBody(reviseSkill.content) : '';
      const initDesc = reviseSkill ? reviseSkill.description || '' : '';
      const initRaw = reviseSkill ? reviseSkill.content || '' : '';

      openModal(
        title,
        `
          <div class="seg-toggle seg-sm" id="skModeToggle" style="margin-bottom:10px;">
            <button type="button" class="seg-btn active" data-skm="form">Form ile Oluştur</button>
            <button type="button" class="seg-btn" data-skm="raw">SKILL.md Yapıştır</button>
          </div>
          <div id="skFormPane">
            <div class="form-field">
              <label>Skill Adı <span id="skSlugHint" class="muted-sm mono" style="margin-left:6px;">${reviseSkill ? esc(reviseSkill.name) : ''}</span></label>
              <input id="skName" class="input-dark mono" value="${esc(reviseSkill?.name || '')}" ${reviseSkill ? 'disabled' : ''} placeholder="ör. unity-csharp-gameplay veya samimi-sohbet" />
            </div>
            <div class="form-row-2">
              <div class="form-field">
                <label>Kısa Açıklama</label>
                <input id="skDesc" class="input-dark" value="${esc(initDesc)}" placeholder="Bu Skill ne zaman ve hangi kurallarla kullanılmalı?" />
              </div>
              <div class="form-field">
                <label>${curLang() === 'en' ? 'Category' : 'Kategori'}</label>
                <select id="skCategory" class="select-dark">
                  ${SKILL_CAT_ORDER.map((cid) => `<option value="${esc(cid)}" ${(reviseSkill?.category || 'coding') === cid ? 'selected' : ''}>${esc(skillCategoryLabel(cid))}</option>`).join('')}
                </select>
              </div>
            </div>
            <div class="form-field">
              <label>Skill Yönergesi (Markdown · önerilen &lt; 5.5 KB)</label>
              <textarea id="skBody" class="form-textarea mono" rows="7" placeholder="## Kurallar\n- Tüm fonksiyonlarda tip açıklaması kullan\n- Kenar durumları için unittest yaz">${esc(initBody)}</textarea>
            </div>
          </div>
          <div id="skRawPane" class="hidden">
            <div class="form-field">
              <label>Tam SKILL.md İçeriği (YAML frontmatter: name + description zorunlu)</label>
              <textarea id="skRawMd" class="form-textarea mono" rows="11" placeholder="---\nname: unity-csharp-gameplay\ndescription: Unity C# oyun mekaniği kuralları\n---\n\n## Kurallar\n- ...">${esc(initRaw)}</textarea>
            </div>
          </div>
          <div style="display:flex;flex-direction:column;gap:6px;margin-top:6px;">
            <label class="chip-toggle">
              <input type="checkbox" id="skAutoApprove" checked />
              <span>Statik güvenlik analizinden geçerse doğrudan onayla</span>
            </label>
            ${
              !reviseSkill
                ? `<label class="chip-toggle">
                     <input type="checkbox" id="skAttachChat" ${attachToChat ? 'checked' : ''} />
                     <span>Onaylanırsa aktif sohbete hemen ekle</span>
                   </label>`
                : ''
            }
          </div>
        `,
        `<button class="btn btn-ghost" id="_skCancel">Vazgeç</button>
         <button class="btn btn-primary" id="_skSave">${reviseSkill ? 'Yeni Sürüm Kaydet' : 'Skill Oluştur'}</button>`
      );

      document.querySelectorAll('#skModeToggle .seg-btn').forEach((b) => {
        b.onclick = () => {
          inputMode = b.dataset.skm;
          document.querySelectorAll('#skModeToggle .seg-btn').forEach((x) => x.classList.toggle('active', x === b));
          $('skFormPane').classList.toggle('hidden', inputMode !== 'form');
          $('skRawPane').classList.toggle('hidden', inputMode !== 'raw');
        };
      });
      if ($('skName') && !reviseSkill) {
        $('skName').oninput = () => {
          const slug = previewSkillSlug($('skName').value);
          if ($('skSlugHint')) $('skSlugHint').textContent = slug ? `→ ${slug}` : '';
        };
      }

      $('_skCancel').onclick = closeModal;
      $('_skSave').onclick = async () => {
        try {
          const payload =
            inputMode === 'raw'
              ? {
                  raw_markdown: $('skRawMd').value.trim(),
                  auto_approve: $('skAutoApprove').checked,
                  confirmed: true,
                  project: state.project,
                }
              : {
                  name: $('skName').value.trim(),
                  description: $('skDesc').value.trim(),
                  category: $('skCategory') ? $('skCategory').value : 'custom',
                  body: $('skBody').value.trim(),
                  auto_approve: $('skAutoApprove').checked,
                  confirmed: true,
                  project: state.project,
                };
          const endpoint = reviseSkill ? `/api/skills/${encodeURIComponent(reviseSkill.id)}/revise` : '/api/skills/create';
          const res = await api(endpoint, { method: 'POST', body: payload });
          state.skills = res.skills;
          closeModal();
          renderSkillsGrid();
          await loadBootstrap(state.project);

          const wantsAttach = !reviseSkill && Boolean($('skAttachChat')?.checked || attachToChat);
          if (res.approved) {
            if (wantsAttach && res.name) {
              const next = [...new Set([...(state.activeChat?.skills || []), res.name])];
              await setActiveChatSkills(next, { silent: true });
              toast(`Skill onaylandı ve aktif sohbete eklendi: ${res.name}`, 'ok', 4200);
            } else {
              toast(
                reviseSkill
                  ? `Yeni Skill sürümü onaylandı: ${res.name}`
                  : `Skill statik denetimden geçti ve onaylandı: ${res.name}`,
                'ok',
                4200
              );
            }
            if ((res.warnings || []).length) {
              toast(`Uyarı: ${res.warnings[0]}`, 'warn', 5500);
            }
          } else {
            const reasons = [];
            if ((res.failed_checks || []).length) reasons.push(`Kontrol: ${res.failed_checks.join(', ')}`);
            if ((res.flags || []).length) reasons.push('Güvenlik kalıbı yakalandı');
            toast(
              `Skill Lab taslağı olarak kaydedildi ancak onaylanamadı${reasons.length ? ` (${reasons.join(' · ')})` : ''}. Skill Merkezi'nden inceleyin.`,
              'warn',
              7000
            );
          }
        } catch (err) {
          toast(err.message, 'err', 5500);
        }
      };
    }

    return {
      loadSkills,
      renderSkillsGrid,
      openSkillDrawer,
      loadSampleSkills,
      openNewSkillModal,
    };
  }

  window.POSkillsView = {
    create: createSkillsView,
    stripSkillFrontmatterBody,
    previewSkillSlug,
  };
})();

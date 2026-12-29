/* PolyOffice Studio — Screen 5: Model Policy Center, Providers, OAuth/CLI Health & Quota Module (v2.36.0)
 * Extracted cleanly from app.js for maintainability.
 */
(function () {
  'use strict';

  function createProvidersView(ctx) {
    const {
      $,
      accountById,
      api,
      closeDrawer,
      closeModal,
      confirmModal,
      curLang,
      esc,
      famPillClass,
      formatCatalogDiffText,
      inferModelFamily,
      openDrawer,
      openModal,
      renderPlannerQuickStats,
      selectedManagerChoice,
      setHiddenSelectValue,
      setView,
      state,
      syncModelPickerTrigger,
      syncNetworkModeUI,
      t,
      toast,
      updateModelSelectors,
      updateTopbarQuotaAndCounts,
    } = ctx;

    // =========================================================================
    // MODEL & EFFORT POLICY CENTER (Hepsini Kullan / Sadece Seçtiklerim / Seviye)
    // =========================================================================
    const POLICY_FAMILIES = [
      { id: 'gemini', label: 'Gemini (Google · Neon / Carbon / Hydrogen)' },
      { id: 'anthropic', label: 'Claude (Anthropic · Opus / Sonnet)' },
      { id: 'openai', label: 'GPT / Codex (OpenAI)' },
      { id: 'ollama', label: 'Ollama (Yerel)' },
      { id: 'custom', label: 'Özel / OpenAI-Uyumlu (LM Studio · DeepSeek · OpenRouter)' },
    ];

    function modelBaseId(mid) {
      return String(mid || '').toLowerCase().replace(/-(low|medium|high|xhigh|max|ultra)$/, '');
    }

    async function savePolicy(nextPolicy) {
      const res = await api('/api/policy', { method: 'POST', body: nextPolicy });
      state.policy = res.policy;
      syncNetworkModeUI();
      renderPlannerQuickStats();
      renderPolicyOverview();
      return res.policy;
    }

    function renderPolicyOverview() {
      const box = $('policyOverviewCard');
      if (!box) return;
      const pol = state.policy || {
        mode: 'all_except_blocked',
        disabled_families: [],
        disabled_models: [],
        allowed_models: [],
        disabled_efforts: [],
        disabled_model_efforts: [],
        max_effort: 'xhigh',
        auto_scale_complexity: true,
        auto_failover: true,
        summary: 'Hepsi Açık',
      };
      syncAutoFailoverUI();
      syncNetworkModeUI();
      const badge = $('policySummaryBadge');
      const isEnPol = curLang() === 'en';
      if (badge) {
        const restricted = pol.summary && pol.summary !== 'Hepsi Açık';
        badge.className = `pill ${restricted ? 'pill-amber' : 'pill-emerald'}`;
        badge.textContent = !restricted ? (isEnPol ? 'All Open' : 'Hepsi Açık') : pol.summary;
      }

      const famButtons = POLICY_FAMILIES.map((f) => {
        const off = (pol.disabled_families || []).includes(f.id);
        return `<button type="button" class="policy-toggle-pill ${off ? 'is-off' : 'is-on'}" data-pfam="${esc(f.id)}" title="${off ? (isEnPol ? 'Click to enable' : 'Açmak için tıkla') : (isEnPol ? 'Click to disable' : 'Kapatmak için tıkla')}">
          <span>${off ? '✕' : '✓'}</span> ${esc(f.label.split(' ')[0])}
        </button>`;
      }).join('');

      box.innerHTML = `
        <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;">
          <div class="policy-fam-row">
            <span class="muted-sm">${isEnPol ? 'Quick Family Toggles:' : 'Hızlı Aile Anahtarları:'}</span>
            ${famButtons}
          </div>
          <div class="muted-sm">
            ${isEnPol ? 'Mode:' : 'Mod:'} <strong>${pol.mode === 'only_allowed' ? (isEnPol ? 'Selected Models Only' : 'Sadece Seçili Modeller') : (isEnPol ? 'All (Except Blocked)' : 'Hepsi (Engellenenler Hariç)')}</strong>
            · ${isEnPol ? 'Max Effort:' : 'Maks. Efor:'} <strong class="mono">${esc(pol.max_effort || 'xhigh')}</strong>
            · ${isEnPol ? 'Complexity Scaling:' : 'Zorluğa Göre Ölçekleme:'} <strong>${pol.auto_scale_complexity !== false ? (isEnPol ? 'On' : 'Açık') : (isEnPol ? 'Off' : 'Kapalı')}</strong>
          </div>
        </div>
        <div class="muted-sm">${isEnPol ? 'Tip: Disable an entire family (like <strong>Claude</strong>) in one click or use <strong>⚙ Edit Rules</strong> for fine-grained model/effort limits.' : 'Örnek kullanım: Tek tıkla <strong>Claude</strong>\'u komple kapatabilir veya <strong>⚙ Kuralları Düzenle</strong> ile "Claude Sonnet açık ama high seviyesi kapalı" gibi model/seviye bazlı ince kural koyabilirsin.'}</div>
      `;

      box.querySelectorAll('[data-pfam]').forEach((btn) => {
        btn.onclick = async () => {
          const fam = btn.dataset.pfam;
          const cur = new Set(pol.disabled_families || []);
          if (cur.has(fam)) cur.delete(fam);
          else cur.add(fam);
          try {
            await savePolicy({ ...pol, disabled_families: [...cur] });
            toast(`${fam.toUpperCase()} ailesi ${cur.has(fam) ? 'devre dışı bırakıldı' : 'etkinleştirildi'}.`, 'ok');
          } catch (err) {
            toast(err.message, 'err');
          }
        };
      });
    }

    function openPolicyDrawer() {
      const pol = JSON.parse(
        JSON.stringify(
          state.policy || {
            mode: 'all_except_blocked',
            disabled_families: [],
            disabled_models: [],
            allowed_models: [],
            disabled_efforts: [],
            disabled_model_efforts: [],
            max_effort: 'xhigh',
            auto_scale_complexity: true,
          }
        )
      );
      const pool = (state.bootstrap?.model_pool || []).filter((m) => m.kind !== 'mock');

      // Group live models by family -> base model -> available tiers
      const grouped = new Map();
      for (const m of pool) {
        const fam = inferModelFamily(m.model, m.family);
        const base = modelBaseId(m.model);
        if (!grouped.has(fam)) grouped.set(fam, new Map());
        const byBase = grouped.get(fam);
        if (!byBase.has(base)) byBase.set(base, new Set());
        const tierMatch = m.model.toLowerCase().match(/-(low|medium|high|xhigh)$/);
        if (tierMatch) {
          byBase.get(base).add(tierMatch[1]);
        } else {
          ['low', 'medium', 'high', 'xhigh'].forEach((t) => byBase.get(base).add(t));
        }
      }

      const renderBody = () => {
        const prevScroll = $('drawerBody').scrollTop;
        const famChecks = POLICY_FAMILIES.map((f) => {
          const off = pol.disabled_families.includes(f.id);
          return `<button type="button" class="policy-toggle-pill ${off ? 'is-off' : 'is-on'}" data-dpfam="${esc(f.id)}">
            ${off ? '✕' : '✓'} ${esc(f.label.split(' (')[0])}
          </button>`;
        }).join('');

        const effChips = ['low', 'medium', 'high', 'xhigh']
          .map((ef) => {
            const blocked = pol.disabled_efforts.includes(ef);
            return `<button type="button" class="tier-btn ${blocked ? 'blocked' : 'active'}" data-dpeff="${ef}">${ef}</button>`;
          })
          .join('');

        let matrixHtml = '';
        for (const famObj of POLICY_FAMILIES) {
          const byBase = grouped.get(famObj.id);
          if (!byBase || !byBase.size) continue;
          const famOff = pol.disabled_families.includes(famObj.id);
          const rows = [...byBase.entries()]
            .sort((a, b) => a[0].localeCompare(b[0]))
            .map(([base, tiersSet]) => {
              const isChecked =
                pol.mode === 'only_allowed'
                  ? pol.allowed_models.includes(base)
                  : !pol.disabled_models.includes(base);
              const tiers = ['low', 'medium', 'high', 'xhigh'].filter((t) => tiersSet.has(t));
              const tierBtns = tiers
                .map((t) => {
                  const key = `${base}::${t}`;
                  const isBlocked = pol.disabled_model_efforts.includes(key) || pol.disabled_efforts.includes(t);
                  return `<button type="button" class="tier-btn ${isBlocked ? 'blocked' : 'active'}" data-dm-tier="${esc(key)}" title="${isBlocked ? 'Bu seviyeyi aç' : 'Bu seviyeyi kapat'}">${t}</button>`;
                })
                .join('');
              return `
                <div class="policy-model-row" style="${famOff ? 'opacity:0.45;' : ''}">
                  <label class="policy-model-left">
                    <input type="checkbox" class="dp-model-cb" data-base="${esc(base)}" ${isChecked ? 'checked' : ''} />
                    <span class="mono">${esc(base)}</span>
                  </label>
                  <div class="policy-tier-btns">${tierBtns}</div>
                </div>`;
            })
            .join('');
          matrixHtml += `
            <div class="policy-group">
              <div class="policy-group-head">
                <span>${esc(famObj.label)}</span>
                <span class="pill ${famOff ? 'pill-red' : 'pill-emerald'}">${famOff ? 'AİLE KAPALI' : 'AKTİF'}</span>
              </div>
              ${rows}
            </div>`;
        }
        if (!matrixHtml) {
          matrixHtml = '<div class="empty-inline">Henüz canlı sağlayıcı modeli yüklenmedi.</div>';
        }

        $('drawerBody').innerHTML = `
          <div class="form-field">
            <label>Genel Kullanım Modu</label>
            <div class="seg-toggle" id="dpModeToggle">
              <button type="button" class="seg-btn ${pol.mode === 'all_except_blocked' ? 'active' : ''}" data-pmode="all_except_blocked">Hepsini Kullan (Engellenenler Hariç)</button>
              <button type="button" class="seg-btn ${pol.mode === 'only_allowed' ? 'active' : ''}" data-pmode="only_allowed">Sadece Seçtiklerimi Kullan</button>
            </div>
          </div>

          <div class="form-field">
            <label>Model Aileleri (1 tıkla komple kapat/aç)</label>
            <div class="policy-fam-row">${famChecks}</div>
          </div>

          <div class="form-row-2">
            <div class="form-field">
              <label>Maksimum Efor Tavanı</label>
              <select id="dpMaxEffort" class="select-dark">
                ${['low', 'medium', 'high', 'xhigh'].map((e) => `<option value="${e}" ${pol.max_effort === e ? 'selected' : ''}>${e}</option>`).join('')}
              </select>
            </div>
            <div class="form-field">
              <label>Genel Seviye Anahtarları (tıkla kapat/aç)</label>
              <div class="policy-tier-btns" style="padding-top:4px;">${effChips}</div>
            </div>
          </div>

          <label class="chip-toggle">
            <input type="checkbox" id="dpAutoScale" ${pol.auto_scale_complexity !== false ? 'checked' : ''} />
            <span>Görev zorluğuna göre alt model ve düşünme süresini otomatik ayarla</span>
          </label>

          <div class="form-field">
            <label>Model &amp; Seviye Bazlı İnce Kurallar (${pol.mode === 'only_allowed' ? 'İşaretli modeller İZİNLİ' : 'İşareti kaldırılan model ENGELLİ'} · Seviye butonuna tıkla kapat)</label>
            <div class="policy-matrix">${matrixHtml}</div>
          </div>
        `;

        // Rebind interactive controls inside drawer (stopPropagation prevents accidental backdrop dismiss)
        $('drawerBody').querySelectorAll('[data-pmode]').forEach((b) => {
          b.onclick = (e) => {
            e.stopPropagation();
            pol.mode = b.dataset.pmode;
            if (pol.mode === 'only_allowed' && !pol.allowed_models.length) {
              const allBases = [];
              grouped.forEach((m) => m.forEach((_, base) => allBases.push(base)));
              pol.allowed_models = allBases.filter((x) => !pol.disabled_models.includes(x));
            }
            renderBody();
          };
        });
        $('drawerBody').querySelectorAll('[data-dpfam]').forEach((b) => {
          b.onclick = (e) => {
            e.stopPropagation();
            const f = b.dataset.dpfam;
            if (pol.disabled_families.includes(f)) pol.disabled_families = pol.disabled_families.filter((x) => x !== f);
            else pol.disabled_families.push(f);
            renderBody();
          };
        });
        $('drawerBody').querySelectorAll('[data-dpeff]').forEach((b) => {
          b.onclick = (e) => {
            e.stopPropagation();
            const ef = b.dataset.dpeff;
            if (pol.disabled_efforts.includes(ef)) pol.disabled_efforts = pol.disabled_efforts.filter((x) => x !== ef);
            else pol.disabled_efforts.push(ef);
            renderBody();
          };
        });
        $('dpMaxEffort').onchange = () => {
          pol.max_effort = $('dpMaxEffort').value;
        };
        $('dpAutoScale').onchange = () => {
          pol.auto_scale_complexity = $('dpAutoScale').checked;
        };
        $('drawerBody').querySelectorAll('.dp-model-cb').forEach((cb) => {
          cb.onchange = () => {
            const base = cb.dataset.base;
            if (pol.mode === 'only_allowed') {
              if (cb.checked) {
                if (!pol.allowed_models.includes(base)) pol.allowed_models.push(base);
              } else {
                pol.allowed_models = pol.allowed_models.filter((x) => x !== base);
              }
            } else {
              if (cb.checked) {
                pol.disabled_models = pol.disabled_models.filter((x) => x !== base);
              } else if (!pol.disabled_models.includes(base)) {
                pol.disabled_models.push(base);
              }
            }
          };
        });
        $('drawerBody').querySelectorAll('[data-dm-tier]').forEach((b) => {
          b.onclick = (e) => {
            e.stopPropagation();
            const key = b.dataset.dmTier;
            if (pol.disabled_model_efforts.includes(key)) {
              pol.disabled_model_efforts = pol.disabled_model_efforts.filter((x) => x !== key);
            } else {
              pol.disabled_model_efforts.push(key);
            }
            renderBody();
          };
        });
        $('drawerBody').scrollTop = prevScroll;
      };

      openDrawer(
        'AI Model & Seviye Kullanım Kuralları',
        'Yönetici AI ve Hızlı Plan bu kurallara kesin olarak uyar',
        '',
        `
          <button class="btn btn-ghost" id="btnResetPolicy" style="margin-right:auto;">Tümünü Aç (Sıfırla)</button>
          <button class="btn btn-ghost" id="btnCancelPolicy">Vazgeç</button>
          <button class="btn btn-primary" id="btnSavePolicy">Kuralları Kaydet</button>
        `
      );
      renderBody();

      $('btnCancelPolicy').onclick = closeDrawer;
      $('btnResetPolicy').onclick = async () => {
        try {
          await savePolicy({
            mode: 'all_except_blocked',
            disabled_families: [],
            disabled_models: [],
            allowed_models: [],
            disabled_efforts: [],
            disabled_model_efforts: [],
            max_effort: 'xhigh',
            auto_scale_complexity: true,
          });
          closeDrawer();
          toast('Tüm model ve seviyeler tekrar açıldı.', 'ok');
        } catch (err) {
          toast(err.message, 'err');
        }
      };
      $('btnSavePolicy').onclick = async () => {
        try {
          await savePolicy(pol);
          closeDrawer();
          toast(`Model kuralları kaydedildi: ${state.policy.summary}`, 'ok');
        } catch (err) {
          toast(err.message, 'err', 5000);
        }
      };
    }

    // =========================================================================
    // SCREEN 5: PROVIDERS & LIVE QUOTA
    // =========================================================================
    function syncAutoFailoverUI() {
      const on = state.policy?.auto_failover !== false;
      if ($('chkAutoFailover')) $('chkAutoFailover').checked = on;
      if ($('autoFailoverWrap')) $('autoFailoverWrap').classList.toggle('is-on', on);
      if ($('autoFailoverLabel')) $('autoFailoverLabel').textContent = on ? t('models.failover_on') : t('models.failover_off');
    }

    async function toggleAutoFailover(enabled) {
      const next = { ...(state.policy || {}), auto_failover: Boolean(enabled) };
      try {
        await savePolicy(next);
        syncAutoFailoverUI();
      syncNetworkModeUI();
        toast(enabled ? t('models.failover_on') : t('models.failover_off'), 'ok', 2800);
      } catch (err) {
        toast(err.message, 'err', 4500);
        syncAutoFailoverUI();
      syncNetworkModeUI();
      }
    }

    function useAccountInComposer(accountId) {
      const pool = state.bootstrap?.model_pool || [];
      const acc = accountById(accountId);
      if (!acc) return;
      const match = pool.find((m) => m.account_id === accountId);
      const val = match
        ? `${match.account_id}::${match.model}::${match.effort || 'default'}`
        : `${acc.id}::${acc.default_model || 'default'}::${acc.default_effort || 'default'}`;
      setHiddenSelectValue($('managerSelect'), val);
      syncModelPickerTrigger('manager');
      if (state.activeChatId && state.project) {
        api(`/api/chats/${encodeURIComponent(state.activeChatId)}/update`, {
          method: 'POST',
          body: { project: state.project, model_choice: selectedManagerChoice() },
        }).catch(() => {});
      }
      setView('planner');
      toast(`⚡ ${acc.label} (${match?.model || acc.default_model || 'default'})`, 'ok', 2800);
    }

    function renderProvidersView() {
      syncAutoFailoverUI();
      syncNetworkModeUI();
      renderPolicyOverview();
      const accounts = state.bootstrap?.accounts || [];
      const detected = state.bootstrap?.detected || {};
      const pool = state.bootstrap?.model_pool || [];

      // 1. Live Quota Hero (deduplicated per provider kind + active email + bucket + window)
      const allUsageRows = [];
      const seenQuotaKeys = new Set();
      for (const acc of accounts) {
        const emailNorm = String(acc.bound_email || '').trim().toLowerCase();
        const displayOwner = acc.bound_email ? `${acc.bound_email} (${acc.kind_short || acc.kind})` : acc.label;
        for (const ur of acc.health?.usage || []) {
          const dedupKey = `${acc.kind || ''}|${emailNorm || acc.id}|${String(ur.bucket || '').toLowerCase()}|${String(ur.window || '').toLowerCase()}`;
          if (seenQuotaKeys.has(dedupKey)) continue;
          seenQuotaKeys.add(dedupKey);
          allUsageRows.push({ account: displayOwner, ...ur });
        }
      }
      if (allUsageRows.length) {
        $('liveQuotaSection').classList.remove('hidden');
        $('quotaBarsGrid').innerHTML = allUsageRows
          .map((r) => {
            const pct = parseInt(String(r.remaining || '0').replace('%', ''), 10) || 0;
            const fill = pct >= 50 ? 'fill-ok' : pct >= 20 ? 'fill-warn' : 'fill-low';
            let resetLabel = 'Kota tam (aktif pencere başlamadı)';
            if (r.reset_at && !String(r.reset_at).startsWith('1970-')) {
              const parsed = new Date(r.reset_at);
              resetLabel = Number.isNaN(parsed.getTime())
                ? `Yenileme: ${r.reset_at}`
                : `Yenileme: ${parsed.toLocaleString('tr-TR', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })}`;
            }
            return `
              <div class="quota-card">
                <div class="quota-card-top">
                  <div>
                    <div style="font-weight:700;font-size:13px;">${esc(r.bucket)}</div>
                    <div class="muted-sm">${esc(r.window)} · ${esc(r.account)}</div>
                  </div>
                  <span class="quota-pct">${esc(r.remaining)}</span>
                </div>
                <div class="quota-track"><div class="quota-fill ${fill}" style="width:${Math.max(0, Math.min(100, pct))}%"></div></div>
                <div class="muted-sm">${esc(resetLabel)}</div>
              </div>`;
          })
          .join('');
      } else {
        $('liveQuotaSection').classList.add('hidden');
      }

      // 2. Local CLI Discovery Grid
      const cliKinds = ['antigravity_cli', 'codex_cli', 'gemini_cli', 'claude_cli', 'ollama_local'];
      const kindMeta = Object.fromEntries((state.bootstrap?.provider_kinds || []).map((k) => [k.kind, k]));
      $('cliDiscoveryGrid').innerHTML = cliKinds
        .map((k) => {
          const info = detected[k];
          const meta = kindMeta[k] || { short: k, install_hint: '' };
          const installed = Boolean(info?.installed);
          const pill = info
            ? `<span class="pill ${installed ? 'pill-emerald' : 'pill-muted'}">${installed ? 'KURULU' : 'YOK'}</span>`
            : `<span class="pill pill-muted">${curLang() === 'en' ? 'NOT SCANNED' : 'TARANMADI'}</span>`;
          const sub = info
            ? installed
              ? `${info.version || 'kurulu'}`
              : `Kurulum: ${info.install_hint || meta.install_hint}`
            : 'Taramak için yukarıdan "Yerel CLI\'ları Tara" tıklayın.';
          const hasAccount = accounts.some((a) => a.kind === k);
          const footerAction = installed
            ? hasAccount
              ? '<span class="pill pill-emerald">✓ Hesaplara Bağlı</span>'
              : '<button class="btn btn-sm btn-emerald quick-add-detected-btn">Hesaplara Ekle</button>'
            : `<button class="btn btn-sm btn-ghost copy-hint-btn" data-hint="${esc(info?.install_hint || meta.install_hint)}">Kurulum Komutunu Kopyala</button>`;
          return `
            <div class="cli-card ${installed ? 'installed' : ''}">
              <div class="cli-card-head">
                <strong>${esc(meta.short)}</strong>
                ${pill}
              </div>
              <div class="muted-sm">${esc(sub)}</div>
              ${installed && info.display_path ? `<div class="cli-path mono">${esc(info.display_path)}</div>` : ''}
              <div>${footerAction}</div>
            </div>`;
        })
        .join('');

      document.querySelectorAll('.quick-add-detected-btn').forEach((b) => {
        b.onclick = () => $('btnAddDetected').click();
      });

      document.querySelectorAll('.copy-hint-btn').forEach((b) => {
        b.onclick = async () => {
          try {
            await navigator.clipboard.writeText(b.dataset.hint);
            toast(`Panoya kopyalandı: ${b.dataset.hint}`, 'ok');
          } catch {
            toast(b.dataset.hint, 'info', 5000);
          }
        };
      });

      // 3. Registered Accounts Grouped by Provider Family (Gemini / GPT / Claude / Local)
      const isEn = curLang() === 'en';
      const providerGroupKey = (a) => {
        if (a.kind === 'antigravity_cli' || a.kind === 'gemini_cli' || a.kind === 'gemini_api') return 'gemini';
        if (a.kind === 'codex_cli' || a.kind === 'openai_api') return 'openai';
        if (a.kind === 'claude_cli' || a.kind === 'anthropic_api') return 'anthropic';
        return 'local';
      };
      const groupDefs = [
        {
          key: 'gemini',
          dot: 'dot-gemini',
          title: isEn ? 'Google Gemini Accounts' : 'Google Gemini Hesapları',
          addKind: 'gemini',
          addLabel: isEn ? '+ Add Gemini' : '+ Gemini Ekle',
        },
        {
          key: 'openai',
          dot: 'dot-openai',
          title: isEn ? 'OpenAI / GPT & Codex Accounts' : 'OpenAI / GPT & Codex Hesapları',
          addKind: 'gpt',
          addLabel: isEn ? '+ Add GPT' : '+ GPT Ekle',
        },
        {
          key: 'anthropic',
          dot: 'dot-claude',
          title: isEn ? 'Anthropic Claude Accounts' : 'Anthropic Claude Hesapları',
          addKind: 'claude',
          addLabel: isEn ? '+ Add Claude' : '+ Claude Ekle',
        },
        {
          key: 'local',
          dot: 'dot-local',
          title: isEn ? 'Local & Custom Models' : 'Yerel & Özel Modeller',
          addKind: null,
          addLabel: '',
        },
      ];

      const renderAccountCard = (a) => {
        const accModels = pool.filter((m) => m.account_id === a.id);
        let healthBadge = '<span class="pill pill-sky">HAZIR</span>';
        if (a.health) {
          if (!a.health.ok) {
            healthBadge = `<span class="pill pill-red">${isEn ? 'ERROR' : 'HATA'}</span>`;
          } else if (a.health.authenticated === false) {
            healthBadge = `<span class="pill pill-amber">${isEn ? 'SIGN-IN NEEDED' : 'GİRİŞ BEKLİYOR'}</span>`;
          } else {
            healthBadge = `<span class="pill pill-emerald">${isEn ? 'ONLINE' : 'ÇEVRİMİÇİ'}</span>`;
          }
        } else if (a.kind === 'mock') {
          healthBadge = `<span class="pill pill-muted">${isEn ? 'LOCAL' : 'YEREL'}</span>`;
        }
        const chips = accModels
          .slice(0, 24)
          .map((m) => `<span class="model-chip">${esc(m.model)}</span>`)
          .join('');
        const isoBadge = a.isolated
          ? `<span class="pill pill-muted" title="${esc(isEn ? 'Isolated browser OAuth profile directory' : 'İzole tarayıcı OAuth profil klasörü')}">${isEn ? 'Isolated' : 'İzole'}</span>`
          : '';
        const boundEmail = String(a.bound_email || a.health?.active_email || '').trim();
        const labelEmail = ((a.label || '').match(/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/) || [''])[0].toLowerCase();
        const emailMismatch = Boolean(boundEmail && labelEmail && labelEmail !== boundEmail.toLowerCase());
        const liveSessionRow = boundEmail
          ? `<div class="muted-sm" style="margin-top:5px;display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
               <span class="pill ${emailMismatch ? 'pill-amber' : 'pill-emerald'}" style="font-size:11.5px;font-weight:600;" title="${esc(isEn ? 'Verified local bound account email' : 'Bu profilin bağlı olduğu gerçek e-posta adresi')}">📧 ${esc(boundEmail)}</span>
               ${emailMismatch ? `<button type="button" class="btn btn-xs btn-ghost acc-sync-email-btn" data-aid="${esc(a.id)}" data-email="${esc(boundEmail)}">${isEn ? 'Sync label' : '↻ Adı eşitle'}</button>` : ''}
             </div>`
          : a.kind.endsWith('_cli')
          ? `<div class="muted-sm" style="margin-top:5px;display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
               <span class="pill pill-amber" style="font-size:11px;">⚠ ${isEn ? 'Bound email not detected — click Browser Sign-In' : 'Bağlı e-posta tespit edilemedi — Tarayıcıdan Giriş yap'}</span>
             </div>`
          : '';
        const renameBtn =
          a.id !== 'mock-local'
            ? `<button type="button" class="acc-rename-btn" data-aid="${esc(a.id)}" title="${esc(isEn ? 'Rename account' : 'Hesap adını düzenle')}">✎</button>`
            : '';
        return `
          <div class="account-card">
            <div class="account-head">
              <div style="min-width:0;">
                <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                  <strong>${esc(a.label)}</strong>
                  ${renameBtn}
                  <span class="pill ${famPillClass(a.family)}">${esc(a.kind_short)}</span>
                  ${isoBadge}
                </div>
                ${liveSessionRow}
                <div class="muted-sm" style="margin-top:3px;">${esc(a.health?.detail || a.kind_label)}</div>
              </div>
              ${healthBadge}
            </div>
            <div class="account-meta">
              <span>${isEn ? 'Mode' : 'Mod'}: <strong>${esc(a.billing_label)}</strong></span>
              <span>${isEn ? 'Parallel' : 'Paralel'}: <strong>${a.max_concurrency}</strong></span>
              <span>${isEn ? 'Daily' : 'Günlük'}: <strong>${a.max_daily_calls} ${isEn ? 'calls' : 'çağrı'}${a.is_paid_api ? ` / $${a.max_daily_usd}` : ''}</strong></span>
            </div>
            <div class="model-chips-cloud">${chips || `<span class="muted-sm">${isEn ? 'Run health check to load models.' : 'Model listesi için sağlık kontrolü yapın.'}</span>`}</div>
            <div class="account-actions">
              <button class="btn btn-sm btn-emerald acc-use-btn" data-aid="${esc(a.id)}">${esc(t('models.use_account'))}</button>
              ${a.kind.endsWith('_cli') ? `<button class="btn btn-sm btn-secondary acc-login-btn" data-aid="${esc(a.id)}">🔑 ${isEn ? 'Browser Sign-In' : 'Tarayıcıdan Giriş'}</button>` : ''}
              <button class="btn btn-sm btn-ghost acc-health-btn" data-aid="${esc(a.id)}">${isEn ? 'Check Health & Models' : 'Sağlık &amp; Modelleri Oku'}</button>
              ${['codex_cli', 'gemini_cli', 'claude_cli'].includes(a.kind) ? `<button class="btn btn-sm btn-ghost acc-cli-upd-btn" data-kind="${esc(a.kind)}" title="${esc(isEn ? 'Upgrade CLI to latest version and pull newly released models' : 'CLI sürümünü en güncel sürüme yükselt ve yeni çıkan modelleri çek')}">⬆ ${isEn ? 'Update CLI' : 'CLI Güncelle'}</button>` : ''}
              ${a.id !== 'mock-local' ? `<button class="btn btn-sm btn-ghost acc-del-btn" data-aid="${esc(a.id)}">${isEn ? 'Delete' : 'Sil'}</button>` : ''}
            </div>
          </div>`;
      };

      const grouped = { gemini: [], openai: [], anthropic: [], local: [] };
      for (const a of accounts) {
        grouped[providerGroupKey(a)].push(a);
      }

      $('accountsGrid').innerHTML = groupDefs
        .filter((g) => grouped[g.key].length > 0)
        .map((g) => {
          const items = grouped[g.key];
          const addBtn = g.addKind
            ? `<button type="button" class="btn btn-xs btn-secondary acc-group-add-btn" data-kind="${esc(g.addKind)}">${esc(g.addLabel)}</button>`
            : '';
          return `
            <div class="acc-group-section" data-group="${esc(g.key)}">
              <div class="acc-group-head">
                <div class="acc-group-title">
                  <span class="acc-fam-dot ${g.dot}"></span>
                  <span>${esc(g.title)}</span>
                  <span class="pill pill-muted">${items.length}</span>
                </div>
                ${addBtn}
              </div>
              <div class="accounts-grid">${items.map(renderAccountCard).join('')}</div>
            </div>`;
        })
        .join('');

      document.querySelectorAll('.acc-group-add-btn').forEach((b) => {
        b.onclick = () => openBrowserLoginModal(b.dataset.kind);
      });
      document.querySelectorAll('.acc-rename-btn').forEach((b) => {
        b.onclick = () => openRenameAccountModal(b.dataset.aid);
      });
      document.querySelectorAll('.acc-sync-email-btn').forEach((b) => {
        b.onclick = async () => {
          const email = b.dataset.email || '';
          if (!email) return;
          try {
            const res = await api(`/api/providers/accounts/${encodeURIComponent(b.dataset.aid)}/update`, {
              method: 'POST',
              body: { label: email },
            });
            if (state.bootstrap) {
              state.bootstrap.accounts = res.accounts;
              state.bootstrap.model_pool = res.model_pool;
            }
            updateModelSelectors();
            updateTopbarQuotaAndCounts();
            renderProvidersView();
            toast(curLang() === 'en' ? `Synced label to ${email}` : `Hesap adı "${email}" ile eşitlendi.`, 'ok');
          } catch (err) {
            toast(err.message, 'err', 4500);
          }
        };
      });
      document.querySelectorAll('.acc-use-btn').forEach((b) => {
        b.onclick = () => useAccountInComposer(b.dataset.aid);
      });
      document.querySelectorAll('.acc-login-btn').forEach((b) => {
        b.onclick = async () => {
          try {
            const res = await api(`/api/providers/accounts/${encodeURIComponent(b.dataset.aid)}/login`, { method: 'POST', body: {} });
            toast(
              res.launched
                ? (curLang() === 'en' ? 'Browser sign-in window opened — complete login to sync.' : 'Tarayıcı giriş ekranı açıldı — girişi tamamlayınca hesap otomatik güncellenecek.')
                : (curLang() === 'en' ? 'CLI not installed or test mode active.' : 'CLI kurulu değil veya test modu aktif.'),
              res.launched ? 'ok' : 'warn',
              5000
            );
          } catch (err) {
            toast(err.message, 'err', 5000);
          }
        };
      });

      document.querySelectorAll('.acc-health-btn').forEach((b) => {
        b.onclick = async () => {
          b.disabled = true;
          b.textContent = 'Kontrol ediliyor…';
          try {
            const res = await api(`/api/providers/accounts/${encodeURIComponent(b.dataset.aid)}/health`, { method: 'POST', body: {} });
            if (state.bootstrap) {
              state.bootstrap.accounts = res.accounts;
              state.bootstrap.model_pool = res.model_pool;
            }
            updateModelSelectors();
            updateTopbarQuotaAndCounts();
            renderProvidersView();
            const diffTxt = formatCatalogDiffText(res.catalog_diff);
            const msg = diffTxt
              ? `${res.health.detail || 'Modeller güncellendi.'} (${diffTxt})`
              : res.health.detail || 'Sağlık kontrolü tamamlandı.';
            toast(msg, res.health.ok ? 'ok' : 'warn', diffTxt ? 5500 : 3500);
          } catch (err) {
            toast(err.message, 'err', 5000);
            renderProvidersView();
          }
        };
      });

      document.querySelectorAll('.acc-cli-upd-btn').forEach((b) => {
        b.onclick = async () => {
          const kind = b.dataset.kind;
          if (!kind) return;
          b.disabled = true;
          b.textContent = curLang() === 'en' ? 'Updating…' : 'Güncelleniyor…';
          toast(
            curLang() === 'en'
              ? 'Updating official CLI to latest and syncing new models…'
              : 'Resmî CLI en güncel sürüme yükseltiliyor ve yeni modeller çekiliyor…',
            'info',
            6000
          );
          try {
            const res = await api('/api/providers/install-cli', { method: 'POST', body: { kind } });
            if (state.bootstrap && res.accounts) {
              state.bootstrap.accounts = res.accounts;
              state.bootstrap.model_pool = res.model_pool || state.bootstrap.model_pool;
              state.bootstrap.detected = res.detected || state.bootstrap.detected;
            }
            updateModelSelectors();
            updateTopbarQuotaAndCounts();
            renderProvidersView();
            const diffTxt = formatCatalogDiffText(res.catalog_diff);
            toast(
              diffTxt
                ? (curLang() === 'en' ? `CLI updated (${res.package}) · ${diffTxt}` : `CLI güncellendi (${res.package}) · ${diffTxt}`)
                : (curLang() === 'en' ? `CLI updated (${res.package}) and live models synced.` : `CLI güncellendi (${res.package}) ve canlı modeller eşitlendi.`),
              'ok',
              5500
            );
          } catch (err) {
            toast(err.message, 'err', 6000);
            renderProvidersView();
          }
        };
      });

      document.querySelectorAll('.acc-del-btn').forEach((b) => {
        b.onclick = async () => {
          const ok = await confirmModal('Hesabı Sil', '<p>Seçili hesap Windows DPAPI kasasından silinsin mi?</p>', 'Sil', 'btn-danger');
          if (!ok) return;
          try {
            const res = await api(`/api/providers/accounts/${encodeURIComponent(b.dataset.aid)}`, { method: 'DELETE' });
            state.bootstrap.accounts = res.accounts;
            state.bootstrap.model_pool = res.model_pool;
            updateModelSelectors();
            updateTopbarQuotaAndCounts();
            renderProvidersView();
            toast('Hesap silindi.', 'ok');
          } catch (err) {
            toast(err.message, 'err');
          }
        };
      });
    }

    function openRenameAccountModal(accountId) {
      const acc = accountById(accountId);
      if (!acc || acc.id === 'mock-local') return;
      const isEn = curLang() === 'en';
      openModal(
        isEn ? 'Rename Account' : 'Hesap Adını Düzenle',
        `
          <p class="muted-sm" style="margin:0 0 10px;">
            ${isEn ? 'Give this account a clear name so you can easily tell accounts apart in the model selector.' : 'Model seçicide hesapları kolayca ayırt edebilmek için istediğin özel adı ver.'}
          </p>
          <div class="form-field">
            <label>${isEn ? 'Account Name' : 'Hesap Adı'}</label>
            <input id="renameAccInput" class="input-dark" maxlength="80" value="${esc(acc.label)}" placeholder="${esc(isEn ? 'Account label' : 'Hesap adı')}" />
          </div>
        `,
        `
          <button type="button" class="btn btn-ghost" id="_rnAccCancel">${esc(t('turn.cancel_btn'))}</button>
          <button type="button" class="btn btn-emerald" id="_rnAccSave">${isEn ? 'Save Name' : 'Adı Kaydet'}</button>
        `
      );
      const inp = $('renameAccInput');
      if (inp) {
        inp.focus();
        inp.select();
      }
      $('_rnAccCancel').onclick = closeModal;
      const doSave = async () => {
        const label = (inp?.value || '').trim();
        if (!label) {
          toast(isEn ? 'Account name cannot be empty.' : 'Hesap adı boş olamaz.', 'warn');
          return;
        }
        const btn = $('_rnAccSave');
        if (btn) btn.disabled = true;
        try {
          const res = await api(`/api/providers/accounts/${encodeURIComponent(acc.id)}/update`, {
            method: 'POST',
            body: { label },
          });
          if (state.bootstrap) {
            state.bootstrap.accounts = res.accounts;
            state.bootstrap.model_pool = res.model_pool;
          }
          closeModal();
          updateModelSelectors();
          updateTopbarQuotaAndCounts();
          renderProvidersView();
          toast(isEn ? `Account renamed to "${label}".` : `Hesap adı "${label}" olarak güncellendi.`, 'ok');
        } catch (err) {
          toast(err.message, 'err', 4500);
          if (btn) btn.disabled = false;
        }
      };
      $('_rnAccSave').onclick = doSave;
      if (inp) {
        inp.onkeydown = (e) => {
          if (e.key === 'Enter') {
            e.preventDefault();
            doSave();
          }
        };
      }
    }

    async function openBrowserLoginModal(providerFamilyKey = 'gemini') {
      // Refresh CLI detection quietly if not yet scanned
      if (!state.bootstrap?.detected || !Object.keys(state.bootstrap.detected).length) {
        try {
          const sc = await api('/api/providers/scan', { method: 'POST', body: {} });
          if (state.bootstrap) state.bootstrap.detected = sc.detected || {};
        } catch (_e) { if (window.poDiag) window.poDiag('providers_view', _e); }
      }

      const specs = {
        gemini: {
          kind: 'gemini_cli',
          altApi: 'gemini_api',
          titleTr: 'Google / Gemini Hesabı Bağla (API Key’siz)',
          titleEn: 'Connect Google / Gemini Account (No API Key)',
          baseLabel: 'Gemini (Google)',
          descTr: 'Google hesabınla doğrudan tarayıcıdan OAuth girişi yaparsın (API key gerekmez, 0 TL ek fatura). Her yeni hesap ayrı bir profil klasöründe tutulur; 1. hesabından çıkış yapmadan 2. Gemini hesabını bağlayabilirsin.',
          descEn: 'Sign in directly with your Google account in the browser (no API key required). Each account uses an isolated profile directory so you can stay signed in to multiple Gemini accounts at once.',
          pkg: '@google/gemini-cli',
        },
        gpt: {
          kind: 'codex_cli',
          altApi: 'openai_api',
          titleTr: 'ChatGPT / GPT Hesabı Bağla (API Key’siz)',
          titleEn: 'Connect ChatGPT / GPT Account (No API Key)',
          baseLabel: 'GPT / ChatGPT',
          descTr: 'ChatGPT Plus/Pro hesabınla doğrudan tarayıcıdan OpenAI OAuth girişi açılır (API key gerekmez). İzole CODEX_HOME profili sayesinde 2+ ChatGPT hesabını yan yana bağlayıp kota bitince otomatik geçiş yapabilirsin.',
          descEn: 'Opens official OpenAI ChatGPT browser OAuth sign-in (no API key required). Uses an isolated CODEX_HOME profile so multiple ChatGPT accounts run side-by-side with automatic quota failover.',
          pkg: '@openai/codex',
        },
        claude: {
          kind: 'claude_cli',
          altApi: 'anthropic_api',
          titleTr: 'Claude Hesabı Bağla (API Key’siz)',
          titleEn: 'Connect Claude Account (No API Key)',
          baseLabel: 'Claude',
          descTr: 'Claude aboneliğinle doğrudan tarayıcıdan Anthropic OAuth girişi açılır (API key gerekmez). İzole CLAUDE_CONFIG_DIR profili sayesinde 1. hesabını bozmadan 2. Claude hesabını bağlayabilirsin.',
          descEn: 'Opens official Anthropic Claude browser OAuth sign-in (no API key required). Uses an isolated CLAUDE_CONFIG_DIR profile so multiple Claude accounts coexist seamlessly.',
          pkg: '@anthropic-ai/claude-code',
        },
      };
      const sp = specs[providerFamilyKey] || specs.gemini;
      const isEn = curLang() === 'en';
      const existing = (state.bootstrap?.accounts || []).filter((a) => a.kind === sp.kind).length;
      const suggestedLabel = existing > 0 ? `${sp.baseLabel} #${existing + 1}` : sp.baseLabel;
      const det = state.bootstrap?.detected?.[sp.kind];
      const installed = Boolean(det?.installed);

      const statusBadge = installed
        ? `<span class="pill pill-emerald">✓ ${isEn ? 'Official CLI Ready' : 'Resmî CLI Hazır'} ${det.version ? `(${esc(det.version)})` : ''}</span>`
        : `<span class="pill pill-amber">⬇ ${isEn ? `Official CLI (${sp.pkg}) not installed yet` : `Resmî CLI (${sp.pkg}) henüz kurulu değil`}</span>`;

      openModal(
        isEn ? sp.titleEn : sp.titleTr,
        `
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:10px;flex-wrap:wrap;">
            ${statusBadge}
            <span class="pill pill-sky">0 TL API · OAuth</span>
          </div>
          <p class="muted-sm" style="margin:0 0 12px;line-height:1.55;">${esc(isEn ? sp.descEn : sp.descTr)}</p>
          <div class="form-field">
            <label>${isEn ? 'Account Name (e.g. Work Gemini, Personal #2)' : 'Hesap Adı (ör. Kişisel Gemini, Okul Hesabı #2)'}</label>
            <input id="oaLabel" class="input-dark" value="${esc(suggestedLabel)}" />
          </div>
          <label class="chip-toggle" style="margin-top:4px;">
            <input type="checkbox" id="oaIsolated" checked />
            <span>${isEn ? 'Isolated profile folder (keep existing accounts signed in)' : 'Ayrı izole profil oluştur (mevcut hesabından çıkış yapmadan yeni hesap ekle)'}</span>
          </label>
          <div id="oaProgressBox" class="muted-sm hidden" style="margin-top:10px;padding:8px 10px;border-radius:8px;background:rgba(52,211,153,0.08);border:1px solid rgba(52,211,153,0.28);color:#6ee7b7;"></div>
        `,
        `
          <button type="button" class="btn btn-ghost" id="_oaApiFallback" style="margin-right:auto;font-size:11.5px;">${isEn ? 'Use API Key instead →' : 'İstersen API Key ile bağla →'}</button>
          <button type="button" class="btn btn-ghost" id="_oaCancel">${esc(t('turn.cancel_btn'))}</button>
          <button type="button" class="btn btn-emerald" id="_oaConnect">
            ${installed ? (isEn ? '🌐 Sign In in Browser' : '🌐 Tarayıcıda Giriş Yap & Bağla') : (isEn ? '⬇ Install CLI & Sign In' : '⬇ Otomatik Kur & Tarayıcıda Giriş Aç')}
          </button>
        `
      );

      $('oaLabel')?.focus();
      $('_oaCancel').onclick = closeModal;
      $('_oaApiFallback').onclick = () => {
        closeModal();
        openAddAccountModal(sp.altApi);
      };
      $('_oaConnect').onclick = async () => {
        const btn = $('_oaConnect');
        const prog = $('oaProgressBox');
        const label = ($('oaLabel')?.value || '').trim() || suggestedLabel;
        const isolated = Boolean($('oaIsolated')?.checked);
        btn.disabled = true;
        prog.classList.remove('hidden');
        try {
          if (!installed) {
            prog.textContent = isEn
              ? `Installing official ${sp.pkg} via npm (10–30 sec)…`
              : `Resmî ${sp.pkg} kuruluyor (10–30 sn sürebilir)…`;
            const ins = await api('/api/providers/install-cli', { method: 'POST', body: { kind: sp.kind } });
            if (state.bootstrap && ins.detected) state.bootstrap.detected = ins.detected;
          }
          prog.textContent = isEn
            ? 'Opening official browser sign-in window…'
            : 'Resmî tarayıcı giriş penceresi açılıyor…';
          const res = await api('/api/providers/oauth-connect', {
            method: 'POST',
            body: { kind: sp.kind, label, isolated },
          });
          if (!res.installed) {
            throw new Error(`CLI bulunamadı. Manuel kurulum: ${res.install_hint}`);
          }
          state.bootstrap.accounts = res.accounts;
          state.bootstrap.model_pool = res.model_pool;
          updateModelSelectors();
          updateTopbarQuotaAndCounts();
          renderProvidersView();
          closeModal();
          toast(
            isEn
              ? `🌐 ${label} created — complete sign-in in the opened browser window!`
              : `🌐 ${label} eklendi — açılan pencerede/tarayıcıda hesabına giriş yap!`,
            'ok',
            6000
          );
        } catch (err) {
          btn.disabled = false;
          prog.style.color = '#fda4af';
          prog.textContent = err.message;
          toast(err.message, 'err', 6500);
        }
      };
    }

    function openAddAccountModal(presetKind = null) {
      const kinds = state.bootstrap?.provider_kinds || [];
      const billings = state.bootstrap?.billing_modes || [];
      const presets = state.bootstrap?.openai_compat_presets || [];
      const existingCountFor = (kind) => (state.bootstrap?.accounts || []).filter((a) => a.kind === kind).length;
      openModal(
        'Yeni Sağlayıcı Hesabı / Model Bağla',
        `
          <div class="form-field">
            <label>Sağlayıcı Türü</label>
            <select id="naKind" class="select-dark">
              ${kinds.map((k) => `<option value="${esc(k.kind)}">${esc(k.label)}</option>`).join('')}
            </select>
          </div>
          <div class="form-field hidden" id="naPresetsWrap">
            <label>Hızlı Şablon Seç (tek tıkla doldur)</label>
            <div class="compat-preset-row" id="naPresetsRow">
              ${presets.map((p) => `<button type="button" class="compat-preset-btn" data-cpre="${esc(p.id)}">${esc(p.label)}</button>`).join('')}
            </div>
          </div>
          <div class="form-row-2">
            <div class="form-field">
              <label>Hesap Etiketi</label>
              <input id="naLabel" class="input-dark" value="Antigravity" />
            </div>
            <div class="form-field">
              <label>Faturalama Modu</label>
              <select id="naBilling" class="select-dark">
                ${billings.map((b) => `<option value="${esc(b.value)}">${esc(b.label)}</option>`).join('')}
              </select>
            </div>
          </div>
          <div class="form-field" id="naSecretWrap">
            <label id="naSecretLbl">API Anahtarı (Yalnızca Windows DPAPI ile şifrelenir)</label>
            <input id="naSecret" type="password" class="input-dark mono" placeholder="sk-... / AIza..." />
          </div>
          <div class="form-row-2">
            <div class="form-field">
              <label>Varsayılan Model</label>
              <input id="naModel" class="input-dark mono" value="gemini-4-neon-high" />
            </div>
            <div class="form-field">
              <label id="naPathLbl">CLI Yolu veya Sunucu URL (isteğe bağlı)</label>
              <input id="naPath" class="input-dark mono" placeholder="Otomatik tespit" />
            </div>
          </div>
          <div class="form-row-2">
            <div class="form-field">
              <label>Paralel İşçi Sınırı (1–8)</label>
              <input id="naConc" type="number" min="1" max="8" class="input-dark" value="2" />
            </div>
            <div class="form-field">
              <label>Günlük Çağrı Tavanı (adet)</label>
              <input id="naCalls" type="number" min="1" class="input-dark" value="200" placeholder="200 çağrı" />
            </div>
          </div>
          <div class="form-field">
            <label>Günlük USD Bütçe Tavanı ($) — Abonelik CLI ve Yerel için 0 bırak</label>
            <input id="naUsd" type="number" step="0.5" min="0" class="input-dark" value="0" placeholder="0.00 USD" />
          </div>
        `,
        `<button class="btn btn-ghost" id="_naCancel">Vazgeç</button>
         <button class="btn btn-primary" id="_naSave">Kasaya Kaydet</button>`
      );

      const defaults = {
        antigravity_cli: ['Antigravity', 'gemini-4-neon-high', '0', 'Otomatik tespit'],
        codex_cli: ['Codex CLI', 'gpt-5.4', '0', 'Otomatik tespit'],
        gemini_cli: ['Gemini CLI', 'gemini-2.5-pro', '0', 'Otomatik tespit'],
        claude_cli: ['Claude CLI', 'sonnet', '0', 'Otomatik tespit'],
        ollama_local: ['Ollama Yerel', 'qwen2.5-coder:14b', '0', 'http://127.0.0.1:11434'],
        gemini_api: ['Gemini API', 'gemini-2.5-pro', '5', '—'],
        anthropic_api: ['Anthropic API', 'claude-sonnet-4-6', '5', '—'],
        openai_api: ['OpenAI API', 'gpt-5.4', '5', '—'],
        openai_compat: ['LM Studio (Yerel)', 'local-model', '0', 'http://127.0.0.1:1234/v1'],
      };

      const applyCompatPreset = (preset) => {
        if (!preset) return;
        $('naLabel').value = preset.label.split(' (')[0];
        $('naPath').value = preset.base_url;
        $('naBilling').value = preset.billing;
        $('naModel').value = preset.default_model;
        $('naUsd').value = preset.billing === 'api_budgeted' ? '5' : '0';
        $('naSecretLbl').textContent = preset.needs_key
          ? 'API Anahtarı (Zorunlu · Windows DPAPI şifreli)'
          : 'API Anahtarı (Yerel 127.0.0.1 için boş bırakılabilir)';
        document.querySelectorAll('#naPresetsRow .compat-preset-btn').forEach((b) => {
          b.classList.toggle('active', b.dataset.cpre === preset.id);
        });
      };

      document.querySelectorAll('#naPresetsRow .compat-preset-btn').forEach((b) => {
        b.onclick = () => applyCompatPreset(presets.find((p) => p.id === b.dataset.cpre));
      });

      const syncKind = () => {
        const k = $('naKind').value;
        const meta = kinds.find((x) => x.kind === k);
        const isCompat = k === 'openai_compat';
        if (meta) $('naBilling').value = meta.default_billing;
        const [lbl, mod, usd, pathHint] = defaults[k] || [k, 'default', '0', ''];
        const nth = existingCountFor(k) + 1;
        $('naLabel').value = nth > 1 ? `${lbl} #${nth}` : lbl;
        $('naModel').value = mod;
        $('naUsd').value = usd;
        $('naPath').placeholder = pathHint;
        $('naPath').value = isCompat ? 'http://127.0.0.1:1234/v1' : '';
        $('naPathLbl').textContent = isCompat
          ? 'Base URL (127.0.0.1 yerel veya https:// uzak)'
          : k === 'ollama_local'
          ? 'Yerel Ollama URL'
          : 'CLI Yolu (isteğe bağlı)';
        $('naSecretWrap').classList.toggle('hidden', !meta?.is_api);
        $('naPresetsWrap').classList.toggle('hidden', !isCompat);
        if (isCompat && presets[0]) applyCompatPreset(presets[0]);
        else $('naSecretLbl').textContent = 'API Anahtarı (Yalnızca Windows DPAPI ile şifrelenir)';
      };
      $('naKind').onchange = syncKind;
      if (presetKind && [...$('naKind').options].some((o) => o.value === presetKind)) {
        $('naKind').value = presetKind;
      }
      syncKind();

      $('_naCancel').onclick = closeModal;
      $('_naSave').onclick = async () => {
        try {
          const k = $('naKind').value;
          const res = await api('/api/providers/accounts', {
            method: 'POST',
            body: {
              kind: k,
              label: $('naLabel').value.trim(),
              billing_mode: $('naBilling').value,
              secret: $('naSecret').value.trim(),
              default_model: $('naModel').value.trim(),
              cli_path: k.endsWith('_cli') ? $('naPath').value.trim() : '',
              base_url: k === 'ollama_local' || k === 'openai_compat' ? $('naPath').value.trim() : '',
              max_concurrency: Number($('naConc').value),
              max_daily_calls: Number($('naCalls').value),
              max_daily_usd: Number($('naUsd').value),
            },
          });
          state.bootstrap.accounts = res.accounts;
          state.bootstrap.model_pool = res.model_pool;
          closeModal();
          updateModelSelectors();
          updateTopbarQuotaAndCounts();
          renderProvidersView();
          toast(`Hesap kaydedildi: ${res.account.label} — modeller için "Sağlık" tıklayabilirsin.`, 'ok', 4200);
        } catch (err) {
          toast(err.message, 'err', 5500);
        }
      };
    }

    return {
      savePolicy,
      renderPolicyOverview,
      openPolicyDrawer,
      syncAutoFailoverUI,
      toggleAutoFailover,
      useAccountInComposer,
      renderProvidersView,
      openBrowserLoginModal,
      openAddAccountModal,
    };
  }

  window.PolyOfficeModules = window.PolyOfficeModules || {};
  window.PolyOfficeModules.createProvidersView = createProvidersView;
})();

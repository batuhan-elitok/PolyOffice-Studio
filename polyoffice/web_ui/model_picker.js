/* PolyOffice Studio — Searchable Model & Effort Picker Module (extracted from app.js) */
(() => {
  'use strict';

  function create(ctx) {
    const {
      $,
      esc,
      t,
      curLang,
      state,
      api,
      setView,
      closeContextMenu,
      selectedManagerChoice,
      toggleAutoFailover,
      renderArchFlowGraph,
      persistActiveObserverPrefs,
      inferModelFamily,
      effortLabel,
    } = ctx;

  const EFFORT_LABELS_TR = {
    default: 'Standart',
    none: 'Kapalı',
    minimal: 'Minimal',
    low: 'Düşük',
    medium: 'Orta',
    high: 'Yüksek',
    xhigh: 'Maks',
    max: 'Maks',
    ultra: 'Ultra',
    persistent: 'Sürekli',
  };
  const EFFORT_ORDER = ['low', 'medium', 'high', 'xhigh', 'max', 'ultra', 'persistent', 'default'];

  function stripTierSuffix(modelId) {
    const m = String(modelId || '').trim();
    const match = m.match(/^(.*)-(low|medium|high|xhigh|max|ultra|persistent)$/i);
    if (match) return { base: match[1], tier: match[2].toLowerCase() };
    return { base: m, tier: '' };
  }

  function formatCatalogDiffText(diff) {
    if (!diff || typeof diff !== 'object') return '';
    const added = Array.isArray(diff.added) ? diff.added.filter(Boolean) : [];
    const removed = Array.isArray(diff.removed) ? diff.removed.filter(Boolean) : [];
    if (!added.length && !removed.length) return '';
    const parts = [];
    if (added.length) {
      const sample = added.slice(0, 3).map((m) => `+${prettyModelName(stripTierSuffix(m).base)}`).join(', ');
      parts.push(added.length > 3 ? `${sample} (+${added.length - 3})` : sample);
    }
    if (removed.length) {
      const sample = removed.slice(0, 3).map((m) => `-${prettyModelName(stripTierSuffix(m).base)}`).join(', ');
      parts.push(removed.length > 3 ? `${sample} (-${removed.length - 3})` : sample);
    }
    return parts.join(' · ');
  }

  function prettyModelName(baseSlug) {
    const raw = String(baseSlug || '').trim();
    const low = raw.toLowerCase();
    const known = {
      'mock-manager': curLang() === 'en' ? 'Mock Manager' : 'Mock Yönetici',
      'mock-coder': curLang() === 'en' ? 'Mock Developer' : 'Mock Geliştirici',
      'mock-qa': 'Mock QA',
      auto: curLang() === 'en' ? 'Auto' : 'Otomatik',
    };
    if (known[low]) return known[low];
    const mGpt = low.match(/^gpt-(\d+(?:\.\d+)?)(?:-(.+))?$/);
    if (mGpt) {
      const rest = mGpt[2]
        ? ' ' + mGpt[2].split(/[-_]+/).map((w) => (w ? w[0].toUpperCase() + w.slice(1) : '')).join(' ')
        : '';
      return `GPT-${mGpt[1]}${rest}`;
    }
    const mClaude = low.match(/^claude-(opus|sonnet|haiku)-(\d+)(?:-(\d+))?(?:-(.+))?$/);
    if (mClaude) {
      const fam = mClaude[1][0].toUpperCase() + mClaude[1].slice(1);
      const ver = mClaude[3] ? `${mClaude[2]}.${mClaude[3]}` : mClaude[2];
      const extra = mClaude[4]
        ? ' ' + mClaude[4].split(/[-_]+/).map((w) => (w ? w[0].toUpperCase() + w.slice(1) : '')).join(' ')
        : '';
      return `Claude ${fam} ${ver}${extra}`;
    }
    return raw
      .split(/[-_]+/)
      .map((w) => (w.toLowerCase() === 'gpt' ? 'GPT' : w ? w[0].toUpperCase() + w.slice(1) : ''))
      .join(' ');
  }

  function classifyModelBadge(item) {
    if (item.kind === 'ollama_local' || (item.kind === 'openai_compat' && item.billing_mode === 'local_zero_cost')) {
      return { cls: 'mp-tag-local', text: 'Yerel · 0 İnternet' };
    }
    if (item.kind === 'openai_compat' && item.billing_mode === 'free_tier') {
      return { cls: 'mp-tag-chat', text: 'Özel · Ücretsiz Katman' };
    }
    if (item.is_paid_api) return { cls: 'mp-tag-paid', text: item.kind === 'openai_compat' ? 'OpenAI-Uyumlu · API' : 'Ücretli API' };
    if (item.kind === 'codex_cli') {
      return { cls: 'mp-tag-codex', text: 'Codex · 0 TL API' };
    }
    if (item.kind === 'antigravity_cli' || item.kind === 'gemini_cli' || item.kind === 'claude_cli') {
      return { cls: 'mp-tag-chat', text: 'Abonelik · 0 TL API' };
    }
    return null;
  }

  function buildNormalizedPickerEntries() {
    const pool = state.bootstrap?.model_pool || [];
    const byKey = new Map();

    for (const c of pool) {
      const { base, tier } = stripTierSuffix(c.model);
      const key = `${c.account_id}::${base}`;
      let entry = byKey.get(key);
      if (!entry) {
        entry = {
          key,
          account_id: c.account_id,
          account_label: c.account_label,
          kind: c.kind,
          kind_short: c.kind_short || c.kind,
          family: inferModelFamily(c.model, c.family),
          billing_mode: c.billing_mode || '',
          is_paid_api: Boolean(c.is_paid_api),
          base,
          title: prettyModelName(base),
          variants: {}, // effort -> { model, effort, value }
          defaultValue: `${c.account_id}::${c.model}::${c.effort || 'default'}`,
        };
        byKey.set(key, entry);
      }

      const supported = Array.isArray(c.efforts) && c.efforts.length ? c.efforts : [c.effort || 'default'];
      if (tier) {
        entry.variants[tier] = {
          model: c.model,
          effort: tier,
          value: `${c.account_id}::${c.model}::${tier}`,
        };
      } else {
        const effsToAdd =
          supported.length > 1
            ? supported
            : c.kind !== 'mock' && c.kind !== 'ollama_local' && c.kind !== 'openai_compat'
            ? ['low', 'medium', 'high', 'xhigh']
            : supported;
        for (const eff of effsToAdd) {
          const e = String(eff || 'default').toLowerCase();
          if (!entry.variants[e]) {
            entry.variants[e] = {
              model: c.model,
              effort: e,
              value: `${c.account_id}::${c.model}::${e}`,
            };
          }
        }
      }
    }

    const entries = [...byKey.values()].map((en) => {
      const effs = Object.keys(en.variants).sort((a, b) => {
        const ia = EFFORT_ORDER.indexOf(a);
        const ib = EFFORT_ORDER.indexOf(b);
        return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib);
      });
      en.efforts = effs;
      const pref = effs.includes('high') ? 'high' : effs.includes('medium') ? 'medium' : effs[0] || 'default';
      en.defaultEffort = pref;
      en.defaultValue = en.variants[pref]?.value || en.defaultValue;
      return en;
    });
    return entries;
  }

  function findPickerEntryForValue(rawVal) {
    const entries = buildNormalizedPickerEntries();
    const [accId, mod, eff] = String(rawVal || '').split('::');
    const { base, tier } = stripTierSuffix(mod || '');
    const exact = entries.find((e) => e.account_id === accId && e.base === base);
    if (exact) {
      const resolvedEff = tier || (eff && exact.variants[eff] ? eff : exact.defaultEffort);
      return { entry: exact, effort: resolvedEff };
    }
    const first = entries[0];
    return first ? { entry: first, effort: first.defaultEffort } : null;
  }

  function setHiddenSelectValue(selectEl, val) {
    if (!selectEl || !val) return;
    if (![...selectEl.options].some((o) => o.value === val)) {
      const opt = document.createElement('option');
      opt.value = val;
      opt.textContent = val;
      selectEl.appendChild(opt);
    }
    selectEl.value = val;
  }

  function syncModelPickerTrigger(target) {
    const sel = target === 'observer' ? $('observerModelSelect') : $('managerSelect');
    const btn = target === 'observer' ? $('observerPickerBtn') : $('managerPickerBtn');
    if (!sel || !btn) return;
    const found = findPickerEntryForValue(sel.value);
    if (!found) return;
    const { entry, effort } = found;
    const isLocal =
      entry.kind === 'mock' ||
      entry.kind === 'ollama_local' ||
      (entry.kind === 'openai_compat' && entry.billing_mode === 'local_zero_cost');
    const famCls =
      entry.kind === 'mock'
        ? 'fam-mock'
        : isLocal
        ? 'fam-local'
        : `fam-${entry.family}`;
    const effLabel = effortLabel(effort);
    const scopeTag =
      target === 'manager'
        ? `<span class="mp-scope-tag ${isLocal ? 'is-local' : 'is-cloud'}" title="${esc(
            isLocal
              ? (curLang() === 'en' ? 'Runs locally on your PC' : 'Bilgisayarında yerel çalışır')
              : (curLang() === 'en' ? 'Sends prompt to cloud provider' : 'Bulut sağlayıcıya bağlanır')
          )}">${isLocal ? (curLang() === 'en' ? 'Local' : 'Yerel') : (curLang() === 'en' ? 'Cloud' : 'Bulut')}</span>`
        : '';
    btn.innerHTML = `
      <span class="mp-dot ${esc(famCls)}"></span>
      <span class="mp-name">${esc(entry.title)}</span>
      ${effort && effort !== 'default' ? `<span class="mp-effort-tag">${esc(effLabel)}</span>` : ''}
      ${scopeTag}
      <span class="mp-caret">▾</span>
    `;
    btn.title = `${entry.account_label} · ${entry.title} (${effLabel})`;
    if (target === 'manager') syncInlineEffortBar(entry, effort);
  }

  function syncInlineEffortBar(entry, activeEffort) {
    const bar = $('inlineEffortBar');
    if (!bar) return;
    const avail = entry.efforts.filter((e) => e !== 'default');
    if (!entry || entry.kind === 'mock' || entry.kind === 'ollama_local' || (entry.kind === 'openai_compat' && avail.length < 2)) {
      bar.classList.add('hidden');
      return;
    }
    const pills = avail.length >= 2 ? avail : ['low', 'medium', 'high', 'xhigh'];
    bar.classList.remove('hidden');
    bar.innerHTML = pills
      .map((ef) => {
        const supported = Boolean(entry.variants[ef]) || !stripTierSuffix(entry.variants[entry.defaultEffort]?.model || '').tier;
        const isAct = ef === activeEffort;
        return `<button type="button" class="eff-chip ${isAct ? 'active' : ''}" data-ieff="${esc(ef)}" ${supported ? '' : 'disabled'}>${esc(effortLabel(ef))}</button>`;
      })
      .join('');
    bar.querySelectorAll('.eff-chip').forEach((b) => {
      b.onclick = () => {
        const ef = b.dataset.ieff;
        const sel = $('managerSelect');
        const targetVal = entry.variants[ef]?.value || `${entry.account_id}::${entry.base}::${ef}`;
        setHiddenSelectValue(sel, targetVal);
        syncModelPickerTrigger('manager');
        if (state.activeChatId && state.project) {
          api(`/api/chats/${encodeURIComponent(state.activeChatId)}/update`, {
            method: 'POST',
            body: { project: state.project, model_choice: selectedManagerChoice() },
          }).catch(() => {});
        }
      };
    });
  }

  function closeModelPicker() {
    const pop = $('modelPickerPopover');
    if (pop) pop.classList.add('hidden');
    if ($('managerPickerBtn')) $('managerPickerBtn').setAttribute('aria-expanded', 'false');
    if ($('observerPickerBtn')) $('observerPickerBtn').setAttribute('aria-expanded', 'false');
    state.pickerTarget = null;
  }

  function openModelPicker(target, triggerEl) {
    const pop = $('modelPickerPopover');
    if (!pop || !triggerEl) return;
    if (state.pickerTarget === target && !pop.classList.contains('hidden')) {
      closeModelPicker();
      return;
    }
    closeContextMenu();
    state.pickerTarget = target;
    triggerEl.setAttribute('aria-expanded', 'true');

    const sel = target === 'observer' ? $('observerModelSelect') : $('managerSelect');
    const entries = buildNormalizedPickerEntries();
    let cur = findPickerEntryForValue(sel.value);
    let activeEffort = cur?.effort || 'high';
    let searchTerm = '';
    let activeAccFilter = '';

    const applySelection = (entry, chosenEff, closeAfter = true) => {
      const eff = entry.variants[chosenEff] ? chosenEff : entry.defaultEffort;
      const val = entry.variants[eff]?.value || entry.defaultValue;
      setHiddenSelectValue(sel, val);
      syncModelPickerTrigger(target);
      try {
        localStorage.setItem(target === 'observer' ? 'po_observer_model' : 'po_manager_model', val);
      } catch (_e) { if (window.poDiag) window.poDiag('model_picker', _e); }
      if (target === 'observer') {
        persistActiveObserverPrefs();
      } else if (target === 'manager' && state.activeChatId && state.project) {
        const mc = selectedManagerChoice();
        api(`/api/chats/${encodeURIComponent(state.activeChatId)}/update`, {
          method: 'POST',
          body: { project: state.project, model_choice: mc },
        }).catch(() => {});
      }
      if (state.officeSubTab === 'team') renderArchFlowGraph();
      if (closeAfter) closeModelPicker();
    };

    const renderPopover = () => {
      cur = findPickerEntryForValue(sel.value);
      const curEntry = cur?.entry;
      const curEffs = curEntry?.efforts?.filter((e) => e !== 'default') || [];
      const q = searchTerm.trim().toLowerCase();
      const filtered = entries.filter(
        (e) =>
          (!activeAccFilter || e.account_id === activeAccFilter) &&
          (!q ||
            e.title.toLowerCase().includes(q) ||
            e.base.toLowerCase().includes(q) ||
            e.account_label.toLowerCase().includes(q) ||
            e.family.toLowerCase().includes(q))
      );

      const realAccs = (state.bootstrap?.accounts || []).filter((a) => a.kind !== 'mock');
      const accountsBarHtml = realAccs.length
        ? `<div class="mp-accounts-bar">
             <span class="muted-sm" style="font-size:10.5px;">${esc(t('mp.accounts_lbl'))}</span>
             <button type="button" class="mp-acc-chip ${!activeAccFilter ? 'active' : ''}" data-mpacc="">${esc(t('mp.all_accounts'))}</button>
             ${realAccs
               .map((a) => {
                 const isAct = activeAccFilter === a.id || (!activeAccFilter && curEntry?.account_id === a.id);
                 const famCls = a.kind === 'ollama_local' ? 'fam-local' : `fam-${a.family || 'gemini'}`;
                 return `<button type="button" class="mp-acc-chip ${isAct ? 'active' : ''}" data-mpacc="${esc(a.id)}" title="${esc(a.kind_label || a.label)}"><span class="mp-dot ${esc(famCls)}"></span>${esc(a.label)}</button>`;
               })
               .join('')}
           </div>`
        : '';

      const isLocalEntry = (e) => e.kind === 'ollama_local' || (e.kind === 'openai_compat' && e.billing_mode === 'local_zero_cost');
      const isRemoteCustomOrApi = (e) => !isLocalEntry(e) && (e.kind === 'openai_compat' || e.is_paid_api);
      const groups = [
        {
          title: '⌨️ Codex CLI (OpenAI · ChatGPT Abonelik)',
          items: filtered.filter((e) => e.family === 'openai' && e.kind !== 'mock' && !isLocalEntry(e) && !isRemoteCustomOrApi(e)),
        },
        {
          title: '✦ Google Gemini (Antigravity / CLI)',
          items: filtered.filter((e) => e.family === 'gemini' && e.kind !== 'mock' && !isLocalEntry(e) && !isRemoteCustomOrApi(e)),
        },
        {
          title: '✦ Anthropic Claude (Antigravity / CLI)',
          items: filtered.filter((e) => e.family === 'anthropic' && e.kind !== 'mock' && !isLocalEntry(e) && !isRemoteCustomOrApi(e)),
        },
        {
          title: '⬡ Yerel Modeller (Ollama · LM Studio · 0 İnternet)',
          items: filtered.filter(isLocalEntry),
        },
        {
          title: '🌐 Harici & Özel Modeller (OpenAI-Uyumlu · Resmi API)',
          items: filtered.filter(isRemoteCustomOrApi),
        },
        {
          title: '◇ Çevrimdışı Simülasyon (Mock)',
          items: filtered.filter((e) => e.kind === 'mock'),
        },
      ].filter((g) => g.items.length > 0);

      const displayEffs =
        curEntry && curEntry.kind !== 'mock' && curEntry.kind !== 'ollama_local'
          ? curEffs.length >= 2
            ? curEffs
            : ['low', 'medium', 'high', 'xhigh']
          : [];
      const effortHtml =
        displayEffs.length > 0
          ? `<div class="mp-effort-row">
               <span>${esc(t('mp.effort_title'))}</span>
               <div class="mp-effort-pills">
                 ${displayEffs
                   .map((ef) => {
                     const ok = Boolean(curEntry?.variants[ef]) || !stripTierSuffix(curEntry?.variants[curEntry.defaultEffort]?.model || '').tier;
                     return `<button type="button" class="mp-eff-pill ${ef === activeEffort ? 'active' : ''}" data-mpeff="${esc(ef)}" ${ok ? '' : 'disabled'}>${esc(effortLabel(ef))}</button>`;
                   })
                   .join('')}
               </div>
             </div>`
          : '';

      const listHtml = groups.length
        ? groups
            .map(
              (g) => `
              <div class="mp-group-head"><span>${esc(g.title)}</span><span>${g.items.length}</span></div>
              ${g.items
                .map((e) => {
                  const isSel = curEntry && curEntry.key === e.key;
                  const famCls = e.kind === 'mock' ? 'fam-mock' : e.kind === 'ollama_local' ? 'fam-local' : `fam-${e.family}`;
                  const badge = classifyModelBadge(e);
                  const effCount = e.efforts.filter((x) => x !== 'default').length;
                  const sub = `${e.account_label}${effCount > 1 ? ` · ${effCount} seviye` : ''}`;
                  return `
                    <button type="button" class="mp-option ${isSel ? 'selected' : ''}" data-mpkey="${esc(e.key)}">
                      <div class="mp-opt-main">
                        <span class="mp-dot ${esc(famCls)}"></span>
                        <div class="mp-opt-text">
                          <span class="mp-opt-title">${esc(e.title)}</span>
                          <span class="mp-opt-sub">${esc(sub)}</span>
                        </div>
                      </div>
                      <div class="mp-opt-badges">
                        ${badge ? `<span class="mp-tag ${esc(badge.cls)}">${esc(badge.text)}</span>` : ''}
                      </div>
                    </button>`;
                })
                .join('')}
            `
            )
            .join('')
        : `<div class="empty-inline" style="margin:12px;">${esc(t('mp.no_match'))}</div>`;

      const foChecked = state.policy?.auto_failover !== false;
      pop.innerHTML = `
        <div class="mp-pop-head">
          <input id="mpSearchInput" type="search" class="mp-search" placeholder="${esc(t('mp.search_ph'))}" value="${esc(searchTerm)}" />
          ${accountsBarHtml}
          ${effortHtml}
        </div>
        <div class="mp-list">${listHtml}</div>
        <div class="mp-pop-footer" style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
          <label class="mp-failover-chk" title="${esc(t('models.failover_tip'))}">
            <input type="checkbox" id="mpAutoFailoverChk" ${foChecked ? 'checked' : ''} />
            <span>${esc(t('mp.failover_short'))}</span>
          </label>
          <button type="button" id="mpManageAccountsBtn" class="btn btn-sm btn-ghost" style="padding:2px 7px;font-size:11px;">+ ${esc(t('nav.models'))}</button>
        </div>
      `;

      const inp = $('mpSearchInput');
      if (inp) {
        inp.oninput = (ev) => {
          searchTerm = ev.target.value;
          const pos = inp.selectionStart;
          renderPopover();
          const nextInp = $('mpSearchInput');
          if (nextInp) {
            nextInp.focus();
            nextInp.setSelectionRange(pos, pos);
          }
        };
      }
      pop.querySelectorAll('.mp-acc-chip').forEach((b) => {
        b.onclick = (ev) => {
          ev.stopPropagation();
          activeAccFilter = b.dataset.mpacc || '';
          renderPopover();
        };
      });
      if ($('mpAutoFailoverChk')) {
        $('mpAutoFailoverChk').onchange = (ev) => {
          ev.stopPropagation();
          toggleAutoFailover(ev.target.checked);
        };
      }
      if ($('mpManageAccountsBtn')) {
        $('mpManageAccountsBtn').onclick = (ev) => {
          ev.stopPropagation();
          closeModelPicker();
          setView('providers');
        };
      }
      pop.querySelectorAll('.mp-eff-pill').forEach((b) => {
        b.onclick = (ev) => {
          ev.stopPropagation();
          activeEffort = b.dataset.mpeff;
          if (curEntry) applySelection(curEntry, activeEffort, false);
          renderPopover();
        };
      });
      pop.querySelectorAll('.mp-option').forEach((b) => {
        b.onclick = (ev) => {
          ev.stopPropagation();
          const chosen = entries.find((x) => x.key === b.dataset.mpkey);
          if (chosen) applySelection(chosen, activeEffort, true);
        };
      });
    };

    renderPopover();
    pop.classList.remove('hidden');
    pop.style.maxHeight = `${Math.max(220, window.innerHeight - 24)}px`;
    const tr = triggerEl.getBoundingClientRect();
    const pr = pop.getBoundingClientRect();
    const left = Math.max(10, Math.min(tr.left, window.innerWidth - pr.width - 12));
    const spaceBelow = window.innerHeight - tr.bottom - 12;
    const spaceAbove = tr.top - 12;
    let top;
    if (spaceBelow >= pr.height) {
      top = tr.bottom + 6;
    } else if (spaceAbove >= pr.height || spaceAbove > spaceBelow) {
      top = Math.max(10, tr.top - pr.height - 6);
    } else {
      top = tr.bottom + 6;
    }
    top = Math.max(10, Math.min(top, window.innerHeight - pr.height - 10));
    pop.style.left = `${left}px`;
    pop.style.top = `${top}px`;
    if ($('mpSearchInput')) $('mpSearchInput').focus();
  }

  function updateModelSelectors() {
    const pool = state.bootstrap?.model_pool || [];
    const accounts = state.bootstrap?.accounts || [];
    let savedMgr = '';
    let savedObs = '';
    try {
      savedMgr = localStorage.getItem('po_manager_model') || '';
      savedObs = localStorage.getItem('po_observer_model') || '';
    } catch (_e) { if (window.poDiag) window.poDiag('model_picker', _e); }
    const activeObsTh = (state.observerThreads || []).find((x) => x.id === state.activeObserverThreadId);
    const prevMgr = $('managerSelect').value || savedMgr;
    const prevObs = $('observerModelSelect').value || activeObsTh?.model_choice || savedObs;

    const liveItems = pool.filter((c) => c.kind !== 'mock');
    const mockItems = pool.filter((c) => c.kind === 'mock');
    const renderOpt = (c) => {
      const val = `${c.account_id}::${c.model}::${c.effort}`;
      const paid = c.is_paid_api ? ' [Ücretli API]' : '';
      return `<option value="${esc(val)}">${esc(c.account_label)} · ${esc(c.model)} (${esc(c.effort)})${paid}</option>`;
    };

    const buildGrouped = () => {
      if (!liveItems.length) {
        return mockItems.map(renderOpt).join('') || '<option value="mock-local::mock-manager::medium">Mock · mock-manager</option>';
      }
      let html = `<optgroup label="Canlı Sağlayıcı Modelleri">${liveItems.map(renderOpt).join('')}</optgroup>`;
      if (mockItems.length) {
        html += `<optgroup label="Çevrimdışı Simülasyon (Mock)">${mockItems.map(renderOpt).join('')}</optgroup>`;
      }
      return html;
    };

    const pickBalancedDefault = (items) => {
      if (!items.length) return '';
      const score = (c) => {
        const eff = String(c.effort || 'default').toLowerCase();
        const mod = String(c.model || '').toLowerCase();
        if (eff === 'medium' || mod.endsWith('-medium')) return 100;
        if (eff === 'default') return 85;
        if (eff === 'low' || mod.endsWith('-low')) return 75;
        if (eff === 'high' || mod.endsWith('-high')) return 55;
        return 10; // avoid xhigh/max as silent first default to save tokens & latency
      };
      const best = [...items].sort((a, b) => score(b) - score(a))[0];
      return best ? `${best.account_id}::${best.model}::${best.effort}` : '';
    };

    const pickFallbackForPrev = (sel, prevVal) => {
      const opts = [...sel.options];
      if (prevVal && opts.some((o) => o.value === prevVal)) return prevVal;
      // If a retired model was removed during live sync, migrate cleanly to the top live model on the SAME account first!
      const prevAcc = prevVal ? prevVal.split('::')[0] : '';
      if (prevAcc) {
        const sameAccItems = (liveItems.length ? liveItems : mockItems).filter((c) => c.account_id === prevAcc);
        const sameAccBest = pickBalancedDefault(sameAccItems);
        if (sameAccBest && opts.some((o) => o.value === sameAccBest)) return sameAccBest;
      }
      if (defaultVal && opts.some((o) => o.value === defaultVal)) return defaultVal;
      return opts[0]?.value || '';
    };

    const optsHtml = buildGrouped();
    const defaultVal = pickBalancedDefault(liveItems.length ? liveItems : mockItems);
    $('managerSelect').innerHTML = optsHtml;
    const nextMgr = pickFallbackForPrev($('managerSelect'), prevMgr);
    if (nextMgr) $('managerSelect').value = nextMgr;

    $('observerModelSelect').innerHTML = optsHtml;
    const nextObs = pickFallbackForPrev($('observerModelSelect'), prevObs);
    if (nextObs) $('observerModelSelect').value = nextObs;

    syncModelPickerTrigger('manager');
    syncModelPickerTrigger('observer');

    const nonMockCount = accounts.filter((a) => a.kind !== 'mock').length;
    $('sbProviders').textContent = t('sb.providers_n', { n: nonMockCount });
    $('sbSkills').textContent = t('sb.skills_n', { n: (state.bootstrap?.approved_skills || []).length });
  }


    return {
      EFFORT_LABELS_TR,
      EFFORT_ORDER,
      stripTierSuffix,
      formatCatalogDiffText,
      prettyModelName,
      classifyModelBadge,
      buildNormalizedPickerEntries,
      findPickerEntryForValue,
      setHiddenSelectValue,
      syncModelPickerTrigger,
      syncInlineEffortBar,
      closeModelPicker,
      openModelPicker,
      updateModelSelectors,
    };
  }

  window.POModelPicker = { create };
})();

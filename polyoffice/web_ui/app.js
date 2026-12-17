/* PolyOffice Studio — Obsidian Dark Multi-AI Office Client (Zero Dependencies) */
(() => {
  'use strict';

  const state = {
    view: 'planner',
    leftPanel: 'chats', // 'chats' | 'memory' | 'files'
    officeSubTab: 'chat', // 'chat' | 'team'
    archViewMode: 'graph', // 'graph' | 'cards'
    archWireEdges: [],
    workMode: 'chat', // 'chat' | 'team'
    filesMode: 'workspace',
    diffView: 'preview',
    execMode: 'review', // 'review' | 'auto'
    skillFilter: 'all',
    skillCategory: 'all',
    bootstrap: null,
    policy: null,
    activeModalResolver: null,
    lastFocusedBeforeModal: null,
    project: '',
    globalProjectName: 'Global',
    projectLinks: {},
    projectParents: {}, // { childFolder: parentFolder }
    activeProjectFolder: '',
    chats: [],
    projectChats: {}, // { projectName: ChatSummary[] }
    collapsedFolders: {}, // { projectName: boolean }
    topbarMoreOpen: false,
    windowFrameless: false,
    windowMaximized: false,
    archLiveTickTimer: null,
    activeChatId: null,
    activeChat: null,
    directChatStreaming: {}, // { chatId: { askId, text, thinking, model, accountLabel } }
    chatErrors: {}, // { chatId: { error, prompt, at } }
    pendingAttachments: [], // [{ id, name, kind, mime, size, url }]
    composerMentionedFiles: [], // exact workspace paths picked via @file autocomplete
    restoreReviewShown: false,
    remote: null,
    memories: [],
    brainNotes: [],
    brainStats: null,
    brainSelectedId: null,
    brainPara: '',
    brainScope: '',
    brainGraphMode: false,
    agentRoots: [],
    pendingApprovals: [],
    chatAgentRootScope: {}, // { chatId: string[] | null } (null = all registered roots)
    agentBackups: [],
    agentAudit: [],
    mcpServers: [],
    mcpPresets: [],
    undoneBackupIds: {},
    agentStreaming: {}, // { chatId: { runId, steps: [], text: '', thinking: '', model, accountLabel } }
    pickerTarget: null, // 'manager' | 'observer' | null
    draft: null,
    draftStarted: false,
    startingPlan: false,
    expandedMsgIds: {},
    jobs: [],
    jobDetails: {}, // { jobId: jobSummaryOrDetail }
    currentJobId: null,
    currentJob: null,
    selectedNodeTab: '__final__',
    liveStreamByNode: {}, // { jobId: { nodeId: text } }
    liveNodeActivity: {}, // { jobId: { nodeId: { thinking, focus, currentStep, maxSteps, steps: [] } } }
    homeStepsUserToggledJobId: null,
    files: [],
    openFile: null, // { path, content, sha256, dirty }
    artJobId: null,
    artSelectedPath: null,
    artDiffData: null,
    skills: [],
    observerMessages: [],
    observerStreamingId: null,
    observerStreamingText: '',
    observerStartedAt: 0,
    observerTimer: null,
    finalizedObserverIds: {},
    analytics: null,
    activePlanId: null,
    activePlanning: null,
    planningTimer: null,
    pendingAutoLaunchPlanId: null,
    finalizedPlanIds: {},
    userToggledExplorer: false,
    userToggledObserver: false,
    sse: null,
    sseHadDisconnect: false,
    chatSelectSeq: 0,
    loadingOlderMsgs: false,
    rafPending: false,
  };
  const CHAT_PAGE_SIZE = 50;

  const $ = (id) => document.getElementById(id);
  const I18N = window.PO_I18N;
  const ops = window.POAsyncOps
    ? window.POAsyncOps.createTracker({ maxHistory: 100 })
    : {
        begin: ({ kind, project, chatId, autoLaunch }) => ({ reqId: `${kind}-${Date.now()}`, serverId: '', project, chatId, autoLaunch }),
        active: () => null,
        bindServerId: () => ({ bound: true, alreadyFinalized: false, shouldCancelServer: false }),
        cancelActive: () => null,
        handleEvent: () => ({ matched: true, duplicate: false, autoLaunch: false }),
        historySize: () => 0,
      };
  const t = (key, vars) => (I18N ? I18N.t(key, vars) : key);
  const curLang = () => (I18N ? I18N.getLang() : 'tr');
  const effortLabel = (ef) => {
    const k = `eff.${ef || 'default'}`;
    const v = t(k);
    return v !== k ? v : (ef || 'default');
  };
  const isBrainEnabled = () => ($('chkUseBrain') ? Boolean($('chkUseBrain').checked) : true);
  const currentTokenMode = () => ($('tokenModeSelect')?.value || localStorage.getItem('po_token_mode') || 'default');
  const currentNetworkMode = () => ($('networkModeSelect')?.value || state.policy?.network_mode || 'default');
  const currentAccessMode = () => ($('accessModeSelect')?.value || state.policy?.access_mode || 'safe');
  function syncNetworkModeUI() {
    const nm = state.policy?.network_mode || 'default';
    if ($('networkModeSelect') && ['default', 'saver', 'limit', 'offline'].includes(nm)) {
      $('networkModeSelect').value = nm;
    }
    syncComposerOptionsSummary();
  }
  function extractActiveMentionedFiles(text, trackedPaths) {
    // Only keep tracked files that STILL have an actual `@` mention boundary in the final text
    // (deleting `@` while leaving plain filename text MUST drop the attachment!).
    const raw = String(text || '');
    if (!raw || !raw.includes('@')) return [];
    const low = raw.toLowerCase();
    const out = [];
    const seen = new Set();
    for (const item of trackedPaths || []) {
      const p = String(item || '').trim().replace(/\\/g, '/').replace(/^\/+/, '');
      if (!p || seen.has(p)) continue;
      const pLow = p.toLowerCase();
      const needles = [`@"${pLow}"`, `@\`${pLow}\``, `@${pLow}`];
      let matched = false;
      for (const needle of needles) {
        let from = 0;
        while (true) {
          const idx = low.indexOf(needle, from);
          if (idx === -1) break;
          const prevOk = idx === 0 || /[\s(\["'`]/.test(raw[idx - 1]);
          const endIdx = idx + needle.length;
          const isQuoted = needle.startsWith('@"') || needle.startsWith('@`');
          const nextOk = isQuoted
            ? (endIdx >= raw.length || /[\s)\],:;!?"'`]/.test(raw[endIdx]))
            : (endIdx >= raw.length || /[\s)\],:;!?"'`]/.test(raw[endIdx]));
          if (prevOk && nextOk) {
            matched = true;
            break;
          }
          from = idx + 1;
        }
        if (matched) break;
      }
      if (matched) {
        seen.add(p);
        out.push(p);
      }
    }
    return out;
  }
  function syncProjectFolderAndAccessUI({ syncToggles = false } = {}) {
    const isLan = Boolean(state.remote?.client_is_remote);
    const linkBtn = $('btnLinkProjectFolder');
    const modeSel = $('accessModeSelect');
    const isGlobal = state.project === state.globalProjectName;
    if (linkBtn) {
      linkBtn.classList.toggle('hidden', isLan || !state.project || isGlobal);
      const linked = String(state.activeProjectFolder || (state.projectLinks && state.projectLinks[state.project]) || '').trim();
      if (linked) {
        const parts = linked.replace(/[/\\]+$/, '').split(/[/\\]/);
        const base = parts[parts.length - 1] || linked;
        linkBtn.classList.add('is-linked');
        if ($('linkFolderText')) $('linkFolderText').textContent = `${base} ✓`;
        linkBtn.title = `${curLang() === 'en' ? 'Linked PC Folder' : 'Bağlı PC Klasörü'}: ${linked}`;
      } else {
        linkBtn.classList.remove('is-linked');
        if ($('linkFolderText')) $('linkFolderText').textContent = t('topbar.link_folder');
        linkBtn.title = t('topbar.link_folder_title');
      }
    }
    if ($('tmmAccessRow')) $('tmmAccessRow').classList.toggle('hidden', isLan);
    if (modeSel) {
      modeSel.classList.toggle('hidden', isLan);
      const am = ['safe', 'project', 'full'].includes(state.policy?.access_mode) ? state.policy.access_mode : 'safe';
      modeSel.value = am;
      modeSel.classList.toggle('mode-project', am === 'project');
      modeSel.classList.toggle('mode-full', am === 'full');
      if (syncToggles) {
        if ($('chkAllowCmd')) $('chkAllowCmd').checked = (am === 'project' || am === 'full');
    if ($('chkRequireApproval')) $('chkRequireApproval').checked = Boolean(state.policy?.require_tool_approval);
        if ($('chkAllowWeb') && am === 'full' && currentNetworkMode() === 'default') {
          $('chkAllowWeb').checked = true;
        }
        syncComposerOptionsSummary();
      }
    }
  }
  const isNotifyEnabled = () => ($('chkNotifyDone') ? Boolean($('chkNotifyDone').checked) : localStorage.getItem('po_notify_done') !== '0');

  function playTaskChime(tone = 'ok') {
    if (!isNotifyEnabled()) return;
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return;
      const ctx = new AC();
      const now = ctx.currentTime;
      const freqs = tone === 'err' ? [340, 250] : [523.25, 659.25];
      freqs.forEach((f, idx) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = 'sine';
        osc.frequency.setValueAtTime(f, now + idx * 0.11);
        gain.gain.setValueAtTime(0.0001, now + idx * 0.11);
        gain.gain.exponentialRampToValueAtTime(0.06, now + idx * 0.11 + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + idx * 0.11 + 0.18);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(now + idx * 0.11);
        osc.stop(now + idx * 0.11 + 0.2);
      });
      setTimeout(() => { try { ctx.close(); } catch {} }, 600);
    } catch {}
  }

  function notifyTaskEvent(title, body, tone = 'ok') {
    if (!isNotifyEnabled()) return;
    playTaskChime(tone);
    try {
      if (document.hidden && 'Notification' in window && Notification.permission === 'granted') {
        new Notification(`PolyOffice · ${title}`, { body: String(body || '').slice(0, 140), silent: true });
      }
    } catch {}
  }
  function syncUseBrainUI() {
    const on = isBrainEnabled();
    if ($('useBrainToggleWrap')) $('useBrainToggleWrap').classList.toggle('is-on', on);
    if ($('useBrainLabel')) $('useBrainLabel').textContent = on ? t('composer.brain_on') : t('composer.brain_off');
    syncComposerOptionsSummary();
  }
  function syncComposerOptionsSummary() {
    const badge = $('composerOptsBadge');
    if (!badge) return;
    const parts = [];
    if (isBrainEnabled()) parts.push('◈');
    const skCount = (state.activeChat?.skills || []).length;
    if (skCount > 0) parts.push(`✦${skCount}`);
    const tm = currentTokenMode();
    if (tm === 'limit') parts.push('🪫');
    else if (tm === 'saver') parts.push('🌱');
    else if (tm === 'ultra') parts.push('🚀');
    const nm = currentNetworkMode();
    if (nm === 'limit') parts.push('✈');
    else if (nm === 'saver') parts.push('📉');
    if ($('chkIncludeFiles')?.checked) parts.push('📄');
    if ($('chkAllowWeb')?.checked) parts.push('🌐');
    if ($('chkAllowCmd')?.checked) parts.push('⌘');
    if ($('chkRequireApproval')?.checked) parts.push('🛡');
    if ($('chkAllowPaid')?.checked) parts.push('$');
    badge.textContent = parts.length ? parts.join(' ') : '0';
    badge.classList.toggle('hidden', parts.length === 0);
  }
  const SKILL_CAT_ORDER = ['coding', 'research', 'management', 'qa_security', 'design_ux', 'custom'];
  function skillCategoryLabel(catId) {
    const id = SKILL_CAT_ORDER.includes(catId) ? catId : 'custom';
    return t(`skills.cat_${id}`);
  }

  const {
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
  } = window.PolyOfficeMd;

  function stateLabel(st) {
    if (!st) return '—';
    const k = `st.${st}`;
    const v = t(k);
    return v !== k ? v : st;
  }

  function renderApprovalDock() {
    const dock = $('agentApprovalDock');
    if (!dock) return;
    const list = state.remote?.client_is_remote ? [] : (state.pendingApprovals || []);
    if (!list.length) {
      dock.innerHTML = '';
      dock.classList.add('hidden');
      return;
    }
    const isEn = curLang() === 'en';
    dock.classList.remove('hidden');
    dock.innerHTML = list
      .map((item) => {
        const isHigh = item.risk === 'high';
        const riskLbl = isHigh
          ? (isEn ? '⚠ High Risk' : '⚠ Yüksek Risk')
          : (isEn ? '⚡ Approval' : '⚡ Onay Gerekli');
        return `
          <div class="appr-card ${isHigh ? 'appr-risk-high' : 'appr-risk-medium'}" data-appr-id="${esc(item.id)}">
            <div class="appr-head">
              <span class="appr-risk-pill">${riskLbl}</span>
              <code class="appr-tool">${esc(item.tool)}</code>
              <span class="appr-reason">${esc(item.risk_reason || item.focus || '')}</span>
            </div>
            ${item.args_summary ? `<pre class="appr-args mono">${esc(item.args_summary)}</pre>` : ''}
            <div class="appr-actions">
              <button type="button" class="btn btn-sm btn-primary" data-appr-act="approve" data-appr-id="${esc(item.id)}">${isEn ? '✓ Approve Once' : '✓ Bir Kez Onayla'}</button>
              <button type="button" class="btn btn-sm btn-secondary" data-appr-act="remember" data-appr-id="${esc(item.id)}">${isEn ? '✓ Allow for This Run' : '✓ Bu Görevde İzin Ver'}</button>
              <button type="button" class="btn btn-sm btn-danger" data-appr-act="deny" data-appr-id="${esc(item.id)}">${isEn ? '✕ Deny' : '✕ Reddet'}</button>
            </div>
          </div>`;
      })
      .join('');
    dock.querySelectorAll('button[data-appr-act]').forEach((btn) => {
      btn.onclick = async () => {
        const aid = btn.dataset.apprId;
        const act = btn.dataset.apprAct;
        btn.disabled = true;
        try {
          const res = await api(`/api/agent/approvals/${encodeURIComponent(aid)}/decide`, {
            method: 'POST',
            body: {
              approved: act === 'approve' || act === 'remember',
              remember_for_run: act === 'remember',
              reason: act === 'deny' ? (isEn ? 'Denied by desktop user.' : 'Masaüstü kullanıcısı tarafından reddedildi.') : '',
            },
          });
          state.pendingApprovals = res.pending || (state.pendingApprovals || []).filter((x) => x.id !== aid);
          renderApprovalDock();
        } catch (err) {
          toast(err.message || 'Onay gönderilemedi.', 'err');
          btn.disabled = false;
        }
      };
    });
  }

  function toast(msg, tone = 'info', duration = 3800) {
    const host = $('toastHost');
    const el = document.createElement('div');
    el.className = `toast ${tone}`;
    el.textContent = msg;
    host.appendChild(el);
    setTimeout(() => {
      el.style.opacity = '0';
      el.style.transform = 'translateY(6px)';
      el.style.transition = 'opacity 180ms, transform 180ms';
      setTimeout(() => el.remove(), 200);
    }, duration);
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, {
      credentials: 'same-origin',
      headers: {
        'Content-Type': 'application/json',
        'X-PolyOffice-Client': 'studio-ui',
        ...(opts.headers || {}),
      },
      ...opts,
      body: opts.body !== undefined && typeof opts.body !== 'string' ? JSON.stringify(opts.body) : opts.body,
    });
    let data = {};
    try {
      data = await res.json();
    } catch {
      data = {};
    }
    if (!res.ok) {
      const err = new Error(data.error || `HTTP ${res.status}`);
      err.status = res.status;
      err.data = data;
      throw err;
    }
    return data;
  }

  // =========================================================================
  // MODAL & DRAWER HELPERS
  // =========================================================================
  function openDrawer(title, subtitle, bodyHtml, footerHtml) {
    $('drawerTitle').textContent = title;
    $('drawerSubtitle').textContent = subtitle || '';
    $('drawerBody').innerHTML = bodyHtml;
    $('drawerBody').scrollTop = 0;
    $('drawerFooter').innerHTML = footerHtml;
    $('drawerBackdrop').classList.remove('hidden');
  }

  function closeDrawer() {
    $('drawerBackdrop').classList.add('hidden');
  }

  function openModal(title, bodyHtml, footerHtml) {
    if (state.activeModalResolver) {
      const prev = state.activeModalResolver;
      state.activeModalResolver = null;
      prev(false);
    }
    state.lastFocusedBeforeModal = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    $('modalTitle').textContent = title;
    $('modalBody').innerHTML = bodyHtml;
    $('modalBody').scrollTop = 0;
    $('modalFooter').innerHTML = footerHtml;
    $('modalBackdrop').classList.remove('hidden');
    requestAnimationFrame(() => {
      const firstFocusable = $('modalBackdrop').querySelector('input:not([disabled]), textarea:not([disabled]), select:not([disabled]), button:not([disabled])');
      if (firstFocusable instanceof HTMLElement) firstFocusable.focus();
    });
  }

  function closeModal() {
    $('modalBackdrop').classList.add('hidden');
    if (state.activeModalResolver) {
      const resolve = state.activeModalResolver;
      state.activeModalResolver = null;
      resolve(false);
    }
    const prevFocus = state.lastFocusedBeforeModal;
    state.lastFocusedBeforeModal = null;
    if (prevFocus && document.contains(prevFocus)) {
      try { prevFocus.focus(); } catch {}
    }
  }

  function confirmModal(title, bodyHtml, confirmLabel = null, confirmClass = 'btn-primary') {
    const okLbl = confirmLabel || t('turn.confirm_btn');
    return new Promise((resolve) => {
      openModal(
        title,
        bodyHtml,
        `<button class="btn btn-ghost" id="_mCancel">${esc(t('turn.cancel_btn'))}</button>
         <button class="btn ${confirmClass}" id="_mOk">${esc(okLbl)}</button>`
      );
      let settled = false;
      const cleanup = (val) => {
        if (settled) return;
        settled = true;
        state.activeModalResolver = null;
        $('modalBackdrop').classList.add('hidden');
        resolve(val);
      };
      state.activeModalResolver = cleanup;
      $('_mCancel').onclick = () => cleanup(false);
      $('_mOk').onclick = () => cleanup(true);
    });
  }

  // =========================================================================
  // NAVIGATION & GLOBAL STATUS
  // =========================================================================
  function closeMobileDrawers() {
    document.body.classList.remove('mob-left-open', 'mob-right-open');
    if ($('mobileDrawerScrim')) $('mobileDrawerScrim').classList.add('hidden');
  }

  function syncMobileNavActive(view) {
    document.querySelectorAll('.mob-nav-btn').forEach((b) => {
      const target = b.dataset.mobNav;
      const isLeftOpen = document.body.classList.contains('mob-left-open');
      b.classList.toggle('active', target === 'chats' ? isLeftOpen : !isLeftOpen && target === view);
    });
  }

  function setView(view) {
    state.view = view;
    closeMobileDrawers();
    document.querySelectorAll('.act-btn').forEach((b) => {
      b.classList.toggle('active', b.dataset.view === view);
    });
    document.querySelectorAll('.screen').forEach((s) => {
      s.classList.toggle('active', s.id === `view-${view}`);
    });
    syncMobileNavActive(view);
    if (view === 'live') loadJobs(state.currentJobId);
    if (view === 'files') {
      loadFiles();
      if (state.filesMode === 'artifacts') renderArtifactsWorkbench();
    }
    if (view === 'skills') loadSkills();
    if (view === 'brain') loadBrain();
    if (view === 'agent') loadAgentScreen();
    if (view === 'providers') renderProvidersView();
    if (view === 'analytics') loadAnalytics();
  }

  function setGlobalStatus(text, tone = 'ready') {
    const pill = $('globalStatusPill');
    if (pill) pill.className = `status-pill status-${tone} hidden`;
    if ($('globalStatusText')) $('globalStatusText').textContent = text;
  }

  // =========================================================================
  // BOOTSTRAP & SSE REAL-TIME STREAM
  // =========================================================================
  async function loadBootstrap(requestedProject = null) {
    const q = requestedProject ? `?project=${encodeURIComponent(requestedProject)}` : '';
    const data = await api(`/api/bootstrap${q}`);
    state.bootstrap = data;
    state.remote = data.remote || null;
    syncRemoteAccessPill();
    state.policy = data.policy || state.policy || {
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
    state.project = data.active_project || '';
    state.globalProjectName = data.global_project || 'Global';
    state.projectLinks = data.project_links || {};
    state.projectParents = data.project_parents && typeof data.project_parents === 'object' ? { ...data.project_parents } : {};
    state.activeProjectFolder = data.active_project_folder || state.projectLinks[state.project] || '';
    if (data.window && typeof data.window === 'object') {
      state.windowFrameless = Boolean(data.window.frameless);
      state.windowMaximized = Boolean(data.window.maximized);
      syncWindowControlsUI();
    }
    syncProjectFolderAndAccessUI({ syncToggles: true });
    if (data.pending_restore_review && !data.pending_restore_review.reviewed && !state.remote?.client_is_remote && !state.restoreReviewShown) {
      state.restoreReviewShown = true;
      setTimeout(() => openPendingRestoreReviewModal(data.pending_restore_review), 250);
    }

    // Project select
    const psel = $('projectSelect');
    if (psel) {
      psel.innerHTML = (data.projects || [])
        .map((p) => `<option value="${esc(p.name)}" ${p.name === state.project ? 'selected' : ''}>${esc(p.name)}</option>`)
        .join('');
    }
    if ($('expProjectName')) $('expProjectName').textContent = state.project || 'Proje Yok';
    if ($('chatProjectLabel')) $('chatProjectLabel').textContent = state.project || 'Proje Yok';
    $('sbProject').textContent = state.project || '—';
    $('sbVersion').textContent = `v${data.version}`;
    $('sbMode').textContent = data.enabled ? t('sb.live_mode') : t('sb.test_mode');

    state.chats = data.chats || [];
    state.projectChats =
      data.project_chats && typeof data.project_chats === 'object'
        ? { ...data.project_chats }
        : (state.project ? { [state.project]: state.chats } : {});
    if (state.project && !state.projectChats[state.project]) {
      state.projectChats[state.project] = state.chats;
    }
    state.collapsedFolders[state.project] = false;
    state.memories = data.memories || [];
    state.brainStats = data.brain_stats || null;
    state.agentRoots = data.agent_roots || [];
    state.pendingApprovals = Array.isArray(data.pending_approvals) ? data.pending_approvals : [];
    renderApprovalDock();
    if ($('allowCmdToggleWrap') && data.cmd_isolation) {
      const iso = data.cmd_isolation;
      if (!iso.available) {
        $('allowCmdToggleWrap').title = `${t('composer.cmd_tip')} (${iso.reason || 'OS yalıtım sürücüsü yok'})`;
      } else {
        $('allowCmdToggleWrap').title = `${t('composer.cmd_tip')} [${iso.backend}]`;
      }
    }

    updateModelSelectors();
    updateTopbarQuotaAndCounts();
    updateBrainCounters();
    updateAgentCounters();
    renderPlannerQuickStats();
    renderChatList();
    renderMemoryList();
    renderArchFlowGraph();

    if (state.view === 'providers') renderProvidersView();
    if (state.view === 'brain') loadBrain();
    if (state.view === 'agent') loadAgentScreen();

    const targetChatId =
      state.activeChatId && state.chats.some((c) => c.id === state.activeChatId)
        ? state.activeChatId
        : state.chats[0]?.id || null;

    await Promise.all([
      loadFiles(),
      loadJobs(state.currentJobId),
      loadObserverHistory(),
      targetChatId ? selectChat(targetChatId, { silent: true }) : Promise.resolve(),
    ]);
  }

  // =========================================================================
  // MODERN AI CLIENT MODEL PICKER (Searchable · Grouped · Effort Pills)
  // =========================================================================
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
      if (target === 'manager' && state.activeChatId && state.project) {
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
    const prevMgr = $('managerSelect').value;
    const prevObs = $('observerModelSelect').value;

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

  function updateTopbarQuotaAndCounts() {
    const accounts = state.bootstrap?.accounts || [];
    const activeJobs = state.bootstrap?.active_jobs || [];
    const realAccs = accounts.filter((a) => a.kind !== 'mock');

    // Collect concise live quota summary from Antigravity AND Codex
    const parts = [];
    const agy = accounts.find((a) => a.kind === 'antigravity_cli' && a.health?.usage?.length);
    if (agy) {
      const rows = agy.health.usage;
      const g5 = rows.find((r) => r.bucket.toLowerCase().includes('gemini') && r.window.toLowerCase().includes('five')) || rows[0];
      if (g5) parts.push(`Gemini ${g5.remaining}`);
    }
    const cdx = accounts.find((a) => a.kind === 'codex_cli' && a.health?.usage?.length);
    if (cdx) {
      const c5 = cdx.health.usage.find((r) => r.window.toLowerCase().includes('five')) || cdx.health.usage[0];
      if (c5) parts.push(`Codex ${c5.remaining}`);
    }
    if (!cdx && agy) {
      const cl5 = agy.health.usage.find((r) => r.bucket.toLowerCase().includes('claude') && r.window.toLowerCase().includes('five'));
      if (cl5) parts.push(`Claude ${cl5.remaining}`);
    }
    if (parts.length) {
      $('quotaMiniText').textContent = parts.join(' · ');
      $('quotaMiniBtn').classList.remove('hidden');
    } else {
      $('quotaMiniBtn').classList.add('hidden');
    }

    if (activeJobs.length > 0) {
      $('badgeLive').textContent = String(activeJobs.length);
      $('badgeLive').classList.remove('hidden');
      setGlobalStatus(t('sb.dag_running', { n: activeJobs.length }), 'running');
    } else {
      $('badgeLive').classList.add('hidden');
      const fullNames = realAccs.map((a) => a.kind_short).join(' · ');
      const shortLbl = realAccs.length
        ? (curLang() === 'en' ? `${realAccs.length} Ready` : `${realAccs.length} Hazır`)
        : t('sb.ready_empty');
      setGlobalStatus(shortLbl, 'ready');
      if ($('globalStatusPill') && fullNames) {
        $('globalStatusPill').title = fullNames;
      }
    }
  }

  function renderPlannerQuickStats() {
    const accounts = (state.bootstrap?.accounts || []).filter((a) => a.kind !== 'mock');
    const modelsCount = (state.bootstrap?.model_pool || []).filter((m) => m.kind !== 'mock').length;
    const skillsCount = (state.bootstrap?.approved_skills || []).length;
    const rawPol = state.policy?.summary || 'Hepsi Açık';
    const polSummary = rawPol === 'Hepsi Açık' ? t('sb.policy_all') : rawPol;
    const polRestricted = rawPol !== 'Hepsi Açık';
    $('plannerQuickStats').innerHTML = `
      <span class="pill ${accounts.length ? 'pill-emerald' : 'pill-muted'}">${esc(t('sb.live_providers_n', { n: accounts.length }))}</span>
      <span class="pill pill-sky">${esc(t('sb.models_n', { n: modelsCount || (state.bootstrap?.model_pool || []).length }))}</span>
      <span class="pill pill-violet">${esc(t('sb.skills_n', { n: skillsCount }))}</span>
      <button type="button" id="btnPolicyPill" class="pill ${polRestricted ? 'pill-amber' : 'pill-muted'}" style="cursor:pointer;">⚙ ${esc(polSummary)}</button>
    `;
    if ($('btnPolicyPill')) $('btnPolicyPill').onclick = openPolicyDrawer;
  }

  function connectSSE() {
    if (state.sse) {
      try { state.sse.close(); } catch {}
    }
    const es = new EventSource('/api/events');
    state.sse = es;

    es.addEventListener('hello', () => {
      $('sseStatus').className = 'sb-item sb-ok';
      $('sseStatus').innerHTML = `<span class="sb-dot"></span> ${esc(t('sb.live_conn'))}`;
      if (state.sseHadDisconnect) {
        state.sseHadDisconnect = false;
        // Reconcile missed chat/agent/team completion events after SSE reconnect WITHOUT erasing still-running turns
        const cid = state.activeChatId;
        if (cid && state.project) {
          api(`/api/chats/${encodeURIComponent(cid)}/active?project=${encodeURIComponent(state.project)}`)
            .then((st) => {
              if (st && st.running) return;
              delete state.directChatStreaming[cid];
              delete state.agentStreaming[cid];
              if (st && st.status === 'error' && st.error) {
                state.chatErrors[cid] = { error: String(st.error), at: Date.now() };
              }
              syncStreamingStopButtons(cid);
              selectChat(cid, { silent: true, keepDraft: true }).catch(() => {});
            })
            .catch(() => {
              delete state.directChatStreaming[cid];
              delete state.agentStreaming[cid];
              syncStreamingStopButtons(cid);
              selectChat(cid, { silent: true, keepDraft: true }).catch(() => {});
            });
        }
        if (state.currentJobId) {
          refreshJob(state.currentJobId).catch(() => {});
        }
        if (state.activePlanId) {
          reconcileActivePlan(state.activePlanId).catch(() => {});
        }
        if (state.observerStreamingId) {
          reconcileActiveObserver(state.observerStreamingId).catch(() => {});
        }
      }
    });

    es.onerror = () => {
      state.sseHadDisconnect = true;
      $('sseStatus').className = 'sb-item sb-err';
      $('sseStatus').innerHTML = `<span class="sb-dot"></span> ${esc(t('sb.reconnecting'))}`;
    };

    es.addEventListener('providers_updated', async (e) => {
      let evData = {};
      try { evData = JSON.parse(e?.data || '{}'); } catch {}
      const data = await api(`/api/bootstrap?project=${encodeURIComponent(state.project)}`);
      state.bootstrap = data;
      state.remote = data.remote || null;
      syncRemoteAccessPill();
      updateModelSelectors();
      updateTopbarQuotaAndCounts();
      renderPlannerQuickStats();
      if (state.view === 'providers') renderProvidersView();
      const diffTxt = formatCatalogDiffText(evData.catalog_diff);
      if (diffTxt && (evData.reason === 'startup_discovery' || evData.reason === 'periodic_model_sync')) {
        toast(
          curLang() === 'en' ? `Live models synced: ${diffTxt}` : `Canlı modeller otomatik güncellendi: ${diffTxt}`,
          'ok',
          5500
        );
      }
    });

    es.addEventListener('policy_updated', (e) => {
      const d = JSON.parse(e.data);
      if (d.policy) {
        state.policy = d.policy;
        syncAutoFailoverUI();
        syncNetworkModeUI();
        syncProjectFolderAndAccessUI();
        renderPlannerQuickStats();
        if (state.view === 'providers') renderPolicyOverview();
      }
    });

    es.addEventListener('project_links_updated', (e) => {
      try {
        const d = JSON.parse(e.data);
        if (d.project) {
          if (d.linked_path) {
            state.projectLinks = { ...(state.projectLinks || {}), [d.project]: d.linked_path };
          } else if (state.projectLinks) {
            delete state.projectLinks[d.project];
          }
          if (d.project === state.project) {
            state.activeProjectFolder = d.linked_path || '';
            syncProjectFolderAndAccessUI();
          }
        }
      } catch {}
    });

    es.addEventListener('account_failover', (e) => {
      try {
        const d = JSON.parse(e.data);
        toast(`🔁 ${d.from} → ${d.to}`, 'warn', 5500);
      } catch {}
    });

    es.addEventListener('oauth_login_done', (e) => {
      try {
        const d = JSON.parse(e.data);
        toast(
          d.ok
            ? (curLang() === 'en' ? `✓ Signed in via browser: ${d.label}` : `✓ Tarayıcı girişi tamamlandı: ${d.label}`)
            : (curLang() === 'en' ? `Browser login closed for ${d.label}.` : `${d.label} için tarayıcı giriş penceresi kapandı.`),
          d.ok ? 'ok' : 'info',
          4800
        );
      } catch {}
    });

    es.addEventListener('files_updated', async () => {
      await loadFiles();
      if (state.openFile && !state.openFile.dirty && state.project) {
        try {
          const data = await api(`/api/files/read?project=${encodeURIComponent(state.project)}&path=${encodeURIComponent(state.openFile.path)}`);
          state.openFile = { path: data.path, content: data.content, sha256: data.sha256, dirty: false };
          renderWorkspaceEditor();
        } catch {}
      }
    });

    es.addEventListener('plan_delta', (e) => {
      const d = JSON.parse(e.data);
      const ev = ops.handleEvent({
        kind: 'plan',
        phase: 'delta',
        serverId: d.plan_id,
        clientRequestId: d.client_request_id,
      });
      if (!ev.matched) return;
      if (state.activePlanning) {
        if (d.plan_id && state.activePlanning.planId === 'pending') {
          state.activePlanning.planId = d.plan_id;
          state.activePlanId = d.plan_id;
        }
        if (d.text) {
          state.activePlanning.preview = (state.activePlanning.preview + d.text).slice(-420);
        }
        if (d.detail && d.detail !== 'stage') {
          state.activePlanning.stage = String(d.detail);
        }
        const liveEl = $('livePlanStreamEl');
        if (liveEl) {
          liveEl.textContent = state.activePlanning.preview || state.activePlanning.stage;
          liveEl.scrollTop = liveEl.scrollHeight;
        }
      }
      const box = $('aiPlanningStream');
      if (box && d.text) {
        box.textContent = (box.textContent + d.text).slice(-320);
      }
    });

    es.addEventListener('plan_done', async (e) => {
      const d = JSON.parse(e.data);
      await applyPlanDone(d);
    });

    es.addEventListener('plan_error', (e) => {
      const d = JSON.parse(e.data);
      applyPlanError(d);
    });

    es.addEventListener('stream', (e) => {
      const d = JSON.parse(e.data);
      if (applyJobStreamEvent(d.job_id, d)) {
        scheduleLiveOutputRender();
      }
    });

    es.addEventListener('job_update', (e) => {
      const d = JSON.parse(e.data);
      if (state.currentJobId === d.job_id && d.job) {
        state.currentJob = d.job;
        renderLiveJob();
        renderChatThread();
        if (state.officeSubTab === 'team') renderArchFlowGraph();
      }
      updateRunningBadge(d.job_id, d.job?.is_active);
    });

    es.addEventListener('job_done', async (e) => {
      const d = JSON.parse(e.data);
      updateRunningBadge(d.job_id, false);
      if (state.currentJobId === d.job_id && d.job) {
        state.currentJob = d.job;
        renderLiveJob();
        if (state.officeSubTab === 'team') renderArchFlowGraph();
      }
      await loadJobs(state.currentJobId || d.job_id);
      if (state.activeChatId) await selectChat(state.activeChatId, { silent: true, keepDraft: true });
      const tone = d.state === 'completed' ? 'ok' : d.state === 'quota_paused' || d.state === 'paused' ? 'warn' : 'err';
      toast(`${stateLabel(d.state)} (${d.job_id.slice(0, 8)})`, tone, 5000);
      notifyTaskEvent(stateLabel(d.state), `${state.project} · Ekip görevi`, tone === 'err' ? 'err' : 'ok');
      if ((d.job?.artifacts || []).length > 0) {
        toast(`${d.job.artifacts.length} ${t('live.k_artifacts')}`, 'ok', 6000);
      }
    });

    es.addEventListener('job_error', async (e) => {
      const d = JSON.parse(e.data);
      updateRunningBadge(d.job_id, false);
      toast(`Görev hatası: ${d.error}`, 'err', 6000);
      await loadJobs(state.currentJobId || d.job_id);
      if (state.activeChatId) await selectChat(state.activeChatId, { silent: true, keepDraft: true });
    });

    es.addEventListener('chats_updated', async () => {
      await loadChats(state.activeChatId);
    });

    es.addEventListener('memory_updated', async (e) => {
      const d = JSON.parse(e.data);
      if (d.project && d.project !== state.project) return;
      await loadMemories();
    });

    es.addEventListener('brain_updated', async (e) => {
      try {
        const d = e.data ? JSON.parse(e.data) : {};
        if (d.stats) {
          state.brainStats = d.stats;
          updateBrainCounters();
        }
        const res = await api(`/api/brain/notes?project=${encodeURIComponent(state.project || '')}`);
        state.brainStats = res.stats || state.brainStats || null;
        updateBrainCounters();
        if (state.view === 'brain') await loadBrain();
        if (d.auto_learned && (d.captured || d.updated)) {
          toast(t('turn.brain_learned', { n: (d.captured || 0) + (d.updated || 0) }), 'ok', 3400);
        }
      } catch {}
    });

    es.addEventListener('skills_updated', async () => {
      try {
        const data = await api(`/api/bootstrap?project=${encodeURIComponent(state.project)}`);
        state.bootstrap = data;
    state.remote = data.remote || null;
    syncRemoteAccessPill();
        updateModelSelectors();
        renderPlannerQuickStats();
        renderActiveChatSkills();
        if (state.view === 'skills') await loadSkills();
      } catch {}
    });

    es.addEventListener('chat_delta', (e) => {
      const d = JSON.parse(e.data);
      if (d.project !== state.project) return;
      const st = (state.directChatStreaming[d.chat_id] ||= { askId: d.ask_id, text: '', thinking: '' });
      if (d.kind === 'attempt_reset') {
        st.askId = d.ask_id;
        st.text = '';
        st.thinking = '';
        if (d.chat_id === state.activeChatId) scheduleLiveOutputRender();
        return;
      }
      st.askId = d.ask_id;
      if (d.kind === 'text_delta' && d.text) st.text += d.text;
      if (d.kind === 'thinking_delta' && d.text) st.thinking += d.text;
      if (d.chat_id === state.activeChatId) scheduleLiveOutputRender();
    });

    es.addEventListener('chat_done', async (e) => {
      const d = JSON.parse(e.data);
      const cur = state.directChatStreaming[d.chat_id];
      if (!cur || cur.askId === 'pending' || !d.ask_id || cur.askId === d.ask_id) {
        delete state.directChatStreaming[d.chat_id];
      }
      delete state.chatErrors[d.chat_id];
      if (d.chat_id === state.activeChatId) syncStreamingStopButtons(d.chat_id);
      if (d.project === state.project) {
        if (d.chat_id === state.activeChatId) {
          applyIncrementalChatDone(d);
        }
        await loadChats(state.activeChatId);
      }
      notifyTaskEvent(curLang() === 'en' ? 'Reply Ready' : 'Yanıt Hazır', d.message?.content || '', 'ok');
    });

    es.addEventListener('chat_error', (e) => {
      const d = JSON.parse(e.data);
      const cur = state.directChatStreaming[d.chat_id];
      if (cur && cur.askId !== 'pending' && d.ask_id && cur.askId !== d.ask_id) return;
      delete state.directChatStreaming[d.chat_id];
      state.chatErrors[d.chat_id] = { error: String(d.error || 'Bilinmeyen hata'), at: Date.now() };
      if (d.chat_id === state.activeChatId) syncStreamingStopButtons(d.chat_id);
      toast(`${d.error}`, 'err', 7000);
      notifyTaskEvent(curLang() === 'en' ? 'Chat Error' : 'Sohbet Hatası', d.error || '', 'err');
      if (d.chat_id === state.activeChatId) {
        renderChatThread();
        scrollChatToBottom(true);
      }
    });

    es.addEventListener('remote_updated', async () => {
      try {
        state.remote = await api('/api/remote/status');
        syncRemoteAccessPill();
      } catch {}
    });

    es.addEventListener('job_pausing', () => {
      toast(t('turn.pausing_toast'), 'warn', 3600);
    });

    es.addEventListener('job_stopping', () => {
      toast(t('turn.closed_toast'), 'warn', 3000);
    });

    es.addEventListener('agent_step', (e) => {
      const d = JSON.parse(e.data);
      if (d.project !== state.project) return;
      const st = (state.agentStreaming[d.chat_id] ||= {
        runId: d.run_id,
        steps: [],
        text: '',
        thinking: '',
        focus: '',
        currentStep: 0,
        maxSteps: 0,
      });
      st.runId = d.run_id;
      const turnNo = d.turn || d.step;
      if (turnNo) st.currentStep = Number(turnNo) || st.currentStep;
      if (d.max_steps) st.maxSteps = Number(d.max_steps) || st.maxSteps;
      if (d.kind === 'step_start' || d.kind === 'focus') {
        if (d.focus) st.focus = String(d.focus);
      } else if (d.kind === 'step_reset') {
        st.text = '';
      } else if (d.kind === 'tool_start') {
        const focusLbl = d.focus || defaultToolFocus(d.tool);
        st.focus = focusLbl;
        st.steps.push({
          step: d.step,
          tool: d.tool,
          focus: focusLbl,
          args_summary: d.args_summary || '',
          running: true,
          ok: true,
          summary: curLang() === 'en' ? 'Running…' : 'Çalıştırılıyor…',
        });
      } else if (d.kind === 'tool_done') {
        const idx = st.steps.findIndex((x) => x.step === d.step && x.tool === d.tool);
        const rec = {
          step: d.step,
          tool: d.tool,
          focus: d.focus || (idx >= 0 ? st.steps[idx].focus : defaultToolFocus(d.tool)),
          args_summary: d.args_summary || (idx >= 0 ? st.steps[idx].args_summary : ''),
          running: false,
          ok: d.ok,
          summary: d.summary || '',
          duration_ms: d.duration_ms ?? null,
          isolation_backend: d.isolation_backend || '',
          isolated: d.isolated,
          backup_id: d.backup_id || '',
          path: d.path || '',
        };
        if (idx >= 0) st.steps[idx] = rec;
        else st.steps.push(rec);
        st.text = ''; // clear interim tool-call text before next step
        st.focus = curLang() === 'en' ? 'Evaluating tool result…' : 'Araç sonucu değerlendiriliyor…';
      } else if (d.kind === 'thinking_delta' && d.text) {
        st.thinking += d.text;
        const hl = extractThoughtHeadline(st.thinking);
        if (hl) st.focus = hl;
      } else if (d.kind === 'text_delta' && d.text) {
        st.text += d.text;
        const clean = stripToolCallProtocol(st.text);
        if (clean.trim()) {
          st.focus = curLang() === 'en' ? 'Writing response…' : 'Yanıtını yazıyor…';
        }
      }
      if (d.chat_id === state.activeChatId) scheduleLiveOutputRender();
    });

    es.addEventListener('agent_done', async (e) => {
      const d = JSON.parse(e.data);
      const cur = state.agentStreaming[d.chat_id];
      if (!cur || cur.runId === 'pending' || !d.run_id || cur.runId === d.run_id) {
        delete state.agentStreaming[d.chat_id];
      }
      if (d.chat_id === state.activeChatId) syncStreamingStopButtons(d.chat_id);
      if (d.project === state.project) {
        if (d.chat_id === state.activeChatId) {
          applyIncrementalChatDone(d);
        }
        await loadChats(state.activeChatId);
        if ((d.workspace_files || []).length) await loadFiles();
      }
      if (d.paused) {
        toast(t('turn.paused_agent_desc'), 'warn', 5000);
        notifyTaskEvent(curLang() === 'en' ? 'Agent Paused' : 'Agent Duraklatıldı', state.project, 'ok');
      } else if ((d.workspace_files || []).length) {
        toast(`${d.workspace_files.length} ${t('turn.ws_files_title')}`, 'ok', 4500);
        notifyTaskEvent(curLang() === 'en' ? 'Agent Finished' : 'Agent Tamamlandı', `${d.workspace_files.length} dosya`, 'ok');
      } else if ((d.backups || []).length) {
        toast(`${d.backups.length} ${t('turn.pc_files_title')}`, 'ok', 4500);
        notifyTaskEvent(curLang() === 'en' ? 'Agent Finished' : 'Agent Tamamlandı', `${d.backups.length} yedekli değişiklik`, 'ok');
      } else {
        notifyTaskEvent(curLang() === 'en' ? 'Agent Finished' : 'Agent Tamamlandı', d.message?.content || '', 'ok');
      }
    });

    es.addEventListener('agent_error', (e) => {
      const d = JSON.parse(e.data);
      const cur = state.agentStreaming[d.chat_id];
      if (cur && cur.runId !== 'pending' && d.run_id && cur.runId !== d.run_id) return;
      delete state.agentStreaming[d.chat_id];
      state.chatErrors[d.chat_id] = { error: `Agent: ${d.error || 'Bilinmeyen hata'}`, at: Date.now() };
      if (d.chat_id === state.activeChatId) syncStreamingStopButtons(d.chat_id);
      toast(`Agent: ${d.error}`, 'err', 7000);
      notifyTaskEvent(curLang() === 'en' ? 'Agent Error' : 'Agent Hatası', d.error || '', 'err');
      if (d.chat_id === state.activeChatId) {
        renderChatThread();
        scrollChatToBottom(true);
      }
    });

    es.addEventListener('agent_approval_needed', (e) => {
      try {
        const d = JSON.parse(e.data);
        if (!d || !d.id) return;
        state.pendingApprovals = (state.pendingApprovals || []).filter((x) => x.id !== d.id);
        state.pendingApprovals.push(d);
        renderApprovalDock();
        notifyTaskEvent(
          curLang() === 'en' ? 'Tool Approval Needed' : 'Araç Onayı Bekleniyor',
          `${d.tool || 'Agent'}: ${d.focus || d.risk_reason || ''}`,
          'warn'
        );
      } catch {}
    });

    es.addEventListener('agent_approval_resolved', (e) => {
      try {
        const d = JSON.parse(e.data);
        if (!d || !d.id) return;
        state.pendingApprovals = (state.pendingApprovals || []).filter((x) => x.id !== d.id);
        renderApprovalDock();
      } catch {}
    });

    es.addEventListener('agent_fs_updated', async () => {
      try {
        const res = await api('/api/agent/roots');
        state.agentRoots = res.roots || [];
        updateAgentCounters();
        if (state.view === 'agent') await loadAgentScreen();
      } catch {}
    });

    es.addEventListener('mcp_updated', async () => {
      try {
        const res = await api('/api/mcp/servers');
        state.mcpServers = res.servers || [];
        state.mcpPresets = res.presets || state.mcpPresets;
        if (state.view === 'agent') renderMcpServers();
      } catch {}
    });

    es.addEventListener('observer_delta', (e) => {
      const d = JSON.parse(e.data);
      if (d.project && d.project !== state.project) return;
      const ev = ops.handleEvent({
        kind: 'observer',
        phase: 'delta',
        serverId: d.ask_id,
        clientRequestId: d.client_request_id,
      });
      if (!ev.matched) return;
      if (d.kind === 'attempt_reset') {
        if (d.ask_id) state.observerStreamingId = d.ask_id;
        state.observerStreamingText = '';
        renderObserverMessages();
        return;
      }
      if (d.kind === 'text_delta' && d.text) {
        if (d.ask_id) state.observerStreamingId = d.ask_id;
        state.observerStreamingText += d.text;
        renderObserverMessages();
        if (state.officeSubTab === 'team') renderArchFlowGraph();
      }
    });

    es.addEventListener('observer_done', (e) => {
      const d = JSON.parse(e.data);
      applyObserverDone(d);
      if (state.officeSubTab === 'team') renderArchFlowGraph();
    });

    es.addEventListener('observer_error', (e) => {
      const d = JSON.parse(e.data);
      applyObserverError(d);
      if (state.officeSubTab === 'team') renderArchFlowGraph();
    });

    es.addEventListener('window_state', (e) => {
      try {
        const d = JSON.parse(e.data || '{}');
        state.windowFrameless = Boolean(d.frameless);
        state.windowMaximized = Boolean(d.maximized);
        syncWindowControlsUI();
      } catch {}
    });
  }

  function updateRunningBadge(jobId, isActive) {
    const active = new Set(state.bootstrap?.active_jobs || []);
    if (isActive) active.add(jobId);
    else active.delete(jobId);
    if (state.bootstrap) state.bootstrap.active_jobs = [...active];
    updateTopbarQuotaAndCounts();
  }

  function stripToolCallProtocol(raw) {
    let s = String(raw || '');
    if (!s.includes('<<<')) return s;
    s = s.replace(/<<<TOOL_CALL>>>[\s\S]*?<<<END_TOOL_CALL>>>/g, '');
    s = s.replace(/<<<TOOL_CALL>>>[\s\S]*$/g, '');
    s = s.replace(/<<<(?:T(?:O(?:O(?:L(?:_(?:C(?:A(?:L(?:L(?:>(?:>(?:>)?)?)?)?)?)?)?)?)?)?)?)?$/g, '');
    return s.replace(/\n{3,}/g, '\n\n').trim();
  }

  function extractThoughtHeadline(thinking) {
    const raw = String(thinking || '').trim();
    if (!raw) return '';
    const lines = raw
      .split(/\r?\n/)
      .map((l) => l.replace(/^[\s#>*\-•\d.)]+/, '').replace(/\*\*/g, '').trim())
      .filter((l) => l.length >= 6 && !l.startsWith('<<<'));
    if (!lines.length) return '';
    const last = lines[lines.length - 1];
    return last.length > 96 ? `${last.slice(0, 95)}…` : last;
  }

  function toolIconFor(tool) {
    const k = String(tool || '').toLowerCase();
    if (k === 'fs_roots' || k === 'fs_list' || k === 'ws_list' || k === 'fs_mkdir' || k === 'ws_mkdir') return '📁';
    if (k === 'fs_read' || k === 'ws_read') return '📄';
    if (k === 'fs_write' || k === 'ws_write' || k === 'fs_edit' || k === 'ws_edit' || k === 'fs_patch' || k === 'ws_patch') return '✏';
    if (k === 'fs_delete' || k === 'ws_delete') return '🗑';
    if (k === 'fs_search' || k === 'ws_search') return '🔎';
    if (k === 'cmd_run') return '💻';
    if (k === 'git_readonly') return '🌿';
    if (k.startsWith('brain_')) return '◈';
    if (k.startsWith('web_')) return '🌐';
    if (k.startsWith('mcp_')) return '🔌';
    return '🔧';
  }

  function defaultToolFocus(tool) {
    const isEn = curLang() === 'en';
    const k = String(tool || '').toLowerCase();
    const mapTr = {
      fs_roots: 'İzinli klasörleri kontrol ediyor',
      fs_list: 'Klasör içeriğini listeliyor',
      ws_list: 'Proje dosyalarını listeliyor',
      fs_read: 'Dosya okuyor',
      ws_read: 'Proje dosyası okuyor',
      fs_write: 'Dosya yazıyor',
      ws_write: 'Proje dosyası yazıyor',
      fs_edit: 'Dosya düzenliyor',
      ws_edit: 'Proje dosyası düzenliyor',
      fs_search: 'Kod içinde arıyor',
      ws_search: 'Proje içinde arıyor',
      cmd_run: 'Komut çalıştırıyor',
      git_readonly: 'Git durumunu inceliyor',
      brain_search: "2. Beyin'de arıyor",
      brain_read: '2. Beyin notu okuyor',
      brain_save: "2. Beyin'e kaydediyor",
      web_search: "Web'de arıyor",
      web_fetch: 'Web sayfası okuyor',
      web_download: 'Dosya indiriyor',
    };
    const mapEn = {
      fs_roots: 'Listing allowed folders',
      fs_list: 'Listing folder contents',
      ws_list: 'Listing workspace files',
      fs_read: 'Reading file',
      ws_read: 'Reading workspace file',
      fs_write: 'Writing file',
      ws_write: 'Writing workspace file',
      fs_edit: 'Editing file',
      ws_edit: 'Editing workspace file',
      fs_search: 'Searching codebase',
      ws_search: 'Searching workspace',
      cmd_run: 'Running command',
      git_readonly: 'Inspecting Git status',
      brain_search: 'Searching 2nd Brain',
      brain_read: 'Reading 2nd Brain note',
      brain_save: 'Saving to 2nd Brain',
      web_search: 'Searching web',
      web_fetch: 'Reading web page',
      web_download: 'Downloading file',
    };
    return (isEn ? mapEn[k] : mapTr[k]) || (isEn ? `Running ${tool}` : `Araç yürütülüyor: ${tool}`);
  }

  function applyJobStreamEvent(jobId, d) {
    if (!jobId || !d || !d.node_id) return false;
    const byNode = (state.liveStreamByNode[jobId] ||= {});
    const actByNode = (state.liveNodeActivity[jobId] ||= {});
    const act = (actByNode[d.node_id] ||= {
      thinking: '',
      focus: '',
      currentStep: 0,
      maxSteps: 0,
      steps: [],
    });
    const parseDetail = () => {
      if (!d.detail) return {};
      if (typeof d.detail === 'object') return d.detail;
      try {
        return JSON.parse(d.detail);
      } catch {
        return { focus: String(d.detail) };
      }
    };
    if (d.kind === 'text_delta' && d.text) {
      byNode[d.node_id] = (byNode[d.node_id] || '') + d.text;
      const clean = stripToolCallProtocol(byNode[d.node_id]);
      if (clean.trim() && !act.steps.some((s) => s.running)) {
        act.focus = curLang() === 'en' ? 'Writing answer…' : 'Yanıtını yazıyor…';
      }
      return true;
    }
    if (d.kind === 'thinking_delta' && d.text) {
      act.thinking += d.text;
      const hl = extractThoughtHeadline(act.thinking);
      if (hl) act.focus = hl;
      return true;
    }
    if (d.kind === 'focus') {
      const p = parseDetail();
      if (p.step) act.currentStep = Number(p.step) || act.currentStep;
      if (p.max_steps) act.maxSteps = Number(p.max_steps) || act.maxSteps;
      if (p.focus) act.focus = String(p.focus);
      return true;
    }
    if (d.kind === 'step_reset') {
      const p = parseDetail();
      if (p.step) act.currentStep = Number(p.step) || act.currentStep;
      if (p.max_steps) act.maxSteps = Number(p.max_steps) || act.maxSteps;
      byNode[d.node_id] = '';
      return true;
    }
    if (d.kind === 'tool_start') {
      const p = parseDetail();
      const focusLbl = p.focus || defaultToolFocus(p.tool);
      const turnNo = p.turn || p.step;
      if (turnNo) act.currentStep = Number(turnNo) || act.currentStep;
      if (p.max_steps) act.maxSteps = Number(p.max_steps) || act.maxSteps;
      act.focus = focusLbl;
      const existing = act.steps.findIndex((s) => s.step === p.step && s.tool === p.tool);
      const rec = {
        step: p.step || act.steps.length + 1,
        tool: p.tool || 'tool',
        focus: focusLbl,
        args_summary: p.args_summary || '',
        running: true,
        ok: true,
        summary: curLang() === 'en' ? 'Running…' : 'Çalıştırılıyor…',
      };
      if (existing >= 0) act.steps[existing] = rec;
      else act.steps.push(rec);
      return true;
    }
    if (d.kind === 'tool_done') {
      const p = parseDetail();
      const idx = act.steps.findIndex((s) => s.step === p.step && s.tool === p.tool);
      const rec = {
        step: p.step || (idx >= 0 ? act.steps[idx].step : act.steps.length + 1),
        tool: p.tool || 'tool',
        focus: p.focus || (idx >= 0 ? act.steps[idx].focus : defaultToolFocus(p.tool)),
        args_summary: p.args_summary || (idx >= 0 ? act.steps[idx].args_summary : ''),
        running: false,
        ok: Boolean(p.ok),
        summary: p.summary || '',
        duration_ms: p.duration_ms ?? null,
        isolation_backend: p.isolation_backend || '',
        isolated: p.isolated,
        path: p.path || '',
        workspace_path: p.workspace_path || '',
        backup_id: p.backup_id || '',
      };
      if (idx >= 0) act.steps[idx] = rec;
      else act.steps.push(rec);
      byNode[d.node_id] = '';
      act.focus = curLang() === 'en' ? 'Reviewing tool output…' : 'Araç sonucunu değerlendiriyor…';
      return true;
    }
    return false;
  }

  function renderLiveFocusBar({ focus, step, maxSteps, isLive, agentLabel }) {
    if (!isLive && !focus) return '';
    const isEn = curLang() === 'en';
    const text = focus || (isEn ? 'Thinking & planning next step…' : 'Düşünüyor ve sıradaki adımı planlıyor…');
    const stepChip =
      step && maxSteps
        ? `<span class="ag-step-chip mono">${isEn ? 'Step' : 'Adım'} ${step}/${maxSteps}</span>`
        : step
        ? `<span class="ag-step-chip mono">${isEn ? 'Step' : 'Adım'} ${step}</span>`
        : '';
    return `
      <div class="ag-focus-bar ${isLive ? 'is-running' : ''}">
        <span class="ag-focus-dot" aria-hidden="true"></span>
        ${agentLabel ? `<span class="ag-focus-agent">${esc(agentLabel)}</span>` : ''}
        <span class="ag-focus-text">${esc(text)}</span>
        ${stepChip}
      </div>`;
  }

  function renderToolStepsTimeline(steps, { isLive = false, title = '' } = {}) {
    if (!Array.isArray(steps) || !steps.length) return '';
    const isEn = curLang() === 'en';
    const doneCount = steps.filter((s) => !s.running).length;
    const headTitle =
      title ||
      (isLive
        ? isEn
          ? `Live Action Steps (${doneCount}/${steps.length})`
          : `Canlı Çalışma Adımları (${doneCount}/${steps.length})`
        : isEn
        ? `Tool Steps (${steps.length})`
        : `Çalışma Adımları (${steps.length})`);
    const rowsHtml = steps
      .map((st) => {
        const isCmd = String(st.tool || '').toLowerCase() === 'cmd_run';
        const isoBadge = isCmd
          ? st.isolation_backend === 'windows_mxc' || st.isolated === true
            ? `<span class="iso-badge-mxc" title="Windows MXC dosya+ağ yalıtımı">🛡 MXC</span>`
            : st.isolation_backend === 'full_dev_process_guard'
            ? `<span class="iso-badge-direct" title="Tam Yetki — ProcessTreeGuard">⚡ Direkt</span>`
            : ''
          : '';
        const durBadge =
          !st.running && typeof st.duration_ms === 'number'
            ? `<span class="ag-dur-badge mono">${st.duration_ms >= 1000 ? `${(st.duration_ms / 1000).toFixed(1)}s` : `${st.duration_ms}ms`}</span>`
            : '';
        const statusCls = st.running ? 'is-running' : st.ok ? 'is-ok' : 'is-err';
        const statusIcon = st.running ? '⟳' : st.ok ? '✓' : '✕';
        const label = st.focus || defaultToolFocus(st.tool);
        const detailSummary = st.summary && st.summary !== label ? st.summary : '';
        const argsTxt = st.args_summary && st.args_summary !== '{}' ? st.args_summary : '';
        return `
          <details class="ag-tool-row ${statusCls}">
            <summary class="ag-tool-summary">
              <span class="ag-tool-status ${statusCls}">${statusIcon}</span>
              <span class="ag-tool-icon">${toolIconFor(st.tool)}</span>
              <span class="ag-tool-title">${esc(label)}</span>
              <span class="ag-tool-badges">
                ${isoBadge}
                ${durBadge}
                <span class="ag-tool-tag mono">${esc(st.tool)}</span>
                <span class="muted-sm mono">#${st.step}</span>
              </span>
            </summary>
            <div class="ag-tool-detail">
              ${detailSummary ? `<div class="ag-tool-res">${esc(detailSummary)}</div>` : ''}
              ${argsTxt ? `<pre class="ag-tool-args">${esc(argsTxt)}</pre>` : ''}
            </div>
          </details>`;
      })
      .join('');
    return `
      <div class="ag-timeline-box">
        <div class="ag-timeline-head">${esc(headTitle)}</div>
        <div class="ag-timeline-list">${rowsHtml}</div>
      </div>`;
  }

  function formatQaVerdictPill(verdict) {
    if (!verdict) return '';
    const isEn = curLang() === 'en';
    if (verdict === 'approve') return `<span class="pill pill-emerald">${isEn ? 'APPROVED' : 'ONAY'}</span>`;
    if (verdict === 'reject') return `<span class="pill pill-red">${isEn ? 'REVISE' : 'REVİZYON'}</span>`;
    if (verdict === 'unknown') return `<span class="pill pill-amber">${isEn ? 'QA UNVERIFIED' : 'QA BELİRSİZ'}</span>`;
    return `<span class="pill pill-muted">${esc(verdict)}</span>`;
  }

  function formatNodeModelLabel(n) {
    const isEn = curLang() === 'en';
    const planned = String(n.planned_model || n.model || '').trim();
    const reported = String(n.reported_model || '').trim();
    const finished = n.state && n.state !== 'ready' && n.state !== 'running';
    if (reported && planned && reported.toLowerCase() !== planned.toLowerCase()) {
      return `${reported} (${isEn ? 'planned' : 'plan'}: ${planned})`;
    }
    if (reported) return reported;
    if (finished && n.model_confirmed === false) {
      return planned
        ? `${planned} (${isEn ? 'model unreported' : 'model bildirilmedi'})`
        : isEn ? 'Model unreported' : 'Model bildirilmedi';
    }
    return planned || '—';
  }

  function formatTeamSummaryTag(meta, job) {
    const isEn = curLang() === 'en';
    const ts = (meta && meta.team_summary) || (job && job.team_summary) || null;
    if (!ts) return t('turn.mode_team');
    const w = Number(ts.worker_count || 0);
    const wLbl = isEn ? `${w} Specialist${w === 1 ? '' : 's'}` : `${w} Uzman`;
    let qaLbl = '';
    if (!ts.qa_ran) qaLbl = isEn ? 'No QA' : 'QA Yok';
    else if (ts.qa_verdict === 'approve') qaLbl = isEn ? 'QA Approved' : 'QA Onay';
    else if (ts.qa_verdict === 'reject') qaLbl = isEn ? 'QA Revise' : 'QA Red';
    else if (ts.qa_verdict === 'unknown') qaLbl = isEn ? 'QA Unverified' : 'QA Belirsiz';
    else qaLbl = 'QA';
    const st = String(ts.state || (meta && meta.state) || (job && job.state) || '');
    const stSuffix =
      st === 'failed'
        ? isEn ? ' · Failed' : ' · Hata'
        : st === 'needs_review'
        ? isEn ? ' · Review' : ' · İnceleme'
        : '';
    return w > 0 ? `${wLbl} · ${qaLbl}${stSuffix}` : `${t('turn.mode_team')}${stSuffix}`;
  }

  function renderTeamProgressCard(j, liveMap, actMap, tb) {
    const isEn = curLang() === 'en';
    const nodes = j.nodes || [];
    const activeNodes = nodes.filter((n) => n.state !== 'skipped');
    const doneN = activeNodes.filter((n) => n.state === 'completed').length;
    const totalN = activeNodes.length || 1;
    const pct = Math.min(100, Math.round((doneN / totalN) * 100));
    const runningNode = nodes.find((n) => n.state === 'running');
    const runningAct = runningNode ? actMap[runningNode.node_id] || null : null;

    const liveFocusHtml =
      j.is_active && runningNode
        ? renderLiveFocusBar({
            focus:
              runningAct?.focus ||
              extractThoughtHeadline(runningAct?.thinking || runningNode.thinking) ||
              (runningNode.task ? runningNode.task.slice(0, 96) : isEn ? 'Working on task…' : 'Görev üzerinde çalışıyor…'),
            step: runningAct?.currentStep || (runningAct?.steps?.length || 0),
            maxSteps: runningAct?.maxSteps || 0,
            isLive: true,
            agentLabel: `${runningNode.node_id} · ${runningNode.agent_name}`,
          })
        : '';

    const nodesHtml = nodes
      .map((n) => {
        const act = actMap[n.node_id] || {};
        const nSteps = (act.steps && act.steps.length ? act.steps : n.tool_steps) || [];
        const nThinking = n.thinking || act.thinking || '';
        const cleanLive = stripToolCallProtocol(liveMap[n.node_id] || '');
        const cleanAnswer = stripToolCallProtocol(n.answer || '');
        const nText = cleanAnswer || cleanLive || '';
        const nTok = n.usage?.total_tokens ? `${fmtNum(n.usage.total_tokens)} tok` : '';
        const qa = formatQaVerdictPill(n.verdict);
        const nodeModelDisp = formatNodeModelLabel(n);
        const checkIcon =
          n.state === 'completed' ? '✓' : n.state === 'running' ? '◉' : n.state === 'failed' ? '✕' : n.state === 'needs_review' ? '!' : n.state === 'skipped' ? '–' : '○';
        const checkCls =
          n.state === 'completed' ? 'is-ok' : n.state === 'running' ? 'is-running' : n.state === 'failed' ? 'is-err' : 'is-pending';
        const taskSnippet = n.task ? (n.task.length > 110 ? `${n.task.slice(0, 109)}…` : n.task) : '';
        const stepSummaryPill = nSteps.length
          ? `<span class="ag-step-chip mono">${nSteps.length} ${isEn ? 'tools' : 'araç'}</span>`
          : '';
        const thinkBlock = nThinking
          ? `<details class="thinking-details ag-node-thinking" ${n.state === 'running' ? 'open' : ''}>
               <summary>💭 ${esc(n.state === 'running' ? (isEn ? 'Live Thinking…' : 'Düşünme Süreci (Canlı)…') : (isEn ? 'Thinking Process' : 'Düşünme Süreci'))}</summary>
               <pre>${esc(nThinking)}</pre>
             </details>`
          : '';
        const toolsBlock = nSteps.length ? renderToolStepsTimeline(nSteps, { isLive: n.state === 'running' }) : '';
        const bodyBlock = nText
          ? `<div class="home-step-body">${formatRichText(nText)}</div>`
          : n.state === 'running' && !nSteps.length && !nThinking
          ? `<div class="home-step-body muted-sm">${esc(t('turn.model_replying'))}</div>`
          : '';

        return `
          <details class="home-step-item ag-plan-node state-${esc(n.state)}" data-node-id="${esc(n.node_id)}" ${n.state === 'running' ? 'open' : ''}>
            <summary class="ag-plan-node-head">
              <div class="ag-plan-node-main">
                <span class="ag-check-icon ${checkCls}">${checkIcon}</span>
                <div class="ag-plan-node-info">
                  <div class="ag-plan-node-title">
                    <span class="dag-task-id">${esc(n.node_id)}</span>
                    <strong>${esc(n.agent_name)}</strong>
                    <span class="mono muted-sm">${esc(nodeModelDisp)}</span>
                    ${nTok ? `<span class="muted-sm">· ${esc(nTok)}</span>` : ''}
                  </div>
                  ${taskSnippet ? `<div class="ag-plan-node-task">${esc(taskSnippet)}</div>` : ''}
                </div>
              </div>
              <span class="ag-plan-node-right">${stepSummaryPill}${qa}<span class="pill ${statePillClass(n.state)}">${esc(stateLabel(n.state))}</span></span>
            </summary>
            <div class="ag-plan-node-detail">
              ${thinkBlock}
              ${toolsBlock}
              ${bodyBlock}
            </div>
          </details>`;
      })
      .join('');

    const qaRejectBanner =
      !j.is_active && (j.state === 'needs_review' || j.state === 'failed')
        ? `<div class="output-note-banner" style="margin:8px 16px 0;"><strong>⚠ ${esc(stateLabel(j.state))}:</strong> ${esc(j.detail || '')}</div>`
        : '';

    return (
      qaRejectBanner +
      liveFocusHtml +
      `
      <details class="home-steps-drawer ag-plan-drawer" ${j.is_active ? 'open' : ''}>
        <summary class="home-steps-summary">
          <span class="home-steps-caret" aria-hidden="true">▸</span>
          <span>${esc(j.is_active ? t('turn.team_running', { done: doneN, total: activeNodes.length }) : t('turn.team_steps', { done: doneN, total: activeNodes.length, tok: fmtNum(tb.total) }))}</span>
          <span class="ag-progress-track" aria-hidden="true"><span class="ag-progress-fill" style="width:${pct}%"></span></span>
          <span class="muted-sm mono">${pct}%</span>
        </summary>
        <div class="home-steps-list ag-plan-list">
          ${nodesHtml}
        </div>
      </details>`
    );
  }

  function patchLiveStreamCards() {
    const cid = state.activeChatId;
    const stream = cid ? state.directChatStreaming[cid] : null;
    const agentStream = cid ? state.agentStreaming[cid] : null;
    if (stream) {
      const card = $('liveDirectStreamCard');
      if (!card) return false;
      const bodyEl = card.querySelector('.chat-turn-body');
      if (bodyEl) bodyEl.innerHTML = formatRichText(stream.text || 'Model yanıt üretiyor…');
      const thinkEl = card.querySelector('details.thinking-details pre');
      if (stream.thinking) {
        if (thinkEl) {
          thinkEl.textContent = stream.thinking;
          thinkEl.scrollTop = thinkEl.scrollHeight;
        } else {
          const det = document.createElement('details');
          det.className = 'thinking-details';
          det.style.margin = '10px 16px 0';
          det.open = true;
          det.innerHTML = `<summary>💭 ${esc(t('turn.thinking_live'))}</summary><pre>${esc(stream.thinking)}</pre>`;
          if (bodyEl) card.insertBefore(det, bodyEl);
        }
      }
      return true;
    }
    if (agentStream) {
      const card = $('liveAgentStreamCard');
      if (!card) return false;
      const focusSlot = card.querySelector('.live-agent-focus-slot');
      if (focusSlot) {
        focusSlot.innerHTML = renderLiveFocusBar({
          focus: agentStream.focus || extractThoughtHeadline(agentStream.thinking),
          step: agentStream.currentStep || agentStream.steps.length,
          maxSteps: agentStream.maxSteps,
          isLive: true,
        });
      }
      const cleanBody = stripToolCallProtocol(agentStream.text || '');
      const bodyEl = card.querySelector('.chat-turn-body');
      if (bodyEl) {
        bodyEl.innerHTML = formatRichText(
          cleanBody || (agentStream.steps.some((s) => s.running) ? (curLang() === 'en' ? 'Running tool…' : 'Araç yürütülüyor…') : t('turn.agent_working'))
        );
      }
      const stepsWrap = card.querySelector('.live-agent-steps-slot');
      if (stepsWrap) {
        const openSteps = new Set(
          Array.from(stepsWrap.querySelectorAll('details.ag-tool-row[open]')).map((el) => el.querySelector('.muted-sm.mono')?.textContent || '')
        );
        stepsWrap.innerHTML = renderToolStepsTimeline(agentStream.steps, { isLive: true });
        if (openSteps.size) {
          stepsWrap.querySelectorAll('details.ag-tool-row').forEach((el) => {
            const key = el.querySelector('.muted-sm.mono')?.textContent || '';
            if (openSteps.has(key)) el.open = true;
          });
        }
      }
      const thinkEl = card.querySelector('details.thinking-details pre');
      if (agentStream.thinking) {
        if (thinkEl) {
          thinkEl.textContent = agentStream.thinking;
          thinkEl.scrollTop = thinkEl.scrollHeight;
        } else {
          const det = document.createElement('details');
          det.className = 'thinking-details';
          det.style.margin = '10px 16px 0';
          det.open = true;
          det.innerHTML = `<summary>💭 ${esc(t('turn.thinking_live'))}</summary><pre>${esc(agentStream.thinking)}</pre>`;
          if (bodyEl) card.insertBefore(det, bodyEl);
        }
      }
      return true;
    }
    // Live Team Job in-place patch (preserves open/closed <details> and thinking scroll!)
    if (state.currentJob && state.currentJob.is_active) {
      const teamSlot = document.querySelector(`.live-team-progress-slot[data-live-job-id="${state.currentJob.id}"]`);
      if (teamSlot) {
        const j = state.currentJob;
        const liveMap = state.liveStreamByNode[j.id] || {};
        const actMap = state.liveNodeActivity[j.id] || {};
        const openNodeIds = new Set(
          Array.from(teamSlot.querySelectorAll('details.ag-plan-node[open]')).map((el) => el.dataset.nodeId)
        );
        const closedNodeIds = new Set(
          Array.from(teamSlot.querySelectorAll('details.ag-plan-node:not([open])')).map((el) => el.dataset.nodeId)
        );
        const tb = tokenBreakdownForJob(j);
        teamSlot.innerHTML = renderTeamProgressCard(j, liveMap, actMap, tb);
        teamSlot.querySelectorAll('details.ag-plan-node').forEach((el) => {
          const nid = el.dataset.nodeId;
          if (openNodeIds.has(nid)) el.open = true;
          else if (closedNodeIds.has(nid)) el.open = false;
        });
        teamSlot.querySelectorAll('details.ag-node-thinking pre').forEach((pre) => {
          pre.scrollTop = pre.scrollHeight;
        });
        const card = teamSlot.closest('.chat-turn-assistant');
        const bodyEl = card?.querySelector('.chat-turn-body');
        if (bodyEl) {
          const primary = extractPrimaryAnswer(j);
          if (primary.text) bodyEl.innerHTML = formatRichText(primary.text);
        }
        return true;
      }
    }
    return false;
  }

  function scheduleLiveOutputRender() {
    if (state.rafPending) return;
    if (state.view !== 'live' && state.view !== 'planner') return;
    state.rafPending = true;
    requestAnimationFrame(() => {
      state.rafPending = false;
      if (state.view === 'live') renderTheaterOutput();
      if (state.view === 'planner') {
        if (!patchLiveStreamCards()) {
          renderChatThread();
        }
        scrollChatToBottom(false);
      }
    });
  }

  // =========================================================================
  // SCREEN 1: PLANNER (AUTO + FULL MANUAL EDITING)
  // =========================================================================
  function selectedManagerChoice() {
    const raw = $('managerSelect').value || 'mock-local::mock-manager::medium';
    const [account_id, model, effort] = raw.split('::');
    return { account_id, model, effort: effort || 'default' };
  }

  function accountById(id) {
    return (state.bootstrap?.accounts || []).find((a) => a.id === id);
  }

  function stopPlanningTimer() {
    if (state.planningTimer) {
      clearInterval(state.planningTimer);
      state.planningTimer = null;
    }
  }

  function startPlanningTimer() {
    stopPlanningTimer();
    let ticks = 0;
    state.planningTimer = setInterval(() => {
      ticks += 1;
      if (!state.activePlanning) {
        stopPlanningTimer();
        return;
      }
      const secs = Math.max(0, Math.floor((Date.now() - state.activePlanning.startedAt) / 1000));
      const el = $('livePlanTimerEl');
      if (el) el.textContent = `${secs}s`;
      // Safety reconcile every 5s in case SSE missed a completion/error event
      if (ticks % 5 === 0 && state.activePlanId && state.activePlanId !== 'pending') {
        reconcileActivePlan(state.activePlanId).catch(() => {});
      }
    }, 1000);
  }

  async function applyPlanDone(d) {
    if (!d || !d.draft) return;
    const pid = String(d.plan_id || '');
    const ev = ops.handleEvent({
      kind: 'plan',
      phase: 'done',
      serverId: pid,
      clientRequestId: d.client_request_id,
    });
    if (!ev.matched) return;
    const autoLaunching = Boolean(ev.autoLaunch);
    stopPlanningTimer();
    state.activePlanId = null;
    state.activePlanning = null;
    state.pendingAutoLaunchPlanId = null;
    $('aiPlanningBanner').classList.add('hidden');
    $('btnPlanAI').disabled = false;
    state.draft = d.draft;
    state.draftStarted = false;
    renderChatThread();
    renderDraft();
    renderInlinePlanReadyCard();
    saveActiveChatDraft();
    scrollChatToBottom(true);
    toast(
      autoLaunching
        ? 'Yönetici AI planı hazır, ajanlar başlatılıyor…'
        : 'Ekip planı hazır! Ajanları çalıştırıp cevabı görmek için "▶ Çalıştır ve Cevabı Gör" tıklayın.',
      'ok',
      5500
    );
    setGlobalStatus('Ekip planı hazır · Cevabı üretmek için "Planı Başlat" tıklayın', 'ready');
    if (autoLaunching) {
      await startPlan();
    }
  }

  function applyPlanError(d) {
    const pid = String(d?.plan_id || '');
    const ev = ops.handleEvent({
      kind: 'plan',
      phase: d?.cancelled ? 'cancelled' : 'error',
      serverId: pid,
      clientRequestId: d?.client_request_id,
    });
    if (!ev.matched) return;
    const prevGoal = state.activePlanning?.goal || '';
    stopPlanningTimer();
    state.activePlanId = null;
    state.activePlanning = null;
    $('aiPlanningBanner').classList.add('hidden');
    $('btnPlanAI').disabled = false;
    state.pendingAutoLaunchPlanId = null;
    if (prevGoal && !$('goalInput').value.trim()) {
      $('goalInput').value = prevGoal;
      autoSizeGoalInput();
      syncComposerLinkChips();
    }
    renderChatThread();
    toast(d?.cancelled ? 'Yönetici AI planlama iptal edildi.' : `Planlama hatası: ${d?.error || 'Bilinmeyen hata'}`, d?.cancelled ? 'warn' : 'err', 6000);
    setGlobalStatus(d?.cancelled ? 'Planlama iptal edildi' : 'Planlama hatası', d?.cancelled ? 'ready' : 'err');
  }

  async function reconcileActivePlan(planId) {
    if (!planId || planId === 'pending') return;
    const st = await api(`/api/plan/${encodeURIComponent(planId)}`);
    const cid = st.client_request_id || ops.active('plan')?.reqId || '';
    if (st.status === 'done' && st.draft) {
      await applyPlanDone({ plan_id: planId, client_request_id: cid, draft: st.draft });
    } else if (st.status === 'error' || st.status === 'cancelled') {
      applyPlanError({ plan_id: planId, client_request_id: cid, error: st.error, cancelled: st.status === 'cancelled' });
    } else if (st.status === 'unknown' && state.activePlanId === planId) {
      applyPlanError({ plan_id: planId, client_request_id: cid, error: 'Planlama durumu sunucuda bulunamadı (yeniden deneyin).' });
    }
  }

  async function cancelActiveAIPlan(fallbackLocal = false) {
    const cancelledOp = ops.cancelActive('plan');
    const pid = cancelledOp?.serverId || state.activePlanId;
    const prevGoal = state.activePlanning?.goal || '';
    if (pid && pid !== 'pending') {
      try {
        await api(`/api/plan/${encodeURIComponent(pid)}/cancel`, { method: 'POST', body: {} });
      } catch {}
    }
    stopPlanningTimer();
    state.activePlanId = null;
    state.activePlanning = null;
    state.pendingAutoLaunchPlanId = null;
    $('aiPlanningBanner').classList.add('hidden');
    $('btnPlanAI').disabled = false;
    renderChatThread();
    if (fallbackLocal && prevGoal) {
      toast('Hızlı yerel plana geçiliyor…', 'info', 2600);
      await runLocalPlan(prevGoal);
      return;
    }
    if (prevGoal && !$('goalInput').value.trim()) {
      $('goalInput').value = prevGoal;
      autoSizeGoalInput();
      syncComposerLinkChips();
    }
    toast('Yönetici AI planlama iptal edildi.', 'warn', 3000);
  }

  async function runLocalPlan(explicitGoal = '') {
    const goal = String(explicitGoal || $('goalInput').value || '').trim();
    if (!goal) return toast('Önce görev hedefini yazın.', 'warn');
    if (!explicitGoal) {
      $('goalInput').value = '';
      autoSizeGoalInput();
      syncComposerLinkChips();
    }
    try {
      const res = await api('/api/plan/local', {
        method: 'POST',
        body: {
          project: state.project,
          chat_id: state.activeChatId || '',
          skills: state.activeChat?.skills || [],
          goal,
          manager_choice: selectedManagerChoice(),
          allow_paid_api: $('chkAllowPaid').checked,
          include_files: $('chkIncludeFiles').checked,
          use_brain: isBrainEnabled(),
          token_mode: currentTokenMode(),
          max_revisions: Number($('revSelect').value),
          complexity_mode: $('complexitySelect').value,
        },
      });
      state.draft = res.draft;
      state.draftStarted = false;
      renderChatThread();
      renderDraft();
      renderInlinePlanReadyCard();
      saveActiveChatDraft();
      setOfficeSubTab('chat');
      scrollChatToBottom(true);
      toast(
        state.execMode === 'auto'
          ? 'Hızlı plan hazır, görev başlatılıyor…'
          : 'Ekip planı hazır! Cevabı üretmek için "▶ Çalıştır ve Cevabı Gör" tıklayın.',
        'ok',
        4800
      );
      if (state.execMode === 'auto') {
        await startPlan();
      }
    } catch (err) {
      if (!$('goalInput').value.trim()) {
        $('goalInput').value = goal;
        autoSizeGoalInput();
        syncComposerLinkChips();
      }
      toast(err.message, 'err', 5000);
    }
  }

  async function runAIPlan() {
    const goal = $('goalInput').value.trim();
    if (!goal) return toast('Önce görev hedefini yazın.', 'warn');
    if (state.activePlanning) return toast('Yönetici AI zaten bir plan oluşturuyor.', 'warn');
    const mgr = selectedManagerChoice();
    const acc = accountById(mgr.account_id);
    if (!acc) return toast('Seçilen Yönetici hesabı bulunamadı.', 'err');

    let confirmed = true;
    if (acc.is_paid_api) {
      confirmed = await confirmModal(
        'Ücretli API Planlama Onayı',
        `<p>Seçilen Yönetici modeli (<strong>${esc(acc.label)} · <span class="mono">${esc(mgr.model)}</span></strong>) ücretli API üzerinden paralel DAG planı üretecek.</p>
        <p class="muted-sm">Plan hazır olduğunda her ajanı, modeli ve Skill'i başlatmadan önce manuel düzenleyebilirsin.</p>`,
        'Yönetici AI ile Planla',
        'btn-primary'
      );
      if (!confirmed) return;
    }

    $('goalInput').value = '';
    autoSizeGoalInput();
    syncComposerLinkChips();

    const wantAutoLaunch = state.execMode === 'auto';
    const planOp = ops.begin({
      kind: 'plan',
      project: state.project,
      chatId: state.activeChatId || '',
      autoLaunch: wantAutoLaunch,
    });
    state.activePlanning = {
      reqId: planOp.reqId,
      planId: 'pending',
      goal,
      model: mgr.model,
      accountLabel: acc.label,
      effort: mgr.effort || 'default',
      startedAt: Date.now(),
      preview: '',
      stage: 'Yönetici AI bağlanıyor…',
      autoLaunch: wantAutoLaunch,
    };

    try {
      $('btnPlanAI').disabled = true;
      $('aiPlanningBanner').classList.add('hidden');
      setOfficeSubTab('chat');
      renderChatThread();
      scrollChatToBottom(true);
      startPlanningTimer();
      setGlobalStatus(`Yönetici AI (${mgr.model}) planlıyor…`, 'running');
      const res = await api('/api/plan/ai', {
        method: 'POST',
        body: {
          project: state.project,
          chat_id: state.activeChatId || '',
          client_request_id: planOp.reqId,
          skills: state.activeChat?.skills || [],
          goal,
          manager_choice: mgr,
          allow_paid_api: $('chkAllowPaid').checked || Boolean(acc.is_paid_api),
          include_files: $('chkIncludeFiles').checked,
          use_brain: isBrainEnabled(),
          token_mode: currentTokenMode(),
          max_revisions: Number($('revSelect').value),
          complexity_mode: $('complexitySelect').value,
          confirmed: true,
        },
      });
      const pid = res?.plan_id || '';
      const bind = ops.bindServerId('plan', planOp.reqId, pid);
      if (bind.shouldCancelServer && pid) {
        api(`/api/plan/${encodeURIComponent(pid)}/cancel`, { method: 'POST', body: {} }).catch(() => {});
        return;
      }
      if (bind.bound && pid) {
        state.activePlanId = pid;
        if (state.activePlanning && state.activePlanning.reqId === planOp.reqId) {
          state.activePlanning.planId = pid;
        }
        if (wantAutoLaunch) {
          state.pendingAutoLaunchPlanId = pid;
        }
        if (state.sseHadDisconnect) {
          reconcileActivePlan(pid).catch(() => {});
        }
      }
    } catch (err) {
      applyPlanError({ client_request_id: planOp.reqId, error: err.message });
    }
  }

  function syncWindowControlsUI() {
    const wc = $('windowControls');
    if (wc) wc.classList.toggle('hidden', !state.windowFrameless);
    document.body.classList.toggle('is-frameless-desktop', Boolean(state.windowFrameless));
    const maxBtn = $('btnWinMax');
    if (maxBtn) {
      maxBtn.innerHTML = state.windowMaximized
        ? `<svg viewBox="0 0 12 12" fill="none"><rect x="3.4" y="1.6" width="6.8" height="6.8" rx="1" stroke="currentColor" stroke-width="1.15"/><path d="M1.8 4.2v5.2a1 1 0 001 1h5.2" stroke="currentColor" stroke-width="1.15" stroke-linecap="round"/></svg>`
        : `<svg viewBox="0 0 12 12" fill="none"><rect x="2.2" y="2.2" width="7.6" height="7.6" rx="1.2" stroke="currentColor" stroke-width="1.2"/></svg>`;
    }
  }

  function setArchViewMode() {
    state.archViewMode = 'graph';
    if ($('archFlowCanvas')) $('archFlowCanvas').classList.remove('hidden');
    requestAnimationFrame(() => drawArchFlowWires());
  }

  function archFamilyHex(fam, role = '') {
    if (fam === 'gemini') return '#34d399';
    if (fam === 'openai') return '#38bdf8';
    if (fam === 'anthropic') return '#a78bfa';
    if (fam === 'ollama') return '#fbbf24';
    const r = String(role || '').toLowerCase();
    if (r.includes('manager') || r.includes('architect')) return '#34d399';
    if (r.includes('prompt') || r.includes('research') || r.includes('critic')) return '#a78bfa';
    if (r.includes('dev') || r.includes('coder') || r.includes('engineer')) return '#38bdf8';
    if (r.includes('qa') || r.includes('test') || r.includes('security')) return '#fbbf24';
    return '#60a5fa';
  }

  function fmtCompactTokens(n) {
    const num = Number(n || 0);
    if (!Number.isFinite(num) || num <= 0) return '0 tok';
    if (num >= 1000000) return `${(num / 1000000).toFixed(2)}M tok`;
    if (num >= 1000) return `${(num / 1000).toFixed(1)}K tok`;
    return `${Math.round(num)} tok`;
  }

  function fmtCompactDuration(sec) {
    const s = Number(sec || 0);
    if (!Number.isFinite(s) || s <= 0) return '0.0s';
    if (s < 60) return `${s.toFixed(1)}s`;
    const m = Math.floor(s / 60);
    const rem = Math.round(s % 60);
    return `${m}dk ${rem}s`;
  }

  function ensureArchLiveTicker(shouldRun) {
    if (shouldRun && state.officeSubTab === 'team') {
      if (!state.archLiveTickTimer) {
        state.archLiveTickTimer = setInterval(() => {
          if (state.officeSubTab !== 'team') {
            clearInterval(state.archLiveTickTimer);
            state.archLiveTickTimer = null;
            return;
          }
          renderArchFlowGraph();
        }, 1000);
      }
    } else if (state.archLiveTickTimer) {
      clearInterval(state.archLiveTickTimer);
      state.archLiveTickTimer = null;
    }
  }

  function drawArchFlowWires() {
    const stage = $('archFlowCanvas');
    const svg = $('archWiresSvg');
    if (!stage || !svg || stage.classList.contains('hidden')) return;
    const rect = stage.getBoundingClientRect();
    if (!rect.width || !rect.height) return;

    svg.setAttribute('width', String(Math.round(rect.width)));
    svg.setAttribute('height', String(Math.round(rect.height)));
    svg.setAttribute('viewBox', `0 0 ${Math.round(rect.width)} ${Math.round(rect.height)}`);

    const edges = Array.isArray(state.archWireEdges) ? state.archWireEdges : [];
    const defs = `
      <defs>
        <filter id="archWireGlow" x="-30%" y="-30%" width="160%" height="160%">
          <feGaussianBlur stdDeviation="2.6" result="blur"/>
          <feMerge><feMergeNode in="blur"/><feMergeNode in="SourceGraphic"/></feMerge>
        </filter>
        <marker id="archArrowMuted" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M 1 1.5 L 8.5 5 L 1 8.5 z" fill="rgba(148,163,184,0.68)"/>
        </marker>
        <marker id="archArrowActive" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">
          <path d="M 1 1.5 L 8.5 5 L 1 8.5 z" fill="#34d399"/>
        </marker>
        <marker id="archArrowSky" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">
          <path d="M 1 1.5 L 8.5 5 L 1 8.5 z" fill="#38bdf8"/>
        </marker>
      </defs>`;

    const paths = [];
    let rightLane = 0;
    for (const e of edges) {
      const fromEl = stage.querySelector(`[data-arch-node="${CSS.escape(e.from)}"]`);
      const toEl = stage.querySelector(`[data-arch-node="${CSS.escape(e.to)}"]`);
      if (!fromEl || !toEl) continue;
      const fr = fromEl.getBoundingClientRect();
      const tr = toEl.getBoundingClientRect();

      let dStr = '';
      let labelPos = null;
      if (e.side === 'right') {
        // Right-side inter-team dependency loop connecting specialist A -> specialist B
        const x1 = fr.right - rect.left;
        const y1 = fr.top + fr.height / 2 - rect.top;
        const x2 = tr.right - rect.left;
        const y2 = tr.top + tr.height / 2 - rect.top;
        const gutter = 24 + (rightLane % 4) * 14;
        rightLane += 1;
        const cx = Math.max(x1, x2) + gutter;
        dStr = `M ${x1.toFixed(1)} ${y1.toFixed(1)} C ${cx.toFixed(1)} ${y1.toFixed(1)}, ${cx.toFixed(1)} ${y2.toFixed(1)}, ${(x2 + 2).toFixed(1)} ${y2.toFixed(1)}`;
        labelPos = { x: cx - 3, y: (y1 + y2) / 2 };
      } else {
        const x1 = fr.right - rect.left;
        const y1 = fr.top + fr.height / 2 - rect.top;
        const x2 = tr.left - rect.left;
        const y2 = tr.top + tr.height / 2 - rect.top;
        if (x2 < x1 - 30) continue;
        const dx = Math.max(36, Math.abs(x2 - x1) * 0.52);
        dStr = `M ${x1.toFixed(1)} ${y1.toFixed(1)} C ${(x1 + dx).toFixed(1)} ${y1.toFixed(1)}, ${(x2 - dx).toFixed(1)} ${y2.toFixed(1)}, ${(x2 - 2).toFixed(1)} ${y2.toFixed(1)}`;
      }

      const isFlow = Boolean(e.active);
      const isDone = Boolean(e.done);
      const cls = `arch-wire ${e.dashed ? 'is-dashed' : ''} ${e.side === 'right' ? 'is-dep-wire' : ''} ${isFlow ? 'is-flowing' : ''} ${isDone ? 'is-done' : ''}`;
      const marker = isFlow ? 'url(#archArrowActive)' : (e.side === 'right' ? 'url(#archArrowSky)' : 'url(#archArrowMuted)');
      const strokeCol = isFlow ? '#34d399' : (e.color || '#38bdf8');
      paths.push(
        `<path class="${cls}" data-from="${esc(e.from)}" data-to="${esc(e.to)}" d="${dStr}" stroke="${esc(strokeCol)}" marker-end="${marker}" ${isFlow ? 'filter="url(#archWireGlow)"' : ''} />`
      );
      if (isFlow) {
        paths.push(
          `<path class="arch-wire-pulse" data-from="${esc(e.from)}" data-to="${esc(e.to)}" d="${dStr}" stroke="#a7f3d0" />`
        );
      }
      if (labelPos && e.label) {
        paths.push(
          `<g class="arch-wire-tag-g" transform="translate(${labelPos.x.toFixed(1)}, ${labelPos.y.toFixed(1)})">
             <rect x="-24" y="-9" width="48" height="18" rx="9" class="arch-wire-tag-bg ${isFlow ? 'is-flowing' : ''}" />
             <text x="0" y="3.5" text-anchor="middle" class="arch-wire-tag-txt">${esc(e.label)}</text>
           </g>`
        );
      }
    }
    svg.innerHTML = defs + paths.join('');
  }

  function renderArchFlowGraph() {
    const stage = $('archFlowCanvas');
    if (!stage) return;
    const isEn = curLang() === 'en';
    const d = state.draft;
    const nowSec = Date.now() / 1000;
    const brainOn = isBrainEnabled();
    const brainActive = Number(state.brainStats?.active ?? state.brainStats?.total ?? 0);
    const filesCount = (state.files || []).length;
    const accessMode = currentAccessMode();
    const accessText = accessMode === 'full' ? 'Tam Yetki' : accessMode === 'project' ? 'Proje Yetkisi' : 'Korumalı';
    const webOn = Boolean($('chkAllowWeb')?.checked);
    const cmdOn = Boolean($('chkAllowCmd')?.checked);
    const qaRounds = Number($('revSelect')?.value || 1);

    // Match live job telemetry for current project/chat if available
    const activeJob =
      state.currentJob && (!state.project || state.currentJob.project === state.project)
        ? state.currentJob
        : null;
    const jobNodes = Array.isArray(activeJob?.nodes) ? activeJob.nodes : [];
    const jobNodeById = {};
    for (const jn of jobNodes) {
      if (jn?.node_id) jobNodeById[jn.node_id] = jn;
    }

    const nodeElapsed = (jn) => {
      if (!jn) return 0;
      const st = Number(jn.started_at || 0);
      const fn = Number(jn.finished_at || 0);
      if (st > 0 && fn >= st) return Math.max(0.1, fn - st);
      if (st > 0 && jn.state === 'running') return Math.max(0.1, nowSec - st);
      if (jn.usage?.duration_ms) return Number(jn.usage.duration_ms) / 1000;
      return 0;
    };
    const nodeTokens = (jn) => {
      if (!jn || !jn.usage) return 0;
      const u = jn.usage;
      if (Number(u.total_tokens) > 0) return Number(u.total_tokens);
      return Number(u.input_tokens || 0) + Number(u.output_tokens || 0);
    };

    // Resolve Manager model & live telemetry
    const mgrChoice = d?.manager || (() => {
      const mc = selectedManagerChoice();
      const acc = accountById(mc.account_id);
      return {
        temp_id: 'manager',
        name: isEn ? 'Manager AI' : 'Yönetici AI',
        role: 'Manager',
        account_id: mc.account_id,
        account_label: acc?.label || mc.account_id || 'Model',
        model: mc.model || 'default',
        effort: mc.effort || 'default',
        skills: state.activeChat?.skills || [],
      };
    })();
    const mgrAcc = accountById(mgrChoice.account_id);
    const mgrFam = inferModelFamily(mgrChoice.model, mgrAcc?.family || 'mock');
    const mgrHex = archFamilyHex(mgrFam, 'Manager');
    const mgrShortModel = prettyModelName(stripTierSuffix(mgrChoice.model || '').base || mgrChoice.model || 'Model');

    const finalJobNode = jobNodes.find((n) => n.kind === 'final' || n.node_id === 'final' || n.role === 'Manager');
    const chatStreamObj = state.activeChatId ? (state.directChatStreaming[state.activeChatId] || state.agentStreaming[state.activeChatId]) : null;
    const mgrPlanning = Boolean(state.activePlanning);
    const mgrRunning = Boolean(mgrPlanning || chatStreamObj || (finalJobNode && finalJobNode.state === 'running'));
    const mgrDone = Boolean(!mgrRunning && finalJobNode && finalJobNode.state === 'completed');

    let mgrTokens = nodeTokens(finalJobNode);
    let mgrSec = nodeElapsed(finalJobNode);
    if (!mgrTokens && state.activeChat?.messages?.length) {
      for (const msg of state.activeChat.messages) {
        if (msg.role === 'assistant' && msg.usage) {
          mgrTokens += Number(msg.usage.total_tokens || (Number(msg.usage.input_tokens || 0) + Number(msg.usage.output_tokens || 0)));
          if (msg.usage.duration_ms) mgrSec += Number(msg.usage.duration_ms) / 1000;
        }
      }
    }
    if (mgrPlanning && state.activePlanning?.startedAt) {
      mgrSec = Math.max(mgrSec, (Date.now() - state.activePlanning.startedAt) / 1000);
    }

    if ($('btnArchRunQuick')) {
      $('btnArchRunQuick').classList.toggle('hidden', !d);
      $('btnArchRunQuick').onclick = startPlan;
    }

    const mgrStatusDot = mgrPlanning
      ? `<span class="arch-mini-stat is-running" title="${isEn ? 'Planning…' : 'Planlıyor…'}"><i class="arch-pulse-dot"></i></span>`
      : mgrRunning
        ? `<span class="arch-mini-stat is-running" title="${isEn ? 'Running' : 'Çalışıyor'}"><i class="arch-pulse-dot"></i></span>`
        : mgrDone
          ? `<span class="arch-mini-stat is-done" title="${isEn ? 'Completed' : 'Tamamlandı'}">✓</span>`
          : '';
    const mgrJobSub = d?.goal
      ? `${d.goal.slice(0, 44)}${d.goal.length > 44 ? '…' : ''}`
      : (isEn ? 'Orchestrator · Manager' : 'Yönetici · Koordinatör');

    // Build Center Sub-Teams (ultra-compact 2-line nodes stacked vertically) + Edges
    const edges = [];
    let anyRunning = mgrRunning;
    const members = Array.isArray(d?.members) ? d.members : [];
    const tasks = Array.isArray(d?.tasks) ? d.tasks : [];

    // Map taskId -> memberId for right-side inter-team dependency arrows
    const taskOwnerMap = {};
    for (const tk of tasks) {
      if (tk.id && tk.member_id) taskOwnerMap[tk.id] = tk.member_id;
    }

    const specialistCardsHtml = members.length
      ? members
          .map((m) => {
            const acc = accountById(m.account_id);
            const fam = inferModelFamily(m.model, acc?.family || 'mock');
            const hex = archFamilyHex(fam, m.role);
            const roleTitle = state.bootstrap?.role_titles?.[m.role] || m.role;
            const shortModel = prettyModelName(stripTierSuffix(m.model || '').base || m.model || 'Model');
            const mTasks = tasks.filter((tk) => tk.member_id === m.temp_id);
            const nid = `mem-${m.temp_id}`;

            let mRunning = false;
            let mFailed = false;
            let mCompletedCount = 0;
            let mTok = 0;
            let mSec = 0;
            for (const tk of mTasks) {
              const jn = jobNodeById[tk.id];
              if (!jn) continue;
              if (jn.state === 'running') mRunning = true;
              if (jn.state === 'failed') mFailed = true;
              if (jn.state === 'completed') mCompletedCount += 1;
              mTok += nodeTokens(jn);
              mSec += nodeElapsed(jn);
            }
            const mDone = mTasks.length > 0 && mCompletedCount === mTasks.length && !mRunning && !mFailed;
            if (mRunning) anyRunning = true;

            // Arrow: Manager (left) -> Specialist (center)
            edges.push({
              from: 'mgr',
              to: nid,
              side: 'lr',
              color: hex,
              active: mRunning || (mgrRunning && mTasks.some((t) => !(t.depends_on || []).length)),
              done: mDone,
            });

            const mStatMini = mRunning
              ? `<span class="arch-mini-stat is-running" title="${isEn ? 'Working…' : 'Çalışıyor…'}"><i class="arch-pulse-dot"></i></span>`
              : mFailed
                ? `<span class="arch-mini-stat is-err" title="${isEn ? 'Error' : 'Hata'}">✕</span>`
                : mDone
                  ? `<span class="arch-mini-stat is-done" title="${isEn ? 'Done' : 'Tamamlandı'}">✓</span>`
                  : '';

            const firstTask = mTasks[0];
            const jobSummary = firstTask
              ? `${firstTask.id} · ${firstTask.task}${mTasks.length > 1 ? ` (+${mTasks.length - 1})` : ''}`
              : (m.name || roleTitle);

            return `
              <div class="arch-node arch-compact-card ${mRunning ? 'is-running' : ''} ${mDone ? 'is-done' : ''} ${mFailed ? 'is-err' : ''}" data-arch-node="${esc(nid)}" data-arch-role="specialist" data-member-id="${esc(m.temp_id)}" data-inspect-kind="specialist" data-inspect-id="${esc(m.temp_id)}" style="--node-hex:${hex};" title="${esc(`${m.name} (${roleTitle}) — ${isEn ? 'Click for details & config' : 'Detaylar ve ayarlar için tıkla'}`)}">
                <span class="arch-port port-l"></span>
                <div class="arch-c-top">
                  <span class="arch-dot" style="background:${hex};"></span>
                  <strong class="arch-c-model">${esc(shortModel)}</strong>
                  <span class="arch-effort-pill">${esc(effortLabel(m.effort))}</span>
                  <span class="arch-c-role">${esc(roleTitle)}</span>
                  ${m.locked ? '<span class="arch-c-lock" title="Kilitli">🔒</span>' : ''}
                  ${mStatMini}
                  <button type="button" class="arch-micro-btn is-del arch-c-del" data-arch-del="${esc(m.temp_id)}" title="${isEn ? 'Remove specialist' : 'Uzmanı kaldır'}">✕</button>
                </div>
                <div class="arch-c-bot">
                  <span class="arch-c-job">${esc(jobSummary)}</span>
                  <span class="arch-c-telem">${fmtCompactTokens(mTok)} · ${fmtCompactDuration(mSec)}</span>
                </div>
                <span class="arch-port port-r"></span>
              </div>`;
          })
          .join('')
      : `
        <div class="arch-node arch-compact-empty" data-arch-node="spec-empty" style="--node-hex:#60a5fa;">
          <span class="arch-port port-l"></span>
          <span class="arch-c-empty-lbl">${isEn ? 'No sub-team yet' : 'Henüz alt ekip yok'}</span>
          <div class="arch-c-empty-btns">
            <button type="button" class="btn btn-xs btn-primary" id="_archAddSpecEmpty">+ ${isEn ? 'Add' : 'Uzman'}</button>
            <button type="button" class="btn btn-xs btn-secondary" id="_archQuickPlanBtn">⚡ ${isEn ? 'Quick' : 'Hızlı Plan'}</button>
            <button type="button" class="btn btn-xs btn-ghost" id="_archAiPlanBtn">✦ ${isEn ? 'AI Plan' : 'AI Planla'}</button>
          </div>
        </div>`;

    if (!members.length) {
      edges.push({ from: 'mgr', to: 'spec-empty', side: 'lr', color: mgrHex, dashed: true, active: mgrPlanning });
    } else {
      const depPairs = new Map();
      for (const tk of tasks) {
        const toMem = tk.member_id;
        if (!toMem) continue;
        for (const depId of (tk.depends_on || [])) {
          const fromMem = taskOwnerMap[depId];
          if (!fromMem || fromMem === toMem) continue;
          const key = `${fromMem}=>${toMem}`;
          const prev = depPairs.get(key);
          const fromJn = jobNodeById[depId];
          const toJn = jobNodeById[tk.id];
          const handoffActive = Boolean((fromJn?.state === 'running') || (fromJn?.state === 'completed' && toJn?.state === 'running'));
          const handoffDone = Boolean(fromJn?.state === 'completed' && toJn?.state === 'completed');
          if (!prev) {
            depPairs.set(key, {
              from: `mem-${fromMem}`,
              to: `mem-${toMem}`,
              side: 'right',
              color: '#38bdf8',
              label: `${depId}→${tk.id}`,
              active: handoffActive,
              done: handoffDone,
            });
          } else {
            prev.active = prev.active || handoffActive;
            prev.done = prev.done && handoffDone;
          }
        }
      }
      for (const depEdge of depPairs.values()) {
        edges.push(depEdge);
      }
    }

    // Detached Far-Right Advisor (Danışman AI) model & telemetry
    const obsRaw = $('observerModelSelect')?.value || '';
    const [obsAccId, obsModId, obsEff] = obsRaw.split('::');
    const obsAcc = accountById(obsAccId);
    const obsFam = inferModelFamily(obsModId || '', obsAcc?.family || 'mock');
    const obsHex = archFamilyHex(obsFam, 'Observer');
    const obsShortModel = prettyModelName(stripTierSuffix(obsModId || '').base || obsModId || (obsAcc?.default_model || 'Danışman'));
    const obsRunning = Boolean(state.observerStreamingId);
    if (obsRunning) anyRunning = true;
    let obsTok = 0;
    let obsSec = 0;
    for (const om of (state.observerMessages || [])) {
      if (om.role === 'assistant' && om.usage) {
        obsTok += Number(om.usage.total_tokens || (Number(om.usage.input_tokens || 0) + Number(om.usage.output_tokens || 0)));
        if (om.usage.duration_ms) obsSec += Number(om.usage.duration_ms) / 1000;
      }
    }
    if (obsRunning && state.observerStartedAt) {
      obsSec = Math.max(0.1, (Date.now() - state.observerStartedAt) / 1000);
    }

    state.archWireEdges = edges;
    stage.innerHTML = `
      <svg id="archWiresSvg" class="arch-wires-svg" aria-hidden="true"></svg>
      <div class="arch-layout-v2">
        <!-- ZONE 1: LEFT MANAGER AI (COMPACT) -->
        <div class="arch-zone arch-zone-mgr">
          <div class="arch-col-label">${isEn ? 'MANAGER' : 'YÖNETİCİ AI'}</div>
          <div class="arch-node arch-compact-card is-mgr ${mgrRunning ? 'is-running' : ''} ${mgrDone ? 'is-done' : ''}" data-arch-node="mgr" data-arch-role="manager" data-inspect-kind="manager" style="--node-hex:${mgrHex};" title="${isEn ? 'Click for Manager details & model config' : 'Yönetici detayları, erişimler ve model ayarı için tıkla'}">
            <div class="arch-c-top">
              <span class="arch-dot" style="background:${mgrHex};"></span>
              <strong class="arch-c-model">${esc(mgrShortModel)}</strong>
              <span class="arch-effort-pill">${esc(effortLabel(mgrChoice.effort))}</span>
              ${mgrStatusDot}
            </div>
            <div class="arch-c-bot">
              <span class="arch-c-job">👑 ${esc(mgrJobSub)}</span>
              <span class="arch-c-telem">${fmtCompactTokens(mgrTokens)} · ${fmtCompactDuration(mgrSec)}</span>
            </div>
            <span class="arch-port port-r"></span>
          </div>
        </div>

        <!-- ZONE 2: CENTER SUB-TEAMS STACK (COMPACT + RIGHT HANDOFF ARROWS) -->
        <div class="arch-zone arch-zone-team">
          <div class="arch-col-label">
            <span>${isEn ? 'SUB-TEAMS' : 'ALT EKİPLER'}</span>
            <span class="arch-col-sub">${members.length} ${isEn ? 'models' : 'model'} · ${tasks.length} ${isEn ? 'tasks' : 'görev'}</span>
          </div>
          <div class="arch-spec-stack">
            ${specialistCardsHtml}
          </div>
        </div>

        <!-- DETACHED SEPARATOR -->
        <div class="arch-advisor-divider" aria-hidden="true"></div>

        <!-- ZONE 3: DETACHED FAR-RIGHT INDEPENDENT ADVISOR (COMPACT) -->
        <div class="arch-zone arch-zone-advisor">
          <div class="arch-col-label arch-adv-col-label">
            <span>${isEn ? 'ADVISOR' : 'DANIŞMAN'}</span>
            <span class="arch-adv-pill">${isEn ? 'EXTERNAL' : 'SİSTEM DIŞI'}</span>
          </div>
          <div class="arch-node arch-compact-card is-advisor ${obsRunning ? 'is-running' : ''}" data-arch-node="advisor" data-arch-role="advisor" data-inspect-kind="advisor" style="--node-hex:${obsHex};" title="${isEn ? 'Click for Advisor details & model config' : 'Danışman detayları ve model ayarı için tıkla'}">
            <div class="arch-c-top">
              <span class="arch-dot" style="background:${obsHex};"></span>
              <strong class="arch-c-model">${esc(obsShortModel)}</strong>
              <span class="arch-effort-pill">${esc(effortLabel(obsEff || 'medium'))}</span>
              ${obsRunning ? `<span class="arch-mini-stat is-running"><i class="arch-pulse-dot"></i></span>` : ''}
            </div>
            <div class="arch-c-bot">
              <span class="arch-c-job">👁 ${isEn ? 'Read-only Advisor' : 'Salt-Okunur Gözlemci'}</span>
              <span class="arch-c-telem">${fmtCompactTokens(obsTok)} · ${fmtCompactDuration(obsSec)}</span>
            </div>
          </div>
        </div>
      </div>
      <div class="arch-legend">
        <span><i style="background:#34d399;"></i>${isEn ? 'Running' : 'Çalışıyor'}</span>
        <span><i style="background:#38bdf8;"></i>${isEn ? 'Right Arrows: Handoff' : 'Sağ Oklar: Görev Geçişi'}</span>
        <span class="arch-legend-sep">·</span>
        <span>${isEn ? 'Click any card to inspect details, access & tasks' : 'Detaylar, erişimler ve görev ayarı için herhangi bir karta tıkla'}</span>
      </div>`;

    // Rich Click-to-Inspect Detail Drawer for Manager, Specialists, and Detached Advisor
    const openArchNodeInspector = (kind, memberId = '') => {
      if (kind === 'manager') {
        const mgrAccessList = [
          `📁 ${state.project || 'Global'}${state.activeProjectFolder ? ` (${state.activeProjectFolder})` : ` (${filesCount} dosya)`}`,
          brainOn ? `◈ 2. Beyin (${brainActive} aktif not)` : '◈ 2. Beyin (Kapalı)',
          `🛡 ${accessText}`,
          webOn ? '🌐 Web Erişimi Açık' : '🌐 Web Kapalı',
          cmdOn ? '⚙ Komut İzni Açık' : '⚙ Komut Kapalı',
        ];
        openDrawer(
          `👑 ${mgrChoice.name || 'Yönetici AI'}`,
          `${mgrShortModel} · ${effortLabel(mgrChoice.effort)} · ${mgrAcc?.label || mgrChoice.account_label || 'Yönetici'}`,
          `
            <div class="arch-insp-section">
              <div class="arch-insp-label">${isEn ? 'MODEL & ACCOUNT' : 'MODEL & HESAP'}</div>
              <div class="arch-insp-kv"><span>Model</span><strong>${esc(mgrShortModel)} (${esc(effortLabel(mgrChoice.effort))})</strong></div>
              <div class="arch-insp-kv"><span>Hesap</span><strong>${esc(mgrAcc?.label || mgrChoice.account_label || '—')}</strong></div>
              <div class="arch-insp-kv"><span>Tüketim</span><strong>${fmtCompactTokens(mgrTokens)} · ${fmtCompactDuration(mgrSec)}</strong></div>
              <div class="arch-insp-kv"><span>QA Turu</span><strong>×${qaRounds}</strong></div>
            </div>
            <div class="arch-insp-section">
              <div class="arch-insp-label">${isEn ? 'ACCESS SCOPE' : 'ERİŞİM KAPSAMI'}</div>
              <div class="arch-access-row">${mgrAccessList.map((x) => `<span class="arch-acc-chip">${esc(x)}</span>`).join('')}</div>
            </div>
            ${d?.goal ? `<div class="arch-insp-section"><div class="arch-insp-label">${isEn ? 'MISSION GOAL' : 'GÖREV HEDEFİ'}</div><div class="arch-goal-box">${esc(d.goal)}</div></div>` : ''}
            ${d?.rationale ? `<div class="arch-insp-section"><div class="arch-insp-label">${isEn ? 'PLAN RATIONALE' : 'PLAN MANTIĞI'}</div><div class="arch-goal-box">${esc(d.rationale)}</div></div>` : ''}
          `,
          `
            <button type="button" class="btn btn-secondary" id="_inspMgrEdit">⚙ Model Ayarla</button>
            ${d ? `<button type="button" class="btn btn-primary" id="_inspMgrRun">▶ Ekibi Başlat</button>` : `<button type="button" class="btn btn-primary" id="_inspMgrPlan">✦ AI Planla</button>`}
          `
        );
        if ($('_inspMgrEdit')) {
          $('_inspMgrEdit').onclick = (ev) => {
            if (state.draft?.manager?.temp_id) {
              openEditMemberDrawer(state.draft.manager.temp_id);
            } else {
              closeDrawer();
              openModelPicker('manager', $('managerPickerBtn') || ev.currentTarget);
            }
          };
        }
        if ($('_inspMgrRun')) $('_inspMgrRun').onclick = () => { closeDrawer(); startPlan(); };
        if ($('_inspMgrPlan')) $('_inspMgrPlan').onclick = () => { closeDrawer(); $('btnPlanAI')?.click(); };
        return;
      }

      if (kind === 'advisor') {
        openDrawer(
          `👁 ${isEn ? 'Independent Advisor AI' : 'Bağımsız Danışman AI'}`,
          `${obsShortModel} · ${effortLabel(obsEff || 'medium')} · ${isEn ? 'Outside Pipeline' : 'Sistem Dışı'}`,
          `
            <div class="arch-insp-section">
              <div class="arch-insp-label">${isEn ? 'MODEL & STATUS' : 'MODEL & DURUM'}</div>
              <div class="arch-insp-kv"><span>Model</span><strong>${esc(obsShortModel)} (${esc(effortLabel(obsEff || 'medium'))})</strong></div>
              <div class="arch-insp-kv"><span>Hesap</span><strong>${esc(obsAcc?.label || obsAccId || '—')}</strong></div>
              <div class="arch-insp-kv"><span>Durum</span><strong>${obsRunning ? '⚡ Yanıtlıyor…' : '● Hazır (Sistem Dışı)'}</strong></div>
              <div class="arch-insp-kv"><span>Tüketim</span><strong>${fmtCompactTokens(obsTok)} · ${fmtCompactDuration(obsSec)} · ${(state.observerMessages || []).length} mesaj</strong></div>
            </div>
            <div class="arch-insp-section">
              <div class="arch-insp-label">${isEn ? 'ACCESS SCOPE' : 'ERİŞİM KAPSAMI'}</div>
              <div class="arch-access-row">
                <span class="arch-acc-chip">👁 Salt-Okunur İzleme</span>
                <span class="arch-acc-chip is-violet">◈ 2. Beyin</span>
                <span class="arch-acc-chip">📁 Proje &amp; Akış Özeti</span>
              </div>
              <div class="arch-goal-box" style="margin-top:8px;">Ana görev akışının tamamen dışında çalışır; çalışan alt ekipleri bölmeden soru sorabilir, mimariyi ve çıktıları denetletebilirsin.</div>
            </div>
          `,
          `
            <button type="button" class="btn btn-secondary" id="_inspAdvEdit">⚙ Model Değiştir</button>
            <button type="button" class="btn btn-primary" id="_inspAdvOpen">Danışmanı Aç →</button>
          `
        );
        if ($('_inspAdvEdit')) {
          $('_inspAdvEdit').onclick = () => {
            closeDrawer();
            $('observerPane').classList.remove('hidden');
            $('btnToggleObserver')?.classList.add('active');
            state.userToggledObserver = true;
            setTimeout(() => openModelPicker('observer', $('observerPickerBtn') || $('observerPane')), 40);
          };
        }
        if ($('_inspAdvOpen')) {
          $('_inspAdvOpen').onclick = () => {
            closeDrawer();
            $('observerPane').classList.remove('hidden');
            $('btnToggleObserver')?.classList.add('active');
            state.userToggledObserver = true;
            $('observerInput')?.focus();
          };
        }
        return;
      }

      if (kind === 'specialist') {
        const mem = members.find((x) => x.temp_id === memberId);
        if (!mem) return;
        const mAcc = accountById(mem.account_id);
        const mRole = state.bootstrap?.role_titles?.[mem.role] || mem.role;
        const mMod = prettyModelName(stripTierSuffix(mem.model || '').base || mem.model || 'Model');
        const mTasks = tasks.filter((tk) => tk.member_id === mem.temp_id);
        let mTok = 0;
        let mIn = 0;
        let mOut = 0;
        let mSec = 0;
        for (const tk of mTasks) {
          const jn = jobNodeById[tk.id];
          if (!jn) continue;
          mTok += nodeTokens(jn);
          mIn += Number(jn.usage?.input_tokens || 0);
          mOut += Number(jn.usage?.output_tokens || 0);
          mSec += nodeElapsed(jn);
        }
        const roleLow = String(mem.role || '').toLowerCase();
        const accessTags = [
          `📁 ${state.project || 'Proje'}`,
          brainOn ? '◈ 2. Beyin' : '',
          (roleLow.includes('dev') || roleLow.includes('qa') || roleLow.includes('sec')) && cmdOn ? '⚙ Komut İzni' : '',
          (roleLow.includes('research') || webOn) ? '🌐 Web Okuma' : '',
        ].filter(Boolean);
        const skillTags = (mem.skills || []).map((s) => `<span class="arch-acc-chip is-violet">✦ ${esc(s)}</span>`).join('') || '<span class="muted-sm">Özel skill atanmadı</span>';
        const tasksHtml = mTasks.length
          ? mTasks
              .map((tk) => {
                const jn = jobNodeById[tk.id];
                const tState = jn?.state || 'idle';
                const tTok = nodeTokens(jn);
                const tSec = nodeElapsed(jn);
                const deps = (tk.depends_on || []).length ? `<span class="arch-dep-pill">← ${esc(tk.depends_on.join(', '))}</span>` : '<span class="arch-acc-chip">Paralel</span>';
                return `
                  <div class="arch-insp-task-card">
                    <div class="arch-insp-task-head">
                      <span class="mono" style="font-weight:700;color:#7dd3fc;">${esc(tk.id)}</span>
                      ${deps}
                      <span class="arch-task-telem" style="margin-left:auto;">${fmtCompactTokens(tTok)} · ${fmtCompactDuration(tSec)}</span>
                      <button type="button" class="arch-micro-btn" data-insp-edit-task="${esc(tk.id)}" title="Görevi Düzenle">✎</button>
                      <button type="button" class="arch-micro-btn is-del" data-insp-del-task="${esc(tk.id)}" title="Görevi Kaldır">✕</button>
                    </div>
                    <div class="arch-insp-task-body">${esc(tk.task)}</div>
                    ${jn?.answer ? `<div class="arch-insp-task-ans">${esc(jn.answer.slice(0, 260))}${jn.answer.length > 260 ? '…' : ''}</div>` : ''}
                    <div class="muted-sm" style="font-size:10.5px;">Durum: ${esc(tState)}</div>
                  </div>`;
              })
              .join('')
          : '<div class="muted-sm">Bu uzmana atanmış görev yok.</div>';

        openDrawer(
          `${mem.name} · ${mRole}`,
          `${mMod} · ${effortLabel(mem.effort)} · ${mAcc?.label || mem.account_label || mem.account_id}`,
          `
            <div class="arch-insp-section">
              <div class="arch-insp-label">MODEL &amp; TÜKETİM</div>
              <div class="arch-insp-kv"><span>Model</span><strong>${esc(mMod)} (${esc(effortLabel(mem.effort))})</strong></div>
              <div class="arch-insp-kv"><span>Hesap</span><strong>${esc(mAcc?.label || mem.account_label || mem.account_id)}</strong></div>
              <div class="arch-insp-kv"><span>Token</span><strong>${fmtCompactTokens(mTok)}${mIn || mOut ? ` (G:${fmtCompactTokens(mIn)} · Ç:${fmtCompactTokens(mOut)})` : ''}</strong></div>
              <div class="arch-insp-kv"><span>Süre</span><strong>${fmtCompactDuration(mSec)}</strong></div>
            </div>
            <div class="arch-insp-section">
              <div class="arch-insp-label">ERİŞİMLER &amp; SKILL'LER</div>
              <div class="arch-access-row">${accessTags.map((x) => `<span class="arch-acc-chip">${esc(x)}</span>`).join('')}</div>
              <div class="arch-access-row" style="margin-top:6px;">${skillTags}</div>
            </div>
            <div class="arch-insp-section">
              <div class="arch-insp-label" style="display:flex;justify-content:space-between;align-items:center;">
                <span>ATANAN GÖREVLER (${mTasks.length})</span>
                <button type="button" class="btn btn-xs btn-secondary" id="_inspAddTask">+ Görev Ekle</button>
              </div>
              <div class="arch-insp-tasks">${tasksHtml}</div>
            </div>
          `,
          `
            <button type="button" class="btn btn-danger" id="_inspDelSpec" style="margin-right:auto;">Uzmanı Kaldır</button>
            <button type="button" class="btn btn-primary" id="_inspEditSpec">⚙ Model &amp; Skill Düzenle</button>
          `
        );
        if ($('_inspEditSpec')) $('_inspEditSpec').onclick = () => openEditMemberDrawer(mem.temp_id);
        if ($('_inspAddTask')) $('_inspAddTask').onclick = () => addDraftTask(mem.temp_id);
        if ($('_inspDelSpec')) {
          $('_inspDelSpec').onclick = async () => {
            closeDrawer();
            await removeDraftMember(mem.temp_id);
          };
        }
        document.querySelectorAll('[data-insp-edit-task]').forEach((b) => {
          b.onclick = () => openEditTaskDrawer(b.dataset.inspEditTask);
        });
        document.querySelectorAll('[data-insp-del-task]').forEach((b) => {
          b.onclick = async () => {
            await removeDraftTask(b.dataset.inspDelTask);
            openArchNodeInspector('specialist', mem.temp_id);
          };
        });
      }
    };

    // Bind inline actions & click-to-inspect inside compact canvas
    if ($('_archQuickPlanBtn')) $('_archQuickPlanBtn').onclick = () => $('btnPlanLocal')?.click();
    if ($('_archAiPlanBtn')) $('_archAiPlanBtn').onclick = () => $('btnPlanAI')?.click();
    if ($('_archAddSpecEmpty')) $('_archAddSpecEmpty').onclick = addDraftMember;

    stage.querySelectorAll('[data-arch-del]').forEach((b) => {
      b.onclick = (ev) => {
        ev.stopPropagation();
        removeDraftMember(b.dataset.archDel);
      };
    });
    stage.querySelectorAll('[data-inspect-kind]').forEach((card) => {
      card.onclick = (ev) => {
        if (ev.target.closest('button')) return;
        openArchNodeInspector(card.dataset.inspectKind, card.dataset.inspectId || '');
      };
    });

    // Interactive hover path highlighting
    stage.querySelectorAll('.arch-node[data-arch-node]').forEach((nodeEl) => {
      nodeEl.onmouseenter = () => {
        const id = nodeEl.dataset.archNode;
        stage.classList.add('has-hover');
        stage.querySelectorAll('.arch-wire').forEach((w) => {
          const hit = w.dataset.from === id || w.dataset.to === id;
          w.classList.toggle('is-hi', hit);
        });
      };
      nodeEl.onmouseleave = () => {
        stage.classList.remove('has-hover');
        stage.querySelectorAll('.arch-wire.is-hi').forEach((w) => w.classList.remove('is-hi'));
      };
    });

    ensureArchLiveTicker(anyRunning);
    requestAnimationFrame(() => drawArchFlowWires());
  }

  function renderDraft() {
    const d = state.draft;
    if (!d) {
      if ($('planSourceBadge')) {
        $('planSourceBadge').className = 'pill pill-muted';
        $('planSourceBadge').textContent = curLang() === 'en' ? 'Live Architecture' : 'Canlı Mimari';
      }
      if ($('planComplexityBadge')) $('planComplexityBadge').classList.add('hidden');
      if ($('planRationale')) $('planRationale').classList.add('hidden');
      renderArchFlowGraph();
      return;
    }

    const srcMap = {
      manager_ai: ['Yönetici AI Planı', 'pill-emerald'],
      manual: ['Manuel Düzenlendi', 'pill-sky'],
      deterministic: ['Yerel Akıllı Plan', 'pill-violet'],
    };
    const [srcText, srcCls] = srcMap[d.source] || ['Plan Hazır', 'pill-muted'];
    if ($('planSourceBadge')) {
      $('planSourceBadge').className = `pill ${srcCls}`;
      $('planSourceBadge').textContent = `${srcText} · ${d.members.length + 1} Model · ${d.tasks.length} Görev`;
    }

    if ($('planComplexityBadge')) {
      if (d.complexity?.label) {
        const cTone = d.complexity.level === 'critical' || d.complexity.level === 'complex'
          ? 'pill-amber'
          : d.complexity.level === 'trivial' || d.complexity.level === 'simple'
          ? 'pill-emerald'
          : 'pill-sky';
        $('planComplexityBadge').className = `pill ${cTone}`;
        $('planComplexityBadge').textContent = `Zorluk: ${d.complexity.label} (${d.complexity.target_effort || 'auto'})`;
        $('planComplexityBadge').classList.remove('hidden');
      } else {
        $('planComplexityBadge').classList.add('hidden');
      }
    }

    if ($('planRationale')) $('planRationale').classList.add('hidden');
    renderArchFlowGraph();
  }

  function renderDagWaveBoard() {
    renderArchFlowGraph();
  }

  async function removeDraftTask(taskId) {
    const d = state.draft;
    if (!d || !taskId) return;
    d.tasks = (d.tasks || []).filter((t) => t.id !== taskId);
    for (const t of d.tasks) {
      t.depends_on = (t.depends_on || []).filter((dep) => dep !== taskId);
    }
    d.source = 'manual';
    if (d.tasks.length) {
      await revalidateDraftWaves();
    } else {
      saveActiveChatDraft();
    }
    renderDraft();
    toast(`Görev (${taskId}) kaldırıldı.`, 'ok', 2000);
  }

  async function ensureDraftExists() {
    if (!state.draft) {
      const goal = $('goalInput').value.trim() || 'Manuel çoklu-model ekip planı';
      if (!$('goalInput').value.trim()) $('goalInput').value = goal;
      const res = await api('/api/plan/local', {
        method: 'POST',
        body: {
          project: state.project,
          chat_id: state.activeChatId || '',
          skills: state.activeChat?.skills || [],
          goal,
          manager_choice: selectedManagerChoice(),
          allow_paid_api: $('chkAllowPaid').checked,
          max_revisions: Number($('revSelect').value),
        },
      });
      state.draft = res.draft;
    }
    return state.draft;
  }

  async function addDraftMember() {
    try {
      const d = await ensureDraftExists();
      const accs = state.bootstrap?.accounts || [];
      const acc = accs[0] || { id: 'mock-local', label: 'Mock', default_model: 'mock-coder' };
      const tid = `m${d.members.length + 1}_${Date.now() % 1000}`;
      d.members.push({
        temp_id: tid,
        employee_id: null,
        name: `Uzman ${d.members.length + 1}`,
        role: 'Developer',
        department: 'Mühendislik',
        account_id: acc.id,
        account_label: acc.label,
        model: acc.default_model || 'default',
        effort: 'medium',
        skills: [],
        locked: false,
        rationale: 'Manuel eklendi',
      });
      d.source = 'manual';
      renderDraft();
      openEditMemberDrawer(tid);
    } catch (err) {
      toast(err.message, 'err');
    }
  }

  function toggleMemberLock(tempId) {
    const d = state.draft;
    if (!d) return;
    const m = d.manager.temp_id === tempId ? d.manager : d.members.find((x) => x.temp_id === tempId);
    if (!m) return;
    m.locked = !m.locked;
    renderDraft();
  }

  async function removeDraftMember(tempId) {
    const d = state.draft;
    if (!d || d.manager.temp_id === tempId) return;
    d.members = d.members.filter((m) => m.temp_id !== tempId);
    const removedTaskIds = new Set(d.tasks.filter((t) => t.member_id === tempId).map((t) => t.id));
    d.tasks = d.tasks.filter((t) => t.member_id !== tempId);
    for (const t of d.tasks) {
      t.depends_on = (t.depends_on || []).filter((dep) => !removedTaskIds.has(dep));
    }
    d.source = 'manual';
    await revalidateDraftWaves();
    renderDraft();
  }

  function openEditMemberDrawer(tempId) {
    const d = state.draft;
    if (!d) return;
    const isMgr = d.manager.temp_id === tempId;
    const m = isMgr ? d.manager : d.members.find((x) => x.temp_id === tempId);
    if (!m) return;
    if (m.locked) return toast('Bu çalışan kilitli. Önce kart üzerindeki kilit simgesiyle kilidi açın.', 'warn');

    const accounts = state.bootstrap?.accounts || [];
    const roles = state.bootstrap?.roles || ['Developer', 'Researcher', 'QA', 'Critic', 'UX', 'Prompt Architect'];
    const efforts = state.bootstrap?.efforts || ['default', 'low', 'medium', 'high', 'xhigh'];
    const skills = state.bootstrap?.approved_skills || [];

    const accOpts = accounts
      .map((a) => `<option value="${esc(a.id)}" ${a.id === m.account_id ? 'selected' : ''}>${esc(a.label)} [${esc(a.kind_short)}]</option>`)
      .join('');
    const roleOpts = roles
      .map((r) => `<option value="${esc(r)}" ${r === m.role ? 'selected' : ''}>${esc(r)} (${esc(state.bootstrap?.role_titles?.[r] || r)})</option>`)
      .join('');
    const effOpts = efforts
      .map((ef) => `<option value="${esc(ef)}" ${ef === m.effort ? 'selected' : ''}>${esc(ef)}</option>`)
      .join('');
    const skillsHtml = skills.length
      ? skills
          .map(
            (s) => `
            <label class="skill-check-item">
              <input type="checkbox" class="ed-skill-cb" value="${esc(s.name)}" ${(m.skills || []).includes(s.name) ? 'checked' : ''} />
              <span class="mono">${esc(s.name)}</span>
            </label>`
          )
          .join('')
      : '<span class="muted-sm">Onaylı Skill yok. "Örnek Skill\'leri Yükle" ile 15 hazır Skill eklenebilir.</span>';

    openDrawer(
      `Çalışan Düzenle · ${m.name}`,
      isMgr ? 'Yönetici Modeli ve Skill Ayarları' : 'Manuel Sağlayıcı, Model, Efor ve Skill Ataması',
      `
        <div class="form-field">
          <label>Çalışan Adı</label>
          <input id="edMemName" class="input-dark" value="${esc(m.name)}" />
        </div>
        ${isMgr ? '' : `<div class="form-field"><label>Rol</label><select id="edMemRole" class="select-dark">${roleOpts}</select></div>`}
        <div class="form-field">
          <label>Sağlayıcı Hesabı</label>
          <select id="edMemAcc" class="select-dark">${accOpts}</select>
        </div>
        <div class="form-row-2">
          <div class="form-field">
            <label>Model</label>
            <select id="edMemModel" class="select-dark"></select>
          </div>
          <div class="form-field">
            <label>Düşünme / Efor</label>
            <select id="edMemEffort" class="select-dark">${effOpts}</select>
          </div>
        </div>
        <div class="form-field">
          <label>Özel Model Kimliği (isteğe bağlı, boş bırakırsan yukarıdaki seçilir)</label>
          <input id="edMemCustomModel" class="input-dark mono" placeholder="Örn: gemini-4-neon-xhigh" />
        </div>
        <div class="form-field">
          <label>Atanacak Onaylı Skill'ler (Sınırsız)</label>
          <div class="skill-picker-grid">${skillsHtml}</div>
        </div>
      `,
      `
        <button class="btn btn-ghost" id="btnCancelEdMem">Vazgeç</button>
        <button class="btn btn-primary" id="btnSaveEdMem">Değişiklikleri Kaydet</button>
      `
    );

    const populateModels = () => {
      const aid = $('edMemAcc').value;
      const pool = (state.bootstrap?.model_pool || []).filter((c) => c.account_id === aid);
      const ids = [...new Set(pool.map((c) => c.model))];
      const acc = accountById(aid);
      if (acc?.default_model && !ids.includes(acc.default_model)) ids.unshift(acc.default_model);
      if (m.account_id === aid && m.model && !ids.includes(m.model)) ids.unshift(m.model);
      if (!ids.length) ids.push('default');
      $('edMemModel').innerHTML = ids.map((id) => `<option value="${esc(id)}" ${id === m.model ? 'selected' : ''}>${esc(id)}</option>`).join('');
    };
    $('edMemAcc').onchange = populateModels;
    populateModels();

    $('btnCancelEdMem').onclick = closeDrawer;
    $('btnSaveEdMem').onclick = () => {
      const chosenSkills = [...document.querySelectorAll('.ed-skill-cb:checked')].map((cb) => cb.value);
      const acc = accountById($('edMemAcc').value);
      m.name = $('edMemName').value.trim() || m.name;
      if (!isMgr && $('edMemRole')) m.role = $('edMemRole').value;
      m.account_id = acc ? acc.id : $('edMemAcc').value;
      m.account_label = acc ? acc.label : m.account_id;
      m.model = $('edMemCustomModel').value.trim() || $('edMemModel').value || 'default';
      m.effort = $('edMemEffort').value || 'default';
      m.skills = chosenSkills;
      m.rationale = 'Kullanıcı tarafından manuel ayarlandı';
      for (const t of d.tasks) {
        if (t.member_id === m.temp_id) {
          t.agent_name = m.name;
          t.role = m.role;
        }
      }
      d.source = 'manual';
      closeDrawer();
      renderDraft();
      toast(`${m.name} güncellendi (${m.model}).`, 'ok');
    };
  }

  async function addDraftTask(preferredMemberId = null) {
    try {
      const d = await ensureDraftExists();
      if (!d.members.length) return toast('Önce ekibe en az bir uzman ekleyin.', 'warn');
      const m = (preferredMemberId && d.members.find((x) => x.temp_id === preferredMemberId)) || d.members[0];
      let tid = `t${d.tasks.length + 1}`;
      while (d.tasks.some((t) => t.id === tid)) tid += 'x';
      d.tasks.push({
        id: tid,
        member_id: m.temp_id,
        agent_name: m.name,
        role: m.role,
        task: 'Yeni paralel alt görev talimatı',
        depends_on: [],
        wave: 0,
      });
      d.source = 'manual';
      await revalidateDraftWaves();
      renderDraft();
      openEditTaskDrawer(tid);
    } catch (err) {
      toast(err.message, 'err');
    }
  }

  function getDownstreamTaskIds(tasks, rootId) {
    // Any task that transitively depends on rootId cannot become a prerequisite of rootId (would form a cycle).
    const downstream = new Set();
    let changed = true;
    while (changed) {
      changed = false;
      for (const t of tasks) {
        if (downstream.has(t.id) || t.id === rootId) continue;
        const deps = t.depends_on || [];
        if (deps.includes(rootId) || deps.some((dep) => downstream.has(dep))) {
          downstream.add(t.id);
          changed = true;
        }
      }
    }
    return downstream;
  }

  function openEditTaskDrawer(taskId) {
    const d = state.draft;
    if (!d) return;
    const task = d.tasks.find((t) => t.id === taskId);
    if (!task) return;

    const memOpts = d.members
      .map((m) => `<option value="${esc(m.temp_id)}" ${m.temp_id === task.member_id ? 'selected' : ''}>${esc(m.name)} (${esc(m.role)} · ${esc(m.model)})</option>`)
      .join('');
    const otherTasks = d.tasks.filter((t) => t.id !== task.id);
    const blockedCycles = getDownstreamTaskIds(d.tasks, task.id);
    const depChecks = otherTasks.length
      ? otherTasks
          .map((ot) => {
            const wouldCycle = blockedCycles.has(ot.id);
            return `
            <label class="skill-check-item" style="${wouldCycle ? 'opacity:0.45;cursor:not-allowed;' : ''}" title="${wouldCycle ? 'Bu görev zaten mevcut göreve bağlı; seçilirse döngü (cycle) oluşur.' : ''}">
              <input type="checkbox" class="ed-dep-cb" value="${esc(ot.id)}" ${(task.depends_on || []).includes(ot.id) ? 'checked' : ''} ${wouldCycle ? 'disabled' : ''} />
              <span class="mono">${esc(ot.id)}</span> · ${esc(ot.agent_name)} ${wouldCycle ? '<span class="muted-sm">(döngü)</span>' : ''}
            </label>`;
          })
          .join('')
      : '<span class="muted-sm">Bağımlı olunabilecek başka görev yok (PARALEL çalışır).</span>';

    openDrawer(
      `Görev Düzenle · ${task.id}`,
      'Bağımlılık seçilmezse görev 1. dalgada paralel yürür',
      `
        <div class="form-field">
          <label>Atanan Uzman</label>
          <select id="edTaskMem" class="select-dark">${memOpts}</select>
        </div>
        <div class="form-field">
          <label>Ön Koşul Görevler (Depends On — boş bırakırsan PARALEL)</label>
          <div class="skill-picker-grid">${depChecks}</div>
        </div>
        <div class="form-field">
          <label>Görev Talimatı</label>
          <textarea id="edTaskText" class="form-textarea" rows="6">${esc(task.task)}</textarea>
        </div>
      `,
      `
        <button class="btn btn-danger" id="btnDelEdTask" style="margin-right:auto;">Görevi Sil</button>
        <button class="btn btn-ghost" id="btnCancelEdTask">Vazgeç</button>
        <button class="btn btn-primary" id="btnSaveEdTask">Kaydet</button>
      `
    );

    $('btnCancelEdTask').onclick = closeDrawer;
    $('btnDelEdTask').onclick = async () => {
      d.tasks = d.tasks.filter((t) => t.id !== task.id);
      for (const t of d.tasks) t.depends_on = (t.depends_on || []).filter((dep) => dep !== task.id);
      d.source = 'manual';
      closeDrawer();
      await revalidateDraftWaves();
      renderDraft();
    };
    $('btnSaveEdTask').onclick = async () => {
      const m = d.members.find((x) => x.temp_id === $('edTaskMem').value);
      const newDeps = [...document.querySelectorAll('.ed-dep-cb:checked')].map((cb) => cb.value);
      const newText = $('edTaskText').value.trim();
      if (!newText) return toast('Görev talimatı boş olamaz.', 'warn');
      const snap = { ...task, depends_on: [...(task.depends_on || [])] };
      if (m) {
        task.member_id = m.temp_id;
        task.agent_name = m.name;
        task.role = m.role;
      }
      task.depends_on = newDeps;
      task.task = newText;
      try {
        await revalidateDraftWaves();
        d.source = 'manual';
        closeDrawer();
        renderDraft();
        toast(`Görev (${task.id}) güncellendi.`, 'ok');
      } catch (err) {
        Object.assign(task, snap);
        toast(`DAG Hatası: ${err.message}`, 'err', 5000);
      }
    };
  }

  async function revalidateDraftWaves() {
    if (!state.draft || !state.draft.tasks.length) return;
    const res = await api('/api/plan/validate', { method: 'POST', body: { draft: state.draft } });
    state.draft = res.draft;
    saveActiveChatDraft();
  }

  async function startPlan() {
    if (state.startingPlan) return;
    state.startingPlan = true;
    if ($('btnStartPlan')) $('btnStartPlan').disabled = true;
    try {
      if (!state.draft) {
        const goal = $('goalInput').value.trim();
        if (!goal) return toast('Önce görev hedefini yazın.', 'warn');
        const res = await api('/api/plan/local', {
          method: 'POST',
          body: {
            project: state.project,
            chat_id: state.activeChatId || '',
            skills: state.activeChat?.skills || [],
            goal,
            manager_choice: selectedManagerChoice(),
            allow_paid_api: $('chkAllowPaid').checked,
            include_files: $('chkIncludeFiles').checked,
            max_revisions: Number($('revSelect').value),
            complexity_mode: $('complexitySelect').value,
          },
        });
        state.draft = res.draft;
        renderDraft();
      }
      const d = state.draft;
      // If user edited the prompt box after creating the draft (e.g. removed an @file mention),
      // keep d.goal in sync with the live composer text before launching!
      const liveGoalText = ($('goalInput')?.value || '').trim();
      if (liveGoalText && liveGoalText !== String(d.goal || '').trim()) {
        d.goal = liveGoalText;
      }
      d.max_revisions = Number($('revSelect').value);

      const allMembers = [d.manager, ...d.members];
      const hasNonMock = allMembers.some((m) => (accountById(m.account_id)?.kind || 'mock') !== 'mock');
      const paidMembers = allMembers.filter((m) => accountById(m.account_id)?.is_paid_api);

      let confirmed = true;
      if (hasNonMock) {
        const listHtml = allMembers
          .map((m) => {
            const acc = accountById(m.account_id);
            const sk = (m.skills || []).length ? ` · Skill: ${esc(m.skills.join(', '))}` : '';
            return `<div>• <strong>${esc(m.name)}</strong> (${esc(m.role)}) → <span class="mono">${esc(acc?.label || m.account_id)} / ${esc(m.model)}</span>${sk}</div>`;
          })
          .join('');
        const paidNote = paidMembers.length
          ? `<p style="color:#fcd34d;margin:8px 0 0;"><strong>DİKKAT:</strong> Ekipte ücretli API hesabı var (${esc(paidMembers.map((x) => x.account_label).join(', '))}).</p>`
          : `<p style="color:#6ee7b7;margin:8px 0 0;">Ücretli API kullanılmıyor (abonelik CLI / yerel ücretsiz).</p>`;

        confirmed = await confirmModal(
          'Paralel Çoklu-Model DAG Çalıştırma Onayı',
          `<p>Aşağıdaki karma ekip paralel DAG motorunda başlatılacak:</p>
           <div class="confirm-team-list">${listHtml}</div>
           ${paidNote}`,
          'Onayla ve Başlat',
          'btn-primary'
        );
        if (!confirmed) return;
      }

      const teamMentions = extractActiveMentionedFiles(d.goal || '', state.composerMentionedFiles);
      const res = await api('/api/jobs/start', {
        method: 'POST',
        body: {
          project: state.project,
          chat_id: state.activeChatId || '',
          draft: d,
          mentioned_files: teamMentions,
          allow_paid_api: $('chkAllowPaid').checked || paidMembers.length > 0,
          include_files: Boolean($('chkIncludeFiles')?.checked),
          allow_web: Boolean($('chkAllowWeb')?.checked),
          allow_cmd: Boolean($('chkAllowCmd')?.checked),
          require_approval: Boolean($('chkRequireApproval')?.checked),
          allowed_root_ids: getScopedAgentRootIds(state.activeChatId),
          use_brain: isBrainEnabled(),
          token_mode: currentTokenMode(),
          language: curLang(),
          confirmed: true,
        },
      });
      state.composerMentionedFiles = [];
      if ((res.missing_mentions || []).length) {
        toast(`Bulunamayan veya okunamayan @dosya: ${res.missing_mentions.join(', ')}`, 'warn', 6000);
      }
      state.currentJobId = res.job_id;
      state.currentJob = res.job;
      state.draftStarted = true;
      state.selectedNodeTab = '__final__';
      state.homeStepsUserToggledJobId = null;
      state.liveStreamByNode[res.job_id] = {};
      state.liveNodeActivity[res.job_id] = {};
      $('goalInput').value = '';
      syncComposerLinkChips();
      renderInlinePlanReadyCard();
      setOfficeSubTab('chat');
      if (state.activeChatId) await selectChat(state.activeChatId, { silent: true, keepDraft: true });
      renderLiveJob();
      scrollChatToBottom(true);
      toast(`Ekip göreve başladı (${res.job_id.slice(0, 8)}) — yanıt canlı olarak aşağıda akacak.`, 'ok');
    } catch (err) {
      toast(err.message, 'err', 6000);
    } finally {
      state.startingPlan = false;
      if ($('btnStartPlan')) $('btnStartPlan').disabled = false;
    }
  }

  function setOfficeSubTab(tab) {
    state.officeSubTab = tab === 'team' ? 'team' : 'chat';
    document.querySelectorAll('#officeSubTabs .seg-btn').forEach((b) => {
      b.classList.toggle('active', b.dataset.osub === state.officeSubTab);
    });
    if ($('officeSub-chat')) $('officeSub-chat').classList.toggle('hidden', state.officeSubTab !== 'chat');
    if ($('officeSub-team')) $('officeSub-team').classList.toggle('hidden', state.officeSubTab !== 'team');
    if (state.officeSubTab === 'chat') scrollChatToBottom(true);
    if (state.officeSubTab === 'team') {
      renderArchFlowGraph();
      requestAnimationFrame(() => drawArchFlowWires());
    }
  }

  function isChatNearBottom(threshold = 180) {
    const box = $('officeSub-chat');
    if (!box || box.classList.contains('hidden')) return true;
    return box.scrollHeight - box.scrollTop - box.clientHeight < threshold;
  }

  function applyIncrementalChatDone(d) {
    const box = $('officeSub-chat');
    const wasNearBottom = isChatNearBottom(180);
    const savedScrollTop = box ? box.scrollTop : 0;

    if (d.chat && !state.activeChat) {
      state.activeChat = d.chat;
    } else if (state.activeChat && state.activeChat.id === d.chat_id) {
      const meta = d.chat_meta || {};
      if (meta.title) {
        state.activeChat.title = meta.title;
        if ($('activeChatTitle')) $('activeChatTitle').textContent = meta.title;
      }
      if (typeof meta.message_count === 'number') {
        state.activeChat.message_count = meta.message_count;
      }
      if (d.message && d.message.id) {
        const list = (state.activeChat.messages ||= []);
        const idx = list.findIndex((m) => m.id === d.message.id);
        if (idx >= 0) list[idx] = d.message;
        else list.push(d.message);
      }
    }
    renderChatThread();
    if (wasNearBottom) {
      scrollChatToBottom(true);
    } else if (box) {
      // User is reading older history: preserve exact scroll position without yanking downward
      box.scrollTop = savedScrollTop;
    }
  }

  function scrollChatToBottom(force = false) {
    const box = $('officeSub-chat');
    if (!box || box.classList.contains('hidden')) return;
    const distFromBottom = box.scrollHeight - box.scrollTop - box.clientHeight;
    if (force || distFromBottom < 240) {
      requestAnimationFrame(() => {
        box.scrollTop = box.scrollHeight;
      });
    }
  }

  function renderInlinePlanReadyCard() {
    const card = $('inlinePlanReadyCard');
    const badge = $('teamTabBadge');
    const d = state.draft;
    if (badge) {
      if (d && d.members?.length) {
        badge.textContent = String(d.members.length + 1);
        badge.classList.remove('hidden');
      } else {
        badge.classList.add('hidden');
      }
    }
    if (!card) return;
    if (!d || state.draftStarted || state.workMode !== 'team') {
      card.classList.add('hidden');
      card.innerHTML = '';
      return;
    }
    const members = [d.manager, ...(d.members || [])];
    card.classList.remove('hidden');
    card.innerHTML = `
      <div class="inline-plan-top">
        <div>
          <strong style="color:#6ee7b7;font-size:13px;">✓ Ekip Planı Hazır</strong>
          <span class="muted-sm" style="margin-left:8px;">${members.length} Ajan · ${(d.tasks || []).length} Görev · Onayını bekliyor</span>
        </div>
        <div style="display:inline-flex;gap:6px;flex-wrap:wrap;">
          <button type="button" id="btnInlineEditTeam" class="btn btn-sm btn-ghost">🧩 Mimariyi Düzenle</button>
          <button type="button" id="btnInlineRunPlan" class="btn btn-sm btn-primary">▶ Onayla ve Çalıştır</button>
        </div>
      </div>
      ${d.rationale ? `<div class="muted-sm" style="line-height:1.5;">${esc(d.rationale)}</div>` : ''}
      <div class="inline-plan-agents">
        ${members
          .map(
            (m) =>
              `<span class="inline-agent-pill"><strong>${esc(m.name)}</strong> · ${esc(prettyModelName(stripTierSuffix(m.model).base))} (${esc(EFFORT_LABELS_TR[m.effort] || m.effort)})</span>`
          )
          .join('')}
      </div>
    `;
    if ($('btnInlineEditTeam')) $('btnInlineEditTeam').onclick = () => setOfficeSubTab('team');
    if ($('btnInlineRunPlan')) $('btnInlineRunPlan').onclick = startPlan;
  }

  // =========================================================================
  // PROJECT CHATS, DIRECT CHAT TURNS & PROVIDER-INDEPENDENT SHARED MEMORY
  // =========================================================================
  function setLeftPanel(panel) {
    state.leftPanel = panel;
    document.querySelectorAll('#leftSidebarTabs .sb-tab').forEach((b) => {
      const active = b.dataset.lpanel === panel;
      b.classList.toggle('active', active);
      b.setAttribute('aria-selected', active ? 'true' : 'false');
    });
    ['chats', 'memory', 'files'].forEach((p) => {
      const el = $(`leftPanel-${p}`);
      if (el) {
        el.classList.toggle('hidden', p !== panel);
        el.classList.toggle('active', p === panel);
      }
    });
  }

  function syncStreamingStopButtons(cid = state.activeChatId) {
    const hasChat = Boolean(cid && state.directChatStreaming[cid]);
    const hasAgent = Boolean(cid && state.agentStreaming[cid]);
    if ($('btnPauseDirectChat')) {
      $('btnPauseDirectChat').classList.toggle('hidden', !hasAgent);
    }
    if ($('btnStopDirectChat')) {
      $('btnStopDirectChat').classList.toggle('hidden', !(hasChat || hasAgent));
    }
  }

  function applyWorkModeUI() {
    const isChat = state.workMode === 'chat';
    const isAgent = state.workMode === 'agent';
    const isTeam = state.workMode === 'team';
    document.querySelectorAll('#workModeToggle .seg-btn').forEach((b) => {
      b.classList.toggle('active', b.dataset.wmode === state.workMode);
    });
    document.querySelectorAll('.welcome-mode-card[data-pick-mode]').forEach((c) => {
      c.classList.toggle('is-picked', c.dataset.pickMode === state.workMode);
    });
    document.querySelectorAll('.team-only-ctrl').forEach((el) => el.classList.toggle('hidden', !isTeam));
    document.querySelectorAll('.chat-only-ctrl').forEach((el) => el.classList.toggle('hidden', !isChat));
    document.querySelectorAll('.agent-only-ctrl').forEach((el) => el.classList.toggle('hidden', !isAgent));
    const compDockEl = document.querySelector('.chat-composer-dock');
    if (compDockEl) compDockEl.classList.toggle('mode-team', isTeam);
    if (!isTeam && state.officeSubTab === 'team') setOfficeSubTab('chat');
    renderInlinePlanReadyCard();
    if ($('composerModeTip')) {
      $('composerModeTip').textContent = t(`mode.tip_${state.workMode}`);
    }
    if ($('goalInput')) {
      $('goalInput').placeholder = t(`composer.ph_${state.workMode}`);
    }
  }

  function setWorkMode(mode, { persist = true } = {}) {
    state.workMode = mode === 'chat' ? 'chat' : mode === 'agent' ? 'agent' : 'team';
    applyWorkModeUI();
    if (persist && state.activeChatId && state.project) {
      api(`/api/chats/${encodeURIComponent(state.activeChatId)}/update`, {
        method: 'POST',
        body: { project: state.project, mode: state.workMode },
      }).catch(() => {});
    }
  }

  function saveActiveChatDraft() {
    if (!state.activeChatId || !state.project) return;
    api(`/api/chats/${encodeURIComponent(state.activeChatId)}/update`, {
      method: 'POST',
      body: {
        project: state.project,
        mode: state.workMode,
        model_choice: selectedManagerChoice(),
        draft: state.draft,
      },
    }).catch(() => {});
  }

  async function switchProjectFolder(targetProj, { preferredChatId = null, createChat = false, initialMode = null } = {}) {
    if (!targetProj) return false;
    if (targetProj !== state.project && state.openFile?.dirty) {
      const ok = await confirmModal(
        'Kaydedilmemiş Değişiklikler',
        `<p><strong>${esc(state.openFile.path)}</strong> dosyasında kaydedilmemiş değişiklikler var. Klasör değiştirilsin mi?</p>`,
        'Kaydetmeden Değiştir',
        'btn-danger'
      );
      if (!ok) {
        if ($('projectSelect')) $('projectSelect').value = state.project;
        return false;
      }
    }
    state.draft = null;
    state.openFile = null;
    state.currentJobId = null;
    state.activeChatId = preferredChatId || null;
    state.activeChat = null;
    state.pendingAttachments = [];
    state.collapsedFolders[targetProj] = false;
    renderPendingAttachments();
    await loadBootstrap(targetProj);
    renderDraft();
    renderWorkspaceEditor();
    if (createChat) {
      await createNewChat(initialMode, targetProj);
    } else if (preferredChatId && state.activeChatId !== preferredChatId) {
      await selectChat(preferredChatId, { silent: false });
    }
    return true;
  }

  async function loadChats(preferredId = null) {
    if (!state.project) return;
    try {
      const res = await api(`/api/chats?all=1&project=${encodeURIComponent(state.project)}`);
      if (res.project_chats && typeof res.project_chats === 'object') {
        state.projectChats = res.project_chats;
        state.chats = res.project_chats[state.project] || [];
      } else {
        state.chats = res.chats || [];
        state.projectChats[state.project] = state.chats;
      }
    } catch {
      const res = await api(`/api/chats?project=${encodeURIComponent(state.project)}`);
      state.chats = res.chats || [];
      state.projectChats[state.project] = state.chats;
    }
    renderChatList();
    if (preferredId && state.chats.some((c) => c.id === preferredId)) {
      state.activeChatId = preferredId;
    } else if (!state.activeChatId || !state.chats.some((c) => c.id === state.activeChatId)) {
      if (state.chats[0]) await selectChat(state.chats[0].id, { silent: true });
    }
  }

  function openCreateFolderModal(defaultParent = '') {
    const isEn = curLang() === 'en';
    const globalName = state.globalProjectName || 'Global';
    const allProjs = (state.bootstrap?.projects || []).map((p) => p.name).filter((n) => n && n !== globalName);
    const parentOpts = [
      `<option value="">${isEn ? '(Top Level / Root)' : '(Ana Dizin / Kök)'}</option>`,
      ...allProjs.map((p) => `<option value="${esc(p)}" ${p === defaultParent ? 'selected' : ''}>📁 ${esc(p)}</option>`),
    ].join('');

    openModal(
      defaultParent
        ? (isEn ? `Create Subfolder inside ${defaultParent}` : `${defaultParent} İçine Alt Klasör Oluştur`)
        : (isEn ? 'Create New Folder' : 'Yeni Klasör Oluştur'),
      `<div class="form-field">
         <label>${isEn ? 'Folder / Project Name' : 'Klasör / Proje Adı'}</label>
         <input id="npName" class="input-dark" placeholder="${defaultParent ? (isEn ? 'e.g. Frontend / RTL / Notes' : 'Örn: Donanım / Arayüz / Notlar') : (isEn ? 'e.g. PolyOffice Dev' : 'Örn: PolyOffice Geliştirme')}" />
       </div>
       <div class="form-field" style="margin-top:10px;">
         <label>${isEn ? 'Parent Folder (Optional — Nested Folders)' : 'Üst Klasör (Opsiyonel — İç İçe Klasör)'}</label>
         <select id="npParent" class="input-dark">${parentOpts}</select>
       </div>
       <div class="form-field" style="margin-top:10px;">
         <label>${isEn ? 'Link Real PC Folder (Optional)' : 'Gerçek PC Klasörü Bağla (Opsiyonel)'}</label>
         <div style="display:flex;gap:6px;">
           <input id="npLinkedPath" class="input-dark" style="flex:1;" placeholder="${isEn ? 'e.g. C:\\Projects\\MyRepo' : 'Örn: C:\\Projeler\\PolyOffice_v1.0_dev'}" />
           <button type="button" class="btn btn-ghost btn-sm" id="_npPickFolder">📂 ${isEn ? 'Browse' : 'Seç'}</button>
         </div>
         <div class="muted" style="font-size:11px;margin-top:4px;">${isEn ? 'When linked, Files, Agent, Team & Advisor work directly on your real codebase with automatic Undo backups.' : 'Bağlandığında Dosyalar, Agent, Ekip ve Danışman doğrudan gerçek kod klasöründe otomatik Geri Al yedeğiyle çalışır.'}</div>
       </div>`,
      `<button class="btn btn-ghost" id="_npCancel">${isEn ? 'Cancel' : 'Vazgeç'}</button><button class="btn btn-primary" id="_npSave">${isEn ? 'Create' : 'Oluştur'}</button>`
    );
    $('npName').focus();
    $('_npCancel').onclick = closeModal;
    if ($('_npPickFolder')) {
      $('_npPickFolder').onclick = async () => {
        try {
          const p = await api('/api/agent/pick-folder', { method: 'POST', body: {} });
          if (p.path && $('npLinkedPath')) {
            $('npLinkedPath').value = p.path;
            if ($('npName') && !$('npName').value.trim()) {
              const segs = p.path.replace(/[/\\]+$/, '').split(/[/\\]/);
              $('npName').value = segs[segs.length - 1] || '';
            }
          }
        } catch (err) {
          toast(err.message, 'err');
        }
      };
    }
    const submitNewProject = async () => {
      const name = $('npName').value.trim();
      if (!name) return;
      const parent = ($('npParent')?.value || '').trim();
      const linked_path = ($('npLinkedPath')?.value || '').trim();
      try {
        await api('/api/projects', { method: 'POST', body: { name, parent, linked_path } });
        closeModal();
        state.draft = null;
        if (parent) state.collapsedFolders[parent] = false;
        state.collapsedFolders[name] = false;
        await loadBootstrap(name);
        renderDraft();
        toast(
          parent
            ? `${name} alt klasörü (${parent} altında) oluşturuldu.`
            : linked_path
              ? `${name} klasörü oluşturuldu ve PC klasörüne bağlandı.`
              : `Klasör oluşturuldu: ${name}`,
          'ok'
        );
      } catch (err) {
        toast(err.message, 'err');
      }
    };
    $('_npSave').onclick = submitNewProject;
    $('npName').onkeydown = (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        submitNewProject();
      }
    };
  }

  function openMoveFolderModal(folderName) {
    const isEn = curLang() === 'en';
    const globalName = state.globalProjectName || 'Global';
    if (!folderName || folderName === globalName) return;
    const curParent = state.projectParents?.[folderName] || '';
    // Exclude self and descendants to prevent cycles
    const isDescendant = (candidate) => {
      let cur = candidate;
      const seen = new Set();
      while (cur && !seen.has(cur)) {
        if (cur === folderName) return true;
        seen.add(cur);
        cur = state.projectParents?.[cur] || '';
      }
      return false;
    };
    const candidates = (state.bootstrap?.projects || [])
      .map((p) => p.name)
      .filter((n) => n && n !== globalName && n !== folderName && !isDescendant(n));
    const opts = [
      `<option value="" ${!curParent ? 'selected' : ''}>${isEn ? '(Top Level / Root)' : '(Ana Dizin / Kök)'}</option>`,
      ...candidates.map((c) => `<option value="${esc(c)}" ${c === curParent ? 'selected' : ''}>📁 ${esc(c)}</option>`),
    ].join('');
    openModal(
      isEn ? `Move Folder — ${folderName}` : `Klasörü Taşı — ${folderName}`,
      `<div class="form-field">
         <label>${isEn ? 'Parent Folder' : 'Hedef Üst Klasör'}</label>
         <select id="mvParentSel" class="input-dark">${opts}</select>
       </div>`,
      `<button class="btn btn-ghost" id="_mvCancel">${isEn ? 'Cancel' : 'Vazgeç'}</button><button class="btn btn-primary" id="_mvSave">${isEn ? 'Move' : 'Taşı'}</button>`
    );
    $('_mvCancel').onclick = closeModal;
    $('_mvSave').onclick = async () => {
      const targetParent = ($('mvParentSel')?.value || '').trim();
      try {
        const res = await api('/api/projects/move', { method: 'POST', body: { project: folderName, parent: targetParent } });
        state.projectParents = res.project_parents || {};
        if (targetParent) state.collapsedFolders[targetParent] = false;
        closeModal();
        renderChatList();
        toast(targetParent ? `${folderName} → ${targetParent} altına taşındı.` : `${folderName} ana dizine taşındı.`, 'ok');
      } catch (err) {
        toast(err.message, 'err');
      }
    };
  }

  function renderChatList() {
    const list = $('chatList');
    if (!list) return;
    const isEn = curLang() === 'en';
    const isLan = Boolean(state.remote?.client_is_remote);
    const globalName = state.globalProjectName || 'Global';
    const rawProjs = Array.isArray(state.bootstrap?.projects) ? state.bootstrap.projects.map((p) => p.name).filter(Boolean) : [];
    const folderSet = new Set(rawProjs);
    if (state.project) folderSet.add(state.project);
    Object.keys(state.projectChats || {}).forEach((k) => {
      if (k) folderSet.add(k);
    });

    if (!folderSet.size) {
      list.innerHTML = `<div class="muted-sm" style="padding:12px;">${esc(t('sb.no_chats'))}</div>`;
      return;
    }

    // Build parent -> children map for nested folders
    const parentsMap = state.projectParents && typeof state.projectParents === 'object' ? state.projectParents : {};
    const childrenByParent = {};
    const roots = [];
    for (const fname of folderSet) {
      const p = fname !== globalName ? parentsMap[fname] : '';
      if (p && p !== fname && folderSet.has(p)) {
        if (!childrenByParent[p]) childrenByParent[p] = [];
        childrenByParent[p].push(fname);
      } else {
        roots.push(fname);
      }
    }
    const sortNames = (arr) =>
      arr.sort((a, b) => {
        if (a === globalName) return -1;
        if (b === globalName) return 1;
        return a.localeCompare(b, 'tr');
      });
    sortNames(roots);
    Object.values(childrenByParent).forEach(sortNames);

    const globeSvg = `<svg class="sb-f-ico" viewBox="0 0 16 16" fill="none" aria-hidden="true"><circle cx="8" cy="8" r="6" stroke="currentColor" stroke-width="1.3"/><path d="M2.4 8h11.2M8 2c1.7 1.7 2.5 3.7 2.5 6S9.7 12.3 8 14C6.3 12.3 5.5 10.3 5.5 8S6.3 3.7 8 2z" stroke="currentColor" stroke-width="1.2"/></svg>`;
    const folderSvg = `<svg class="sb-f-ico" viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M2 4.6A1.6 1.6 0 013.6 3h2.8l1.4 1.5h4.6A1.6 1.6 0 0114 6.1v5.3A1.6 1.6 0 0112.4 13H3.6A1.6 1.6 0 012 11.4V4.6z" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/></svg>`;
    const chevSvg = `<svg class="sb-f-chev" viewBox="0 0 12 12" fill="none" aria-hidden="true"><path d="M3 4.5L6 7.5L9 4.5" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>`;

    const renderFolderBranch = (fname, depth = 0, visited = new Set()) => {
      if (visited.has(fname)) return '';
      const nextVisited = new Set(visited);
      nextVisited.add(fname);
      const isGlobal = fname === globalName;
      const isCurrentFolder = fname === state.project;
      const folderChats = Array.isArray(state.projectChats?.[fname])
        ? state.projectChats[fname]
        : (isCurrentFolder ? state.chats : []);
      const childFolders = childrenByParent[fname] || [];
      const linkedPath = !isGlobal && state.projectLinks ? String(state.projectLinks[fname] || '').trim() : '';
      const collapsed = Boolean(state.collapsedFolders[fname]);
      const folderTitle = isGlobal
        ? (isEn ? 'Global — Everyday & general chats' : 'Global — Gündelik ve genel sohbetler')
        : linkedPath
          ? `${fname} · ${linkedPath}`
          : fname;

      const subFoldersHtml = collapsed
        ? ''
        : childFolders.map((cf) => renderFolderBranch(cf, depth + 1, nextVisited)).join('');

      const chatsHtml = collapsed
        ? ''
        : folderChats.length
          ? folderChats
              .map((c) => {
                const isActive = isCurrentFolder && c.id === state.activeChatId;
                const dotCls = c.mode === 'chat' ? 'dot-chat' : c.mode === 'agent' ? 'dot-agent' : 'dot-team';
                const modeTxt = c.mode === 'chat' ? t('mode.chat') : c.mode === 'agent' ? t('mode.agent') : t('mode.team');
                const tip = `${c.title} · ${modeTxt} · ${t('sb.msgs_n', { n: c.message_count || 0 })}`;
                return `
                  <div class="sb-chat-row ${isActive ? 'active' : ''}" data-cid="${esc(c.id)}" data-folder="${esc(fname)}" title="${esc(tip)}">
                    <span class="sb-chat-dot ${dotCls}"></span>
                    <span class="sb-chat-title">${c.pinned ? '📌 ' : ''}${esc(c.title)}</span>
                    <span class="sb-chat-actions">
                      <button type="button" class="sb-micro-btn" data-cact="rename" data-cid="${esc(c.id)}" data-folder="${esc(fname)}" title="${isEn ? 'Rename' : 'Yeniden Adlandır'}">✎</button>
                      <button type="button" class="sb-micro-btn is-del" data-cact="delete" data-cid="${esc(c.id)}" data-folder="${esc(fname)}" title="${isEn ? 'Delete Chat' : 'Sohbeti Sil'}">✕</button>
                    </span>
                  </div>`;
              })
              .join('')
          : childFolders.length
            ? ''
            : `<button type="button" class="sb-empty-start" data-fact="new-chat" data-folder="${esc(fname)}">${isGlobal ? (isEn ? '+ Start everyday chat' : '+ Gündelik sohbet başlat') : (isEn ? '+ Start first chat' : '+ İlk sohbeti başlat')}</button>`;

      const totalCount = folderChats.length + childFolders.length;
      return `
        <div class="sb-folder ${isCurrentFolder ? 'is-active' : ''} ${isGlobal ? 'is-global' : ''} ${depth > 0 ? 'is-subfolder' : ''} ${collapsed ? 'is-collapsed' : ''}" data-folder="${esc(fname)}" data-depth="${depth}">
          <div class="sb-folder-row" data-ftoggle="${esc(fname)}" data-folder="${esc(fname)}" title="${esc(folderTitle)}">
            ${chevSvg}
            ${isGlobal ? globeSvg : folderSvg}
            <span class="sb-folder-name">${esc(fname)}</span>
            ${linkedPath ? `<span class="sb-folder-linked-dot" title="${esc(linkedPath)}"></span>` : ''}
            <span class="sb-folder-count">${totalCount}</span>
            <span class="sb-folder-actions">
              ${!isGlobal && !isLan ? `<button type="button" class="sb-micro-btn" data-fact="new-subfolder" data-folder="${esc(fname)}" title="${isEn ? `New subfolder in ${fname}` : `${fname} içine alt klasör`}">📁</button>` : ''}
              ${!isGlobal && !isLan ? `<button type="button" class="sb-micro-btn" data-fact="link-folder" data-folder="${esc(fname)}" title="${isEn ? 'Link PC Folder' : 'PC Klasörü Bağla'}">🔗</button>` : ''}
              <button type="button" class="sb-micro-btn" data-fact="new-chat" data-folder="${esc(fname)}" title="${isEn ? `New chat in ${fname}` : `${fname} içinde yeni sohbet`}">+</button>
            </span>
          </div>
          <div class="sb-folder-chats">${subFoldersHtml}${chatsHtml}</div>
        </div>`;
    };

    list.innerHTML = roots.map((r) => renderFolderBranch(r, 0)).join('');

    list.querySelectorAll('[data-ftoggle]').forEach((row) => {
      row.onclick = () => {
        const fname = row.dataset.ftoggle;
        state.collapsedFolders[fname] = !state.collapsedFolders[fname];
        renderChatList();
      };
    });

    list.querySelectorAll('[data-fact="new-chat"]').forEach((btn) => {
      btn.onclick = async (e) => {
        e.stopPropagation();
        const fname = btn.dataset.folder;
        const defMode = fname === globalName ? 'chat' : null;
        await createNewChat(defMode, fname);
      };
    });

    list.querySelectorAll('[data-fact="new-subfolder"]').forEach((btn) => {
      btn.onclick = (e) => {
        e.stopPropagation();
        openCreateFolderModal(btn.dataset.folder || '');
      };
    });

    list.querySelectorAll('[data-fact="link-folder"]').forEach((btn) => {
      btn.onclick = async (e) => {
        e.stopPropagation();
        const fname = btn.dataset.folder;
        if (fname && fname !== state.project) {
          const ok = await switchProjectFolder(fname);
          if (!ok) return;
        }
        $('btnLinkProjectFolder')?.click();
      };
    });

    list.querySelectorAll('.sb-chat-row').forEach((el) => {
      el.onclick = async () => {
        const cid = el.dataset.cid;
        const fname = el.dataset.folder;
        if (fname && fname !== state.project) {
          await switchProjectFolder(fname, { preferredChatId: cid });
          closeMobileDrawers();
          setView('planner');
          return;
        }
        await selectChat(cid);
      };
    });

    list.querySelectorAll('[data-cact="rename"]').forEach((btn) => {
      btn.onclick = (e) => {
        e.stopPropagation();
        const fname = btn.dataset.folder || state.project;
        const pool = state.projectChats?.[fname] || state.chats;
        const ch = pool.find((x) => x.id === btn.dataset.cid);
        if (ch) openRenameChatModal(ch, fname);
      };
    });

    list.querySelectorAll('[data-cact="delete"]').forEach((btn) => {
      btn.onclick = async (e) => {
        e.stopPropagation();
        const fname = btn.dataset.folder || state.project;
        const pool = state.projectChats?.[fname] || state.chats;
        const ch = pool.find((x) => x.id === btn.dataset.cid);
        if (!ch) return;
        const ok = await confirmModal(
          'Sohbeti Sil',
          `<p><strong>${esc(ch.title)}</strong> sohbeti ve mesajları silinsin mi?</p><p class="muted-sm">Not: <strong>2. Beyin ve Ortak Hafıza</strong> kayıtları silinmez ve korunur.</p>`,
          'Sil',
          'btn-danger'
        );
        if (!ok) return;
        try {
          const res = await api(`/api/chats/${encodeURIComponent(ch.id)}?project=${encodeURIComponent(fname)}`, { method: 'DELETE' });
          state.projectChats[fname] = res.chats || [];
          if (fname === state.project) {
            state.chats = res.chats || [];
            if (state.activeChatId === ch.id && state.chats[0]) {
              await selectChat(state.chats[0].id, { silent: true });
            }
          }
          renderChatList();
          toast('Sohbet silindi (ortak hafıza korundu).', 'ok');
        } catch (err) {
          toast(err.message, 'err');
        }
      };
    });
  }

  async function createNewChat(initialMode = null, targetProject = null) {
    const proj = targetProject || state.project || state.globalProjectName || 'Global';
    if (!proj) return;
    if (proj !== state.project) {
      await switchProjectFolder(proj, { createChat: true, initialMode });
      return;
    }
    const modeToUse = initialMode || (proj === state.globalProjectName ? 'chat' : (state.workMode || 'team'));
    try {
      const res = await api('/api/chats', {
        method: 'POST',
        body: {
          project: proj,
          title: 'Yeni Sohbet',
          mode: modeToUse,
          model_choice: selectedManagerChoice(),
        },
      });
      state.collapsedFolders[proj] = false;
      await loadChats(res.chat.id);
      await selectChat(res.chat.id, { silent: true });
      setLeftPanel('chats');
      setView('planner');
      $('goalInput').value = '';
      syncComposerLinkChips();
      $('goalInput').focus();
      toast(`${proj} içinde yeni sohbet açıldı.`, 'ok', 2400);
    } catch (err) {
      toast(err.message, 'err');
    }
  }

  async function selectChat(chatId, { silent = false, keepDraft = false } = {}) {
    if (!chatId || !state.project) return;
    const reqSeq = ++state.chatSelectSeq;
    const reqProj = state.project;
    state.loadingOlderMsgs = false;
    try {
      const res = await api(
        `/api/chats/${encodeURIComponent(chatId)}?project=${encodeURIComponent(reqProj)}&limit=${CHAT_PAGE_SIZE}`
      );
      // Guard against rapid A -> B chat switching race where slow A finishes after B!
      if (reqSeq !== state.chatSelectSeq || reqProj !== state.project) return;
      const chat = res.chat;
      state.activeChatId = chat.id;
      state.activeChat = chat;
      if ($('activeChatTitle')) $('activeChatTitle').textContent = chat.title;

      // Restore this chat's own independent Team & DAG architecture
      if (!keepDraft) {
        state.draft = chat.draft || null;
        state.draftStarted = Boolean(chat.messages?.some((m) => m.mode === 'team'));
        renderDraft();
      }
      setWorkMode(chat.mode || 'chat', { persist: false });

      // Restore this chat's last model choice if available
      const mc = chat.model_choice || {};
      if (mc.account_id && mc.model) {
        const val = `${mc.account_id}::${mc.model}::${mc.effort || 'default'}`;
        setHiddenSelectValue($('managerSelect'), val);
        syncModelPickerTrigger('manager');
      }

      renderChatList();
      renderChatThread();
      renderActiveChatSkills();
      renderInlinePlanReadyCard();
      updateAgentCounters();
      syncStreamingStopButtons(chat.id);
      scrollChatToBottom(true);
      if (!silent) {
        closeMobileDrawers();
        setView('planner');
      }
    } catch (err) {
      if (!silent) toast(err.message, 'err');
    }
  }

  async function loadOlderChatMessages() {
    const chat = state.activeChat;
    if (!chat || !chat.has_more || !chat.next_before_rowid || state.loadingOlderMsgs) return;
    const cid = chat.id;
    const reqProj = state.project;
    const reqSeq = state.chatSelectSeq;
    const box = $('officeSub-chat');
    const prevScrollHeight = box ? box.scrollHeight : 0;
    const prevScrollTop = box ? box.scrollTop : 0;
    state.loadingOlderMsgs = true;
    const btn = $('btnLoadOlderMsgs');
    if (btn) btn.disabled = true;
    try {
      const res = await api(
        `/api/chats/${encodeURIComponent(cid)}?project=${encodeURIComponent(reqProj)}&limit=${CHAT_PAGE_SIZE}&before_rowid=${encodeURIComponent(chat.next_before_rowid)}`
      );
      if (reqSeq !== state.chatSelectSeq || reqProj !== state.project || state.activeChatId !== cid) return;
      const page = res.chat || {};
      const older = Array.isArray(page.messages) ? page.messages : [];
      const curMsgs = state.activeChat.messages || [];
      const existingIds = new Set(curMsgs.map((m) => m.id));
      const uniqueOlder = older.filter((m) => m && m.id && !existingIds.has(m.id));
      state.activeChat.messages = [...uniqueOlder, ...curMsgs];
      state.activeChat.has_more = Boolean(page.has_more);
      state.activeChat.next_before_rowid = page.next_before_rowid ?? null;
      if (typeof page.message_count === 'number') state.activeChat.message_count = page.message_count;
      renderChatThread();
      if (box) {
        const delta = box.scrollHeight - prevScrollHeight;
        box.scrollTop = prevScrollTop + Math.max(0, delta);
      }
    } catch (err) {
      toast(err.message, 'err');
    } finally {
      state.loadingOlderMsgs = false;
      if ($('btnLoadOlderMsgs')) $('btnLoadOlderMsgs').disabled = false;
    }
  }

  function openRenameChatModal(chat, targetProject = null) {
    const proj = targetProject || chat.project || state.project;
    openModal(
      'Sohbeti Yeniden Adlandır',
      `<div class="form-field"><label>Sohbet Başlığı</label><input id="rcTitle" class="input-dark" value="${esc(chat.title)}" maxlength="120" /></div>`,
      `<button class="btn btn-ghost" id="_rcCancel">Vazgeç</button><button class="btn btn-primary" id="_rcSave">Kaydet</button>`
    );
    $('rcTitle').focus();
    $('rcTitle').select();
    $('_rcCancel').onclick = closeModal;
    const submitRename = async () => {
      const t = $('rcTitle').value.trim();
      if (!t) return;
      try {
        const res = await api(`/api/chats/${encodeURIComponent(chat.id)}/update`, {
          method: 'POST',
          body: { project: proj, title: t },
        });
        closeModal();
        if (state.activeChatId === chat.id && proj === state.project) {
          state.activeChat = res.chat;
          if ($('activeChatTitle')) $('activeChatTitle').textContent = res.chat.title;
        }
        await loadChats(state.activeChatId);
        toast('Sohbet başlığı güncellendi.', 'ok');
      } catch (err) {
        toast(err.message, 'err');
      }
    };
    $('_rcSave').onclick = submitRename;
    $('rcTitle').onkeydown = (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        submitRename();
      }
    };
  }

  function autoSizeGoalInput() {
    const el = $('goalInput');
    if (!el) return;
    if (!el.value) {
      el.style.height = '';
      el.style.overflowY = 'hidden';
      return;
    }
    el.style.height = '44px';
    const next = Math.max(44, Math.min(150, el.scrollHeight));
    el.style.height = `${next}px`;
    el.style.overflowY = el.scrollHeight > 150 ? 'auto' : 'hidden';
  }

  function formatBytesShort(n) {
    const v = Number(n || 0);
    if (v >= 1024 * 1024) return `${(v / (1024 * 1024)).toFixed(1)} MB`;
    if (v >= 1024) return `${Math.max(1, Math.round(v / 1024))} KB`;
    return `${v} B`;
  }

  function attachmentKindIcon(a) {
    if (!a) return '📄';
    if (a.kind === 'audio') return '🎵';
    if (a.kind === 'video') return '🎬';
    if (a.kind === 'archive') return '📦';
    if (a.kind === 'document') {
      const dt = String(a.doc_type || '').toLowerCase();
      if (dt === 'pdf') return '📕';
      if (dt === 'docx' || dt === 'doc' || dt === 'odt' || dt === 'rtf') return '📘';
      if (dt === 'pptx' || dt === 'ppt' || dt === 'odp') return '📙';
      if (dt === 'xlsx' || dt === 'xls' || dt === 'ods') return '📗';
      return '📑';
    }
    return '📄';
  }

  function renderPendingAttachments() {
    const strip = $('pendingAttachmentsStrip');
    const btn = $('btnAttachFile');
    if (btn) btn.classList.toggle('has-files', state.pendingAttachments.length > 0);
    if (!strip) return;
    if (!state.pendingAttachments.length) {
      strip.innerHTML = '';
      strip.classList.add('hidden');
      return;
    }
    const isEn = curLang() === 'en';
    strip.classList.remove('hidden');
    strip.innerHTML = state.pendingAttachments
      .map(
        (a) => `
      <span class="att-chip" data-att-id="${esc(a.id)}">
        ${a.kind === 'image' ? `<img class="att-thumb" src="${esc(a.url)}" alt="${esc(a.name)}" />` : `<span>${attachmentKindIcon(a)}</span>`}
        <span class="att-name" title="${esc(a.name)}">${esc(a.name)}</span>
        <span class="att-size">${esc(formatBytesShort(a.size))}</span>
        ${a.kind === 'image' ? `<button type="button" class="att-edit-btn" data-edit-att="${esc(a.id)}" title="${isEn ? 'Draw & annotate on image' : 'Görsel üzerine çizim yap / düzenle'}">✏ ${isEn ? 'Edit' : 'Düzenle'}</button>` : ''}
        <button type="button" class="att-rm" data-rm-att="${esc(a.id)}" title="Kaldır" aria-label="Kaldır">×</button>
      </span>`
      )
      .join('');
    strip.querySelectorAll('[data-rm-att]').forEach((b) => {
      b.onclick = () => {
        const rid = b.dataset.rmAtt;
        state.pendingAttachments = state.pendingAttachments.filter((x) => x.id !== rid);
        renderPendingAttachments();
      };
    });
    strip.querySelectorAll('[data-edit-att]').forEach((b) => {
      b.onclick = () => {
        const aid = b.dataset.editAtt;
        const att = state.pendingAttachments.find((x) => x.id === aid);
        if (!att || !window.PolyOfficeAnnotator) return;
        window.PolyOfficeAnnotator.open({
          imageUrl: att.url,
          filename: att.name,
          isEn,
          esc,
          onSave: async (dataUrl) => {
            const baseNm = String(att.name || 'annotated.png').replace(/\.[^.]+$/, '');
            const res = await api('/api/attachments/upload', {
              method: 'POST',
              body: {
                project: state.project,
                filename: `${baseNm}-duzenli.png`,
                mime: 'image/png',
                data_b64: dataUrl,
              },
            });
            if (res?.attachment) {
              const idx = state.pendingAttachments.findIndex((x) => x.id === aid);
              if (idx >= 0) state.pendingAttachments[idx] = res.attachment;
              else state.pendingAttachments.push(res.attachment);
              renderPendingAttachments();
              toast(isEn ? 'Annotated image saved!' : 'Düzenlenmiş görsel güncellendi!', 'ok', 2600);
            }
          },
        });
      };
    });
  }

  function syncComposerLinkChips() {
    const tray = $('composerLinkTray');
    const inp = $('goalInput');
    if (!tray || !inp) return;
    const urls = extractUrls(inp.value || '');
    if (!urls.length) {
      tray.innerHTML = '';
      tray.classList.add('hidden');
      return;
    }
    tray.classList.remove('hidden');
    tray.innerHTML = urls
      .slice(0, 6)
      .map((u) => {
        let lbl = u.replace(/^https?:\/\//i, '');
        if (lbl.length > 48) lbl = lbl.slice(0, 45) + '…';
        return `<a class="composer-link-chip" href="${esc(u)}" target="_blank" rel="noopener noreferrer" title="${esc(u)}">🔗 ${esc(lbl)} ↗</a>`;
      })
      .join('');
  }

  async function uploadAttachmentFile(file) {
    if (!file) return;
    if (state.pendingAttachments.length >= 5) {
      return toast(curLang() === 'en' ? 'Maximum 5 attachments per message.' : 'Mesaj başına en fazla 5 dosya eklenebilir.', 'warn');
    }
    if (file.size > 40 * 1024 * 1024) {
      return toast(curLang() === 'en' ? 'File exceeds the 40 MB limit.' : 'Dosya 40 MB sınırını aşıyor.', 'err');
    }
    const dataUrl = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || ''));
      reader.onerror = () => reject(new Error('Dosya okunamadı.'));
      reader.readAsDataURL(file);
    });
    const fallbackName = file.type?.startsWith('image/')
      ? `screenshot-${Date.now()}.${(file.type.split('/')[1] || 'png').replace('jpeg', 'jpg')}`
      : `file-${Date.now()}.txt`;
    const res = await api('/api/attachments/upload', {
      method: 'POST',
      body: {
        project: state.project,
        filename: file.name || fallbackName,
        mime: file.type || '',
        data_b64: dataUrl,
      },
    });
    if (res?.attachment) {
      state.pendingAttachments.push(res.attachment);
      renderPendingAttachments();
    }
  }

  async function handleAttachFiles(fileList) {
    const files = Array.from(fileList || []);
    if (!files.length) return;
    let added = 0;
    for (const f of files) {
      if (state.pendingAttachments.length >= 5) break;
      try {
        await uploadAttachmentFile(f);
        added += 1;
      } catch (err) {
        toast(err.message || 'Dosya eklenemedi.', 'err', 5500);
      }
    }
    if (added > 0) {
      toast(
        curLang() === 'en' ? `${added} file(s) attached.` : `${added} dosya eklendi.`,
        'ok',
        2200
      );
    }
  }

  async function sendDirectChat() {
    const text = $('goalInput').value.trim();
    const sentAtts = state.pendingAttachments.slice();
    if (!text && !sentAtts.length) return toast('Önce mesajını yaz veya dosya ekle.', 'warn');
    if (!state.activeChatId) await createNewChat('chat');
    const cidCheck = state.activeChatId;
    if (state.directChatStreaming[cidCheck] || state.agentStreaming[cidCheck]) {
      return toast('Bu sohbette zaten yanıt üretiliyor; bitmesini bekleyin veya Durdur butonunu kullanın.', 'warn');
    }
    const mc = selectedManagerChoice();
    const acc = accountById(mc.account_id);
    if (!acc) return toast('Seçilen sağlayıcı hesabı bulunamadı.', 'err');

    if (acc.is_paid_api) {
      const ok = await confirmModal(
        'Ücretli API Sohbet Onayı',
        `<p><strong>${esc(acc.label)}</strong> · <span class="mono">${esc(mc.model)}</span> ücretli API üzerinden tekli sohbet turu çalıştırılacak.</p>`,
        'Gönder',
        'btn-primary'
      );
      if (!ok) return;
    }

    const displayText = text || (curLang() === 'en' ? 'Inspect the attached file(s).' : 'Ekli dosya/görselleri incele.');
    $('goalInput').value = '';
    autoSizeGoalInput();
    syncComposerLinkChips();
    state.pendingAttachments = [];
    renderPendingAttachments();
    const cid = state.activeChatId;
    const tmpId = `tmp-u-${Date.now()}`;
    if (state.activeChat && state.activeChat.id === cid) {
      state.activeChat.messages.push({
        id: tmpId,
        role: 'user',
        content: displayText,
        mode: 'chat',
        meta: sentAtts.length ? { attachments: sentAtts } : {},
        created_at: Math.floor(Date.now() / 1000),
      });
    }
    delete state.chatErrors[cid];
    state.directChatStreaming[cid] = {
      askId: 'pending',
      text: '',
      thinking: '',
      model: mc.model,
      effort: mc.effort,
      accountLabel: acc.label,
      startedAt: Date.now(),
    };
    syncStreamingStopButtons(cid);
    setOfficeSubTab('chat');
    renderChatThread();
    scrollChatToBottom(true);

    const sentMentions = extractActiveMentionedFiles(text, state.composerMentionedFiles);
    state.composerMentionedFiles = [];
    try {
      const res = await api(`/api/chats/${encodeURIComponent(cid)}/send`, {
        method: 'POST',
        body: {
          project: state.project,
          content: text,
          attachments: sentAtts.map((a) => a.id),
          mentioned_files: sentMentions,
          account_id: mc.account_id,
          model: mc.model,
          effort: mc.effort,
          skills: state.activeChat?.skills || [],
          include_files: $('chkIncludeFiles').checked,
          allow_paid_api: Boolean(acc.is_paid_api),
          use_brain: isBrainEnabled(),
          token_mode: currentTokenMode(),
          language: curLang(),
          confirmed: true,
        },
      });
      if ((res.missing_mentions || []).length) {
        toast(`Bulunamayan veya okunamayan @dosya: ${res.missing_mentions.join(', ')}`, 'warn', 6000);
      }
      if (res.user_message && state.activeChat && state.activeChat.id === cid) {
        const list = state.activeChat.messages || [];
        const tidx = list.findIndex((m) => m.id === tmpId);
        if (tidx >= 0) list[tidx] = res.user_message;
        else if (!list.some((m) => m.id === res.user_message.id)) list.push(res.user_message);
      }
      if (state.directChatStreaming[cid] && res.ask_id) {
        state.directChatStreaming[cid].askId = res.ask_id;
      }
      if ((res.skipped_skills || []).length) {
        const whyMap = {
          skill_size: '5.5 KB boyut sınırını aşıyor',
          context_budget: 'toplam Skill bağlam bütçesi doldu',
          not_approved_or_archived: 'onaylı değil veya arşivli',
          integrity_mismatch: 'bütünlük doğrulanamadı',
          credential_blocked: 'hassas anahtar/sır içeriyor',
        };
        const msg = res.skipped_skills.map((x) => `${x.name} (${whyMap[x.reason] || x.reason})`).join(', ');
        toast(`Bazı Skill'ler eklenmedi: ${msg}`, 'warn', 6500);
      }
    } catch (err) {
      delete state.directChatStreaming[cid];
      if (state.activeChat && state.activeChat.id === cid) {
        state.activeChat.messages = (state.activeChat.messages || []).filter((m) => m.id !== tmpId);
      }
      if (!$('goalInput').value.trim()) {
        $('goalInput').value = text;
        autoSizeGoalInput();
      }
      if (sentAtts.length && !state.pendingAttachments.length) {
        state.pendingAttachments = sentAtts;
        renderPendingAttachments();
      }
      syncStreamingStopButtons(cid);
      toast(err.message, 'err', 6000);
      renderChatThread();
    }
  }

  async function sendAgentTurn() {
    const text = $('goalInput').value.trim();
    const sentAtts = state.pendingAttachments.slice();
    if (!text && !sentAtts.length) return toast('Önce Agent görevini yaz veya dosya ekle.', 'warn');
    if (!state.activeChatId) await createNewChat('agent');
    const cidCheck = state.activeChatId;
    if (state.directChatStreaming[cidCheck] || state.agentStreaming[cidCheck]) {
      return toast('Bu sohbette zaten yanıt üretiliyor; bitmesini bekleyin veya Durdur butonunu kullanın.', 'warn');
    }
    const mc = selectedManagerChoice();
    const acc = accountById(mc.account_id);
    if (!acc) return toast('Seçilen sağlayıcı hesabı bulunamadı.', 'err');

    if (acc.is_paid_api) {
      const ok = await confirmModal(
        'Ücretli API Agent Onayı',
        `<p><strong>${esc(acc.label)}</strong> · <span class="mono">${esc(mc.model)}</span> ücretli API üzerinden çok adımlı Agent görevi çalıştırılacak.</p>`,
        'Başlat',
        'btn-emerald'
      );
      if (!ok) return;
    }

    const displayText = text || (curLang() === 'en' ? 'Inspect the attached file(s).' : 'Ekli dosya/görselleri incele.');
    $('goalInput').value = '';
    autoSizeGoalInput();
    syncComposerLinkChips();
    state.pendingAttachments = [];
    renderPendingAttachments();
    const cid = state.activeChatId;
    const tmpId = `tmp-a-${Date.now()}`;
    if (state.activeChat && state.activeChat.id === cid) {
      state.activeChat.messages.push({
        id: tmpId,
        role: 'user',
        content: displayText,
        mode: 'agent',
        meta: sentAtts.length ? { attachments: sentAtts } : {},
        created_at: Math.floor(Date.now() / 1000),
      });
    }
    state.agentStreaming[cid] = {
      runId: 'pending',
      steps: [],
      text: '',
      thinking: '',
      model: mc.model,
      effort: mc.effort,
      accountLabel: acc.label,
      startedAt: Date.now(),
    };
    syncStreamingStopButtons(cid);
    setOfficeSubTab('chat');
    renderChatThread();
    scrollChatToBottom(true);

    const sentAgMentions = extractActiveMentionedFiles(text, state.composerMentionedFiles);
    state.composerMentionedFiles = [];
    try {
      const res = await api(`/api/chats/${encodeURIComponent(cid)}/agent`, {
        method: 'POST',
        body: {
          project: state.project,
          content: text,
          attachments: sentAtts.map((a) => a.id),
          mentioned_files: sentAgMentions,
          account_id: mc.account_id,
          model: mc.model,
          effort: mc.effort,
          max_steps: Number($('agentStepsSelect')?.value || 10),
          skills: state.activeChat?.skills || [],
          include_files: $('chkIncludeFiles').checked,
          allow_web: Boolean($('chkAllowWeb')?.checked),
          allow_cmd: Boolean($('chkAllowCmd')?.checked),
          require_approval: Boolean($('chkRequireApproval')?.checked),
          allowed_root_ids: getScopedAgentRootIds(cid),
          allow_paid_api: Boolean(acc.is_paid_api),
          use_brain: isBrainEnabled(),
          token_mode: currentTokenMode(),
          language: curLang(),
          confirmed: true,
        },
      });
      if ((res.missing_mentions || []).length) {
        toast(`Bulunamayan veya okunamayan @dosya: ${res.missing_mentions.join(', ')}`, 'warn', 6000);
      }
      if (res.user_message && state.activeChat && state.activeChat.id === cid) {
        const list = state.activeChat.messages || [];
        const tidx = list.findIndex((m) => m.id === tmpId);
        if (tidx >= 0) list[tidx] = res.user_message;
        else if (!list.some((m) => m.id === res.user_message.id)) list.push(res.user_message);
      }
      if (state.agentStreaming[cid] && res.run_id) {
        state.agentStreaming[cid].runId = res.run_id;
      }
    } catch (err) {
      delete state.agentStreaming[cid];
      if (state.activeChat && state.activeChat.id === cid) {
        state.activeChat.messages = (state.activeChat.messages || []).filter((m) => m.id !== tmpId);
      }
      if (!$('goalInput').value.trim()) {
        $('goalInput').value = text;
        autoSizeGoalInput();
      }
      if (sentAtts.length && !state.pendingAttachments.length) {
        state.pendingAttachments = sentAtts;
        renderPendingAttachments();
      }
      syncStreamingStopButtons(cid);
      toast(err.message, 'err', 6000);
      renderChatThread();
    }
  }

  async function pauseAgentTurn() {
    if (!state.activeChatId) return;
    try {
      await api(`/api/chats/${encodeURIComponent(state.activeChatId)}/pause`, { method: 'POST', body: {} });
      toast(t('turn.pausing_toast'), 'warn', 3600);
    } catch (err) {
      toast(err.message, 'err', 5000);
    }
  }

  async function resumePausedAgent(messageId) {
    if (!state.activeChatId || !state.project || !messageId) return;
    const cid = state.activeChatId;
    if (state.directChatStreaming[cid] || state.agentStreaming[cid]) {
      return toast(t('turn.agent_running'), 'warn');
    }
    const msg = (state.activeChat?.messages || []).find((m) => m.id === messageId);
    const ckpt = msg?.meta?.agent_checkpoint || {};
    state.agentStreaming[cid] = {
      runId: 'pending',
      steps: Array.isArray(ckpt.steps) ? [...ckpt.steps] : [],
      text: '',
      thinking: '',
      model: ckpt.model || msg?.model || 'Agent',
      effort: ckpt.effort || 'medium',
      accountLabel: msg?.account_label || '',
    };
    syncStreamingStopButtons(cid);
    renderChatThread();
    scrollChatToBottom(true);
    try {
      const res = await api(`/api/chats/${encodeURIComponent(cid)}/agent/resume`, {
        method: 'POST',
        body: {
          project: state.project,
          message_id: messageId,
          allow_paid_api: $('chkAllowPaid').checked,
          language: curLang(),
          confirmed: true,
        },
      });
      if (res.user_message && state.activeChat && state.activeChat.id === cid) {
        const list = state.activeChat.messages || [];
        const tidx = list.findIndex((m) => m.id === tmpId);
        if (tidx >= 0) list[tidx] = res.user_message;
        else if (!list.some((m) => m.id === res.user_message.id)) list.push(res.user_message);
      }
      if (state.agentStreaming[cid] && res.run_id) {
        state.agentStreaming[cid].runId = res.run_id;
      }
      toast(t('turn.resumed_toast'), 'ok', 3000);
    } catch (err) {
      delete state.agentStreaming[cid];
      syncStreamingStopButtons(cid);
      toast(err.message, 'err', 6000);
      renderChatThread();
    }
  }

  async function closePausedAgent(messageId) {
    if (!state.activeChatId || !state.project || !messageId) return;
    try {
      const res = await api(`/api/chats/${encodeURIComponent(state.activeChatId)}/agent/close`, {
        method: 'POST',
        body: { project: state.project, message_id: messageId },
      });
      if (res.chat) {
        state.activeChat = res.chat;
        renderChatThread();
      }
      toast(t('turn.closed_toast'), 'ok', 3000);
    } catch (err) {
      toast(err.message, 'err', 5000);
    }
  }

  async function pauseJob(jobId) {
    if (!jobId) return;
    try {
      await api(`/api/jobs/${encodeURIComponent(jobId)}/pause`, { method: 'POST', body: {} });
      toast(t('turn.pausing_toast'), 'warn', 3600);
    } catch (err) {
      toast(err.message, 'err', 5000);
    }
  }

  async function resumeJob(jobId) {
    if (!jobId) return;
    try {
      await api(`/api/jobs/${encodeURIComponent(jobId)}/resume`, {
        method: 'POST',
        body: { allow_paid_api: $('chkAllowPaid').checked, confirmed: true },
      });
      toast(t('turn.resumed_toast'), 'ok', 3200);
      await loadJobs(jobId);
    } catch (err) {
      toast(err.message, 'err', 5500);
    }
  }

  async function terminateJob(jobId) {
    if (!jobId) return;
    try {
      await api(`/api/jobs/${encodeURIComponent(jobId)}/terminate`, { method: 'POST', body: {} });
      toast(t('turn.closed_toast'), 'ok', 3200);
      await loadJobs(jobId);
      if (state.activeChatId) await selectChat(state.activeChatId, { silent: true, keepDraft: true });
    } catch (err) {
      toast(err.message, 'err', 5000);
    }
  }

  async function quickApplyAllArtifacts(jobId) {
    if (!jobId || !state.project) return;
    try {
      const detail = await api(`/api/jobs/${encodeURIComponent(jobId)}`);
      const paths = (detail.artifacts || []).map((a) => a.path);
      if (!paths.length) return;
      const ok = await confirmModal(
        t('turn.apply_all_ws'),
        `<p><strong>${paths.length}</strong> → <span class="mono">${esc(state.project)}</span></p>
         <div class="confirm-team-list mono">${paths.map((p) => `<div>• ${esc(p)}</div>`).join('')}</div>`,
        t('turn.confirm_btn'),
        'btn-emerald'
      );
      if (!ok) return;
      const res = await api(`/api/jobs/${encodeURIComponent(jobId)}/artifacts/publish`, {
        method: 'POST',
        body: { project: state.project, paths, confirmed: true },
      });
      toast(t('turn.apply_all_ok', { n: (res.written || []).length }), 'ok', 4200);
      await loadFiles();
      await loadJobs(jobId);
    } catch (err) {
      toast(err.message, 'err', 5500);
    }
  }

  function renderChatThread() {
    const sec = $('chatThreadSection');
    const list = $('chatThreadList');
    const emptyEl = $('chatEmptyWelcome');
    if (!sec || !list) return;
    const chat = state.activeChat;
    const stream = chat ? state.directChatStreaming[chat.id] : null;
    const agentStream = chat ? state.agentStreaming[chat.id] : null;
    const planning = state.activePlanning;
    const hasPendingDraft = Boolean(state.draft && !state.draftStarted);
    const msgs = chat?.messages || [];

    if ($('chatThreadMeta')) {
      const totalCnt = Number(chat?.message_count || msgs.length);
      $('chatThreadMeta').textContent = totalCnt > msgs.length ? `${msgs.length}/${totalCnt}` : String(msgs.length);
    }

    if (!msgs.length && !stream && !agentStream && !planning && !hasPendingDraft) {
      sec.classList.add('hidden');
      if (emptyEl) emptyEl.classList.remove('hidden');
      return;
    }
    if (emptyEl) emptyEl.classList.add('hidden');
    sec.classList.remove('hidden');

    const rawByMsg = {};
    const lastIdx = msgs.length - 1;
    const loadOlderHtml =
      chat?.has_more && chat?.next_before_rowid
        ? `<div style="display:flex;justify-content:center;padding:4px 0 12px;">
             <button type="button" id="btnLoadOlderMsgs" class="btn btn-sm btn-ghost">${esc(t('chat.load_older', { n: msgs.length }))}</button>
           </div>`
        : '';
    let html =
      loadOlderHtml +
      msgs
      .map((m, idx) => {
        if (m.role === 'user') {
          const uMode = m.mode === 'team' ? t('turn.mode_team_u') : m.mode === 'agent' ? t('turn.mode_agent_u') : t('turn.mode_chat_u');
          const userAtts = Array.isArray(m.meta?.attachments) ? m.meta.attachments : [];
          const attHtml = userAtts.length
            ? `<div class="msg-attachments-row">${userAtts
                .map((a) => {
                  if (a.kind === 'image') {
                    return `<a href="${esc(a.url)}" target="_blank" rel="noopener" class="msg-att-chip is-img"><img class="msg-att-thumb" src="${esc(a.url)}" alt="${esc(a.name)}" /><span>${esc(a.name)}</span></a>`;
                  }
                  if (a.kind === 'audio') {
                    return `<div class="msg-media-card"><span class="muted-sm">🎵 ${esc(a.name)}</span><audio class="msg-media-audio" controls preload="metadata" src="${esc(a.url)}"></audio></div>`;
                  }
                  if (a.kind === 'video') {
                    return `<div class="msg-media-card"><span class="muted-sm">🎬 ${esc(a.name)}</span><video class="msg-media-video" controls preload="metadata" src="${esc(a.url)}"></video></div>`;
                  }
                  return `<a href="${esc(a.url)}" target="_blank" rel="noopener" class="msg-att-chip">${attachmentKindIcon(a)} ${esc(a.name)}${a.extracted_chars ? ` <span class="muted-sm">(${fmtNum(a.extracted_chars)} krk)</span>` : ''}</a>`;
                })
                .join('')}</div>`
            : '';
          return `
            <div class="chat-turn-user">
              <div class="chat-turn-user-meta">
                <span>${esc(t('turn.you'))} · ${esc(uMode)}</span>
                <span>${fmtTime(m.created_at)}</span>
              </div>
              <div>${formatUserTextWithLinks(m.content)}</div>
              ${attHtml}
            </div>`;
        }

        const isCurrentJob = Boolean(m.job_id && state.currentJob && state.currentJob.id === m.job_id);
        let displayContent = m.content;
        let stepsHtml = '';
        let filesHtml = '';
        let liveClass = '';
        const shortK = (v) => (v >= 1000 ? `${(v / 1000).toFixed(1)}K` : String(v));
        const durMs = Number(m.meta?.duration_ms || 0);
        const durText = durMs >= 1000 ? `${(durMs / 1000).toFixed(1)}s` : durMs > 0 ? `${durMs}ms` : '';
        const cachedTok = Number(m.usage?.cached_tokens || 0);
        const cacheHint = cachedTok > 0 ? ` (${shortK(cachedTok)} ${curLang() === 'en' ? 'cached' : 'önbellek'})` : '';
        let tokText = m.usage?.total_tokens ? `${fmtNum(m.usage.total_tokens)} tok${cacheHint}` : '';
        if (durText) tokText = tokText ? `${durText} · ${tokText}` : durText;
        const acc = accountById(m.account_id);
        const billingTag =
          acc?.kind === 'ollama_local'
            ? 'Yerel · 0 İnternet'
            : acc && !acc.is_paid_api && acc.kind !== 'mock'
            ? 'Abonelik (0 TL API)'
            : acc?.is_paid_api
            ? 'Ücretli API'
            : '';
        const msgSkills = Array.isArray(m.meta?.skills) ? m.meta.skills : [];
        const msgSkillsHtml = msgSkills.length
          ? `<span class="chat-turn-skills-row">${msgSkills.map((sn) => `<span class="msg-skill-badge" title="Bu yanıtta aktif Skill">✦ ${esc(sn)}</span>`).join('')}</span>`
          : '';
        const failoverBadgeHtml = m.meta?.failover_to
          ? `<span class="pill pill-amber" title="${esc(m.meta.failover_from + ' → ' + m.meta.failover_to)}">🔁 ${esc(m.meta.failover_to)}</span>`
          : '';
        const brainNotesUsed = Array.isArray(m.meta?.brain_notes) ? m.meta.brain_notes : [];
        const brainBypassed = Boolean(m.meta?.brain_bypassed);
        const brainAuto = Array.isArray(m.meta?.brain_auto_captured) ? m.meta.brain_auto_captured : [];
        const brainBranches = Array.isArray(m.meta?.brain_branches) ? m.meta.brain_branches : [];
        const brainTip = brainBranches.length
          ? `${brainNotesUsed.map((b) => b.title).join(', ')} · ${brainBranches.join(' | ')}`
          : brainNotesUsed.map((b) => b.title).join(', ');
        const brainBadgeHtml = brainBypassed
          ? `<span class="pill pill-muted">${esc(t('turn.brain_bypassed'))}</span>`
          : (brainNotesUsed.length
              ? `<span class="msg-brain-badge" title="${esc(brainTip)}">◈ ${esc(t('nav.brain'))} (${brainNotesUsed.length})</span>`
              : '') +
            (brainAuto.length
              ? `<button type="button" class="msg-brain-auto-badge" data-jump-brain="1" title="${esc(brainAuto.map((x) => x.title).join(', '))}">${esc(t('turn.brain_learned', { n: brainAuto.length }))}</button>`
              : '');
        const agentSteps = Array.isArray(m.meta?.agent_steps) ? m.meta.agent_steps : [];
        const agentBackups = Array.isArray(m.meta?.agent_backups) ? m.meta.agent_backups : [];
        const wsFiles = Array.isArray(m.meta?.workspace_files) ? m.meta.workspace_files : [];
        const agentPaused = Boolean(m.meta?.agent_paused);
        let agentStepsHtml = '';
        if (agentSteps.length) {
          agentStepsHtml = renderToolStepsTimeline(agentSteps, { isLive: false });
        }
        let wsFilesHtml = '';
        if (wsFiles.length) {
          wsFilesHtml = `
            <div class="ws-files-bar">
              <span class="muted-sm" style="font-weight:700;color:#6ee7b7;width:100%;">${esc(t('turn.ws_files_title'))}</span>
              ${wsFiles
                .map(
                  (p) =>
                    `<button type="button" class="ws-file-chip" data-open-ws-file="${esc(p)}" title="${esc(t('turn.open_editor'))}">📄 ${esc(p)} <span class="muted-sm">→</span></button>`
                )
                .join('')}
            </div>`;
        }
        let agentPausedHtml = '';
        if (agentPaused) {
          agentPausedHtml = `
            <div class="paused-task-banner">
              <span class="paused-task-msg"><strong>${esc(t('turn.agent_paused_badge'))}</strong> — ${esc(t('turn.paused_agent_desc'))}</span>
              <div class="paused-task-actions">
                <button type="button" class="btn btn-sm btn-emerald" data-resume-agent="${esc(m.id)}">${esc(t('turn.resume_btn'))}</button>
                <button type="button" class="btn btn-sm btn-danger" data-close-agent="${esc(m.id)}">${esc(t('turn.close_btn'))}</button>
              </div>
            </div>`;
        }
        let agentBackupsHtml = '';
        if (agentBackups.length) {
          agentBackupsHtml = `
            <div class="agent-chat-backups">
              <span class="muted-sm" style="font-weight:700;color:#6ee7b7;">${esc(t('turn.pc_files_title'))}</span>
              ${agentBackups
                .map((b) => {
                  const isUndone = Boolean(state.undoneBackupIds[b.backup_id]);
                  return `
                    <div class="agent-chat-bak-row">
                      <span class="mono" style="color:var(--text-primary);word-break:break-all;">📄 ${esc(b.path)}</span>
                      <button type="button" class="btn btn-sm ${isUndone ? 'btn-ghost' : 'btn-secondary'}" data-undo-bak="${esc(b.backup_id)}" ${isUndone ? 'disabled' : ''}>${esc(isUndone ? t('turn.undone') : t('turn.undo'))}</button>
                    </div>`;
                })
                .join('')}
            </div>`;
        }

        let jobCtrlHeaderHtml = '';
        let jobPausedBannerHtml = '';
        if (isCurrentJob) {
          const j = state.currentJob;
          if (j.is_active) {
            liveClass = 'is-live';
            jobCtrlHeaderHtml = `
              <button type="button" class="copy-out-btn" style="color:#fcd34d;border-color:rgba(245,158,11,0.45);" data-pause-job="${esc(j.id)}">${esc(t('live.pause'))}</button>
              <button type="button" class="copy-out-btn" style="color:#fda4af;border-color:rgba(244,63,94,0.45);" data-terminate-job="${esc(j.id)}">${esc(t('live.terminate'))}</button>`;
          } else if (j.state === 'paused' || j.state === 'quota_paused') {
            const pDesc = j.state === 'quota_paused' ? t('turn.quota_job_desc') : t('turn.paused_job_desc');
            jobPausedBannerHtml = `
              <div class="paused-task-banner">
                <span class="paused-task-msg"><strong>${esc(stateLabel(j.state))}</strong> — ${esc(pDesc)}</span>
                <div class="paused-task-actions">
                  <button type="button" class="btn btn-sm btn-emerald" data-resume-job="${esc(j.id)}">${esc(t('turn.resume_btn'))}</button>
                  <button type="button" class="btn btn-sm btn-danger" data-terminate-job="${esc(j.id)}">${esc(t('turn.close_btn'))}</button>
                </div>
              </div>`;
          }
          const primary = extractPrimaryAnswer(j);
          if (primary.text) displayContent = primary.text;
          const tb = tokenBreakdownForJob(j);
          tokText = tb.label;
          const liveMap = state.liveStreamByNode[j.id] || {};
          const actMap = state.liveNodeActivity[j.id] || {};
          stepsHtml = `<div class="live-team-progress-slot" data-live-job-id="${esc(j.id)}">${renderTeamProgressCard(j, liveMap, actMap, tb)}</div>`;
          const arts = j.artifacts || [];
          if (arts.length) {
            filesHtml = `<div class="home-answer-files">
              <span class="muted-sm" style="font-weight:600;">${esc(t('turn.generated_files'))}</span>
              ${arts
                .map(
                  (a) =>
                    `<button type="button" class="home-file-chip" data-art-job="${esc(j.id)}" data-art-open="${esc(a.path)}">📄 ${esc(a.path)} <span class="muted-sm">(${(a.bytes / 1024).toFixed(1)} KB)</span></button>`
                )
                .join('')}
              <button type="button" class="btn btn-sm btn-emerald" data-apply-all-job="${esc(j.id)}">${esc(t('turn.apply_all_ws'))}</button>
            </div>`;
          }
        }

        rawByMsg[m.id] = displayContent;
        const mMeta = m.meta || {};
        const repMod = String(mMeta.reported_model || '').trim();
        const planMod = String(mMeta.planned_model || m.model || '').trim();
        const dispModId = repMod || m.model || planMod;
        const fam = inferModelFamily(dispModId, 'gemini');
        const { base } = stripTierSuffix(dispModId || '');
        const modelTitle = base ? prettyModelName(base) : m.mode === 'team' ? t('turn.mode_team') : 'AI';
        const isEnMsg = curLang() === 'en';
        let modelNoteHtml = '';
        if (mMeta.model_changed && planMod) {
          modelNoteHtml = `<span class="pill pill-sky mono" title="${esc(planMod)} → ${esc(repMod)}">${isEnMsg ? 'planned' : 'plan'}: ${esc(planMod)}</span>`;
        } else if (mMeta.model_confirmed === false && m.mode === 'team') {
          modelNoteHtml = `<span class="pill pill-amber">${isEnMsg ? 'Model unreported' : 'Model bildirilmedi'}</span>`;
        }
        const jobInfoForMsg = m.job_id
          ? (state.jobDetails?.[m.job_id] || (state.jobs || []).find((j) => j && j.id === m.job_id) || null)
          : null;
        const teamModeLabel = m.mode === 'team' ? formatTeamSummaryTag(mMeta, jobInfoForMsg) : '';
        const thinkHtml = m.thinking
          ? `<details class="thinking-details" style="margin:10px 16px 0;"><summary>${esc(t('turn.thinking'))}</summary><pre>${esc(m.thinking)}</pre></details>`
          : '';

        // Fold very long OLDER messages neatly so the latest reply is always immediately clear
        const isOlderLong = idx < lastIdx && !stream && displayContent.length > 1400 && !state.expandedMsgIds[m.id];
        const expandBar = isOlderLong
          ? `<div class="chat-expand-bar"><button type="button" class="btn btn-sm btn-ghost" data-expand-msg="${esc(m.id)}">${esc(t('turn.expand_older'))} (${(displayContent.length / 1024).toFixed(1)} KB)</button></div>`
          : '';

        return `
          <article class="chat-turn-assistant ${liveClass} ${isOlderLong ? 'is-older-collapsed' : ''}" data-msgid="${esc(m.id)}">
            <div class="chat-turn-head">
              <div class="chat-turn-id">
                <span class="chat-model-badge"><span class="mp-dot fam-${esc(fam)}"></span>${esc(modelTitle)}</span>
                ${modelNoteHtml}
                ${m.account_label ? `<span class="muted-sm">· ${esc(m.account_label)}</span>` : ''}
                <span class="chat-mode-tag ${m.mode === 'chat' ? 'mode-chat' : m.mode === 'agent' ? 'mode-agent' : 'mode-team'}">${esc(m.mode === 'chat' ? t('turn.mode_chat') : m.mode === 'agent' ? t('turn.mode_agent') : teamModeLabel)}</span>
                ${agentPaused ? `<span class="pill pill-amber">${esc(t('turn.agent_paused_badge'))}</span>` : ''}
                ${failoverBadgeHtml}
                ${msgSkillsHtml}
                ${brainBadgeHtml}
                ${billingTag ? `<span class="muted-sm">· ${esc(billingTag)}</span>` : ''}
                ${tokText ? `<span class="muted-sm">· ${esc(tokText)}</span>` : ''}
              </div>
              <div class="chat-turn-actions">
                ${jobCtrlHeaderHtml}
                <button type="button" class="copy-out-btn" data-regen-msg="${esc(m.id)}" title="${isEnMsg ? 'Regenerate with currently selected model' : 'Şu an seçili modelle yeniden üret'}">↻ ${isEnMsg ? 'Retry' : 'Tekrar'}</button>
                <button type="button" class="copy-out-btn" data-fork-msg="${esc(m.id)}" title="${isEnMsg ? 'Fork chat from this turn into a new branch' : 'Sohbeti bu adımdan yeni bir dala ayır (Fork)'}">⑂ ${isEnMsg ? 'Fork' : 'Dal'}</button>
                <button type="button" class="copy-out-btn" data-brain-msg="${esc(m.id)}">${esc(t('turn.distill'))}</button>
                <button type="button" class="copy-out-btn" data-pin-msg="${esc(m.id)}">${esc(t('turn.pin'))}</button>
                <button type="button" class="copy-out-btn" data-copy-msg="${esc(m.id)}">${esc(t('turn.copy'))}</button>
                ${m.job_id ? `<button type="button" class="copy-out-btn" data-open-job="${esc(m.job_id)}">${esc(t('turn.live_flow'))}</button>` : ''}
              </div>
            </div>
            ${stepsHtml}
            ${agentStepsHtml}
            ${thinkHtml}
            <div class="chat-turn-body output-block-body">${formatRichText(displayContent)}</div>
            ${expandBar}
            ${agentPausedHtml}
            ${jobPausedBannerHtml}
            ${wsFilesHtml}
            ${agentBackupsHtml}
            ${filesHtml}
          </article>`;
      })
      .join('');

    if (stream) {
      const fam = inferModelFamily(stream.model, 'gemini');
      const { base } = stripTierSuffix(stream.model || '');
      const liveSecs = stream.startedAt ? Math.max(0, Math.floor((Date.now() - stream.startedAt) / 1000)) : 0;
      html += `
        <article id="liveDirectStreamCard" class="chat-turn-assistant is-live">
          <div class="chat-turn-head">
            <div class="chat-turn-id">
              <span class="home-answer-dot running"></span>
              <span class="chat-model-badge"><span class="mp-dot fam-${esc(fam)}"></span>${esc(prettyModelName(base || stream.model || 'AI'))}</span>
              ${stream.accountLabel ? `<span class="muted-sm">· ${esc(stream.accountLabel)}</span>` : ''}
              <span class="pill pill-sky">${esc(t('turn.replying'))}${liveSecs > 0 ? ` · ${liveSecs}s` : ''}</span>
            </div>
          </div>
          ${stream.thinking ? `<details class="thinking-details" style="margin:10px 16px 0;" open><summary>${esc(t('turn.thinking_live'))}</summary><pre>${esc(stream.thinking)}</pre></details>` : ''}
          <div class="chat-turn-body output-block-body">${formatRichText(stream.text || t('turn.model_replying'))}</div>
        </article>`;
    }

    if (agentStream) {
      const fam = inferModelFamily(agentStream.model, 'gemini');
      const { base } = stripTierSuffix(agentStream.model || '');
      const liveFocusHtml = renderLiveFocusBar({
        focus: agentStream.focus || extractThoughtHeadline(agentStream.thinking),
        step: agentStream.currentStep || agentStream.steps.length,
        maxSteps: agentStream.maxSteps,
        isLive: true,
      });
      const liveStepsHtml = renderToolStepsTimeline(agentStream.steps, { isLive: true });
      const cleanAgentBody = stripToolCallProtocol(agentStream.text || '');
      html += `
        <article id="liveAgentStreamCard" class="chat-turn-assistant is-live">
          <div class="chat-turn-head">
            <div class="chat-turn-id">
              <span class="home-answer-dot running"></span>
              <span class="chat-model-badge"><span class="mp-dot fam-${esc(fam)}"></span>${esc(prettyModelName(base || agentStream.model || 'Agent'))}</span>
              ${agentStream.accountLabel ? `<span class="muted-sm">· ${esc(agentStream.accountLabel)}</span>` : ''}
              <span class="chat-mode-tag mode-agent">${esc(t('turn.agent_running'))}</span>
            </div>
          </div>
          <div class="live-agent-focus-slot">${liveFocusHtml}</div>
          <div class="live-agent-steps-slot">${liveStepsHtml}</div>
          ${agentStream.thinking ? `<details class="thinking-details" style="margin:10px 16px 0;" open><summary>💭 ${esc(t('turn.thinking_live'))}</summary><pre>${esc(agentStream.thinking)}</pre></details>` : ''}
          <div class="chat-turn-body output-block-body">${formatRichText(cleanAgentBody || t('turn.agent_working'))}</div>
        </article>`;
    }

    if (planning) {
      const elapsedS = Math.max(0, Math.floor((Date.now() - (planning.startedAt || Date.now())) / 1000));
      const { base: pBase } = stripTierSuffix(planning.model || '');
      const isEn = curLang() === 'en';
      html += `
        <div class="chat-turn-user">
          <div class="chat-turn-user-meta">
            <span>${esc(t('turn.you'))} · ⚡ ${isEn ? 'Team Plan Request' : 'Ekip Planı İsteği'}</span>
            <span>${fmtTime(Math.floor((planning.startedAt || Date.now()) / 1000))}</span>
          </div>
          <div>${formatUserTextWithLinks(planning.goal)}</div>
        </div>
        <div class="plan-live-card" id="livePlanningCard">
          <div class="plan-live-head">
            <div class="plan-live-title">
              <span class="home-answer-dot running"></span>
              <span>${isEn ? 'Manager AI is building the team & parallel DAG plan…' : 'Yönetici AI ekip ve paralel DAG planı oluşturuyor…'}</span>
            </div>
            <div class="plan-live-meta">
              <span class="pill pill-sky">${esc(prettyModelName(pBase || planning.model || 'Manager'))}</span>
              ${planning.accountLabel ? `<span>· ${esc(planning.accountLabel)}</span>` : ''}
              <span id="livePlanTimerEl" class="plan-live-timer">${elapsedS}s</span>
            </div>
          </div>
          <div id="livePlanStreamEl" class="plan-live-stream">${esc(planning.preview || planning.stage || (isEn ? 'Analyzing skills, models, and project context…' : 'Skill, model havuzu ve proje bağlamı analiz ediliyor…'))}</div>
          <div class="plan-live-actions">
            <button type="button" id="btnFallbackLocalPlan" class="btn btn-sm btn-ghost">⚡ ${isEn ? 'Switch to Instant Local Plan' : 'Hızlı Yerel Plana Geç'}</button>
            <button type="button" id="btnCancelLivePlan" class="btn btn-sm btn-danger">■ ${isEn ? 'Cancel' : 'İptal Et'}</button>
          </div>
        </div>`;
    } else if (hasPendingDraft && state.draft?.goal && !msgs.some((m) => m.role === 'user' && m.content === state.draft.goal)) {
      const isEn = curLang() === 'en';
      html += `
        <div class="chat-turn-user">
          <div class="chat-turn-user-meta">
            <span>${esc(t('turn.you'))} · ⚡ ${isEn ? 'Team Task' : 'Ekip Görevi'}</span>
            <span>${isEn ? 'Plan Ready' : 'Plan Hazır'}</span>
          </div>
          <div>${formatUserTextWithLinks(state.draft.goal)}</div>
        </div>`;
    }

    const errChatId = chat?.id || state.activeChatId;
    const chatErr = errChatId ? state.chatErrors[errChatId] : null;
    if (chatErr && !stream && !agentStream) {
      const isEn = curLang() === 'en';
      const mentionsAgy = /antigravity/i.test(chatErr.error || '');
      const agyAcc = (state.bootstrap?.accounts || []).find((a) => a.kind === 'antigravity_cli');
      html += `
        <div class="chat-error-card" role="alert">
          <div class="chat-error-head">
            <span>⚠ ${isEn ? 'Model Request Failed' : 'Model İsteği Başarısız Oldu'}</span>
            <button type="button" class="icon-btn" id="btnDismissChatErr" title="${isEn ? 'Dismiss' : 'Kapat'}" style="width:24px;height:24px;">✕</button>
          </div>
          <div class="chat-error-msg">${esc(chatErr.error)}</div>
          <div class="chat-error-actions">
            <button type="button" class="btn btn-sm btn-secondary" id="btnRetryLastPrompt">↻ ${isEn ? 'Load Last Message to Retry' : 'Son Mesajı Kutuya Al'}</button>
            ${mentionsAgy && agyAcc ? `<button type="button" class="btn btn-sm btn-emerald" id="btnSwitchToAgyErr">⚡ ${isEn ? 'Switch to Antigravity' : "Antigravity'ye Geç"}</button>` : ''}
          </div>
        </div>`;
    }

    list.innerHTML = html;
    if ($('btnCancelLivePlan')) {
      $('btnCancelLivePlan').onclick = () => cancelActiveAIPlan(false);
    }
    if ($('btnFallbackLocalPlan')) {
      $('btnFallbackLocalPlan').onclick = () => cancelActiveAIPlan(true);
    }
    if ($('btnLoadOlderMsgs')) {
      $('btnLoadOlderMsgs').onclick = loadOlderChatMessages;
    }
    if ($('btnDismissChatErr')) {
      $('btnDismissChatErr').onclick = () => {
        delete state.chatErrors[errChatId];
        renderChatThread();
      };
    }
    if ($('btnRetryLastPrompt')) {
      $('btnRetryLastPrompt').onclick = () => {
        const lastUser = [...msgs].reverse().find((m) => m.role === 'user');
        if (lastUser?.content) {
          $('goalInput').value = lastUser.content;
          autoSizeGoalInput();
          $('goalInput').focus();
        }
        delete state.chatErrors[errChatId];
        renderChatThread();
      };
    }
    if ($('btnSwitchToAgyErr')) {
      $('btnSwitchToAgyErr').onclick = () => {
        const agyAcc = (state.bootstrap?.accounts || []).find((a) => a.kind === 'antigravity_cli');
        if (agyAcc) {
          delete state.chatErrors[errChatId];
          useAccountInComposer(agyAcc.id);
        }
      };
    }
    list.querySelectorAll('[data-undo-bak]').forEach((btn) => {
      btn.onclick = () => undoAgentBackup(btn.dataset.undoBak);
    });
    list.querySelectorAll('[data-open-ws-file]').forEach((btn) => {
      btn.onclick = () => openWorkspaceFile(btn.dataset.openWsFile);
    });
    list.querySelectorAll('[data-jump-brain]').forEach((btn) => {
      btn.onclick = () => setView('brain');
    });
    list.querySelectorAll('[data-resume-agent]').forEach((btn) => {
      btn.onclick = () => resumePausedAgent(btn.dataset.resumeAgent);
    });
    list.querySelectorAll('[data-close-agent]').forEach((btn) => {
      btn.onclick = () => closePausedAgent(btn.dataset.closeAgent);
    });
    list.querySelectorAll('[data-pause-job]').forEach((btn) => {
      btn.onclick = () => pauseJob(btn.dataset.pauseJob);
    });
    list.querySelectorAll('[data-resume-job]').forEach((btn) => {
      btn.onclick = () => resumeJob(btn.dataset.resumeJob);
    });
    list.querySelectorAll('[data-terminate-job]').forEach((btn) => {
      btn.onclick = () => terminateJob(btn.dataset.terminateJob);
    });
    list.querySelectorAll('[data-apply-all-job]').forEach((btn) => {
      btn.onclick = () => quickApplyAllArtifacts(btn.dataset.applyAllJob);
    });
    list.querySelectorAll('[data-expand-msg]').forEach((btn) => {
      btn.onclick = () => {
        state.expandedMsgIds[btn.dataset.expandMsg] = true;
        renderChatThread();
      };
    });
    list.querySelectorAll('[data-copy-msg]').forEach((btn) => {
      btn.onclick = () => copyPlainText(rawByMsg[btn.dataset.copyMsg] || '', btn);
    });
    list.querySelectorAll('[data-regen-msg]').forEach((btn) => {
      btn.onclick = async () => {
        const mid = btn.dataset.regenMsg;
        const mIdx = msgs.findIndex((x) => x.id === mid);
        let prevUser = null;
        for (let k = mIdx - 1; k >= 0; k -= 1) {
          if (msgs[k]?.role === 'user' && String(msgs[k].content || '').trim()) {
            prevUser = msgs[k];
            break;
          }
        }
        if (!prevUser) {
          toast(curLang() === 'en' ? 'No preceding user prompt found.' : 'Yeniden üretilecek önceki kullanıcı mesajı bulunamadı.', 'warn');
          return;
        }
        $('goalInput').value = prevUser.content;
        autoSizeGoalInput();
        setWorkMode('chat', { persist: false });
        await sendDirectChat();
      };
    });
    list.querySelectorAll('[data-fork-msg]').forEach((btn) => {
      btn.onclick = async () => {
        if (!chat?.id) return;
        const mid = btn.dataset.forkMsg;
        const isEn = curLang() === 'en';
        try {
          const res = await api(`/api/chats/${encodeURIComponent(chat.id)}/fork`, {
            method: 'POST',
            body: { project: state.project, up_to_message_id: mid, include_target: true },
          });
          if (res.chats) state.chats = res.chats;
          if (res.chat) {
            state.activeChat = res.chat;
            state.activeChatId = res.chat.id;
            renderChatList();
            renderChatThread();
            syncActiveChatHeader();
            toast(isEn ? `⑂ Forked into "${res.chat.title}"` : `⑂ Yeni sohbet dalı açıldı: "${res.chat.title}"`, 'ok', 3200);
          }
        } catch (err) {
          toast(err.message || 'Dallandırma başarısız oldu.', 'err');
        }
      };
    });
    list.querySelectorAll('[data-brain-msg]').forEach((btn) => {
      btn.onclick = () => {
        const msg = msgs.find((x) => x.id === btn.dataset.brainMsg);
        const body = rawByMsg[btn.dataset.brainMsg] || msg?.content || '';
        distillMessageToBrain(body, {
          fallbackTitle: (chat?.title || 'Sohbet Damıtması').slice(0, 80),
          source_chat_id: chat?.id || '',
          source_model: msg?.model || '',
        });
      };
    });
    list.querySelectorAll('[data-pin-msg]').forEach((btn) => {
      btn.onclick = () => {
        const msg = msgs.find((x) => x.id === btn.dataset.pinMsg);
        const body = rawByMsg[btn.dataset.pinMsg] || msg?.content || '';
        openMemoryModal({
          title: (chat?.title || 'Önemli Karar').slice(0, 80),
          content: body.slice(0, 1800),
          category: 'decision',
          source_chat_id: chat?.id || '',
          source_model: msg?.model || '',
        });
      };
    });
    list.querySelectorAll('[data-open-job]').forEach((btn) => {
      btn.onclick = async () => {
        await loadJobs(btn.dataset.openJob);
        setView('live');
      };
    });
    list.querySelectorAll('.home-file-chip').forEach((btn) => {
      btn.onclick = () => {
        state.artJobId = btn.dataset.artJob || state.currentJobId;
        state.artSelectedPath = btn.dataset.artOpen;
        setDiffView('preview');
        setFilesMode('artifacts');
        setView('files');
      };
    });
  }

  // ---- In-Chat Skill Set Attachment (Direct Chat + Multi-Agent Team) ----
  function renderActiveChatSkills() {
    const skills = state.activeChat?.skills || [];
    const btn = $('btnChatSkills');
    const badge = $('chatSkillsCountBadge');
    const strip = $('chatActiveSkillsStrip');
    if (badge) {
      badge.textContent = String(skills.length);
      badge.classList.toggle('hidden', skills.length === 0);
    }
    if (btn) btn.classList.toggle('has-skills', skills.length > 0);
    if (!strip) return;
    if (!skills.length) {
      strip.classList.add('hidden');
      strip.innerHTML = '';
      return;
    }
    const approvedMap = new Map((state.bootstrap?.approved_skills || []).map((s) => [s.name, s]));
    strip.classList.remove('hidden');
    strip.innerHTML = `
      <span class="chat-skills-label">Aktif Skill'ler:</span>
      ${skills
        .map((name) => {
          const info = approvedMap.get(name);
          const warn = !info || info.oversized;
          const title = !info
            ? 'Bu Skill artık onaylı değil veya arşivli'
            : info.oversized
            ? `${info.description || name} (UYARI: ${(info.utf8_bytes / 1024).toFixed(1)} KB > 5.5 KB sınırı)`
            : info.description || name;
          return `<span class="chat-skill-pill ${warn ? 'is-warn' : ''}" title="${esc(title)}">
            <span>✦ ${esc(name)}</span>
            <button type="button" class="chat-skill-pill-x" data-rm-cskill="${esc(name)}" title="Bu sohbetten çıkar" aria-label="Çıkar">×</button>
          </span>`;
        })
        .join('')}
      <button type="button" id="btnAddMoreChatSkill" class="btn btn-sm btn-ghost" style="padding:2px 7px;font-size:11px;">+ Düzenle</button>
    `;
    strip.querySelectorAll('[data-rm-cskill]').forEach((b) => {
      b.onclick = () => {
        const next = skills.filter((x) => x !== b.dataset.rmCskill);
        setActiveChatSkills(next);
      };
    });
    if ($('btnAddMoreChatSkill')) $('btnAddMoreChatSkill').onclick = openChatSkillsDrawer;
  }

  async function setActiveChatSkills(nextSkills, { silent = false } = {}) {
    if (!state.activeChatId || !state.project) return;
    const clean = [...new Set((nextSkills || []).map((s) => String(s || '').trim().toLowerCase()).filter(Boolean))];
    try {
      const res = await api(`/api/chats/${encodeURIComponent(state.activeChatId)}/update`, {
        method: 'POST',
        body: { project: state.project, skills: clean },
      });
      if (state.activeChat && state.activeChat.id === res.chat.id) {
        state.activeChat.skills = res.chat.skills || clean;
      }
      renderActiveChatSkills();
      await loadChats(state.activeChatId);
      if (!silent) {
        toast(
          clean.length
            ? `${clean.length} Skill bu sohbete eklendi (model değişse de korunur).`
            : 'Sohbetteki aktif Skill seçimleri temizlendi.',
          'ok',
          3200
        );
      }
    } catch (err) {
      toast(err.message, 'err');
    }
  }

  async function toggleActiveChatSkill(skillName) {
    if (!state.activeChatId) await createNewChat(state.workMode || 'chat');
    const cur = [...(state.activeChat?.skills || [])];
    const idx = cur.indexOf(skillName);
    if (idx >= 0) {
      cur.splice(idx, 1);
    } else {
      cur.push(skillName);
    }
    await setActiveChatSkills(cur);
  }

  async function openChatSkillsDrawer() {
    if (!state.activeChatId && state.project) await createNewChat(state.workMode || 'chat');
    const approved = state.bootstrap?.approved_skills || [];
    const selected = new Set(state.activeChat?.skills || []);
    let query = '';

    const renderList = () => {
      const q = query.trim().toLowerCase();
      const filtered = approved.filter(
        (s) => !q || s.name.toLowerCase().includes(q) || (s.description || '').toLowerCase().includes(q)
      );
      const wrap = $('chatSkillPickList');
      if (!wrap) return;
      if (!approved.length) {
        wrap.innerHTML = `
          <div class="empty-inline" style="text-align:center;padding:18px;">
            <p style="margin:0 0 10px;">Henüz onaylı Skill yok.</p>
            <button type="button" id="_csLoadSamples" class="btn btn-sm btn-secondary">${esc(t('skills.load_samples'))}</button>
          </div>`;
        if ($('_csLoadSamples')) {
          $('_csLoadSamples').onclick = async () => {
            await loadSampleSkills();
            openChatSkillsDrawer();
          };
        }
        return;
      }
      if (!filtered.length) {
        wrap.innerHTML = '<div class="empty-inline">Aramanla eşleşen onaylı Skill bulunamadı.</div>';
        return;
      }
      const byCat = new Map();
      for (const s of filtered) {
        const cid = SKILL_CAT_ORDER.includes(s.category) ? s.category : 'custom';
        if (!byCat.has(cid)) byCat.set(cid, []);
        byCat.get(cid).push(s);
      }
      wrap.innerHTML = SKILL_CAT_ORDER.filter((cid) => byCat.has(cid))
        .map((cid) => {
          const rows = byCat
            .get(cid)
            .map((s) => {
              const isSel = selected.has(s.name);
              const kb = ((s.utf8_bytes || 0) / 1024).toFixed(1);
              const warnPill = s.oversized
                ? '<span class="pill pill-amber" title="5.5 KB bağlam sınırını aştığı için sohbete enjekte edilmez">&gt; 5.5 KB</span>'
                : `<span class="muted-sm mono">${kb} KB</span>`;
              return `
                <label class="skill-pick-row ${isSel ? 'selected' : ''}" data-spk="${esc(s.name)}">
                  <input type="checkbox" class="cs-pick-cb" value="${esc(s.name)}" ${isSel ? 'checked' : ''} />
                  <div class="skill-pick-info">
                    <div class="skill-pick-top">
                      <span class="skill-pick-name">${esc(s.name)}</span>
                      ${warnPill}
                    </div>
                    <div class="skill-pick-desc">${esc(s.description || '—')}</div>
                  </div>
                </label>`;
            })
            .join('');
          return `<div class="skill-drawer-cat-head">${esc(skillCategoryLabel(cid))} (${byCat.get(cid).length})</div>${rows}`;
        })
        .join('');

      wrap.querySelectorAll('.cs-pick-cb').forEach((cb) => {
        cb.onchange = () => {
          const nm = cb.value;
          if (cb.checked) {
            selected.add(nm);
          } else {
            selected.delete(nm);
          }
          const row = cb.closest('.skill-pick-row');
          if (row) row.classList.toggle('selected', cb.checked);
          if ($('_csCountHint')) $('_csCountHint').textContent = curLang() === 'en' ? `${selected.size} selected · ∞` : `${selected.size} seçili · Sınırsız`;
        };
      });
    };

    openDrawer(
      curLang() === 'en' ? 'Chat Skill Sets (Unlimited)' : 'Sohbet İçin Skill Setleri (Sınırsız)',
      curLang() === 'en'
        ? 'Selected approved Skills apply automatically in Direct Chat, Agent, and Multi-Agent Team modes'
        : 'Seçtiğin onaylı Skill’ler Sohbet, Agent ve Ekip modlarında otomatik uygulanır',
      `
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:10px;flex-wrap:wrap;">
          <input id="_csSearch" type="search" class="input-dark" style="flex:1;min-width:170px;" placeholder="${esc(t('skills.search_ph'))}" />
          <button type="button" id="_csNewSkill" class="btn btn-sm btn-secondary">${esc(t('skills.new'))}</button>
        </div>
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:8px;">
          <span class="muted-sm">${curLang() === 'en' ? 'Only static-verified approved Skills are listed.' : 'Yalnızca statik güvenlik analizinden geçmiş onaylı Skill’ler kullanılabilir.'}</span>
          <span id="_csCountHint" class="pill pill-violet">${curLang() === 'en' ? `${selected.size} selected · ∞` : `${selected.size} seçili · Sınırsız`}</span>
        </div>
        <div id="chatSkillPickList" class="skill-picker-list"></div>
      `,
      `
        <button type="button" class="btn btn-ghost" id="_csClear" style="margin-right:auto;">Temizle</button>
        <button type="button" class="btn btn-ghost" id="_csCancel">${esc(t('turn.cancel_btn'))}</button>
        <button type="button" class="btn btn-primary" id="_csSave">${curLang() === 'en' ? 'Apply to Chat' : 'Sohbete Uygula'}</button>
      `
    );

    renderList();
    $('_csSearch').oninput = (ev) => {
      query = ev.target.value;
      renderList();
    };
    $('_csNewSkill').onclick = () => {
      closeDrawer();
      openNewSkillModal({ attachToChat: true });
    };
    $('_csClear').onclick = () => {
      selected.clear();
      if ($('_csCountHint')) $('_csCountHint').textContent = curLang() === 'en' ? '0 selected · ∞' : '0 seçili · Sınırsız';
      renderList();
    };
    $('_csCancel').onclick = closeDrawer;
    $('_csSave').onclick = async () => {
      closeDrawer();
      await setActiveChatSkills([...selected]);
    };
  }

  // ---- Shared Project Memory UI ----
  async function loadMemories() {
    if (!state.project) return;
    const q = ($('memorySearchInput')?.value || '').trim();
    const res = await api(`/api/memory?project=${encodeURIComponent(state.project)}${q ? `&q=${encodeURIComponent(q)}` : ''}`);
    state.memories = res.memories || [];
    renderMemoryList();
  }

  function renderMemoryList() {
    const count = state.memories.length;
    if ($('memoryCountBadge')) $('memoryCountBadge').textContent = String(count);
    if ($('memoryPillLabel')) $('memoryPillLabel').textContent = t('sb.memory_pill', { n: count });

    const list = $('memoryList');
    if (!list) return;
    if (!state.memories.length) {
      list.innerHTML = '<div class="muted-sm" style="padding:10px;line-height:1.5;">Henüz proje hafızası kaydı yok.<br>"+ Hafızaya Ekle" veya sohbet yanıtlarındaki <strong>📌 Hafızaya Sabitle</strong> ile tüm modellerin paylaşacağı kararları ekle.</div>';
      return;
    }
    list.innerHTML = state.memories
      .map(
        (m) => `
        <div class="memory-card ${m.pinned ? 'pinned' : ''}" data-mid="${esc(m.id)}">
          <div class="memory-card-top">
            <span class="memory-card-title" title="${esc(m.title)}">${m.pinned ? '📌 ' : ''}${esc(m.title)}</span>
            <span class="chat-item-actions" style="opacity:1;">
              <button type="button" class="icon-btn-sm" data-mact="pin" data-mid="${esc(m.id)}" title="${m.pinned ? 'Sabitlemeyi Kaldır' : 'Her Sohbete Enjekte Et (Sabitle)'}">${m.pinned ? '★' : '☆'}</button>
              <button type="button" class="icon-btn-sm" data-mact="edit" data-mid="${esc(m.id)}" title="Düzenle">✎</button>
              <button type="button" class="icon-btn-sm" data-mact="del" data-mid="${esc(m.id)}" title="Sil">✕</button>
            </span>
          </div>
          <div class="memory-card-body">${esc(m.content)}</div>
          <div class="memory-card-foot">
            <span class="pill pill-violet">${esc(m.category_label || m.category)}</span>
            <span>${m.source_model ? esc(prettyModelName(stripTierSuffix(m.source_model).base)) : fmtTime(m.updated_at)}</span>
          </div>
        </div>`
      )
      .join('');

    list.querySelectorAll('[data-mact="pin"]').forEach((btn) => {
      btn.onclick = async () => {
        const m = state.memories.find((x) => x.id === btn.dataset.mid);
        if (!m) return;
        await api(`/api/memory/${encodeURIComponent(m.id)}/update`, {
          method: 'POST',
          body: { project: state.project, pinned: !m.pinned },
        });
        await loadMemories();
      };
    });
    list.querySelectorAll('[data-mact="edit"]').forEach((btn) => {
      btn.onclick = () => {
        const m = state.memories.find((x) => x.id === btn.dataset.mid);
        if (m) openMemoryModal(m, true);
      };
    });
    list.querySelectorAll('[data-mact="del"]').forEach((btn) => {
      btn.onclick = async () => {
        const m = state.memories.find((x) => x.id === btn.dataset.mid);
        if (!m) return;
        await api(`/api/memory/${encodeURIComponent(m.id)}?project=${encodeURIComponent(state.project)}`, { method: 'DELETE' });
        await loadMemories();
        toast('Hafıza kaydı silindi.', 'ok');
      };
    });
  }

  function openMemoryModal(prefill = {}, isEdit = false) {
    const cats = state.bootstrap?.memory_categories || [
      { id: 'architecture', label: 'Mimari' },
      { id: 'decision', label: 'Karar' },
      { id: 'constraint', label: 'Kısıt' },
      { id: 'preference', label: 'Tercih' },
      { id: 'context', label: 'Bağlam' },
      { id: 'summary', label: 'Özet' },
    ];
    const curCat = prefill.category || 'architecture';
    openModal(
      isEdit ? 'Proje Hafızasını Düzenle' : 'Ortak Proje Hafızasına Kaydet',
      `<p class="muted-sm" style="margin:0;">Bu kayıt <strong>${esc(state.project)}</strong> projesine aittir; başka bir AI modeline veya hesaba geçsen bile tüm sohbetlerde korunur. (API anahtarı veya şifre yazmayın — güvenlik filtresi engeller.)</p>
       <div class="form-row-2">
         <div class="form-field">
           <label>Başlık</label>
           <input id="memTitle" class="input-dark" value="${esc(prefill.title || '')}" placeholder="Örn: Unity 6 URP & Input System kuralı" maxlength="120" />
         </div>
         <div class="form-field">
           <label>Kategori</label>
           <select id="memCat" class="select-dark">
             ${cats.map((c) => `<option value="${esc(c.id)}" ${c.id === curCat ? 'selected' : ''}>${esc(c.label)}</option>`).join('')}
           </select>
         </div>
       </div>
       <div class="form-field">
         <label>Kalıcı Bilgi / Mimari Karar</label>
         <textarea id="memBody" class="form-textarea" rows="6" placeholder="Tüm AI modellerinin hatırlaması gereken kararlar, teknoloji yığını, kısıtlar…">${esc(prefill.content || '')}</textarea>
       </div>
       <label class="chip-toggle">
         <input type="checkbox" id="memPinned" ${prefill.pinned !== false ? 'checked' : ''} />
         <span>Sabitle (her sohbet ve modele otomatik bağlam olarak aktar)</span>
       </label>`,
      `<button class="btn btn-ghost" id="_memCancel">Vazgeç</button>
       <button class="btn btn-primary" id="_memSave">${isEdit ? 'Güncelle' : 'Hafızaya Kaydet'}</button>`
    );
    $('memTitle').focus();
    $('_memCancel').onclick = closeModal;
    $('_memSave').onclick = async () => {
      const title = $('memTitle').value.trim() || 'Proje Notu';
      const content = $('memBody').value.trim();
      const category = $('memCat').value;
      const pinned = $('memPinned').checked;
      if (!content) return toast('Hafıza içeriği boş olamaz.', 'warn');
      try {
        if (isEdit && prefill.id) {
          await api(`/api/memory/${encodeURIComponent(prefill.id)}/update`, {
            method: 'POST',
            body: { project: state.project, title, content, category, pinned },
          });
        } else {
          await api('/api/memory', {
            method: 'POST',
            body: {
              project: state.project,
              title,
              content,
              category,
              pinned,
              source_chat_id: prefill.source_chat_id || state.activeChatId || '',
              source_model: prefill.source_model || '',
            },
          });
        }
        closeModal();
        await loadMemories();
        toast('Ortak proje hafızasına kaydedildi.', 'ok');
      } catch (err) {
        toast(err.message, 'err', 6000);
      }
    };
  }

  function tokenBreakdownForJob(j) {
    let inp = 0;
    let out = 0;
    let cached = 0;
    let total = 0;
    for (const n of j?.nodes || []) {
      const u = n.usage || {};
      inp += Number(u.input_tokens || 0);
      out += Number(u.output_tokens || 0);
      cached += Number(u.cached_tokens || 0);
      total += Number(u.total_tokens || 0);
    }
    const tot = total || Number(j?.total_tokens || 0);
    const shortK = (v) => (v >= 1000 ? `${(v / 1000).toFixed(1)}K` : String(v));
    const parts = [];
    if (inp) parts.push(`Giriş ${shortK(inp)}`);
    if (out) parts.push(`Çıkış ${shortK(out)}`);
    if (cached) parts.push(`Önbellek ${shortK(cached)}`);
    return {
      total: tot,
      label: tot ? `${fmtNum(tot)} tok${parts.length ? ` (${parts.join(' · ')})` : ''}` : '0 tok',
    };
  }

  function extractPrimaryAnswer(j) {
    if (!j) return { text: '', source: '', isPlaceholder: true };
    const nodes = j.nodes || [];
    const liveMap = state.liveStreamByNode[j.id] || {};
    const finalNode = nodes.find((n) => n.kind === 'final');
    if (finalNode) {
      const fText = stripToolCallProtocol(finalNode.answer || liveMap[finalNode.node_id] || '');
      if (fText.trim()) return { text: fText, source: `${finalNode.agent_name} · ${finalNode.model}`, isPlaceholder: false };
    }
    const nonQa = nodes.filter((n) => n.kind !== 'qa' && n.kind !== 'plan' && n.kind !== 'final');
    if (nonQa.length === 1) {
      const only = nonQa[0];
      const oText = stripToolCallProtocol(only.answer || liveMap[only.node_id] || '');
      if (oText.trim()) return { text: oText, source: `${only.agent_name} · ${only.model}`, isPlaceholder: false };
    }
    const maxRound = Math.max(0, ...nonQa.map((n) => Number(n.round || 0)));
    const latestWorkers = nonQa.filter((n) => Number(n.round || 0) === maxRound);
    const finished = latestWorkers.filter((n) => (n.answer || liveMap[n.node_id] || '').trim());
    if (finished.length) {
      const combined = finished
        .map((n) => (finished.length > 1 ? `## ${n.agent_name} (${n.model})\n\n${n.answer || liveMap[n.node_id]}` : n.answer || liveMap[n.node_id]))
        .join('\n\n---\n\n');
      return { text: combined, source: finished.map((n) => n.agent_name).join(' + '), isPlaceholder: false };
    }
    if (j.is_active) {
      const activeNodes = nodes.filter((n) => n.state === 'running');
      const who = activeNodes.map((n) => `${n.agent_name} (${n.model})`).join(', ');
      return { text: who ? `Ekip yanıtı hazırlıyor… Şu an çalışan: **${who}**.` : 'Ekip görev düğümlerini başlatıyor…', source: '', isPlaceholder: true };
    }
    return { text: j.detail || 'Bu görev için henüz metin yanıtı oluşmadı.', source: '', isPlaceholder: true };
  }

  function renderHomeAnswer() {
    renderChatThread();
  }

  // =========================================================================
  // SCREEN 2: LIVE DAG & STREAM THEATER
  // =========================================================================
  async function loadJobs(selectId = null) {
    if (!state.project) return;
    const prevJobId = state.currentJobId;
    const res = await api(`/api/jobs?project=${encodeURIComponent(state.project)}`);
    state.jobs = res.jobs || [];
    state.jobDetails ||= {};
    for (const j of state.jobs) {
      if (j && j.id && !state.jobDetails[j.id]) state.jobDetails[j.id] = j;
    }

    // Sync active-job running badge with ground truth from server
    if (state.bootstrap) {
      const activeSet = new Set(state.bootstrap.active_jobs || []);
      for (const j of state.jobs) {
        if (j.is_active) activeSet.add(j.id);
        else activeSet.delete(j.id);
      }
      state.bootstrap.active_jobs = [...activeSet];
      updateTopbarQuotaAndCounts();
    }

    // Update artifact counter inside Files screen (left activity bar stays distraction-free)
    const latestWithArts = state.jobs.find((j) => j.artifact_count > 0);
    if ($('filesArtCount')) {
      $('filesArtCount').textContent = latestWithArts ? String(latestWithArts.artifact_count) : '0';
    }

    const sel = $('jobSelect');
    if (!state.jobs.length) {
      sel.innerHTML = '<option value="">Görev yok</option>';
      state.currentJobId = null;
      state.currentJob = null;
      renderLiveJob();
      renderHomeAnswer();
      return;
    }

    const chosen = selectId && state.jobs.some((j) => j.id === selectId)
      ? selectId
      : state.currentJobId && state.jobs.some((j) => j.id === state.currentJobId)
      ? state.currentJobId
      : state.jobs[0].id;
    state.currentJobId = chosen;

    sel.innerHTML = state.jobs
      .map((j) => `<option value="${esc(j.id)}" ${j.id === chosen ? 'selected' : ''}>${esc(j.id.slice(0, 8))} · ${esc(stateLabel(j.state))} · ${esc(j.goal.slice(0, 56))}</option>`)
      .join('');

    const detail = await api(`/api/jobs/${encodeURIComponent(chosen)}`);
    state.currentJob = detail;
    if (detail && detail.id) {
      state.jobDetails ||= {};
      state.jobDetails[detail.id] = detail;
    }
    updateRunningBadge(detail.id, Boolean(detail.is_active));
    const hasFinalDone = (detail.nodes || []).some((n) => n.kind === 'final' && (n.state === 'completed' || n.answer));
    if (chosen !== prevJobId || (state.selectedNodeTab === '__latest__' && !(detail.round > 0))) {
      state.selectedNodeTab = hasFinalDone ? '__final__' : (detail.round || 0) > 0 ? '__latest__' : '__all__';
    }
    if (detail.stream_buffer?.length) {
      const byNode = (state.liveStreamByNode[chosen] ||= {});
      const actMap = (state.liveNodeActivity[chosen] ||= {});
      if (!Object.keys(byNode).length && !Object.keys(actMap).length) {
        for (const ev of detail.stream_buffer) {
          applyJobStreamEvent(chosen, ev);
        }
      }
    }
    renderLiveJob();
    renderHomeAnswer();
    renderExplorerArtifacts();
  }

  function renderLiveJob() {
    const j = state.currentJob;
    if (!j) {
      $('liveJobStatePill').className = 'pill pill-muted';
      $('liveJobStatePill').textContent = '—';
      $('lkState').textContent = '—';
      $('lkRound').textContent = '0 / 0';
      $('lkNodes').textContent = '0 / 0';
      $('lkTokens').textContent = '0';
      $('lkArtifacts').textContent = '0';
      if ($('btnLivePause')) $('btnLivePause').classList.add('hidden');
      $('btnLiveStop').classList.add('hidden');
      $('btnLiveResume').classList.add('hidden');
      $('btnLiveArtifacts').textContent = `${t('live.artifacts')} (0)`;
      $('liveDagStrip').innerHTML = '<div class="empty-inline">Henüz çalışan veya tamamlanmış görev yok. Ofis sekmesinden plan başlatabilirsin.</div>';
      $('theaterGoalBanner').classList.add('hidden');
      $('theaterOutput').innerHTML = '<div class="empty-inline">Canlı ajan çıktıları burada anlık olarak akacak.</div>';
      return;
    }

    const activeNodes = (j.nodes || []).filter((n) => n.state !== 'skipped');
    const doneNodes = activeNodes.filter((n) => n.state === 'completed').length;
    $('liveJobStatePill').className = `pill ${statePillClass(j.state)}`;
    $('liveJobStatePill').textContent = stateLabel(j.state);
    $('lkState').textContent = stateLabel(j.state);
    $('lkRound').textContent = `${j.round} / ${j.max_revisions}`;
    $('lkNodes').textContent = `${doneNodes} / ${activeNodes.length}`;
    const tokBreak = tokenBreakdownForJob(j);
    $('lkTokens').textContent = fmtNum(tokBreak.total);
    $('lkTokens').title = tokBreak.label;
    $('lkArtifacts').textContent = String((j.artifacts || []).length);

    const isPausedJob = !j.is_active && (j.state === 'paused' || j.state === 'quota_paused');
    if ($('btnLivePause')) $('btnLivePause').classList.toggle('hidden', !j.is_active);
    $('btnLiveResume').classList.toggle('hidden', !isPausedJob);
    $('btnLiveStop').classList.toggle('hidden', !(j.is_active || isPausedJob));
    $('btnLiveArtifacts').textContent = `${t('live.artifacts')} (${(j.artifacts || []).length})`;

    // Visual Live DAG Nodes
    $('liveDagStrip').innerHTML = (j.nodes || [])
      .map((n) => {
        const tok = n.usage?.total_tokens ? `${fmtNum(n.usage.total_tokens)} tok` : '—';
        const qa = formatQaVerdictPill(n.verdict);
        const nodeModelDisp = formatNodeModelLabel(n);
        return `
          <div class="live-node-card state-${esc(n.state)} ${state.selectedNodeTab === n.node_id ? 'selected' : ''}" data-nid="${esc(n.node_id)}">
            <div class="live-node-top">
              <span class="dag-task-id">${esc(n.node_id)}</span>
              <span class="pill ${statePillClass(n.state)}">${esc(stateLabel(n.state))}</span>
            </div>
            <div style="font-weight:700;font-size:13px;">${esc(n.agent_name)}</div>
            <div class="mono muted-sm" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${esc(nodeModelDisp)}">${esc(nodeModelDisp)}</div>
            <div class="live-node-meta">
              <span>Dalga ${(n.wave ?? 0) + 1} · Tur ${n.round}</span>
              <span>${tok}</span>
            </div>
            ${qa ? `<div>${qa}</div>` : ''}
          </div>
        `;
      })
      .join('');

    document.querySelectorAll('.live-node-card').forEach((c) => {
      c.onclick = () => {
        state.selectedNodeTab = state.selectedNodeTab === c.dataset.nid ? '__all__' : c.dataset.nid;
        renderLiveJob();
      };
    });

    // Theater tabs (Nihai Yanıt always first when available!)
    const maxRound = Math.max(0, ...(j.nodes || []).map((n) => Number(n.round || 0)));
    const hasFinal = (j.nodes || []).some((n) => n.kind === 'final' && (n.state === 'completed' || n.answer));
    const tabs = [];
    if (hasFinal) {
      tabs.push({ id: '__final__', label: '✦ Nihai Yanıt' });
    }
    if (maxRound > 0) {
      tabs.push({ id: '__latest__', label: `Son Tur (Tur ${maxRound})` });
    }
    tabs.push({ id: '__all__', label: 'Tüm Akış' });
    tabs.push(...(j.nodes || []).map((n) => ({ id: n.node_id, label: `${n.node_id} · ${n.agent_name}` })));
    tabs.push({ id: '__events__', label: `Olay Günlüğü (${(j.events || []).length})` });
    if (!tabs.some((t) => t.id === state.selectedNodeTab)) {
      state.selectedNodeTab = hasFinal ? '__final__' : maxRound > 0 ? '__latest__' : '__all__';
    }
    $('theaterTabs').innerHTML = tabs
      .map((t) => `<button class="tab-chip ${state.selectedNodeTab === t.id ? 'active' : ''}" data-tab="${esc(t.id)}">${esc(t.label)}</button>`)
      .join('');
    document.querySelectorAll('#theaterTabs .tab-chip').forEach((btn) => {
      btn.onclick = () => {
        state.selectedNodeTab = btn.dataset.tab;
        renderLiveJob();
      };
    });

    $('theaterGoalBanner').innerHTML = `<strong>Hedef:</strong> ${esc(j.goal)}${j.detail ? ` <span class="muted-sm">· ${esc(j.detail)}</span>` : ''}`;
    $('theaterGoalBanner').classList.remove('hidden');

    renderTheaterOutput();
  }

  async function copyPlainText(text, btnEl) {
    const val = String(text || '');
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(val);
      } else {
        const ta = document.createElement('textarea');
        ta.value = val;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        document.body.removeChild(ta);
      }
      if (btnEl) {
        const orig = btnEl.textContent;
        btnEl.textContent = 'Kopyalandı ✓';
        setTimeout(() => { btnEl.textContent = orig; }, 1600);
      }
      toast('Çıktı panoya kopyalandı.', 'ok', 2200);
    } catch {
      toast('Panoya kopyalama başarısız oldu.', 'warn');
    }
  }

  function renderTheaterOutput() {
    const j = state.currentJob;
    const out = $('theaterOutput');
    if (!j) return;

    if (state.selectedNodeTab === '__events__') {
      const evs = (j.events || []).slice().reverse();
      out.innerHTML = evs.length
        ? evs
            .map(
              (ev) => `
              <div class="output-block">
                <div class="output-block-head">
                  <span class="mono">${esc(ev.kind)} ${ev.node_id ? `· ${esc(ev.node_id)}` : ''}</span>
                  <span class="muted-sm">${fmtTime(ev.at)}</span>
                </div>
                <div class="output-block-body">${formatRichText(ev.detail)}</div>
              </div>`
            )
            .join('')
        : '<div class="empty-inline">Olay kaydı yok.</div>';
      return;
    }

    const allNodes = j.nodes || [];
    const maxRound = Math.max(0, ...allNodes.map((n) => Number(n.round || 0)));
    let nodes = allNodes;
    if (state.selectedNodeTab === '__final__') {
      const finalDone = allNodes.filter((n) => n.kind === 'final');
      nodes = finalDone.length ? finalDone : allNodes;
    } else if (state.selectedNodeTab === '__latest__') {
      const finalDone = allNodes.filter((n) => n.kind === 'final' && (n.state === 'completed' || n.answer));
      const latestRoundNodes = allNodes.filter((n) => n.kind !== 'final' && Number(n.round || 0) === maxRound);
      nodes = [...finalDone, ...latestRoundNodes];
      if (!nodes.length) nodes = allNodes;
    } else if (state.selectedNodeTab !== '__all__') {
      nodes = allNodes.filter((n) => n.node_id === state.selectedNodeTab);
    }

    const liveMap = state.liveStreamByNode[j.id] || {};
    const actMap = state.liveNodeActivity[j.id] || {};
    const finalNode = allNodes.find((n) => n.kind === 'final');
    const reviewBanner =
      j.state === 'needs_review' && (!finalNode || finalNode.state !== 'completed')
        ? `<div class="output-note-banner"><strong>İnceleme Gerekli (QA revizyon limiti doldu):</strong> QA ajanı onaylamadığı için Yönetici nihai birleştirme adımını beklemede tuttu; ancak uzman ajanların ürettiği tüm yanıtlar aşağıda eksiksiz olarak okunabilir ve kopyalanabilir.</div>`
        : '';

    const rawByNode = {};
    const cardsHtml = nodes
      .map((n) => {
        const act = actMap[n.node_id] || {};
        const nSteps = (act.steps && act.steps.length ? act.steps : n.tool_steps) || [];
        const liveThink = n.thinking || act.thinking || '';
        const rawText = stripToolCallProtocol(n.answer || liveMap[n.node_id] || '');
        rawByNode[n.node_id] = rawText;
        const fallback =
          n.state === 'running'
            ? act.focus || 'Model yanıt üretiyor…'
            : n.state === 'skipped'
            ? 'Ek sentez turu atlandı; en güncel uzman çıktıları doğrudan sunuldu.'
            : n.kind === 'final' && j.state === 'needs_review'
            ? 'QA onaylamadığı için Yönetici nihai özeti beklemede; uzman ajanların çıktıları yukarıdaki / Son Tur kartlarında eksiksiz olarak yer alıyor.'
            : 'Henüz çıktı yok.';
        const bodyText = rawText || fallback;
        const tokLabel = n.usage?.total_tokens ? `${fmtNum(n.usage.total_tokens)} tok` : '';
        const qaPill = formatQaVerdictPill(n.verdict);
        const nodeModelDisp = formatNodeModelLabel(n);
        const copyBtn = rawText
          ? `<button type="button" class="copy-out-btn" data-copy-node="${esc(n.node_id)}">Kopyala</button>`
          : '';
        const focusHtml =
          n.state === 'running'
            ? renderLiveFocusBar({
                focus: act.focus || extractThoughtHeadline(liveThink) || (n.task ? n.task.slice(0, 96) : ''),
                step: act.currentStep || nSteps.length,
                maxSteps: act.maxSteps || 0,
                isLive: true,
              })
            : '';
        const thinkingHtml = liveThink
          ? `<details class="thinking-details" ${n.state === 'running' ? 'open' : ''}><summary>💭 Düşünce Süreci (Thinking)</summary><pre>${esc(liveThink)}</pre></details>`
          : '';
        const stepsTimelineHtml = nSteps.length ? renderToolStepsTimeline(nSteps, { isLive: n.state === 'running' }) : '';
        return `
          <div class="output-block">
            <div class="output-block-head">
              <div>
                <span class="dag-task-id">${esc(n.node_id)}</span>
                <strong style="margin-left:6px;">${esc(n.agent_name)}</strong>
                <span class="muted-sm mono" style="margin-left:6px;">${esc(nodeModelDisp)}</span>
                ${tokLabel ? `<span class="muted-sm" style="margin-left:8px;">· ${esc(tokLabel)}</span>` : ''}
              </div>
              <div class="output-block-actions">
                ${qaPill}
                <span class="pill ${statePillClass(n.state)}">${esc(stateLabel(n.state))}</span>
                ${copyBtn}
              </div>
            </div>
            ${focusHtml}
            ${thinkingHtml}
            ${stepsTimelineHtml}
            <div class="output-block-body">${formatRichText(bodyText)}</div>
          </div>
        `;
      })
      .join('');

    out.innerHTML = reviewBanner + cardsHtml;
    out.querySelectorAll('.copy-out-btn').forEach((btn) => {
      btn.onclick = () => copyPlainText(rawByNode[btn.dataset.copyNode] || '', btn);
    });
  }

  // =========================================================================
  // SCREEN 3: WORKSPACE EXPLORER, CODE EDITOR & AI DIFF REVIEW
  // =========================================================================
  async function loadFiles() {
    if (!state.project) return;
    try {
      const res = await api(`/api/files?project=${encodeURIComponent(state.project)}`);
      state.files = res.entries || [];
      renderExplorerTree();
    } catch {
      state.files = [];
      renderExplorerTree();
    }
  }

  function renderExplorerTree() {
    const tree = $('explorerTree');
    if (!state.files.length) {
      tree.innerHTML = `<div class="muted-sm" style="padding:8px;">${esc(t('sb.folder_empty'))}</div>`;
      return;
    }
    tree.innerHTML = state.files
      .map((f) => {
        const depth = f.path.split('/').length - 1;
        const name = f.path.split('/').pop();
        const isActive = state.openFile?.path === f.path;
        return `
          <div class="tree-item ${isActive ? 'active' : ''}" style="padding-left:${8 + depth * 12}px" data-path="${esc(f.path)}" data-dir="${f.is_dir ? '1' : '0'}">
            <span class="tree-icon">${f.is_dir ? '▸' : '◇'}</span>
            <span>${esc(name)}</span>
          </div>
        `;
      })
      .join('');

    tree.querySelectorAll('.tree-item').forEach((el) => {
      if (el.dataset.dir === '1') return;
      el.onclick = () => openWorkspaceFile(el.dataset.path);
    });
  }

  function renderExplorerArtifacts() {
    const arts = state.currentJob?.artifacts || [];
    const box = $('explorerArtifactsBox');
    if (!arts.length) {
      box.classList.add('hidden');
      return;
    }
    box.classList.remove('hidden');
    $('explorerArtifactsList').innerHTML = arts
      .map(
        (a) => `
        <div class="tree-item" data-art-path="${esc(a.path)}">
          <span class="tree-icon" style="color:var(--accent-emerald);">✦</span>
          <span>${esc(a.path)}</span>
        </div>`
      )
      .join('');
    $('explorerArtifactsList').querySelectorAll('.tree-item').forEach((el) => {
      el.onclick = () => {
        state.artJobId = state.currentJob.id;
        state.artSelectedPath = el.dataset.artPath;
        setFilesMode('artifacts');
        setView('files');
      };
    });
  }

  async function openWorkspaceFile(relPath) {
    if (state.openFile?.dirty && state.openFile.path !== relPath) {
      const ok = await confirmModal(
        'Kaydedilmemiş Değişiklikler',
        `<p><strong>${esc(state.openFile.path)}</strong> dosyasında kaydedilmemiş değişiklikler var. Kaydetmeden geçilsin mi?</p>`,
        'Kaydetmeden Geç',
        'btn-danger'
      );
      if (!ok) return;
    }
    try {
      const data = await api(`/api/files/read?project=${encodeURIComponent(state.project)}&path=${encodeURIComponent(relPath)}`);
      state.openFile = { path: data.path, content: data.content, sha256: data.sha256, dirty: false };
      setFilesMode('workspace');
      setView('files');
      renderWorkspaceEditor();
      renderExplorerTree();
    } catch (err) {
      toast(err.message, 'err');
    }
  }

  function renderWorkspaceEditor() {
    const f = state.openFile;
    if (!f) {
      $('editorBreadcrumb').textContent = 'Dosya seçilmedi';
      $('editorDirtyDot').classList.add('hidden');
      $('btnSaveFile').disabled = true;
      $('btnDeleteFile').disabled = true;
      $('editorEmpty').classList.remove('hidden');
      $('codeEditorWrap').classList.add('hidden');
      return;
    }
    $('editorBreadcrumb').textContent = `${state.project} / ${f.path}`;
    $('editorDirtyDot').classList.toggle('hidden', !f.dirty);
    $('btnSaveFile').disabled = !f.dirty;
    $('btnDeleteFile').disabled = false;
    $('editorEmpty').classList.add('hidden');
    $('codeEditorWrap').classList.remove('hidden');
    if ($('codeEditor').value !== f.content) {
      $('codeEditor').value = f.content;
    }
    updateLineNumbers();
  }

  function updateLineNumbers() {
    const lines = ($('codeEditor').value || '').split('\n').length;
    $('lineNumbers').textContent = Array.from({ length: Math.max(1, lines) }, (_, i) => i + 1).join('\n');
  }

  async function saveWorkspaceFile() {
    const f = state.openFile;
    if (!f || !f.dirty) return;
    try {
      const res = await api('/api/files/save', {
        method: 'POST',
        body: { project: state.project, path: f.path, content: f.content, expected_sha: f.sha256 },
      });
      f.sha256 = res.sha256;
      f.dirty = false;
      renderWorkspaceEditor();
      toast(`Kaydedildi: ${f.path}`, 'ok');
    } catch (err) {
      toast(err.message, 'err', 5000);
    }
  }

  async function createWorkspaceEntry(isDir = false) {
    const title = isDir ? 'Yeni Klasör Oluştur' : 'Yeni Dosya Oluştur';
    openModal(
      title,
      `<div class="form-field">
         <label>${isDir ? 'Klasör yolu (örn: src/utils)' : 'Dosya yolu (örn: todo.py veya docs/plan.md)'}</label>
         <input id="newEntryPath" class="input-dark mono" placeholder="${isDir ? 'src' : 'app.py'}" />
       </div>`,
      `<button class="btn btn-ghost" id="_cCancel">Vazgeç</button>
       <button class="btn btn-primary" id="_cOk">Oluştur</button>`
    );
    $('newEntryPath').focus();
    $('_cCancel').onclick = closeModal;
    const submitCreate = async () => {
      const rel = $('newEntryPath').value.trim();
      if (!rel) return;
      try {
        await api('/api/files/create', { method: 'POST', body: { project: state.project, path: rel, is_dir: isDir } });
        closeModal();
        await loadFiles();
        if (!isDir) await openWorkspaceFile(rel);
        toast(`Oluşturuldu: ${rel}`, 'ok');
      } catch (err) {
        toast(err.message, 'err');
      }
    };
    $('_cOk').onclick = submitCreate;
    $('newEntryPath').onkeydown = (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        submitCreate();
      }
    };
  }

  function setFilesMode(mode) {
    state.filesMode = mode;
    document.querySelectorAll('#filesModeToggle .seg-btn').forEach((b) => {
      b.classList.toggle('active', b.dataset.fmode === mode);
    });
    $('workspaceModePane').classList.toggle('hidden', mode !== 'workspace');
    $('wsEditorActions').classList.toggle('hidden', mode !== 'workspace');
    $('artifactsModePane').classList.toggle('hidden', mode !== 'artifacts');
    $('artDiffActions').classList.toggle('hidden', mode !== 'artifacts');
    if (mode === 'artifacts') renderArtifactsWorkbench();
  }

  async function renderArtifactsWorkbench() {
    const jobsWithArts = state.jobs.filter((j) => j.artifact_count > 0);
    const sel = $('artJobSelect');
    if (!jobsWithArts.length) {
      sel.innerHTML = '<option value="">Dosya üreten görev yok</option>';
      $('artFileList').innerHTML = '<div class="empty-inline">Henüz AI ajanlarının ürettiği aday dosya yok.</div>';
      $('diffFilePath').textContent = 'Aday dosya yok';
      $('diffViewer').innerHTML = '<div class="empty-inline" style="margin:20px;">Geliştirici/UX ajanları <code>&lt;&lt;&lt;FILE: yol&gt;&gt;&gt;</code> bloğu ürettiğinde burada satır satır Unified Diff ile inceleyebilirsin.</div>';
      return;
    }
    const chosenJobId = state.artJobId && jobsWithArts.some((j) => j.id === state.artJobId)
      ? state.artJobId
      : jobsWithArts[0].id;
    state.artJobId = chosenJobId;
    sel.innerHTML = jobsWithArts
      .map((j) => `<option value="${esc(j.id)}" ${j.id === chosenJobId ? 'selected' : ''}>${esc(j.id.slice(0, 8))} · ${j.artifact_count} dosya · ${esc(j.goal.slice(0, 34))}</option>`)
      .join('');

    const detail = await api(`/api/jobs/${encodeURIComponent(chosenJobId)}`);
    const arts = detail.artifacts || [];
    if (!state.artSelectedPath || !arts.some((a) => a.path === state.artSelectedPath)) {
      state.artSelectedPath = arts[0]?.path || null;
    }

    $('artFileList').innerHTML = arts
      .map(
        (a) => `
        <div class="art-item ${a.path === state.artSelectedPath ? 'active' : ''}" data-ap="${esc(a.path)}">
          <div class="art-item-top">
            <span class="mono art-item-path" title="${esc(a.path)}">${esc(a.path)}</span>
            <span class="pill ${a.published ? 'pill-emerald' : 'pill-amber'}">${a.published ? 'Uygulandı' : 'Aday'}</span>
          </div>
          <div class="muted-sm">${esc(a.agent_name)} · ${(a.bytes / 1024).toFixed(1)} KB</div>
        </div>`
      )
      .join('');

    $('artFileList').querySelectorAll('.art-item').forEach((el) => {
      el.onclick = () => {
        state.artSelectedPath = el.dataset.ap;
        renderArtifactsWorkbench();
      };
    });

    if (state.artSelectedPath) {
      await loadArtifactDiff(chosenJobId, state.artSelectedPath);
    }
  }

  async function loadArtifactDiff(jobId, relPath) {
    try {
      const data = await api(`/api/jobs/${encodeURIComponent(jobId)}/artifacts/${encodeURIComponent(relPath)}/diff`);
      state.artDiffData = data;
      $('diffFilePath').textContent = `${data.path} (${(data.bytes / 1024).toFixed(1)} KB · ${data.workspace_exists ? 'Güncelleme' : 'Yeni Dosya'})`;
      renderDiffContent();
    } catch (err) {
      toast(err.message, 'err');
    }
  }

  function setDiffView(mode) {
    state.diffView = mode;
    document.querySelectorAll('#diffViewToggle .seg-btn').forEach((x) => x.classList.toggle('active', x.dataset.dview === mode));
    renderDiffContent();
  }

  function renderDiffContent() {
    const d = state.artDiffData;
    if (!d) return;
    const viewer = $('diffViewer');
    if (state.diffView === 'preview') {
      const isDoc = /\.(md|markdown|txt)$/i.test(d.path || '');
      if (isDoc) {
        viewer.classList.remove('mono');
        viewer.innerHTML = `<div class="diff-preview-body">${formatRichText(d.content || '')}</div>`;
        return;
      }
      viewer.classList.add('mono');
      viewer.innerHTML = (d.content || '')
        .split('\n')
        .map((ln, idx) => `<div class="diff-line diff-ctx"><span class="muted-sm" style="display:inline-block;width:36px;">${idx + 1}</span>${esc(ln)}</div>`)
        .join('');
      return;
    }
    viewer.classList.add('mono');
    if (state.diffView === 'raw') {
      viewer.innerHTML = (d.content || '')
        .split('\n')
        .map((ln, idx) => `<div class="diff-line diff-ctx"><span class="muted-sm" style="display:inline-block;width:36px;">${idx + 1}</span>${esc(ln)}</div>`)
        .join('');
      return;
    }
    viewer.innerHTML = (d.diff || '(Değişiklik yok)')
      .split('\n')
      .map((ln) => {
        let cls = 'diff-ctx';
        if (ln.startsWith('@@')) cls = 'diff-hunk';
        else if (ln.startsWith('+') && !ln.startsWith('+++')) cls = 'diff-add';
        else if (ln.startsWith('-') && !ln.startsWith('---')) cls = 'diff-del';
        return `<div class="diff-line ${cls}">${esc(ln)}</div>`;
      })
      .join('');
  }

  async function publishArtifacts(allFiles = false) {
    if (!state.artJobId) return;
    const detail = await api(`/api/jobs/${encodeURIComponent(state.artJobId)}`);
    const paths = allFiles
      ? (detail.artifacts || []).map((a) => a.path)
      : state.artSelectedPath
      ? [state.artSelectedPath]
      : [];
    if (!paths.length) return toast('Uygulanacak dosya seçin.', 'warn');

    const ok = await confirmModal(
      'Dosyaları Projeye Uygula',
      `<p><strong>${paths.length}</strong> dosya <span class="mono">${esc(state.project)}</span> çalışma alanına atomik olarak yazılacak:</p>
       <div class="confirm-team-list mono">${paths.map((p) => `<div>• ${esc(p)}</div>`).join('')}</div>`,
      'Projeye Yaz',
      'btn-emerald'
    );
    if (!ok) return;

    try {
      const res = await api(`/api/jobs/${encodeURIComponent(state.artJobId)}/artifacts/publish`, {
        method: 'POST',
        body: { project: state.project, paths, confirmed: true },
      });
      toast(`${res.written.length} dosya projeye uygulandı!`, 'ok');
      await loadFiles();
      await renderArtifactsWorkbench();
    } catch (err) {
      toast(err.message, 'err', 5000);
    }
  }

  // =========================================================================
  // SCREEN 4: SKILL CENTER
  // =========================================================================
  async function loadSkills() {
    const res = await api('/api/skills');
    state.skills = res.skills || [];
    renderSkillsGrid();
  }

  function renderSkillsGrid() {
    const q = ($('skillSearch').value || '').trim().toLowerCase();
    const activeSet = new Set(state.activeChat?.skills || []);
    const baseList = state.skills.filter((s) => {
      if (state.skillFilter === 'approved' && (s.state !== 'approved' || s.archived)) return false;
      if (state.skillFilter === 'lab' && s.state !== 'lab') return false;
      if (state.skillFilter === 'archived' && !s.archived) return false;
      if (state.skillFilter === 'all' && s.archived) return false;
      if (q && !`${s.name} ${s.description} ${s.content}`.toLowerCase().includes(q)) return false;
      return true;
    });

    // Render Category Filter Bar with live per-category counts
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

    // 1. Live Quota Hero
    const allUsageRows = [];
    for (const acc of accounts) {
      for (const ur of acc.health?.usage || []) {
        allUsageRows.push({ account: acc.label, ...ur });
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
          <input id="renameAccInput" class="input-dark" maxlength="80" value="${esc(acc.label)}" placeholder="${esc(isEn ? 'e.g. Personal Gemini, School Gemini, Work GPT' : 'Ör: Kişisel Gemini, Okul Gemini, İş GPT')}" />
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
      } catch {}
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

  // =========================================================================
  // SCREEN 7: APP-WIDE SECOND BRAIN (2. BEYİN — OBSIDIAN MD + FTS5 + GRAF)
  // =========================================================================
  function updateBrainCounters() {
    const st = state.brainStats || { active: 0, total: 0, global_count: 0, project_count: 0, links_count: 0 };
    const active = Number(st.active || 0);
    if ($('brainPillLabel')) $('brainPillLabel').textContent = t('sb.brain_pill', { n: active });
    if ($('brainStatsPill')) {
      $('brainStatsPill').textContent = `${active} Aktif Not · ${st.global_count || 0} Global · ${st.links_count || 0} Bağlantı`;
    }
    if ($('brainVaultPathRow') && st.vault_path) {
      $('brainVaultPathRow').textContent = `Kasa: ${st.vault_path}`;
      $('brainVaultPathRow').title = `Obsidian / VS Code ile açılabilir: ${st.vault_path}`;
    }
  }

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
        const tagsHtml = (n.tags || []).slice(0, 3).map((t) => `<span class="brain-tag-chip">#${esc(t)}</span>`).join('');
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
    const tagsHtml = (note.tags || []).map((t) => `<span class="brain-tag-chip">#${esc(t)}</span>`).join('');
    const outLinks = note.outgoing_links || [];
    const backLinks = note.backlinks || [];

    // Highlight clickable [[wikilinks]] inside rendered markdown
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

  // =========================================================================
  // SCREEN 8: UNIVERSAL AGENT, PC ALLOWLISTED FOLDERS & 1-CLICK UNDO BACKUPS
  // =========================================================================
  function getScopedAgentRootIds(chatId) {
    const cid = chatId || state.activeChatId || '__default__';
    const allIds = (state.agentRoots || []).map((r) => r.id);
    const raw = state.chatAgentRootScope[cid];
    if (!Array.isArray(raw)) return allIds; // Explicit snapshot of currently registered roots (never null)
    const valid = new Set(allIds);
    return raw.filter((id) => valid.has(id));
  }

  function updateAgentCounters() {
    const roots = state.agentRoots || [];
    const cnt = roots.length;
    const scoped = getScopedAgentRootIds(state.activeChatId);
    if ($('agentRootsDockLabel')) {
      if (cnt === 0) {
        $('agentRootsDockLabel').textContent = t('sb.pc_folders_pill', { n: 0 });
      } else if (Array.isArray(scoped) && scoped.length === 0) {
        $('agentRootsDockLabel').textContent = t('agent.scope_only_proj');
      } else if (Array.isArray(scoped) && scoped.length < cnt) {
        $('agentRootsDockLabel').textContent = t('agent.scope_subset', { k: scoped.length, n: cnt });
      } else {
        $('agentRootsDockLabel').textContent = t('sb.pc_folders_pill', { n: cnt });
      }
    }
    if ($('btnAgentRootsDock')) {
      $('btnAgentRootsDock').classList.toggle('needs-root', cnt === 0);
    }
    if ($('agentRootsCountPill')) {
      $('agentRootsCountPill').textContent = curLang() === 'en' ? `${cnt} Folders` : `${cnt} Klasör`;
    }
  }

  function openAgentRootScopeModal() {
    const roots = state.agentRoots || [];
    if (!roots.length) {
      setView('agent');
      return;
    }
    const cid = state.activeChatId || '__default__';
    const curScope = getScopedAgentRootIds(cid);
    const activeSet = new Set(curScope);
    const rowsHtml = roots
      .map(
        (r) => `
        <label class="chip-toggle" style="display:flex;align-items:center;justify-content:space-between;gap:10px;padding:8px 10px;margin-bottom:6px;width:100%;box-sizing:border-box;">
          <span style="display:inline-flex;align-items:center;gap:8px;min-width:0;">
            <input type="checkbox" class="agent-scope-chk" value="${esc(r.id)}" ${activeSet.has(r.id) ? 'checked' : ''} />
            <span style="min-width:0;overflow:hidden;text-overflow:ellipsis;">
              <strong>${esc(r.label)}</strong>
              <span class="muted-sm mono" style="display:block;font-size:11px;word-break:break-all;">${esc(r.path)}</span>
            </span>
          </span>
          <span class="pill ${r.read_only ? 'pill-amber' : 'pill-emerald'}" style="flex-shrink:0;">${r.read_only ? 'RO' : 'RW'}</span>
        </label>`
      )
      .join('');
    openModal(
      t('agent.scope_modal_title'),
      `<p class="hint-text" style="margin:0 0 10px;">${esc(t('agent.scope_modal_desc'))}</p>
       <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px;">
         <button type="button" class="btn btn-sm btn-ghost" id="_scopeAll">${esc(t('agent.scope_all'))}</button>
         <button type="button" class="btn btn-sm btn-ghost" id="_scopeNone">${esc(t('agent.scope_none'))}</button>
         <button type="button" class="btn btn-sm btn-secondary" id="_scopeManage">${esc(t('agent.scope_manage'))}</button>
       </div>
       <div id="_scopeList">${rowsHtml}</div>`,
      `<button type="button" class="btn btn-ghost" id="_scopeCancel">${esc(t('modal.cancel'))}</button>
       <button type="button" class="btn btn-primary" id="_scopeSave">${esc(t('agent.scope_save'))}</button>`
    );
    if ($('_scopeCancel')) $('_scopeCancel').onclick = closeModal;
    if ($('_scopeAll')) {
      $('_scopeAll').onclick = () => document.querySelectorAll('.agent-scope-chk').forEach((c) => { c.checked = true; });
    }
    if ($('_scopeNone')) {
      $('_scopeNone').onclick = () => document.querySelectorAll('.agent-scope-chk').forEach((c) => { c.checked = false; });
    }
    if ($('_scopeManage')) {
      $('_scopeManage').onclick = () => {
        closeModal();
        setView('agent');
      };
    }
    if ($('_scopeSave')) {
      $('_scopeSave').onclick = () => {
        const picked = Array.from(document.querySelectorAll('.agent-scope-chk'))
          .filter((c) => c.checked)
          .map((c) => c.value);
        state.chatAgentRootScope[cid] = picked;
        updateAgentCounters();
        closeModal();
      };
    }
  }

  function openPendingRestoreReviewModal(review) {
    if (!review) return;
    const isEn = curLang() === 'en';
    const links = review.pending_project_links || {};
    const linkEntries = Object.entries(links);
    const pendingMode = String(review.pending_access_mode || '');
    const linksHtml = linkEntries.length
      ? `<div style="margin:10px 0;">
           <strong style="font-size:12.5px;">📁 ${isEn ? 'Restored External PC Folder Links (Not Mounted Yet):' : 'Yedekten Gelen Harici PC Klasörü Bağlantıları (Henüz Bağlanmadı):'}</strong>
           <div style="margin-top:6px;display:flex;flex-direction:column;gap:6px;">
             ${linkEntries
               .map(
                 ([proj, spec]) => `
                 <label style="display:flex;align-items:flex-start;gap:8px;padding:7px 9px;border-radius:8px;background:var(--bg-void);border:1px solid var(--border-subtle);font-size:12px;">
                   <input type="checkbox" class="_revLinkChk" value="${esc(proj)}" ${spec.exists ? '' : 'disabled'} />
                   <div style="min-width:0;flex:1;">
                     <div><strong>${esc(proj)}</strong> ${spec.exists ? `<span class="pill pill-emerald">${isEn ? 'Found on disk' : 'Diskte bulundu'}</span>` : `<span class="pill pill-red">${isEn ? 'Missing / moved' : 'Yol bulunamadı / taşınmış'}</span>`}</div>
                     <div class="muted-sm mono" style="word-break:break-all;margin-top:2px;">${esc(spec.path)}</div>
                   </div>
                 </label>`
               )
               .join('')}
           </div>
         </div>`
      : '';
    const modeHtml = pendingMode
      ? `<label class="chip-toggle" style="margin-top:8px;display:inline-flex;">
           <input type="checkbox" id="_revAcceptMode" />
           <span>⚡ ${isEn ? `Re-enable previous access mode (${pendingMode}) — currently clamped to Safe Mode` : `Önceki erişim modunu yeniden aç (${pendingMode}) — güvenlik gereği Korumalı Modda açıldı`}</span>
         </label>`
      : '';

    openModal(
      isEn ? '🛡 Review Restored Permissions' : '🛡 Geri Yüklenen İzinleri Gözden Geçir',
      `<div style="font-size:12.5px;line-height:1.5;">
         <p style="margin:0 0 8px;">${isEn
           ? 'Your chats, memories, and Second Brain notes are ready. For safety, restored external folder links and elevated access modes stay paused until you approve them on this profile.'
           : 'Sohbetlerin, hafızan ve 2. Beyin notların hazır. Güvenlik gereği yedekten gelen harici PC klasör bağlantıları ve geniş erişim modu sen bu profilde onaylayana kadar kapalı tutulur.'}</p>
         ${linksHtml}
         ${modeHtml}
       </div>`,
      `<button type="button" class="btn btn-ghost" id="_revDismiss">${isEn ? 'Keep Safe & Dismiss' : 'Korumalı Kal & Kapat'}</button>
       <button type="button" class="btn btn-primary" id="_revApply">${isEn ? 'Apply Selected' : 'Seçilenleri Onayla'}</button>`
    );
    const submitReview = async (applySelected) => {
      const accept_links = applySelected
        ? Array.from(document.querySelectorAll('._revLinkChk:checked')).map((el) => el.value)
        : [];
      const accept_access_mode = applySelected && Boolean($('_revAcceptMode')?.checked);
      try {
        const res = await api('/api/profile/review-restored', {
          method: 'POST',
          body: { accept_links, accept_access_mode },
        });
        closeModal();
        state.projectLinks = res.project_links || state.projectLinks;
        state.activeProjectFolder = state.projectLinks[state.project] || '';
        syncProjectFolderAndAccessUI({ syncToggles: true });
        await loadFiles();
        toast(isEn ? 'Restored permissions updated.' : 'Geri yüklenen izin tercihleri uygulandı.', 'ok', 4000);
      } catch (err) {
        toast(err.message, 'err', 5500);
      }
    };
    if ($('_revDismiss')) $('_revDismiss').onclick = () => submitReview(false);
    if ($('_revApply')) $('_revApply').onclick = () => submitReview(true);
  }

  function openExportProfileModal() {
    const isEn = curLang() === 'en';
    const links = state.projectLinks || {};
    const linkedEntries = Object.entries(links).filter(([, p]) => Boolean(p));
    const linkedHtml = linkedEntries.length
      ? `<div class="notice-banner" style="margin-top:8px;font-size:12px;">
           <strong>📁 ${isEn ? 'Linked External PC Folders (Links Only — Files NOT Copied):' : 'Bağlı Harici PC Klasörleri (Sadece Bağlantı — Dosyalar Kopyalanmaz):'}</strong>
           <ul style="margin:6px 0 0;padding-left:18px;">
             ${linkedEntries.map(([proj, path]) => `<li><strong>${esc(proj)}</strong>: <code>${esc(path)}</code></li>`).join('')}
           </ul>
           <div class="muted-sm" style="margin-top:4px;">${isEn ? 'Your real PC repositories stay safely on disk and are excluded from the profile ZIP.' : 'Gerçek PC kod klasörlerin diskte güvenle kalır; profil ZIP’ine yalnızca yol bağlantıları kaydedilir.'}</div>
         </div>`
      : '';
    openModal(
      isEn ? '📦 Safe Profile Backup Scope' : '📦 Güvenli Profil Yedeği Kapsamı',
      `<div style="font-size:12.5px;line-height:1.55;">
         <div style="margin-bottom:8px;">
           <strong style="color:#6ee7b7;">✓ ${isEn ? 'Included in Backup ZIP (SHA-256 verified):' : 'Yedek ZIP İçine Dahil Edilenler (SHA-256 doğrulamalı):'}</strong>
           <ul style="margin:5px 0 0;padding-left:18px;">
             <li>${isEn ? 'Projects, approved Skills, chats, shared project memory & Team DAG jobs' : 'Projeler, onaylı Skill’ler, sohbet geçmişi, ortak hafıza ve Ekip DAG görevleri'}</li>
             <li>${isEn ? 'Second Brain Markdown notes (credential-screened)' : '2. Beyin Markdown notları (sır/anahtar taramalı)'}</li>
             <li>${isEn ? 'App-managed workspace files (`workspaces/`) & user attachments' : 'Uygulama içi yönetilen çalışma alanı dosyaları (`workspaces/`) ve dosya ekleri'}</li>
             <li>${isEn ? 'Model/Token/Internet policy & linked folder metadata (`project_links.json`)' : 'Model/Token/İnternet politikası ve proje klasör bağlantıları (`project_links.json`)'}</li>
           </ul>
         </div>
         <div>
           <strong style="color:#fde68a;">🛡 ${isEn ? 'Excluded for Security & Size:' : 'Güvenlik ve Boyut İçin Hariç Tutulanlar:'}</strong>
           <ul style="margin:5px 0 0;padding-left:18px;">
             <li>${isEn ? 'API keys, Windows DPAPI credential vault, OAuth sessions & LAN PINs' : 'API anahtarları, DPAPI şifre kasası, OAuth oturumları ve LAN PIN kodları'}</li>
             <li>${isEn ? 'File contents of linked external PC repositories (disk folders stay untouched)' : 'Bağlı harici PC klasörlerinin dosya içerikleri (klasörler diskte kalır)'}</li>
           </ul>
         </div>
         ${linkedHtml}
       </div>`,
      `<button type="button" class="btn btn-ghost" id="_expBakCancel">${isEn ? 'Cancel' : 'Vazgeç'}</button>
       <button type="button" class="btn btn-primary" id="_expBakGo">📦 ${isEn ? 'Download Backup ZIP' : 'Yedeği İndir (.zip)'}</button>`
    );
    if ($('_expBakCancel')) $('_expBakCancel').onclick = closeModal;
    if ($('_expBakGo')) {
      $('_expBakGo').onclick = async () => {
        closeModal();
        await downloadSafeProfileBackup();
      };
    }
  }

  async function downloadSafeProfileBackup() {
    try {
      const resp = await fetch('/api/profile/export', { method: 'GET', credentials: 'same-origin' });
      if (!resp.ok) {
        let msg = `HTTP ${resp.status}`;
        try {
          const j = await resp.json();
          if (j?.error) msg = j.error;
        } catch (_) {}
        throw new Error(msg);
      }
      const blob = await resp.blob();
      const cd = resp.headers.get('Content-Disposition') || '';
      const m = cd.match(/filename="([^"]+)"/);
      const fname = m ? m[1] : `polyoffice-profile-backup.zip`;
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = fname;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 5000);
      toast(t('models.export_backup_ok'), 'ok', 4200);
    } catch (err) {
      toast(err.message || String(err), 'err', 5000);
    }
  }

  async function uploadAndRestoreProfileBackup(file) {
    if (!file) return;
    try {
      const buf = await file.arrayBuffer();
      const bytes = new Uint8Array(buf);
      let binary = '';
      const chunk = 0x8000;
      for (let i = 0; i < bytes.length; i += chunk) {
        binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
      }
      const data_b64 = btoa(binary);
      const baseName = String(file.name || 'restored').replace(/\.zip$/i, '');
      const res = await api('/api/profile/restore', {
        method: 'POST',
        body: { data_b64, profile_name: baseName },
      });
      const extCnt = Object.keys(res.linked_external_folders || {}).length;
      const extNote = extCnt
        ? (curLang() === 'en' ? ` · ${extCnt} linked PC folder ref(s) preserved` : ` · ${extCnt} bağlı PC klasörü bağlantısı korundu`)
        : '';
      toast(`${t('models.restore_backup_ok')} (${res.files_restored} dosya → ${res.destination}${extNote})`, 'ok', 8000);
    } catch (err) {
      toast(err.message || 'Profil yedeği geri yüklenemedi.', 'err', 7000);
    }
  }

  async function undoAgentBackup(backupId, opts = {}) {
    if (!backupId) return;
    const isEn = curLang() === 'en';
    try {
      const res = await api(`/api/agent/backups/${encodeURIComponent(backupId)}/undo`, {
        method: 'POST',
        body: { force: Boolean(opts.force), save_copy: Boolean(opts.save_copy) },
      });
      if (res.result?.action === 'saved_copy') {
        toast(
          isEn
            ? `Backup saved separately without overwriting your file: ${res.result.copy_path}`
            : `Yedek, güncel dosyanı ezmeden ayrı kaydedildi: ${res.result.copy_path}`,
          'ok',
          5500
        );
      } else {
        state.undoneBackupIds[backupId] = true;
        toast(
          isEn
            ? `Change undone: ${res.result?.path || backupId}`
            : `Değişiklik geri alındı: ${res.result?.path || backupId}`,
          'ok',
          4200
        );
      }
      renderChatThread();
      if (state.view === 'agent') await loadAgentScreen();
      if (state.view === 'files') await loadFiles();
    } catch (err) {
      if (err.status === 409 && err.data?.conflict) {
        const d = err.data;
        const canSaveCopy = Boolean(d.existed_before);
        openModal(
          isEn ? 'Undo Conflict — Newer Edits Detected' : 'Geri Al Çakışması — Daha Yeni Değişiklik Var',
          `
            <p style="margin:0 0 10px;">
              ${isEn
                ? 'This file was modified (or recreated) after the Agent action. Undoing directly would erase your newer edits.'
                : 'Bu dosya Agent işleminden sonra değiştirilmiş (veya yeniden oluşturulmuş). Doğrudan geri almak sonradan yaptığın düzenlemeleri silebilir.'}
            </p>
            <div class="mono" style="padding:8px 10px;border-radius:8px;background:var(--bg-void);border:1px solid var(--border-subtle);font-size:11.5px;word-break:break-all;margin-bottom:10px;">${esc(d.path || '')}</div>
            <p class="muted-sm" style="margin:0;">
              ${canSaveCopy
                ? (isEn ? 'You can safely save the backup as a separate sibling file, or force-restore the old version.' : 'Mevcut dosyanı koruyarak yedeği ayrı dosya olarak kaydedebilir ya da yine de eski sürüme dönebilirsin.')
                : (isEn ? 'Since this file was newly created by the Agent and later edited by you, forcing Undo will delete your edited file.' : 'Bu dosya Agent tarafından sıfırdan oluşturulup sonradan düzenlendiği için zorla Geri Al yapmak güncel dosyanı silecektir.')}
            </p>
          `,
          `
            <button type="button" class="btn btn-ghost" id="_ucCancel">${esc(t('turn.cancel_btn'))}</button>
            ${canSaveCopy ? `<button type="button" class="btn btn-emerald" id="_ucCopy">${isEn ? 'Save Backup Copy (Safe)' : 'Yedeği Ayrı Kaydet (Güvenli)'}</button>` : ''}
            <button type="button" class="btn btn-danger" id="_ucForce">${isEn ? 'Force Undo Anyway' : 'Yine de Geri Al'}</button>
          `
        );
        $('_ucCancel').onclick = closeModal;
        if ($('_ucCopy')) {
          $('_ucCopy').onclick = async () => {
            closeModal();
            await undoAgentBackup(backupId, { save_copy: true });
          };
        }
        $('_ucForce').onclick = async () => {
          closeModal();
          await undoAgentBackup(backupId, { force: true });
        };
        return;
      }
      toast(err.message, 'err', 5500);
    }
  }

  async function loadAgentScreen() {
    try {
      const [rRes, bRes, aRes, mRes] = await Promise.all([
        api('/api/agent/roots'),
        api('/api/agent/backups'),
        api('/api/agent/audit'),
        api('/api/mcp/servers'),
      ]);
      state.agentRoots = rRes.roots || [];
      state.agentBackups = bRes.backups || [];
      state.agentAudit = aRes.audit || [];
      state.mcpServers = mRes.servers || [];
      state.mcpPresets = mRes.presets || [];
      for (const b of state.agentBackups) {
        if (b.undone) state.undoneBackupIds[b.id] = true;
      }
      updateAgentCounters();
      renderAgentRoots();
      renderMcpServers();
      renderAgentBackups();
      renderAgentAudit();
    } catch (err) {
      toast(err.message, 'err');
    }
  }

  function openAddMcpModal(preset) {
    const p = preset || {};
    const defArgs = Array.isArray(p.args) ? p.args.join(' ') : '';
    openModal(
      '🔌 MCP Sunucusu Ekle (Stdio)',
      `<div class="form-field">
        <label>Sunucu Adı</label>
        <input id="mcpAddName" class="input-dark" value="${esc(p.name || '')}" placeholder="Örn: GitHub MCP veya Yerel Python MCP" />
      </div>
      <div class="form-field">
        <label>Komut (Executable)</label>
        <input id="mcpAddCmd" class="input-dark mono" value="${esc(p.command || 'npx')}" placeholder="npx / uvx / python / node" />
      </div>
      <div class="form-field">
        <label>Argümanlar (boşlukla ayrılmış)</label>
        <input id="mcpAddArgs" class="input-dark mono" value="${esc(defArgs)}" placeholder="-y @modelcontextprotocol/server-memory" />
      </div>
      <div class="form-field">
        <label>Açıklama (isteğe bağlı)</label>
        <input id="mcpAddDesc" class="input-dark" value="${esc(p.description || '')}" placeholder="Ne işe yarar?" />
      </div>
      <label class="chip-toggle chip-compact" style="margin-top:6px;">
        <input type="checkbox" id="mcpAddReadOnly" checked />
        <span>Salt-Okunur Başlat (Önerilen · yazma/silme araçlarını kilitler)</span>
      </label>`,
      `<button type="button" class="btn btn-ghost" id="_mcpCancel">Vazgeç</button><button type="button" class="btn btn-primary" id="_mcpSave">Ekle</button>`
    );
    $('mcpAddName')?.focus();
    if ($('_mcpCancel')) $('_mcpCancel').onclick = closeModal;
    const submitMcp = async () => {
      const name = $('mcpAddName').value.trim();
      const command = $('mcpAddCmd').value.trim();
      const args = $('mcpAddArgs').value.trim();
      const description = $('mcpAddDesc').value.trim();
      const read_only = Boolean($('mcpAddReadOnly').checked);
      if (!name || !command) {
        toast('Sunucu adı ve komut zorunludur.', 'warn');
        return;
      }
      try {
        const res = await api('/api/mcp/servers', {
          method: 'POST',
          body: { name, command, args, description, read_only, enabled: true },
        });
        closeModal();
        state.mcpServers = res.servers || [];
        renderMcpServers();
        toast(`MCP sunucusu eklendi: ${name}`, 'ok');
      } catch (err) {
        toast(err.message, 'err', 6000);
      }
    };
    if ($('_mcpSave')) $('_mcpSave').onclick = submitMcp;
    ['mcpAddName', 'mcpAddCmd', 'mcpAddArgs', 'mcpAddDesc'].forEach((fid) => {
      if ($(fid)) {
        $(fid).onkeydown = (e) => {
          if (e.key === 'Enter') {
            e.preventDefault();
            submitMcp();
          }
        };
      }
    });
  }

  function renderMcpServers() {
    const grid = $('mcpServersGrid');
    const preRow = $('mcpPresetsRow');
    const pill = $('mcpServersCountPill');
    if (pill) pill.textContent = curLang() === 'en' ? `${state.mcpServers.length} Servers` : `${state.mcpServers.length} Sunucu`;
    if (preRow) {
      const presets = state.mcpPresets || [];
      preRow.innerHTML = presets
        .map(
          (pr) =>
            `<button type="button" class="mcp-preset-btn" data-mcp-preset="${esc(pr.id)}" title="${esc(pr.description || '')}">+ ${esc(pr.name)}</button>`
        )
        .join('');
      preRow.querySelectorAll('[data-mcp-preset]').forEach((b) => {
        b.onclick = () => {
          const pr = presets.find((x) => x.id === b.dataset.mcpPreset);
          if (pr) openAddMcpModal(pr);
        };
      });
    }
    if (!grid) return;
    if (!state.mcpServers.length) {
      const isEnMcp = curLang() === 'en';
      grid.innerHTML = `
        <div class="empty-blueprint" style="grid-column:1/-1;">
          <div class="empty-icon">🔌</div>
          <div class="empty-title">${isEnMcp ? 'No MCP Plugin Servers Added Yet' : 'Henüz MCP Eklenti Sunucusu Eklenmedi'}</div>
          <div class="empty-desc">${isEnMcp ? 'Click a preset above or <strong>+ Add MCP Server</strong> to attach a local Python/Node stdio MCP server.' : 'Yukarıdaki hazır şablonlardan birine tıkla veya <strong>+ MCP Sunucusu Ekle</strong> ile kendi yerel Python/Node MCP sunucunu bağla.'}</div>
        </div>`;
      return;
    }
    grid.innerHTML = state.mcpServers
      .map((s) => {
        const tools = Array.isArray(s.tools) ? s.tools : [];
        const toolsHtml = tools.length
          ? `<div class="mcp-tools-chips">${tools
              .slice(0, 12)
              .map(
                (tl) =>
                  `<span class="mcp-tool-chip ${tl.mutating ? 'is-mut' : ''}" title="${esc(tl.description || '')}">${tl.mutating ? '✎ ' : ''}${esc(tl.name)}</span>`
              )
              .join('')}${tools.length > 12 ? `<span class="muted-sm">+${tools.length - 12}</span>` : ''}</div>`
          : `<div class="muted-sm" style="margin-top:6px;">${s.last_error ? `⚠ ${esc(s.last_error)}` : 'Araçları görmek için "🔍 Araçları Tara"ya tıkla.'}</div>`;
        const cmdLine = `${s.command} ${(s.args || []).join(' ')}`.trim();
        return `
          <div class="agent-root-card">
            <div class="agent-root-head">
              <span class="agent-root-title">🔌 ${esc(s.name)}</span>
              <div style="display:inline-flex;gap:5px;flex-wrap:wrap;">
                <span class="pill ${s.enabled ? 'pill-emerald' : 'pill-muted'}">${s.enabled ? 'AKTİF' : 'PASİF'}</span>
                <span class="pill ${s.read_only ? 'pill-amber' : 'pill-sky'}">${s.read_only ? 'SALT-OKUNUR' : 'YAZMA AÇIK'}</span>
              </div>
            </div>
            <div class="agent-root-path mono">${esc(cmdLine)}</div>
            ${toolsHtml}
            <div class="agent-root-foot" style="margin-top:10px;">
              <button type="button" class="btn btn-sm btn-secondary" data-mcp-disc="${esc(s.id)}">🔍 Araçları Tara</button>
              <div style="display:inline-flex;gap:5px;flex-wrap:wrap;">
                <button type="button" class="btn btn-sm btn-ghost" data-mcp-ro="${esc(s.id)}">${s.read_only ? 'Yazmaya Aç' : 'Salt-Okunur'}</button>
                <button type="button" class="btn btn-sm btn-ghost" data-mcp-en="${esc(s.id)}">${s.enabled ? 'Kapat' : 'Aç'}</button>
                <button type="button" class="btn btn-sm btn-danger" data-mcp-del="${esc(s.id)}">Sil</button>
              </div>
            </div>
          </div>`;
      })
      .join('');

    grid.querySelectorAll('[data-mcp-disc]').forEach((btn) => {
      btn.onclick = async () => {
        const sid = btn.dataset.mcpDisc;
        btn.disabled = true;
        btn.textContent = '⏳ Taranıyor…';
        try {
          const res = await api(`/api/mcp/servers/${encodeURIComponent(sid)}/discover`, { method: 'POST', body: {} });
          state.mcpServers = res.servers || [];
          renderMcpServers();
          toast(`${res.server?.name}: ${(res.server?.tools || []).length} araç keşfedildi.`, 'ok');
        } catch (err) {
          toast(err.message, 'err', 6500);
          await loadAgentScreen();
        }
      };
    });
    grid.querySelectorAll('[data-mcp-ro]').forEach((btn) => {
      btn.onclick = async () => {
        const s = state.mcpServers.find((x) => x.id === btn.dataset.mcpRo);
        if (!s) return;
        if (s.read_only) {
          const ok = await confirmModal(
            'MCP Sunucusu İçin Yazma İzni Ver',
            `<p><strong>${esc(s.name)}</strong> sunucusundaki yazma/değişiklik araçları Agent kullanımına açılsın mı?</p>`,
            'Yazmaya Aç',
            'btn-primary'
          );
          if (!ok) return;
        }
        const res = await api(`/api/mcp/servers/${encodeURIComponent(s.id)}/update`, {
          method: 'POST',
          body: { read_only: !s.read_only },
        });
        state.mcpServers = res.servers || [];
        renderMcpServers();
      };
    });
    grid.querySelectorAll('[data-mcp-en]').forEach((btn) => {
      btn.onclick = async () => {
        const s = state.mcpServers.find((x) => x.id === btn.dataset.mcpEn);
        if (!s) return;
        const res = await api(`/api/mcp/servers/${encodeURIComponent(s.id)}/update`, {
          method: 'POST',
          body: { enabled: !s.enabled },
        });
        state.mcpServers = res.servers || [];
        renderMcpServers();
      };
    });
    grid.querySelectorAll('[data-mcp-del]').forEach((btn) => {
      btn.onclick = async () => {
        const s = state.mcpServers.find((x) => x.id === btn.dataset.mcpDel);
        if (!s) return;
        const ok = await confirmModal('MCP Sunucusunu Sil', `<p><strong>${esc(s.name)}</strong> listeden kaldırılsın mı?</p>`, 'Sil', 'btn-danger');
        if (!ok) return;
        const res = await api(`/api/mcp/servers/${encodeURIComponent(s.id)}`, { method: 'DELETE' });
        state.mcpServers = res.servers || [];
        renderMcpServers();
      };
    });
  }

  function renderAgentRoots() {
    const grid = $('agentRootsGrid');
    if (!grid) return;
    if (!state.agentRoots.length) {
      grid.innerHTML = `
        <div class="empty-blueprint" style="grid-column:1/-1;">
          <div class="empty-icon">📁</div>
          <div class="empty-title">${curLang() === 'en' ? 'No External PC Folders Added Yet' : 'Henüz İzinli PC Klasörü Eklenmedi'}</div>
          <div class="empty-desc">${curLang() === 'en' ? 'Use <strong>📂 Browse</strong> above or enter a full folder path to grant Agent access to specific project directories.' : "Yukarıdan <strong>📂 Gözat</strong> ile veya tam klasör yolunu yazarak Agent'ın çalışabileceği proje klasörlerini ekle. Sadece buraya eklediğin klasörlere erişebilir."}</div>
        </div>`;
      return;
    }
    grid.innerHTML = state.agentRoots
      .map(
        (r) => `
        <div class="agent-root-card">
          <div class="agent-root-head">
            <span class="agent-root-title">📁 ${esc(r.label)}</span>
            <span class="pill ${r.read_only ? 'pill-amber' : 'pill-emerald'}">${r.read_only ? 'SALT-OKUNUR' : 'OKU + YAZ (Yedekli)'}</span>
          </div>
          <div class="agent-root-path mono">${esc(r.path)}</div>
          <div class="agent-root-foot">
            <span class="muted-sm">${r.exists ? '✓ Klasör erişilebilir' : '⚠ Klasör bulunamadı'}</span>
            <div style="display:inline-flex;gap:6px;">
              <button type="button" class="btn btn-sm btn-ghost" data-ar-toggle="${esc(r.id)}">${r.read_only ? 'Yazmaya Aç' : 'Salt-Okunur Yap'}</button>
              <button type="button" class="btn btn-sm btn-danger" data-ar-del="${esc(r.id)}">Kaldır</button>
            </div>
          </div>
        </div>`
      )
      .join('');

    grid.querySelectorAll('[data-ar-toggle]').forEach((btn) => {
      btn.onclick = async () => {
        const r = state.agentRoots.find((x) => x.id === btn.dataset.arToggle);
        if (!r) return;
        const willEnableWrite = Boolean(r.read_only);
        if (willEnableWrite) {
          const isEn = curLang() === 'en';
          const ok = await confirmModal(
            isEn ? 'Enable Write Access for Folder' : 'Klasör İçin Yazma İzni Ver',
            `<p style="margin:0 0 8px;">${isEn ? 'Grant the Universal Agent write permission (with automatic backups) for:' : 'Evrensel Agent’a bu klasörde yazma/düzenleme izni (otomatik yedekli) verilsin mi?'}</p>
             <div style="padding:8px 10px;border-radius:8px;background:var(--bg-void);border:1px solid var(--border-subtle);margin-bottom:6px;">
               <strong>${esc(r.label)}</strong>
               <div class="mono muted-sm" style="margin-top:3px;word-break:break-all;">${esc(r.path)}</div>
             </div>`,
            isEn ? 'Enable Write' : 'Yazmaya Aç',
            'btn-primary'
          );
          if (!ok) return;
        }
        await api(`/api/agent/roots/${encodeURIComponent(r.id)}/update`, {
          method: 'POST',
          body: { read_only: !r.read_only },
        });
        await loadAgentScreen();
        toast(`${r.label}: ${!r.read_only ? 'Salt-Okunur' : 'Oku+Yaz (Yedekli)'} yapıldı.`, 'ok');
      };
    });
    grid.querySelectorAll('[data-ar-del]').forEach((btn) => {
      btn.onclick = async () => {
        const r = state.agentRoots.find((x) => x.id === btn.dataset.arDel);
        if (!r) return;
        await api(`/api/agent/roots/${encodeURIComponent(r.id)}`, { method: 'DELETE' });
        await loadAgentScreen();
        toast(`İzin kaldırıldı: ${r.label}`, 'ok');
      };
    });
  }

  function formatColoredDiff(diffText) {
    return String(diffText || '(Değişiklik özeti yok)')
      .split('\n')
      .map((ln) => {
        let cls = 'diff-ctx';
        if (ln.startsWith('@@')) cls = 'diff-hunk';
        else if (ln.startsWith('+') && !ln.startsWith('+++')) cls = 'diff-add';
        else if (ln.startsWith('-') && !ln.startsWith('---')) cls = 'diff-del';
        return `<div class="${cls}">${esc(ln)}</div>`;
      })
      .join('');
  }

  function renderAgentBackups() {
    const list = $('agentBackupsList');
    if ($('agentBackupsCountPill')) {
      const activeCnt = state.agentBackups.filter((b) => !b.undone).length;
      $('agentBackupsCountPill').textContent = curLang() === 'en'
        ? `${activeCnt} Active / ${state.agentBackups.length} Total`
        : `${activeCnt} Aktif / ${state.agentBackups.length} Toplam`;
    }
    if (!list) return;
    if (!state.agentBackups.length) {
      list.innerHTML = `<div class="empty-inline">${curLang() === 'en' ? 'No PC files edited by Agent yet. Automatic Undo backups will appear here.' : 'Henüz Agent tarafından düzenlenmiş PC dosyası yok. Her düzenlemede otomatik yedek burada listelenir.'}</div>`;
      return;
    }
    list.innerHTML = state.agentBackups
      .map(
        (b) => `
        <div class="agent-backup-card ${b.undone ? 'is-undone' : ''}">
          <div class="agent-backup-top">
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
              <span class="pill ${b.undone ? 'pill-muted' : 'pill-emerald'}">${esc(b.op)}</span>
              <strong class="mono" style="font-size:12px;word-break:break-all;">${esc(b.path)}</strong>
              <span class="muted-sm">· ${esc(b.model || 'Agent')} · ${fmtTime(b.created_at)}</span>
            </div>
            <button type="button" class="btn btn-sm ${b.undone ? 'btn-ghost' : 'btn-secondary'}" data-sbak-undo="${esc(b.id)}" ${b.undone ? 'disabled' : ''}>${b.undone ? '✓ Geri Alındı' : '↶ Geri Al (Undo)'}</button>
          </div>
          ${b.diff_text ? `<details><summary class="muted-sm" style="cursor:pointer;font-weight:600;">Diff Görüntüle</summary><div class="agent-diff-pre mono">${formatColoredDiff(b.diff_text)}</div></details>` : ''}
        </div>`
      )
      .join('');

    list.querySelectorAll('[data-sbak-undo]').forEach((btn) => {
      btn.onclick = () => undoAgentBackup(btn.dataset.sbakUndo);
    });
  }

  function renderAgentAudit() {
    const wrap = $('agentAuditTable');
    if (!wrap) return;
    if (!state.agentAudit.length) {
      wrap.innerHTML = `<div class="empty-inline">${curLang() === 'en' ? 'No audit log entries yet.' : 'Henüz denetim kaydı yok.'}</div>`;
      return;
    }
    wrap.innerHTML = `
      <table class="data-table">
        <thead><tr><th>Saat</th><th>Araç</th><th>Durum</th><th>Hedef Yol</th><th>Detay</th><th>Model</th></tr></thead>
        <tbody>
          ${state.agentAudit
            .slice(0, 50)
            .map(
              (a) => `
              <tr>
                <td class="mono" style="white-space:nowrap;">${fmtTime(a.created_at)}</td>
                <td class="mono" style="white-space:nowrap;">${esc(a.tool)}</td>
                <td><span class="pill ${a.status === 'ok' ? 'pill-emerald' : 'pill-red'}">${a.status === 'ok' ? 'OK' : 'ENGELLENDİ'}</span></td>
                <td class="mono" style="max-width:300px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${esc(a.target_path)}">${esc(a.target_path)}</td>
                <td>${esc(a.detail)}</td>
                <td class="mono">${esc(a.model || '—')}</td>
              </tr>`
            )
            .join('')}
        </tbody>
      </table>`;
  }

  // =========================================================================
  // SCREEN 6: ANALYTICS & HISTORY
  // =========================================================================
  async function loadAnalytics() {
    if (!state.project) return;
    const data = await api(`/api/analytics?project=${encodeURIComponent(state.project)}`);
    state.analytics = data;
    const k = data.kpi;

    $('analyticsKpiGrid').innerHTML = `
      <div class="kpi-card"><div class="kpi-card-label">Toplam Görev</div><div class="kpi-card-val">${fmtNum(k.total_jobs)}</div></div>
      <div class="kpi-card"><div class="kpi-card-label">Tamamlanan</div><div class="kpi-card-val" style="color:var(--accent-emerald);">${fmtNum(k.completed_jobs)}</div></div>
      <div class="kpi-card"><div class="kpi-card-label">Toplam Token</div><div class="kpi-card-val">${fmtNum(k.total_tokens)}</div></div>
      <div class="kpi-card"><div class="kpi-card-label">Üretilen Dosya</div><div class="kpi-card-val" style="color:var(--accent-sky);">${fmtNum(k.total_artifacts)}</div></div>
      <div class="kpi-card"><div class="kpi-card-label">Tahmini API Maliyeti</div><div class="kpi-card-val">$${Number(k.total_usd || 0).toFixed(4)}</div></div>
    `;

    const renderBreakdown = (el, rows) => {
      if (!rows.length) {
        el.innerHTML = '<div class="empty-inline">Henüz kayıtlı kullanım verisi yok.</div>';
        return;
      }
      const maxTok = Math.max(1, ...rows.map((r) => r.total_tokens || 1));
      el.innerHTML = rows
        .map(
          (r) => `
          <div class="breakdown-row">
            <div class="breakdown-top">
              <span class="mono">${esc(r.label)}</span>
              <span class="muted-sm">${fmtNum(r.total_tokens)} tok · ${r.calls} çağrı</span>
            </div>
            <div class="breakdown-bar"><span style="width:${Math.max(4, Math.round((r.total_tokens / maxTok) * 100))}%"></span></div>
          </div>`
        )
        .join('');
    };

    renderBreakdown($('analyticsByModel'), data.by_model || []);
    renderBreakdown($('analyticsByAgent'), data.by_agent || []);

    const jobs = data.jobs || [];
    $('analyticsJobsTable').innerHTML = jobs.length
      ? `<table class="data-table">
           <thead><tr><th>ID</th><th>Hedef</th><th>Durum</th><th>Düğüm</th><th>Dosya</th><th>Token</th><th>Tarih</th></tr></thead>
           <tbody>
             ${jobs
               .map(
                 (j) => `
                 <tr data-jid="${esc(j.id)}">
                   <td class="mono">${esc(j.id.slice(0, 8))}</td>
                   <td style="color:var(--text-primary);">${esc(j.goal.slice(0, 72))}</td>
                   <td><span class="pill ${statePillClass(j.state)}">${esc(stateLabel(j.state))}</span></td>
                   <td>${j.completed_nodes}/${j.node_count}</td>
                   <td>${j.artifact_count}</td>
                   <td class="mono">${fmtNum(j.total_tokens)}</td>
                   <td>${fmtTime(j.created_at)}</td>
                 </tr>`
               )
               .join('')}
           </tbody>
         </table>`
      : '<div class="empty-inline">Bu projede henüz görev geçmişi yok.</div>';

    document.querySelectorAll('#analyticsJobsTable tbody tr').forEach((tr) => {
      tr.onclick = () => {
        state.currentJobId = tr.dataset.jid;
        setView('live');
      };
    });
  }

  // =========================================================================
  // RIGHT OBSERVER (DANIŞMAN) SIDEBAR
  // =========================================================================
  async function loadObserverHistory() {
    if (!state.project) return;
    const res = await api(`/api/observer?project=${encodeURIComponent(state.project)}`);
    state.observerMessages = res.messages || [];
    renderObserverMessages();
  }

  function stopObserverTimer() {
    if (state.observerTimer) {
      clearInterval(state.observerTimer);
      state.observerTimer = null;
    }
  }

  function applyObserverDone(d) {
    if (!d) return;
    if (d.project && d.project !== state.project) return;
    const aid = String(d.ask_id || d.message?.id || '');
    const ev = ops.handleEvent({
      kind: 'observer',
      phase: 'done',
      serverId: aid,
      clientRequestId: d.client_request_id,
    });
    if (!ev.matched) return;
    state.observerStreamingId = null;
    state.observerStreamingText = '';
    stopObserverTimer();
    if (d.message && !state.observerMessages.some((m) => m.id === d.message.id)) {
      state.observerMessages.push(d.message);
    }
    renderObserverMessages();
  }

  function applyObserverError(d) {
    if (!d) return;
    if (d.project && d.project !== state.project) return;
    const aid = String(d.ask_id || '');
    const ev = ops.handleEvent({
      kind: 'observer',
      phase: d.cancelled ? 'cancelled' : 'error',
      serverId: aid,
      clientRequestId: d.client_request_id,
    });
    if (!ev.matched) return;
    state.observerStreamingId = null;
    state.observerStreamingText = '';
    stopObserverTimer();
    toast(d.cancelled ? 'Danışman yanıtı iptal edildi.' : `Danışman hatası: ${d.error || 'Bilinmeyen hata'}`, d.cancelled ? 'warn' : 'err', 5000);
    renderObserverMessages();
  }

  async function reconcileActiveObserver(askId) {
    if (!askId || askId === 'pending') return;
    const st = await api(`/api/observer/${encodeURIComponent(askId)}`);
    const cid = st.client_request_id || ops.active('observer')?.reqId || '';
    if (st.status === 'done' && st.message) {
      applyObserverDone({ ask_id: askId, client_request_id: cid, project: st.project || state.project, message: st.message });
    } else if (st.status === 'error' || st.status === 'cancelled') {
      applyObserverError({
        ask_id: askId,
        client_request_id: cid,
        project: st.project || state.project,
        error: st.error || 'Danışman isteği tamamlanamadı.',
        cancelled: st.status === 'cancelled' || Boolean(st.cancelled),
      });
    } else if (st.status === 'unknown' && state.observerStreamingId === askId) {
      applyObserverError({ ask_id: askId, client_request_id: cid, project: state.project, error: 'Danışman isteği sunucuda bulunamadı.' });
    }
  }

  function startObserverTimer() {
    stopObserverTimer();
    let ticks = 0;
    state.observerTimer = setInterval(() => {
      ticks += 1;
      if (!state.observerStreamingId) {
        stopObserverTimer();
        return;
      }
      const secs = Math.max(0, Math.floor((Date.now() - (state.observerStartedAt || Date.now())) / 1000));
      const el = $('obsLiveElapsed');
      if (el) el.textContent = `${curLang() === 'en' ? 'Answering…' : 'Yanıtlıyor…'} ${secs}s`;
      if (ticks % 5 === 0 && state.observerStreamingId && state.observerStreamingId !== 'pending') {
        reconcileActiveObserver(state.observerStreamingId).catch(() => {});
      }
    }, 1000);
  }

  async function cancelActiveObserver() {
    const cancelledOp = ops.cancelActive('observer');
    const aid = cancelledOp?.serverId || state.observerStreamingId;
    if (aid && aid !== 'pending') {
      try {
        await api(`/api/observer/${encodeURIComponent(aid)}/cancel`, { method: 'POST', body: {} });
      } catch {}
    }
    state.observerStreamingId = null;
    state.observerStreamingText = '';
    stopObserverTimer();
    renderObserverMessages();
    toast('Danışman yanıtı iptal edildi.', 'warn', 2800);
  }

  function renderObserverMessages() {
    const box = $('observerMessages');
    if (!state.observerMessages.length && !state.observerStreamingId) {
      box.innerHTML = `
        <div class="obs-welcome">
          <div class="obs-welcome-icon">✦</div>
          <div class="obs-welcome-title">${esc(t('obs.empty_t'))}</div>
          <p>${esc(t('obs.empty_d'))}</p>
        </div>`;
      return;
    }
    let html = state.observerMessages
      .map((m) => {
        const obsDur = Number(m.duration_ms || 0);
        const obsDurTxt = obsDur >= 1000 ? `${(obsDur / 1000).toFixed(1)}s` : obsDur > 0 ? `${obsDur}ms` : '';
        const obsTok = Number(m.usage?.total_tokens || 0);
        const obsCached = Number(m.usage?.cached_tokens || 0);
        const obsShortK = (v) => (v >= 1000 ? `${(v / 1000).toFixed(1)}K` : String(v));
        const obsMetaParts = [
          m.model || '',
          obsDurTxt,
          obsTok ? `${fmtNum(obsTok)} tok${obsCached > 0 ? ` (${obsShortK(obsCached)} ${curLang() === 'en' ? 'cached' : 'önbellek'})` : ''}` : '',
        ].filter(Boolean);
        return `
        <div class="obs-msg ${esc(m.role)}">
          ${obsMetaParts.length ? `<div class="obs-msg-meta mono">${esc(obsMetaParts.join(' · '))}</div>` : ''}
          <div class="obs-msg-body">${formatRichText(m.text)}</div>
        </div>`;
      })
      .join('');
    if (state.observerStreamingId) {
      const secs = Math.max(0, Math.floor((Date.now() - (state.observerStartedAt || Date.now())) / 1000));
      html += `
        <div class="obs-msg assistant">
          <div class="obs-live-head">
            <span class="obs-live-status"><span class="home-answer-dot running"></span><span id="obsLiveElapsed">${curLang() === 'en' ? 'Answering…' : 'Yanıtlıyor…'} ${secs}s</span></span>
            <button type="button" id="btnCancelObserver" class="obs-cancel-btn">■ ${curLang() === 'en' ? 'Cancel' : 'İptal'}</button>
          </div>
          <div class="obs-msg-body">${formatRichText(state.observerStreamingText || '…')}</div>
        </div>`;
    }
    const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 90;
    box.innerHTML = html;
    if ($('btnCancelObserver')) {
      $('btnCancelObserver').onclick = cancelActiveObserver;
    }
    if (nearBottom || !state.observerStreamingId) {
      box.scrollTop = box.scrollHeight;
    }
  }

  async function sendObserverPrompt() {
    const prompt = $('observerInput').value.trim();
    if (!prompt) return;
    if (state.observerStreamingId) {
      return toast('Danışman zaten yanıt üretiyor; lütfen bekleyin veya İptal tıklayın.', 'warn');
    }
    const raw = $('observerModelSelect').value || 'mock-local::mock-coder::medium';
    const [account_id, model, effort] = raw.split('::');
    const acc = accountById(account_id);
    let allowPaid = false;
    if (acc?.is_paid_api) {
      const ok = await confirmModal(
        'Ücretli API Danışman Onayı',
        `<p><strong>${esc(acc.label)}</strong> · <span class="mono">${esc(model)}</span> ücretli API üzerinden Danışman sorusu gönderilecek.</p>`,
        'Gönder',
        'btn-primary'
      );
      if (!ok) return;
      allowPaid = true;
    }

    $('observerInput').value = '';
    const obsOp = ops.begin({ kind: 'observer', project: state.project });
    const tmpId = `tmp-${Date.now()}`;
    state.observerMessages.push({ id: tmpId, role: 'user', text: prompt });
    state.observerStreamingId = 'pending';
    state.observerStreamingText = '';
    state.observerStartedAt = Date.now();
    renderObserverMessages();
    startObserverTimer();
    const obsBox = $('observerMessages');
    if (obsBox) obsBox.scrollTop = obsBox.scrollHeight;

    try {
      const res = await api('/api/observer/ask', {
        method: 'POST',
        body: {
          project: state.project,
          client_request_id: obsOp.reqId,
          prompt,
          account_id,
          model,
          effort: effort || 'default',
          include_files: $('chkObserverFiles').checked,
          allow_paid_api: allowPaid,
          use_brain: isBrainEnabled(),
          token_mode: currentTokenMode(),
          language: curLang(),
          confirmed: true,
        },
      });
      const aid = res?.ask_id || '';
      const bind = ops.bindServerId('observer', obsOp.reqId, aid);
      if (bind.shouldCancelServer && aid) {
        api(`/api/observer/${encodeURIComponent(aid)}/cancel`, { method: 'POST', body: {} }).catch(() => {});
        return;
      }
      if (bind.bound && aid) {
        state.observerStreamingId = aid;
        if (state.sseHadDisconnect) {
          reconcileActiveObserver(aid).catch(() => {});
        }
      }
    } catch (err) {
      const ev = ops.handleEvent({ kind: 'observer', phase: 'error', clientRequestId: obsOp.reqId });
      if (!ev.matched) return;
      state.observerStreamingId = null;
      stopObserverTimer();
      state.observerMessages = state.observerMessages.filter((m) => m.id !== tmpId);
      if (!$('observerInput').value.trim()) $('observerInput').value = prompt;
      toast(err.message, 'err', 5000);
      renderObserverMessages();
    }
  }

  // =========================================================================
  // EVENT BINDINGS & INIT
  // =========================================================================
  function bindEvents() {
    // Activity bar navigation
    document.querySelectorAll('.act-btn').forEach((btn) => {
      btn.onclick = () => setView(btn.dataset.view);
    });

    // Soft 3-dot topbar dropdown menu
    const syncTopbarMoreStates = () => {
      const isEn = curLang() === 'en';
      const expOpen = Boolean($('explorerPane') && !$('explorerPane').classList.contains('hidden'));
      const obsOpen = Boolean($('observerPane') && !$('observerPane').classList.contains('hidden'));
      if ($('tmmExplorerState')) $('tmmExplorerState').textContent = expOpen ? (isEn ? 'On' : 'Açık') : (isEn ? 'Off' : 'Kapalı');
      if ($('tmmObserverState')) $('tmmObserverState').textContent = obsOpen ? (isEn ? 'On' : 'Açık') : (isEn ? 'Off' : 'Kapalı');
      const rem = state.remote || {};
      if ($('topbarMoreDot')) $('topbarMoreDot').classList.toggle('hidden', !(rem.enabled || rem.tunnel_enabled));
    };
    const setTopbarMoreOpen = (open) => {
      state.topbarMoreOpen = Boolean(open);
      const menu = $('topbarMoreMenu');
      const btn = $('btnTopbarMore');
      if (menu) {
        menu.classList.toggle('open', state.topbarMoreOpen);
        menu.setAttribute('aria-hidden', state.topbarMoreOpen ? 'false' : 'true');
      }
      if (btn) {
        btn.classList.toggle('active', state.topbarMoreOpen);
        btn.setAttribute('aria-expanded', state.topbarMoreOpen ? 'true' : 'false');
      }
      if (state.topbarMoreOpen) syncTopbarMoreStates();
    };
    if ($('btnTopbarMore')) {
      $('btnTopbarMore').onclick = (e) => {
        e.stopPropagation();
        setTopbarMoreOpen(!state.topbarMoreOpen);
      };
    }
    if ($('topbarMoreMenu')) {
      $('topbarMoreMenu').onclick = (e) => e.stopPropagation();
    }
    document.addEventListener('click', () => {
      if (state.topbarMoreOpen) setTopbarMoreOpen(false);
    });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && state.topbarMoreOpen) setTopbarMoreOpen(false);
    });

    // Global status pill jumps to live view if jobs exist
    if ($('globalStatusPill')) {
      $('globalStatusPill').onclick = () => {
        if (state.jobs.length) setView('live');
        else setView('providers');
      };
    }
    $('quotaMiniBtn').onclick = () => {
      setTopbarMoreOpen(false);
      setView('providers');
    };

    if ($('btnRemoteAccess')) {
      $('btnRemoteAccess').onclick = () => {
        setTopbarMoreOpen(false);
        openRemoteAccessModal();
      };
    }

    // Mobile Bottom Navigation & Slide-Over Drawer
    const toggleMobLeftDrawer = () => {
      const opening = !document.body.classList.contains('mob-left-open');
      closeMobileDrawers();
      if (opening) {
        $('explorerPane').classList.remove('hidden');
        document.body.classList.add('mob-left-open');
        if ($('mobileDrawerScrim')) $('mobileDrawerScrim').classList.remove('hidden');
      }
      syncMobileNavActive(state.view);
    };
    if ($('mobileDrawerScrim')) {
      $('mobileDrawerScrim').onclick = () => {
        closeMobileDrawers();
        syncMobileNavActive(state.view);
      };
    }
    document.querySelectorAll('.mob-nav-btn').forEach((btn) => {
      btn.onclick = () => {
        const target = btn.dataset.mobNav;
        if (target === 'chats') {
          toggleMobLeftDrawer();
        } else {
          closeMobileDrawers();
          setView(target);
        }
      };
    });

    // Toggle sidebars
    $('btnToggleExplorer').onclick = () => {
      if (window.innerWidth <= 768) {
        setTopbarMoreOpen(false);
        toggleMobLeftDrawer();
        return;
      }
      state.userToggledExplorer = true;
      const hidden = $('explorerPane').classList.toggle('hidden');
      $('btnToggleExplorer').classList.toggle('active', !hidden);
      syncTopbarMoreStates();
      if (state.officeSubTab === 'team') requestAnimationFrame(() => drawArchFlowWires());
    };
    $('btnToggleObserver').onclick = () => {
      if (window.innerWidth <= 768) {
        setTopbarMoreOpen(false);
        const opening = !document.body.classList.contains('mob-right-open');
        closeMobileDrawers();
        if (opening) {
          $('observerPane').classList.remove('hidden');
          document.body.classList.add('mob-right-open');
          if ($('mobileDrawerScrim')) $('mobileDrawerScrim').classList.remove('hidden');
        }
        return;
      }
      state.userToggledObserver = true;
      const hidden = $('observerPane').classList.toggle('hidden');
      $('btnToggleObserver').classList.toggle('active', !hidden);
      syncTopbarMoreStates();
      if (state.officeSubTab === 'team') requestAnimationFrame(() => drawArchFlowWires());
    };

    const applyResponsiveSidebars = () => {
      const w = window.innerWidth;
      if (!state.userToggledObserver) {
        // Keep right Advisor panel collapsed by default for clean ChatGPT / Antigravity focus
        $('observerPane').classList.add('hidden');
        $('btnToggleObserver').classList.remove('active');
      }
      if (!state.userToggledExplorer) {
        const hideExp = w < 900;
        $('explorerPane').classList.toggle('hidden', hideExp);
        $('btnToggleExplorer').classList.toggle('active', !hideExp);
      }
      syncTopbarMoreStates();
      if (state.officeSubTab === 'team' && state.archViewMode === 'graph') {
        requestAnimationFrame(() => drawArchFlowWires());
      }
    };
    window.addEventListener('resize', applyResponsiveSidebars);
    applyResponsiveSidebars();

    // Frameless desktop window controls & topbar drag
    const callWindowAction = async (payload) => {
      try {
        const res = await api('/api/window/action', { method: 'POST', body: payload });
        if (typeof res.frameless === 'boolean') state.windowFrameless = res.frameless;
        if (typeof res.maximized === 'boolean') state.windowMaximized = res.maximized;
        syncWindowControlsUI();
      } catch {}
    };
    if ($('btnWinMin')) $('btnWinMin').onclick = () => callWindowAction({ action: 'minimize' });
    if ($('btnWinMax')) $('btnWinMax').onclick = () => callWindowAction({ action: 'toggle_maximize' });
    if ($('btnWinClose')) $('btnWinClose').onclick = () => callWindowAction({ action: 'close' });
    const topbarEl = document.querySelector('.topbar');
    if (topbarEl) {
      topbarEl.addEventListener('dblclick', (e) => {
        if (!state.windowFrameless) return;
        if (e.target.closest('button, input, select, a, .topbar-more-menu')) return;
        callWindowAction({ action: 'toggle_maximize' });
      });
      let dragActive = false;
      let lastSX = 0;
      let lastSY = 0;
      let pendingDX = 0;
      let pendingDY = 0;
      let dragBusy = false;
      const flushDrag = async () => {
        if (dragBusy || (!pendingDX && !pendingDY)) return;
        dragBusy = true;
        const dx = pendingDX;
        const dy = pendingDY;
        pendingDX = 0;
        pendingDY = 0;
        await callWindowAction({ action: 'move_by', dx, dy });
        dragBusy = false;
        if (pendingDX || pendingDY) flushDrag();
      };
      topbarEl.addEventListener('mousedown', (e) => {
        if (!state.windowFrameless || e.button !== 0) return;
        if (e.target.closest('button, input, select, a, .topbar-more-menu')) return;
        dragActive = true;
        lastSX = e.screenX;
        lastSY = e.screenY;
      });
      window.addEventListener('mousemove', (e) => {
        if (!dragActive) return;
        const dx = Math.round(e.screenX - lastSX);
        const dy = Math.round(e.screenY - lastSY);
        if (!dx && !dy) return;
        lastSX = e.screenX;
        lastSY = e.screenY;
        pendingDX += dx;
        pendingDY += dy;
        flushDrag();
      });
      window.addEventListener('mouseup', () => {
        dragActive = false;
      });
    }

    // Project picker & new folder/project
    $('projectSelect').onchange = async () => {
      await switchProjectFolder($('projectSelect').value);
    };
    $('btnNewProject').onclick = () => openCreateFolderModal('');

    if ($('btnLinkProjectFolder')) {
      $('btnLinkProjectFolder').onclick = () => {
        setTopbarMoreOpen(false);
        if (!state.project) return;
        const isEn = curLang() === 'en';
        const curLinked = String(state.activeProjectFolder || (state.projectLinks && state.projectLinks[state.project]) || '').trim();
        openModal(
          isEn ? `Link PC Folder — ${state.project}` : `Projeyi PC Klasörüne Bağla — ${state.project}`,
          `<p class="muted" style="font-size:12.5px;margin:0 0 12px;">
             ${isEn
               ? 'Bind this project directly to a local PC repository/folder so Files, Universal Agent, and Multi-AI Team can read, edit, and test your real codebase directly (every edit creates a 1-click SHA-256 Undo backup).'
               : 'Bu projeyi doğrudan yerel bir PC klasörüne bağla. Bağlandığında Dosyalar sekmesi, Agent, Çoklu Ajan Ekibi ve Danışman gerçek kod tabanın üzerinde doğrudan çalışır (her değişiklikte otomatik SHA-256 Geri Al yedeği alınır).'}
           </p>
           ${curLinked ? `<div class="notice-banner" style="margin-bottom:10px;font-size:12px;">✓ ${isEn ? 'Currently linked' : 'Şu an bağlı'}: <code>${esc(curLinked)}</code></div>` : ''}
           <div class="form-field">
             <label>${isEn ? 'Local Folder Path' : 'Yerel Klasör Yolu'}</label>
             <div style="display:flex;gap:6px;">
               <input id="linkFolderInput" class="input-dark" style="flex:1;" value="${esc(curLinked)}" placeholder="C:\\Users\\...\\PolyOffice_v1.0_dev" />
               <button type="button" class="btn btn-ghost btn-sm" id="_lfBrowse">📂 ${isEn ? 'Browse' : 'Klasör Seç'}</button>
             </div>
           </div>`,
          `${curLinked ? `<button class="btn btn-ghost" id="_lfUnlink" style="margin-right:auto;color:#fca5a5;">${isEn ? 'Unlink Folder' : 'Bağlantıyı Kaldır'}</button>` : ''}
           <button class="btn btn-ghost" id="_lfCancel">${isEn ? 'Cancel' : 'Vazgeç'}</button>
           <button class="btn btn-primary" id="_lfSave">${isEn ? 'Link Folder' : 'Klasörü Bağla'}</button>`
        );
        $('_lfCancel').onclick = closeModal;
        $('_lfBrowse').onclick = async () => {
          try {
            const p = await api('/api/agent/pick-folder', { method: 'POST', body: {} });
            if (p.path && $('linkFolderInput')) $('linkFolderInput').value = p.path;
          } catch (err) {
            toast(err.message, 'err');
          }
        };
        if ($('_lfUnlink')) {
          $('_lfUnlink').onclick = async () => {
            try {
              const res = await api('/api/projects/unlink-folder', { method: 'POST', body: { project: state.project } });
              state.projectLinks = res.project_links || {};
              state.activeProjectFolder = '';
              syncProjectFolderAndAccessUI();
              await loadFiles();
              closeModal();
              toast(isEn ? 'Project folder unlinked (PC files untouched).' : 'Klasör bağlantısı kaldırıldı (PC dosyalarına dokunulmadı).', 'ok');
            } catch (err) {
              toast(err.message, 'err');
            }
          };
        }
        $('_lfSave').onclick = async () => {
          const pathVal = ($('linkFolderInput')?.value || '').trim();
          if (!pathVal) {
            toast(isEn ? 'Select or enter a folder path.' : 'Bir klasör yolu seçin veya yazın.', 'warn');
            return;
          }
          try {
            const res = await api('/api/projects/link-folder', { method: 'POST', body: { project: state.project, path: pathVal } });
            state.projectLinks = res.project_links || {};
            state.activeProjectFolder = res.linked_path || pathVal;
            syncProjectFolderAndAccessUI();
            await loadFiles();
            closeModal();
            toast(
              isEn
                ? `Linked to ${res.linked_path} (${res.entries_count || 0} items)`
                : `Bağlandı: ${res.linked_path} (${res.entries_count || 0} öğe)`,
              'ok',
              4500
            );
          } catch (err) {
            toast(err.message, 'err', 5500);
          }
        };
      };
    }

    if ($('accessModeSelect')) {
      $('accessModeSelect').onchange = async () => {
        const prev = state.policy?.access_mode || 'safe';
        const nextMode = $('accessModeSelect').value;
        const isEn = curLang() === 'en';
        const applyMode = async (modeVal, extra = {}) => {
          try {
            await savePolicy({ ...(state.policy || {}), access_mode: modeVal, ...extra });
            syncProjectFolderAndAccessUI({ syncToggles: true });
            const msgs = isEn
              ? {
                  safe: '🛡 Safe Mode enabled (allowlisted folders & isolated tests only).',
                  project: '🛠 Project Dev Mode enabled (live tool-using Team + project editing & tests).',
                  full: '⚡ Full Desktop Access enabled (unrestricted user PC paths, downloads & dev commands; vault/OS protected).',
                }
              : {
                  safe: '🛡 Korumalı Mod aktif (yalnız izinli klasörler ve yalıtılmış komutlar).',
                  project: '🛠 Proje Geliştirme Modu aktif (canlı araçlı Ekip + proje içi kod düzenleme ve testler).',
                  full: '⚡ Tam Yetki Modu aktif (serbest PC klasör erişimi, dosya indirme ve geliştirici komutları; kasa/Windows korunur).',
                };
            toast(msgs[modeVal] || modeVal, modeVal === 'full' ? 'warn' : 'ok', 5000);
          } catch (err) {
            toast(err.message, 'err', 5000);
            syncProjectFolderAndAccessUI();
          }
        };
        if (nextMode === 'full' && prev !== 'full') {
          $('accessModeSelect').value = prev;
          openModal(
            isEn ? '⚡ Enable Full Desktop Access Mode?' : '⚡ Tam Yetki (Geliştirici) Modu Açılsın mı?',
            `<div style="font-size:13px;line-height:1.55;">
               <p style="margin:0 0 10px;">${isEn
                 ? 'This gives PolyOffice Agent & Multi-AI Team Codex/Antigravity-level freedom on this PC:'
                 : 'Bu mod PolyOffice Agent ve Çoklu Ajan Ekibine bu bilgisayarda Codex / Antigravity düzeyinde özgürlük verir:'}</p>
               <ul style="margin:0 0 12px;padding-left:18px;">
                 <li>${isEn ? 'Read, search & edit any user PC folder directly without pre-registering.' : 'Önceden klasör kaydetmeden bilgisayardaki tüm kullanıcı klasörlerini tarama ve düzenleme.'}</li>
                 <li>${isEn ? 'Download files from public URLs (`web_download`).' : 'İnternetten dosya indirme (`web_download`) ve paket/bağımlılık kurma.'}</li>
                 <li>${isEn ? 'Run full developer commands (`pip`, `npm`, `git`, `python`, `curl`, scripts) — runs directly under ProcessTreeGuard WITHOUT Windows MXC OS isolation (for isolated verification commands use Project Dev mode).' : 'Tam geliştirici komutları çalıştırma (`pip`, `npm`, `git`, `python`, `curl`, betikler) — ⚠️ Bu modda komutlar Windows MXC yalıtımı OLMADAN doğrudan ProcessTreeGuard altında çalışır (yalıtımlı test komutları için Proje Geliştirme modunu kullan).'}</li>
                 <li>${isEn ? 'Multi-AI Team specialists actively inspect, edit & test your linked project.' : 'Çoklu Ajan Ekibi (⚡ Ekip) uzmanlarının projeyi canlı tarayıp doğrudan geliştirmesi.'}</li>
               </ul>
               <div class="notice-banner" style="font-size:12px;">
                 🛡 ${isEn
                   ? 'Still protected: Windows system folders, browser profiles, .ssh, DPAPI credential vault, catastrophic wipe commands — and every file edit takes an automatic 1-click SHA-256 Undo backup.'
                   : 'Hâlâ korumalı: Windows sistem klasörleri, tarayıcı profilleri, .ssh, şifre kasası (vault) ve yıkıcı OS komutları kalıcı olarak engellidir; her dosya düzenlemesinde otomatik 1-tık SHA-256 Geri Al yedeği alınır.'}
               </div>
             </div>`,
            `<button class="btn btn-ghost" id="_amCancel">${isEn ? 'Cancel' : 'Vazgeç'}</button>
             <button class="btn btn-secondary" id="_amConfirmTimed">⏱ ${isEn ? '1 Hour (Recommended)' : '1 Saatlik Aç (Önerilen)'}</button>
             <button class="btn btn-primary" id="_amConfirm" style="background:#d97706;border-color:#f59e0b;">⚡ ${isEn ? 'Enable Permanently' : 'Kalıcı Aç'}</button>`
          );
          $('_amCancel').onclick = () => {
            closeModal();
            syncProjectFolderAndAccessUI();
          };
          $('_amConfirmTimed').onclick = async () => {
            closeModal();
            await applyMode('full', { full_access_minutes: 60 });
          };
          $('_amConfirm').onclick = async () => {
            closeModal();
            await applyMode('full', { full_access_expires_at: 0 });
          };
          return;
        }
        await applyMode(nextMode);
      };
    }

    // Left sidebar tabs (Sohbetler | Hafıza | Dosyalar)
    document.querySelectorAll('#leftSidebarTabs .sb-tab').forEach((b) => {
      b.onclick = () => setLeftPanel(b.dataset.lpanel);
    });
    if ($('btnNewChat')) $('btnNewChat').onclick = () => createNewChat();
    if ($('btnRenameActiveChat')) {
      $('btnRenameActiveChat').onclick = () => {
        if (state.activeChat) openRenameChatModal(state.activeChat);
      };
    }
    if ($('btnExportActiveChat')) {
      $('btnExportActiveChat').onclick = async () => {
        if (!state.activeChatId) return;
        try {
          const res = await api(`/api/chats/${encodeURIComponent(state.activeChatId)}/export?project=${encodeURIComponent(state.project || '')}&json=1`);
          const blob = new Blob([res.markdown || ''], { type: 'text/markdown;charset=utf-8' });
          const url = URL.createObjectURL(blob);
          const a = document.createElement('a');
          a.href = url;
          a.download = res.filename || 'sohbet.md';
          document.body.appendChild(a);
          a.click();
          a.remove();
          setTimeout(() => URL.revokeObjectURL(url), 1000);
          toast(curLang() === 'en' ? `Exported ${res.filename}` : `Markdown indirildi: ${res.filename}`, 'ok', 2800);
        } catch (err) {
          toast(err.message || 'Dışa aktarma başarısız.', 'err');
        }
      };
    }

    function openCompareModal(prefillPrompt = '') {
      const isEn = curLang() === 'en';
      const pool = (state.bootstrap?.model_pool || []).filter((m) => m.policy_allowed !== false);
      const opts = pool.length
        ? pool
        : [{ account_id: 'mock-local', account_label: 'Mock', model_id: 'mock-pro', label: 'Mock Pro' }];
      const renderOpts = (selectedIdx) =>
        opts
          .map(
            (m, i) =>
              `<option value="${esc(m.account_id)}::${esc(m.model_id)}" ${i === selectedIdx ? 'selected' : ''}>${esc(m.label || m.model_id)} (${esc(m.account_label || m.account_id)})</option>`
          )
          .join('');
      const rightIdx = opts.length > 1 ? 1 : 0;
      openModal(
        isEn ? '⚖ Side-by-Side Model Compare (Arena)' : '⚖ Yan-Yana 2 Model Karşılaştır (Arena)',
        `<div style="font-size:13px;">
           <div class="cmp-pickers">
             <label class="field-lbl"><span>${isEn ? 'Left Model (A)' : 'Sol Model (A)'}</span><select id="_cmpLeft" class="select-compact">${renderOpts(0)}</select></label>
             <label class="field-lbl"><span>${isEn ? 'Right Model (B)' : 'Sağ Model (B)'}</span><select id="_cmpRight" class="select-compact">${renderOpts(rightIdx)}</select></label>
           </div>
           <textarea id="_cmpPrompt" class="input" rows="3" placeholder="${esc(isEn ? 'Enter the exact prompt to test on both models in parallel…' : 'İki modele aynı anda gönderilecek soruyu veya görevi yaz…')}">${esc(prefillPrompt)}</textarea>
           <div id="_cmpResultHost"></div>
         </div>`,
        `<button class="btn btn-ghost" id="_cmpClose">${isEn ? 'Close' : 'Kapat'}</button>
         <button class="btn btn-primary" id="_cmpRun">⚖ ${isEn ? 'Compare in Parallel' : 'Paralel Karşılaştır'}</button>`
      );
      $('_cmpClose').onclick = closeModal;
      $('_cmpRun').onclick = async () => {
        const prompt = String($('_cmpPrompt')?.value || '').trim();
        if (!prompt) {
          toast(isEn ? 'Enter a prompt first.' : 'Önce bir soru/görev yazın.', 'warn');
          return;
        }
        const [la, lm] = String($('_cmpLeft').value || 'mock-local::mock-pro').split('::');
        const [ra, rm] = String($('_cmpRight').value || 'mock-local::mock-coder').split('::');
        const btn = $('_cmpRun');
        btn.disabled = true;
        btn.textContent = isEn ? 'Running both models…' : 'İki model paralel çalışıyor…';
        $('_cmpResultHost').innerHTML = `<div class="empty-inline" style="padding:18px;">⏳ ${esc(isEn ? 'Waiting for both responses…' : 'Her iki modelin yanıtı bekleniyor…')}</div>`;
        try {
          const res = await api('/api/compare', {
            method: 'POST',
            body: {
              project: state.project,
              prompt,
              left: { account_id: la, model: lm, effort: currentEffort() },
              right: { account_id: ra, model: rm, effort: currentEffort() },
              use_brain: isBrainEnabled(),
              token_mode: currentTokenMode(),
              allow_paid_api: Boolean($('chkAllowPaid')?.checked),
            },
          });
          const renderSide = (sideKey, r) => {
            const tok = Number(r.usage?.total_tokens || 0);
            const bodyHtml = r.ok ? formatRichText(r.text || '') : `<div class="pill pill-red">${esc(r.error || 'Hata')}</div>`;
            return `
              <div class="cmp-col">
                <div class="cmp-head">
                  <strong>${esc(r.model)} <span class="muted-sm">(${esc(r.account_label)})</span></strong>
                  <span class="mono muted-sm">${fmtNum(r.duration_ms)} ms${tok ? ` · ${fmtNum(tok)} tok` : ''}</span>
                </div>
                <div class="cmp-body">${bodyHtml}</div>
                <div class="cmp-foot">
                  ${r.ok && state.activeChatId ? `<button type="button" class="btn btn-sm btn-emerald" data-cmp-adopt="${sideKey}">✓ ${isEn ? 'Adopt into Chat' : 'Sohbete Al'}</button>` : ''}
                </div>
              </div>`;
          };
          $('_cmpResultHost').innerHTML = `<div class="cmp-grid">${renderSide('left', res.left)}${renderSide('right', res.right)}</div>`;
          $('_cmpResultHost').querySelectorAll('[data-cmp-adopt]').forEach((abtn) => {
            abtn.onclick = async () => {
              const sideKey = abtn.dataset.cmpAdopt;
              const win = sideKey === 'left' ? res.left : res.right;
              const oth = sideKey === 'left' ? res.right : res.left;
              try {
                const adopted = await api(`/api/chats/${encodeURIComponent(state.activeChatId)}/adopt-compare`, {
                  method: 'POST',
                  body: {
                    project: state.project,
                    prompt: res.prompt,
                    answer: win.text,
                    account_id: win.account_id,
                    account_label: win.account_label,
                    model: win.model,
                    effort: win.effort,
                    usage: win.usage,
                    billing_mode: win.billing_mode,
                    duration_ms: win.duration_ms,
                    winner_side: sideKey,
                    compared_with: oth.model,
                  },
                });
                if (adopted.chat) {
                  state.activeChat = adopted.chat;
                  renderChatThread();
                  scrollChatToBottom(true);
                }
                closeModal();
                toast(isEn ? `Adopted ${win.model} reply into chat.` : `${win.model} yanıtı sohbete eklendi.`, 'ok', 3200);
              } catch (e2) {
                toast(e2.message || 'Sohbete eklenemedi.', 'err');
              }
            };
          });
        } catch (err) {
          $('_cmpResultHost').innerHTML = `<div class="notice-banner" style="margin-top:10px;border-color:#ef4444;">${esc(err.message)}</div>`;
        } finally {
          btn.disabled = false;
          btn.textContent = isEn ? '⚖ Compare in Parallel' : '⚖ Paralel Karşılaştır';
        }
      };
    }
    if ($('btnCompareModels')) {
      $('btnCompareModels').onclick = () => {
        setTopbarMoreOpen(false);
        openCompareModal($('goalInput')?.value || '');
      };
    }
    if ($('btnAddMemory')) $('btnAddMemory').onclick = () => openMemoryModal({}, false);
    if ($('btnOpenMemoryQuick')) {
      $('btnOpenMemoryQuick').onclick = () => {
        $('explorerPane').classList.remove('hidden');
        $('btnToggleExplorer').classList.add('active');
        setLeftPanel('memory');
      };
    }
    if ($('btnBackToFoldersFromMem')) $('btnBackToFoldersFromMem').onclick = () => setLeftPanel('chats');
    if ($('btnBackToFoldersFromFiles')) $('btnBackToFoldersFromFiles').onclick = () => setLeftPanel('chats');
    if ($('memorySearchInput')) $('memorySearchInput').oninput = () => loadMemories();

    // Office sub-tabs (💬 Sohbet | 🧩 Ekip & Mimari)
    document.querySelectorAll('#officeSubTabs .seg-btn').forEach((b) => {
      b.onclick = () => setOfficeSubTab(b.dataset.osub);
    });
    if ($('btnBackToChatFromTeam')) $('btnBackToChatFromTeam').onclick = () => setOfficeSubTab('chat');

    // Work Mode toggle (Çoklu Ajan Ekibi vs Doğrudan Sohbet)
    document.querySelectorAll('#workModeToggle .seg-btn').forEach((b) => {
      b.onclick = () => setWorkMode(b.dataset.wmode, { persist: true });
    });

    // Modern AI Client Model Pickers
    if ($('managerPickerBtn')) {
      $('managerPickerBtn').onclick = (e) => {
        e.stopPropagation();
        openModelPicker('manager', $('managerPickerBtn'));
      };
    }
    if ($('observerPickerBtn')) {
      $('observerPickerBtn').onclick = (e) => {
        e.stopPropagation();
        openModelPicker('observer', $('observerPickerBtn'));
      };
    }
    if ($('modelPickerPopover')) {
      $('modelPickerPopover').onclick = (e) => e.stopPropagation();
    }
    document.addEventListener('click', () => closeModelPicker());

    // Bilingual TR | EN Language Switcher & Quick Help Guide Modal
    document.querySelectorAll('#langToggle [data-lang]').forEach((btn) => {
      btn.onclick = () => {
        if (I18N) I18N.setLang(btn.dataset.lang);
        try { renderProvidersView(); } catch {}
        try { renderMcpServers(); } catch {}
        try { renderAgentRoots(); } catch {}
        try { renderAgentBackups(); } catch {}
        try { renderAgentAudit(); } catch {}
        try { updateAgentCounters(); } catch {}
        try { renderLiveView(); } catch {}
      };
    });
    if ($('btnOpenHelp')) {
      $('btnOpenHelp').onclick = () => {
        setTopbarMoreOpen(false);
        openModal(
          t('help.title'),
          t('help.body'),
          `<button class="btn btn-primary" id="_helpOk">${esc(t('help.close'))}</button>`
        );
        if ($('_helpOk')) $('_helpOk').onclick = closeModal;
      };
    }
    if (I18N) {
      I18N.onChange(() => {
        applyWorkModeUI();
        syncModelPickerTrigger('manager');
        syncModelPickerTrigger('observer');
        updateTopbarQuotaAndCounts();
        renderPlannerQuickStats();
        renderChatList();
        renderMemoryList();
        renderExplorerTree();
        renderChatThread();
        renderLiveJob();
        renderObserverMessages();
        updateBrainCounters();
        updateAgentCounters();
        syncUseBrainUI();
        syncAutoFailoverUI();
        syncNetworkModeUI();
        syncProjectFolderAndAccessUI();
        if (state.view === 'skills') renderSkillsGrid();
        if (state.view === 'brain') renderBrainNoteList();
        if (state.bootstrap) {
          const nonMock = (state.bootstrap.accounts || []).filter((a) => a.kind !== 'mock').length;
          $('sbProviders').textContent = t('sb.providers_n', { n: nonMock });
          $('sbSkills').textContent = t('sb.skills_n', { n: (state.bootstrap.approved_skills || []).length });
          $('sbMode').textContent = state.bootstrap.enabled ? t('sb.live_mode') : t('sb.test_mode');
        }
        if ($('sseStatus')?.classList.contains('sb-ok')) {
          $('sseStatus').innerHTML = `<span class="sb-dot"></span> ${esc(t('sb.live_conn'))}`;
        }
      });
    }

    // Collapsible Header Meta & Composer Settings Trays (Decluttered Desktop + Mobile)
    if ($('btnToggleHeaderMeta') && $('chatHeaderMetaTray')) {
      $('btnToggleHeaderMeta').onclick = () => {
        const tray = $('chatHeaderMetaTray');
        const opening = tray.classList.contains('hidden');
        tray.classList.toggle('hidden', !opening);
        $('btnToggleHeaderMeta').classList.toggle('is-open', opening);
        $('btnToggleHeaderMeta').setAttribute('aria-expanded', opening ? 'true' : 'false');
      };
    }
    if ($('btnToggleComposerOptions') && $('composerOptionsTray')) {
      $('btnToggleComposerOptions').onclick = () => {
        const tray = $('composerOptionsTray');
        const opening = tray.classList.contains('hidden');
        tray.classList.toggle('hidden', !opening);
        $('btnToggleComposerOptions').classList.toggle('is-open', opening);
        $('btnToggleComposerOptions').setAttribute('aria-expanded', opening ? 'true' : 'false');
      };
    }
    if ($('chkIncludeFiles')) $('chkIncludeFiles').onchange = syncComposerOptionsSummary;
    if ($('chkAllowWeb')) $('chkAllowWeb').onchange = syncComposerOptionsSummary;
    if ($('chkAllowCmd')) $('chkAllowCmd').onchange = syncComposerOptionsSummary;
    if ($('chkRequireApproval')) {
      $('chkRequireApproval').onchange = async () => {
        syncComposerOptionsSummary();
        try {
          const nextPol = { ...(state.policy || {}), require_tool_approval: Boolean($('chkRequireApproval').checked) };
          const saved = await api('/api/policy', { method: 'POST', body: nextPol });
          state.policy = saved.policy || nextPol;
        } catch {}
      };
    }
    if ($('chkAllowPaid')) $('chkAllowPaid').onchange = syncComposerOptionsSummary;
    if ($('tokenModeSelect')) {
      const savedTm = localStorage.getItem('po_token_mode') || 'default';
      if (['limit', 'saver', 'default', 'ultra'].includes(savedTm)) {
        $('tokenModeSelect').value = savedTm;
      }
      $('tokenModeSelect').onchange = () => {
        localStorage.setItem('po_token_mode', $('tokenModeSelect').value);
        syncComposerOptionsSummary();
      };
      syncComposerOptionsSummary();
    }
    if ($('networkModeSelect')) {
      $('networkModeSelect').onchange = async () => {
        const nextNm = $('networkModeSelect').value;
        try {
          await savePolicy({ ...(state.policy || {}), network_mode: nextNm });
          const labels = {
            default: '🌐 İnternet Modu: Varsayılan',
            saver: '📉 İnternet Tasarrufu AÇIK (arka plan yok · ufak indirmeler ≤2 MB)',
            limit: '🪫 İnternet Limit Modu AÇIK (en az veri · 0 indirme · bulut sohbet açık)',
            offline: '✈ Çevrimdışı Mod (0 İnternet) AÇIK — yalnızca yerel Ollama/LM Studio/Mock',
          };
          toast(labels[nextNm] || nextNm, (nextNm === 'limit' || nextNm === 'offline') ? 'warn' : 'ok', 4500);
        } catch (err) {
          toast(err.message, 'err', 5000);
          syncNetworkModeUI();
        }
      };
      syncNetworkModeUI();
    }
    if ($('chkNotifyDone')) {
      $('chkNotifyDone').checked = localStorage.getItem('po_notify_done') !== '0';
      $('chkNotifyDone').onchange = () => {
        const on = Boolean($('chkNotifyDone').checked);
        localStorage.setItem('po_notify_done', on ? '1' : '0');
        if (on && 'Notification' in window && Notification.permission === 'default') {
          try { Notification.requestPermission(); } catch {}
        }
        if (on) playTaskChime('ok');
      };
    }
    if ($('btnAddMcpServer')) $('btnAddMcpServer').onclick = () => openAddMcpModal(null);

    // 2. Beyin per-turn bypass toggle
    if ($('chkUseBrain')) {
      $('chkUseBrain').onchange = syncUseBrainUI;
      syncUseBrainUI();
    }

    // Interactive 3-Card Welcome Mode Selector
    document.querySelectorAll('.welcome-mode-card[data-pick-mode]').forEach((card) => {
      card.onclick = () => {
        setWorkMode(card.dataset.pickMode, { persist: true });
        $('goalInput')?.focus();
      };
    });

    // Direct single-model chat & Agent pause/stop actions
    if ($('btnSendDirectChat')) $('btnSendDirectChat').onclick = sendDirectChat;
    if ($('btnPauseDirectChat')) $('btnPauseDirectChat').onclick = pauseAgentTurn;
    if ($('btnStopDirectChat')) {
      $('btnStopDirectChat').onclick = async () => {
        if (!state.activeChatId) return;
        await api(`/api/chats/${encodeURIComponent(state.activeChatId)}/stop`, { method: 'POST', body: {} });
        toast(t('turn.closed_toast'), 'warn');
      };
    }

    // Planner actions
    document.querySelectorAll('#execModeToggle .seg-btn').forEach((b) => {
      b.onclick = () => {
        state.execMode = b.dataset.mode;
        document.querySelectorAll('#execModeToggle .seg-btn').forEach((x) => x.classList.toggle('active', x === b));
      };
    });
    document.querySelectorAll('.starter-chip').forEach((c) => {
      c.onclick = () => {
        if (c.dataset.starterMode) setWorkMode(c.dataset.starterMode, { persist: true });
        $('goalInput').value = curLang() === 'en' && c.dataset.promptEn ? c.dataset.promptEn : c.dataset.prompt;
        autoSizeGoalInput();
        $('goalInput').focus();
      };
    });
    $('btnPlanLocal').onclick = () => runLocalPlan();
    $('btnPlanAI').onclick = runAIPlan;
    $('btnCancelAIPlan').onclick = () => cancelActiveAIPlan(false);
    $('btnStartPlan').onclick = startPlan;
    if ($('btnSendAgent')) $('btnSendAgent').onclick = sendAgentTurn;
    if ($('btnAgentRootsDock')) $('btnAgentRootsDock').onclick = openAgentRootScopeModal;
    if ($('btnExportProfileBackup')) $('btnExportProfileBackup').onclick = openExportProfileModal;
    if ($('btnDiagnosticsReport')) {
      $('btnDiagnosticsReport').onclick = async () => {
        const isEn = curLang() === 'en';
        try {
          const rep = await api('/api/diagnostics');
          const dbRows = Object.entries(rep.databases || {})
            .map(([name, info]) => {
              const cls = info.ok ? 'pill-emerald' : 'pill-red';
              const kb = info.exists ? `${(Number(info.bytes || 0) / 1024).toFixed(1)} KB` : 'yok';
              return `<tr><td class="mono">${esc(name)}</td><td><span class="pill ${cls}">${info.ok ? 'OK' : esc(info.check || 'HATA')}</span></td><td class="mono">${esc(kb)}</td></tr>`;
            })
            .join('');
          const iso = rep.cmd_isolation || {};
          const hyg = rep.brain_hygiene || {};
          const rawJson = JSON.stringify(rep, null, 2);
          openModal(
            isEn ? '🩺 Studio Diagnostics (Credential-Free)' : '🩺 Studio Tanılama Raporu (Sır İçermez)',
            `<div style="font-size:12.5px;line-height:1.5;">
               <div class="notice-banner" style="margin-bottom:10px;">
                 <strong>v${esc(rep.app_version)}</strong> · Python ${esc(rep.python)} · ${esc(rep.os)}<br>
                 OS Yalıtım: <span class="mono">${esc(iso.backend || 'unavailable')}</span> · Win32 Kısıtlı Token: <strong>${iso.restricted_token_available ? 'Hazır' : 'Yok'}</strong><br>
                 2. Beyin: ${fmtNum(hyg.total_notes)} not · Eski: ${fmtNum(hyg.stale)} · Karantina: ${fmtNum(hyg.quarantined)} · Döngü: ${fmtNum(hyg.cycles)}
               </div>
               <div class="md-table-wrap"><table class="md-table"><thead><tr><th>Veritabanı</th><th>Durum</th><th>Boyut</th></tr></thead><tbody>${dbRows}</tbody></table></div>
             </div>`,
            `<button class="btn btn-ghost" id="_diagClose">${isEn ? 'Close' : 'Kapat'}</button>
             <button class="btn btn-primary" id="_diagCopy">${isEn ? 'Copy JSON' : 'JSON Kopyala (Sır İçermez)'}</button>`
          );
          $('_diagClose').onclick = closeModal;
          $('_diagCopy').onclick = () => copyPlainText(rawJson, $('_diagCopy'));
        } catch (err) {
          toast(err.message || 'Tanılama alınamadı.', 'err');
        }
      };
    }
    if ($('btnRestoreProfileBackup') && $('profileRestoreFileInput')) {
      $('btnRestoreProfileBackup').onclick = () => $('profileRestoreFileInput').click();
      $('profileRestoreFileInput').onchange = async (e) => {
        const f = e.target.files?.[0];
        e.target.value = '';
        if (f) await uploadAndRestoreProfileBackup(f);
      };
    }
    $('btnAddMember').onclick = addDraftMember;
    $('btnAddTask').onclick = addDraftTask;
    $('btnOpenPolicyQuick').onclick = openPolicyDrawer;
    $('btnLoadSamplesQuick').onclick = loadSampleSkills;
    // =========================================================================
    // ANTIGRAVITY / CODEX @FILE MENTIONS & /SLASH COMMAND PALETTE (v2.7.0)
    // =========================================================================
    const SHARED_COMMANDS = [
      { cmd: '/konsey', icon: '◈', desc_tr: 'Konuyu farklı uzman bakışlarıyla değerlendir', desc_en: 'Compare expert perspectives' },
      { cmd: '/fikir', icon: '◈', desc_tr: 'Özgün fikirler üret ve ilk deneyi seç', desc_en: 'Generate ideas and select a first experiment' },
      { cmd: '/juri', icon: '◈', desc_tr: 'Projeyi jüri gibi puanla ve eksikleri sırala', desc_en: 'Score a project against a rubric' },
      { cmd: '/prompt', icon: '◈', desc_tr: 'İsteği kopyalanabilir bir prompta dönüştür', desc_en: 'Draft a ready-to-use prompt' },
      { cmd: '/tara', icon: '◈', desc_tr: 'Proje yapısını salt okunur incele', desc_en: 'Map the project without editing it' },
      { cmd: '/bug', icon: '◈', desc_tr: 'Hatanın nedenini bul, düzelt ve doğrula', desc_en: 'Diagnose, fix and verify a bug' },
      { cmd: '/temizle', icon: '◈', desc_tr: 'Gereksiz kod ve bağımlılıkları raporla', desc_en: 'Audit unused code and dependencies' },
      { cmd: '/git', icon: '◈', desc_tr: 'Private GitHub reposuyla eşitle · /git durum ile önizle', desc_en: 'Sync to private GitHub · preview with /git durum' },
      { cmd: '/otonom', icon: '◈', desc_tr: 'Görevi mevcut yetkilerle tamamla ve test et', desc_en: 'Complete and verify the authorized task' },
      { cmd: '/kisa', icon: '◈', desc_tr: 'Cevabı kısa ve doğrudan maddelerle ver', desc_en: 'Keep the answer short and direct' },
      { cmd: '/benolsam', icon: '◈', desc_tr: 'Hedeflerime göre gerekçeli bir seçim öner', desc_en: 'Recommend a choice based on my goals' },
      { cmd: '/komut', icon: '◈', desc_tr: 'Komutları listele veya kullanım örneği göster', desc_en: 'List commands or show usage examples' },
    ];
    const sharedNames = new Set(SHARED_COMMANDS.map((c) => c.cmd));
    const SLASH_COMMANDS = [
      ...SHARED_COMMANDS,
      { cmd: '/agent', icon: '🤖', desc_tr: 'Agent moduna geç (veya hemen çalıştır)', desc_en: 'Switch to Agent mode (or run immediately)' },
      { cmd: '/team', icon: '⚡', desc_tr: 'Çoklu Ajan Ekibi moduna geç', desc_en: 'Switch to Multi-AI Team mode' },
      { cmd: '/chat', icon: '💬', desc_tr: 'Doğrudan Sohbet moduna geç', desc_en: 'Switch to Direct Chat mode' },
      { cmd: '/link', icon: '📁', desc_tr: 'Projeyi gerçek PC klasörüne bağla', desc_en: 'Link project to a real PC folder' },
      { cmd: '/mode safe', icon: '🛡', desc_tr: 'Korumalı moda geç', desc_en: 'Switch to Safe access mode' },
      { cmd: '/mode project', icon: '🛠', desc_tr: 'Proje Geliştirme moduna geç', desc_en: 'Switch to Project Dev mode' },
      { cmd: '/mode full', icon: '⚡', desc_tr: 'Tam Yetki modunu aç (onaylı)', desc_en: 'Enable Full Desktop Access (confirmed)' },
      { cmd: '/diff', icon: '📄', desc_tr: 'Dosyalar & Diff ekranını aç', desc_en: 'Open Files & Diff workspace' },
      { cmd: '/undo', icon: '↩', desc_tr: 'Agent & 1-Tık Geri Al yedeklerini aç', desc_en: 'Open Agent & 1-click Undo backups' },
      { cmd: '/brain', icon: '◈', desc_tr: '2. Beyin bilgi kasasını aç', desc_en: 'Open Second Brain vault' },
      { cmd: '/clear', icon: '✨', desc_tr: 'Yeni temiz sohbet aç', desc_en: 'Start a fresh chat' },
      { cmd: '/status', icon: '📊', desc_tr: 'Aktif proje, klasör ve yetki özetini göster', desc_en: 'Show active project, folder & mode status' },
      { cmd: '/karsilastir', icon: '⚖', desc_tr: 'Yan-yana 2 model karşılaştırma penceresini aç', desc_en: 'Open Side-by-Side Model Compare Arena' },
      { cmd: '/incele', icon: '🔍', desc_tr: 'Kod inceleme şablonu ekle (bug, güvenlik, performans)', desc_en: 'Insert code review prompt template' },
      { cmd: '/test', icon: '🧪', desc_tr: 'Birim/regresyon testi yazma şablonu ekle', desc_en: 'Insert unit & regression test prompt template' },
      { cmd: '/ozetle', icon: '📝', desc_tr: 'Kısa maddeli yönetici özeti şablonu ekle', desc_en: 'Insert concise bullet-summary template' },
      { cmd: '/dokumante', icon: '📚', desc_tr: 'Net dokümantasyon / README şablonu ekle', desc_en: 'Insert clean documentation template' },
    ];
    let suggestItems = [];
    let suggestIdx = 0;
    let suggestKind = ''; // 'file' | 'slash' | ''
    let suggestStart = -1;

    function closeComposerSuggest() {
      suggestItems = [];
      suggestIdx = 0;
      suggestKind = '';
      suggestStart = -1;
      if ($('composerSuggestPopover')) $('composerSuggestPopover').classList.add('hidden');
    }

    function renderComposerSuggest() {
      const pop = $('composerSuggestPopover');
      if (!pop) return;
      if (!suggestItems.length) {
        pop.classList.add('hidden');
        return;
      }
      const isEn = curLang() === 'en';
      const headLbl =
        suggestKind === 'file'
          ? (isEn ? '📄 Project Files (@mention auto-attaches file)' : '📄 Proje Dosyaları (@dosya içeriği otomatik eklenir)')
          : (isEn ? '⌘ Quick Commands (Tab/Enter)' : '⌘ Hızlı Komutlar (Tab / Enter)');
      pop.innerHTML =
        `<div class="suggest-head"><span>${esc(headLbl)}</span><span class="mono">↑↓ · Enter · Esc</span></div>` +
        suggestItems
          .map(
            (it, idx) => `
            <button type="button" class="suggest-item ${idx === suggestIdx ? 'is-active' : ''}" data-sug-idx="${idx}" role="option">
              <span class="suggest-item-main"><span>${esc(it.icon)}</span><span class="mono">${esc(it.label)}</span></span>
              <span class="suggest-item-desc">${esc(it.desc || '')}</span>
            </button>`
          )
          .join('');
      pop.classList.remove('hidden');
      pop.querySelector('.suggest-item.is-active')?.scrollIntoView({ block: 'nearest' });
      pop.querySelectorAll('[data-sug-idx]').forEach((btn) => {
        btn.onmousedown = (ev) => {
          ev.preventDefault();
          applyComposerSuggest(Number(btn.dataset.sugIdx));
        };
      });
    }

    function updateComposerSuggest() {
      const inp = $('goalInput');
      if (!inp) return;
      const val = inp.value || '';
      const pos = typeof inp.selectionStart === 'number' ? inp.selectionStart : val.length;
      const before = val.slice(0, pos);
      const isEn = curLang() === 'en';

      // 1) Slash command palette when prompt starts with `/`
      const chain = before.match(/^(.*\s)(\/[a-z0-9_-]*)$/is);
      const prefix = chain?.[1] || '';
      const tokens = prefix.trim().toLowerCase().split(/\s+/);
      const inChain = Boolean(chain && sharedNames.has(tokens[0]) &&
        tokens.every(t => sharedNames.has(t) || /^[0-9–—-]+$/.test(t)));
      const slashMatch = inChain ? [before, chain[2]] : before.match(/^(\/(?:mode [a-z]*|[a-z0-9_-]*))$/i);
      if (slashMatch) {
        const q = slashMatch[1].toLowerCase().trim();
        const choices = inChain ? SHARED_COMMANDS.filter(c => !tokens.includes(c.cmd)) : SLASH_COMMANDS;
        suggestItems = choices.filter((c) => c.cmd.includes(q) || (isEn ? c.desc_en : c.desc_tr).toLowerCase().includes(q.slice(1)))
          .sort((a, b) => Number(b.cmd.startsWith(q)) - Number(a.cmd.startsWith(q)))
          .map((c) => ({ icon: c.icon, label: c.cmd, value: c.cmd, desc: isEn ? c.desc_en : c.desc_tr }));
        suggestKind = 'slash';
        suggestStart = inChain ? prefix.length : 0;
        suggestIdx = 0;
        renderComposerSuggest();
        return;
      }

      // 2) @file mention anywhere after whitespace or start of input (supports spaces & Turkish Unicode!)
      const atMatch = before.match(/(?:^|[\s(\["'`])@([^\r\n@]{0,120})$/);
      if (atMatch) {
        const q = atMatch[1].replace(/^["'`]/, '').toLowerCase();
        const atPos = before.lastIndexOf('@');
        const files = (state.files || []).filter((f) => !f.is_dir).map((f) => String(f.path || ''));
        const matched = files
          .filter((p) => !q || p.toLowerCase().includes(q))
          .sort((a, b) => {
            const aBase = a.split('/').pop().toLowerCase();
            const bBase = b.split('/').pop().toLowerCase();
            const aStarts = q && aBase.startsWith(q) ? 0 : 1;
            const bStarts = q && bBase.startsWith(q) ? 0 : 1;
            return aStarts - bStarts || a.length - b.length;
          })
          .slice(0, 12);
        suggestItems = matched.map((p) => ({
          icon: '📄',
          label: `@${p}`,
          rawPath: p,
          value: /\s/.test(p) ? `@"${p}" ` : `@${p} `,
          desc: p.includes('/') ? p.split('/').slice(0, -1).join('/') : (isEn ? 'root' : 'kök'),
        }));
        suggestKind = 'file';
        suggestStart = atPos;
        suggestIdx = 0;
        renderComposerSuggest();
        return;
      }

      closeComposerSuggest();
    }

    function applyComposerSuggest(idx) {
      const inp = $('goalInput');
      const it = suggestItems[idx];
      if (!inp || !it) return;
      const val = inp.value || '';
      const pos = typeof inp.selectionStart === 'number' ? inp.selectionStart : val.length;
      if (suggestKind === 'slash') {
        if (sharedNames.has(it.value)) {
          const tail = val.slice(pos).trimStart();
          const head = val.slice(0, suggestStart) + it.value + ' ';
          inp.value = head + tail;
          inp.setSelectionRange(head.length, head.length);
          closeComposerSuggest();
          autoSizeGoalInput();
          inp.focus();
          return;
        }
        const needsArg = ['/agent', '/team', '/chat'].includes(it.value);
        inp.value = needsArg ? `${it.value} ` : it.value;
        closeComposerSuggest();
        autoSizeGoalInput();
        if (!needsArg) {
          runSlashCommand(it.value);
          inp.value = '';
          autoSizeGoalInput();
        } else {
          inp.focus();
        }
        return;
      }
      if (suggestKind === 'file' && suggestStart >= 0) {
        if (it.rawPath && !state.composerMentionedFiles.includes(it.rawPath)) {
          state.composerMentionedFiles.push(it.rawPath);
        }
        const nextVal = val.slice(0, suggestStart) + it.value + val.slice(pos);
        inp.value = nextVal;
        const newPos = suggestStart + it.value.length;
        inp.setSelectionRange(newPos, newPos);
        closeComposerSuggest();
        autoSizeGoalInput();
        inp.focus();
      }
    }

    async function runSlashCommand(rawLine) {
      const trimmed = String(rawLine || '').trim();
      if (!trimmed.startsWith('/')) return false;
      const parts = trimmed.split(/\s+/);
      const cmd = parts[0].toLowerCase();
      const rest = trimmed.slice(parts[0].length).trim();
      const isEn = curLang() === 'en';
      if (cmd === '/agent') {
        setWorkMode('agent', { persist: true });
        if (rest) {
          $('goalInput').value = rest;
          await sendAgentTurn();
        } else {
          toast(isEn ? '🤖 Switched to Agent mode' : '🤖 Agent moduna geçildi', 'ok', 2400);
        }
        return true;
      }
      if (cmd === '/team') {
        setWorkMode('team', { persist: true });
        if (rest) {
          $('goalInput').value = rest;
          if (state.execMode === 'auto') await runLocalPlan();
          else await runLocalPlan();
        } else {
          toast(isEn ? '⚡ Switched to Multi-AI Team mode' : '⚡ Çoklu Ajan Ekibi moduna geçildi', 'ok', 2400);
        }
        return true;
      }
      if (cmd === '/chat') {
        setWorkMode('chat', { persist: true });
        if (rest) {
          $('goalInput').value = rest;
          await sendDirectChat();
        } else {
          toast(isEn ? '💬 Switched to Direct Chat mode' : '💬 Sohbet moduna geçildi', 'ok', 2400);
        }
        return true;
      }
      if (cmd === '/link') {
        if ($('btnLinkProjectFolder') && !$('btnLinkProjectFolder').classList.contains('hidden')) {
          $('btnLinkProjectFolder').click();
        } else {
          toast(isEn ? 'Folder linking is desktop-only.' : 'Klasör bağlama yalnızca masaüstünde kullanılabilir.', 'warn');
        }
        return true;
      }
      if (cmd === '/mode') {
        const target = rest.toLowerCase();
        if (['safe', 'project', 'full'].includes(target) && $('accessModeSelect')) {
          $('accessModeSelect').value = target;
          $('accessModeSelect').onchange();
        } else {
          toast('Kullanım: /mode safe | /mode project | /mode full', 'info', 3500);
        }
        return true;
      }
      if (cmd === '/diff') { setView('files'); return true; }
      if (cmd === '/undo') { setView('agent'); return true; }
      if (cmd === '/brain') { setView('brain'); return true; }
      if (cmd === '/clear') { await createNewChat(); return true; }
      if (cmd === '/karsilastir' || cmd === '/compare') { openCompareModal(rest); return true; }
      const PROMPT_PRESETS = {
        '/incele': isEn
          ? 'Review this code for bugs, security risks, edge cases, and maintainability improvements: '
          : 'Bu kodu hata, güvenlik açığı, uç durumlar ve bakım kolaylığı açısından derinlemesine incele: ',
        '/test': isEn
          ? 'Write comprehensive unit and regression tests covering happy paths and edge cases for: '
          : 'Aşağıdaki yapı için normal akışları ve kritik uç durumları kapsayan birim/regresyon testleri yaz: ',
        '/ozetle': isEn
          ? 'Summarize concisely in structured bullet points with actionable takeaways: '
          : 'Aşağıdakini kısa, net ve aksiyon odaklı maddeler halinde özetle: ',
        '/dokumante': isEn
          ? 'Write clear, practical documentation with usage examples for: '
          : 'Aşağıdaki bileşen için anlaşılır dokümantasyon ve kullanım örnekleri hazırla: ',
      };
      if (PROMPT_PRESETS[cmd]) {
        $('goalInput').value = PROMPT_PRESETS[cmd] + rest;
        autoSizeGoalInput();
        $('goalInput').focus();
        return true;
      }
      if (cmd === '/status') {
        const folder = state.activeProjectFolder || (isEn ? '(managed workspace)' : '(uygulama içi klasör)');
        const mode = state.policy?.access_mode || 'safe';
        toast(`📁 ${state.project}: ${folder} · Mod: ${mode} · Token: ${currentTokenMode()} · Net: ${currentNetworkMode()}`, 'info', 6500);
        return true;
      }
      return false;
    }

    $('goalInput').addEventListener('input', () => {
      autoSizeGoalInput();
      updateComposerSuggest();
      syncComposerLinkChips();
    });
    $('goalInput').addEventListener('blur', () => {
      setTimeout(closeComposerSuggest, 160);
    });
    // Bind Ctrl+K Universal Command & Search Palette (palette.js)
    const paletteCtrl = window.PolyOfficePalette
      ? window.PolyOfficePalette.createPaletteController({
          esc,
          api,
          getProject: () => state.project,
          isEnglish: () => curLang() === 'en',
          getCommands: () => {
            const isEn = curLang() === 'en';
            const cmds = [
              { icon: '✨', title: isEn ? 'New Chat' : 'Yeni Sohbet Aç', subtitle: state.project || '', keywords: 'new chat yeni sohbet', run: () => createNewChat() },
              { icon: '⚖', title: isEn ? 'Compare 2 Models Side-by-Side' : 'Yan-Yana 2 Model Karşılaştır (Arena)', subtitle: 'Gemini · GPT · Claude · Ollama', keywords: 'compare arena karsilastir model', run: () => openCompareModal('') },
              { icon: '⬇', title: isEn ? 'Export Active Chat (.md)' : 'Aktif Sohbeti Markdown (.md) İndir', subtitle: state.activeChat?.title || '', keywords: 'export markdown indir md', run: () => $('btnExportActiveChat')?.click() },
              { icon: '◈', title: isEn ? 'Open Second Brain Vault' : '2. Beyin Bilgi Kasasını Aç', keywords: 'brain beyin hafiza not', run: () => setView('brain') },
              { icon: '🤖', title: isEn ? 'Open Agent & PC Folders' : 'Agent & PC Klasörleri / Geri Al', keywords: 'agent pc undo geri al', run: () => setView('agent') },
              { icon: '📄', title: isEn ? 'Open Files & Diff Editor' : 'Dosyalar & Diff Ekranı', keywords: 'files dosya diff', run: () => setView('files') },
              { icon: '✦', title: isEn ? 'Open Skills Library' : 'Skill Setleri Kütüphanesi', keywords: 'skills beceri', run: () => setView('skills') },
              { icon: '⚙', title: isEn ? 'Open Models & Accounts' : 'Modeller, Hesaplar ve Politika', keywords: 'models accounts hesap politika', run: () => setView('models') },
            ];
            if (!state.remote?.client_is_remote) {
              cmds.push({ icon: '🩺', title: isEn ? 'Diagnostics Report (Credential-Free)' : 'Tanılama Raporu (Sır İçermez)', keywords: 'diagnostics tanilama saglik db', run: () => $('btnDiagnosticsReport')?.click() });
              cmds.push({ icon: '💾', title: isEn ? 'Export Profile Backup (ZIP)' : 'Profil Yedeği İndir (ZIP)', keywords: 'backup yedek zip', run: () => $('btnExportProfileBackup')?.click() });
            }
            return cmds;
          },
          onSelectResult: async (item) => {
            if (item.kind === 'project' && item.payload?.name) {
              await selectProject(item.payload.name);
              setView('planner');
            } else if (item.kind === 'chat' && item.payload?.chat_id) {
              if (item.payload.project && item.payload.project !== state.project) {
                await selectProject(item.payload.project);
              }
              setView('planner');
              setOfficeSubTab('chat');
              await selectChat(item.payload.chat_id);
            } else if (item.kind === 'brain' && item.payload?.id) {
              setView('brain');
              await loadBrainScreen();
              await openBrainNote(item.payload.id);
            } else if (item.kind === 'file' && item.payload?.path) {
              await openWorkspaceFile(item.payload.path);
            } else if (item.kind === 'skill') {
              setView('skills');
            }
          },
        })
      : null;
    if (paletteCtrl) {
      paletteCtrl.bind();
      if ($('btnCmdPalette')) $('btnCmdPalette').onclick = () => paletteCtrl.open('');
    }
    $('goalInput').addEventListener('paste', (e) => {
      const items = Array.from(e.clipboardData?.items || []);
      const files = items
        .filter((it) => it.kind === 'file')
        .map((it) => it.getAsFile())
        .filter(Boolean);
      if (files.length) {
        e.preventDefault();
        handleAttachFiles(files);
      }
    });
    if ($('btnAttachFile')) {
      $('btnAttachFile').onclick = () => $('chatAttachFileInput')?.click();
    }
    // Theme Cycling (Dark / Light / High Contrast — persisted in localStorage)
    const THEME_ORDER = ['dark', 'light', 'contrast'];
    const THEME_ICONS = { dark: '🌙', light: '☀', contrast: '◐' };
    const THEME_NAMES = { dark: 'Koyu', light: 'Açık', contrast: 'Kontrast' };
    function applyTheme(theme) {
      const th = THEME_ORDER.includes(theme) ? theme : 'dark';
      document.documentElement.setAttribute('data-theme', th);
      try { localStorage.setItem('po_theme', th); } catch {}
      if ($('themeCycleIcon')) $('themeCycleIcon').textContent = THEME_ICONS[th] || '🌙';
      if ($('themeCycleLabel')) $('themeCycleLabel').textContent = THEME_NAMES[th] || 'Koyu';
    }
    try { applyTheme(localStorage.getItem('po_theme') || 'dark'); } catch { applyTheme('dark'); }
    if ($('btnThemeCycle')) {
      $('btnThemeCycle').onclick = () => {
        const cur = document.documentElement.getAttribute('data-theme') || 'dark';
        const next = THEME_ORDER[(THEME_ORDER.indexOf(cur) + 1) % THEME_ORDER.length];
        applyTheme(next);
        const lbls = { dark: '🌙 Koyu Tema', light: '☀ Açık Tema', contrast: '◐ Yüksek Kontrast' };
        toast(lbls[next] || next, 'info', 1800);
      };
    }
    // Voice Dictation (Web Speech API — works on Desktop Chrome/Edge & Mobile Chrome, 0 API cost!)
    let voiceRec = null;
    if ($('btnVoiceInput')) {
      $('btnVoiceInput').onclick = () => {
        const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
        const isEn = curLang() === 'en';
        if (!SpeechRec) {
          return toast(isEn ? 'Speech recognition is not supported in this browser.' : 'Bu tarayıcıda sesli dikte desteklenmiyor.', 'warn');
        }
        if (voiceRec) {
          try { voiceRec.stop(); } catch {}
          voiceRec = null;
          $('btnVoiceInput').classList.remove('is-recording');
          return;
        }
        const rec = new SpeechRec();
        rec.lang = isEn ? 'en-US' : 'tr-TR';
        rec.interimResults = false;
        rec.continuous = false;
        rec.onstart = () => {
          $('btnVoiceInput').classList.add('is-recording');
          toast(isEn ? '🎙 Listening… speak now' : '🎙 Dinleniyor… konuşabilirsiniz', 'info', 2200);
        };
        rec.onresult = (ev) => {
          const transcript = Array.from(ev.results || [])
            .map((r) => r[0]?.transcript || '')
            .join(' ')
            .trim();
          if (transcript && $('goalInput')) {
            const prev = $('goalInput').value;
            $('goalInput').value = prev ? `${prev.trimEnd()} ${transcript}` : transcript;
            autoSizeGoalInput();
            syncComposerLinkChips();
            $('goalInput').focus();
          }
        };
        rec.onerror = () => {
          $('btnVoiceInput').classList.remove('is-recording');
          voiceRec = null;
        };
        rec.onend = () => {
          $('btnVoiceInput').classList.remove('is-recording');
          voiceRec = null;
        };
        voiceRec = rec;
        try { rec.start(); } catch { voiceRec = null; $('btnVoiceInput').classList.remove('is-recording'); }
      };
    }
    // Drag & Drop ANY supported file onto the chat composer dock
    const composerDockEl = document.querySelector('.chat-composer-dock');
    if (composerDockEl) {
      ['dragenter', 'dragover'].forEach((evt) => {
        composerDockEl.addEventListener(evt, (e) => {
          e.preventDefault();
          composerDockEl.classList.add('is-drop-active');
        });
      });
      ['dragleave', 'drop'].forEach((evt) => {
        composerDockEl.addEventListener(evt, (e) => {
          e.preventDefault();
          composerDockEl.classList.remove('is-drop-active');
        });
      });
      composerDockEl.addEventListener('drop', (e) => {
        const files = e.dataTransfer?.files;
        if (files && files.length) handleAttachFiles(files);
      });
    }
    if ($('chatAttachFileInput')) {
      $('chatAttachFileInput').onchange = (e) => {
        if (e.target.files?.length) handleAttachFiles(e.target.files);
        e.target.value = '';
      };
    }
    const compDock = document.querySelector('.chat-composer-dock');
    if (compDock) {
      compDock.addEventListener('dragover', (e) => {
        if (Array.from(e.dataTransfer?.types || []).includes('Files')) {
          e.preventDefault();
          compDock.classList.add('composer-drop-active');
        }
      });
      compDock.addEventListener('dragleave', (e) => {
        if (!compDock.contains(e.relatedTarget)) compDock.classList.remove('composer-drop-active');
      });
      compDock.addEventListener('drop', (e) => {
        compDock.classList.remove('composer-drop-active');
        if (e.dataTransfer?.files?.length) {
          e.preventDefault();
          handleAttachFiles(e.dataTransfer.files);
        }
      });
    }
    $('goalInput').addEventListener('keydown', (e) => {
      if (suggestItems.length > 0 && !$('composerSuggestPopover')?.classList.contains('hidden')) {
        if (e.key === 'ArrowDown') {
          e.preventDefault();
          suggestIdx = (suggestIdx + 1) % suggestItems.length;
          renderComposerSuggest();
          return;
        }
        if (e.key === 'ArrowUp') {
          e.preventDefault();
          suggestIdx = (suggestIdx - 1 + suggestItems.length) % suggestItems.length;
          renderComposerSuggest();
          return;
        }
        const exactShared = suggestKind === 'slash' && suggestIdx === 0 &&
          sharedNames.has($('goalInput').value.slice(suggestStart).trim().toLowerCase());
        const exactPrefix = suggestItems[suggestIdx]?.value.startsWith($('goalInput').value.slice(suggestStart).toLowerCase());
        if (e.key === 'Tab' || (e.key === 'Enter' && !e.shiftKey && !exactShared &&
            (suggestKind !== 'slash' || exactPrefix || suggestIdx !== 0))) {
          e.preventDefault();
          applyComposerSuggest(suggestIdx);
          return;
        }
        if (e.key === 'Escape') {
          e.preventDefault();
          closeComposerSuggest();
          return;
        }
      }
      const rawCmd = $('goalInput').value.trim();
      const commandName = rawCmd.split(/\s+/, 1)[0].toLowerCase();
      if (e.key === 'Enter' && !e.shiftKey && rawCmd.startsWith('/') && !sharedNames.has(commandName)) {
        e.preventDefault();
        if (commandName !== '/compare' && !SLASH_COMMANDS.some(c => c.cmd.split(' ')[0] === commandName)) {
          closeComposerSuggest();
          toast(curLang() === 'en' ? 'Unknown command. Try /komut.' : 'Bilinmeyen komut. /komut ile listeyi aç.', 'warn');
          return;
        }
        $('goalInput').value = '';
        autoSizeGoalInput();
        syncComposerLinkChips();
        closeComposerSuggest();
        runSlashCommand(rawCmd);
        return;
      }
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        closeComposerSuggest();
        if (state.workMode === 'agent') sendAgentTurn();
        else if (state.workMode === 'chat') sendDirectChat();
        else if (($('goalInput').value || '').trim()) runAIPlan();
        else if (state.draft && !state.draftStarted) startPlan();
        return;
      }
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
        e.preventDefault();
        if (state.workMode === 'agent') sendAgentTurn();
        else if (state.workMode === 'chat') sendDirectChat();
        else if (state.draft && !state.draftStarted) startPlan();
        else runLocalPlan();
      }
    });

    // Delegated per-code-block Kopyala handler across chat, live theater, observer & 2. Beyin
    document.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-copy-code]');
      if (!btn) return;
      const code = btn.closest('.code-block-wrap')?.querySelector('pre code')?.textContent || '';
      copyPlainText(code, btn);
    });

    // Live view controls (Pause / Resume / Finish & Close)
    $('jobSelect').onchange = () => loadJobs($('jobSelect').value);
    if ($('btnLivePause')) {
      $('btnLivePause').onclick = () => {
        if (state.currentJobId) pauseJob(state.currentJobId);
      };
    }
    $('btnLiveStop').onclick = () => {
      if (state.currentJobId) terminateJob(state.currentJobId);
    };
    $('btnLiveResume').onclick = () => {
      if (state.currentJobId) resumeJob(state.currentJobId);
    };
    $('btnLiveArtifacts').onclick = () => {
      if (state.currentJobId) state.artJobId = state.currentJobId;
      setFilesMode('artifacts');
      setView('files');
    };

    // Explorer & Files view
    $('btnExpNewFile').onclick = () => createWorkspaceEntry(false);
    $('btnExpNewDir').onclick = () => createWorkspaceEntry(true);
    $('btnExpRefresh').onclick = loadFiles;
    $('btnCreateFirstFile').onclick = () => createWorkspaceEntry(false);
    document.querySelectorAll('#filesModeToggle .seg-btn').forEach((b) => {
      b.onclick = () => setFilesMode(b.dataset.fmode);
    });
    document.querySelectorAll('#diffViewToggle .seg-btn').forEach((b) => {
      b.onclick = () => {
        state.diffView = b.dataset.dview;
        document.querySelectorAll('#diffViewToggle .seg-btn').forEach((x) => x.classList.toggle('active', x === b));
        renderDiffContent();
      };
    });
    $('artJobSelect').onchange = () => {
      state.artJobId = $('artJobSelect').value;
      state.artSelectedPath = null;
      renderArtifactsWorkbench();
    };
    $('btnApplySelectedArt').onclick = () => publishArtifacts(false);
    $('btnApplyAllArt').onclick = () => publishArtifacts(true);

    $('codeEditor').addEventListener('input', () => {
      if (!state.openFile) return;
      state.openFile.content = $('codeEditor').value;
      state.openFile.dirty = true;
      $('editorDirtyDot').classList.remove('hidden');
      $('btnSaveFile').disabled = false;
      updateLineNumbers();
    });
    $('codeEditor').addEventListener('keydown', (e) => {
      if (e.key === 'Tab') {
        e.preventDefault();
        const ta = $('codeEditor');
        const start = ta.selectionStart;
        const end = ta.selectionEnd;
        ta.value = ta.value.slice(0, start) + '    ' + ta.value.slice(end);
        ta.selectionStart = ta.selectionEnd = start + 4;
        ta.dispatchEvent(new Event('input'));
      }
    });
    $('codeEditor').addEventListener('scroll', () => {
      $('lineNumbers').scrollTop = $('codeEditor').scrollTop;
    });
    $('btnSaveFile').onclick = saveWorkspaceFile;
    $('btnDeleteFile').onclick = async () => {
      if (!state.openFile) return;
      const p = state.openFile.path;
      const ok = await confirmModal('Dosyayı Sil', `<p><strong class="mono">${esc(p)}</strong> silinsin mi?</p>`, 'Sil', 'btn-danger');
      if (!ok) return;
      try {
        await api('/api/files/delete', { method: 'POST', body: { project: state.project, path: p, confirmed: true } });
        state.openFile = null;
        renderWorkspaceEditor();
        await loadFiles();
        toast(`Silindi: ${p}`, 'ok');
      } catch (err) {
        toast(err.message, 'err');
      }
    };
    window.addEventListener('keydown', (e) => {
      const mod = e.ctrlKey || e.metaKey;
      const key = e.key.toLowerCase();
      if (mod && key === 's' && state.view === 'files' && state.filesMode === 'workspace') {
        e.preventDefault();
        saveWorkspaceFile();
      }
      // Block browser-only Print / View Source dialogs inside desktop app shell
      if (mod && (key === 'p' || key === 'u')) {
        e.preventDefault();
      }
      if (e.key === 'Escape') {
        closeModelPicker();
        closeContextMenu();
        closeDrawer();
        closeModal();
      }
    });

    // Skills view & in-chat Skill Picker
    if ($('btnChatSkills')) $('btnChatSkills').onclick = openChatSkillsDrawer;
    $('btnLoadSamples').onclick = loadSampleSkills;
    $('btnNewSkill').onclick = () => openNewSkillModal();
    $('skillSearch').oninput = renderSkillsGrid;
    document.querySelectorAll('#skillFilterToggle .seg-btn').forEach((b) => {
      b.onclick = () => {
        state.skillFilter = b.dataset.sfilter;
        document.querySelectorAll('#skillFilterToggle .seg-btn').forEach((x) => x.classList.toggle('active', x === b));
        renderSkillsGrid();
      };
    });

    // Providers view
    $('btnScanLocal').onclick = async () => {
      try {
        const res = await api('/api/providers/scan', { method: 'POST', body: {} });
        state.bootstrap.detected = res.detected;
        renderProvidersView();
        toast('Yerel CLI ve Ollama taraması tamamlandı.', 'ok');
      } catch (err) {
        toast(err.message, 'err');
      }
    };
    $('btnAddDetected').onclick = async () => {
      try {
        const res = await api('/api/providers/add-detected', { method: 'POST', body: {} });
        state.bootstrap.accounts = res.accounts;
        state.bootstrap.model_pool = res.model_pool;
        updateModelSelectors();
        updateTopbarQuotaAndCounts();
        renderProvidersView();
        toast(res.added.length ? `${res.added.length} yerel sağlayıcı eklendi!` : 'Kurulu CLI hesapları zaten kayıtlı.', 'ok');
      } catch (err) {
        toast(err.message, 'err');
      }
    };
    $('btnRefreshAllHealth').onclick = async () => {
      toast('Sağlayıcı sağlığı, canlı modeller ve kota okunuyor…', 'info');
      try {
        const res = await api('/api/providers/refresh-all', { method: 'POST', body: {} });
        state.bootstrap.accounts = res.accounts;
        state.bootstrap.model_pool = res.model_pool;
        updateModelSelectors();
        updateTopbarQuotaAndCounts();
        renderProvidersView();
        const diffTxt = formatCatalogDiffText(res.catalog_diff);
        toast(
          diffTxt
            ? `Canlı modeller eşitlendi: ${diffTxt}`
            : 'Canlı kota ve model katalogları güncellendi!',
          'ok',
          diffTxt ? 5500 : 3500
        );
      } catch (err) {
        toast(err.message, 'err');
      }
    };
    $('btnAddAccount').onclick = () => openAddAccountModal();
    if ($('chkAutoFailover')) {
      $('chkAutoFailover').onchange = (e) => toggleAutoFailover(e.target.checked);
    }
    if ($('btnQuickAddGemini')) $('btnQuickAddGemini').onclick = () => openBrowserLoginModal('gemini');
    if ($('btnQuickAddGpt')) $('btnQuickAddGpt').onclick = () => openBrowserLoginModal('gpt');
    if ($('btnQuickAddClaude')) $('btnQuickAddClaude').onclick = () => openBrowserLoginModal('claude');
    $('btnConfigurePolicy').onclick = openPolicyDrawer;

    // Analytics & Second Brain views
    $('btnRefreshAnalytics').onclick = loadAnalytics;
    if ($('btnOpenBrainQuick')) $('btnOpenBrainQuick').onclick = () => setView('brain');
    if ($('btnBrainNewNote')) $('btnBrainNewNote').onclick = () => openBrainNoteModal();
    if ($('btnBrainToggleGraph')) {
      $('btnBrainToggleGraph').onclick = async () => {
        state.brainGraphMode = !state.brainGraphMode;
        $('brainGraphPane').classList.toggle('hidden', !state.brainGraphMode);
        $('brainNoteDetail').classList.toggle('hidden', state.brainGraphMode);
        if (state.brainGraphMode) await renderBrainGraph();
        else renderBrainNoteDetail();
      };
    }
    if ($('btnBrainHygiene')) {
      $('btnBrainHygiene').onclick = async () => {
        try {
          const rep = await api(`/api/brain/hygiene?project=${encodeURIComponent(state.project || '')}`);
          const flagged = rep.flagged || [];
          const roadmap = rep.roadmap || [];
          const flagHtml = flagged.length
            ? flagged
                .map(
                  (f) => `
                  <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;padding:8px 10px;border-radius:8px;border:1px solid rgba(148,163,184,0.16);margin-bottom:6px;">
                    <div style="min-width:0;">
                      <strong>${esc(f.title)}</strong> <span class="mono muted-sm">[[${esc(f.slug)}]]</span>
                      <div class="muted-sm" style="font-size:11px;">Durum: ${esc(f.status_label)} · Neden: ${esc((f.reasons || []).join(', '))} · ${esc(f.updated_date || '')}</div>
                    </div>
                    <div style="display:inline-flex;gap:5px;flex-shrink:0;">
                      <button type="button" class="btn btn-xs btn-ghost" data-hyg-open="${esc(f.id)}">Aç</button>
                      ${f.status !== 'active' ? `<button type="button" class="btn btn-xs btn-emerald" data-hyg-ok="${esc(f.id)}">Aktifleştir</button>` : ''}
                    </div>
                  </div>`
                )
                .join('')
            : '<p class="muted-sm">Tebrikler! Eskimiş, reddedilmiş veya çakışan not tespit edilmedi.</p>';
          const rmHtml = roadmap.length
            ? roadmap
                .slice(0, 12)
                .map(
                  (r) =>
                    `<div style="font-size:12px;padding:4px 0;border-bottom:1px solid rgba(148,163,184,0.1);"><strong>${r.pinned ? '📌 ' : ''}${esc(r.title)}</strong> <span class="mono muted-sm">[[${esc(r.slug)}]]</span> — <span class="muted-sm">${esc(r.use_when)}</span></div>`
                )
                .join('')
            : '<p class="muted-sm">Henüz aktif yol haritası notu yok.</p>';

          openModal(
            '🩺 2. Beyin Hijyen & Yol Haritası',
            `
              <p class="muted-sm" style="margin:0 0 10px;">Toplam incelenen: <strong>${rep.total_inspected || 0}</strong> · Sağlıklı aktif: <strong>${rep.healthy_active || 0}</strong> · Dikkat gerektiren: <strong>${rep.flagged_count || 0}</strong><br>Obsidian Yol Haritası: <span class="mono">${esc(rep.roadmap_file || '00_Yol_Haritasi.md')}</span></p>
              <h4 style="margin:8px 0 6px;">Eskimiş / Reddedilmiş / İncelenecek Notlar</h4>
              ${flagHtml}
              <h4 style="margin:14px 0 6px;">Aktif Yol Haritası (İlk ${Math.min(12, roadmap.length)})</h4>
              <div>${rmHtml}</div>
            `,
            '<button class="btn btn-primary" id="_hygClose">Kapat</button>'
          );
          if ($('_hygClose')) $('_hygClose').onclick = closeModal;
          document.querySelectorAll('[data-hyg-open]').forEach((b) => {
            b.onclick = async () => {
              closeModal();
              await loadBrain(b.dataset.hygOpen);
            };
          });
          document.querySelectorAll('[data-hyg-ok]').forEach((b) => {
            b.onclick = async () => {
              await api(`/api/brain/notes/${encodeURIComponent(b.dataset.hygOk)}/feedback`, {
                method: 'POST',
                body: { verdict: 'ok' },
              });
              closeModal();
              await loadBrain(b.dataset.hygOk);
              toast('Not yeniden aktifleştirildi.', 'ok');
            };
          });
        } catch (err) {
          toast(err.message, 'err', 5000);
        }
      };
    }
    if ($('btnBrainHarvestChats')) {
      $('btnBrainHarvestChats').onclick = async () => {
        try {
          const res = await api('/api/brain/harvest-chats', {
            method: 'POST',
            body: { project: state.project || '', all_projects: !state.project },
          });
          await loadBrain();
          const total = (res.captured || 0) + (res.updated || 0);
          const failCnt = Number(res.failed_messages || 0);
          const attempted = Number(res.attempted_messages ?? res.scanned_messages ?? 0);
          const succeeded = Number(res.succeeded_messages ?? res.scanned_messages ?? 0);
          const pending = Number(res.pending_messages || 0);
          if (res.stopped_on_error || failCnt > 0) {
            const firstErr = (res.errors && res.errors[0]) ? ` (${res.errors[0]})` : '';
            toast(
              `Tarama ${attempted}. mesajda durdu: ${succeeded} tamamlandı, ${failCnt} hata, ${pending} bekliyor${firstErr}. Tekrar dene ile kaldığı yerden devam edebilirsin.`,
              'warn',
              6800
            );
            return;
          }
          const moreHint = res.has_more ? ' · Daha fazla mesaj var, devam için tekrar tıkla.' : '';
          toast(
            total
              ? `${succeeded} mesaj tarandı (0 token): ${res.captured} yeni düğüm, ${res.updated} güncelleme${res.superseded ? `, ${res.superseded} eski karar güncellendi` : ''}${moreHint}`
              : `${succeeded} yeni mesaj tarandı — eklenecek yeni tercih/karar bulunmadı${moreHint}`,
            'ok',
            4800
          );
        } catch (err) {
          toast(err.message, 'err', 5000);
        }
      };
    }
    if ($('btnBrainSyncVault')) {
      $('btnBrainSyncVault').onclick = async () => {
        try {
          const res = await api('/api/brain/sync', { method: 'POST', body: { project: state.project } });
          await loadBrain();
          const warnCnt = (res.warnings || []).length;
          const warnTxt = warnCnt ? ` · ⚠ ${warnCnt} uyarı (${res.warnings[0].file}: ${res.warnings[0].warning})` : '';
          toast(
            `Kasa eşitlendi: ${res.imported} yeni, ${res.updated} güncel${res.skipped ? `, ${res.skipped} atlandı` : ''}${warnTxt}.`,
            warnCnt ? 'warn' : 'ok',
            warnCnt ? 6000 : 3600
          );
        } catch (err) {
          toast(err.message, 'err');
        }
      };
    }
    if ($('btnBrainImportMem')) {
      $('btnBrainImportMem').onclick = async () => {
        try {
          const res = await api('/api/brain/import-memory', { method: 'POST', body: { project: state.project } });
          await loadBrain();
          toast(res.added ? `${res.added} proje hafızası notu 2. Beyin'e aktarıldı.` : 'Aktarılacak yeni hafıza notu yok.', 'ok');
        } catch (err) {
          toast(err.message, 'err');
        }
      };
    }
    if ($('brainSearchInput')) {
      let brainTimer = null;
      $('brainSearchInput').oninput = () => {
        clearTimeout(brainTimer);
        brainTimer = setTimeout(() => loadBrain(), 180);
      };
    }
    document.querySelectorAll('#brainScopeToggle .seg-btn').forEach((b) => {
      b.onclick = () => {
        state.brainScope = b.dataset.bscope;
        document.querySelectorAll('#brainScopeToggle .seg-btn').forEach((x) => x.classList.toggle('active', x === b));
        loadBrain();
      };
    });
    document.querySelectorAll('#brainParaToggle .seg-btn').forEach((b) => {
      b.onclick = () => {
        state.brainPara = b.dataset.bpara;
        document.querySelectorAll('#brainParaToggle .seg-btn').forEach((x) => x.classList.toggle('active', x === b));
        loadBrain();
      };
    });

    // Agent & PC Folders screen
    if ($('btnRefreshAgentScreen')) $('btnRefreshAgentScreen').onclick = loadAgentScreen;
    if ($('btnGoAgentChat')) {
      $('btnGoAgentChat').onclick = () => {
        setWorkMode('agent');
        setView('planner');
        $('goalInput')?.focus();
      };
    }
    if ($('btnPickPcFolder')) {
      $('btnPickPcFolder').onclick = async () => {
        try {
          const res = await api('/api/agent/pick-folder', { method: 'POST', body: {} });
          if (res.path) {
            $('agentRootPathInput').value = res.path;
            if (!$('agentRootLabelInput').value.trim()) {
              const parts = res.path.replace(/[/\\]+$/, '').split(/[/\\]/);
              $('agentRootLabelInput').value = parts[parts.length - 1] || '';
            }
          }
        } catch (err) {
          toast(err.message, 'warn', 5000);
        }
      };
    }
    if ($('btnAddPcRoot')) {
      $('btnAddPcRoot').onclick = async () => {
        const path = $('agentRootPathInput').value.trim();
        const label = $('agentRootLabelInput').value.trim();
        const read_only = Boolean($('agentRootReadOnly')?.checked);
        if (!path) return toast('Önce klasör yolunu girin veya Gözat ile seçin.', 'warn');
        try {
          const res = await api('/api/agent/roots', {
            method: 'POST',
            body: { path, label, read_only },
          });
          $('agentRootPathInput').value = '';
          $('agentRootLabelInput').value = '';
          state.agentRoots = res.roots || [];
          updateAgentCounters();
          await loadAgentScreen();
          toast(`İzinli PC klasörü eklendi: ${res.root.label}`, 'ok');
        } catch (err) {
          toast(err.message, 'err', 6000);
        }
      };
    }

    // Observer sidebar
    $('btnObserverSend').onclick = sendObserverPrompt;
    $('observerInput').addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        sendObserverPrompt();
      }
    });
    $('btnClearObserver').onclick = async () => {
      await api('/api/observer/clear', { method: 'POST', body: { project: state.project } });
      state.observerMessages = [];
      renderObserverMessages();
    };

    // Drawer / Modal backdrop close (mousedown on backdrop itself prevents detached-button false closes!)
    $('btnCloseDrawer').onclick = closeDrawer;
    $('drawerPanel').onclick = (e) => e.stopPropagation();
    $('drawerBackdrop').onmousedown = (e) => { if (e.target === $('drawerBackdrop')) closeDrawer(); };
    $('btnCloseModal').onclick = closeModal;
    $('modalCard').onclick = (e) => e.stopPropagation();
    $('modalBackdrop').onmousedown = (e) => { if (e.target === $('modalBackdrop')) closeModal(); };

    setupContextMenu();
  }

  // =========================================================================
  // NATIVE STUDIO RIGHT-CLICK CONTEXT MENU (Replaces Edge browser menu)
  // =========================================================================
  function closeContextMenu() {
    const menu = $('studioContextMenu');
    if (menu) menu.classList.add('hidden');
  }

  function setupContextMenu() {
    const menu = $('studioContextMenu');
    if (!menu) return;

    const closeAll = () => closeContextMenu();
    document.addEventListener('click', closeAll);
    window.addEventListener('blur', closeAll);
    window.addEventListener('resize', closeAll);
    document.addEventListener('scroll', closeAll, true);

    document.addEventListener('contextmenu', (e) => {
      e.preventDefault();
      const target = e.target;
      const isEn = curLang() === 'en';
      const isLan = Boolean(state.remote?.client_is_remote);
      const globalName = state.globalProjectName || 'Global';
      const isEditable = Boolean(target && (target.tagName === 'TEXTAREA' || (target.tagName === 'INPUT' && !['checkbox', 'radio', 'button', 'submit'].includes(target.type))));
      const linkEl = target?.closest ? target.closest('a[href]') : null;

      let selectedText = '';
      if (isEditable) {
        const start = target.selectionStart ?? 0;
        const end = target.selectionEnd ?? 0;
        selectedText = (target.value || '').slice(start, end);
      } else {
        selectedText = String(window.getSelection?.() || '').trim();
      }

      const items = [];
      const addHeader = (label) => items.push({ type: 'header', label });
      const addItem = (label, kbd, action, disabled = false, danger = false) =>
        items.push({ type: 'item', label, kbd, action, disabled, danger });
      const addSep = () => {
        if (items.length && items[items.length - 1].type !== 'sep' && items[items.length - 1].type !== 'header') {
          items.push({ type: 'sep' });
        }
      };

      const sbChatRow = target?.closest ? target.closest('.sb-chat-row[data-cid]') : null;
      const sbFolderRow = target?.closest ? target.closest('.sb-folder-row[data-folder]') : null;
      const sbPane = target?.closest ? target.closest('#explorerPane') : null;
      const archTaskRow = target?.closest ? target.closest('[data-arch-task-id]') : null;
      const archMgrCard = target?.closest ? target.closest('[data-arch-role="manager"]') : null;
      const archSpecCard = target?.closest ? target.closest('[data-arch-role="specialist"]') : null;
      const archAdvCard = target?.closest ? target.closest('[data-arch-role="advisor"]') : null;
      const archCanvasEl = target?.closest ? target.closest('#officeSub-team, #archFlowCanvas') : null;
      const chatTurnEl = target?.closest ? target.closest('.chat-turn, .chat-turn-assistant, .chat-turn-user, .output-block') : null;
      const chatStageEl = target?.closest ? target.closest('#officeSub-chat, .chat-ws-header') : null;
      const topbarHit = target?.closest ? target.closest('.topbar') : null;

      if (isEditable) {
        addItem(isEn ? 'Cut' : 'Kes', 'Ctrl+X', async () => {
          if (!selectedText) return;
          await copyPlainText(selectedText);
          const s = target.selectionStart ?? 0;
          const en = target.selectionEnd ?? 0;
          target.value = target.value.slice(0, s) + target.value.slice(en);
          target.selectionStart = target.selectionEnd = s;
          target.dispatchEvent(new Event('input', { bubbles: true }));
        }, !selectedText);
        addItem(isEn ? 'Copy' : 'Kopyala', 'Ctrl+C', () => copyPlainText(selectedText), !selectedText);
        addItem(isEn ? 'Paste' : 'Yapıştır', 'Ctrl+V', async () => {
          try {
            const clip = await navigator.clipboard.readText();
            const s = target.selectionStart ?? target.value.length;
            const en = target.selectionEnd ?? target.value.length;
            target.value = target.value.slice(0, s) + clip + target.value.slice(en);
            target.selectionStart = target.selectionEnd = s + clip.length;
            target.dispatchEvent(new Event('input', { bubbles: true }));
            target.focus();
          } catch {
            toast('Yapıştırmak için Ctrl+V kullanın.', 'info', 2200);
          }
        });
        addItem(isEn ? 'Select All' : 'Tümünü Seç', 'Ctrl+A', () => { target.focus(); target.select(); });
        if (target.id === 'goalInput' && target.value.trim()) {
          addSep();
          addItem(isEn ? 'Clear Prompt' : 'Metni Temizle', '', () => {
            target.value = '';
            target.dispatchEvent(new Event('input', { bubbles: true }));
          });
        }
      } else if (sbChatRow) {
        // 1. Right-click on a Chat Item in Left Sidebar
        const cid = sbChatRow.dataset.cid;
        const fname = sbChatRow.dataset.folder || state.project;
        const pool = state.projectChats?.[fname] || state.chats || [];
        const ch = pool.find((x) => x.id === cid);
        addHeader(`${(ch?.title || 'Sohbet').slice(0, 34)}`);
        addItem(isEn ? '💬 Open Chat' : '💬 Sohbeti Aç', '', async () => {
          if (fname !== state.project) await switchProjectFolder(fname, { preferredChatId: cid });
          else await selectChat(cid);
        });
        addItem(isEn ? '✎ Rename Chat' : '✎ Yeniden Adlandır', '', () => {
          if (ch) openRenameChatModal(ch, fname);
        });
        if (ch) {
          addItem(ch.pinned ? (isEn ? '📌 Unpin Chat' : '📌 Sabitlemeyi Kaldır') : (isEn ? '📌 Pin to Top' : '📌 En Üste Sabitle'), '', async () => {
            try {
              await api(`/api/chats/${encodeURIComponent(ch.id)}/update`, {
                method: 'POST',
                body: { project: fname, pinned: !ch.pinned },
              });
              await loadChats(state.activeChatId);
            } catch (err) {
              toast(err.message, 'err');
            }
          });
        }
        addItem(isEn ? '⬇ Export Markdown (.md)' : '⬇ Markdown (.md) İndir', '', () => {
          window.open(`/api/chats/${encodeURIComponent(cid)}/export?project=${encodeURIComponent(fname)}`, '_blank', 'noopener');
        });
        addSep();
        addItem(isEn ? '✕ Delete Chat' : '✕ Sohbeti Sil', '', () => {
          const delBtn = sbChatRow.querySelector('[data-cact="delete"]');
          if (delBtn) delBtn.click();
        }, false, true);
      } else if (sbFolderRow) {
        // 2. Right-click on a Folder in Left Sidebar
        const fname = sbFolderRow.dataset.folder;
        const isGlobal = fname === globalName;
        const collapsed = Boolean(state.collapsedFolders[fname]);
        addHeader(`📁 ${fname}`);
        addItem(isEn ? '+ New Chat in Folder' : '+ Bu Klasörde Yeni Sohbet', '', () => {
          createNewChat(isGlobal ? 'chat' : null, fname);
        });
        if (!isGlobal && !isLan) {
          addItem(isEn ? '📁+ Create Subfolder Inside' : '📁+ İçine Alt Klasör Oluştur', '', () => {
            openCreateFolderModal(fname);
          });
          addItem(isEn ? '🔗 Link / Change PC Folder' : '🔗 PC Klasörü Bağla / Değiştir', '', async () => {
            if (fname !== state.project) {
              const ok = await switchProjectFolder(fname);
              if (!ok) return;
            }
            $('btnLinkProjectFolder')?.click();
          });
          addItem(isEn ? '↪ Move Folder…' : '↪ Üst Klasörü Değiştir…', '', () => {
            openMoveFolderModal(fname);
          });
        }
        addSep();
        addItem(collapsed ? (isEn ? '▾ Expand Folder' : '▾ Klasörü Genişlet') : (isEn ? '▸ Collapse Folder' : '▸ Klasörü Daralt'), '', () => {
          state.collapsedFolders[fname] = !collapsed;
          renderChatList();
        });
      } else if (sbPane) {
        // 3. Right-click on Empty Space in Left Sidebar
        addHeader(isEn ? 'Folders & Chats' : 'Klasörler & Sohbetler');
        addItem(isEn ? '+ New Chat' : '+ Yeni Sohbet', '', () => createNewChat());
        if (!isLan) {
          addItem(isEn ? '📁+ New Folder' : '📁+ Yeni Klasör Oluştur', '', () => openCreateFolderModal(''));
        }
        addSep();
        addItem(isEn ? '▾ Expand All Folders' : '▾ Tüm Klasörleri Aç', '', () => {
          Object.keys(state.collapsedFolders).forEach((k) => { state.collapsedFolders[k] = false; });
          renderChatList();
        });
        addItem(isEn ? '▸ Collapse All Folders' : '▸ Tüm Klasörleri Kapat', '', () => {
          (state.bootstrap?.projects || []).forEach((p) => { state.collapsedFolders[p.name] = true; });
          renderChatList();
        });
      } else if (archTaskRow) {
        // 4. Right-click on a Task inside the Architecture Canvas
        const tid = archTaskRow.dataset.archTaskId;
        addHeader(`${isEn ? 'Task' : 'Görev'} · ${tid}`);
        addItem(isEn ? '✎ Edit Task & Arrows' : '✎ Görevi & Bağlantıları Düzenle', '', () => openEditTaskDrawer(tid));
        addSep();
        addItem(isEn ? '✕ Remove Task' : '✕ Görevi Kaldır', '', () => removeDraftTask(tid), false, true);
      } else if (archMgrCard) {
        // 5. Right-click on Manager AI node
        addHeader(isEn ? 'Manager AI' : 'Yönetici AI');
        addItem(isEn ? '⚙ Configure Manager Model' : '⚙ Yönetici Modelini Ayarla', '', () => {
          if (state.draft?.manager?.temp_id) openEditMemberDrawer(state.draft.manager.temp_id);
          else openModelPicker('manager', archMgrCard);
        });
        addItem(isEn ? '+ Add Sub-Team Specialist' : '+ Alt Ekip / Uzman Ekle', '', () => addDraftMember());
        addSep();
        addItem(isEn ? '⚡ Quick Plan' : '⚡ Hızlı Plan Oluştur', '', () => $('btnPlanLocal')?.click());
        addItem(isEn ? '✦ AI Plan' : '✦ Yönetici AI ile Planla', '', () => $('btnPlanAI')?.click());
      } else if (archSpecCard) {
        // 6. Right-click on Specialist node
        const mid = archSpecCard.dataset.memberId;
        const mem = state.draft?.members?.find((x) => x.temp_id === mid);
        addHeader(mem ? `${mem.name} (${mem.role})` : (isEn ? 'Specialist' : 'Alt Ekip'));
        addItem(isEn ? '⚙ Configure Model & Skills' : '⚙ Model, Efor & Skill Ayarla', '', () => openEditMemberDrawer(mid));
        addItem(isEn ? '+ Add Task to Specialist' : '+ Bu Uzmana Görev Ekle', '', () => addDraftTask(mid));
        if (mem) {
          addItem(mem.locked ? (isEn ? '🔓 Unlock' : '🔓 Kilidi Aç') : (isEn ? '🔒 Lock' : '🔒 Kilitle'), '', () => toggleMemberLock(mid));
        }
        addSep();
        addItem(isEn ? '✕ Remove from Team' : '✕ Uzmanı Ekipten Kaldır', '', () => removeDraftMember(mid), false, true);
      } else if (archAdvCard) {
        // 7. Right-click on Detached Advisor node
        addHeader(isEn ? 'Independent Advisor AI' : 'Bağımsız Danışman AI');
        addItem(isEn ? '⚙ Change Advisor Model' : '⚙ Danışman Modelini Değiştir', '', () => openModelPicker('observer', archAdvCard));
        addItem(isEn ? '👁 Toggle Advisor Panel' : '👁 Danışman Panelini Aç/Kapat', '', () => $('btnToggleObserver')?.click());
      } else if (archCanvasEl) {
        // 8. Right-click on Empty Space in Architecture Canvas
        addHeader(isEn ? 'Team & Architecture Canvas' : 'Ekip & Mimari Tuvali');
        addItem(isEn ? '+ Add Specialist' : '+ Alt Ekip / Uzman Ekle', '', () => addDraftMember());
        addItem(isEn ? '+ Add Task' : '+ Görev Ekle', '', () => addDraftTask());
        addSep();
        addItem(isEn ? '⚡ Quick Plan' : '⚡ Hızlı Plan', '', () => $('btnPlanLocal')?.click());
        addItem(isEn ? '✦ AI Plan' : '✦ AI Planla', '', () => $('btnPlanAI')?.click());
        addItem(isEn ? '⚙ Model Rules' : '⚙ Model Kuralları', '', openPolicyDrawer);
        addItem(isEn ? '← Back to Chat' : '← Sohbete Dön', '', () => setOfficeSubTab('chat'));
      } else if (chatTurnEl) {
        // 9. Right-click on a Message Bubble in Chat
        if (selectedText) {
          addItem(isEn ? 'Copy Selection' : 'Seçimi Kopyala', 'Ctrl+C', () => copyPlainText(selectedText));
          addItem(isEn ? '◈ Save Selection to 2nd Brain' : '◈ Seçimi 2. Beyin\'e Kaydet', '', () => {
            openBrainNoteModal({
              title: (state.activeChat?.title || 'Bilgi Notu').slice(0, 80),
              content: selectedText.slice(0, 3000),
              para: 'areas',
              scope: 'global',
            });
          });
          addItem(isEn ? '👁 Ask Advisor' : '👁 Danışman\'a Sor', '', () => {
            $('observerPane').classList.remove('hidden');
            $('btnToggleObserver')?.classList.add('active');
            $('observerInput').value = `Şu bölümü kısaca değerlendir:\n\n${selectedText.slice(0, 1500)}`;
            $('observerInput').focus();
          });
          addSep();
        }
        if (linkEl) {
          const href = linkEl.getAttribute('href') || '';
          if (/^https?:\/\//i.test(href)) {
            addItem(isEn ? 'Open Link' : 'Bağlantıyı Aç', '', () => window.open(href, '_blank', 'noopener,noreferrer'));
            addItem(isEn ? 'Copy Link' : 'Bağlantıyı Kopyala', '', () => copyPlainText(href));
            addSep();
          }
        }
        const copyBtn = chatTurnEl.querySelector('.copy-out-btn, [data-mact="copy"]');
        const distillBtn = chatTurnEl.querySelector('[data-mact="distill"]');
        const pinBtn = chatTurnEl.querySelector('[data-mact="pin"]');
        const retryBtn = chatTurnEl.querySelector('[data-mact="retry"]');
        const forkBtn = chatTurnEl.querySelector('[data-mact="fork"]');
        addItem(isEn ? '📋 Copy Message' : '📋 Mesajı Kopyala', '', () => {
          if (copyBtn) copyBtn.click();
          else copyPlainText(chatTurnEl.innerText || '');
        });
        if (distillBtn) addItem(isEn ? '◈ Distill to 2nd Brain' : '◈ 2. Beyin\'e Damıt', '', () => distillBtn.click());
        if (pinBtn) addItem(isEn ? '📌 Pin to Memory' : '📌 Hafızaya Sabitle', '', () => pinBtn.click());
        if (retryBtn || forkBtn) {
          addSep();
          if (retryBtn) addItem(isEn ? '↻ Regenerate Reply' : '↻ Yanıtı Tekrarla', '', () => retryBtn.click());
          if (forkBtn) addItem(isEn ? '⑂ Fork Branch Here' : '⑂ Buradan Dal Aç', '', () => forkBtn.click());
        }
      } else if (chatStageEl) {
        // 10. Right-click on Empty Chat Workspace Area
        addHeader(isEn ? 'Chat Workspace' : 'Sohbet Alanı');
        addItem(isEn ? '+ New Chat' : '+ Yeni Sohbet', '', () => createNewChat());
        addItem(isEn ? '🧩 Open Team & Architecture' : '🧩 Ekip & Mimari Ekranını Aç', '', () => setOfficeSubTab('team'));
        addItem(isEn ? '⚖ Compare Models' : '⚖ Modelleri Karşılaştır', '', () => openCompareModal($('goalInput')?.value || ''));
        if (state.activeChatId) {
          addItem(isEn ? '⬇ Export Chat (.md)' : '⬇ Sohbeti Dışa Aktar (.md)', '', () => $('btnExportActiveChat')?.click());
        }
        addSep();
        addItem(isEn ? '👁 Toggle Advisor Panel' : '👁 Danışman Panelini Aç/Kapat', '', () => $('btnToggleObserver')?.click());
        addItem(isEn ? '🔍 Search / Commands' : '🔍 Evrensel Arama', 'Ctrl+K', () => $('btnCmdPalette')?.click());
      } else if (topbarHit) {
        // 11. Right-click on Topbar
        addHeader('PolyOffice');
        addItem(isEn ? '🔍 Search / Commands' : '🔍 Evrensel Arama', 'Ctrl+K', () => $('btnCmdPalette')?.click());
        addItem(isEn ? '🌗 Cycle Theme' : '🌗 Tema Değiştir', '', () => $('btnThemeCycle')?.click());
        addItem(isEn ? '📱 Phone / Remote Access' : '📱 Telefon / Ev Dışı Erişim', '', () => openRemoteAccessModal());
        if (state.windowFrameless) {
          addSep();
          addItem(isEn ? 'Minimize' : 'Küçült', '', () => $('btnWinMin')?.click());
          addItem(state.windowMaximized ? (isEn ? 'Restore Window' : 'Pencereyi Küçült') : (isEn ? 'Maximize' : 'Ekranı Kapla'), '', () => $('btnWinMax')?.click());
        }
      } else {
        // 12. View-specific contextual menu for Brain, Files, Skills, Providers, Live, Analytics
        if (selectedText) {
          addItem(isEn ? 'Copy Selection' : 'Seçimi Kopyala', 'Ctrl+C', () => copyPlainText(selectedText));
          addSep();
        }
        if (state.view === 'brain') {
          addHeader(isEn ? '2nd Brain Vault' : '2. Beyin Kasası');
          addItem(isEn ? '+ New Note' : '+ Yeni Bilgi Notu', '', () => $('btnNewBrainNote')?.click());
          addItem(isEn ? '↻ Refresh Vault' : '↻ Kasayı Yenile', '', () => loadBrain());
        } else if (state.view === 'files') {
          addHeader(isEn ? 'Project Files' : 'Proje Dosyaları');
          addItem(isEn ? '+ New File' : '+ Yeni Dosya', '', () => $('btnNewFile')?.click());
          addItem(isEn ? '↻ Refresh Files' : '↻ Dosyaları Yenile', '', () => loadFiles());
        } else if (state.view === 'skills') {
          addHeader(isEn ? 'Skill Center' : 'Skill Merkezi');
          addItem(isEn ? '+ New Skill' : '+ Yeni Skill Oluştur', '', () => openNewSkillModal());
        } else if (state.view === 'providers') {
          addHeader(isEn ? 'Models & Accounts' : 'Modeller & Hesaplar');
          addItem(isEn ? '⚙ Model & Effort Rules' : '⚙ Model & Efor Kuralları', '', openPolicyDrawer);
          addItem(isEn ? '↻ Refresh Models' : '↻ Modelleri Yenile', '', () => $('btnRefreshModels')?.click());
        } else {
          addHeader('PolyOffice');
          addItem(isEn ? '🔍 Search / Commands' : '🔍 Evrensel Arama', 'Ctrl+K', () => $('btnCmdPalette')?.click());
          addItem(isEn ? '+ New Chat' : '+ Yeni Sohbet', '', () => createNewChat());
          addItem(isEn ? '⚙ Model Rules' : '⚙ Model Kuralları', '', openPolicyDrawer);
        }
      }

      // Remove trailing separator if any
      while (items.length && items[items.length - 1].type === 'sep') items.pop();

      menu.innerHTML = items
        .map((it, idx) =>
          it.type === 'sep'
            ? '<div class="ctx-sep"></div>'
            : it.type === 'header'
              ? `<div class="ctx-header">${esc(it.label)}</div>`
              : `<button type="button" class="ctx-item ${it.danger ? 'is-danger' : ''}" data-ctx-idx="${idx}" ${it.disabled ? 'disabled' : ''}>
                   <span class="ctx-item-label">${esc(it.label)}</span>
                   ${it.kbd ? `<span class="ctx-kbd">${esc(it.kbd)}</span>` : ''}
                 </button>`
        )
        .join('');

      menu.querySelectorAll('.ctx-item').forEach((btn) => {
        btn.onclick = (ev) => {
          ev.stopPropagation();
          const item = items[Number(btn.dataset.ctxIdx)];
          closeContextMenu();
          if (item && !item.disabled && item.action) item.action();
        };
      });

      menu.classList.remove('hidden');
      const rect = menu.getBoundingClientRect();
      const x = Math.min(e.clientX, window.innerWidth - rect.width - 10);
      const y = Math.min(e.clientY, window.innerHeight - rect.height - 10);
      menu.style.left = `${Math.max(8, x)}px`;
      menu.style.top = `${Math.max(8, y)}px`;
    });
  }

  function syncRemoteAccessPill() {
    const btn = $('btnRemoteAccess');
    const txt = $('remoteBtnText');
    if (!btn || !txt) return;
    const isEn = curLang() === 'en';
    const rem = state.remote || {};
    const lanActive = Boolean(rem.enabled);
    const tunActive = Boolean(rem.tunnel_enabled);
    const anyActive = lanActive || tunActive;
    btn.classList.toggle('is-active', anyActive);
    if ($('topbarMoreDot')) $('topbarMoreDot').classList.toggle('hidden', !anyActive);
    if (rem.client_is_remote) {
      txt.textContent = rem.via_tunnel
        ? (isEn ? '🌍 Remote' : '🌍 Uzaktan Bağlı')
        : (isEn ? '📱 Connected' : '📱 Bağlı');
      if ($('btnExportProfileBackup')) $('btnExportProfileBackup').classList.add('hidden');
      if ($('btnDiagnosticsReport')) $('btnDiagnosticsReport').classList.add('hidden');
      if ($('btnRestoreProfileBackup')) $('btnRestoreProfileBackup').classList.add('hidden');
    } else if (tunActive) {
      txt.textContent = isEn ? '🌍 Tunnel ON' : '🌍 Ev Dışı Açık';
      if ($('btnExportProfileBackup')) $('btnExportProfileBackup').classList.remove('hidden');
      if ($('btnDiagnosticsReport')) $('btnDiagnosticsReport').classList.remove('hidden');
      if ($('btnRestoreProfileBackup')) $('btnRestoreProfileBackup').classList.remove('hidden');
    } else if (lanActive) {
      txt.textContent = isEn ? '📱 Phone ON' : '📱 Telefon Açık';
      if ($('btnExportProfileBackup')) $('btnExportProfileBackup').classList.remove('hidden');
      if ($('btnDiagnosticsReport')) $('btnDiagnosticsReport').classList.remove('hidden');
      if ($('btnRestoreProfileBackup')) $('btnRestoreProfileBackup').classList.remove('hidden');
    } else {
      if ($('btnExportProfileBackup')) $('btnExportProfileBackup').classList.remove('hidden');
      if ($('btnDiagnosticsReport')) $('btnDiagnosticsReport').classList.remove('hidden');
      if ($('btnRestoreProfileBackup')) $('btnRestoreProfileBackup').classList.remove('hidden');
      txt.textContent = isEn ? '📱 Phone' : '📱 Telefon';
    }
  }

  async function openRemoteAccessModal() {
    const isEn = curLang() === 'en';
    try {
      state.remote = await api('/api/remote/status');
      syncRemoteAccessPill();
    } catch {}
    const rem = state.remote || {};
    const isRemoteClient = Boolean(rem.client_is_remote);
    const active = Boolean(rem.enabled);
    const tunActive = Boolean(rem.tunnel_enabled);
    const fmtPin = (p) => {
      const s = String(p || '').replace(/\D+/g, '');
      return s.length === 6 ? `${s.slice(0, 3)} ${s.slice(3)}` : s;
    };

    const renderBody = () => {
      if (isRemoteClient) {
        const viaTun = Boolean(rem.via_tunnel);
        return `
          <div style="padding:10px 12px;border-radius:10px;background:rgba(52,211,153,0.1);border:1px solid rgba(52,211,153,0.3);margin-bottom:10px;">
            <strong style="color:#6ee7b7;">✓ ${
              viaTun
                ? (isEn ? 'Connected from anywhere via encrypted Cloudflare HTTPS Tunnel' : 'Ev dışından şifreli Cloudflare HTTPS Tüneli ile bağlısın')
                : (isEn ? 'Connected to your PC over private Wi-Fi / LAN' : 'Bilgisayarındaki PolyOffice sunucusuna özel Wi-Fi / LAN üzerinden bağlısın')
            }</strong>
            <div class="muted-sm" style="margin-top:4px;">${isEn ? 'You can view live status, check quotas, read answers, and send new replies from your phone. PC folders, Full Access, commands, and vault controls stay locked to the desktop screen for security.' : 'Canlı durumu, kotaları ve gelen yanıtları izleyebilir, yeni mesaj veya yanıt gönderebilirsin. Güvenlik gereği PC klasör izinleri, Tam Yetki, komut çalıştırma ve kasa ayarları yalnızca bilgisayar ekranından değiştirilebilir.'}</div>
          </div>`;
      }
      const pairUrl = rem.pairing_url || rem.url || '';
      const sessionsList = Array.isArray(rem.sessions) ? rem.sessions : [];

      const tunnelBlock = tunActive
        ? `
          <div class="remote-qr-box" style="margin-bottom:12px;border-color:rgba(56,189,248,0.35);">
            <span class="pill pill-emerald">🌍 ${isEn ? 'ANYWHERE ACCESS LIVE · CLOUDFLARE HTTPS' : 'EV DIŞI ERİŞİM AKTİF · CLOUDFLARE HTTPS'}</span>
            <div class="remote-qr-frame">${sanitizeLocalQrSvg(rem.tunnel_qr_svg)}</div>
            <div class="remote-url-box mono">${esc(rem.tunnel_url || '')}</div>
            <div style="display:flex;align-items:center;justify-content:center;gap:10px;padding:8px 14px;border-radius:10px;background:rgba(15,23,42,0.85);border:1px solid rgba(56,189,248,0.35);width:100%;">
              <span class="muted-sm" style="font-weight:600;">🔐 ${isEn ? '6-Digit PIN:' : '6 Haneli PIN:'}</span>
              <span class="mono" style="font-size:20px;font-weight:800;letter-spacing:0.18em;color:#7dd3fc;">${esc(fmtPin(rem.tunnel_pin))}</span>
            </div>
            <div style="display:flex;gap:8px;flex-wrap:wrap;justify-content:center;">
              <button type="button" class="btn btn-sm btn-secondary" id="_remTunCopyUrl">📋 ${isEn ? 'Copy Link' : 'Linki Kopyala'}</button>
              <button type="button" class="btn btn-sm btn-ghost" id="_remTunCopyPair">🔗 ${isEn ? 'Copy 1-Time QR Link' : 'Tek Kullanımlık QR Linki'}</button>
              <button type="button" class="btn btn-sm btn-ghost" id="_remTunNewPair">+ ${isEn ? 'Fresh QR' : 'Yeni QR'}</button>
              <button type="button" class="btn btn-sm btn-ghost" id="_remTunRotate">↻ ${isEn ? 'New PIN & Revoke' : 'PIN Yenile & İptal Et'}</button>
              <button type="button" class="btn btn-sm btn-danger" id="_remTunDisable">⏹ ${isEn ? 'Stop Tunnel' : 'Tüneli Kapat'}</button>
            </div>
            <div class="muted-sm" style="text-align:center;line-height:1.45;">
              ${isEn
                ? 'Works over cellular data or any Wi-Fi with zero phone app install. Runs on an isolated loopback port (PIN + 5-attempt lockout, read-only + chat only) and shuts down automatically when PolyOffice closes.'
                : 'Mobil veri veya herhangi bir Wi-Fi’dan uygulama kurmadan çalışır. Ana masaüstü portundan izole ayrı portta (PIN + 5 hatalı deneme kilidi, yalnız sohbet + izleme) çalışır ve PolyOffice kapanınca tünel de anında kapanır.'}
            </div>
          </div>`
        : `
          <div style="padding:12px 14px;border-radius:10px;background:var(--bg-void);border:1px solid rgba(56,189,248,0.28);margin-bottom:12px;">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;margin-bottom:6px;">
              <div style="font-weight:700;">🌍 ${isEn ? 'Outside Home / Anywhere Access (Cloudflare HTTPS)' : 'Ev Dışı Erişim · Her Yerden Yönet (Cloudflare HTTPS)'}</div>
              <span class="pill ${rem.cloudflared_available ? 'pill-emerald' : ''}" style="font-size:11px;">${
                rem.cloudflared_available
                  ? (isEn ? '✓ cloudflared ready' : '✓ cloudflared hazır')
                  : (isEn ? 'cloudflared.exe needed' : 'cloudflared.exe gerekli')
              }</span>
            </div>
            <p class="muted-sm" style="margin:0 0 10px;line-height:1.5;">
              ${isEn
                ? 'Manage PolyOffice from your phone even after leaving home (cellular data / outside Wi-Fi) with zero phone app install. Opens an isolated tunnel-only port protected by one-time QR + 6-digit PIN + 5-attempt lockout; closes automatically on exit.'
                : 'Evden çıktıktan sonra da mobil veriden veya dış Wi-Fi’dan telefona uygulama kurmadan PolyOffice’i yönet. Tek kullanımlık QR + 6 haneli PIN + 5 deneme kilidiyle ayrı izole portta açılır; uygulamayı kapattığın an tünel de kapanır.'}
            </p>
            ${
              rem.cloudflared_available
                ? ''
                : `<div class="muted-sm" style="margin:0 0 10px;padding:7px 9px;border-radius:8px;background:rgba(251,191,36,0.08);border:1px solid rgba(251,191,36,0.28);line-height:1.4;">
                    ${isEn
                      ? 'Place portable <code>cloudflared.exe</code> into <code>bin/cloudflared.exe</code> or run <code>winget install Cloudflare.cloudflared</code>.'
                      : 'Taşınabilir <code>cloudflared.exe</code> dosyasını <code>bin/cloudflared.exe</code> içine koy veya <code>winget install Cloudflare.cloudflared</code> ile kur.'}
                  </div>`
            }
            <button type="button" class="btn btn-primary" id="_remTunEnable" style="width:100%;" ${rem.cloudflared_available ? '' : 'disabled'}>🌍 ${isEn ? 'Start Anywhere Tunnel (QR + 6-Digit PIN)' : 'Ev Dışı Erişimi Aç (QR + 6 Haneli PIN)'}</button>
          </div>`;

      const sessionsBlock = sessionsList.length
        ? `<div style="width:100%;margin-bottom:12px;padding:8px 10px;border-radius:8px;background:rgba(15,23,42,0.7);border:1px solid var(--border-subtle);text-align:left;">
            <div class="muted-sm" style="font-weight:700;margin-bottom:4px;">${isEn ? `Paired Devices (${sessionsList.length})` : `Eşleşmiş Cihazlar (${sessionsList.length})`}</div>
            ${sessionsList
              .map(
                (s) =>
                  `<div class="muted-sm mono" style="display:flex;justify-content:space-between;align-items:center;gap:8px;padding:3px 0;">
                    <span>${s.via === 'tunnel' ? '🌍' : '📶'} ${esc(s.device)} (${esc(s.ip)}) · ${fmtTime(s.last_seen)}</span>
                    <button type="button" class="btn btn-xs btn-danger _remRevokeSess" data-sid="${esc(s.id)}">${isEn ? 'Remove' : 'Kaldır'}</button>
                  </div>`
              )
              .join('')}
          </div>`
        : '';

      const qrBlock = active
        ? `
          <div class="remote-qr-box">
            <span class="pill pill-emerald">${isEn ? 'LIVE ON PRIVATE WI-FI / LAN' : 'ÖZEL WI-FI / LAN ÜZERİNDE AKTİF'} · ${(rem.scheme || 'http').toUpperCase()} :${esc(rem.port)}</span>
            ${rem.tls_enabled && rem.tls_fingerprint ? `<div class="muted-sm mono" style="font-size:10.5px;">🔐 TLS SHA-256: ${esc(rem.tls_fingerprint)}</div>` : ''}
            <div class="remote-qr-frame">${sanitizeLocalQrSvg(rem.qr_svg)}</div>
            <div class="remote-url-box mono">${esc(pairUrl)}</div>
            <div style="display:flex;gap:8px;flex-wrap:wrap;justify-content:center;">
              <button type="button" class="btn btn-sm btn-secondary" id="_remCopyUrl">📋 ${isEn ? 'Copy One-Time Link' : 'Tek Kullanımlık Linki Kopyala'}</button>
              <button type="button" class="btn btn-sm btn-ghost" id="_remNewPair">+ ${isEn ? 'Fresh QR' : 'Yeni QR'}</button>
              <button type="button" class="btn btn-sm btn-ghost" id="_remRotate">↻ ${isEn ? 'Revoke All' : 'Tümünü İptal Et'}</button>
              <button type="button" class="btn btn-sm btn-danger" id="_remDisable">⏹ ${isEn ? 'Turn Off Wi-Fi' : 'Wi-Fi Erişimini Kapat'}</button>
            </div>
            <div class="muted-sm" style="text-align:center;line-height:1.45;">
              ${isEn
                ? `One-time QR pairing link (expires in ~${Math.max(1, Math.round((rem.pairing_expires_in || 180) / 60))} min). Issues an HttpOnly per-device cookie and clears the URL automatically. Phone sessions are restricted to read-only + chat.`
                : `Tek kullanımlık QR eşleştirme bağlantısı (~${Math.max(1, Math.round((rem.pairing_expires_in || 180) / 60))} dk geçerli). Cihaza özel HttpOnly oturum verir ve adresten kodu temizler. Telefon oturumu salt-okunur + sohbet ile sınırlıdır.`}
            </div>
          </div>`
        : `
          <div style="padding:12px 14px;border-radius:10px;background:var(--bg-void);border:1px solid var(--border-subtle);margin-bottom:12px;">
            <div style="font-weight:700;margin-bottom:6px;">📶 ${isEn ? 'Same Wi-Fi / Local LAN Access (0 Internet)' : 'Aynı Wi-Fi / Yerel Ağ Erişimi (İnternetsiz)'}</div>
            <p class="muted-sm" style="margin:0 0 10px;line-height:1.5;">
              ${isEn
                ? 'Fast direct connection over your home Wi-Fi without touching the internet. Uses a revocable one-time QR code.'
                : 'İnternete çıkmadan yalnız evdeki aynı Wi-Fi üzerinden doğrudan bağlanmak için tek kullanımlık QR kod üretir.'}
            </p>
            <label class="chip-toggle" style="margin-bottom:6px;display:inline-flex;">
              <input type="checkbox" id="_remUseTls" ${rem.tls_available ? 'checked' : 'disabled'} />
              <span>🔐 ${isEn ? 'Encrypt LAN with local HTTPS (TLS 1.2+ · Recommended ON)' : 'LAN trafiğini yerel HTTPS (TLS 1.2+ · Varsayılan Açık) ile şifrele'}</span>
            </label>
            <div class="muted-sm" style="margin:0 0 10px;line-height:1.4;">
              ${rem.tls_available
                ? (isEn
                  ? 'Encrypted by default. First phone connection asks once to accept the local certificate (verify via the SHA-256 fingerprint shown after enabling).'
                  : 'Varsayılan olarak şifrelidir. Telefondan ilk açılışta yerel sertifika onayı ister (açıldığında gösterilen SHA-256 parmak iziyle doğrulayabilirsin).')
                : (isEn
                  ? 'OpenSSL was not found on this PC; connection will use local Wi-Fi HTTP.'
                  : 'Bu PC’de OpenSSL bulunamadığı için yalnızca yerel Wi-Fi HTTP kullanılabilir.')}
            </div>
            <button type="button" class="btn btn-emerald" id="_remEnable" style="width:100%;">▶ ${isEn ? 'Enable Local Wi-Fi Access & QR' : 'Yerel Wi-Fi Erişimini Aç & QR Üret'}</button>
          </div>`;

      const desktopBlock = `
        <div style="padding:12px 14px;border-radius:10px;background:var(--bg-void);border:1px solid var(--border-subtle);margin-top:10px;">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;">
            <div>
              <div style="font-weight:700;font-size:13px;">🖥 ${isEn ? 'Standalone Desktop App Shortcut' : 'Ayrı Masaüstü Uygulaması Kısayolu'}</div>
              <div class="muted-sm" style="margin-top:2px;">${isEn ? 'Adds a "PolyOffice Studio" icon on your Desktop (opens cleanly with zero CMD box).' : 'Masaüstüne kendi ikonuyla "PolyOffice Studio" kısayolu ekler (siyah CMD kutusu olmadan açılır).'}</div>
            </div>
            <button type="button" class="btn btn-sm btn-secondary" id="_btnCreateShortcut">${isEn ? 'Create Desktop Icon' : 'Masaüstü Kısayolu Oluştur'}</button>
          </div>
        </div>`;
      return tunnelBlock + sessionsBlock + qrBlock + desktopBlock;
    };

    openModal(
      isEn ? 'Phone Access (Anywhere & Wi-Fi)' : 'Telefon Erişimi (Ev Dışı & Wi-Fi)',
      renderBody(),
      `<button type="button" class="btn btn-ghost" id="_remClose">${esc(t('help.close'))}</button>`
    );

    if ($('_remClose')) $('_remClose').onclick = closeModal;
    if ($('_remTunEnable')) {
      $('_remTunEnable').onclick = async () => {
        const b = $('_remTunEnable');
        b.disabled = true;
        b.textContent = isEn ? '⏳ Starting Cloudflare HTTPS Tunnel (~3-5s)...' : '⏳ Cloudflare HTTPS Tüneli açılıyor (~3-5 sn)...';
        try {
          state.remote = await api('/api/remote/tunnel/enable', { method: 'POST', body: {} });
          syncRemoteAccessPill();
          toast(isEn ? 'Anywhere HTTPS tunnel is live!' : 'Ev Dışı HTTPS tüneli açıldı! QR okut veya 6 haneli PIN ile bağlan.', 'ok', 4800);
          openRemoteAccessModal();
        } catch (err) {
          toast(err.message, 'err', 6500);
          b.disabled = false;
          b.textContent = isEn ? '🌍 Start Anywhere Tunnel (QR + 6-Digit PIN)' : '🌍 Ev Dışı Erişimi Aç (QR + 6 Haneli PIN)';
        }
      };
    }
    if ($('_remTunDisable')) {
      $('_remTunDisable').onclick = async () => {
        $('_remTunDisable').disabled = true;
        try {
          state.remote = await api('/api/remote/tunnel/disable', { method: 'POST', body: {} });
          syncRemoteAccessPill();
          toast(isEn ? 'Cloudflare tunnel stopped and remote sessions revoked.' : 'Ev Dışı tünel kapatıldı ve tünel oturumları sonlandırıldı.', 'ok');
          openRemoteAccessModal();
        } catch (err) {
          toast(err.message, 'err', 5000);
          $('_remTunDisable').disabled = false;
        }
      };
    }
    if ($('_remTunCopyUrl')) {
      $('_remTunCopyUrl').onclick = () => copyPlainText(rem.tunnel_url || '', $('_remTunCopyUrl'));
    }
    if ($('_remTunCopyPair')) {
      $('_remTunCopyPair').onclick = () => copyPlainText(rem.tunnel_pairing_url || '', $('_remTunCopyPair'));
    }
    if ($('_remTunNewPair')) {
      $('_remTunNewPair').onclick = async () => {
        try {
          state.remote = await api('/api/remote/pair-code', { method: 'POST', body: {} });
          syncRemoteAccessPill();
          toast(isEn ? 'Fresh single-use QR pairing code created.' : 'Yeni tek kullanımlık QR eşleştirme kodu üretildi.', 'ok');
          openRemoteAccessModal();
        } catch (err) {
          toast(err.message, 'err', 5000);
        }
      };
    }
    if ($('_remTunRotate')) {
      $('_remTunRotate').onclick = async () => {
        try {
          state.remote = await api('/api/remote/rotate', { method: 'POST', body: {} });
          syncRemoteAccessPill();
          toast(isEn ? 'PIN & tokens rotated — all phone sessions revoked.' : 'PIN ve kodlar yenilendi — tüm telefon oturumları iptal edildi.', 'ok', 4500);
          openRemoteAccessModal();
        } catch (err) {
          toast(err.message, 'err', 5000);
        }
      };
    }
    if ($('_remEnable')) {
      $('_remEnable').onclick = async () => {
        $('_remEnable').disabled = true;
        try {
          state.remote = await api('/api/remote/enable', {
            method: 'POST',
            body: { tls: Boolean($('_remUseTls')?.checked) },
          });
          syncRemoteAccessPill();
          toast(isEn ? 'Phone access enabled!' : 'Telefon erişimi açıldı! QR kodu telefonla okutabilirsin.', 'ok', 4200);
          openRemoteAccessModal();
        } catch (err) {
          toast(err.message, 'err', 5500);
          $('_remEnable').disabled = false;
        }
      };
    }
    if ($('_remDisable')) {
      $('_remDisable').onclick = async () => {
        try {
          state.remote = await api('/api/remote/disable', { method: 'POST', body: { lan_only: Boolean(rem.tunnel_enabled) } });
          syncRemoteAccessPill();
          toast(isEn ? 'Wi-Fi phone access turned off.' : 'Yerel Wi-Fi telefon erişimi kapatıldı.', 'ok');
          openRemoteAccessModal();
        } catch (err) {
          toast(err.message, 'err', 5000);
        }
      };
    }
    if ($('_remRotate')) {
      $('_remRotate').onclick = async () => {
        try {
          state.remote = await api('/api/remote/rotate', { method: 'POST', body: {} });
          syncRemoteAccessPill();
          toast(isEn ? 'Pairing token rotated — old phone sessions revoked.' : 'Eşleştirme kodu yenilendi — eski telefon oturumları iptal edildi.', 'ok', 4500);
          openRemoteAccessModal();
        } catch (err) {
          toast(err.message, 'err', 5000);
        }
      };
    }
    if ($('_remCopyUrl')) {
      $('_remCopyUrl').onclick = () => copyPlainText(rem.pairing_url || rem.url || '', $('_remCopyUrl'));
    }
    if ($('_remNewPair')) {
      $('_remNewPair').onclick = async () => {
        try {
          state.remote = await api('/api/remote/pair-code', { method: 'POST', body: {} });
          syncRemoteAccessPill();
          toast(isEn ? 'Fresh single-use QR pairing code created.' : 'Yeni tek kullanımlık QR eşleştirme kodu üretildi.', 'ok');
          openRemoteAccessModal();
        } catch (err) {
          toast(err.message, 'err', 5000);
        }
      };
    }
    document.querySelectorAll('._remRevokeSess').forEach((btn) => {
      btn.onclick = async () => {
        const sid = btn.getAttribute('data-sid') || '';
        if (!sid) return;
        btn.disabled = true;
        try {
          state.remote = await api(`/api/remote/sessions/${encodeURIComponent(sid)}/revoke`, { method: 'POST', body: {} });
          syncRemoteAccessPill();
          toast(isEn ? 'Device session revoked immediately.' : 'Cihaz oturumu anında iptal edildi.', 'ok');
          openRemoteAccessModal();
        } catch (err) {
          toast(err.message, 'err', 5000);
          btn.disabled = false;
        }
      };
    });
    if ($('_btnCreateShortcut')) {
      $('_btnCreateShortcut').onclick = async () => {
        const b = $('_btnCreateShortcut');
        b.disabled = true;
        try {
          const res = await api('/api/desktop/shortcut', { method: 'POST', body: {} });
          toast(isEn ? `Desktop shortcut created: ${res.path}` : `Masaüstü kısayolu oluşturuldu: ${res.path}`, 'ok', 5000);
        } catch (err) {
          toast(err.message, 'err', 5500);
        } finally {
          b.disabled = false;
        }
      };
    }
  }

  async function init() {
    window.addEventListener('unhandledrejection', (ev) => {
      const msg = ev?.reason?.message || String(ev?.reason || '');
      if (msg && !/abort|cancel/i.test(msg)) {
        try {
          console.error('[PolyOffice unhandledrejection]', ev.reason);
          toast(curLang() === 'en' ? `Unexpected UI error: ${msg.slice(0, 140)}` : `Beklenmeyen arayüz hatası: ${msg.slice(0, 140)}`, 'warn', 5000);
        } catch {}
      }
    });
    if (I18N) I18N.applyDomTranslations();
    bindEvents();
    connectSSE();
    try {
      await loadBootstrap();
      // Strip one-time ?token=... from address bar once HttpOnly po_session cookie is established
      if (window.location.search && window.location.search.includes('token=')) {
        try {
          window.history.replaceState({}, '', window.location.pathname);
        } catch {}
      }
    } catch (err) {
      toast(`Başlatma hatası: ${err.message}`, 'err', 8000);
    }
  }

  init();
})();

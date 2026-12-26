/* PolyOffice Studio — Live Team & Architecture Flow Canvas Module (v2.32.0)
 * Extracted from app.js for modularity:
 * - Compact Manager -> Sub-Teams (+ Right Handoff Arrows) | Detached Advisor canvas
 * - Click-to-Inspect Detail Drawer for Manager, Specialists, and Detached Advisor
 * - Drag-and-drop Specialist A onto Specialist B to toggle inter-team handoff arrows
 */
(function () {
  'use strict';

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

  function createArchCanvas(ctx) {
    const {
      $,
      esc,
      state,
      curLang,
      toast,
      accountById,
      inferModelFamily,
      prettyModelName,
      stripTierSuffix,
      effortLabel,
      selectedManagerChoice,
      isBrainEnabled,
      currentAccessMode,
      openDrawer,
      closeDrawer,
      openModelPicker,
      openEditMemberDrawer,
      openEditTaskDrawer,
      addDraftMember,
      addDraftTask,
      removeDraftMember,
      removeDraftTask,
      startPlan,
      renderDraft,
      persistDraftSilently,
      selectObserverAdvisor,
      createObserverAdvisor,
      createObserverThread,
    } = ctx;

    function tickArchLiveTelemetry() {
      const stage = $('archFlowCanvas');
      if (!stage || stage.classList.contains('hidden')) return;
      const d = state.draft;
      const activeJob = state.currentJob && state.currentJob.project === state.project ? state.currentJob : null;
      const jobNodes = Array.isArray(activeJob?.nodes) ? activeJob.nodes : [];
      const jobNodeById = {};
      for (const jn of jobNodes) {
        if (jn && jn.node_id) jobNodeById[jn.node_id] = jn;
      }
      const nodeElapsed = (jn) => {
        if (!jn) return 0;
        const st = Number(jn.started_at || 0);
        const fn = Number(jn.finished_at || 0);
        if (st > 0 && fn >= st) return Math.max(0.1, fn - st);
        if (st > 0 && jn.state === 'running') return Math.max(0.1, Date.now() / 1000 - st);
        return 0;
      };
      const nodeTokens = (jn) => {
        if (!jn) return 0;
        return Number(jn.input_tokens || 0) + Number(jn.output_tokens || 0);
      };
      const setTelem = (nid, txt) => {
        const el = stage.querySelector(`.arch-c-telem[data-telem-node="${CSS.escape(nid)}"]`);
        if (el && el.textContent !== txt) el.textContent = txt;
      };

      // Update Manager telemetry in-place (zero DOM teardown -> smooth glow + intact hover)
      const mgrPlanning = Boolean(state.activePlanning && state.activePlanning.status === 'running');
      const mgrTokens = jobNodes.reduce((acc, n) => acc + nodeTokens(n), 0);
      const mgrSec = mgrPlanning && state.activePlanning?.startedAt
        ? Math.max(0.1, (Date.now() - state.activePlanning.startedAt) / 1000)
        : nodeElapsed(jobNodes.find((n) => n.kind === 'final'));
      setTelem('mgr', `${fmtCompactTokens(mgrTokens)} · ${fmtCompactDuration(mgrSec)}`);

      // Update each Specialist telemetry in-place
      const members = Array.isArray(d?.members) ? d.members : [];
      const tasks = Array.isArray(d?.tasks) ? d.tasks : [];
      for (const m of members) {
        const mTasks = tasks.filter((tk) => tk.member_id === m.temp_id);
        let mTok = 0;
        let mSec = 0;
        for (const tk of mTasks) {
          const jn = jobNodeById[tk.id];
          if (!jn) continue;
          mTok += nodeTokens(jn);
          mSec += nodeElapsed(jn);
        }
        setTelem(`mem-${m.temp_id}`, `${fmtCompactTokens(mTok)} · ${fmtCompactDuration(mSec)}`);
      }

      // Update Advisor telemetry in-place
      if (state.observerStreamingId && state.observerStartedAt) {
        let obsTok = 0;
        for (const om of (state.observerMessages || [])) {
          if (om.role === 'assistant' && om.usage) {
            obsTok += Number(om.usage.total_tokens || (Number(om.usage.input_tokens || 0) + Number(om.usage.output_tokens || 0)));
          }
        }
        const obsSec = Math.max(0.1, (Date.now() - state.observerStartedAt) / 1000);
        setTelem('advisor', `${fmtCompactTokens(obsTok)} · ${fmtCompactDuration(obsSec)}`);
      }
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
            tickArchLiveTelemetry();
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
        if (e.side === 'right') {
          const x1 = fr.right - rect.left;
          const y1 = fr.top + fr.height / 2 - rect.top;
          const x2 = tr.right - rect.left;
          const y2 = tr.top + tr.height / 2 - rect.top;
          const gutter = 24 + (rightLane % 4) * 14;
          rightLane += 1;
          const cx = Math.max(x1, x2) + gutter;
          dStr = `M ${x1.toFixed(1)} ${y1.toFixed(1)} C ${cx.toFixed(1)} ${y1.toFixed(1)}, ${cx.toFixed(1)} ${y2.toFixed(1)}, ${(x2 + 2).toFixed(1)} ${y2.toFixed(1)}`;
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
          `<path class="${cls}" data-from="${esc(e.from)}" data-to="${esc(e.to)}" d="${dStr}" stroke="${esc(strokeCol)}" marker-end="${marker}" ${isFlow ? 'filter="url(#archWireGlow)"' : ''}>${e.label ? `<title>${esc(e.label)}</title>` : ''}</path>`
        );
        if (isFlow) {
          paths.push(
            `<path class="arch-wire-pulse" data-from="${esc(e.from)}" data-to="${esc(e.to)}" d="${dStr}" stroke="#a7f3d0" />`
          );
        }
      }
      svg.innerHTML = defs + paths.join('');
    }

    function _createsTaskCycle(tasks, fromTaskId, toTaskId) {
      // Adding dependency: toTaskId depends on fromTaskId. Cycle exists if fromTaskId already depends (transitively) on toTaskId.
      const byId = {};
      for (const tk of tasks) byId[tk.id] = tk;
      const seen = new Set();
      const stack = [fromTaskId];
      while (stack.length) {
        const cur = stack.pop();
        if (cur === toTaskId) return true;
        if (seen.has(cur)) continue;
        seen.add(cur);
        const tObj = byId[cur];
        if (tObj && Array.isArray(tObj.depends_on)) {
          for (const d of tObj.depends_on) stack.push(d);
        }
      }
      return false;
    }

    async function toggleSpecialistHandoff(fromMemberId, toMemberId) {
      const d = state.draft;
      if (!d || !Array.isArray(d.tasks) || !Array.isArray(d.members)) return;
      if (!fromMemberId || !toMemberId || fromMemberId === toMemberId) return;
      const isEn = curLang() === 'en';
      const fromMem = d.members.find((m) => m.temp_id === fromMemberId);
      const toMem = d.members.find((m) => m.temp_id === toMemberId);
      if (!fromMem || !toMem) return;

      const fromTasks = d.tasks.filter((tk) => tk.member_id === fromMemberId);
      const toTasks = d.tasks.filter((tk) => tk.member_id === toMemberId);
      if (!fromTasks.length || !toTasks.length) {
        toast(
          isEn
            ? 'Both specialists need at least one task to link a handoff arrow.'
            : 'Görev geçiş oku bağlamak için her iki uzmanda en az bir görev olmalı.',
          'info'
        );
        return;
      }

      const srcTask = fromTasks[0];
      const dstTask = toTasks[0];
      if (!Array.isArray(dstTask.depends_on)) dstTask.depends_on = [];
      const existingIdx = dstTask.depends_on.indexOf(srcTask.id);
      if (existingIdx >= 0) {
        dstTask.depends_on.splice(existingIdx, 1);
        toast(
          isEn
            ? `Removed handoff arrow: ${fromMem.name} ↛ ${toMem.name}`
            : `Görev geçiş bağlantısı kaldırıldı: ${fromMem.name} ↛ ${toMem.name}`,
          'info'
        );
      } else {
        if (_createsTaskCycle(d.tasks, srcTask.id, dstTask.id)) {
          toast(
            isEn
              ? 'Cannot link: would create a circular task loop.'
              : 'Bağlanamadı: döngüsel görev akışı oluşturur.',
            'err'
          );
          return;
        }
        dstTask.depends_on.push(srcTask.id);
        toast(
          isEn
            ? `Linked handoff arrow: ${fromMem.name} → ${toMem.name}`
            : `Görev geçiş oku bağlandı: ${fromMem.name} → ${toMem.name}`,
          'ok'
        );
      }
      renderArchFlowGraph();
      if (typeof persistDraftSilently === 'function') {
        await persistDraftSilently();
      }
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
      if ($('btnArchReplanQuick')) {
        $('btnArchReplanQuick').classList.toggle('hidden', !d);
        $('btnArchReplanQuick').onclick = () => {
          state.draft = null;
          if (typeof renderDraft === 'function') renderDraft();
          else renderArchFlowGraph();
          if (typeof persistDraftSilently === 'function') persistDraftSilently();
          toast(isEn ? 'Draft cleared — ready to re-plan.' : 'Taslak sıfırlandı — yeni plan oluşturabilirsin.', 'info');
        };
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

      const edges = [];
      let anyRunning = mgrRunning;
      const members = Array.isArray(d?.members) ? d.members : [];
      const tasks = Array.isArray(d?.tasks) ? d.tasks : [];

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
                ? `${firstTask.task}${mTasks.length > 1 ? ` (+${mTasks.length - 1})` : ''}`
                : (m.name || roleTitle);

              return `
                <div class="arch-node arch-compact-card ${mRunning ? 'is-running' : ''} ${mDone ? 'is-done' : ''} ${mFailed ? 'is-err' : ''}" draggable="true" data-arch-node="${esc(nid)}" data-arch-role="specialist" data-member-id="${esc(m.temp_id)}" data-inspect-kind="specialist" data-inspect-id="${esc(m.temp_id)}" style="--node-hex:${hex};" title="${esc(`${m.name} (${roleTitle}) — ${isEn ? 'Click to inspect · Drag onto another specialist to link/unlink handoff' : 'Detay için tıkla · Başka uzmana sürükleyip ok bağla/kaldır'}`)}">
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
                    <span class="arch-c-telem" data-telem-node="${esc(nid)}">${fmtCompactTokens(mTok)} · ${fmtCompactDuration(mSec)}</span>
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
              <button type="button" class="btn btn-xs btn-primary" id="_archAddSpecEmpty">+ ${isEn ? 'Specialist' : 'Uzman'}</button>
              <button type="button" class="btn btn-xs btn-secondary" id="_archQuickPlanBtn">${isEn ? 'Quick Plan' : 'Hızlı Plan'}</button>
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

      const fallbackObsRaw = $('observerModelSelect')?.value || '';
      const rawAdvisors = Array.isArray(state.observerAdvisors) && state.observerAdvisors.length
        ? state.observerAdvisors
        : [{
            id: state.activeObserverAdvisorId || 'advisor-default',
            name: isEn ? 'Advisor 1' : 'Danışman 1',
            model_choice: fallbackObsRaw,
            include_files: Boolean($('chkObserverFiles')?.checked ?? true),
            thread_count: Math.max(1, (state.observerThreads || []).length),
            total_tokens: 0,
            total_duration_ms: 0,
            threads: state.observerThreads || [],
          }];

      const advisorMetaById = {};
      const advisorCardsHtml = rawAdvisors
        .map((adv) => {
          const isSelAdv = adv.id === state.activeObserverAdvisorId || rawAdvisors.length === 1;
          const mc = String(adv.model_choice || (isSelAdv ? fallbackObsRaw : '') || fallbackObsRaw);
          const [aAccId, aModId, aEff] = mc.split('::');
          const aAcc = accountById(aAccId);
          const aFam = inferModelFamily(aModId || '', aAcc?.family || 'mock');
          const aHex = archFamilyHex(aFam, 'Observer');
          const aShortModel = prettyModelName(stripTierSuffix(aModId || '').base || aModId || (aAcc?.default_model || 'Danışman'));
          const advThreadIds = new Set((adv.threads || []).map((t) => t.id));
          let aRunning = false;
          let aLiveStart = 0;
          for (const [tid, st] of Object.entries(state.observerStreams || {})) {
            if (advThreadIds.has(tid) || (isSelAdv && (!advThreadIds.size || tid === state.activeObserverThreadId))) {
              aRunning = true;
              aLiveStart = Math.max(aLiveStart, Number(st?.startedAt || 0));
            }
          }
          if (!aRunning && isSelAdv && state.observerStreamingId) {
            aRunning = true;
            aLiveStart = Number(state.observerStartedAt || 0);
          }
          if (aRunning) anyRunning = true;

          let aTok = Number(adv.total_tokens || 0);
          let aSec = Number(adv.total_duration_ms || 0) / 1000;
          if (!aTok && isSelAdv) {
            for (const om of (state.observerMessages || [])) {
              if (om.role === 'assistant' && om.usage) {
                aTok += Number(om.usage.total_tokens || (Number(om.usage.input_tokens || 0) + Number(om.usage.output_tokens || 0)));
                if (om.duration_ms) aSec += Number(om.duration_ms) / 1000;
              }
            }
          }
          if (aRunning && aLiveStart) {
            aSec = Math.max(aSec, (Date.now() - aLiveStart) / 1000);
          }
          const tCnt = Math.max(1, Number(adv.thread_count || (adv.threads || []).length || 1));
          const metaObj = {
            adv,
            accId: aAccId,
            acc: aAcc,
            shortModel: aShortModel,
            effort: aEff || 'medium',
            hex: aHex,
            running: aRunning,
            tokens: aTok,
            sec: aSec,
            threadCount: tCnt,
          };
          advisorMetaById[adv.id] = metaObj;
          return `
            <div class="arch-node arch-compact-card is-advisor ${aRunning ? 'is-running' : ''} ${isSelAdv ? 'is-selected-advisor' : ''}" data-arch-node="advisor-${esc(adv.id)}" data-arch-role="advisor" data-inspect-kind="advisor" data-inspect-id="${esc(adv.id)}" style="--node-hex:${aHex};" title="${esc(`${adv.name} · ${aShortModel} (${effortLabel(aEff || 'medium')}) — detay & sohbetler için tıkla`)}">
              <div class="arch-c-top">
                <span class="arch-dot" style="background:${aHex};"></span>
                <strong class="arch-c-model">${esc(aShortModel)}</strong>
                <span class="arch-effort-pill">${esc(effortLabel(aEff || 'medium'))}</span>
                ${aRunning ? `<span class="arch-mini-stat is-running"><i class="arch-pulse-dot"></i></span>` : ''}
              </div>
              <div class="arch-c-bot">
                <span class="arch-c-job">👁 ${esc(adv.name)} · ${tCnt} ${isEn ? 'chats' : 'sohbet'}</span>
                <span class="arch-c-telem" data-telem-node="advisor-${esc(adv.id)}">${fmtCompactTokens(aTok)} · ${fmtCompactDuration(aSec)}</span>
              </div>
            </div>`;
        })
        .join('');

      state.archWireEdges = edges;
      stage.innerHTML = `
        <svg id="archWiresSvg" class="arch-wires-svg" aria-hidden="true"></svg>
        <div class="arch-layout-v2">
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
                <span class="arch-c-telem" data-telem-node="mgr">${fmtCompactTokens(mgrTokens)} · ${fmtCompactDuration(mgrSec)}</span>
              </div>
              <span class="arch-port port-r"></span>
            </div>
          </div>

          <div class="arch-zone arch-zone-team">
            <div class="arch-col-label">
              <span>${isEn ? 'SUB-TEAMS' : 'ALT EKİPLER'}</span>
              <span class="arch-col-sub">${members.length} ${isEn ? 'models' : 'model'} · ${tasks.length} ${isEn ? 'tasks' : 'görev'}</span>
            </div>
            <div class="arch-spec-stack">
              ${specialistCardsHtml}
            </div>
          </div>

          <div class="arch-advisor-divider" aria-hidden="true"></div>

          <div class="arch-zone arch-zone-advisor">
            <div class="arch-col-label arch-adv-col-label">
              <span>${isEn ? 'ADVISORS' : 'DANIŞMANLAR'} (${rawAdvisors.length})</span>
              <div style="display:flex;align-items:center;gap:6px;">
                <span class="arch-adv-pill">${isEn ? 'EXTERNAL' : 'SİSTEM DIŞI'}</span>
                <button type="button" id="_archAddAdvisorBtn" class="arch-adv-add-btn" title="${isEn ? 'Add new Advisor model' : 'Yeni Danışman ekle'}">+</button>
              </div>
            </div>
            <div class="arch-advisor-stack">
              ${advisorCardsHtml}
            </div>
          </div>
        </div>
        <div class="arch-legend">
          <span><i style="background:#34d399;"></i>${isEn ? 'Running' : 'Çalışıyor'}</span>
          <span><i style="background:#38bdf8;"></i>${isEn ? 'Right Arrows: Handoff' : 'Sağ Oklar: Görev Geçişi'}</span>
          <span class="arch-legend-sep">·</span>
          <span>${isEn ? 'Click to inspect · Drag specialist onto specialist to toggle arrow' : 'Detay için tıkla · Uzmanı diğerine sürükleyip ok bağla'}</span>
        </div>`;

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
          const meta = advisorMetaById[memberId] || Object.values(advisorMetaById)[0];
          if (!meta) return;
          const advObj = meta.adv;
          const advThreads = Array.isArray(advObj.threads) ? advObj.threads : [];
          openDrawer(
            `👁 ${advObj.name || (isEn ? 'Advisor AI' : 'Danışman AI')}`,
            `${meta.shortModel} · ${effortLabel(meta.effort)} · ${isEn ? 'Outside Pipeline' : 'Sistem Dışı'}`,
            `
              <div class="arch-insp-section">
                <div class="arch-insp-label">${isEn ? 'MODEL & STATUS' : 'MODEL & DURUM'}</div>
                <div class="arch-insp-kv"><span>Model</span><strong>${esc(meta.shortModel)} (${esc(effortLabel(meta.effort))})</strong></div>
                <div class="arch-insp-kv"><span>Hesap</span><strong>${esc(meta.acc?.label || meta.accId || '—')}</strong></div>
                <div class="arch-insp-kv"><span>Durum</span><strong>${meta.running ? '⚡ Yanıtlıyor…' : '● Hazır (Sistem Dışı)'}</strong></div>
                <div class="arch-insp-kv"><span>Tüketim</span><strong>${fmtCompactTokens(meta.tokens)} · ${fmtCompactDuration(meta.sec)} · ${meta.threadCount} sohbet</strong></div>
              </div>
              <div class="arch-insp-section">
                <div class="arch-insp-label">${isEn ? 'CHATS IN THIS ADVISOR' : 'BU DANIŞMANIN SOHBETLERİ'} (${advThreads.length})</div>
                <div class="arch-access-row">
                  ${advThreads.map((th) => `<span class="arch-acc-chip">💬 ${esc(th.title)}${th.total_tokens ? ` · ${fmtCompactTokens(th.total_tokens)}` : ''}</span>`).join('') || '<span class="muted-sm">Sohbet 1</span>'}
                </div>
              </div>
              <div class="arch-insp-section">
                <div class="arch-insp-label">${isEn ? 'ACCESS SCOPE' : 'ERİŞİM KAPSAMI'}</div>
                <div class="arch-access-row">
                  <span class="arch-acc-chip">👁 Salt-Okunur İzleme</span>
                  <span class="arch-acc-chip is-violet">◈ 2. Beyin</span>
                  <span class="arch-acc-chip">📁 Proje &amp; Akış Özeti</span>
                </div>
              </div>
            `,
            `
              <button type="button" class="btn btn-secondary" id="_inspAdvEdit">⚙ Model Değiştir</button>
              <button type="button" class="btn btn-secondary" id="_inspAdvNewChat">+ Yeni Sohbet</button>
              <button type="button" class="btn btn-primary" id="_inspAdvOpen">Danışmanı Aç →</button>
            `
          );
          const activateThisAdv = async () => {
            $('observerPane')?.classList.remove('hidden');
            $('btnToggleObserver')?.classList.add('active');
            state.userToggledObserver = true;
            if (typeof selectObserverAdvisor === 'function' && advObj.id && advObj.id !== state.activeObserverAdvisorId) {
              await selectObserverAdvisor(advObj.id);
            }
          };
          if ($('_inspAdvEdit')) {
            $('_inspAdvEdit').onclick = async () => {
              closeDrawer();
              await activateThisAdv();
              setTimeout(() => openModelPicker('observer', $('observerPickerBtn') || $('observerPane')), 50);
            };
          }
          if ($('_inspAdvNewChat')) {
            $('_inspAdvNewChat').onclick = async () => {
              closeDrawer();
              await activateThisAdv();
              if (typeof createObserverThread === 'function') await createObserverThread();
            };
          }
          if ($('_inspAdvOpen')) {
            $('_inspAdvOpen').onclick = async () => {
              closeDrawer();
              await activateThisAdv();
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

      if ($('_archQuickPlanBtn')) $('_archQuickPlanBtn').onclick = () => $('btnPlanLocal')?.click();
      if ($('_archAiPlanBtn')) $('_archAiPlanBtn').onclick = () => $('btnPlanAI')?.click();
      if ($('_archAddSpecEmpty')) $('_archAddSpecEmpty').onclick = addDraftMember;
      if ($('_archAddAdvisorBtn')) {
        $('_archAddAdvisorBtn').onclick = async (ev) => {
          ev.stopPropagation();
          if (typeof createObserverAdvisor === 'function') {
            await createObserverAdvisor();
            $('observerPane')?.classList.remove('hidden');
            $('btnToggleObserver')?.classList.add('active');
          }
        };
      }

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

      // Drag-and-Drop on Specialist Cards: drag Specialist A onto Specialist B to toggle handoff arrow
      let draggedMemberId = '';
      stage.querySelectorAll('[data-arch-role="specialist"]').forEach((card) => {
        const mid = card.dataset.memberId || '';
        card.addEventListener('dragstart', (ev) => {
          draggedMemberId = mid;
          card.classList.add('is-drag-source');
          try {
            ev.dataTransfer.effectAllowed = 'link';
            ev.dataTransfer.setData('application/x-po-specialist', mid);
            ev.dataTransfer.setData('text/plain', mid);
          } catch (_e) { if (window.poDiag) window.poDiag('arch_canvas', _e); }
        });
        card.addEventListener('dragend', () => {
          draggedMemberId = '';
          stage.querySelectorAll('.is-drag-source, .is-drag-over').forEach((el) => {
            el.classList.remove('is-drag-source', 'is-drag-over');
          });
        });
        card.addEventListener('dragover', (ev) => {
          const src = draggedMemberId || ev.dataTransfer?.getData('application/x-po-specialist') || '';
          if (!src || src === mid) return;
          ev.preventDefault();
          try { ev.dataTransfer.dropEffect = 'link'; } catch (_e) { if (window.poDiag) window.poDiag('arch_canvas', _e); }
          card.classList.add('is-drag-over');
        });
        card.addEventListener('dragleave', () => {
          card.classList.remove('is-drag-over');
        });
        card.addEventListener('drop', (ev) => {
          ev.preventDefault();
          card.classList.remove('is-drag-over');
          const src = draggedMemberId || ev.dataTransfer?.getData('application/x-po-specialist') || ev.dataTransfer?.getData('text/plain') || '';
          if (src && src !== mid) {
            toggleSpecialistHandoff(src, mid);
          }
        });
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

    return {
      archFamilyHex,
      fmtCompactTokens,
      fmtCompactDuration,
      ensureArchLiveTicker,
      drawArchFlowWires,
      renderArchFlowGraph,
      toggleSpecialistHandoff,
    };
  }

  window.POArchCanvas = {
    create: createArchCanvas,
    archFamilyHex,
    fmtCompactTokens,
    fmtCompactDuration,
  };
})();

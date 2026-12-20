/* PolyOffice Studio — Screen 2/6 + Right Advisor: Live DAG Theater, Analytics & Observer Sidebar Module (v2.36.0)
 * Extracted cleanly from app.js for maintainability.
 */
(function () {
  'use strict';

  function createLiveObserverView(ctx) {
    const {
      $,
      accountById,
      api,
      applyJobStreamEvent,
      autoSizeObserverInput,
      confirmModal,
      curLang,
      currentTokenMode,
      esc,
      extractThoughtHeadline,
      fmtNum,
      fmtTime,
      formatNodeModelLabel,
      formatQaVerdictPill,
      formatRichText,
      isBrainEnabled,
      ops,
      renderExplorerArtifacts,
      renderHomeAnswer,
      renderLiveFocusBar,
      renderToolStepsTimeline,
      setView,
      state,
      stateLabel,
      statePillClass,
      stripToolCallProtocol,
      t,
      toast,
      tokenBreakdownForJob,
      updateRunningBadge,
      updateTopbarQuotaAndCounts,
    } = ctx;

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
      const obsBusy = Boolean(state.observerStreamingId);
      if ($('btnObserverSend')) $('btnObserverSend').classList.toggle('hidden', obsBusy);
      if ($('btnObserverStop')) {
        $('btnObserverStop').classList.toggle('hidden', !obsBusy);
        $('btnObserverStop').onclick = cancelActiveObserver;
      }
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
      autoSizeObserverInput();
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

    return {
      loadJobs,
      renderLiveJob,
      copyPlainText,
      renderTheaterOutput,
      loadAnalytics,
      loadObserverHistory,
      applyObserverDone,
      applyObserverError,
      reconcileActiveObserver,
      renderObserverMessages,
      sendObserverPrompt,
    };
  }

  window.PolyOfficeModules = window.PolyOfficeModules || {};
  window.PolyOfficeModules.createLiveObserverView = createLiveObserverView;
})();

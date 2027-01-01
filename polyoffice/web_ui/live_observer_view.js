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
      renderArchFlowGraph,
      renderExplorerArtifacts,
      renderHomeAnswer,
      renderLiveFocusBar,
      renderToolStepsTimeline,
      resumeJob,
      selectChat,
      setHiddenSelectValue,
      setView,
      state,
      stateLabel,
      statePillClass,
      stripToolCallProtocol,
      switchProjectFolder,
      syncModelPickerTrigger,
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

      const isPausedJob = !j.is_active && (Boolean(j.can_resume) || j.state === 'paused' || j.state === 'quota_paused' || j.state === 'uncertain');
      if ($('btnLivePause')) $('btnLivePause').classList.toggle('hidden', !j.is_active);
      $('btnLiveResume').classList.toggle('hidden', !isPausedJob);
      $('btnLiveStop').classList.toggle('hidden', !(j.is_active || j.state === 'paused' || j.state === 'quota_paused'));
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
    // SCREEN 6: ANALYTICS & HISTORY (Global / Per-Project / Time-Range / Modes)
    // =========================================================================
    let analyticsFiltersBound = false;

    function getAnalyticsFilters() {
      let scope = '__all__';
      let range = '7d';
      let mode = 'all';
      try {
        scope = localStorage.getItem('po_analytics_scope') || '__all__';
        range = localStorage.getItem('po_analytics_range') || '7d';
        mode = localStorage.getItem('po_analytics_mode') || 'all';
      } catch (_e) { if (window.poDiag) window.poDiag('live_observer_view', _e); }
      return { scope, range, mode };
    }

    function setAnalyticsFilters(patch) {
      const cur = getAnalyticsFilters();
      const next = { ...cur, ...patch };
      try {
        localStorage.setItem('po_analytics_scope', next.scope);
        localStorage.setItem('po_analytics_range', next.range);
        localStorage.setItem('po_analytics_mode', next.mode);
      } catch (_e) { if (window.poDiag) window.poDiag('live_observer_view', _e); }
      return next;
    }

    function bindAnalyticsFiltersOnce() {
      if (analyticsFiltersBound) return;
      analyticsFiltersBound = true;
      const scopeSel = $('analyticsScopeSelect');
      if (scopeSel) {
        scopeSel.onchange = () => {
          setAnalyticsFilters({ scope: scopeSel.value || '__all__' });
          loadAnalytics().catch(() => {});
        };
      }
      document.querySelectorAll('#analyticsRangeToggle .seg-btn').forEach((b) => {
        b.onclick = () => {
          setAnalyticsFilters({ range: b.dataset.arange || '7d' });
          loadAnalytics().catch(() => {});
        };
      });
      document.querySelectorAll('#analyticsModeToggle .seg-btn').forEach((b) => {
        b.onclick = () => {
          setAnalyticsFilters({ mode: b.dataset.amode || 'all' });
          loadAnalytics().catch(() => {});
        };
      });
    }

    async function loadAnalytics() {
      bindAnalyticsFiltersOnce();
      const isEn = curLang() === 'en';
      const isRemote = Boolean(state.remote?.client_is_remote);
      let { scope, range, mode } = getAnalyticsFilters();
      if (isRemote && (scope === '__all__' || !scope)) {
        scope = state.project || '';
      }
      const qScope = scope === '__all__' ? '__all__' : (scope || state.project || '__all__');
      const data = await api(
        `/api/analytics?project=${encodeURIComponent(qScope)}&range=${encodeURIComponent(range)}&mode=${encodeURIComponent(mode)}`
      );
      state.analytics = data;

      // Sync filter bar UI
      const scopeSel = $('analyticsScopeSelect');
      if (scopeSel) {
        const projs = Array.isArray(data.projects) ? data.projects : [];
        const allOpt = isRemote ? '' : `<option value="__all__">${isEn ? '🌐 Global (All Projects)' : '🌐 Global (Tüm Projeler)'}</option>`;
        scopeSel.innerHTML =
          allOpt +
          projs.map((p) => `<option value="${esc(p)}">${esc(p)}</option>`).join('');
        const targetVal = data.scope || qScope;
        if ([...scopeSel.options].some((o) => o.value === targetVal)) {
          scopeSel.value = targetVal;
        }
      }
      document.querySelectorAll('#analyticsRangeToggle .seg-btn').forEach((b) => {
        b.classList.toggle('active', b.dataset.arange === (data.range || range));
      });
      document.querySelectorAll('#analyticsModeToggle .seg-btn').forEach((b) => {
        b.classList.toggle('active', b.dataset.amode === (data.mode || mode));
      });

      const k = data.kpi || {};
      const fmtShortDur = (ms) => {
        const s = Math.round(Number(ms || 0) / 1000);
        if (s < 60) return `${s}s`;
        const m = Math.floor(s / 60);
        if (m < 60) return `${m}dk ${s % 60}s`;
        return `${Math.floor(m / 60)}sa ${m % 60}dk`;
      };
      const fmtK = (n) => {
        const v = Number(n || 0);
        if (v >= 1_000_000) return `${(v / 1_000_000).toFixed(2)}M`;
        if (v >= 1_000) return `${(v / 1_000).toFixed(1)}K`;
        return String(v);
      };

      $('analyticsKpiGrid').innerHTML = `
        <div class="kpi-card">
          <div class="kpi-card-label">${isEn ? 'Total Tokens' : 'Toplam Token'}</div>
          <div class="kpi-card-val">${fmtNum(k.total_tokens || 0)}</div>
          <div class="kpi-card-sub">Giriş ${fmtK(k.input_tokens)} · Çıkış ${fmtK(k.output_tokens)} · Önbellek %${k.cache_hit_pct || 0}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-card-label">${isEn ? 'Requests & Turns' : 'Toplam Çağrı'}</div>
          <div class="kpi-card-val">${fmtNum(k.total_calls || 0)}</div>
          <div class="kpi-card-sub">Sohbet ${k.chat_turns || 0} · Agent ${k.agent_turns || 0} · Ekip ${k.team_node_calls || 0} · Danışman ${k.observer_turns || 0}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-card-label">${isEn ? 'Team Jobs' : 'Ekip Görevleri'}</div>
          <div class="kpi-card-val" style="color:var(--accent-emerald);">${fmtNum(k.completed_jobs || 0)} / ${fmtNum(k.total_jobs || 0)}</div>
          <div class="kpi-card-sub">Başarı oranı %${k.success_rate_pct || 0} · ${k.active_days || 0} aktif gün</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-card-label">${isEn ? 'Active AI Time' : 'Toplam AI Süresi'}</div>
          <div class="kpi-card-val" style="color:var(--accent-sky);">${fmtShortDur(k.total_duration_ms)}</div>
          <div class="kpi-card-sub">Ort. yanıt ${fmtShortDur(k.avg_duration_ms)} · ${fmtNum(k.total_artifacts || 0)} dosya</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-card-label">${isEn ? 'API Cost & Savings' : 'API Maliyeti & Tasarruf'}</div>
          <div class="kpi-card-val">$${Number(k.total_usd || 0).toFixed(4)}</div>
          <div class="kpi-card-sub" style="color:var(--accent-emerald);">Abonelikle tahmini ~$${Number(k.estimated_saved_usd || 0).toFixed(2)} tasarruf</div>
        </div>
      `;

      // Daily bar chart
      const series = Array.isArray(data.daily_series) ? data.daily_series : [];
      const chartEl = $('analyticsDailyChart');
      if (chartEl) {
        const maxDayTok = Math.max(1, ...series.map((d) => d.tokens || 0));
        const totalSeriesTok = series.reduce((a, d) => a + (d.tokens || 0), 0);
        if ($('analyticsTrendMeta')) {
          $('analyticsTrendMeta').textContent = `${series.length} gün · ${fmtNum(totalSeriesTok)} tok`;
        }
        if (!series.length || totalSeriesTok === 0) {
          chartEl.innerHTML = `<div class="empty-inline">${isEn ? 'No activity recorded in this range.' : 'Seçilen aralıkta kayıtlı aktivite yok.'}</div>`;
        } else {
          chartEl.innerHTML = `<div class="adc-bars">${series
            .map((d) => {
              const hPct = d.tokens > 0 ? Math.max(6, Math.round((d.tokens / maxDayTok) * 100)) : 2;
              return `
                <div class="adc-col" title="${esc(`${d.date}: ${fmtNum(d.tokens)} tok · ${d.calls} çağrı · ${d.jobs} ekip görevi`)}">
                  <div class="adc-val">${d.tokens > 0 ? esc(fmtK(d.tokens)) : ''}</div>
                  <div class="adc-track"><div class="adc-fill ${d.tokens > 0 ? '' : 'is-zero'}" style="height:${hPct}%;"></div></div>
                  <div class="adc-lbl">${esc(d.label)}</div>
                </div>`;
            })
            .join('')}</div>`;
        }
      }

      const renderBreakdown = (el, rows, emptyMsg) => {
        if (!el) return;
        if (!rows || !rows.length) {
          el.innerHTML = `<div class="empty-inline">${esc(emptyMsg || (isEn ? 'No usage data yet.' : 'Henüz kayıtlı kullanım verisi yok.'))}</div>`;
          return;
        }
        const maxTok = Math.max(1, ...rows.map((r) => r.total_tokens || 1));
        el.innerHTML = rows
          .slice(0, 10)
          .map(
            (r) => `
            <div class="breakdown-row">
              <div class="breakdown-top">
                <span class="mono" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${esc(r.label)}">${esc(r.label)}</span>
                <span class="muted-sm">${fmtNum(r.total_tokens)} tok · ${r.calls} çağrı${r.jobs ? ` · ${r.jobs} ekip` : ''}</span>
              </div>
              <div class="breakdown-bar"><span style="width:${Math.max(3, Math.round((r.total_tokens / maxTok) * 100))}%"></span></div>
            </div>`
          )
          .join('');
      };

      renderBreakdown($('analyticsByProject'), data.by_project || []);
      renderBreakdown($('analyticsByMode'), data.by_mode || []);
      renderBreakdown($('analyticsByModel'), data.by_model || []);
      renderBreakdown($('analyticsByAccount'), data.by_account || []);
      renderBreakdown($('analyticsByAgent'), data.by_agent || [], isEn ? 'No team agent usage yet.' : 'Bu aralıkta ekip uzmanı kullanımı yok.');

      // Top chats list (clickable to jump right into chat)
      const topChatsEl = $('analyticsTopChats');
      const topChats = Array.isArray(data.top_chats) ? data.top_chats : [];
      if (topChatsEl) {
        if (!topChats.length) {
          topChatsEl.innerHTML = `<div class="empty-inline">${isEn ? 'No chat usage in this range.' : 'Bu aralıkta sohbet kullanımı yok.'}</div>`;
        } else {
          const maxC = Math.max(1, ...topChats.map((c) => c.total_tokens || 1));
          topChatsEl.innerHTML = topChats
            .slice(0, 8)
            .map(
              (c) => `
              <div class="breakdown-row breakdown-clickable" data-ac-chat="${esc(c.chat_id)}" data-ac-proj="${esc(c.project)}">
                <div class="breakdown-top">
                  <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-weight:500;" title="${esc(c.title)}">${esc(c.title)} <span class="muted-sm">· ${esc(c.project)}</span></span>
                  <span class="muted-sm mono">${fmtNum(c.total_tokens)} tok · ${c.calls}</span>
                </div>
                <div class="breakdown-bar"><span style="width:${Math.max(4, Math.round((c.total_tokens / maxC) * 100))}%"></span></div>
              </div>`
            )
            .join('');
          topChatsEl.querySelectorAll('[data-ac-chat]').forEach((row) => {
            row.onclick = async () => {
              const targetProj = row.dataset.acProj || state.project;
              const targetCid = row.dataset.acChat;
              setView('home');
              if (targetProj && targetProj !== state.project && typeof switchProjectFolder === 'function') {
                await switchProjectFolder(targetProj);
              }
              if (targetCid && typeof selectChat === 'function') {
                await selectChat(targetCid);
              }
            };
          });
        }
      }

      const jobs = data.jobs || [];
      $('analyticsJobsTable').innerHTML = jobs.length
        ? `<table class="data-table">
             <thead><tr><th>Proje</th><th>Hedef</th><th>Durum</th><th>Düğüm</th><th>Dosya</th><th>Token</th><th>Tarih</th><th></th></tr></thead>
             <tbody>
               ${jobs
                 .map(
                   (j) => `
                   <tr data-jid="${esc(j.id)}" data-jproj="${esc(j.project || '')}">
                     <td class="mono">${esc(j.project || '—')}</td>
                     <td style="color:var(--text-primary);">${esc((j.goal || '').slice(0, 68))}</td>
                     <td><span class="pill ${statePillClass(j.state)}">${esc(stateLabel(j.state))}</span></td>
                     <td>${j.completed_nodes}/${j.node_count}</td>
                     <td>${j.artifact_count}</td>
                     <td class="mono">${fmtNum(j.total_tokens)}</td>
                     <td>${fmtTime(j.created_at)}</td>
                     <td>${j.can_resume ? `<button type="button" class="btn btn-sm btn-emerald" data-an-resume="${esc(j.id)}">▶ Devam Et</button>` : ''}</td>
                   </tr>`
                 )
                 .join('')}
             </tbody>
           </table>`
        : '<div class="empty-inline">Bu aralıkta henüz ekip görev geçmişi yok.</div>';

      document.querySelectorAll('#analyticsJobsTable [data-an-resume]').forEach((btn) => {
        btn.onclick = async (e) => {
          e.stopPropagation();
          const jid = btn.dataset.anResume;
          if (!jid) return;
          if (typeof resumeJob === 'function') {
            await resumeJob(jid);
            setView('live');
          }
        };
      });
      document.querySelectorAll('#analyticsJobsTable tbody tr').forEach((tr) => {
        tr.onclick = () => {
          state.currentJobId = tr.dataset.jid;
          setView('live');
        };
      });
    }

    // =========================================================================
    // RIGHT OBSERVER (DANIŞMAN) SIDEBAR — PERSISTENT MULTI-TAB THREADS
    // =========================================================================
    function getObsStream(tid = state.activeObserverThreadId) {
      if (!tid) return null;
      state.observerStreams ||= {};
      return state.observerStreams[tid] || null;
    }

    function syncActiveObsMirror() {
      const tid = state.activeObserverThreadId || '';
      const st = getObsStream(tid);
      state.observerStreamingId = st?.askId || null;
      state.observerStreamingText = st?.text || '';
      state.observerStartedAt = st?.startedAt || 0;
    }

    function applyObserverThreadModel(threadObj) {
      if (!threadObj) return;
      const sel = $('observerModelSelect');
      let savedModel = String(threadObj.model_choice || '').trim();
      if (!savedModel) {
        try { savedModel = localStorage.getItem('po_observer_model') || ''; } catch (_e) { if (window.poDiag) window.poDiag('live_observer_view', _e); }
      }
      if (sel && savedModel && [...sel.options].some((o) => o.value === savedModel)) {
        if (typeof setHiddenSelectValue === 'function') setHiddenSelectValue(sel, savedModel);
        else sel.value = savedModel;
        if (typeof syncModelPickerTrigger === 'function') syncModelPickerTrigger('observer');
      }
      if ($('chkObserverFiles')) {
        $('chkObserverFiles').checked = threadObj.include_files !== false;
      }
    }

    let obsScrollBound = false;

    function syncObsTabsScrollArrows() {
      const listEl = $('observerTabsList');
      const leftBtn = $('btnObsTabsLeft');
      const rightBtn = $('btnObsTabsRight');
      if (!listEl || !leftBtn || !rightBtn) return;
      const canLeft = listEl.scrollLeft > 2;
      const canRight = listEl.scrollLeft + listEl.clientWidth < listEl.scrollWidth - 2;
      leftBtn.classList.toggle('hidden', !canLeft);
      rightBtn.classList.toggle('hidden', !canRight);
    }

    function bindObsTabsScrollOnce() {
      if (obsScrollBound) return;
      const listEl = $('observerTabsList');
      if (!listEl) return;
      obsScrollBound = true;
      listEl.addEventListener('scroll', syncObsTabsScrollArrows, { passive: true });
      listEl.addEventListener('wheel', (e) => {
        if (Math.abs(e.deltaY) > Math.abs(e.deltaX)) {
          listEl.scrollLeft += e.deltaY;
          e.preventDefault();
          syncObsTabsScrollArrows();
        }
      }, { passive: false });
      if ($('btnObsTabsLeft')) {
        $('btnObsTabsLeft').onclick = () => {
          listEl.scrollBy({ left: -140, behavior: 'smooth' });
          setTimeout(syncObsTabsScrollArrows, 180);
        };
      }
      if ($('btnObsTabsRight')) {
        $('btnObsTabsRight').onclick = () => {
          listEl.scrollBy({ left: 140, behavior: 'smooth' });
          setTimeout(syncObsTabsScrollArrows, 180);
        };
      }
      window.addEventListener('resize', syncObsTabsScrollArrows);
      if (typeof ResizeObserver !== 'undefined') {
        try {
          new ResizeObserver(syncObsTabsScrollArrows).observe(listEl);
        } catch (_e) { if (window.poDiag) window.poDiag('live_observer_view', _e); }
      }
    }

    function renderObserverInnerChats() {
      const sel = $('observerChatSelect');
      const delBtn = $('btnDeleteObserverChat');
      if (!sel) return;
      const threads = Array.isArray(state.observerThreads) ? state.observerThreads : [];
      const activeTid = state.activeObserverThreadId || threads[0]?.id || '';
      const fmtTokShort = (n) => (n >= 1000 ? `${Math.round(n / 1000)}K` : n > 0 ? String(n) : '');
      sel.innerHTML = threads
        .map((th) => {
          const tokLbl = fmtTokShort(Number(th.total_tokens || 0));
          const streaming = Boolean(getObsStream(th.id));
          const lbl = `${streaming ? '● ' : ''}${th.title}${tokLbl ? ` (${tokLbl} tok)` : ''}`;
          return `<option value="${esc(th.id)}" ${th.id === activeTid ? 'selected' : ''}>${esc(lbl)}</option>`;
        })
        .join('');
      sel.onchange = () => {
        const nextTid = sel.value;
        if (nextTid && nextTid !== state.activeObserverThreadId) {
          selectObserverThread(nextTid).catch(() => {});
        }
      };
      if (delBtn) {
        delBtn.classList.toggle('hidden', threads.length <= 1);
        delBtn.onclick = () => {
          if (state.activeObserverThreadId && threads.length > 1) {
            deleteObserverThread(state.activeObserverThreadId).catch(() => {});
          }
        };
      }
    }

    function renderObserverTabs() {
      bindObsTabsScrollOnce();
      bindObserverDropAndPasteOnce();
      const listEl = $('observerTabsList');
      if (!listEl) return;
      const advisors = Array.isArray(state.observerAdvisors) ? state.observerAdvisors : [];
      const activeAid = state.activeObserverAdvisorId || advisors[0]?.id || '';
      const fmtTokShort = (n) => (n >= 1000 ? `${Math.round(n / 1000)}K` : n > 0 ? String(n) : '');
      listEl.innerHTML = advisors
        .map((adv) => {
          const isAct = adv.id === activeAid;
          const advThreadIds = new Set((adv.threads || []).map((t) => t.id));
          const isStreaming = Object.keys(state.observerStreams || {}).some((tid) => advThreadIds.has(tid));
          const tok = Number(adv.total_tokens || 0);
          const tokLbl = fmtTokShort(tok);
          const ctxCls = tok >= 120000 ? 'ctx-hot' : tok >= 60000 ? 'ctx-warm' : '';
          const modShort = String(adv.model_choice || '').split('::')[1] || '';
          return `
            <div class="obs-tab-chip ${isAct ? 'active' : ''}" role="tab" aria-selected="${isAct ? 'true' : 'false'}" data-obs-adv="${esc(adv.id)}" title="${esc(`${adv.name}${modShort ? ` · ${modShort}` : ''}${tok ? ` · ${fmtNum(tok)} tok` : ''}`)}">
              ${isStreaming ? '<span class="obs-tab-live-dot"></span>' : ''}
              <span class="obs-tab-title">${esc(adv.name)}</span>
              ${tokLbl ? `<span class="obs-tab-tok ${ctxCls}">${esc(tokLbl)}</span>` : ''}
              ${advisors.length > 1 ? `<button type="button" class="obs-tab-close" data-obs-adv-close="${esc(adv.id)}" title="Danışmanı sil" aria-label="Danışmanı sil">×</button>` : ''}
            </div>`;
        })
        .join('');

      listEl.querySelectorAll('[data-obs-adv]').forEach((el) => {
        el.onclick = () => {
          const aid = el.dataset.obsAdv;
          if (aid && aid !== state.activeObserverAdvisorId) {
            selectObserverAdvisor(aid).catch(() => {});
          }
        };
      });
      listEl.querySelectorAll('[data-obs-adv-close]').forEach((btn) => {
        btn.onclick = (e) => {
          e.stopPropagation();
          deleteObserverAdvisor(btn.dataset.obsAdvClose).catch(() => {});
        };
      });
      const actEl = listEl.querySelector('.obs-tab-chip.active');
      if (actEl && typeof actEl.scrollIntoView === 'function') {
        try { actEl.scrollIntoView({ block: 'nearest', inline: 'nearest' }); } catch (_e) { if (window.poDiag) window.poDiag('live_observer_view', _e); }
      }
      renderObserverInnerChats();
      requestAnimationFrame(syncObsTabsScrollArrows);
    }

    let obsLoadSeq = 0;

    function resolveObserverRootProject(projName) {
      let cur = String(projName || '').trim();
      if (!cur) return '';
      const parents = state.projectParents || {};
      const seen = new Set([cur]);
      while (parents[cur]) {
        const nxt = String(parents[cur] || '').trim();
        if (!nxt || seen.has(nxt)) break;
        seen.add(nxt);
        cur = nxt;
      }
      return cur;
    }

    function syncObserverScopeBadge(scopeProj) {
      const el = $('observerScopeBadge');
      if (!el) return;
      const p = String(scopeProj || resolveObserverRootProject(state.project) || '').trim();
      if (p) {
        el.textContent = p;
        el.title = `Salt Okunur Danışman · ${p} klasörüne özgü`;
      }
    }

    async function loadObserverHistory(requestedThreadId = null, requestedAdvisorId = null) {
      if (!state.project) return;
      const seq = ++obsLoadSeq;
      const rootProj = resolveObserverRootProject(state.project);
      syncObserverScopeBadge(rootProj);
      let aid = requestedAdvisorId;
      let tid = requestedThreadId;
      if (!aid && !tid) {
        try {
          aid = localStorage.getItem(`po_obs_adv::${rootProj}`) || '';
          tid = localStorage.getItem(`po_obs_tab::${rootProj}`) || '';
        } catch (_e) { if (window.poDiag) window.poDiag('live_observer_view', _e); }
      }
      const qp = [];
      if (aid) qp.push(`advisor_id=${encodeURIComponent(aid)}`);
      if (tid) qp.push(`thread_id=${encodeURIComponent(tid)}`);
      const q = qp.length ? `&${qp.join('&')}` : '';
      const res = await api(`/api/observer?project=${encodeURIComponent(rootProj)}${q}`);
      if (seq !== obsLoadSeq) return;
      const effProj = String(res.observer_project || res.project || rootProj);
      syncObserverScopeBadge(effProj);
      state.observerAdvisors = Array.isArray(res.advisors) ? res.advisors : [];
      state.activeObserverAdvisorId = res.active_advisor_id || state.observerAdvisors[0]?.id || '';
      state.observerThreads = Array.isArray(res.threads) ? res.threads : [];
      state.activeObserverThreadId = res.active_thread_id || state.observerThreads[0]?.id || '';
      state.observerMessagesByThread ||= {};
      if (state.activeObserverAdvisorId) {
        try { localStorage.setItem(`po_obs_adv::${effProj}`, state.activeObserverAdvisorId); } catch (_e) { if (window.poDiag) window.poDiag('live_observer_view', _e); }
      }
      if (state.activeObserverThreadId) {
        state.observerMessagesByThread[state.activeObserverThreadId] = res.messages || [];
        try { localStorage.setItem(`po_obs_tab::${effProj}`, state.activeObserverThreadId); } catch (_e) { if (window.poDiag) window.poDiag('live_observer_view', _e); }
      }
      state.observerMessages = res.messages || [];
      const activeAdv = state.observerAdvisors.find((x) => x.id === state.activeObserverAdvisorId);
      const activeTh = state.observerThreads.find((x) => x.id === state.activeObserverThreadId);
      applyObserverThreadModel(activeAdv?.model_choice ? activeAdv : activeTh);
      syncActiveObsMirror();
      renderObserverTabs();
      renderObserverMessages();
      if (state.officeSubTab === 'team' && typeof renderArchFlowGraph === 'function') renderArchFlowGraph();
    }

    async function selectObserverAdvisor(advisorId) {
      if (!advisorId || !state.project) return;
      state.activeObserverAdvisorId = advisorId;
      try { localStorage.setItem(`po_obs_adv::${state.project}`, advisorId); } catch (_e) { if (window.poDiag) window.poDiag('live_observer_view', _e); }
      const adv = (state.observerAdvisors || []).find((x) => x.id === advisorId);
      applyObserverThreadModel(adv);
      await loadObserverHistory(null, advisorId);
    }

    async function createObserverAdvisor() {
      if (!state.project) return;
      const curModel = $('observerModelSelect')?.value || '';
      const curFiles = $('chkObserverFiles') ? $('chkObserverFiles').checked : true;
      const res = await api('/api/observer/advisors', {
        method: 'POST',
        body: {
          project: state.project,
          model_choice: curModel,
          include_files: curFiles,
        },
      });
      state.observerAdvisors = res.advisors || [];
      state.activeObserverAdvisorId = res.active_advisor_id || res.advisor?.id || '';
      state.observerThreads = res.threads || [];
      state.activeObserverThreadId = res.active_thread_id || state.observerThreads[0]?.id || '';
      state.observerMessages = res.messages || [];
      if (state.activeObserverAdvisorId) {
        try { localStorage.setItem(`po_obs_adv::${state.project}`, state.activeObserverAdvisorId); } catch (_e) { if (window.poDiag) window.poDiag('live_observer_view', _e); }
      }
      if (state.activeObserverThreadId) {
        try { localStorage.setItem(`po_obs_tab::${state.project}`, state.activeObserverThreadId); } catch (_e) { if (window.poDiag) window.poDiag('live_observer_view', _e); }
      }
      syncActiveObsMirror();
      renderObserverTabs();
      renderObserverMessages();
      if (state.officeSubTab === 'team' && typeof renderArchFlowGraph === 'function') renderArchFlowGraph();
      if ($('observerInput')) $('observerInput').focus();
    }

    async function deleteObserverAdvisor(advisorId) {
      if (!advisorId || !state.project) return;
      const res = await api(`/api/observer/advisors/${encodeURIComponent(advisorId)}/delete`, {
        method: 'POST',
        body: { project: state.project },
      });
      state.observerAdvisors = res.advisors || [];
      state.activeObserverAdvisorId = res.active_advisor_id || state.observerAdvisors[0]?.id || '';
      state.observerThreads = res.threads || [];
      state.activeObserverThreadId = res.active_thread_id || state.observerThreads[0]?.id || '';
      state.observerMessages = res.messages || [];
      if (state.activeObserverAdvisorId) {
        try { localStorage.setItem(`po_obs_adv::${state.project}`, state.activeObserverAdvisorId); } catch (_e) { if (window.poDiag) window.poDiag('live_observer_view', _e); }
      }
      const activeAdv = state.observerAdvisors.find((x) => x.id === state.activeObserverAdvisorId);
      applyObserverThreadModel(activeAdv);
      syncActiveObsMirror();
      renderObserverTabs();
      renderObserverMessages();
      if (state.officeSubTab === 'team' && typeof renderArchFlowGraph === 'function') renderArchFlowGraph();
    }

    async function selectObserverThread(threadId) {
      if (!threadId || !state.project) return;
      state.activeObserverThreadId = threadId;
      try { localStorage.setItem(`po_obs_tab::${state.project}`, threadId); } catch (_e) { if (window.poDiag) window.poDiag('live_observer_view', _e); }
      await loadObserverHistory(threadId, state.activeObserverAdvisorId || null);
    }

    async function createObserverThread() {
      if (!state.project) return;
      const curModel = $('observerModelSelect')?.value || '';
      const curFiles = $('chkObserverFiles') ? $('chkObserverFiles').checked : true;
      const res = await api('/api/observer/threads', {
        method: 'POST',
        body: {
          project: state.project,
          advisor_id: state.activeObserverAdvisorId || undefined,
          model_choice: curModel,
          include_files: curFiles,
        },
      });
      if (Array.isArray(res.advisors)) state.observerAdvisors = res.advisors;
      if (res.active_advisor_id) state.activeObserverAdvisorId = res.active_advisor_id;
      state.observerThreads = res.threads || [];
      state.activeObserverThreadId = res.active_thread_id || res.thread?.id || '';
      state.observerMessages = [];
      state.observerMessagesByThread ||= {};
      if (state.activeObserverThreadId) {
        state.observerMessagesByThread[state.activeObserverThreadId] = [];
        try { localStorage.setItem(`po_obs_tab::${state.project}`, state.activeObserverThreadId); } catch (_e) { if (window.poDiag) window.poDiag('live_observer_view', _e); }
      }
      syncActiveObsMirror();
      renderObserverTabs();
      renderObserverMessages();
      if (state.officeSubTab === 'team' && typeof renderArchFlowGraph === 'function') renderArchFlowGraph();
      if ($('observerInput')) $('observerInput').focus();
    }

    async function deleteObserverThread(threadId) {
      if (!threadId || !state.project) return;
      const res = await api(`/api/observer/threads/${encodeURIComponent(threadId)}/delete`, {
        method: 'POST',
        body: { project: state.project, advisor_id: state.activeObserverAdvisorId || undefined },
      });
      if (state.observerStreams) delete state.observerStreams[threadId];
      if (state.observerMessagesByThread) delete state.observerMessagesByThread[threadId];
      if (Array.isArray(res.advisors)) state.observerAdvisors = res.advisors;
      if (res.active_advisor_id) state.activeObserverAdvisorId = res.active_advisor_id;
      state.observerThreads = res.threads || [];
      state.activeObserverThreadId = res.active_thread_id || state.observerThreads[0]?.id || '';
      state.observerMessages = res.messages || [];
      if (state.activeObserverThreadId) {
        try { localStorage.setItem(`po_obs_tab::${state.project}`, state.activeObserverThreadId); } catch (_e) { if (window.poDiag) window.poDiag('live_observer_view', _e); }
      }
      syncActiveObsMirror();
      renderObserverTabs();
      renderObserverMessages();
      if (state.officeSubTab === 'team' && typeof renderArchFlowGraph === 'function') renderArchFlowGraph();
    }

    async function persistActiveObserverPrefs() {
      const aid = state.activeObserverAdvisorId;
      const tid = state.activeObserverThreadId;
      const mc = $('observerModelSelect')?.value || '';
      const inc = $('chkObserverFiles') ? $('chkObserverFiles').checked : true;
      try {
        if (mc) localStorage.setItem('po_observer_model', mc);
        localStorage.setItem('po_observer_files', inc ? '1' : '0');
      } catch (_e) { if (window.poDiag) window.poDiag('live_observer_view', _e); }
      const adv = (state.observerAdvisors || []).find((x) => x.id === aid);
      if (adv) {
        adv.model_choice = mc;
        adv.include_files = inc;
      }
      const th = (state.observerThreads || []).find((x) => x.id === tid);
      if (th) {
        th.model_choice = mc;
        th.include_files = inc;
      }
      if (state.officeSubTab === 'team' && typeof renderArchFlowGraph === 'function') renderArchFlowGraph();
      if (!state.project) return;
      try {
        if (tid) {
          const res = await api(`/api/observer/threads/${encodeURIComponent(tid)}/update`, {
            method: 'POST',
            body: { project: state.project, model_choice: mc, include_files: inc },
          });
          if (Array.isArray(res?.advisors)) state.observerAdvisors = res.advisors;
        } else if (aid) {
          const res = await api(`/api/observer/advisors/${encodeURIComponent(aid)}/update`, {
            method: 'POST',
            body: { project: state.project, model_choice: mc, include_files: inc },
          });
          if (Array.isArray(res?.advisors)) state.observerAdvisors = res.advisors;
        }
      } catch (_e) { if (window.poDiag) window.poDiag('live_observer_view', _e); }
      renderObserverTabs();
    }

    function stopObserverTimer() {
      if (state.observerTimer) {
        clearInterval(state.observerTimer);
        state.observerTimer = null;
      }
    }

    function hasAnyActiveObserverStream() {
      return Object.keys(state.observerStreams || {}).length > 0;
    }

    function handleObserverDelta(d) {
      if (!d) return;
      if (d.project && d.project !== state.project) return;
      const tid = String(d.thread_id || state.activeObserverThreadId || '');
      const st = getObsStream(tid);
      if (!st) return;
      if (d.ask_id && st.askId === 'pending') st.askId = d.ask_id;
      if (d.ask_id && st.askId && d.ask_id !== st.askId) return;
      if (d.kind === 'attempt_reset') {
        st.text = '';
      } else if (d.kind === 'text_delta' && d.text) {
        st.text += d.text;
      } else {
        return;
      }
      if (tid === state.activeObserverThreadId) {
        syncActiveObsMirror();
        renderObserverMessages();
      }
    }

    function applyObserverDone(d) {
      if (!d) return;
      if (d.project && d.project !== state.project) return;
      const tid = String(d.thread_id || state.activeObserverThreadId || '');
      const aid = String(d.ask_id || d.message?.id || '');
      ops.handleEvent({
        kind: 'observer',
        phase: 'done',
        serverId: aid,
        clientRequestId: d.client_request_id,
      });
      if (state.observerStreams && tid) delete state.observerStreams[tid];
      if (!hasAnyActiveObserverStream()) stopObserverTimer();
      if (Array.isArray(d.advisors)) {
        state.observerAdvisors = d.advisors;
      }
      if (Array.isArray(d.threads) && (!d.advisor_id || d.advisor_id === state.activeObserverAdvisorId)) {
        state.observerThreads = d.threads;
      }
      state.observerMessagesByThread ||= {};
      if (tid && d.message) {
        const list = (state.observerMessagesByThread[tid] ||= tid === state.activeObserverThreadId ? state.observerMessages : []);
        if (!list.some((m) => m.id === d.message.id)) {
          list.push(d.message);
        }
        if (tid === state.activeObserverThreadId) {
          state.observerMessages = list;
        }
      }
      syncActiveObsMirror();
      renderObserverTabs();
      renderObserverMessages();
    }

    function applyObserverError(d) {
      if (!d) return;
      if (d.project && d.project !== state.project) return;
      const tid = String(d.thread_id || state.activeObserverThreadId || '');
      const aid = String(d.ask_id || '');
      ops.handleEvent({
        kind: 'observer',
        phase: d.cancelled ? 'cancelled' : 'error',
        serverId: aid,
        clientRequestId: d.client_request_id,
      });
      if (state.observerStreams && tid) delete state.observerStreams[tid];
      if (!hasAnyActiveObserverStream()) stopObserverTimer();
      syncActiveObsMirror();
      renderObserverTabs();
      toast(d.cancelled ? 'Danışman yanıtı iptal edildi.' : `Danışman hatası: ${d.error || 'Bilinmeyen hata'}`, d.cancelled ? 'warn' : 'err', 5000);
      renderObserverMessages();
    }

    async function reconcileActiveObserver(askId) {
      if (!askId || askId === 'pending') return;
      const st = await api(`/api/observer/${encodeURIComponent(askId)}`);
      const cid = st.client_request_id || ops.active('observer')?.reqId || '';
      const tid = st.thread_id || state.activeObserverThreadId || '';
      if (st.status === 'done' && st.message) {
        applyObserverDone({ ask_id: askId, client_request_id: cid, project: st.project || state.project, thread_id: tid, message: st.message });
      } else if (st.status === 'error' || st.status === 'cancelled') {
        applyObserverError({
          ask_id: askId,
          client_request_id: cid,
          project: st.project || state.project,
          thread_id: tid,
          error: st.error || 'Danışman isteği tamamlanamadı.',
          cancelled: st.status === 'cancelled' || Boolean(st.cancelled),
        });
      } else if (st.status === 'unknown' && getObsStream(tid)?.askId === askId) {
        applyObserverError({ ask_id: askId, client_request_id: cid, project: state.project, thread_id: tid, error: 'Danışman isteği sunucuda bulunamadı.' });
      }
    }

    function startObserverTimer() {
      stopObserverTimer();
      let ticks = 0;
      state.observerTimer = setInterval(() => {
        ticks += 1;
        if (!hasAnyActiveObserverStream()) {
          stopObserverTimer();
          return;
        }
        const curSt = getObsStream(state.activeObserverThreadId);
        if (curSt) {
          const secs = Math.max(0, Math.floor((Date.now() - (curSt.startedAt || Date.now())) / 1000));
          const el = $('obsLiveElapsed');
          if (el) el.textContent = `${curLang() === 'en' ? 'Answering…' : 'Yanıtlıyor…'} ${secs}s`;
        }
        if (ticks % 5 === 0) {
          for (const st of Object.values(state.observerStreams || {})) {
            if (st.askId && st.askId !== 'pending') {
              reconcileActiveObserver(st.askId).catch(() => {});
            }
          }
        }
      }, 1000);
    }

    async function cancelActiveObserver() {
      const tid = state.activeObserverThreadId || '';
      const st = getObsStream(tid);
      const cancelledOp = ops.cancelActive('observer');
      const aid = st?.askId || cancelledOp?.serverId || state.observerStreamingId;
      if (aid && aid !== 'pending') {
        try {
          await api(`/api/observer/${encodeURIComponent(aid)}/cancel`, { method: 'POST', body: {} });
        } catch (_e) { if (window.poDiag) window.poDiag('live_observer_view', _e); }
      }
      if (state.observerStreams && tid) delete state.observerStreams[tid];
      if (!hasAnyActiveObserverStream()) stopObserverTimer();
      syncActiveObsMirror();
      renderObserverTabs();
      renderObserverMessages();
      toast('Danışman yanıtı iptal edildi.', 'warn', 2800);
    }

    function renderObserverMessages() {
      const box = $('observerMessages');
      if (!box) return;
      const curSt = getObsStream(state.activeObserverThreadId);
      const obsBusy = Boolean(curSt);
      if ($('btnObserverSend')) $('btnObserverSend').classList.toggle('hidden', obsBusy);
      if ($('btnObserverStop')) {
        $('btnObserverStop').classList.toggle('hidden', !obsBusy);
        $('btnObserverStop').onclick = cancelActiveObserver;
      }
      if (!state.observerMessages.length && !obsBusy) {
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
      if (curSt) {
        const secs = Math.max(0, Math.floor((Date.now() - (curSt.startedAt || Date.now())) / 1000));
        html += `
          <div class="obs-msg assistant">
            <div class="obs-live-head">
              <span class="obs-live-status"><span class="home-answer-dot running"></span><span id="obsLiveElapsed">${curLang() === 'en' ? 'Answering…' : 'Yanıtlıyor…'} ${secs}s</span></span>
              <button type="button" id="btnCancelObserver" class="obs-cancel-btn">■ ${curLang() === 'en' ? 'Cancel' : 'İptal'}</button>
            </div>
            <div class="obs-msg-body">${formatRichText(curSt.text || '…')}</div>
          </div>`;
      }
      const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 90;
      box.innerHTML = html;
      if (window.POPromptCanvas) {
        window.POPromptCanvas.wire(box, { toast, goalInput: $('observerInput') || $('goalInput'), curLang });
      }
      if ($('btnCancelObserver')) {
        $('btnCancelObserver').onclick = cancelActiveObserver;
      }
      if (nearBottom || !obsBusy) {
        box.scrollTop = box.scrollHeight;
      }
    }

    // =========================================================================
    // OBSERVER ATTACHMENTS: ZONE-AWARE DRAG & DROP + CTRL+V PASTE (NO EXTRA BUTTONS)
    // =========================================================================
    let obsDropPasteBound = false;

    function renderObserverPendingAttachments() {
      const strip = $('observerPendingAttachments');
      if (!strip) return;
      const list = Array.isArray(state.observerPendingAttachments) ? state.observerPendingAttachments : [];
      if (!list.length) {
        strip.classList.add('hidden');
        strip.innerHTML = '';
        return;
      }
      strip.classList.remove('hidden');
      strip.innerHTML = list
        .map((att) => {
          const isImg = att.kind === 'image' && att.url;
          const sz = att.size >= 1024 * 1024 ? `${(att.size / (1024 * 1024)).toFixed(1)} MB` : `${Math.max(1, Math.round((att.size || 0) / 1024))} KB`;
          const thumb = isImg
            ? `<img class="att-thumb" src="${esc(att.url)}" alt="${esc(att.name)}" />`
            : `<span class="att-kind-ic">${att.kind === 'audio' ? '🎵' : att.kind === 'video' ? '🎬' : att.kind === 'pdf' ? '📕' : '📄'}</span>`;
          return `
            <div class="att-chip" data-obs-att-id="${esc(att.id)}" title="${esc(att.name)} (${sz})">
              ${thumb}
              <span class="att-chip-name">${esc(att.name)}</span>
              <button type="button" class="att-chip-del" data-obs-att-del="${esc(att.id)}" title="Kaldır" aria-label="Kaldır">×</button>
            </div>`;
        })
        .join('');
      strip.querySelectorAll('[data-obs-att-del]').forEach((btn) => {
        btn.onclick = (e) => {
          e.stopPropagation();
          const rid = btn.dataset.obsAttDel;
          state.observerPendingAttachments = (state.observerPendingAttachments || []).filter((x) => x.id !== rid);
          renderObserverPendingAttachments();
        };
      });
    }

    async function uploadObserverAttachmentFile(file) {
      if (!file || !state.project) return;
      state.observerPendingAttachments ||= [];
      if (state.observerPendingAttachments.length >= 5) {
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
        state.observerPendingAttachments.push(res.attachment);
        renderObserverPendingAttachments();
      }
    }

    async function handleObserverAttachFiles(fileList) {
      const files = Array.from(fileList || []);
      if (!files.length) return;
      let added = 0;
      for (const f of files) {
        if ((state.observerPendingAttachments || []).length >= 5) break;
        try {
          await uploadObserverAttachmentFile(f);
          added += 1;
        } catch (err) {
          toast(err.message || 'Danışmana dosya eklenemedi.', 'err', 5000);
        }
      }
      if (added > 0) {
        toast(
          curLang() === 'en' ? `${added} file(s) attached to Advisor.` : `Danışmana ${added} dosya eklendi.`,
          'ok',
          2200
        );
      }
    }

    function bindObserverDropAndPasteOnce() {
      if (obsDropPasteBound) return;
      const pane = $('observerPane');
      const inp = $('observerInput');
      if (!pane || !inp) return;
      obsDropPasteBound = true;
      let dragDepth = 0;
      pane.addEventListener('dragenter', (e) => {
        if (Array.from(e.dataTransfer?.types || []).includes('Files')) {
          e.preventDefault();
          e.stopPropagation();
          dragDepth += 1;
          pane.classList.add('obs-drop-active');
        }
      });
      pane.addEventListener('dragover', (e) => {
        if (Array.from(e.dataTransfer?.types || []).includes('Files')) {
          e.preventDefault();
          e.stopPropagation();
          pane.classList.add('obs-drop-active');
        }
      });
      pane.addEventListener('dragleave', (e) => {
        if (!Array.from(e.dataTransfer?.types || []).includes('Files')) return;
        dragDepth = Math.max(0, dragDepth - 1);
        if (dragDepth === 0 || !pane.contains(e.relatedTarget)) {
          dragDepth = 0;
          pane.classList.remove('obs-drop-active');
        }
      });
      pane.addEventListener('drop', (e) => {
        dragDepth = 0;
        pane.classList.remove('obs-drop-active');
        const files = e.dataTransfer?.files;
        if (files && files.length) {
          e.preventDefault();
          e.stopPropagation();
          handleObserverAttachFiles(files);
        }
      });
      inp.addEventListener('paste', (e) => {
        const items = Array.from(e.clipboardData?.items || []);
        const files = [];
        for (const it of items) {
          if (it.kind === 'file') {
            const f = it.getAsFile();
            if (f) files.push(f);
          }
        }
        if (files.length) {
          e.preventDefault();
          handleObserverAttachFiles(files);
        }
      });
    }

    async function sendObserverPrompt() {
      const prompt = $('observerInput').value.trim();
      const sentAtts = (state.observerPendingAttachments || []).slice();
      if (!prompt && !sentAtts.length) return;
      const tid = state.activeObserverThreadId || '';
      if (getObsStream(tid)) {
        return toast('Bu danışman sekmesi şu an yanıt üretiyor; başka sekme açabilir veya İptal tıklayabilirsin.', 'warn');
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
      state.observerPendingAttachments = [];
      renderObserverPendingAttachments();
      const obsOp = ops.begin({ kind: 'observer', project: state.project });
      const tmpId = `tmp-${Date.now()}`;
      const displayPrompt = sentAtts.length
        ? `${sentAtts.map((a) => `[📎 ${a.name}]`).join(' ')}${prompt ? `\n${prompt}` : ''}`
        : prompt;
      state.observerMessages.push({ id: tmpId, thread_id: tid, role: 'user', text: displayPrompt });
      state.observerStreams ||= {};
      const streamKey = tid || '__default__';
      state.observerStreams[streamKey] = {
        askId: 'pending',
        reqId: obsOp.reqId,
        text: '',
        startedAt: Date.now(),
      };
      syncActiveObsMirror();
      renderObserverTabs();
      renderObserverMessages();
      startObserverTimer();
      const obsBox = $('observerMessages');
      if (obsBox) obsBox.scrollTop = obsBox.scrollHeight;

      try {
        const res = await api('/api/observer/ask', {
          method: 'POST',
          body: {
            project: state.project,
            advisor_id: state.activeObserverAdvisorId || undefined,
            thread_id: tid || undefined,
            client_request_id: obsOp.reqId,
            prompt,
            attachments: sentAtts.map((a) => a.id),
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
        const realTid = res?.thread_id || tid;
        if (realTid && realTid !== streamKey) {
          state.observerStreams[realTid] = state.observerStreams[streamKey];
          delete state.observerStreams[streamKey];
          state.activeObserverThreadId = realTid;
        }
        const aid = res?.ask_id || '';
        const bind = ops.bindServerId('observer', obsOp.reqId, aid);
        if (bind.shouldCancelServer && aid) {
          api(`/api/observer/${encodeURIComponent(aid)}/cancel`, { method: 'POST', body: {} }).catch(() => {});
          return;
        }
        if (aid && state.observerStreams[realTid]) {
          state.observerStreams[realTid].askId = aid;
          syncActiveObsMirror();
          if (state.sseHadDisconnect) {
            reconcileActiveObserver(aid).catch(() => {});
          }
        }
      } catch (err) {
        ops.handleEvent({ kind: 'observer', phase: 'error', clientRequestId: obsOp.reqId });
        if (state.observerStreams) delete state.observerStreams[streamKey];
        if (!hasAnyActiveObserverStream()) stopObserverTimer();
        syncActiveObsMirror();
        state.observerMessages = state.observerMessages.filter((m) => m.id !== tmpId);
        if (!$('observerInput').value.trim()) $('observerInput').value = prompt;
        if (sentAtts.length && !(state.observerPendingAttachments || []).length) {
          state.observerPendingAttachments = sentAtts;
          renderObserverPendingAttachments();
        }
        toast(err.message, 'err', 5000);
        renderObserverTabs();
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
      selectObserverAdvisor,
      createObserverAdvisor,
      deleteObserverAdvisor,
      selectObserverThread,
      createObserverThread,
      deleteObserverThread,
      persistActiveObserverPrefs,
      handleObserverDelta,
      applyObserverDone,
      applyObserverError,
      reconcileActiveObserver,
      renderObserverTabs,
      renderObserverMessages,
      renderObserverPendingAttachments,
      handleObserverAttachFiles,
      sendObserverPrompt,
    };
  }

  window.PolyOfficeModules = window.PolyOfficeModules || {};
  window.PolyOfficeModules.createLiveObserverView = createLiveObserverView;
})();

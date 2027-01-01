/* PolyOffice Studio — Live Stream Cards & Tool Timeline Module (extracted from app.js) */
(() => {
  'use strict';

  function create(ctx) {
    const {
      $,
      esc,
      t,
      curLang,
      state,
      fmtNum,
      formatRichText,
      extractPrimaryAnswer,
      stateLabel,
      statePillClass,
      tokenBreakdownForJob,
      renderChatThread,
      renderTheaterOutput,
      scrollChatToBottom,
    } = ctx;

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
    if (k === 'git_readonly' || k === 'git_worktree') return '🌿';
    if (k === 'browser_verify') return '🧭';
    if (k === 'ask_question') return '❓';
    if (k === 'generate_image') return '🎨';
    if (k === 'media_edit') return '🎬';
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
      browser_verify: 'Headless tarayıcıda doğruluyor',
      ask_question: 'Kullanıcıdan seçim bekliyor',
      git_worktree: 'İzole Git worktree yönetiyor',
      generate_image: 'Görsel / diyagram üretiyor',
      media_edit: 'Medya Stüdyosu (video/ses) işliyor',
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
      browser_verify: 'Verifying in headless browser',
      ask_question: 'Waiting for user selection',
      git_worktree: 'Managing isolated Git worktree',
      generate_image: 'Generating image / diagram',
      media_edit: 'Processing video / audio media',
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

  function conciseActivityPhrase(steps, { isLive = false, fallbackFocus = '' } = {}) {
    const isEn = curLang() === 'en';
    const list = Array.isArray(steps) ? steps : [];
    const runningStep = [...list].reverse().find((s) => s && s.running);
    const active = runningStep || (isLive ? list[list.length - 1] : null);
    if (isLive && active) {
      const k = String(active.tool || '').toLowerCase();
      const mapTr = {
        ws_list: 'Dosyalar taranıyor…',
        fs_list: 'Dosyalar taranıyor…',
        fs_roots: 'Klasörler kontrol ediliyor…',
        ws_search: 'Kod içinde aranıyor…',
        fs_search: 'Kod içinde aranıyor…',
        ws_read: 'Dosya inceleniyor…',
        fs_read: 'Dosya inceleniyor…',
        ws_outline: 'Kod yapısı çıkarılıyor…',
        ws_write: 'Dosya oluşturuluyor…',
        fs_write: 'Dosya oluşturuluyor…',
        ws_edit: 'Dosya düzenleniyor…',
        fs_edit: 'Dosya düzenleniyor…',
        ws_mkdir: 'Klasör oluşturuluyor…',
        brain_search: '2. Beyin inceleniyor…',
        brain_read: '2. Beyin okunuyor…',
        brain_save: '2. Beyin güncelleniyor…',
        brain_capture: '2. Beyin güncelleniyor…',
        cmd_run: 'Komut çalıştırılıyor…',
        browser_verify: 'Tarayıcıda doğrulanıyor…',
        media_edit: 'Medya işleniyor…',
        generate_image: 'Görsel üretiliyor…',
        web_search: 'Web araştırılıyor…',
        web_fetch: 'Web sayfası okunuyor…',
        git_status: 'Git kontrol ediliyor…',
        git_diff: 'Git farkı inceleniyor…',
        git_log: 'Git geçmişi okunuyor…',
        git_worktree: 'Git worktree yönetiliyor…',
        ask_question: 'Seçiminiz bekleniyor…',
      };
      const mapEn = {
        ws_list: 'Scanning files…',
        fs_list: 'Scanning files…',
        fs_roots: 'Checking folders…',
        ws_search: 'Searching codebase…',
        fs_search: 'Searching codebase…',
        ws_read: 'Reading file…',
        fs_read: 'Reading file…',
        ws_outline: 'Mapping code structure…',
        ws_write: 'Creating file…',
        fs_write: 'Creating file…',
        ws_edit: 'Editing file…',
        fs_edit: 'Editing file…',
        ws_mkdir: 'Creating folder…',
        brain_search: 'Checking 2nd Brain…',
        brain_read: 'Reading 2nd Brain…',
        brain_save: 'Updating 2nd Brain…',
        brain_capture: 'Updating 2nd Brain…',
        cmd_run: 'Running command…',
        browser_verify: 'Verifying in browser…',
        media_edit: 'Processing media…',
        generate_image: 'Generating visual…',
        web_search: 'Searching web…',
        web_fetch: 'Reading web page…',
        git_status: 'Checking Git…',
        git_diff: 'Inspecting Git diff…',
        git_log: 'Reading Git log…',
        git_worktree: 'Managing Git worktree…',
        ask_question: 'Waiting for your selection…',
      };
      return (isEn ? mapEn[k] : mapTr[k]) || (active.focus || (isEn ? 'Working…' : 'Çalışıyor…'));
    }
    if (isLive) {
      return fallbackFocus || (isEn ? 'Thinking…' : 'Düşünüyor…');
    }
    // Completed summary: concise natural action recap
    const tools = new Set(list.map((s) => String(s.tool || '').toLowerCase()));
    const tags = [];
    if ([...tools].some((x) => x.startsWith('brain_'))) tags.push(isEn ? '2nd Brain checked' : '2. Beyin incelendi');
    if ([...tools].some((x) => x.endsWith('_list') || x.endsWith('_search') || x.endsWith('_read') || x === 'ws_outline')) tags.push(isEn ? 'files inspected' : 'dosyalar incelendi');
    if ([...tools].some((x) => x.endsWith('_write') || x.endsWith('_edit'))) tags.push(isEn ? 'files updated' : 'dosyalar düzenlendi');
    if (tools.has('browser_verify')) tags.push(isEn ? 'browser verified' : 'tarayıcıda doğrulandı');
    if (tools.has('media_edit')) tags.push(isEn ? 'media processed' : 'medya işlendi');
    if (tools.has('generate_image')) tags.push(isEn ? 'visual created' : 'görsel üretildi');
    if (tools.has('cmd_run')) tags.push(isEn ? 'commands run' : 'komut çalıştırıldı');
    if (tools.has('ask_question')) tags.push(isEn ? 'awaiting selection' : 'seçim bekleniyor');
    const summaryCore = tags.length ? tags.slice(0, 3).join(', ') : (isEn ? 'Completed' : 'Tamamlandı');
    return summaryCore.charAt(0).toUpperCase() + summaryCore.slice(1);
  }

  function renderToolStepsTimeline(steps, { isLive = false, title = '', fallbackFocus = '' } = {}) {
    if (!Array.isArray(steps) || !steps.length) return '';
    const isEn = curLang() === 'en';
    const doneCount = steps.filter((s) => !s.running).length;
    const totalMs = steps.reduce((acc, s) => acc + (typeof s.duration_ms === 'number' ? s.duration_ms : 0), 0);
    const durStr = totalMs >= 1000 ? `${(totalMs / 1000).toFixed(1)}s` : totalMs > 0 ? `${totalMs}ms` : '';
    const conciseLabel = title || conciseActivityPhrase(steps, { isLive, fallbackFocus });
    const countLabel = isLive
      ? `${doneCount}/${steps.length} ${isEn ? 'steps' : 'adım'}`
      : `${steps.length} ${isEn ? (steps.length === 1 ? 'step' : 'steps') : 'adım'}${durStr ? ` · ${durStr}` : ''}`;

    const mediaPreviews = [];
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
        const prevPath = String(st.preview_path || (/\.(png|jpg|jpeg|webp|gif|svg|mp4|webm|mp3|wav|ogg|m4a)$/i.test(String(st.workspace_path || '')) ? st.workspace_path : '') || '').trim();
        let prevHtml = '';
        if (prevPath && state?.project) {
          const rawUrl = `/api/files/raw?project=${encodeURIComponent(state.project)}&path=${encodeURIComponent(prevPath)}`;
          if (/\.(mp4|webm)$/i.test(prevPath)) {
            prevHtml = `<div class="po-inline-preview"><video class="po-inline-video" controls playsinline preload="metadata" src="${rawUrl}"></video><div class="po-inline-preview-cap">🎬 ${esc(prevPath)}</div></div>`;
          } else if (/\.(mp3|wav|ogg|m4a)$/i.test(prevPath)) {
            prevHtml = `<div class="po-inline-preview"><audio class="po-inline-audio" controls preload="metadata" src="${rawUrl}"></audio><div class="po-inline-preview-cap">🎵 ${esc(prevPath)}</div></div>`;
          } else {
            prevHtml = `<div class="po-inline-preview"><img class="po-inline-preview-img" src="${rawUrl}" alt="${esc(prevPath)}" loading="lazy" /><div class="po-inline-preview-cap">${esc(prevPath)}</div></div>`;
          }
          mediaPreviews.push(prevHtml);
        }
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

    const mediaStripHtml = mediaPreviews.length
      ? `<div class="po-activity-media-strip">${mediaPreviews.join('')}</div>`
      : '';

    return `
      <details class="po-activity-drawer ${isLive ? 'is-live' : ''}">
        <summary class="po-activity-summary">
          <span class="po-activity-dot ${isLive ? 'is-running' : 'is-done'}" aria-hidden="true">${isLive ? '' : '✓'}</span>
          <span class="po-activity-verb">${esc(conciseLabel)}</span>
          <span class="po-activity-meta mono">${esc(countLabel)}</span>
          <span class="po-activity-caret" aria-hidden="true">▸</span>
        </summary>
        <div class="po-activity-body">
          <div class="ag-timeline-list">${rowsHtml}</div>
        </div>
      </details>
      ${mediaStripHtml}`;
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
        const wasDrawerOpen = Boolean(stepsWrap.querySelector('details.po-activity-drawer[open]'));
        const openSteps = new Set(
          Array.from(stepsWrap.querySelectorAll('details.ag-tool-row[open]')).map((el) => el.querySelector('.muted-sm.mono')?.textContent || '')
        );
        stepsWrap.innerHTML = renderToolStepsTimeline(agentStream.steps, {
          isLive: true,
          fallbackFocus: agentStream.focus || extractThoughtHeadline(agentStream.thinking),
        });
        if (wasDrawerOpen) {
          const dr = stepsWrap.querySelector('details.po-activity-drawer');
          if (dr) dr.open = true;
        }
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
          det.style.margin = '8px 16px 0';
          det.open = false;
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


    return {
      stripToolCallProtocol,
      extractThoughtHeadline,
      toolIconFor,
      defaultToolFocus,
      applyJobStreamEvent,
      renderLiveFocusBar,
      renderToolStepsTimeline,
      formatQaVerdictPill,
      formatNodeModelLabel,
      formatTeamSummaryTag,
      renderTeamProgressCard,
      patchLiveStreamCards,
      scheduleLiveOutputRender,
    };
  }

  window.POLiveStreamCards = { create };
})();

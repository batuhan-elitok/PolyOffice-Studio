/* PolyOffice Studio — Local FFmpeg Media Studio Mini-Panel Modal */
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

    async function openMediaStudioModal() {
      const isEn = curLang() === 'en';
      const proj = state.project || state.currentProject || 'Workspace';
      let caps = { media: {}, voice_stt: {} };
      try {
        caps = await api('/api/media/capabilities');
      } catch (err) {
        if (window.poDiag) window.poDiag('media_studio_view', err);
      }

      const ffOk = Boolean(caps?.media?.ffmpeg);
      const sttName = caps?.voice_stt?.engine || (isEn ? 'Browser Speech API' : 'Tarayıcı Ses API');

      const html = `
        <div class="po-auto-wrap">
          <div class="po-media-caps">
            <span class="pill ${ffOk ? 'ok' : ''}">FFmpeg: ${ffOk ? (isEn ? 'Ready' : 'Hazır') : (isEn ? 'Missing' : 'Yok')}</span>
            <span class="pill">STT: ${escHtml(sttName)}</span>
          </div>
          <div class="po-auto-form">
            <div class="po-auto-grid">
              <select id="_medAction" class="input">
                <option value="probe">${isEn ? 'Inspect Media (ffprobe)' : 'Medya Analiz Et (ffprobe)'}</option>
                <option value="audio_clean">${isEn ? 'Clean Audio (-14 LUFS)' : 'Ses Temizle (-14 LUFS)'}</option>
                <option value="reels_format">${isEn ? 'Format 9:16 Reels' : '9:16 Reels Formatla'}</option>
                <option value="trim">${isEn ? 'Trim Clip (start/end sec)' : 'Klip Kırp (başlangıç/bitiş sn)'}</option>
                <option value="extract_audio">${isEn ? 'Extract Audio (WAV)' : 'Sesi Ayır (WAV)'}</option>
                <option value="extract_frame">${isEn ? 'Extract PNG Frame' : 'Kare Çıkar (PNG)'}</option>
                <option value="generate_demo_av">${isEn ? 'Generate Test Clip (Demo)' : 'Test Klibi Üret (Demo)'}</option>
              </select>
              <input id="_medInput" class="input" placeholder="${isEn ? 'Workspace path (e.g. media/video.mp4)' : 'Proje içi yol (ör. media/video.mp4)'}" />
              <input id="_medStart" class="input" placeholder="${isEn ? 'Start sec (e.g. 0)' : 'Başlangıç sn (ör. 0)'}" value="0" />
              <input id="_medEnd" class="input" placeholder="${isEn ? 'End sec (optional)' : 'Bitiş sn (isteğe bağlı)'}" />
            </div>
            <div class="po-auto-form-actions">
              <button type="button" id="_medRunBtn" class="btn btn-primary" ${ffOk ? '' : 'disabled'}>▶ ${isEn ? 'Run Media Action' : 'İşlemi Çalıştır'}</button>
            </div>
          </div>
          <div id="_medResultBox" class="po-media-result"></div>
        </div>`;

      openModal(isEn ? '🎬 Local Media Studio' : '🎬 Yerel Medya Stüdyo', html, []);

      const runBtn = document.getElementById('_medRunBtn');
      const resBox = document.getElementById('_medResultBox');
      const actSel = document.getElementById('_medAction');
      const inEl = document.getElementById('_medInput');
      const startEl = document.getElementById('_medStart');
      const endEl = document.getElementById('_medEnd');
      if (!runBtn || !resBox) return;

      const syncActionFields = () => {
        const a = actSel?.value || 'probe';
        if (inEl) {
          inEl.placeholder = a === 'generate_demo_av'
            ? (isEn ? 'Auto output (optional, e.g. media/demo.mp4)' : 'Otomatik çıktı (isteğe bağlı, ör. media/demo.mp4)')
            : (isEn ? 'Workspace path (e.g. media/video.mp4)' : 'Proje içi yol (ör. media/video.mp4)');
        }
        if (startEl) {
          const showStart = a === 'trim' || a === 'extract_frame' || a === 'generate_demo_av';
          startEl.classList.toggle('hidden', !showStart);
          startEl.placeholder = a === 'extract_frame'
            ? (isEn ? 'Frame at sec (e.g. 0.5)' : 'Kare anı sn (ör. 0.5)')
            : a === 'generate_demo_av'
              ? (isEn ? 'Duration sec (1–15)' : 'Süre sn (1–15)')
              : (isEn ? 'Start sec (e.g. 0)' : 'Başlangıç sn (ör. 0)');
          if (a === 'generate_demo_av' && (!startEl.value || startEl.value === '0')) startEl.value = '2';
          else if (a === 'extract_frame' && startEl.value === '2') startEl.value = '0.5';
        }
        if (endEl) {
          endEl.classList.toggle('hidden', a !== 'trim');
        }
      };
      if (actSel) {
        actSel.onchange = syncActionFields;
        syncActionFields();
      }

      runBtn.onclick = async () => {
        const action = actSel?.value || 'probe';
        const input = (inEl?.value || '').trim();
        const startRaw = (startEl?.value || '').trim();
        const start = startRaw === '' ? 0 : Number(startRaw);
        const endRaw = (endEl?.value || '').trim();
        const body = { project: proj, action };
        if (action === 'generate_demo_av') {
          if (input) body.output = input;
          if (startRaw !== '') {
            if (!Number.isFinite(start) || start < 1 || start > 15) {
              toast(isEn ? 'Demo duration must be between 1 and 15 seconds.' : 'Demo süresi 1 ile 15 saniye arasında olmalıdır.', 'err');
              return;
            }
            body.duration_sec = start;
          }
        } else {
          if (!input) {
            toast(isEn ? 'Enter a workspace media path first.' : 'Önce proje içi bir medya dosya yolu girin.', 'err');
            return;
          }
          body.input = input;
          if (action === 'extract_frame') {
            if (startRaw !== '' && (!Number.isFinite(start) || start < 0)) {
              toast(isEn ? 'Frame time must be 0 or greater.' : 'Kare anı 0 veya daha büyük olmalıdır.', 'err');
              return;
            }
            body.at_sec = startRaw === '' ? 0.5 : start;
          } else if (action === 'trim') {
            if (!Number.isFinite(start) || start < 0) {
              toast(isEn ? 'Start time must be 0 or greater.' : 'Başlangıç saniyesi 0 veya daha büyük olmalıdır.', 'err');
              return;
            }
            body.start_sec = start;
            if (endRaw !== '') {
              const endNum = Number(endRaw);
              if (!Number.isFinite(endNum) || endNum <= start) {
                toast(isEn ? 'End time must be greater than start time.' : 'Bitiş saniyesi başlangıç saniyesinden büyük olmalıdır.', 'err');
                return;
              }
              body.end_sec = endNum;
            }
          }
        }
        runBtn.disabled = true;
        resBox.innerHTML = `<div class="muted-sm">${isEn ? 'Processing locally with FFmpeg…' : 'FFmpeg ile yerelde işleniyor…'}</div>`;
        try {
          const r = await api('/api/media/run', { method: 'POST', body });
          const wp = r.workspace_path || '';
          const mime = String(r.preview_mime || '');
          const rawUrl = wp ? `/api/files/raw?project=${encodeURIComponent(proj)}&path=${encodeURIComponent(wp)}` : '';
          let preview = '';
          if (rawUrl && mime.startsWith('video/')) {
            preview = `<video class="msg-media-video" controls preload="metadata" src="${rawUrl}"></video>`;
          } else if (rawUrl && mime.startsWith('audio/')) {
            preview = `<audio class="msg-media-audio" controls preload="metadata" src="${rawUrl}"></audio>`;
          } else if (rawUrl && mime.startsWith('image/')) {
            preview = `<img class="po-inline-preview-img" src="${rawUrl}" alt="${escHtml(wp)}" />`;
          }
          const detailPills = [];
          if (r.format_name) detailPills.push(`Format: ${r.format_name}`);
          if (r.video) {
            detailPills.push(`Video: ${r.video.codec || '?'} ${r.video.width || '?'}×${r.video.height || '?'}${r.video.fps ? ` @ ${r.video.fps}` : ''}`);
          }
          if (r.audio) {
            detailPills.push(`Audio: ${r.audio.codec || '?'} ${r.audio.sample_rate ? `${r.audio.sample_rate} Hz` : ''} ${r.audio.channels ? `${r.audio.channels}ch` : ''}`.trim());
          }
          const detailsHtml = detailPills.length
            ? `<div class="po-media-meta-grid">${detailPills.map((d) => `<span class="pill mono">${escHtml(d)}</span>`).join('')}</div>`
            : '';
          const useBtnHtml = wp && action !== 'probe'
            ? `<button type="button" id="_medUseOutBtn" class="btn btn-ghost">${isEn ? 'Use as Input' : 'Girdi Yap'}</button>`
            : '';
          resBox.innerHTML = `
            <div class="po-auto-row">
              <div class="po-auto-info">
                <div class="po-auto-title"><strong>✓ ${escHtml(action)}</strong> ${wp ? `<code class="mono">${escHtml(wp)}</code>` : ''} ${useBtnHtml}</div>
                <div class="po-auto-meta">${r.size_bytes ? `${Math.round(r.size_bytes / 1024)} KB` : ''} ${r.duration_sec ? `· ${r.duration_sec}s` : ''} ${r.elapsed_ms ? `· ${r.elapsed_ms}ms` : ''}</div>
                ${detailsHtml}
                ${preview}
              </div>
            </div>`;
          const useBtn = document.getElementById('_medUseOutBtn');
          if (useBtn && inEl) {
            useBtn.onclick = () => {
              inEl.value = wp;
              if (actSel && actSel.value === 'generate_demo_av') {
                actSel.value = 'probe';
                syncActionFields();
              }
              toast(isEn ? `Input set to ${wp}` : `Girdi ayarlandı: ${wp}`, 'ok', 1800);
            };
          }
          toast(isEn ? 'Media operation completed.' : 'Medya işlemi tamamlandı.', 'ok');
        } catch (err) {
          if (window.poDiag) window.poDiag('media_studio_view', err);
          resBox.innerHTML = `<div class="pill err">${escHtml(err.message || (isEn ? 'Operation failed.' : 'İşlem başarısız.'))}</div>`;
        } finally {
          runBtn.disabled = false;
        }
      };
    }

    return { openMediaStudioModal };
  }

  window.POMediaStudioView = { create };
})();

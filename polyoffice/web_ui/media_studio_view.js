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
      if (!runBtn || !resBox) return;
      runBtn.onclick = async () => {
        const action = document.getElementById('_medAction')?.value || 'probe';
        const input = (document.getElementById('_medInput')?.value || '').trim();
        const start = Number(document.getElementById('_medStart')?.value || 0);
        const endRaw = (document.getElementById('_medEnd')?.value || '').trim();
        const body = { project: proj, action, input, start_sec: Number.isFinite(start) ? start : 0 };
        if (endRaw && Number.isFinite(Number(endRaw))) body.end_sec = Number(endRaw);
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
          resBox.innerHTML = `
            <div class="po-auto-row">
              <div class="po-auto-info">
                <div class="po-auto-title"><strong>✓ ${escHtml(action)}</strong> ${wp ? `<code class="mono">${escHtml(wp)}</code>` : ''}</div>
                <div class="po-auto-meta">${r.size_bytes ? `${Math.round(r.size_bytes / 1024)} KB` : ''} ${r.duration_sec ? `· ${r.duration_sec}s` : ''} ${r.elapsed_ms ? `· ${r.elapsed_ms}ms` : ''}</div>
                ${preview}
              </div>
            </div>`;
          toast(isEn ? 'Media operation completed.' : 'Medya işlemi tamamlandı.', 'ok');
        } catch (err) {
          if (window.poDiag) window.poDiag('media_studio_view', err);
          resBox.innerHTML = `<div class="pill err">${escHtml(err.message || 'İşlem başarısız.')}</div>`;
        } finally {
          runBtn.disabled = false;
        }
      };
    }

    return { openMediaStudioModal };
  }

  window.POMediaStudioView = { create };
})();

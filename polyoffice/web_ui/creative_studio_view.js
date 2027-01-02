/* PolyOffice Studio — Creative Studio Modal (Nano Banana, Imagen, ComfyUI, Veo & Gallery) */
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

    async function openCreativeStudioModal(activeTab = 'image') {
      const isEn = curLang() === 'en';
      const proj = state?.project || state?.currentProject || 'Workspace';
      let secNames = new Set();
      let gallery = [];
      try {
        const [sRes, gRes] = await Promise.all([
          api('/api/secrets').catch(() => ({ secrets: [] })),
          api(`/api/creative/gallery?project=${encodeURIComponent(proj)}`).catch(() => ({ items: [] })),
        ]);
        secNames = new Set((sRes.secrets || []).map((x) => x.name));
        gallery = gRes.items || [];
      } catch (err) {
        if (window.poDiag) window.poDiag('creative_studio_view', err);
      }

      const hasGem = secNames.has('GEMINI_API_KEY');
      const hasOai = secNames.has('OPENAI_API_KEY');
      const keyBar = `
        <div class="po-media-caps">
          <span class="pill ${hasGem ? 'ok' : ''}">Nano Banana / Veo (GEMINI_API_KEY): ${hasGem ? (isEn ? 'Saved in DPAPI' : 'Kasada Hazır') : (isEn ? 'Not set' : 'Tanımsız')}</span>
          <span class="pill ${hasOai ? 'ok' : ''}">OpenAI Image: ${hasOai ? (isEn ? 'Saved' : 'Hazır') : (isEn ? 'Not set' : 'Yok')}</span>
        </div>
        <details class="po-git-wt-det">
          <summary>🔐 ${isEn ? 'Save API Key to DPAPI Vault (Nano Banana / Veo / OpenAI)' : 'DPAPI Kasasına Görsel/Video API Anahtarı Kaydet'}</summary>
          <div class="po-git-commit-bar" style="margin-top:6px;">
            <select id="_crKeyName" class="input" style="max-width:190px;">
              <option value="GEMINI_API_KEY">GEMINI_API_KEY (Nano Banana / Veo)</option>
              <option value="OPENAI_API_KEY">OPENAI_API_KEY (GPT Image)</option>
            </select>
            <input id="_crKeyVal" type="password" class="input mono" placeholder="AIza... / sk-..." />
            <button type="button" id="_crKeySave" class="btn btn-ghost">${isEn ? 'Save' : 'Kaydet'}</button>
          </div>
        </details>`;

      const galleryHtml = gallery.length
        ? `<div class="po-cre-gallery">${gallery.slice(0, 12).map((it) => {
            const url = `/api/files/raw?project=${encodeURIComponent(proj)}&path=${encodeURIComponent(it.workspace_path)}`;
            const thumb = it.kind === 'video'
              ? `<video class="po-cre-thumb" controls preload="metadata" src="${url}"></video>`
              : it.kind === 'audio'
                ? `<audio class="msg-media-audio" controls preload="metadata" src="${url}"></audio>`
                : `<img class="po-cre-thumb" src="${url}" alt="${escHtml(it.name)}" />`;
            return `<div class="po-cre-item">${thumb}<div class="po-cre-cap mono" title="${escHtml(it.workspace_path)}">${escHtml(it.name)}</div></div>`;
          }).join('')}</div>`
        : `<div class="empty-hint">${isEn ? 'No generated media in this project yet.' : 'Bu projede henüz üretilen görsel/video yok.'}</div>`;

      const html = `
        <div class="po-auto-wrap">
          ${keyBar}
          <div class="po-auto-presets">
            <button type="button" class="btn ${activeTab === 'image' ? 'btn-primary' : 'btn-ghost'} po-cre-tab" data-ctab="image">🖼 ${isEn ? 'Image (Nano Banana / Local)' : 'Görsel (Nano Banana / Yerel)'}</button>
            <button type="button" class="btn ${activeTab === 'video' ? 'btn-primary' : 'btn-ghost'} po-cre-tab" data-ctab="video">🎬 ${isEn ? 'Video (Veo / FFmpeg)' : 'Video (Veo / FFmpeg)'}</button>
            <button type="button" class="btn ${activeTab === 'gallery' ? 'btn-primary' : 'btn-ghost'} po-cre-tab" data-ctab="gallery">🗂 ${isEn ? 'Gallery' : 'Galeri'} (${gallery.length})</button>
          </div>

          <div id="_crPaneImage" class="po-auto-form ${activeTab === 'image' ? '' : 'hidden'}">
            <div class="po-auto-grid">
              <select id="_crImgProv" class="input">
                <option value="nano_banana">Nano Banana (Gemini Native Image)</option>
                <option value="auto">${isEn ? 'Auto (API -> Local SVG)' : 'Otomatik (API -> Yerel SVG)'}</option>
                <option value="openai">OpenAI gpt-image-1</option>
                <option value="local_gpu">${isEn ? 'Local GPU (SD WebUI / Forge :7860)' : 'Yerel GPU (SD WebUI / Forge :7860)'}</option>
                <option value="svg">${isEn ? 'Local Vector SVG Diagram (0 API)' : 'Yerel Vektör SVG Diyagram (0 API)'}</option>
              </select>
              <label class="chip-toggle chip-compact">
                <input type="checkbox" id="_crImgPaid" ${hasGem || hasOai ? 'checked' : ''} />
                <span>${isEn ? 'Allow Cloud API Key' : 'Bulut API Anahtarına İzin Ver'}</span>
              </label>
            </div>
            <textarea id="_crImgPrompt" class="input" rows="3" placeholder="${isEn ? 'Describe the image or diagram to generate…' : 'Üretmek istediğin görseli veya diyagramı tarif et…'}"></textarea>
            <div class="po-auto-form-actions">
              <button type="button" id="_crImgGo" class="btn btn-primary">✦ ${isEn ? 'Generate Image' : 'Görsel Üret'}</button>
            </div>
          </div>

          <div id="_crPaneVideo" class="po-auto-form ${activeTab === 'video' ? '' : 'hidden'}">
            <div class="po-auto-grid">
              <select id="_crVidProv" class="input">
                <option value="auto">${isEn ? 'Auto (Veo -> Local FFmpeg)' : 'Otomatik (Veo -> Yerel FFmpeg)'}</option>
                <option value="veo">Google Veo (Gemini API)</option>
                <option value="local">${isEn ? 'Local FFmpeg Preview Clip (0 API)' : 'Yerel FFmpeg Önizleme Klibi (0 API)'}</option>
              </select>
              <select id="_crVidRatio" class="input">
                <option value="16:9">16:9 (YouTube / Yatay)</option>
                <option value="9:16">9:16 (Reels / Dikey)</option>
                <option value="1:1">1:1 (Kare)</option>
              </select>
              <input id="_crVidDur" class="input" type="number" min="1" max="10" value="3" />
              <label class="chip-toggle chip-compact">
                <input type="checkbox" id="_crVidPaid" ${hasGem ? 'checked' : ''} />
                <span>${isEn ? 'Allow Cloud API Key' : 'Bulut API İzni'}</span>
              </label>
            </div>
            <textarea id="_crVidPrompt" class="input" rows="3" placeholder="${isEn ? 'Describe the scene and motion…' : 'Video sahnesini ve hareketi tarif et…'}"></textarea>
            <div class="po-auto-form-actions">
              <button type="button" id="_crVidGo" class="btn btn-primary">🎬 ${isEn ? 'Generate Video' : 'Video Üret'}</button>
            </div>
          </div>

          <div id="_crPaneGallery" class="${activeTab === 'gallery' ? '' : 'hidden'}">${galleryHtml}</div>
          <div id="_crOutBox" class="po-media-result"></div>
        </div>`;

      openModal(isEn ? '🎨 Image & Video Creative Studio' : '🎨 Görsel & Video Üretim Stüdyosu', html, []);

      const root = document.getElementById('modalBody');
      if (!root) return;
      root.querySelectorAll('.po-cre-tab').forEach((b) => {
        b.onclick = () => openCreativeStudioModal(b.dataset.ctab);
      });
      const saveKeyBtn = document.getElementById('_crKeySave');
      if (saveKeyBtn) {
        saveKeyBtn.onclick = async () => {
          const name = document.getElementById('_crKeyName')?.value || 'GEMINI_API_KEY';
          const value = (document.getElementById('_crKeyVal')?.value || '').trim();
          if (!value) {
            toast(isEn ? 'Enter an API key.' : 'API anahtarı girin.', 'warn');
            return;
          }
          try {
            await api('/api/secrets', { method: 'POST', body: { name, value, description: 'Creative Studio' } });
            toast(isEn ? 'Saved encrypted in DPAPI vault.' : 'DPAPI kasasına şifreli kaydedildi.', 'ok');
            openCreativeStudioModal(activeTab);
          } catch (err) {
            if (window.poDiag) window.poDiag('creative_studio_view', err);
            toast(err.message, 'err');
          }
        };
      }
      const imgBtn = document.getElementById('_crImgGo');
      if (imgBtn) {
        imgBtn.onclick = async () => {
          const prompt = (document.getElementById('_crImgPrompt')?.value || '').trim();
          if (!prompt) { toast(isEn ? 'Enter a prompt.' : 'Görsel açıklaması girin.', 'warn'); return; }
          const provider = document.getElementById('_crImgProv')?.value || 'auto';
          const allow_paid_api = Boolean(document.getElementById('_crImgPaid')?.checked);
          imgBtn.disabled = true;
          const out = document.getElementById('_crOutBox');
          if (out) out.innerHTML = `<div class="muted-sm">${isEn ? 'Generating image…' : 'Görsel üretiliyor…'}</div>`;
          try {
            const r = await api('/api/creative/generate', {
              method: 'POST',
              body: { project: proj, kind: 'image', prompt, provider, style: provider === 'svg' ? 'svg' : 'photo', allow_paid_api },
            });
            const url = r.workspace_path ? `/api/files/raw?project=${encodeURIComponent(proj)}&path=${encodeURIComponent(r.workspace_path)}` : '';
            if (out) {
              out.innerHTML = `<div class="po-auto-row"><div class="po-auto-info"><div class="po-auto-title"><strong>✓ ${escHtml(r.provider || 'image')}</strong> <code class="mono">${escHtml(r.filename || '')}</code></div>${r.note ? `<div class="po-auto-meta">${escHtml(r.note)}</div>` : ''}${url ? `<img class="po-inline-preview-img" src="${url}" alt="${escHtml(r.filename || '')}" />` : ''}</div></div>`;
            }
            toast(isEn ? 'Image generated.' : 'Görsel üretildi.', 'ok');
          } catch (err) {
            if (window.poDiag) window.poDiag('creative_studio_view', err);
            toast(err.message, 'err');
          } finally {
            imgBtn.disabled = false;
          }
        };
      }
      const vidBtn = document.getElementById('_crVidGo');
      if (vidBtn) {
        vidBtn.onclick = async () => {
          const prompt = (document.getElementById('_crVidPrompt')?.value || '').trim();
          if (!prompt) { toast(isEn ? 'Enter a prompt.' : 'Video açıklaması girin.', 'warn'); return; }
          vidBtn.disabled = true;
          const out = document.getElementById('_crOutBox');
          if (out) out.innerHTML = `<div class="muted-sm">${isEn ? 'Generating video…' : 'Video üretiliyor…'}</div>`;
          try {
            const r = await api('/api/creative/generate', {
              method: 'POST',
              body: {
                project: proj,
                kind: 'video',
                prompt,
                provider: document.getElementById('_crVidProv')?.value || 'auto',
                aspect_ratio: document.getElementById('_crVidRatio')?.value || '16:9',
                duration_sec: Number(document.getElementById('_crVidDur')?.value || 3),
                allow_paid_api: Boolean(document.getElementById('_crVidPaid')?.checked),
              },
            });
            const url = r.workspace_path ? `/api/files/raw?project=${encodeURIComponent(proj)}&path=${encodeURIComponent(r.workspace_path)}` : '';
            if (out) {
              out.innerHTML = `<div class="po-auto-row"><div class="po-auto-info"><div class="po-auto-title"><strong>✓ ${escHtml(r.provider || 'video')}</strong> <code class="mono">${escHtml(r.filename || r.operation || '')}</code></div>${r.note ? `<div class="po-auto-meta">${escHtml(r.note)}</div>` : ''}${url ? `<video class="msg-media-video" controls preload="metadata" src="${url}"></video>` : ''}</div></div>`;
            }
            toast(isEn ? 'Video generated.' : 'Video üretildi.', 'ok');
          } catch (err) {
            if (window.poDiag) window.poDiag('creative_studio_view', err);
            toast(err.message, 'err');
          } finally {
            vidBtn.disabled = false;
          }
        };
      }
    }

    return { openCreativeStudioModal };
  }

  window.POCreativeStudioView = { create };
})();

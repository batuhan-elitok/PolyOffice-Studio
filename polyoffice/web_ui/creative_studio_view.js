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
      const savedDelHtml = ['GEMINI_API_KEY', 'OPENAI_API_KEY']
        .filter((k) => secNames.has(k))
        .map((k) => `<button type="button" class="btn btn-sm btn-ghost po-cr-sec-del" data-sk="${escHtml(k)}">✕ ${escHtml(k)}</button>`)
        .join('');
      const keyBar = `
        <div class="po-media-caps">
          <span class="pill ${hasGem ? 'ok' : ''}">Nano Banana / Veo (GEMINI_API_KEY): ${hasGem ? (isEn ? 'Saved in DPAPI' : 'Kasada Hazır') : (isEn ? 'Not set' : 'Tanımsız')}</span>
          <span class="pill ${hasOai ? 'ok' : ''}">OpenAI Image: ${hasOai ? (isEn ? 'Saved' : 'Hazır') : (isEn ? 'Not set' : 'Yok')}</span>
        </div>
        <details class="po-git-wt-det">
          <summary>🔐 ${isEn ? 'Manage API Keys in DPAPI Vault (Nano Banana / Veo / OpenAI)' : 'DPAPI Kasasındaki Görsel/Video API Anahtarlarını Yönet'}</summary>
          <div class="po-git-commit-bar" style="margin-top:6px;">
            <select id="_crKeyName" class="input" style="max-width:190px;">
              <option value="GEMINI_API_KEY">GEMINI_API_KEY (Nano Banana / Veo)</option>
              <option value="OPENAI_API_KEY">OPENAI_API_KEY (GPT Image)</option>
            </select>
            <input id="_crKeyVal" type="password" class="input mono" placeholder="AIza... / sk-..." />
            <button type="button" id="_crKeySave" class="btn btn-ghost">${isEn ? 'Save' : 'Kaydet'}</button>
          </div>
          ${savedDelHtml ? `<div class="po-media-caps" style="margin-top:6px;">${savedDelHtml}</div>` : ''}
        </details>`;

      const galleryHtml = gallery.length
        ? `<div class="po-cre-gallery">${gallery.slice(0, 12).map((it) => {
            const url = `/api/files/raw?project=${encodeURIComponent(proj)}&path=${encodeURIComponent(it.workspace_path)}`;
            const thumb = it.kind === 'video'
              ? `<video class="po-cre-thumb" controls preload="metadata" src="${url}"></video>`
              : it.kind === 'audio'
                ? `<audio class="msg-media-audio" controls preload="metadata" src="${url}"></audio>`
                : `<img class="po-cre-thumb" src="${url}" alt="${escHtml(it.name)}" />`;
            return `<div class="po-cre-item">${thumb}<div class="po-cre-cap mono" title="${escHtml(it.workspace_path)}">${escHtml(it.name)}</div><div class="po-auto-btns" style="margin-top:4px;"><button type="button" class="btn btn-sm btn-ghost po-cre-attach" data-cpath="${escHtml(it.workspace_path)}">📎 ${isEn ? 'Use in Chat' : 'Sohbete Ekle'}</button><button type="button" class="btn btn-sm btn-ghost po-cre-del" data-cpath="${escHtml(it.workspace_path)}" title="${isEn ? 'Delete' : 'Sil'}">✕</button></div></div>`;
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
                <option value="comfyui">${isEn ? 'Local GPU (ComfyUI :8188)' : 'Yerel GPU (ComfyUI :8188)'}</option>
                <option value="local_gpu">${isEn ? 'Local GPU (ComfyUI / SD Forge)' : 'Yerel GPU (ComfyUI / SD Forge)'}</option>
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
                <option value="16:9">${isEn ? '16:9 (YouTube / Landscape)' : '16:9 (YouTube / Yatay)'}</option>
                <option value="9:16">${isEn ? '9:16 (Reels / Vertical)' : '9:16 (Reels / Dikey)'}</option>
                <option value="1:1">${isEn ? '1:1 (Square)' : '1:1 (Kare)'}</option>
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
      root.querySelectorAll('.po-cr-sec-del').forEach((b) => {
        b.onclick = async () => {
          try {
            await api(`/api/secrets/${encodeURIComponent(b.dataset.sk)}`, { method: 'DELETE' });
            toast(isEn ? 'API key deleted from DPAPI vault.' : 'API anahtarı DPAPI kasasından silindi.', 'ok');
            openCreativeStudioModal(activeTab);
          } catch (err) {
            if (window.poDiag) window.poDiag('creative_studio_view', err);
            toast(err.message, 'err');
          }
        };
      });
      root.querySelectorAll('.po-cre-del').forEach((b) => {
        b.onclick = async () => {
          try {
            await api(`/api/creative/gallery?project=${encodeURIComponent(proj)}&path=${encodeURIComponent(b.dataset.cpath)}`, { method: 'DELETE' });
            toast(isEn ? 'Deleted from gallery.' : 'Galeriden silindi.', 'ok');
            openCreativeStudioModal('gallery');
          } catch (err) {
            if (window.poDiag) window.poDiag('creative_studio_view', err);
            toast(err.message, 'err');
          }
        };
      });
      root.querySelectorAll('.po-cre-attach').forEach((b) => {
        b.onclick = () => {
          const inp = document.getElementById('goalInput');
          const ref = `@${b.dataset.cpath}`;
          if (inp) {
            inp.value = inp.value.trim() ? `${inp.value.trim()} ${ref}` : `${ref} `;
            inp.dispatchEvent(new Event('input', { bubbles: true }));
            inp.focus();
          }
          document.getElementById('modalBackdrop')?.classList.add('hidden');
          toast(isEn ? `Referenced in chat: ${ref}` : `Sohbete eklendi: ${ref}`, 'ok');
        };
      });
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
            const pollHtml = r.status === 'queued' && r.operation
              ? `<button type="button" id="_crVeoPoll" class="btn btn-sm btn-secondary" data-op="${escHtml(r.operation)}" style="margin-top:6px;">↻ ${isEn ? 'Check Veo Video Status' : 'Veo Video Durumunu Kontrol Et'}</button>`
              : '';
            if (out) {
              out.innerHTML = `<div class="po-auto-row"><div class="po-auto-info"><div class="po-auto-title"><strong>✓ ${escHtml(r.provider || 'video')}</strong> <code class="mono">${escHtml(r.filename || r.operation || '')}</code></div>${r.note ? `<div class="po-auto-meta">${escHtml(r.note)}</div>` : ''}${pollHtml}${url ? `<video class="msg-media-video" controls preload="metadata" src="${url}"></video>` : ''}</div></div>`;
              const pollBtn = document.getElementById('_crVeoPoll');
              if (pollBtn) {
                pollBtn.onclick = async () => {
                  pollBtn.disabled = true;
                  try {
                    const pr = await api(`/api/creative/video-status?project=${encodeURIComponent(proj)}&operation=${encodeURIComponent(pollBtn.dataset.op)}`);
                    if (pr.done && pr.workspace_path) {
                      const vu = `/api/files/raw?project=${encodeURIComponent(proj)}&path=${encodeURIComponent(pr.workspace_path)}`;
                      out.innerHTML = `<div class="po-auto-row"><div class="po-auto-info"><div class="po-auto-title"><strong>✓ Google Veo</strong> <code class="mono">${escHtml(pr.filename || '')}</code></div><video class="msg-media-video" controls preload="metadata" src="${vu}"></video></div></div>`;
                      toast(isEn ? 'Veo video ready!' : 'Veo videosu hazır ve indirildi!', 'ok');
                    } else {
                      toast(isEn ? 'Still rendering on Veo… try again in a few seconds.' : 'Veo üzerinde hâlâ işleniyor… birkaç saniye sonra tekrar dene.', 'info');
                      pollBtn.disabled = false;
                    }
                  } catch (perr) {
                    if (window.poDiag) window.poDiag('creative_studio_view', perr);
                    toast(perr.message, 'err');
                    pollBtn.disabled = false;
                  }
                };
              }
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

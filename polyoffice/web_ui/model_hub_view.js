/* PolyOffice Studio — Local AI Model Hub & Task Role Routing Modal */
(() => {
  'use strict';

  function escHtml(s) {
    return String(s ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  const ROLE_LABELS = {
    tr: { general: 'Genel', coding: 'Kodlama', translation: 'Çeviri / Özet', vision_image: 'Görsel Üretim', audio_stt: 'Ses Çözümleme', embeddings: '2. Beyin Vektör' },
    en: { general: 'General', coding: 'Coding', translation: 'Translation / Summary', vision_image: 'Image Gen', audio_stt: 'Speech-to-Text', embeddings: '2nd Brain Embed' },
  };

  function create(ctx) {
    const { api, toast, openModal, curLang } = ctx;

    async function openModelHubModal() {
      const isEn = curLang() === 'en';
      const rl = ROLE_LABELS[isEn ? 'en' : 'tr'];
      let snap = null;
      try {
        snap = await api('/api/model-hub');
      } catch (err) {
        if (window.poDiag) window.poDiag('model_hub_view', err);
        toast(err.message || (isEn ? 'Could not load Local Model Hub.' : 'Yerel Model Merkezi okunamadı.'), 'err');
        return;
      }

      const eng = snap.engines || {};
      const engChips = [
        { name: 'Ollama', ok: eng.ollama?.running, sub: eng.ollama?.running ? `${(eng.ollama.models || []).length} model` : (eng.ollama?.installed ? (isEn ? 'Stopped' : 'Kapalı') : (isEn ? 'Not installed' : 'Kurulu değil')) },
        { name: 'LM Studio', ok: eng.lm_studio?.running, sub: eng.lm_studio?.running ? ':1234' : (isEn ? 'Offline' : 'Kapalı') },
        { name: 'llama.cpp', ok: eng.llama_server?.installed, sub: eng.llama_server?.installed ? (isEn ? 'Ready' : 'Hazır') : (isEn ? 'Not found' : 'Yok') },
        { name: 'ComfyUI', ok: eng.comfyui?.running, sub: eng.comfyui?.running ? ':8188' : (isEn ? 'Offline' : 'Kapalı') },
        { name: 'Whisper', ok: eng.whisper?.installed, sub: eng.whisper?.installed ? (isEn ? 'Ready' : 'Hazır') : (isEn ? 'Not found' : 'Yok') },
      ].map((e) => `<span class="pill ${e.ok ? 'ok' : ''}">${escHtml(e.name)} · ${escHtml(e.sub)}</span>`).join('');

      const models = snap.models || [];
      const routing = snap.routing || {};
      const listHtml = models.length
        ? models.map((m) => {
            const isDefault = routing[m.role] === m.id;
            const target = m.engine === 'gguf_file' ? m.gguf_path : `${m.endpoint} (${m.model_id})`;
            return `
              <div class="po-auto-row">
                <div class="po-auto-info">
                  <div class="po-auto-title">
                    <strong>${escHtml(m.name)}</strong>
                    <span class="pill">${escHtml(rl[m.role] || m.role)}</span>
                    ${isDefault ? `<span class="pill ok">${isEn ? 'Active Route' : 'Varsayılan'}</span>` : ''}
                  </div>
                  <div class="po-auto-meta mono">${escHtml(m.engine)} · ${escHtml(target)}</div>
                </div>
                <div class="po-auto-btns">
                  ${m.engine !== 'comfyui' && m.engine !== 'whisper_cli' ? `<button type="button" class="btn btn-primary btn-sm po-mhub-act" data-mid="${escHtml(m.id)}">▶ ${isEn ? 'Use in Chat' : 'Sohbette Kullan'}</button>` : ''}
                  <button type="button" class="btn btn-ghost po-mhub-route" data-mid="${escHtml(m.id)}" data-role="${escHtml(m.role)}">${isDefault ? (isEn ? 'Unset' : 'Kaldır') : (isEn ? 'Set Default' : 'Varsayılan Yap')}</button>
                  <button type="button" class="btn btn-ghost po-mhub-del" data-mid="${escHtml(m.id)}">✕</button>
                </div>
              </div>`;
          }).join('')
        : `<div class="empty-hint">${isEn ? 'No custom specialist models registered yet. Add a downloaded .gguf model or local server below.' : 'Henüz özel yerel model kayıtlı değil. İndirdiğin bir .gguf modelini veya yerel AI servisini aşağıdan ekleyebilirsin.'}</div>`;

      const html = `
        <div class="po-auto-wrap">
          <div class="po-media-caps">${engChips}</div>
          <div class="po-auto-list">${listHtml}</div>
          <hr class="po-auto-sep" />
          <div class="po-auto-form">
            <div class="po-auto-form-title">${isEn ? 'Register Custom / Specialist Local Model' : 'Özel Yerel AI Modeli Ekle'}</div>
            <div class="po-auto-grid">
              <input id="_mhName" class="input" placeholder="${isEn ? 'Display Name (e.g. Qwen Coder 7B)' : 'Model Adı (ör. Qwen Coder 7B)'}" />
              <select id="_mhEngine" class="input">
                <option value="ollama">Ollama (127.0.0.1:11434)</option>
                <option value="openai_local">LM Studio / llama-server / vLLM</option>
                <option value="gguf_file">${isEn ? 'Local .gguf File' : 'Yerel .gguf Dosyası'}</option>
                <option value="comfyui">${isEn ? 'ComfyUI / Local GPU (Image)' : 'ComfyUI / Yerel GPU (Görsel)'}</option>
              </select>
              <select id="_mhRole" class="input">
                <option value="general">${escHtml(rl.general)}</option>
                <option value="coding">${escHtml(rl.coding)}</option>
                <option value="translation">${escHtml(rl.translation)}</option>
                <option value="vision_image">${escHtml(rl.vision_image)}</option>
                <option value="audio_stt">${escHtml(rl.audio_stt)}</option>
                <option value="embeddings">${escHtml(rl.embeddings)}</option>
              </select>
              <input id="_mhTarget" class="input mono" placeholder="${isEn ? 'http://127.0.0.1:11434 or C:\\models\\model.gguf' : 'http://127.0.0.1:11434 veya C:\\modeller\\model.gguf'}" />
            </div>
            <input id="_mhModelId" class="input mono" placeholder="${isEn ? 'Model ID / tag (e.g. qwen2.5-coder:7b)' : 'Model kimliği / etiketi (ör. qwen2.5-coder:7b)'}" />
            <div class="po-auto-form-actions">
              <button type="button" id="_mhAddBtn" class="btn btn-primary">${isEn ? '+ Register Model' : '+ Modeli Kaydet'}</button>
            </div>
          </div>
          ${eng.ollama?.installed ? `
          <hr class="po-auto-sep" />
          <div class="po-git-commit-bar">
            <input id="_mhPullTag" class="input mono" placeholder="${isEn ? 'Ollama pull tag (e.g. nomic-embed-text)' : 'Ollama model indir (ör. nomic-embed-text)'}" />
            <button type="button" id="_mhPullBtn" class="btn btn-ghost">⬇ ${isEn ? 'Pull' : 'İndir'}</button>
          </div>` : ''}
        </div>`;

      openModal(isEn ? '🧠 Local AI Model Hub' : '🧠 Yerel AI Model Merkezi', html, []);

      const root = document.getElementById('modalBody');
      if (!root) return;
      root.querySelectorAll('.po-mhub-act').forEach((b) => {
        b.onclick = async () => {
          b.disabled = true;
          try {
            const res = await api(`/api/model-hub/models/${encodeURIComponent(b.dataset.mid)}/activate`, { method: 'POST', body: {} });
            toast(
              isEn
                ? `${res.activated?.label || 'Local model'} added to Chat & Team model picker!`
                : `${res.activated?.label || 'Yerel model'} Sohbet ve Ekip model seçicisine eklendi!`,
              'ok',
              3600
            );
            openModelHubModal();
          } catch (err) {
            if (window.poDiag) window.poDiag('model_hub_view', err);
            toast(err.message, 'err');
            b.disabled = false;
          }
        };
      });
      root.querySelectorAll('.po-mhub-route').forEach((b) => {
        b.onclick = async () => {
          const isSet = routing[b.dataset.role] === b.dataset.mid;
          try {
            await api('/api/model-hub/routing', {
              method: 'POST',
              body: { role: b.dataset.role, model_entry_id: isSet ? '' : b.dataset.mid },
            });
            openModelHubModal();
          } catch (err) {
            if (window.poDiag) window.poDiag('model_hub_view', err);
            toast(err.message, 'err');
          }
        };
      });
      root.querySelectorAll('.po-mhub-del').forEach((b) => {
        b.onclick = async () => {
          try {
            await api(`/api/model-hub/models/${encodeURIComponent(b.dataset.mid)}`, { method: 'DELETE' });
            toast(isEn ? 'Model removed.' : 'Model silindi.', 'ok');
            openModelHubModal();
          } catch (err) {
            if (window.poDiag) window.poDiag('model_hub_view', err);
            toast(err.message, 'err');
          }
        };
      });
      const addBtn = document.getElementById('_mhAddBtn');
      if (addBtn) {
        addBtn.onclick = async () => {
          const engine = document.getElementById('_mhEngine')?.value || 'ollama';
          const target = (document.getElementById('_mhTarget')?.value || '').trim();
          const body = {
            name: (document.getElementById('_mhName')?.value || '').trim(),
            engine,
            role: document.getElementById('_mhRole')?.value || 'general',
            model_id: (document.getElementById('_mhModelId')?.value || '').trim(),
            set_default_for_role: true,
          };
          if (engine === 'gguf_file') body.gguf_path = target;
          else body.endpoint = target;
          try {
            await api('/api/model-hub/models', { method: 'POST', body });
            toast(isEn ? 'Local model registered.' : 'Yerel model kaydedildi.', 'ok');
            openModelHubModal();
          } catch (err) {
            if (window.poDiag) window.poDiag('model_hub_view', err);
            toast(err.message, 'err');
          }
        };
      }
      const pullBtn = document.getElementById('_mhPullBtn');
      if (pullBtn) {
        pullBtn.onclick = async () => {
          const tag = (document.getElementById('_mhPullTag')?.value || '').trim();
          if (!tag) return;
          pullBtn.disabled = true;
          toast(isEn ? `Pulling ${tag}…` : `${tag} indiriliyor…`, 'info', 3500);
          try {
            await api('/api/model-hub/pull', { method: 'POST', body: { model: tag } });
            toast(isEn ? `Pulled ${tag}` : `${tag} indirildi.`, 'ok');
            openModelHubModal();
          } catch (err) {
            if (window.poDiag) window.poDiag('model_hub_view', err);
            toast(err.message, 'err');
            pullBtn.disabled = false;
          }
        };
      }
    }

    return { openModelHubModal };
  }

  window.POModelHubView = { create };
})();

/* PolyOffice Studio — Built-in HTML5 Canvas Image Annotation & Drawing Editor (v2.19.0)
 * Supports: Pen, Arrow, Rectangle, Circle, Highlighter, Text Stamp, Crop, Color Palette,
 * Brush Size, Undo Stack, Reset & High-DPI PNG export. Zero external dependencies, CSP-safe.
 */
(function (root) {
  'use strict';

  const COLORS = ['#ef4444', '#38bdf8', '#22c55e', '#facc15', '#f8fafc', '#0f172a'];

  function drawArrow(ctx, x1, y1, x2, y2, width) {
    const headLen = Math.max(12, width * 4);
    const angle = Math.atan2(y2 - y1, x2 - x1);
    ctx.beginPath();
    ctx.moveTo(x1, y1);
    ctx.lineTo(x2, y2);
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(x2, y2);
    ctx.lineTo(x2 - headLen * Math.cos(angle - Math.PI / 6), y2 - headLen * Math.sin(angle - Math.PI / 6));
    ctx.lineTo(x2 - headLen * Math.cos(angle + Math.PI / 6), y2 - headLen * Math.sin(angle + Math.PI / 6));
    ctx.closePath();
    ctx.fill();
  }

  function openAnnotator(opts) {
    const {
      imageUrl,
      filename = 'image.png',
      isEn = false,
      esc = (s) => String(s ?? ''),
      onSave,
    } = opts || {};

    const old = document.getElementById('poAnnotatorBackdrop');
    if (old) old.remove();

    const backdrop = document.createElement('div');
    backdrop.id = 'poAnnotatorBackdrop';
    backdrop.className = 'annot-backdrop';
    backdrop.setAttribute('role', 'dialog');
    backdrop.setAttribute('aria-modal', 'true');

    const tools = [
      { id: 'pen', ico: '✏', lbl: isEn ? 'Pen' : 'Kalem' },
      { id: 'arrow', ico: '↗', lbl: isEn ? 'Arrow' : 'Ok' },
      { id: 'rect', ico: '⬜', lbl: isEn ? 'Box' : 'Kutu' },
      { id: 'circle', ico: '⭕', lbl: isEn ? 'Circle' : 'Daire' },
      { id: 'highlighter', ico: '🖍', lbl: isEn ? 'Highlight' : 'Fosforlu' },
      { id: 'text', ico: 'T', lbl: isEn ? 'Text' : 'Metin' },
      { id: 'crop', ico: '✂', lbl: isEn ? 'Crop' : 'Kırp' },
    ];

    backdrop.innerHTML = `
      <div class="annot-shell">
        <div class="annot-head">
          <div class="annot-title">🎨 ${esc(isEn ? 'Edit & Annotate Image' : 'Görseli Düzenle & Üzerine Çiz')} — <span class="mono muted-sm">${esc(filename)}</span></div>
          <button type="button" class="icon-btn" id="_anClose" aria-label="Kapat">✕</button>
        </div>
        <div class="annot-toolbar">
          <div class="annot-tool-group" id="_anTools">
            ${tools.map((t, i) => `<button type="button" class="btn btn-sm ${i === 1 ? 'btn-primary' : 'btn-ghost'}" data-an-tool="${t.id}">${t.ico} ${esc(t.lbl)}</button>`).join('')}
          </div>
          <div class="annot-colors" id="_anColors">
            ${COLORS.map((c, i) => `<button type="button" class="annot-swatch ${i === 0 ? 'is-active' : ''}" data-an-color="${c}" style="background:${c};" aria-label="${c}"></button>`).join('')}
          </div>
          <label class="annot-size-lbl">
            <span>${esc(isEn ? 'Size' : 'Kalınlık')}</span>
            <input type="range" id="_anSize" min="2" max="16" value="4" />
          </label>
          <div class="annot-util-btns">
            <button type="button" class="btn btn-sm btn-ghost" id="_anUndo">↩ ${esc(isEn ? 'Undo' : 'Geri Al')}</button>
            <button type="button" class="btn btn-sm btn-ghost" id="_anReset">🗑 ${esc(isEn ? 'Reset' : 'Sıfırla')}</button>
          </div>
        </div>
        <div class="annot-stage" id="_anStage">
          <canvas id="_anCanvas" class="annot-canvas"></canvas>
        </div>
        <div class="annot-foot">
          <span class="muted-sm">${esc(isEn ? 'Draw arrows, boxes, highlights, text or crop; then save to update attachment.' : 'Ok, kutu, fosforlu çizim, metin veya kırpma yapıp kaydedin — güncellenmiş görsel sohbete eklenir.')}</span>
          <div class="annot-foot-btns">
            <button type="button" class="btn btn-ghost" id="_anCancel">${esc(isEn ? 'Cancel' : 'Vazgeç')}</button>
            <button type="button" class="btn btn-emerald" id="_anSave">✓ ${esc(isEn ? 'Save & Attach' : 'Kaydet & Ekle')}</button>
          </div>
        </div>
      </div>`;

    document.body.appendChild(backdrop);

    const canvas = backdrop.querySelector('#_anCanvas');
    const ctx = canvas.getContext('2d');
    let curTool = 'arrow';
    let curColor = COLORS[0];
    let curSize = 4;
    let baseImg = null;
    const undoStack = [];
    let drawing = false;
    let startX = 0;
    let startY = 0;
    let snapshotBeforeDrag = null;

    function pushUndo() {
      if (undoStack.length > 20) undoStack.shift();
      undoStack.push({
        w: canvas.width,
        h: canvas.height,
        data: ctx.getImageData(0, 0, canvas.width, canvas.height),
      });
    }

    function restoreBaseImage() {
      if (!baseImg) return;
      const maxDim = 1920;
      let w = baseImg.naturalWidth || baseImg.width || 800;
      let h = baseImg.naturalHeight || baseImg.height || 600;
      if (w > maxDim || h > maxDim) {
        const scale = maxDim / Math.max(w, h);
        w = Math.round(w * scale);
        h = Math.round(h * scale);
      }
      canvas.width = w;
      canvas.height = h;
      ctx.clearRect(0, 0, w, h);
      ctx.drawImage(baseImg, 0, 0, w, h);
      undoStack.length = 0;
    }

    const img = new Image();
    img.crossOrigin = 'anonymous';
    img.onload = () => {
      baseImg = img;
      restoreBaseImage();
    };
    img.onerror = () => {
      canvas.width = 720;
      canvas.height = 420;
      ctx.fillStyle = '#0f172a';
      ctx.fillRect(0, 0, 720, 420);
    };
    img.src = imageUrl;

    function canvasPoint(ev) {
      const rect = canvas.getBoundingClientRect();
      const sx = canvas.width / Math.max(1, rect.width);
      const sy = canvas.height / Math.max(1, rect.height);
      const cx = ev.touches ? ev.touches[0].clientX : ev.clientX;
      const cy = ev.touches ? ev.touches[0].clientY : ev.clientY;
      return { x: (cx - rect.left) * sx, y: (cy - rect.top) * sy };
    }

    function applyStrokeStyle() {
      ctx.strokeStyle = curColor;
      ctx.fillStyle = curColor;
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      if (curTool === 'highlighter') {
        ctx.globalAlpha = 0.32;
        ctx.lineWidth = Math.max(14, curSize * 4);
      } else {
        ctx.globalAlpha = 1.0;
        ctx.lineWidth = Math.max(2, curSize * (canvas.width > 1200 ? 1.5 : 1));
      }
    }

    function onPointerDown(ev) {
      ev.preventDefault();
      const pt = canvasPoint(ev);
      if (curTool === 'text') {
        const txt = window.prompt(isEn ? 'Enter annotation text:' : 'Görsel üzerine eklenecek metin:');
        if (txt && txt.trim()) {
          pushUndo();
          ctx.save();
          const fontPx = Math.max(18, curSize * 5);
          ctx.font = `700 ${fontPx}px system-ui, -apple-system, sans-serif`;
          const m = ctx.measureText(txt.trim());
          ctx.fillStyle = 'rgba(2, 6, 23, 0.78)';
          ctx.fillRect(pt.x - 6, pt.y - fontPx, m.width + 12, fontPx + 10);
          ctx.fillStyle = curColor;
          ctx.fillText(txt.trim(), pt.x, pt.y);
          ctx.restore();
        }
        return;
      }
      pushUndo();
      drawing = true;
      startX = pt.x;
      startY = pt.y;
      snapshotBeforeDrag = ctx.getImageData(0, 0, canvas.width, canvas.height);
      if (curTool === 'pen' || curTool === 'highlighter') {
        ctx.save();
        applyStrokeStyle();
        ctx.beginPath();
        ctx.moveTo(pt.x, pt.y);
      }
    }

    function onPointerMove(ev) {
      if (!drawing) return;
      ev.preventDefault();
      const pt = canvasPoint(ev);
      if (curTool === 'pen' || curTool === 'highlighter') {
        ctx.lineTo(pt.x, pt.y);
        ctx.stroke();
        return;
      }
      if (snapshotBeforeDrag) {
        ctx.putImageData(snapshotBeforeDrag, 0, 0);
      }
      ctx.save();
      applyStrokeStyle();
      if (curTool === 'arrow') {
        drawArrow(ctx, startX, startY, pt.x, pt.y, ctx.lineWidth);
      } else if (curTool === 'rect') {
        ctx.strokeRect(startX, startY, pt.x - startX, pt.y - startY);
      } else if (curTool === 'circle') {
        const rx = Math.abs(pt.x - startX) / 2;
        const ry = Math.abs(pt.y - startY) / 2;
        const cx = (startX + pt.x) / 2;
        const cy = (startY + pt.y) / 2;
        ctx.beginPath();
        ctx.ellipse(cx, cy, Math.max(1, rx), Math.max(1, ry), 0, 0, Math.PI * 2);
        ctx.stroke();
      } else if (curTool === 'crop') {
        ctx.strokeStyle = '#38bdf8';
        ctx.lineWidth = 2;
        ctx.setLineDash([6, 4]);
        ctx.strokeRect(startX, startY, pt.x - startX, pt.y - startY);
      }
      ctx.restore();
    }

    function onPointerUp(ev) {
      if (!drawing) return;
      drawing = false;
      if (curTool === 'pen' || curTool === 'highlighter') {
        ctx.restore();
      } else if (curTool === 'crop' && snapshotBeforeDrag) {
        const pt = canvasPoint(ev.changedTouches ? { clientX: ev.changedTouches[0].clientX, clientY: ev.changedTouches[0].clientY } : ev);
        ctx.putImageData(snapshotBeforeDrag, 0, 0);
        const x = Math.max(0, Math.min(startX, pt.x));
        const y = Math.max(0, Math.min(startY, pt.y));
        const w = Math.round(Math.abs(pt.x - startX));
        const h = Math.round(Math.abs(pt.y - startY));
        if (w >= 24 && h >= 24) {
          const cropped = ctx.getImageData(x, y, Math.min(w, canvas.width - x), Math.min(h, canvas.height - y));
          canvas.width = cropped.width;
          canvas.height = cropped.height;
          ctx.putImageData(cropped, 0, 0);
        }
      }
      snapshotBeforeDrag = null;
    }

    canvas.addEventListener('mousedown', onPointerDown);
    window.addEventListener('mousemove', onPointerMove);
    window.addEventListener('mouseup', onPointerUp);
    canvas.addEventListener('touchstart', onPointerDown, { passive: false });
    canvas.addEventListener('touchmove', onPointerMove, { passive: false });
    canvas.addEventListener('touchend', onPointerUp);

    function cleanup() {
      window.removeEventListener('mousemove', onPointerMove);
      window.removeEventListener('mouseup', onPointerUp);
      backdrop.remove();
    }

    backdrop.querySelectorAll('[data-an-tool]').forEach((b) => {
      b.onclick = () => {
        curTool = b.dataset.anTool;
        backdrop.querySelectorAll('[data-an-tool]').forEach((x) => {
          x.classList.toggle('btn-primary', x === b);
          x.classList.toggle('btn-ghost', x !== b);
        });
      };
    });
    backdrop.querySelectorAll('[data-an-color]').forEach((b) => {
      b.onclick = () => {
        curColor = b.dataset.anColor;
        backdrop.querySelectorAll('[data-an-color]').forEach((x) => x.classList.toggle('is-active', x === b));
      };
    });
    backdrop.querySelector('#_anSize').oninput = (e) => {
      curSize = Number(e.target.value || 4);
    };
    backdrop.querySelector('#_anUndo').onclick = () => {
      const prev = undoStack.pop();
      if (!prev) return;
      canvas.width = prev.w;
      canvas.height = prev.h;
      ctx.putImageData(prev.data, 0, 0);
    };
    backdrop.querySelector('#_anReset').onclick = restoreBaseImage;
    backdrop.querySelector('#_anClose').onclick = cleanup;
    backdrop.querySelector('#_anCancel').onclick = cleanup;
    backdrop.querySelector('#_anSave').onclick = async () => {
      const saveBtn = backdrop.querySelector('#_anSave');
      saveBtn.disabled = true;
      try {
        const dataUrl = canvas.toDataURL('image/png');
        if (typeof onSave === 'function') {
          await onSave(dataUrl);
        }
        cleanup();
      } catch (err) {
        saveBtn.disabled = false;
      }
    };
  }

  const exportsObj = { COLORS, open: openAnnotator };
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = exportsObj;
  }
  if (root) {
    root.PolyOfficeAnnotator = exportsObj;
  }
})(typeof window !== 'undefined' ? window : globalThis);

/* PolyOffice Studio — Online Web Speech + Offline MediaRecorder Voice Dictation Fallback */
(() => {
  'use strict';

  function bind({ btn, input, api, toast, autoSize, curLang }) {
    if (!btn) return;
    let voiceRec = null;
    let mediaRec = null;
    let mediaChunks = [];
    let mediaStream = null;
    let startingOffline = false;

    const cleanupStream = () => {
      if (mediaStream) {
        try { mediaStream.getTracks().forEach((t) => t.stop()); } catch (err) { if (window.poDiag) window.poDiag('voice_recorder', err); }
      }
      mediaRec = null;
      mediaStream = null;
      btn.classList.remove('is-recording');
    };

    const stopOffline = () => {
      if (mediaRec && mediaRec.state !== 'inactive') {
        try {
          mediaRec.stop();
          return;
        } catch (err) {
          if (window.poDiag) window.poDiag('voice_recorder', err);
        }
      }
      cleanupStream();
    };

    const startOfflineFallback = async (isEn) => {
      if (startingOffline || mediaRec) return;
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === 'undefined') {
        toast(isEn ? 'Microphone recording is unavailable in this browser.' : 'Bu tarayıcıda mikrofon kaydı kullanılamıyor.', 'warn');
        return;
      }
      startingOffline = true;
      try {
        mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
        mediaChunks = [];
        const recInst = new MediaRecorder(mediaStream);
        mediaRec = recInst;
        recInst.ondataavailable = (ev) => {
          if (ev.data && ev.data.size > 0) mediaChunks.push(ev.data);
        };
        recInst.onerror = (ev) => {
          if (window.poDiag) window.poDiag('voice_recorder', ev?.error || ev);
          cleanupStream();
          toast(isEn ? 'Audio recording error occurred.' : 'Ses kaydı sırasında hata oluştu.', 'err');
        };
        recInst.onstop = async () => {
          const mime = recInst.mimeType || 'audio/webm';
          const blob = new Blob(mediaChunks, { type: mime });
          cleanupStream();
          if (!blob.size) return;
          toast(isEn ? 'Transcribing locally…' : 'Yerel ses çözümleniyor…', 'info', 2200);
          try {
            const b64 = await new Promise((resolve, reject) => {
              const r = new FileReader();
              r.onload = () => resolve(String(r.result || ''));
              r.onerror = () => reject(new Error('FileReader error'));
              r.readAsDataURL(blob);
            });
            const ext = mime.includes('ogg') ? 'ogg' : mime.includes('mp4') ? 'm4a' : 'webm';
            const res = await api('/api/voice/transcribe', {
              method: 'POST',
              body: { audio_base64: b64, filename: `voice.${ext}`, lang: isEn ? 'en' : 'tr' },
            });
            if (res && res.ok && res.text && input) {
              const prev = input.value.trim();
              input.value = prev ? `${prev} ${res.text}` : res.text;
              if (autoSize) autoSize();
              input.focus();
              toast(isEn ? 'Voice transcribed locally.' : 'Ses yerelde yazıya çevrildi.', 'ok', 2000);
            } else {
              toast(res?.error || (isEn ? 'Local transcription unavailable.' : 'Yerel ses çözümleme kullanılamıyor.'), 'warn', 4200);
            }
          } catch (err) {
            if (window.poDiag) window.poDiag('voice_recorder', err);
            toast(err.message || (isEn ? 'Voice transcription failed.' : 'Ses çözümleme başarısız.'), 'err');
          }
        };
        btn.classList.add('is-recording');
        recInst.start();
        toast(isEn ? '🎙 Offline recording… click mic again to stop' : '🎙 Çevrimdışı kayıt… bitirmek için mikrofona tekrar tıkla', 'info', 3000);
      } catch (err) {
        if (window.poDiag) window.poDiag('voice_recorder', err);
        cleanupStream();
        toast(isEn ? 'Microphone permission denied.' : 'Mikrofon izni alınamadı.', 'warn');
      } finally {
        startingOffline = false;
      }
    };

    btn.onclick = () => {
      const isEn = Boolean(curLang && curLang() === 'en');
      if (mediaRec) {
        stopOffline();
        return;
      }
      if (voiceRec) {
        try { voiceRec.stop(); } catch (err) { if (window.poDiag) window.poDiag('voice_recorder', err); }
        voiceRec = null;
        btn.classList.remove('is-recording');
        return;
      }
      const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!SpeechRec || navigator.onLine === false) {
        startOfflineFallback(isEn);
        return;
      }
      const rec = new SpeechRec();
      rec.lang = isEn ? 'en-US' : 'tr-TR';
      rec.interimResults = false;
      rec.continuous = false;
      rec.onstart = () => {
        btn.classList.add('is-recording');
        toast(isEn ? '🎙 Listening… speak now' : '🎙 Dinleniyor… konuşabilirsiniz', 'info', 2200);
      };
      rec.onresult = (ev) => {
        const transcript = Array.from(ev.results || [])
          .map((r) => r[0]?.transcript || '')
          .join(' ')
          .trim();
        if (transcript && input) {
          const prev = input.value.trim();
          input.value = prev ? `${prev} ${transcript}` : transcript;
          if (autoSize) autoSize();
          input.focus();
        }
      };
      rec.onerror = (ev) => {
        btn.classList.remove('is-recording');
        voiceRec = null;
        if (ev && (ev.error === 'network' || ev.error === 'service-not-allowed')) {
          startOfflineFallback(isEn);
        }
      };
      rec.onend = () => {
        btn.classList.remove('is-recording');
        voiceRec = null;
      };
      voiceRec = rec;
      try {
        rec.start();
      } catch (err) {
        if (window.poDiag) window.poDiag('voice_recorder', err);
        voiceRec = null;
        btn.classList.remove('is-recording');
        startOfflineFallback(isEn);
      }
    };
  }

  window.POVoiceRecorder = { bind };
})();

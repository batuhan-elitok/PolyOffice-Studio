(() => {
  'use strict';
  const form = document.getElementById('pinForm');
  const input = document.getElementById('pinInput');
  const btn = document.getElementById('pinSubmit');
  const msg = document.getElementById('pinMsg');
  if (!form || !input || !btn || !msg) return;

  const setMsg = (text, kind) => {
    msg.textContent = text || '';
    msg.className = 'pin-msg' + (kind ? ' is-' + kind : '');
  };

  input.addEventListener('input', () => {
    const clean = input.value.replace(/\D+/g, '').slice(0, 6);
    if (input.value !== clean) input.value = clean;
    if (msg.textContent) setMsg('', '');
  });

  form.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const pin = (input.value || '').replace(/\D+/g, '');
    if (pin.length !== 6) {
      setMsg('Lütfen bilgisayardaki 6 haneli PIN kodunu girin.', 'err');
      input.focus();
      return;
    }
    btn.disabled = true;
    setMsg('Doğrulanıyor...', 'info');
    try {
      const resp = await fetch('/api/remote/pin-login', {
        method: 'POST',
        credentials: 'same-origin',
        headers: {
          'Content-Type': 'application/json',
          'X-PolyOffice-Client': 'web-ui',
        },
        body: JSON.stringify({ pin }),
      });
      const data = await resp.json().catch(() => ({}));
      if (resp.ok && data.ok) {
        setMsg('Giriş başarılı, PolyOffice Studio açılıyor...', 'ok');
        window.location.replace('/');
        return;
      }
      if (resp.status === 429) {
        const wait = Number(data.retry_after || 0);
        const mins = wait > 60 ? `${Math.ceil(wait / 60)} dk` : `${Math.max(1, wait)} sn`;
        setMsg(
          data.error || `Çok fazla hatalı deneme. Güvenlik kilidi aktif (${mins}).`,
          'err'
        );
      } else {
        setMsg(data.error || 'PIN hatalı. Bilgisayardaki kodu kontrol edin.', 'err');
      }
      input.value = '';
      input.focus();
    } catch {
      setMsg('Bağlantı kurulamadı. Tünelin açık olduğundan emin olun.', 'err');
    } finally {
      btn.disabled = false;
    }
  });

  input.focus();
})();

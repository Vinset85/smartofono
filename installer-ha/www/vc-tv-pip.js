/* Videocitofono — picture-in-picture sulle Android TV.
 *
 * Quando parte una chiamata, i tablet vanno sulla view Conversazione.
 * Sulle Android TV (Fully, Companion, Chrome) la stessa card di chiamata
 * compare in un riquadro in basso a destra, sopra la dashboard gia' aperta.
 * Alla risposta il riquadro passa a schermo intero. A fine chiamata si chiude
 * e la dashboard sotto resta dov'era.
 *
 * Riconoscimento: user agent da Android TV / Google TV / Fire TV / Shield /
 * BRAVIA / Mi Box. Forzatura sul dispositivo:
 *   localStorage.setItem('vc-tv-pip', '1')   attiva
 *   localStorage.setItem('vc-tv-pip', '0')   disattiva
 *
 * Identity LiveKit `tv-*`: finche' non si risponde non pubblica tracce, quindi
 * non chiude la chiamata sugli altri dispositivi.
 */
(function () {
  'use strict';

  if (window.vcTvPip) return;

  const CALL_ENTITY = 'binary_sensor.stato_chiamata_videocitofono';
  const TV_UA = /Android TV|BRAVIA|AFT[A-Z0-9]+|Chromecast|CrKey|Google ?TV|Leanback|Nexus Player|SHIELD|MiBOX|MIBOX|MiTV-|ADT-|Fire TV|Smart-?TV|HbbTV|BeyondTV/i;

  function isAndroidTv() {
    try {
      const force = localStorage.getItem('vc-tv-pip');
      if (force === '0') return false;
      if (force === '1') return true;
    } catch (_) {}
    const ua = navigator.userAgent || '';
    return /Android/i.test(ua) && TV_UA.test(ua);
  }

  let panel = null;
  let opening = null;
  let generation = 0;
  let hassTimer = null;

  function hassNow() {
    const ha = document.querySelector('home-assistant');
    return (ha && ha.hass) || null;
  }

  function ensureStyle() {
    if (document.getElementById('vc-tv-pip-style')) return;
    const s = document.createElement('style');
    s.id = 'vc-tv-pip-style';
    s.textContent = [
      '#vc-tv-pip {',
      '  position: fixed; right: 24px; bottom: 24px; z-index: 2147483000;',
      '  width: min(42vw, 640px); height: min(38vh, 420px);',
      '  background: #000; border-radius: 16px; overflow: hidden;',
      '  box-shadow: 0 12px 40px rgba(0,0,0,.55);',
      '  border: 2px solid rgba(255,255,255,.22);',
      '}',
      '#vc-tv-pip.is-full {',
      '  inset: 0; right: 0; bottom: 0; width: auto; height: auto;',
      '  border-radius: 0; border: none;',
      '}',
      '#vc-tv-pip .vc-tv-pip-frame,',
      '#vc-tv-pip vc-livekit-call-v3 {',
      '  display: block; width: 100%; height: 100%;',
      '}',
    ].join('\n');
    document.head.appendChild(s);
  }

  function ensureCallCard() {
    if (customElements.get('vc-livekit-call-v3')) return Promise.resolve();
    return new Promise((resolve, reject) => {
      const s = document.createElement('script');
      s.src = '/local/vc-livekit-call.js?v=' + Date.now();
      s.onload = () => {
        if (customElements.get('vc-livekit-call-v3')) resolve();
        else reject(new Error('vc-livekit-call-v3 non registrata'));
      };
      s.onerror = () => reject(new Error('vc-livekit-call.js'));
      document.head.appendChild(s);
    });
  }

  function wakeScreen() {
    try {
      if (!window.fully) return;
      if (typeof fully.stopScreensaver === 'function') fully.stopScreensaver();
      if (typeof fully.turnScreenOn === 'function') fully.turnScreenOn();
    } catch (_) {}
  }

  function focusAnswer(card) {
    let n = 0;
    const t = setInterval(() => {
      n += 1;
      try {
        const root = card.shadowRoot;
        const btn = root && (root.getElementById('btn-answer-video')
          || root.getElementById('btn-answer-audio'));
        if (btn && !btn.disabled) {
          btn.focus();
          clearInterval(t);
        }
      } catch (_) {}
      if (n > 20) clearInterval(t);
    }, 300);
  }

  function pushHass(card) {
    const hass = hassNow();
    if (hass) card.hass = hass;
  }

  function close() {
    generation += 1;
    opening = null;
    if (hassTimer) {
      clearInterval(hassTimer);
      hassTimer = null;
    }
    const p = panel;
    panel = null;
    if (p && p.parentNode) p.parentNode.removeChild(p);
  }

  function open() {
    if (!isAndroidTv()) return Promise.resolve();
    if (panel && panel.isConnected) return Promise.resolve();
    if (location.pathname.indexOf('/conversazione') !== -1) return Promise.resolve();
    if (opening) return opening;
    const gen = generation;
    const job = ensureCallCard().then(() => {
      if (gen !== generation) return;
      if (panel && panel.isConnected) return;
      if (location.pathname.indexOf('/conversazione') !== -1) return;
      ensureStyle();
      wakeScreen();
      const host = document.createElement('div');
      host.id = 'vc-tv-pip';
      const frame = document.createElement('div');
      frame.className = 'vc-tv-pip-frame';
      const card = document.createElement('vc-livekit-call-v3');
      card.setConfig({
        pip: true,
        identity_prefix: 'tv',
        room: 'videocitofono',
        open_door_script: 'script.videocitofono_apri_porta',
        hangup_script: 'script.videocitofono_chiudi',
      });
      card.addEventListener('vc-pip-answered', () => {
        if (panel) panel.classList.add('is-full');
        const wrap = card.shadowRoot && card.shadowRoot.querySelector('.wrap');
        if (wrap) wrap.classList.add('pip-live');
      });
      card.addEventListener('vc-pip-close', () => close());
      frame.appendChild(card);
      host.appendChild(frame);
      document.body.appendChild(host);
      panel = host;
      pushHass(card);
      hassTimer = setInterval(() => pushHass(card), 1000);
      focusAnswer(card);
    }).catch((e) => {
      console.warn('[vc-tv-pip]', e);
    }).finally(() => {
      if (opening === job) opening = null;
    });
    opening = job;
    return job;
  }

  function watch() {
    if (!isAndroidTv()) return;
    let last = null;
    let subscribed = false;
    const apply = (on) => {
      if (on === last) return;
      last = on;
      if (on) open();
      else close();
    };
    const read = () => {
      const hass = hassNow();
      if (!hass || !hass.states) return;
      const st = hass.states[CALL_ENTITY];
      apply(!!(st && st.state === 'on'));
      if (subscribed || !hass.connection || !hass.connection.subscribeEvents) return;
      subscribed = true;
      try {
        hass.connection.subscribeEvents((ev) => {
          const data = ev && ev.data;
          if (!data || data.entity_id !== CALL_ENTITY) return;
          const ns = data.new_state;
          apply(!!(ns && ns.state === 'on'));
        }, 'state_changed');
      } catch (_) {
        subscribed = false;
      }
    };
    read();
    setInterval(read, 1000);
  }

  window.vcTvPip = { isAndroidTv: isAndroidTv, open: open, close: close };

  function boot() {
    if (!document.querySelector('home-assistant')) {
      setTimeout(boot, 400);
      return;
    }
    watch();
  }
  boot();
})();

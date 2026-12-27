"""Riconoscimento facciale automatico, avviato dal movimento.

Se la home e' attiva e non c'e' una chiamata in corso, guarda per qualche
secondo se davanti c'e' una persona registrata e apre senza che tocchi
"Volto". Le regole di apertura (votazione e battito di ciglia) sono quelle di
`face_verify`, le stesse della schermata Volto.

Configurazione (`face_recognition.auto_recognize`):
    enabled: false
    max_seconds: 6         durata della scansione
    cooldown_sec: 30       pausa dopo una scansione con un volto
    require_liveness: true
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Optional

from modules import face_verify as fv

LOG = logging.getLogger(__name__)

# Senza nessun volto la scansione finisce prima e la pausa e' breve: un falso
# movimento non deve far aspettare chi arriva subito dopo.
VUOTO_SEC = 4.0
PAUSA_VUOTO_SEC = 8.0


def _frame_rgb(sess):
    """Picamera2 "RGB888" consegna i canali in ordine BGR; il motore vuole RGB."""
    bgr = sess.capture("face")
    return None if bgr is None else bgr[..., ::-1].copy()


class AutoFaceScanner:
    def __init__(self, app,
                 cfg: Optional[dict] = None) -> None:
        # `app` puo' essere l'istanza App (preferito) oppure un AppContext.
        # Risolve sm/face/mqtt/ha/record_open in modo difensivo.
        self.app = app
        cfg = cfg or {}
        self.enabled = bool(cfg.get("enabled", False))
        self.max_seconds = float(cfg.get("max_seconds", 6.0))
        self.cooldown_sec = float(cfg.get("cooldown_sec", 30.0))
        self.require_liveness = bool(cfg.get("require_liveness", True))
        self.scan_hz = float(cfg.get("scan_hz", 5.0))
        # Attesa massima del battito di ciglia dopo che l'identita' e' certa.
        self.blink_window_sec = float(cfg.get("blink_window_sec", 6.0))
        self._lock = threading.Lock()
        self._pausa_fino = 0.0
        self._running = False

    def is_running(self) -> bool:
        return self._running

    def _sm_current(self) -> str:
        try:
            return getattr(self.app.sm, "current", "")
        except Exception:
            return ""

    def trigger(self) -> bool:
        """Innesca uno scan se cooldown rispettato e contesto OK.
        Ritorna True se lo scan e' stato avviato."""
        if not self.enabled:
            return False
        with self._lock:
            if self._running or time.monotonic() < self._pausa_fino:
                return False
            if self._sm_current() != "home":
                return False
            self._running = True
        threading.Thread(target=self._run, name="auto-face", daemon=True).start()
        return True

    def _run(self) -> None:
        face = getattr(self.app, "face", None)
        if face is None or not getattr(face, "engine_name", "disabled") in ("arcface", "dlib"):
            self._running = False
            return
        sess = None
        paused_go2rtc = False
        pausa = self.cooldown_sec
        try:
            from modules.go2rtc_control import pause_for_camera, resume_after_camera
            from modules.camera_session import PicamSession  # type: ignore
            pause_for_camera("auto_face")
            paused_go2rtc = True
            sess = PicamSession.instance()
            if not sess.acquire("face"):
                LOG.info("auto_face: PicamSession.acquire(face) FAIL")
                return
            if not self._scansione(sess, face):
                pausa = min(pausa, PAUSA_VUOTO_SEC)
        except Exception as e:
            LOG.warning("auto_face err: %s", e)
        finally:
            try:
                sm = getattr(self.app, "sm", None)
                cur = getattr(sm, "current", "") if sm else ""
                if sess is not None and cur not in ("face", "calling", "conversation"):
                    try:
                        mcfg = (getattr(self.app, "cfg", {}) or {}).get("motion", {})
                        if mcfg.get("source") == "picamera":
                            sess.acquire("motion")
                        else:
                            sess.release()
                    except Exception:
                        pass
            except Exception:
                pass
            if paused_go2rtc:
                resume_after_camera("auto_face")
            self._pausa_fino = time.monotonic() + pausa
            self._running = False

    def _scansione(self, sess, face) -> bool:
        """Apre se riconosce qualcuno. Ritorna False se non c'era nessuno."""
        cfg = dict((getattr(self.app, "cfg", None) or {}).get(
            "face_recognition") or {})
        ver = fv.FaceVerifier(face, cfg, self.require_liveness, self.scan_hz)
        LOG.info("auto_face: scan avviato (max=%.1fs battito=%s voti=%d)",
                 self.max_seconds, self.require_liveness, ver.richiesti)
        inizio = time.monotonic()
        fine = inizio + self.max_seconds
        attesa = False
        while time.monotonic() < fine and self._sm_current() in ("home", "screensaver"):
            rgb = _frame_rgb(sess)
            if rgb is None:
                time.sleep(0.05)
                continue
            if not ver.frame(rgb):
                continue
            if ver.stato == fv.OK:
                m = ver.match
                LOG.info("auto_face: APRO nome=%s dist=%.3f margine=%.3f dopo %.1fs (%s)",
                         m["nome"], float(m.get("distance") or -1),
                         float(m.get("margin") or -1),
                         time.monotonic() - inizio, ver.diagnosi())
                self._open_door(m, ver.battiti)
                return True
            if ver.stato == fv.NON_DISPONIBILE:
                LOG.warning("auto_face: battito di ciglia non misurabile, non apro")
                return True
            if ver.stato == fv.BATTITO and not attesa:
                attesa = True
                fine = max(fine, time.monotonic() + self.blink_window_sec)
                LOG.info("auto_face: %s riconosciuto, attendo il battito di ciglia",
                         ver.match["nome"])
            if not ver.n_volti and time.monotonic() - inizio >= VUOTO_SEC:
                break
        LOG.info("auto_face: nessuna apertura dopo %.1fs (%s)",
                 time.monotonic() - inizio, ver.diagnosi())
        return ver.n_volti > 0

    def _open_door(self, match: dict, battiti: Optional[int] = None) -> None:
        nome = match.get("nome", "")
        scope = match.get("apre", "porta")
        ctx = getattr(self.app, "ctx", None)
        if ctx is not None:
            ctx.open_access(
                method="face_auto", user=nome, scope=scope,
                distance=float(match.get("distance", -1)),
                liveness_blinks=battiti,
            )
        LOG.info("auto_face: aperto scope=%s nome=%s", scope, nome)
        # UI feedback (deve girare sul thread di Kivy): mostra la stessa
        # schermata "Porta aperta / Cancello aperto" del flusso manuale,
        # con saluto personalizzato e TTS dopo il suono di successo.
        try:
            self._schedule_ui_feedback(nome, scope, match.get("genere", ""))
        except Exception as e:
            LOG.debug("auto_face ui feedback err: %s", e)

    def _schedule_ui_feedback(self, nome: str, scope: str, genere: str) -> None:
        try:
            from kivy.clock import Clock  # type: ignore
        except Exception:
            return
        Clock.schedule_once(
            lambda *_: self._show_result(nome, scope, genere), 0)

    def _show_result(self, nome: str, scope: str, genere: str) -> None:
        sm = getattr(self.app, "sm", None)
        if sm is None:
            return
        # Se siamo in screensaver, prima riportiamo a home (come fa il
        # wake da motion) cosi' la transizione a "result" e' coerente.
        try:
            if sm.current == "screensaver":
                sm.current = "home"
        except Exception:
            pass
        nome_h = (nome or "").replace("_", " ")
        saluto = ""
        try:
            from modules.greetings import build_greeting  # type: ignore
            saluto = build_greeting(nome_h, (genere or "").upper()) if nome_h else ""
        except Exception:
            saluto = (f"Bentornato {nome_h}" if nome_h else "")
        try:
            result = sm.get_screen("result")
            titolo = "Cancello aperto" if scope == "cancello" else "Porta aperta"
            image = "" if scope == "cancello" else "assets/door_open.png"
            result.mostra_risultato(success=True, titolo=titolo,
                                    dettaglio=saluto, image_source=image)
            sm.current = "result"
        except Exception as e:
            LOG.warning("auto_face transition result err: %s", e)
            return
        # Suono + TTS (saluto dopo la fine del WAV di successo)
        ctx = getattr(self.app, "ctx", None)
        sound = getattr(ctx, "sound", None) if ctx is not None else None
        tts = getattr(ctx, "tts", None) if ctx is not None else None
        try:
            if sound is not None:
                if saluto and tts is not None:
                    sound.play("success",
                               on_end=lambda t=saluto: tts.speak(t),
                               on_end_gap=0.25)
                else:
                    sound.play("success")
        except Exception as e:
            LOG.debug("auto_face sound/tts err: %s", e)

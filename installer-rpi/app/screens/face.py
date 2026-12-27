"""Schermata Riconoscimento Facciale.

Funzionalita':
- Apre dedicata picamera2 a 640x480 SOLO mentre lo schermo e' attivo
  (al cambio screen la camera viene rilasciata cosi' LiveKit/motion possono
  riusarla senza conflitti).
- Mostra il preview della camera sotto un overlay AR: sagoma ovale per
  centrare il volto + linea di scansione orizzontale animata + 4 corner
  brackets stile fotocamera AR.
- Verifica il volto (`modules/face_verify`) in un thread di background, cosi'
  il rendering UI resta fluido.
- Quando la persona e' riconosciuta e ha battuto le ciglia apre la porta e
  mostra la schermata 'Porta aperta' con saluto personalizzato.
"""
from __future__ import annotations

import logging
import threading
import math
import time
from typing import Optional

from kivy.animation import Animation
from kivy.clock import Clock
from kivy.graphics import Color, Line
from kivy.graphics.texture import Texture
from kivy.properties import BooleanProperty, NumericProperty, StringProperty
from kivy.uix.widget import Widget

from .bg_screen import BgScreen
from modules import face_verify as fv
from modules.greetings import build_greeting

LOG = logging.getLogger(__name__)

# Luminosita' media (0-255) sotto cui la camera non distingue un viso.
BUIO = 40.0

_PREVIEW_W = 640
_PREVIEW_H = 480
_PREVIEW_FPS = 20.0  # il massimo della camera in modo "face"
_SCAN_HZ = 5.0  # riconoscimenti al secondo (gli occhi si leggono su ogni frame)


class FaceMeshOverlay(Widget):
    """Overlay scansione minimal:
    - Ovale con contorno bianco (sagoma guida)
    - Linea orizzontale arancione che scorre lentamente top->bottom
      simulando la scansione. La linea e' lunga quanto la corda
      orizzontale dell'ovale a quella altezza, cosi' resta visivamente
      contenuta dentro la sagoma.
    L'animazione e' pilotata da `phase` (0..1, ~3.5s loop top->down).
    """

    phase = NumericProperty(0.0)  # 0 = top, 1 = bottom
    scanning = BooleanProperty(False)
    face_detected = BooleanProperty(False)

    def __init__(self, **kw):
        super().__init__(**kw)
        self.bind(pos=self._redraw, size=self._redraw,
                  phase=self._redraw,
                  scanning=self._redraw, face_detected=self._redraw)

    def _redraw(self, *_):
        self.canvas.clear()
        if self.width <= 0 or self.height <= 0:
            return
        cx, cy = self.center_x, self.center_y
        # Footprint ovale: 64% W x 64% H, centrato.
        ow, oh = self.width * 0.64, self.height * 0.64
        ox, oy = cx - ow / 2.0, cy - oh / 2.0
        a = ow / 2.0
        b = oh / 2.0

        with self.canvas:
            # Sagoma ovale: bianco se in scansione/idle, verde se rilevato
            if self.face_detected:
                Color(0.20, 0.95, 0.65, 0.95)
            else:
                Color(1.0, 1.0, 1.0, 0.85)
            Line(ellipse=(ox, oy, ow, oh), width=2.6)

            # Linea di scansione arancione (mostrata solo durante scan
            # attivo, nascosta quando il volto e' stato riconosciuto).
            if self.scanning and not self.face_detected:
                # phase 0 = top dell'ovale, 1 = bottom dell'ovale.
                yp = oy + oh * (1.0 - self.phase)
                # Larghezza della corda orizzontale dell'ellisse a quota yp:
                # x = a * sqrt(1 - ((yp - cy) / b)^2)
                t = (yp - cy) / b
                if -1.0 <= t <= 1.0:
                    half = a * math.sqrt(max(0.0, 1.0 - t * t))
                else:
                    half = 0.0
                # Riduco di 4px per non sovrapporsi al contorno.
                half = max(0.0, half - 4.0)
                if half > 1.0:
                    x1, x2 = cx - half, cx + half
                    # Glow morbido sotto la linea principale
                    Color(1.0, 0.55, 0.10, 0.18)
                    Line(points=[x1, yp, x2, yp], width=8.0)
                    # Linea principale arancione
                    Color(1.0, 0.55, 0.10, 0.95)
                    Line(points=[x1, yp, x2, yp], width=2.2)


class FaceScreen(BgScreen):
    stato = StringProperty("Inquadra il volto")
    # phase: 0..1 ciclico, ~1.6s. Pilota l'espansione degli anelli concentrici.
    phase = NumericProperty(0.0)
    scanning = BooleanProperty(False)
    face_detected = BooleanProperty(False)
    # True quando il primo frame live e' stato blittato: prima di allora
    # mostriamo la cover "Avvio riconoscimento facciale" e teniamo nascosto
    # il preview (che altrimenti mostrerebbe il frame della sessione prec.).
    cam_ready = BooleanProperty(False)
    # 0..1: al buio lo schermo diventa bianco e illumina il viso.
    luce = NumericProperty(0.0)

    def __init__(self, app_ctx, bg_source: str | None = None, **kw):
        super().__init__(bg_source=bg_source, **kw)
        self.app_ctx = app_ctx
        self._t0 = 0.0
        self._preview_ev = None
        self._timeout_ev = None
        self._phase_anim: Optional[Animation] = None
        # Camera capture in thread proprio (snapshot piu' recente esposto)
        self._cap_thread: Optional[threading.Thread] = None
        self._cap_stop: Optional[threading.Event] = None
        self._cap_lock = threading.Lock()
        self._latest_frame = None  # numpy BGR
        self._submitting = False
        self._verificatore: Optional[fv.FaceVerifier] = None
        self._scan_stop = threading.Event()
        self._borderline_logged = False
        self._consec_unknown = 0  # riconoscimenti di fila con volto sconosciuto
        self._avviso_fisso = ""
        self._cam_ready_ev = None
        self._luce_accesa = False
        self._preview_tex = None
        self._startup_pulse_anim: Optional[Animation] = None

    # --------------------------- lifecycle ---------------------------------

    def on_pre_enter(self, *_):
        # Messaggio iniziale: mostrato nella cover sopra l'area video finche'
        # non arriva il primo frame live (vedi _on_camera_ready).
        self.stato = "Avvio riconoscimento facciale"
        self.cam_ready = False
        self.scanning = True
        self.face_detected = False
        Animation.cancel_all(self, "luce")
        self.luce = 0.0
        self._luce_accesa = False
        self._prepare_startup_overlay()
        self._t0 = time.time()
        self._submitting = False
        self._latest_frame = None
        self._avviso_fisso = ""
        self._consec_unknown = 0
        self._borderline_logged = False
        # Prep camera in thread (non bloccare UI: motion.stop/go2rtc erano ~2-3s).
        if self._cam_ready_ev:
            self._cam_ready_ev.cancel()
            self._cam_ready_ev = None
        self._start_camera()
        self._start_scan_animation()
        # UI texture refresh @ 30Hz (light)
        self._preview_ev = Clock.schedule_interval(self._refresh_preview, 1 / 30.0)
        self._start_verifica()
        # Timeout assoluto (bloc se nessun match)
        cfg = self.app_ctx.config.get("face_recognition", {}) or {}
        timeout = float(cfg.get("timeout_sec", 18))
        self._timeout_ev = Clock.schedule_once(self._on_timeout, timeout)

    def _prepare_camera_for_face(self) -> None:
        """Libera libcamera da motion/go2rtc senza release() (switch veloce)."""
        try:
            mot = getattr(self.app_ctx, "motion", None)
            if mot is not None and hasattr(mot, "stop"):
                mot.stop(join_timeout=0.2)
        except Exception as e:
            LOG.warning("face: motion.stop err: %s", e)
        try:
            from modules.go2rtc_control import pause_for_camera
            pause_for_camera("face")
        except Exception as e:
            LOG.warning("face: pause go2rtc err: %s", e)

    def on_leave(self, *_):
        if self._cam_ready_ev:
            self._cam_ready_ev.cancel()
            self._cam_ready_ev = None
        self._stop_startup_pulse()
        self.cam_ready = False
        self._stop_scan_animation()
        if self._preview_ev:
            self._preview_ev.cancel()
            self._preview_ev = None
        self._scan_stop.set()
        if self._timeout_ev:
            self._timeout_ev.cancel()
            self._timeout_ev = None
        self._preview_tex = None
        self._stop_camera()
        # Ripristina go2rtc per motion snapshot (se configurato).
        try:
            from modules.go2rtc_control import resume_after_camera
            Clock.schedule_once(lambda *_: resume_after_camera("face"), 1.0)
        except Exception as e:
            LOG.warning("face: resume go2rtc err: %s", e)

    # --------------------------- camera (thread) ---------------------------

    def _start_camera(self) -> None:
        if self._cap_thread and self._cap_thread.is_alive():
            return
        self._cap_stop = threading.Event()
        self._cap_thread = threading.Thread(target=self._capture_loop, name="face-cap", daemon=True)
        self._cap_thread.start()

    def _stop_camera(self) -> None:
        if self._cap_stop:
            self._cap_stop.set()
        t = self._cap_thread
        if t and t.is_alive():
            try:
                t.join(timeout=2.0)
            except Exception:
                pass
        self._cap_thread = None
        with self._cap_lock:
            self._latest_frame = None

    def _capture_loop(self) -> None:
        """Loop di cattura: usa il singleton PicamSession in modo 'face'
        (640x480 RGB888). Il singleton e' gia' aperto in modo
        'motion' ed esegue solo uno switch_mode (stop/configure/start
        sulla stessa istanza Picamera2): zero close/reopen, zero rischio
        di libcamera stuck.
        """
        try:
            from modules.camera_session import PicamSession
            import numpy as np  # noqa: F401
        except Exception as e:
            LOG.warning("camera_session/numpy non disponibili: %s", e)
            return
        sess = PicamSession.instance()
        if not sess.is_available():
            Clock.schedule_once(lambda *_: setattr(self, "stato", "Camera non disponibile"), 0)
            return
        self._prepare_camera_for_face()
        acquired = False
        for attempt in range(6):
            if sess.acquire("face"):
                acquired = True
                break
            LOG.warning("FaceScreen: acquire(face) tentativo %d/6 FAIL",
                        attempt + 1)
            if self._cap_stop and self._cap_stop.is_set():
                return
            time.sleep(0.15)
        if not acquired:
            LOG.error("FaceScreen: PicamSession.acquire(face) FAIL definitivo")
            Clock.schedule_once(lambda *_: setattr(self, "stato", "Camera non disponibile"), 0)
            return
        period = 1.0 / max(1.0, _PREVIEW_FPS)
        # Warmup: dopo lo switch di modalita' (motion->face) la picamera2
        # puo' restituire alcuni frame ancora "vecchi", rimasti nei buffer
        # della sessione motion precedente. Li scartiamo: cosi' il PRIMO
        # frame esposto alla UI (che fa scattare il reveal della cover via
        # _on_camera_ready) e' realmente fresco, e l'utente non rivede il
        # frame stale. ~0.7s di frame scartati = anche durata minima
        # percepibile della cover "Avvio riconoscimento facciale".
        pronto = time.time() + 0.7
        try:
            while self._cap_stop and not self._cap_stop.is_set():
                t0 = time.time()
                arr = sess.capture("face")
                # Picamera2 con format="RGB888" restituisce un ndarray
                # uint8 shape (H, W, 3) effettivamente in ordine BGR
                # (cfr. doc Picamera2: "RGB888 array returned in BGR
                # order"). Quindi il frame e' GIA' BGR.
                if arr is not None:
                    if t0 >= pronto:
                        with self._cap_lock:
                            self._latest_frame = arr.copy()
                wait = max(0.0, period - (time.time() - t0))
                if wait:
                    self._cap_stop.wait(wait)
        finally:
            # Non rilascio il session: il switch verso "motion" lo fara'
            # MotionPicameraDetector.start() su screen home.
            pass

    # --------------------------- preview UI --------------------------------

    def _prepare_startup_overlay(self) -> None:
        """Stato iniziale dei layer della card video: cover visibile, preview
        e overlay AR nascosti, texture stale azzerata. Evita che compaia il
        frame "vecchio" della sessione precedente prima del primo frame live.
        """
        prev = self.ids.get("cam_preview")
        if prev is not None:
            # Nasconde il widget preview: la texture della sessione precedente
            # resta assegnata ma invisibile (opacity 0) e verra' sostituita
            # dalla nuova texture al primo frame live. Il reveal (_on_camera_
            # ready) avviene SOLO dopo il blit del frame nuovo, quindi non
            # c'e' rischio di mostrare il frame "vecchio". Non azzeriamo
            # prev.texture per non forzare il reload del placeholder.
            prev.opacity = 0.0
        ov = self.ids.get("face_overlay")
        if ov is not None:
            ov.opacity = 0.0
        startup = self.ids.get("cam_startup")
        if startup is not None:
            startup.opacity = 1.0
        status = self.ids.get("status_face")
        if status is not None:
            # Durante l'avvio il messaggio e' nella cover sopra il video:
            # nascondo il sottotitolo header per non duplicarlo.
            status.opacity = 0.0
        self._start_startup_pulse()

    def _start_startup_pulse(self) -> None:
        self._stop_startup_pulse()
        lbl = self.ids.get("cam_startup_lbl")
        if lbl is None:
            return
        lbl.opacity = 1.0
        anim = (
            Animation(opacity=0.5, duration=0.7, t="in_out_sine")
            + Animation(opacity=1.0, duration=0.7, t="in_out_sine")
        )
        anim.repeat = True
        self._startup_pulse_anim = anim
        anim.start(lbl)

    def _stop_startup_pulse(self) -> None:
        a = self._startup_pulse_anim
        if a is not None:
            try:
                a.cancel(self.ids.get("cam_startup_lbl"))
            except Exception:
                pass
        self._startup_pulse_anim = None

    def _on_camera_ready(self) -> None:
        """Primo frame live disponibile: transizione fluida dalla cover di
        avvio al video live (fade incrociato di cover/preview/overlay)."""
        if self.cam_ready:
            return
        self.cam_ready = True
        self._stop_startup_pulse()
        self.stato = self._avviso_fisso or "Inquadra il volto"
        prev = self.ids.get("cam_preview")
        ov = self.ids.get("face_overlay")
        startup = self.ids.get("cam_startup")
        status = self.ids.get("status_face")
        if startup is not None:
            Animation(opacity=0.0, duration=0.32, t="out_quad").start(startup)
        if prev is not None:
            Animation(opacity=1.0, duration=0.32, t="out_quad").start(prev)
        if ov is not None:
            Animation(opacity=1.0, duration=0.42, t="out_quad").start(ov)
        if status is not None:
            Animation(opacity=1.0, duration=0.32, t="out_quad").start(status)

    def _refresh_preview(self, *_):
        with self._cap_lock:
            frame = self._latest_frame
        if frame is None:
            return
        if not self._luce_accesa and frame[::16, ::16].mean() < BUIO:
            # Resta accesa fino all'uscita: spegnerla rifarebbe buio.
            self._luce_accesa = True
            LOG.info("face: buio, illumino con lo schermo")
            Animation(luce=1.0, duration=0.3).start(self)
        try:
            h, w = frame.shape[:2]
            tex = self._preview_tex
            if tex is None or tex.size[0] != w or tex.size[1] != h:
                tex = Texture.create(size=(w, h), colorfmt="bgr")
                tex.flip_vertical()
                self._preview_tex = tex
                prev = self.ids.get("cam_preview")
                if prev is not None:
                    prev.texture = tex
            tex.blit_buffer(frame.tobytes(), colorfmt="bgr", bufferfmt="ubyte")
        except Exception as e:
            LOG.error("face preview update err: %s", e)
            return
        # Primo frame live blittato: rivela il video con una transizione.
        if not self.cam_ready:
            self._on_camera_ready()

    def _start_scan_animation(self) -> None:
        # phase: 0 -> 1 -> 0 in ~7s totali (ping-pong, loop).
        # La linea arancione scende lentamente dall'alto verso il basso e
        # poi risale, ripetendo continuamente.
        self.phase = 0.0
        anim = (
            Animation(phase=1.0, duration=3.5, t="in_out_sine")
            + Animation(phase=0.0, duration=3.5, t="in_out_sine")
        )
        anim.repeat = True
        self._phase_anim = anim
        self._phase_anim.start(self)

    def _stop_scan_animation(self) -> None:
        if self._phase_anim is not None:
            self._phase_anim.cancel(self)
            self._phase_anim = None
        self.scanning = False

    # --------------------------- recognition -------------------------------

    def _start_verifica(self) -> None:
        face = self.app_ctx.face
        if getattr(face, "engine_name", "disabled") not in ("arcface", "dlib"):
            self._avviso_fisso = "Riconoscimento non configurato"
            return
        cfg = self.app_ctx.config.get("face_recognition", {}) or {}
        ver = fv.FaceVerifier(face, cfg, bool(cfg.get("liveness_enabled", True)),
                              _SCAN_HZ)
        self._verificatore = ver
        self._scan_stop = threading.Event()
        threading.Thread(target=self._verifica_loop, args=(ver, self._scan_stop),
                         name="face-scan", daemon=True).start()

    def _verifica_loop(self, ver, stop) -> None:
        """Analizza ogni frame nuovo, uno alla volta."""
        ultimo = None
        while not stop.is_set():
            with self._cap_lock:
                frame = self._latest_frame
            if frame is None or frame is ultimo:
                stop.wait(0.01)
                continue
            ultimo = frame
            try:
                if not ver.frame(frame[..., ::-1].copy()):
                    continue
            except Exception as e:
                LOG.warning("verifica volto err: %s", e)
                stop.wait(0.2)
                continue
            Clock.schedule_once(
                lambda *_, s=ver.stato, m=ver.match, f=frame:
                self._on_esito(ver, stop, s, m, f), 0)

    def _on_esito(self, ver, stop, stato, match, frame_bgr) -> None:
        # Un esito rimasto in coda dopo l'uscita dalla schermata non deve aprire.
        if (stop.is_set() or self._submitting
                or self.manager is None or self.manager.current != self.name):
            return
        self.face_detected = stato != fv.NESSUNO
        if match and match.get("borderline") and not self._borderline_logged:
            self._log_borderline(match)
        self._consec_unknown = (
            self._consec_unknown + 1 if stato == fv.SCONOSCIUTO else 0)

        if stato == fv.NESSUNO:
            self.stato = "Inquadra il volto"
            return
        if stato == fv.SCONOSCIUTO:
            self.stato = "Volto non riconosciuto"
            self._segna_sconosciuto(match, frame_bgr)
            return
        try:
            if self.app_ctx.health is not None:
                self.app_ctx.health.mark_face_match()
        except Exception:
            pass
        if stato == fv.OK:
            LOG.info("face: verifica superata (%s)", ver.diagnosi())
            self._success(match)
        elif stato == fv.BATTITO:
            self.stato = "Chiudi e riapri gli occhi"
        elif stato == fv.NON_DISPONIBILE:
            self.stato = "Verifica non disponibile, usa il PIN"
        else:
            self.stato = f"Identificato {match.get('nome', '?').replace('_', ' ')}"

    def _segna_sconosciuto(self, match, frame_bgr) -> None:
        """Dopo alcuni riconoscimenti falliti di fila registra lo sconosciuto."""
        cfg = self.app_ctx.config.get("face_recognition", {}) or {}
        tracker = getattr(self.app_ctx, "unknown_tracker", None)
        emb = match.get("emb") if match else None
        if (tracker is None or emb is None
                or self._consec_unknown < int(cfg.get("unknown_min_frames", 3))):
            return
        try:
            tracker.observe(emb, frame_bgr[..., ::-1].copy())
            self.app_ctx.record_event(
                "face_unknown", method="face", success=False,
                meta={"consec": self._consec_unknown})
        except Exception as e:
            LOG.debug("unknown observe err: %s", e)
        self._consec_unknown = 0

    def _log_borderline(self, match: dict) -> None:
        """Audit una tantum per scan quando il match e' ambiguo."""
        self._borderline_logged = True
        meta = {
            "nome": match.get("nome") or match.get("best_user"),
            "second_user": match.get("second_user"),
            "distance": match.get("distance"),
            "second_distance": match.get("second_distance"),
            "margin": match.get("margin"),
            "reject_reason": match.get("reject_reason"),
            "engine": getattr(self.app_ctx.face, "engine_name", ""),
        }
        try:
            self.app_ctx.record_event(
                "face_borderline", method="face", success=False, meta=meta)
        except Exception:
            pass
        LOG.info("face borderline audit: %s", meta)

    # --------------------------- outcomes ----------------------------------

    def _success(self, utente: dict) -> None:
        if self._submitting:
            return
        self._submitting = True
        if self._timeout_ev:
            self._timeout_ev.cancel()
            self._timeout_ev = None
        scope = utente.get("apre", "porta")
        nome = utente.get("nome", "")
        nome_h = nome.replace("_", " ")
        self.app_ctx.open_access(
            method="face", user=nome, scope=scope,
            distance=float(utente.get("distance", -1)),
            similarity=float(utente.get("similarity", 0.0)),
            engine=getattr(self.app_ctx.face, "engine_name", ""),
            liveness_blinks=self._verificatore.battiti,
        )
        LOG.info("face success scope=%s nome=%s dist=%.3f",
                 scope, nome, float(utente.get("distance", -1)))
        # Schermata Porta aperta con saluto personalizzato e variabile
        # in base alla fascia oraria (mattina/pomeriggio/sera/notte) e al
        # sesso dell'utente. Vedi modules/greetings.py.
        genere = (utente.get("genere") or "").upper()
        saluto = build_greeting(nome_h, genere) if nome_h else ""
        try:
            result = self.manager.get_screen("result")
            titolo = "Porta aperta" if scope == "porta" else "Cancello aperto"
            image = "assets/door_open.png" if scope == "porta" else ""
            result.mostra_risultato(
                success=True, titolo=titolo, dettaglio=saluto, image_source=image,
            )
            self.manager.current = "result"
        except Exception as e:
            LOG.error("transition result err: %s", e)
        # Saluto vocale (TTS) parte DOPO la fine effettiva del feedback
        # acustico di successo (durata WAV + 0.25s di gap). Usiamo il
        # callback on_end di SoundFx cosi' il delay e' calcolato sulla
        # durata reale del WAV e non su un timer statico.
        try:
            if saluto and getattr(self.app_ctx, "tts", None):
                tts = self.app_ctx.tts
                self.app_ctx.sound.play(
                    "success",
                    on_end=lambda t=saluto: tts.speak(t),
                    on_end_gap=0.25,
                )
            else:
                self.app_ctx.sound.play("success")
        except Exception as e:
            LOG.debug("tts saluto err: %s", e)

    def _on_timeout(self, *_):
        if self._submitting:
            return
        self._submitting = True
        with self._cap_lock:
            frame = self._latest_frame
        if frame is not None:
            LOG.info("face: tempo scaduto (luminosita' %.0f, luce %s)",
                     frame[::16, ::16].mean(),
                     "accesa" if self._luce_accesa else "spenta")
        self._stop_scan_animation()
        try:
            self.app_ctx.sound.play("error")
        except Exception:
            pass
        try:
            result = self.manager.get_screen("result")
            result.mostra_risultato(
                success=False,
                titolo="Volto non riconosciuto",
                dettaglio="Riprova o usa il PIN",
                image_source="assets/face_unknown.png",
            )
            self.manager.current = "result"
        except Exception as e:
            LOG.error("transition result err: %s", e)

    # --------------------------- nav ---------------------------------------

    def go_home(self) -> None:
        self.app_ctx.activity_touch()
        self.manager.current = "home"

    def on_touch_down(self, touch):
        self.app_ctx.activity_touch()
        return super().on_touch_down(touch)

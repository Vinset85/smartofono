"""Schermata PIN: tastierino numerico iOS-style con verifica continua e apertura automatica della porta al primo match valido."""
from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor

from kivy.clock import Clock
from kivy.properties import BooleanProperty, StringProperty

from .bg_screen import BgScreen
from modules.greetings import build_greeting

LOG = logging.getLogger(__name__)

# Uno solo: le verifiche escono nell'ordine in cui sono state digitate.
_VERIFICHE = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tastierino")
# Cifre ferme per questo tempo senza aprire: il PIN e' sbagliato.
ATTESA_CIFRE_SEC = 4.0


class PinScreen(BgScreen):
    pin_display = StringProperty("")
    messaggio = StringProperty("")
    errore = BooleanProperty(False)

    def __init__(self, app_ctx, bg_source: str | None = None, **kw):
        super().__init__(bg_source=bg_source, **kw)
        self.app_ctx = app_ctx
        self._pin = ""
        # Flag per impedire ulteriori inserimenti durante la transizione
        # post-success (~200ms a "result"): senza questo, un secondo tap
        # rapido potrebbe aprire una seconda volta o triggerare errori.
        self._submitting = False
        # True se le cifre a schermo sono gia' state provate senza successo.
        self._provato = False
        self._giro = 0  # cambia quando gli esiti in arrivo non valgono piu'
        self._attesa = None
        self._blocco_ev = None

    def on_pre_enter(self, *_):
        self._pin = ""
        self._giro += 1
        self._submitting = False
        self._provato = False
        self._refresh()
        self.errore = False
        self.messaggio = ""
        self._mostra_blocco()

    def _refresh(self) -> None:
        # Pallini pieni (stile iOS lock-screen): 1 cerchio per ogni cifra
        # digitata, niente placeholder vuoti. Usiamo BLACK CIRCLE U+25CF
        # (universalmente supportato da Roboto/DejaVu) invece di HEAVY
        # ASTERISK U+2731 che spesso manca nei font Linux di sistema.
        # Non-breaking space quando vuoto per preservare l'altezza riga.
        n = len(self._pin)
        self.pin_display = ("\u25CF  " * n).rstrip() if n else "\u00A0"

    def add_digit(self, d: str) -> None:
        if self._submitting or self.app_ctx.pin_manager.in_lockout:
            return
        self.app_ctx.activity_touch()
        max_len = int(self.app_ctx.config["pin"].get("lunghezza_max", 8))
        min_len = int(self.app_ctx.config["pin"].get("lunghezza_min", 4))
        if len(self._pin) >= max_len:
            return
        self._pin += d
        self._refresh()
        try:
            self.app_ctx.sound.play("key")
        except Exception:
            pass
        self.errore = False
        self.messaggio = ""
        self._ferma_attesa()
        # Dalla lunghezza minima si prova a ogni cifra: se combacia si apre,
        # altrimenti si aspettano altre cifre (il PIN puo' essere piu' lungo).
        if len(self._pin) < min_len:
            return
        self._provato = True
        # bcrypt e' lento apposta: sul thread dell'interfaccia i tasti si
        # fermerebbero a ogni cifra.
        giro, pin, ultimo = self._giro, self._pin, len(self._pin) >= max_len

        def _lavoro() -> None:
            try:
                utente = self._cerca(pin)
            except PermissionError:
                utente = None
            except Exception as e:
                LOG.error("verifica PIN err: %s", e)
                utente = None
            Clock.schedule_once(
                lambda *_: self._esito(giro, pin, ultimo, utente), 0)

        _VERIFICHE.submit(_lavoro)

    def _cerca(self, pin: str) -> dict | None:
        """Utente o ospite con questo PIN (thread di verifica)."""
        utente = self.app_ctx.pin_manager.try_match(pin)
        gp = getattr(self.app_ctx, "guest_pins", None)
        if utente is not None or gp is None:
            return utente
        # Non si consuma qui: l'uso si conta solo se la porta si apre.
        ospite = gp.try_match(pin, consume=False)
        if ospite is None:
            return None
        return {
            "nome": "ospite",
            "label": ospite.get("label") or "Ospite",
            "apre": ospite.get("scope", "porta"),
            "genere": "",
            "_guest_id": ospite.get("id"),
        }

    def _esito(self, giro: int, pin: str, ultimo: bool, utente: dict | None) -> None:
        # Superato: schermata lasciata, blocco scattato o cifre cancellate.
        if (giro != self._giro or self._submitting
                or not self._pin.startswith(pin)):
            return
        if utente is not None and utente.get("_guest_id"):
            # Per entrare in Admin il PIN ospite non vale: non consumarlo.
            admin = bool(getattr(self.app_ctx.app, "pending_admin", False))
            if not admin:
                if self.app_ctx.guest_pins.consuma(utente["_guest_id"]):
                    self.app_ctx.pin_manager.registra_successo()
                else:
                    utente = None
        if utente is not None:
            self._ferma_attesa()
            self._provato = False
            self._submitting = True
            self.errore = False
            self.messaggio = f"Benvenuto {utente.get('label') or utente['nome']}"
            self._apri(utente)
        elif ultimo:
            self._errato()
        elif pin == self._pin:
            self._ferma_attesa()
            self._attesa = Clock.schedule_once(self._errato, ATTESA_CIFRE_SEC)

    def _ferma_attesa(self) -> None:
        if self._attesa is not None:
            self._attesa.cancel()
            self._attesa = None

    def _errato(self, *_) -> None:
        self._ferma_attesa()
        self._giro += 1
        self._pin = ""
        self.errore = True
        self.messaggio = "PIN errato"
        self._conta_fallimento()
        try:
            self.app_ctx.sound.play("error")
        except Exception:
            pass
        Clock.schedule_once(lambda *_: self._refresh(), 0.4)

    def _conta_fallimento(self) -> None:
        """Un codice provato e poi cancellato o abbandonato e' un tentativo:
        senza contarlo si potrebbero provare tutti i PIN col tasto cancella."""
        if not self._provato:
            return
        self._provato = False
        pm = self.app_ctx.pin_manager
        pm.register_failure()
        try:
            self.app_ctx.record_event("pin_fail", method="pin", success=False)
        except Exception:
            pass
        if not pm.in_lockout:
            return
        try:
            self.app_ctx.mqtt.publish_evento(
                "pin_blocco", {"minuti": round(pm.lockout_remaining / 60)})
        except Exception:
            pass
        self._giro += 1
        self._ferma_attesa()
        self._pin = ""
        self._refresh()
        self._mostra_blocco()

    def _mostra_blocco(self, *_) -> None:
        """Conto alla rovescia finche' dura il blocco."""
        if self._blocco_ev is not None:
            self._blocco_ev.cancel()
            self._blocco_ev = None
        pm = self.app_ctx.pin_manager
        if pm.in_lockout:
            minuti, sec = divmod(pm.lockout_remaining, 60)
            self.errore = True
            self.messaggio = f"Riprova tra {minuti}:{sec:02d}"
            self._blocco_ev = Clock.schedule_once(self._mostra_blocco, 1.0)
        elif self.messaggio.startswith("Riprova"):
            self.errore = False
            self.messaggio = ""

    def backspace(self) -> None:
        if self._submitting or self.app_ctx.pin_manager.in_lockout:
            return
        self.app_ctx.activity_touch()
        self._ferma_attesa()
        self._pin = self._pin[:-1]
        self._refresh()
        self.errore = False
        self.messaggio = ""
        self._conta_fallimento()

    def _apri(self, utente: dict) -> None:
        pending = bool(getattr(self.app_ctx.app, "pending_admin", False))
        if pending:
            try:
                self.app_ctx.app.pending_admin = False
            except Exception:
                pass
            ruolo = (utente.get("ruolo") or "").lower()
            if utente.get("_guest_id") or ruolo != "admin":
                self.errore = True
                self.messaggio = "Serve PIN admin"
                self._submitting = False
                self._pin = ""
                self._refresh()
                try:
                    self.app_ctx.sound.play("error")
                except Exception:
                    pass
                return
            self.app_ctx.go_screen("admin", instant=True)
            return
        scope = utente.get("apre", "porta")
        is_guest = bool(utente.get("_guest_id"))
        method = "guest" if is_guest else "pin"
        utente_audit = utente.get("nome") or ""
        self.app_ctx.open_access(
            method=method, user=utente_audit, scope=scope,
            guest_id=utente.get("_guest_id"),
            label=utente.get("label", ""),
        )
        # Auto-enroll incrementale: salva un sample del volto nella libreria
        # dell'utente che ha appena aperto col PIN. Skippa se ospite.
        ae = getattr(self.app_ctx, "auto_enroller", None)
        if not is_guest and utente_audit and ae is not None and ae.enabled:
            threading.Thread(target=self._auto_enroll, args=(ae, utente_audit),
                             name="auto-enroll", daemon=True).start()
        nome_h = (utente.get("label") or utente.get("nome") or "").replace("_", " ")
        genere = (utente.get("genere") or "").upper()
        saluto = build_greeting(nome_h, genere)
        result = self.manager.get_screen("result")
        titolo = "Cancello aperto" if scope == "cancello" else "Porta aperta"
        image = "" if scope == "cancello" else "assets/door_open.png"
        result.mostra_risultato(
            success=True,
            titolo=titolo,
            dettaglio=saluto,
            image_source=image,
        )
        Clock.schedule_once(lambda *_: setattr(self.manager, "current", "result"), 0.2)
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
            LOG.debug("tts pin saluto err: %s", e)

    def _auto_enroll(self, ae, nome: str) -> None:
        # Cattura un singolo frame con la PicamSession se disponibile.
        rgb = None
        try:
            from modules.camera_session import PicamSession  # type: ignore
            sess = PicamSession.instance()
            sess.acquire("face")
            bgr = sess.capture("face")  # "RGB888" di Picamera2 = canali BGR
            rgb = None if bgr is None else bgr[..., ::-1].copy()
            sess.release()
        except Exception:
            rgb = None
        if rgb is None:
            return
        try:
            status = ae.maybe_enroll(nome, rgb, face_engine=self.app_ctx.face)
            if status == "rejected":
                try:
                    self.app_ctx.mqtt.publish_evento(
                        "auto_enroll_rejected",
                        {"nome": nome, "method": "pin"},
                    )
                except Exception:
                    pass
        except Exception:
            pass

    def on_leave(self, *_):
        self._conta_fallimento()
        self._giro += 1
        self._ferma_attesa()
        if self._blocco_ev is not None:
            self._blocco_ev.cancel()
            self._blocco_ev = None
        cur = getattr(self.manager, "current", "")
        if cur != "admin":
            try:
                self.app_ctx.app.pending_admin = False
            except Exception:
                pass

    def go_home(self) -> None:
        self.app_ctx.activity_touch()
        try:
            self.app_ctx.app.pending_admin = False
        except Exception:
            pass
        self.manager.current = "home"

    def on_touch_down(self, touch):
        self.app_ctx.activity_touch()
        return super().on_touch_down(touch)

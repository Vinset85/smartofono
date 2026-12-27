"""Impulso GPIO verso il relè di apertura (indipendente da Home Assistant).

Pi 5, BCM GPIO12 = pin fisico 32 (porta), GPIO13 = pin 33 (cancello).
Il GPIO è 3,3 V: in quadro un relè/optoisolatore, non la serratura diretta.
"""
from __future__ import annotations

import glob
import logging
import shutil
import subprocess
import threading
import time
from typing import Any, Dict, Optional, Tuple

LOG = logging.getLogger(__name__)

# Il chip del connettore a 40 pin si riconosce dal nome: il numero cambia con
# il kernel (4 sul 6.12.87, 15 sul 6.12.119) e uno sbagliato comanderebbe altro.
_CHIP_LABELS = ("pinctrl-rp1", "pinctrl-bcm")


def apri_gpiochip(lgpio: Any) -> Optional[Tuple[int, int]]:
    """Apre il chip del connettore: (handle, numero), None se non c'e'."""
    for dev in sorted(glob.glob("/dev/gpiochip*")):
        try:
            chip = int(dev[len("/dev/gpiochip"):])
            h = lgpio.gpiochip_open(chip)
        except Exception:
            continue
        try:
            label = str(lgpio.gpio_get_chip_info(h)[3])
        except Exception:
            label = ""
        if label.startswith(_CHIP_LABELS):
            return h, chip
        try:
            lgpio.gpiochip_close(h)
        except Exception:
            pass
    return None


class DoorRelay:
    def __init__(self, cfg: Optional[Dict[str, Any]] = None) -> None:
        cfg = cfg or {}
        self.enabled = bool(cfg.get("enabled", True))
        self.porta_gpio = int(cfg.get("porta_gpio", 12))
        canc = cfg.get("cancello_gpio", 13)
        self.cancello_gpio = int(canc) if canc not in (None, "", False) else self.porta_gpio
        self.pulse_s = max(0.1, float(cfg.get("pulse_ms", 1000)) / 1000.0)
        self.active_high = bool(cfg.get("active_high", True))
        self._lgpio = None
        self._handle = None
        self._lock = threading.Lock()
        # Numero dell'ultimo impulso per GPIO: solo quello spegne il rele'.
        self._turno: Dict[int, int] = {}
        self._attivi: set = set()
        self._last_error = ""
        self._backend = "none"
        if self.enabled:
            self._init_backend()

    def last_error(self) -> str:
        return self._last_error

    def backend(self) -> str:
        return self._backend

    def gpio_for(self, scope: str) -> int:
        return self.cancello_gpio if scope == "cancello" else self.porta_gpio

    def pulse(self, scope: str = "porta") -> bool:
        """Alza il GPIO per pulse_ms, poi lo riabbassa. Non blocca il caller."""
        if not self.enabled:
            self._last_error = "disabilitato"
            return False
        gpio = self.gpio_for(scope)
        if gpio < 0:
            self._last_error = "gpio non configurato"
            return False
        on = 1 if self.active_high else 0
        off = 0 if self.active_high else 1
        turno = self._turno.get(gpio, 0) + 1
        self._turno[gpio] = turno
        try:
            # Con un impulso gia' in corso il pin e' nostro: riprenderlo lo
            # farebbe cadere per un istante.
            if gpio not in self._attivi:
                self._claim_output(gpio)
            self._write(gpio, on)
            self._attivi.add(gpio)
            ok = True
        except Exception as e:
            self._last_error = str(e)
            LOG.error("relay pulse start gpio=%s: %s", gpio, e)
            if gpio not in self._attivi:
                return False
            # Impulso precedente ancora acceso: ora tocca a questo spegnerlo.
            ok = False

        def _hold() -> None:
            time.sleep(self.pulse_s)
            # Un comando arrivato nel frattempo prolunga l'apertura: ci pensa
            # il suo impulso a spegnere.
            tentativi = 0
            while self._turno.get(gpio) == turno:
                try:
                    self._write(gpio, off)
                    self._attivi.discard(gpio)
                    return
                except Exception as e:
                    # Mai rinunciare: serratura alimentata = porta aperta.
                    tentativi += 1
                    self._last_error = f"rele' non spento: {e}"
                    if tentativi == 1 or tentativi % 20 == 0:
                        LOG.critical("rele' gpio=%s NON spento (n=%d): %s",
                                     gpio, tentativi, e)
                    time.sleep(0.5)

        threading.Thread(target=_hold, daemon=True, name="door-relay").start()
        LOG.info("relay pulse gpio=%s scope=%s backend=%s dur=%.2fs",
                 gpio, scope, self._backend, self.pulse_s)
        return ok

    def close(self) -> None:
        if self._lgpio is not None and self._handle is not None:
            try:
                self._lgpio.gpiochip_close(self._handle)
            except Exception:
                pass
            self._handle = None

    def _init_backend(self) -> None:
        try:
            import lgpio  # type: ignore
            trovato = apri_gpiochip(lgpio)
            if trovato:
                self._lgpio = lgpio
                self._handle, chip = trovato
                self._backend = f"lgpio:{chip}"
                LOG.info("DoorRelay backend %s", self._backend)
                return
        except Exception:
            pass
        if shutil.which("pinctrl"):
            self._backend = "pinctrl"
            LOG.info("DoorRelay backend pinctrl")
            return
        self._backend = "none"
        self._last_error = "nessun backend GPIO (lgpio/pinctrl)"
        LOG.warning("DoorRelay: %s", self._last_error)

    def _claim_output(self, gpio: int) -> None:
        if self._lgpio is not None and self._handle is not None:
            try:
                # Livello di riposo: con rele' attivo basso il default (0)
                # sarebbe gia' un'apertura.
                self._lgpio.gpio_claim_output(
                    self._handle, gpio, 0 if self.active_high else 1)
            except Exception:
                pass
            return
        if self._backend == "pinctrl":
            off = "dl" if self.active_high else "dh"
            subprocess.run(
                ["pinctrl", "set", str(gpio), "op", off],
                check=True, capture_output=True, text=True, timeout=2,
            )

    def _write(self, gpio: int, level: int) -> None:
        with self._lock:
            if self._lgpio is not None and self._handle is not None:
                self._lgpio.gpio_write(self._handle, gpio, 1 if level else 0)
                return
            if self._backend == "pinctrl":
                arg = "dh" if level else "dl"
                subprocess.run(
                    ["pinctrl", "set", str(gpio), arg],
                    check=True, capture_output=True, text=True, timeout=2,
                )
                return
            raise RuntimeError(self._last_error or "GPIO non disponibile")

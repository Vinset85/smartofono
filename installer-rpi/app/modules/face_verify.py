"""Verifica del volto: chi e', e se e' una persona vera.

Unica regola di apertura per la schermata Volto e per la scansione automatica:
  1. lo stesso nome vince la votazione sugli ultimi riconoscimenti;
  2. l'ultimo riconoscimento e' ancora di quella persona;
  3. mentre era inquadrata ha battuto le ciglia.
Se il volto sparisce, salta altrove o diventa quello di un altro si riparte da
zero, cosi' il battito di uno non puo' valere per la foto di un altro.
"""
from __future__ import annotations

import logging
import time
from collections import deque
from typing import Any, Dict, Optional

from modules.face_match import vincitore

LOG = logging.getLogger(__name__)

NESSUNO = "nessuno"              # nessun volto
SCONOSCIUTO = "sconosciuto"      # volto non registrato
CONFERMA = "conferma"            # riconosciuto, votazione in corso
BATTITO = "battito"              # identita' certa, manca il battito
NON_DISPONIBILE = "non_disponibile"  # battito richiesto ma non misurabile
OK = "ok"                        # si puo' aprire

# Dopo quanto tempo senza volto si riparte da zero.
PERSO_SEC = 0.8


def sovrapposizione(a, b) -> float:
    """Intersezione su unione di due riquadri (x1, y1, x2, y2)."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    i = w * h
    return i / ((a[2] - a[0]) * (a[3] - a[1])
                + (b[2] - b[0]) * (b[3] - b[1]) - i)


class FaceVerifier:
    """Riceve i frame della camera uno dopo l'altro.

    Gli occhi si leggono su ogni frame, il riconoscimento (piu' pesante) solo
    `scan_hz` volte al secondo: un battito dura troppo poco per aspettarlo."""

    def __init__(self, face, cfg: Optional[Dict[str, Any]] = None,
                 require_liveness: bool = True, scan_hz: float = 5.0) -> None:
        cfg = cfg or {}
        self.face = face
        self.require_liveness = bool(require_liveness)
        self.periodo = 1.0 / max(1.0, float(scan_hz))
        self.richiesti = max(1, int(cfg.get("vote_required", 3)))
        self.vantaggio = max(0, int(cfg.get("vote_min_lead", 2)))
        self.voti: deque = deque(
            maxlen=max(self.richiesti, int(cfg.get("vote_window", 5))))
        self.liveness = None
        if self.require_liveness:
            from modules.liveness import LivenessChecker
            self.liveness = LivenessChecker(
                ear_threshold=float(cfg.get("liveness_ear", 0.18)),
                consec_frames=int(cfg.get("liveness_consec", 1)),
                min_blinks=int(cfg.get("liveness_min_blinks", 1)))
        self.stato = NESSUNO
        self.match: Optional[Dict[str, Any]] = None  # ultimo riconoscimento
        self.n_scan = self.n_volti = self.n_match = 0
        self._box = None
        self._visto = 0.0
        self._prossimo = 0.0
        self._nome = ""

    @property
    def battiti(self) -> Optional[int]:
        return self.liveness.blinks if self.liveness is not None else None

    def _azzera(self) -> None:
        self.voti.clear()
        self._nome = ""
        if self.liveness is not None:
            self.liveness.reset()

    def frame(self, rgb, now: Optional[float] = None) -> bool:
        """Elabora un frame RGB. True se e' stato fatto un riconoscimento, e
        quindi `stato` e `match` sono aggiornati."""
        now = time.monotonic() if now is None else now
        riconosci = now >= self._prossimo
        if riconosci:
            self._prossimo = now + self.periodo
            m = self.face.scan_frame(rgb, self._box)
            box = m.get("bbox") if m else None
            presente = bool(m)
        else:
            m = None
            box = self.face.locate(rgb, self._box)
            presente = box is not None
        if presente:
            salto = (box is not None and self._box is not None
                     and sovrapposizione(box, self._box) < 0.3)
            if salto or now - self._visto > PERSO_SEC:
                self._azzera()
            self._box, self._visto = box, now
        elif now - self._visto > PERSO_SEC:
            self._box = None
            self._azzera()
        if self.liveness is not None and (
                box is not None or not self.face.can_locate):
            self.liveness.update(rgb, box, now)
        if riconosci:
            self._valuta(m)
        return riconosci

    def _valuta(self, m: Optional[Dict[str, Any]]) -> None:
        self.n_scan += 1
        self.match = m
        nome = ""
        if m:
            self.n_volti += 1
            if m.get("match") is not False:
                nome = str(m.get("nome") or "")
        if nome:
            self.n_match += 1
            if self._nome and nome != self._nome and self.liveness is not None:
                self.liveness.reset()
            self._nome = nome
        self.voti.append(nome or None)
        if not m:
            self.stato = NESSUNO
        elif not nome:
            self.stato = SCONOSCIUTO
        elif vincitore(self.voti, self.richiesti, self.vantaggio) != nome:
            self.stato = CONFERMA
        elif self.liveness is None:
            self.stato = OK
        elif not self.liveness.is_supported():
            self.stato = NON_DISPONIBILE
        else:
            self.stato = OK if self.liveness.is_alive() else BATTITO

    def diagnosi(self) -> str:
        lv = self.liveness
        occhi = "battito=non richiesto" if lv is None else (
            "battiti=%d occhi_visti=%d ear_min=%s" % (
                lv.blinks, lv.frames_face,
                "-" if lv.ear_min is None else "%.3f" % lv.ear_min))
        return "scan=%d volti=%d match=%d %s" % (
            self.n_scan, self.n_volti, self.n_match, occhi)

"""Prova di vita: battito di ciglia letto dai 68 punti del volto di dlib.

Una foto, stampata o sullo schermo di un telefono, tiene gli occhi sempre
uguali; una persona li chiude per un attimo ogni pochi secondi. L'apertura
dell'occhio si misura con l'EAR (Eye Aspect Ratio, Soukupova' & Cech 2016):
circa 0.30 a occhi aperti, sotto 0.15 a occhi chiusi.

Non ferma un video del volto: per quello serve una camera a infrarossi o di
profondita'.

Un battito vale solo se, entro mezzo secondo abbondante, l'EAR scende di
almeno un terzo su tutti e due gli occhi e il resto del volto non cambia:
  - stessa posizione e misura: inclinando una foto l'EAR cala, ma cala insieme
    l'altezza del volto;
  - stessa immagine su fronte, naso e zigomi: un dito passato davanti agli
    occhi di una foto li nasconde, ma copre anche il naso.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from collections import deque
from typing import Optional, Sequence

import numpy as np

LOG = logging.getLogger(__name__)

_PREDICTOR_PATHS = (
    "/opt/videocitofono/data/shape_predictor_68_face_landmarks.dat",
    "data/shape_predictor_68_face_landmarks.dat",
    "/usr/share/dlib/shape_predictor_68_face_landmarks.dat",
)

# Un battito dura fra un decimo e mezzo secondo.
FINESTRA_SEC = 0.7
# Rapporto massimo fra EAR a occhi chiusi e EAR a occhi aperti.
CALO = 0.65
# Quanto possono cambiare posizione e misure del volto durante il battito.
TOLLERANZA_BOX = 0.15
# Quanto puo' cambiare il resto del volto. Prove sul Pi con le foto registrate:
# sotto 0.25 sta il 99% dei battiti e il 3% delle dita passate sugli occhi.
CAMBIO_VOLTO = 0.25
# Altezza/larghezza minima: di fronte e' 1.3-1.6, una foto coricata meno di 1.
PROPORZIONE_MIN = 1.05
# Fronte, dorso del naso e zigomi (righe, colonne) nel volto ridotto a 64x80.
_ZONE = ((8, 18, 12, 52), (26, 46, 26, 39), (46, 56, 10, 54))

# Il modello pesa 100 MB e impiega oltre un secondo a caricarsi: se ne tiene
# una copia sola per tutto il processo.
_lock = threading.Lock()
_modelli = None  # None = da caricare, False = non disponibile, (detector, predictor)


def _carica():
    global _modelli
    with _lock:
        if _modelli is not None:
            return _modelli
        _modelli = False
        path = next((p for p in _PREDICTOR_PATHS if os.path.exists(p)), "")
        try:
            import dlib  # type: ignore
            if not path:
                raise FileNotFoundError("shape_predictor_68 mancante")
            _modelli = (dlib.get_frontal_face_detector(),
                        dlib.shape_predictor(path))
            LOG.info("liveness: rilevatore del battito pronto (model=%s)", path)
        except Exception as e:
            LOG.warning("liveness non disponibile, il volto non aprira': %s", e)
        return _modelli


def precarica() -> None:
    """Carica il modello in sottofondo, cosi' la prima scansione non aspetta."""
    threading.Thread(target=_carica, name="liveness-load", daemon=True).start()


def _ear(p) -> float:
    # p: 6 punti di un occhio (p1..p6) nella convenzione iBug 68.
    p = np.asarray(p, dtype=np.float32)
    c = float(np.linalg.norm(p[0] - p[3]))
    if c <= 0:
        return 0.0
    return float(np.linalg.norm(p[1] - p[5]) + np.linalg.norm(p[2] - p[4])) / (2.0 * c)


def _stesso_posto(a, b) -> bool:
    """True se i due riquadri (x1, y1, x2, y2) sono quasi sovrapponibili."""
    if a is None or b is None:
        return a is b
    wa, ha, wb, hb = a[2] - a[0], a[3] - a[1], b[2] - b[0], b[3] - b[1]
    if min(wa, ha, wb, hb) <= 0:
        return False
    return (abs(wa - wb) <= TOLLERANZA_BOX * wa
            and abs(ha - hb) <= TOLLERANZA_BOX * ha
            and abs(a[0] + a[2] - b[0] - b[2]) <= 2 * 2 * TOLLERANZA_BOX * wa
            and abs(a[1] + a[3] - b[1] - b[3]) <= 2 * 2 * TOLLERANZA_BOX * ha)


def _riduci(gray, box):
    """Volto in grigio riportato a 64x80, per confrontare frame diversi."""
    import cv2
    w, h = box[2] - box[0], box[3] - box[1]
    m = np.float32([[64 / w, 0, -box[0] * 64 / w], [0, 80 / h, -box[1] * 80 / h]])
    liscio = cv2.GaussianBlur(gray, (0, 0), max(0.1, w / 160))
    return cv2.warpAffine(liscio, m, (64, 80),
                          borderMode=cv2.BORDER_REPLICATE).astype(np.float32)


def cambio_volto(a, b) -> float:
    """Quanto cambiano fronte, naso e zigomi fra due volti ridotti (0 = nulla).
    Ogni zona si cerca con qualche pixel di gioco, perche' la testa si muove."""
    contrasto = float(a[10:70, 8:56].std()) + 1e-3
    peggiore = 0.0
    for r0, r1, c0, c1 in _ZONE:
        t = b[r0:r1, c0:c1]
        mt = float(t.mean())
        migliore = float("inf")
        for dy in range(-3, 4):
            for dx in range(-3, 4):
                s = a[r0 + dy:r1 + dy, c0 + dx:c1 + dx]
                ms = float(s.mean())
                migliore = min(migliore, float(np.abs((s - ms) - (t - mt)).mean())
                               + 0.5 * abs(ms - mt))
        peggiore = max(peggiore, migliore / contrasto)
    return peggiore


class LivenessChecker:
    def __init__(self, ear_threshold: float = 0.18, consec_frames: int = 1,
                 min_blinks: int = 1) -> None:
        self.ear_threshold = float(ear_threshold)
        self.consec_frames = max(1, int(consec_frames))
        self.min_blinks = max(1, int(min_blinks))
        self.reset()

    def reset(self) -> None:
        self._aperti: deque = deque()  # (istante, ear, riquadro, volto) a occhi aperti
        self._chiusi = 0
        self.blinks = 0
        # Diagnostica: senza questi numeri un battito che non arriva mai non si
        # distingue da un volto che non viene mai trovato.
        self.frames_face = 0
        self.ear_min: Optional[float] = None

    def is_supported(self) -> bool:
        return bool(_carica())

    def is_alive(self) -> bool:
        return self.blinks >= self.min_blinks

    def update(self, rgb: np.ndarray, bbox: Optional[Sequence[float]] = None,
               now: Optional[float] = None) -> Optional[float]:
        """Legge gli occhi in un frame RGB. `bbox` e' il volto gia' trovato dal
        motore di riconoscimento: quello di dlib sotto gli 85 px non lo vede."""
        try:
            ear, box, volto = self._leggi(rgb, bbox)
        except Exception as e:
            LOG.debug("liveness update err: %s", e)
            return None
        if ear is not None:
            self.osserva(ear, box, time.monotonic() if now is None else now, volto)
        return ear

    def _leggi(self, rgb, bbox):
        """(ear, riquadro, volto ridotto); ear None se gli occhi non si leggono."""
        modelli = _carica()
        if not modelli or rgb is None or rgb.size == 0:
            return None, None, None
        import cv2
        import dlib  # type: ignore
        detector, predictor = modelli
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        if bbox is None:
            volti = detector(gray, 0)
            if not volti:
                return None, None, None
            r = max(volti, key=lambda v: v.width() * v.height())
            box = (r.left(), r.top(), r.right(), r.bottom())
            volto = None  # riquadro diverso: le zone non tornerebbero
        else:
            box = tuple(float(v) for v in bbox[:4])
            if box[3] - box[1] < PROPORZIONE_MIN * (box[2] - box[0]):
                return None, None, None
            volto = _riduci(gray, box)
            # dlib e' addestrato su riquadri quadrati, dalle sopracciglia al
            # mento; quelli di ArcFace sono piu' alti e comprendono la fronte.
            lato = (box[2] - box[0] + box[3] - box[1]) / 2.0 * 0.95
            cx = (box[0] + box[2]) / 2.0
            cy = box[1] + (box[3] - box[1]) * 0.56
            r = dlib.rectangle(int(cx - lato / 2), int(cy - lato / 2),
                               int(cx + lato / 2), int(cy + lato / 2))
        s = predictor(gray, r)
        pts = [(s.part(i).x, s.part(i).y) for i in range(36, 48)]
        sx, dx = _ear(pts[:6]), _ear(pts[6:])
        ear = (sx + dx) / 2.0
        # Un occhio solo chiuso (o coperto) non e' un battito.
        if ear < self.ear_threshold and max(sx, dx) > self.ear_threshold + 0.04:
            ear = max(sx, dx)
        return ear, box, volto

    def osserva(self, ear: float, box, now: float, volto=None) -> None:
        """Aggiorna il conteggio dei battiti con una lettura."""
        self.frames_face += 1
        if self.ear_min is None or ear < self.ear_min:
            self.ear_min = ear
        while self._aperti and now - self._aperti[0][0] > FINESTRA_SEC:
            self._aperti.popleft()
        if ear >= self.ear_threshold + 0.02:
            self._chiusi = 0
            self._aperti.append((now, ear, box, volto))
            return
        if ear >= self.ear_threshold:
            return
        simili = [v for _, e, b, v in self._aperti
                  if ear <= CALO * e and _stesso_posto(b, box)]
        if not simili or not self._volto_fermo(simili, volto):
            return
        self._chiusi += 1
        # Si conta alla chiusura, senza aspettare la riapertura: a pochi frame
        # al secondo la riapertura potrebbe cadere fuori finestra. Prima del
        # prossimo battito gli occhi devono comunque tornare aperti.
        if self._chiusi >= self.consec_frames:
            self.blinks += 1
            self._chiusi = 0
            self._aperti.clear()

    @staticmethod
    def _volto_fermo(prima, volto) -> bool:
        """Il volto a occhi chiusi somiglia alla maggior parte dei fotogrammi
        appena visti. Uno solo non basta: un dito che scorre ne trova sempre uno
        in cui era quasi nello stesso punto."""
        prima = [v for v in prima if v is not None]
        if volto is None or not prima:
            return True
        scelti = prima[::-max(1, len(prima) // 6)]
        return float(np.median([cambio_volto(v, volto) for v in scelti])) <= CAMBIO_VOLTO

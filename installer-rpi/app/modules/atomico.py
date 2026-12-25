"""Scrittura sicura dei file che servono anche senza Home Assistant.

Una mancanza di corrente a meta' scrittura lascerebbe un file troncato: con
users.json vorrebbe dire nessun PIN valido, con config.yaml app che non parte.
Qui si scrive su un temporaneo, si forza su disco e si sostituisce in un colpo
solo; accanto resta una copia `.bak` identica, da usare se l'originale si rovina.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

LOG = logging.getLogger(__name__)


def _scrivi(path: Path, testo: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    # Conserva i permessi del file esistente: contengono PIN e token.
    try:
        modo = path.stat().st_mode & 0o777
    except OSError:
        modo = 0o600
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, modo)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(testo)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, modo)
    os.replace(tmp, path)


def scrivi_testo(path: str | Path, testo: str, copia: bool = True) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    _scrivi(p, testo)
    if copia:
        try:
            _scrivi(p.with_name(p.name + ".bak"), testo)
        except OSError as e:
            LOG.warning("copia .bak di %s non riuscita: %s", p.name, e)


def leggi_json(path: str | Path, tipo: type) -> Any:
    """Legge il JSON; se manca o e' rovinato prova `.bak`. None se nessuno va."""
    p = Path(path)
    for cand in (p, p.with_name(p.name + ".bak")):
        try:
            dati = json.loads(cand.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        except Exception as e:
            LOG.error("%s illeggibile: %s", cand.name, e)
            continue
        if isinstance(dati, tipo):
            if cand != p:
                LOG.warning("%s recuperato dalla copia .bak", p.name)
            return dati
        LOG.error("%s: contenuto inatteso", cand.name)
    return None

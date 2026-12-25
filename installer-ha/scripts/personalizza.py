#!/usr/bin/env python3
"""Mette i dati veri dell'impianto al posto dei segnaposto, prima del deploy.

Nel repository, che e' pubblico, nomi e dominio sono inventati (mario_rossi,
casa-esempio.duckdns.org). Quelli veri stanno in installer-ha/personale.json,
che git ignora: un dizionario {segnaposto: valore vero}. Vedi
personale.example.json. Senza quel file i segnaposto restano.
"""
import json
import sys
from pathlib import Path

ESTENSIONI = {".fixed", ".js", ".yaml", ".sh", ".py", ""}


def main():
    elenco = Path(__file__).resolve().parents[1] / "personale.json"
    if not elenco.exists():
        print("    personale.json assente: restano i valori di esempio")
        return
    # Prima i piu' lunghi: "mario_rossi" non deve diventare "<vero>_rossi".
    coppie = sorted(json.loads(elenco.read_text(encoding="utf-8")).items(),
                    key=lambda c: -len(c[0]))
    for f in Path(sys.argv[1]).rglob("*"):
        if not f.is_file() or f.suffix not in ESTENSIONI or ".min." in f.name:
            continue
        testo = nuovo = f.read_text(encoding="utf-8")
        for finto, vero in coppie:
            nuovo = nuovo.replace(finto, vero)
        if nuovo != testo:
            f.write_text(nuovo, encoding="utf-8")


if __name__ == "__main__":
    main()

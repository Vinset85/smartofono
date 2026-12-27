"""Costruzione di saluti vocali variabili.

Il messaggio cambia in base a:
  - fascia oraria (mattina, pomeriggio, sera, notte)
  - sesso ("M" / "F" / non specificato)

Per ogni combinazione esiste un set di varianti, scelte a caso, in modo
che lo stesso utente non senta sempre la stessa frase.

Uso:
    from modules.greetings import build_greeting
    saluto = build_greeting("Giulia", "F")
"""
from __future__ import annotations

import datetime as _dt
import random
from typing import List, Optional


def _time_slot(now: Optional[_dt.datetime] = None) -> str:
    """Ritorna 'mattina' | 'pomeriggio' | 'sera' | 'notte'."""
    if now is None:
        now = _dt.datetime.now()
    h = now.hour
    if 5 <= h < 12:
        return "mattina"
    if 12 <= h < 18:
        return "pomeriggio"
    if 18 <= h < 23:
        return "sera"
    return "notte"


def _norm_gender(g: Optional[str]) -> str:
    g = (g or "").strip().upper()
    if g in ("M", "MASCHIO", "MALE", "U"):
        return "M"
    if g in ("F", "FEMMINA", "FEMALE", "D"):
        return "F"
    return ""


# Per ogni combinazione (slot, gender) un elenco di template.
# {nome} viene sostituito con il nome dell'utente (o stringa vuota).
# Ogni frase conferma esplicitamente l'apertura, perche' l'utente vuole
# sentirlo dire. Nessuna usa "la porta è aperta": la voce neurale schiaccia
# quella "è" fra due vocali e all'ascolto si sente "la porta aperta". Le
# formule scelte ("porta aperta", "ti apro la porta", "ti apro subito")
# suonano naturali e chiare; punti e punti esclamativi danno ritmo e respiro.
_TEMPLATES = {
    ("mattina", "F"): [
        "Buongiorno {nome}! Porta aperta.",
        "Buongiorno {nome}, entra pure. Ti apro la porta.",
        "Buongiorno {nome}, bentornata a casa. Porta aperta.",
        "Ciao {nome}, buongiorno! Ti apro subito.",
    ],
    ("mattina", "M"): [
        "Buongiorno {nome}! Porta aperta.",
        "Buongiorno {nome}, entra pure. Ti apro la porta.",
        "Buongiorno {nome}, bentornato a casa. Porta aperta.",
        "Ciao {nome}, buongiorno! Ti apro subito.",
    ],
    ("mattina", ""): [
        "Buongiorno {nome}! Porta aperta.",
        "Buongiorno {nome}, entra pure. Ti apro la porta.",
        "Ciao {nome}, buongiorno! Ti apro subito.",
    ],
    ("pomeriggio", "F"): [
        "Buon pomeriggio {nome}! Porta aperta.",
        "Buon pomeriggio {nome}, entra pure. Ti apro la porta.",
        "Ciao {nome}, bentornata! Porta aperta.",
        "Buon pomeriggio {nome}, bentornata a casa. Ti apro subito.",
    ],
    ("pomeriggio", "M"): [
        "Buon pomeriggio {nome}! Porta aperta.",
        "Buon pomeriggio {nome}, entra pure. Ti apro la porta.",
        "Ciao {nome}, bentornato! Porta aperta.",
        "Buon pomeriggio {nome}, bentornato a casa. Ti apro subito.",
    ],
    ("pomeriggio", ""): [
        "Buon pomeriggio {nome}! Porta aperta.",
        "Ciao {nome}, entra pure. Ti apro la porta.",
    ],
    ("sera", "F"): [
        "Buonasera {nome}! Porta aperta.",
        "Buonasera {nome}, bentornata a casa. Porta aperta.",
        "Buonasera {nome}, entra pure. Ti apro la porta.",
        "Ciao {nome}, buonasera! Ti apro subito.",
    ],
    ("sera", "M"): [
        "Buonasera {nome}! Porta aperta.",
        "Buonasera {nome}, bentornato a casa. Porta aperta.",
        "Buonasera {nome}, entra pure. Ti apro la porta.",
        "Ciao {nome}, buonasera! Ti apro subito.",
    ],
    ("sera", ""): [
        "Buonasera {nome}! Porta aperta.",
        "Buonasera {nome}, entra pure. Ti apro la porta.",
    ],
    ("notte", "F"): [
        "Buonanotte {nome}, porta aperta.",
        "Ciao {nome}, bentornata. Ti apro la porta.",
        "Eccoti {nome}, porta aperta.",
    ],
    ("notte", "M"): [
        "Buonanotte {nome}, porta aperta.",
        "Ciao {nome}, bentornato. Ti apro la porta.",
        "Eccoti {nome}, porta aperta.",
    ],
    ("notte", ""): [
        "Buonanotte {nome}, porta aperta.",
        "Ciao {nome}, ti apro la porta.",
    ],
}

# Ultima frase scelta per ogni utente, per evitare di ripetere la stessa
# due volte di fila.
_ULTIMA: dict[str, str] = {}


def _formatta(tpl: str, nome: str) -> str:
    msg = tpl.format(nome=nome).strip()
    msg = " ".join(msg.split())  # collassa doppi spazi se nome=""
    msg = msg.replace(" ,", ",").replace(" !", "!").replace(" .", ".")
    return msg


def all_greetings(nome: str, genere: str = "") -> List[str]:
    """Tutte le frasi possibili per questo utente (per pre-generare la cache)."""
    nome = (nome or "").strip()
    g = _norm_gender(genere)
    viste: List[str] = []
    for slot in ("mattina", "pomeriggio", "sera", "notte"):
        templates = _TEMPLATES.get((slot, g)) or _TEMPLATES.get((slot, ""), [])
        for tpl in templates:
            msg = _formatta(tpl, nome)
            if msg not in viste:
                viste.append(msg)
    return viste


def build_greeting(nome: str, genere: str = "",
                   now: Optional[_dt.datetime] = None) -> str:
    """Genera una frase di saluto variabile.

    Args:
        nome: nome dell'utente. Se vuoto/None, viene rimosso dal template.
        genere: 'M' | 'F' | '' (sconosciuto).
        now: opzionale per test, datetime di riferimento.
    """
    nome = (nome or "").strip()
    g = _norm_gender(genere)
    slot = _time_slot(now)

    templates: List[str] = _TEMPLATES.get((slot, g)) or _TEMPLATES.get((slot, ""), [])
    if not templates:
        templates = ["Ciao {nome}, porta aperta."]

    chiave = nome.lower()
    ultima = _ULTIMA.get(chiave)
    scelte = [t for t in templates if t != ultima] or templates
    tpl = random.choice(scelte)
    _ULTIMA[chiave] = tpl
    return _formatta(tpl, nome)

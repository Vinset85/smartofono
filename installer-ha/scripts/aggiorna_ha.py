#!/usr/bin/env python3
"""Aggiorna i componenti del videocitofono su un Home Assistant gia' in uso.

Lo lancia deploy.sh dentro il contenitore `homeassistant`. Tocca solo quello
che appartiene al videocitofono: automazioni e script vengono sostituiti uno
per uno, per id e per nome, e tutto il resto dell'impianto resta com'e'.
configuration.yaml non viene modificato: se manca qualcosa, lo si dice.

Prima di scrivere fa una copia in /config/vc-backups/. Se Home Assistant
giudica non valida la configurazione, o non risponde, rimette i file di prima.
Non riavvia. SUPERVISOR_TOKEN deve essere quello dell'addon SSH: quello del
contenitore di Home Assistant non apre le sue stesse API.
"""
import asyncio
import datetime
import hashlib
import os
import re
import shutil
import sys
from pathlib import Path

import aiohttp
import yaml

SRC = Path(__file__).resolve().parents[1]
CFG = Path("/config")
API = "http://supervisor/core/api"
TOKEN = os.environ["SUPERVISOR_TOKEN"]
COPIE_DA_TENERE = 5


class _Loader(yaml.SafeLoader):
    """Accetta !secret, !include e simili senza risolverli."""


_Loader.add_multi_constructor("!", lambda loader, tag, node: str(node.value))


def _yaml(testo):
    return yaml.load(testo, Loader=_Loader)  # noqa: S506 - deriva da SafeLoader


def _blocchi(testo, inizio):
    """Divide un file YAML nelle sue voci di primo livello, commenti inclusi."""
    punti = [(m.start(), m.group(1)) for m in re.finditer(inizio, testo, re.M)]
    fine = [p for p, _ in punti[1:]] + [len(testo)]
    return {nome: (a, b) for (a, nome), b in zip(punti, fine)}


def unisci(vivo, repo, inizio):
    """Sostituisce in `vivo` le voci presenti in `repo`; aggiunge le nuove."""
    da_repo = _blocchi(repo, inizio)
    for nome, (a, b) in da_repo.items():
        nuovo = repo[a:b].rstrip() + "\n"
        posto = _blocchi(vivo, inizio).get(nome)
        if posto:
            vivo = vivo[:posto[0]] + nuovo + vivo[posto[1]:]
        else:
            vivo = vivo.rstrip() + "\n" + nuovo
    return vivo


AUTOMAZIONI = r"^- id: ['\"]?([^'\"\n]+)['\"]?$"
SCRIPT = r"^([a-z0-9_]+):[ \t]*$"


def prepara():
    """Restituisce {destinazione: contenuto} per i soli file cambiati."""
    voluti = {}
    for cartella, filtro in (("pyscript", "**/*.py"), ("www", "*"), ("themes", "*.yaml")):
        for f in sorted((SRC / cartella).glob(filtro)):
            if f.is_file():
                voluti[CFG / cartella / f.relative_to(SRC / cartella)] = f.read_bytes()
    for nome, inizio in (("automations", AUTOMAZIONI), ("scripts", SCRIPT)):
        vivo = (CFG / f"{nome}.yaml").read_text(encoding="utf-8")
        repo = (SRC / "packages" / f"{nome}.yaml.fixed").read_text(encoding="utf-8")
        nuovo = unisci(vivo, repo, inizio)
        prima, dopo = _yaml(vivo) or {}, _yaml(nuovo)
        chiavi = (lambda d: {str(v.get("id")) for v in d}) if nome == "automations" else set
        persi = chiavi(prima) - chiavi(dopo)
        if persi:
            raise SystemExit(f"ERRORE: {nome}.yaml perderebbe {sorted(persi)}")
        voluti[CFG / f"{nome}.yaml"] = nuovo.encode("utf-8")
    return {d: c for d, c in voluti.items() if not d.exists() or d.read_bytes() != c}


def mancanti():
    """Helper e sensori previsti dal repo e assenti in configuration.yaml."""
    def voci(testo):
        dati = _yaml(testo)
        trovate = set(re.findall(r"^\s*unique_id: (vc_\w+)", testo, re.M))
        for dominio, valori in dati.items():
            if dominio.startswith("input_") and isinstance(valori, dict):
                trovate |= {f"{dominio}.{k}" for k in valori}
        return trovate
    repo = (SRC / "packages/configuration.yaml.fixed").read_text(encoding="utf-8")
    return sorted(voci(repo) - voci((CFG / "configuration.yaml").read_text(encoding="utf-8")))


def copia(file):
    radice = CFG / "vc-backups"
    dest = radice / ("deploy-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    for f in file:
        if f.exists():
            d = dest / f.relative_to(CFG)
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, d)
    for vecchia in sorted(radice.glob("deploy-*"))[:-COPIE_DA_TENERE]:
        shutil.rmtree(vecchia)
    return dest


def ripristina(dest, file):
    for f in file:
        d = dest / f.relative_to(CFG)
        if d.exists():
            shutil.copy2(d, f)
        else:
            f.unlink(missing_ok=True)


async def risorse(ws, cambiati):
    """Cambia ?v= alle card aggiornate, cosi' i browser non usano la cache."""
    async def chiedi(n, **msg):
        await ws.send_json({"id": n, **msg})
        while True:
            r = await ws.receive_json()
            if r.get("id") == n and r.get("type") == "result":
                return r
    await ws.receive_json()
    await ws.send_json({"type": "auth", "access_token": TOKEN})
    if (await ws.receive_json()).get("type") != "auth_ok":
        print("  risorse: accesso rifiutato, da aggiornare a mano")
        return
    elenco = (await chiedi(1, type="lovelace/resources"))["result"]
    n = 1
    for f in cambiati:
        url = "/local/" + f.name
        for r in elenco:
            if r["url"].split("?")[0] == url:
                n += 1
                v = hashlib.sha256(f.read_bytes()).hexdigest()[:10]
                esito = await chiedi(n, type="lovelace/resources/update",
                                     resource_id=r["id"], res_type=r["type"], url=f"{url}?v={v}")
                print(f"  risorsa {f.name}: {'ok' if esito['success'] else esito.get('error')}")


async def main():
    prova = "--prova" in sys.argv
    cambi = prepara()
    for d in cambi:
        print(f"  {'cambierebbe' if prova else 'aggiorno'} {d}")
    for voce in mancanti():
        print(f"  ATTENZIONE: in configuration.yaml manca {voce}")
    if prova or not cambi:
        print("==> niente da aggiornare" if not cambi else "==> prova: nessun file scritto")
        return
    dest = copia(cambi)
    for d, contenuto in cambi.items():
        d.parent.mkdir(parents=True, exist_ok=True)
        d.write_bytes(contenuto)
    testa = {"Authorization": f"Bearer {TOKEN}"}
    async with aiohttp.ClientSession(headers=testa) as s:
        try:
            async with s.post(f"{API}/config/core/check_config") as r:
                r.raise_for_status()
                esito = await r.json()
            errore = None if esito.get("result") == "valid" else esito.get("errors")
        except (aiohttp.ClientError, ValueError) as e:
            errore = f"verifica non riuscita: {e}"
        if errore:
            ripristina(dest, cambi)
            raise SystemExit(f"ERRORE, rimessi i file di prima: {errore}")
        servizi = []
        if any(d.parts[2] == "pyscript" for d in cambi):
            servizi.append("pyscript/reload")
        if CFG / "scripts.yaml" in cambi:
            servizi.append("script/reload")
        if CFG / "automations.yaml" in cambi:
            servizi.append("automation/reload")
        if any(d.parts[2] == "themes" for d in cambi):
            servizi.append("frontend/reload_themes")
        for nome in servizi:
            async with s.post(f"{API}/services/{nome}", json={}) as r:
                print(f"  {nome}: {r.status}")
        card = [d for d in cambi if d.parent == CFG / "www" and d.suffix == ".js"]
        if card:
            async with s.ws_connect("ws://supervisor/core/websocket") as ws:
                await risorse(ws, card)
            async with s.post(f"{API}/services/mqtt/publish",
                              json={"topic": "videocitofono/ha_reload", "payload": "reload"}) as r:
                print(f"  ricarica dei tablet: {r.status}")
    print(f"==> fatto. File di prima in {dest}")


if __name__ == "__main__":
    asyncio.run(main())

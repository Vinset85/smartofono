"""Copia giornaliera delle copie di sicurezza del Pi (migrazione da pyscript/copia_pi.py)."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Callable

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_time_change

from .const import (
    CONF_HOST,
    CONF_NOTIFY_SERVICE,
    DEFAULT_HOST,
    DEFAULT_NOTIFY_SERVICE,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)
CHIAVI = "/config/.ssh-videocitofono"
DEST = "/config/vc-backups/pi"
DA_TENERE = 7
GIORNI_MAX = 3
AVVISO = "videocitofono_copia_pi"


def _preleva(pi: str, chiavi: str, dest: str, da_tenere: int) -> str:
    """Copia, controlla (sha256 + tar) e ruota. Ritorna il nome dell'ultima copia."""
    import hashlib
    import os
    import re
    import subprocess
    import tarfile

    ssh = [
        "ssh", "-i", f"{chiavi}/id_ed25519", "-o", "BatchMode=yes",
        "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=15", "-o", "StrictHostKeyChecking=yes",
        "-o", f"UserKnownHostsFile={chiavi}/known_hosts", pi,
    ]
    os.makedirs(dest, mode=0o700, exist_ok=True)
    r = subprocess.run(ssh + ["nome"], capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise RuntimeError(r.stderr.strip()[-200:] or "il Pi non risponde")
    impronta, nome = r.stdout.split()
    if not re.fullmatch(r"vc-backup-\d{8}-\d{6}\.tar\.gz", nome):
        raise RuntimeError("nome della copia inatteso")
    finale = os.path.join(dest, nome)
    if not os.path.exists(finale):
        parziale = os.path.join(dest, "in-arrivo.tmp")
        try:
            fd = os.open(parziale, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as f:
                subprocess.run(ssh + [nome], stdout=f, check=True, timeout=900)
            h = hashlib.sha256()
            with open(parziale, "rb") as f:
                for blocco in iter(lambda: f.read(1 << 20), b""):
                    h.update(blocco)
            if h.hexdigest() != impronta:
                raise RuntimeError("copia arrivata danneggiata")
            with tarfile.open(parziale) as t:
                if "app/config/config.yaml" not in t.getnames():
                    raise RuntimeError("copia incompleta")
            os.replace(parziale, finale)
        finally:
            if os.path.exists(parziale):
                os.remove(parziale)
    copie = sorted(n for n in os.listdir(dest) if n.startswith("vc-backup-"))
    for vecchia in copie[:-da_tenere]:
        os.remove(os.path.join(dest, vecchia))
    return nome


class SmartofonoBackup:
    """Ogni giorno alle 09:30 preleva l'ultima copia dal Pi via SSH con chiave dedicata."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self._hass = hass
        self._entry = entry
        self._host = entry.options.get(CONF_HOST, entry.data.get(CONF_HOST, DEFAULT_HOST))

    async def _notify_failure(self, errore: str) -> None:
        await self._hass.services.async_call(
            "persistent_notification",
            "create",
            {
                "title": "Videocitofono — copia di sicurezza",
                "message": f"Copia sul mini PC non riuscita: {errore}.",
                "notification_id": AVVISO,
            },
            blocking=False,
        )
        notify_service = self._entry.options.get(
            CONF_NOTIFY_SERVICE, self._entry.data.get(CONF_NOTIFY_SERVICE, DEFAULT_NOTIFY_SERVICE)
        ).strip()
        if notify_service and "." in notify_service:
            domain, name = notify_service.split(".", 1)
            try:
                await self._hass.services.async_call(
                    domain,
                    name,
                    {
                        "title": "Videocitofono",
                        "message": "Copia di sicurezza del videocitofono non riuscita.",
                        "data": {"tag": AVVISO, "group": "videocitofono", "channel": "Videocitofono"},
                    },
                    blocking=False,
                )
            except HomeAssistantError:
                pass

    async def async_run(self) -> None:
        pi = f"vinset@{self._host}"
        errore: str | None = None
        try:
            nome = await self._hass.async_add_executor_job(_preleva, pi, CHIAVI, DEST, DA_TENERE)
            fatta = datetime.strptime(nome[10:25], "%Y%m%d-%H%M%S")
            giorni = (datetime.now() - fatta).days
            if giorni >= GIORNI_MAX:
                errore = f"l'ultima copia fatta dal Pi è di {giorni} giorni fa"
            else:
                _LOGGER.info("Smartofono: copia del Pi al sicuro: %s", nome)
        except Exception as err:  # noqa: BLE001
            errore = str(err)
        if errore is None:
            await self._hass.services.async_call(
                "persistent_notification", "dismiss", {"notification_id": AVVISO}, blocking=False
            )
            return
        _LOGGER.error("Smartofono: copia del Pi non riuscita: %s", errore)
        await self._notify_failure(errore)

    async def async_start(self) -> list[Callable[[], None]]:
        @callback
        def _at_0930(_now: datetime) -> None:
            self._hass.async_create_task(self.async_run())

        cancel = async_track_time_change(self._hass, _at_0930, hour=9, minute=30, second=0)

        if not self._hass.services.has_service(DOMAIN, "copia_pi"):

            async def _handle(_call: Any) -> None:
                await self.async_run()

            self._hass.services.async_register(DOMAIN, "copia_pi", _handle)

        _LOGGER.info("Smartofono: copia giornaliera del Pi attiva (09:30)")
        return [cancel]

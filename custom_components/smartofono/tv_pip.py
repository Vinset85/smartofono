"""Picture-in-picture sulle Android TV via PiPup (migrazione da pyscript/tv_pip.py)."""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import time
from typing import Any, Callable
from urllib.parse import urlencode

import voluptuous as vol
from aiohttp import ClientTimeout, web
from homeassistant.components import mqtt
from homeassistant.components.http import HomeAssistantView
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_state_change_event

from .const import (
    CONF_HOST,
    CONF_MQTT_PREFIX,
    DEFAULT_HOST,
    DEFAULT_MQTT_PREFIX,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)
PIP_PORT = 7979
POPUP_ID = "videocitofono"
WEBHOOK_ID = "smartofono_tv_ui"


def _tv_mac_sync(config_dir: str) -> list[str]:
    try:
        righe = open(os.path.join(config_dir, "secrets.yaml"), encoding="utf-8").read().splitlines()
    except OSError:
        return []
    for riga in righe:
        if riga.startswith("videocitofono_tv_mac:"):
            valore = riga.split(":", 1)[1].strip().strip("'\"")
            return [m.strip().lower() for m in valore.split(",") if m.strip()]
    return []


def _arp_ipv4(mac: str) -> list[str]:
    found: list[str] = []
    try:
        lines = open("/proc/net/arp", encoding="utf-8").read().splitlines()[1:]
    except OSError:
        lines = []
    for line in lines:
        parts = line.split()
        if len(parts) < 4:
            continue
        ip, flags, hw = parts[0], parts[2], parts[3]
        if hw.lower() == mac and flags != "0x0" and ip.count(".") == 3:
            found.append(ip)
    return found


def _configured_hosts_sync(config_dir: str) -> list[str]:
    hosts: list[str] = []
    path = os.path.join(config_dir, ".storage", "core.config_entries")
    try:
        raw = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return hosts
    data = raw.get("data") or {} if isinstance(raw, dict) else {}
    for entry in data.get("entries") or []:
        if entry.get("domain") != "androidtv_remote":
            continue
        host = str((entry.get("data") or {}).get("host") or "").strip()
        if host:
            hosts.append(host)
    return hosts


def _targets_sync(config_dir: str) -> list[str]:
    hosts: list[str] = []
    for mac in _tv_mac_sync(config_dir):
        hosts.extend(_arp_ipv4(mac))
    hosts.extend(_configured_hosts_sync(config_dir))
    out: list[str] = []
    for host in hosts:
        if host not in out:
            out.append(host)
    return out


class SmartofonoTvPip:
    """Mostra/chiude il riquadro PiPup sulle Android TV e gestisce i suoi pulsanti."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, publish_cmd: Any) -> None:
        self._hass = hass
        self._entry = entry
        self._publish_cmd = publish_cmd
        self._prefix = entry.options.get(
            CONF_MQTT_PREFIX, entry.data.get(CONF_MQTT_PREFIX, DEFAULT_MQTT_PREFIX)
        ).strip("/")
        self._host = entry.options.get(CONF_HOST, entry.data.get(CONF_HOST, DEFAULT_HOST))
        self._nonces: dict[str, float] = {}
        self._cancels: list[Callable[[], None]] = []
        self._webhook_registered = False

    # -- discovery TV ----------------------------------------------------
    async def _targets(self) -> list[str]:
        return await self._hass.async_add_executor_job(_targets_sync, self._hass.config.config_dir)

    @staticmethod
    def _base_url(host: str) -> str:
        if ":" in host and not host.startswith("["):
            return f"http://[{host}]:{PIP_PORT}"
        return f"http://{host}:{PIP_PORT}"

    async def _post(self, url: str, body: dict[str, Any]) -> Any:
        session = async_get_clientsession(self._hass)
        try:
            async with session.post(
                url, json=body, timeout=ClientTimeout(total=2)
            ) as resp:
                return resp.status
        except Exception as err:  # noqa: BLE001
            return type(err).__name__

    async def _each(self, url_for: Callable[[str], str], body: dict[str, Any]) -> None:
        hosts = await self._targets()
        if not hosts:
            _LOGGER.warning("Smartofono TV PiP: nessuna Android TV da raggiungere")
            return
        results: list[str] = []
        for host in hosts:
            results.append(f"{host}:{await self._post(url_for(host), body)}")
        _LOGGER.info("Smartofono TV PiP %s", " ".join(results))

    def _issue_nonce(self) -> str:
        now = time.time()
        self._nonces = {k: v for k, v in self._nonces.items() if v >= now}
        nonce = base64.urlsafe_b64encode(os.urandom(18)).decode("ascii").rstrip("=")
        self._nonces[nonce] = now + 220
        return nonce

    def _nonce_ok(self, nonce: str) -> bool:
        exp = self._nonces.get(str(nonce or ""))
        return bool(exp and exp >= time.time())

    @staticmethod
    def _first_name(campanello: str) -> str:
        raw = str(campanello or "").strip()
        parts = raw.replace("_", " ").split()
        first = parts[0].capitalize() if parts else ""
        if first.lower() in ("", "sconosciuto", "unknown", "unavailable", "none", "visitatore", "default", "Test"):
            return "Test" if raw.strip().lower().startswith("test") else ""
        return first

    async def async_show(self, campanello: str = "") -> None:
        origin = (self._hass.config.external_url or self._hass.config.internal_url or "").rstrip("/")
        if not origin:
            _LOGGER.warning("Smartofono TV PiP: pagina non preparata (URL HA mancante)")
            return
        nonce = self._issue_nonce()
        first = self._first_name(campanello)
        phrase = f"Cercano {first}…" if first else "Cercano qualcuno…"
        page = f"http://{self._host}:8091/?" + urlencode({"n": first})
        await self._each(
            lambda h: f"{self._base_url(h)}/notify",
            {
                "id": POPUP_ID,
                "duration": 200,
                "position": 2,
                "padding": 10,
                "title": "Citofono di casa",
                "titleColor": "#F6E7C1",
                "titleSize": 15,
                "message": phrase,
                "messageColor": "#FFFFFF",
                "messageSize": 18,
                "backgroundColor": "#14161A",
                "borderColor": "#C6A15B",
                "borderWidth": 2,
                "cornerRadius": 18,
                "buttonSize": 16,
                "buttonTextColor": "#FFFFFF",
                "buttons": [
                    {"id": "door", "label": "Apri porta", "backgroundColor": "#2e7d32"},
                    {"id": "end", "label": "Chiudi", "backgroundColor": "#d33"},
                ],
                "callback": f"{origin}/api/webhook/{WEBHOOK_ID}?" + urlencode({"nonce": nonce}),
                "media": {"web": {"uri": page, "width": 480, "height": 270}},
            },
        )

    async def async_hide(self) -> None:
        await self._each(lambda h: f"{self._base_url(h)}/cancel?id={POPUP_ID}", {})

    # -- webhook pulsanti TV ---------------------------------------------
    async def _handle_webhook(self, request: web.Request) -> web.Response:
        params = dict(request.query)
        nonce = params.get("nonce", "")
        blob_parts = [json.dumps(params)]
        try:
            text = await request.text()
            if text:
                blob_parts.append(text)
                try:
                    data = json.loads(text)
                    if isinstance(data, dict):
                        for key in ("buttonId", "button", "id", "action"):
                            if data.get(key):
                                blob_parts.append(str(data[key]))
                except ValueError:
                    pass
        except Exception:  # noqa: BLE001
            pass
        blob = " ".join(blob_parts).lower()
        if not self._nonce_ok(nonce):
            _LOGGER.warning("Smartofono TV PiP: azione rifiutata (nonce non valido)")
            return web.Response(status=403, text="forbidden")
        if re.search(r"\b(door|apri)\b", blob) or "apri_porta" in blob:
            await self._publish_cmd(self._hass, self._entry, "apri_porta")
        elif "risposto_audio" in blob or "respond_audio" in blob:
            await mqtt.async_publish(self._hass, f"{self._prefix}/chiamata", "risposto_audio", qos=0, retain=False)
        elif "risposto_video" in blob or "respond_video" in blob:
            await mqtt.async_publish(self._hass, f"{self._prefix}/chiamata", "risposto_video", qos=0, retain=False)
        elif re.search(r"\b(end|chiudi)\b", blob):
            await mqtt.async_publish(self._hass, f"{self._prefix}/chiamata", "terminata", qos=0, retain=False)
        else:
            _LOGGER.warning("Smartofono TV PiP: azione sconosciuta: %s", blob[:120])
        return web.Response(status=200, text="ok")

    async def async_start(self, auto: bool = False) -> None:
        if not self._webhook_registered:
            self._hass.http.register_view(_TvWebhookView(self))
            self._webhook_registered = True

        if not self._hass.services.has_service(DOMAIN, "tv_pip"):

            async def _handle_tv_pip(call: ServiceCall) -> None:
                modo = str(call.data.get("modo") or "show").strip().lower()
                if modo == "hide":
                    await self.async_hide()
                else:
                    await self.async_show(str(call.data.get("campanello") or ""))

            self._hass.services.async_register(
                DOMAIN,
                "tv_pip",
                _handle_tv_pip,
                schema=vol.Schema(
                    {
                        vol.Optional("modo", default="show"): vol.In(["show", "hide"]),
                        vol.Optional("campanello", default=""): str,
                    }
                ),
            )

        if auto:
            state_entity = "sensor.smartofono_stato_chiamata"

            @callback
            def _on_state(event: Any) -> None:
                new = event.data.get("new_state")
                old = event.data.get("old_state")
                new_s = new.state if new else ""
                old_s = old.state if old else ""
                if new_s == "chiamata_in_corso" and old_s != "chiamata_in_corso":
                    camp = ""
                    st = self._hass.states.get("sensor.smartofono_ultimo_campanello")
                    if st:
                        camp = st.state
                    self._hass.async_create_task(self.async_show(camp))
                elif old_s == "chiamata_in_corso" and new_s != "chiamata_in_corso":
                    self._hass.async_create_task(self.async_hide())

            self._cancels.append(
                async_track_state_change_event(self._hass, [state_entity], _on_state)
            )
            _LOGGER.info("Smartofono: TV PiP automatico attivo")

    async def async_stop(self) -> None:
        for cancel in self._cancels:
            try:
                cancel()
            except Exception:  # noqa: BLE001
                pass
        self._cancels.clear()


class _TvWebhookView(HomeAssistantView):
    """Endpoint pulsanti PiPup: /api/webhook/smartofono_tv_ui?nonce=... (nonce monouso con scadenza)."""

    url = "/api/webhook/smartofono_tv_ui"
    name = "api:webhook:smartofono_tv_ui"
    requires_auth = False

    def __init__(self, owner: SmartofonoTvPip) -> None:
        self._owner = owner

    async def get(self, request: web.Request) -> web.Response:
        return await self._owner._handle_webhook(request)

    async def post(self, request: web.Request) -> web.Response:
        return await self._owner._handle_webhook(request)

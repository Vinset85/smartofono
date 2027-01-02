"""Gestione notifiche push (chiamata, foto visitatore, azione Apri porta)."""
from __future__ import annotations

import json
import logging
from typing import Any

from homeassistant.components import mqtt
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback

from .const import (
    CONF_MQTT_PREFIX,
    CONF_NOTIFICATIONS_ENABLED,
    CONF_NOTIFY_SERVICE,
    DEFAULT_MQTT_PREFIX,
    DEFAULT_NOTIFY_SERVICE,
)

_LOGGER = logging.getLogger(__name__)
TAG_CHIAMATA = "videocitofono_chiamata"
NAV_PATH = "/lovelace/conversazione"


class SmartofonoNotifier:
    """Invia e aggiorna le notifiche push di chiamata senza duplicare il suono."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, publish_cmd: Any) -> None:
        self._hass = hass
        self._entry = entry
        self._publish_cmd = publish_cmd
        self._prefix = entry.options.get(
            CONF_MQTT_PREFIX, entry.data.get(CONF_MQTT_PREFIX, DEFAULT_MQTT_PREFIX)
        ).strip("/")
        self._notify_service = entry.options.get(
            CONF_NOTIFY_SERVICE, entry.data.get(CONF_NOTIFY_SERVICE, DEFAULT_NOTIFY_SERVICE)
        ).strip()
        self._enabled = bool(
            entry.options.get(
                CONF_NOTIFICATIONS_ENABLED,
                entry.data.get(CONF_NOTIFICATIONS_ENABLED, False),
            )
        )
        self._in_corso = False
        self._caller = "qualcuno"
        self._unsubs: list[Any] = []

    async def async_start(self) -> None:
        if not self._enabled or not self._notify_service:
            return

        @callback
        def _on_chiamata(msg: mqtt.ReceiveMessage) -> None:
            raw = (msg.payload or "").strip()
            stato = raw
            camp = ""
            if raw.startswith("{"):
                try:
                    d = json.loads(raw)
                    stato = str(d.get("stato", ""))
                    camp = str(d.get("campanello", ""))
                except ValueError:
                    pass
            if stato == "chiamata_in_corso":
                self._in_corso = True
                self._caller = camp.replace("_", " ").title() if camp else "qualcuno"
                self._schedule(self._send_call(with_photo=False))
            elif stato.startswith("risposto") or stato in (
                "terminata",
                "annullata",
                "idle",
                "porta_aperta",
            ):
                if self._in_corso:
                    self._in_corso = False
                    self._schedule(self._clear_call())

        @callback
        def _on_foto(_msg: mqtt.ReceiveMessage) -> None:
            if self._in_corso:
                self._schedule(self._send_call(with_photo=True))

        @callback
        def _on_action(event: Event) -> None:
            if event.data.get("action") == "VC_APRI_PORTA":
                self._schedule(self._publish_cmd(self._hass, self._entry, "apri_porta"))

        self._unsubs.append(
            await mqtt.async_subscribe(self._hass, f"{self._prefix}/chiamata", _on_chiamata, qos=0)
        )
        self._unsubs.append(
            await mqtt.async_subscribe(
                self._hass, f"{self._prefix}/visitatore/foto", _on_foto, qos=0, encoding=None
            )
        )
        self._unsubs.append(
            self._hass.bus.async_listen("mobile_app_notification_action", _on_action)
        )
        _LOGGER.info("Smartofono: notifiche integrate attive su %s", self._notify_service)

    def _schedule(self, coro: Any) -> None:
        """Crea il task sull'event loop (le callback MQTT possono girare fuori)."""
        self._hass.loop.call_soon_threadsafe(
            lambda: self._hass.async_create_task(coro)
        )

    async def async_stop(self) -> None:
        for unsub in self._unsubs:
            try:
                unsub()
            except Exception:
                pass
        self._unsubs.clear()

    async def _call_notify(self, payload: dict[str, Any]) -> None:
        service = self._notify_service
        if "." in service:
            domain, name = service.split(".", 1)
        else:
            domain, name = "notify", service
        await self._hass.services.async_call(domain, name, payload, blocking=False)

    async def _send_call(self, with_photo: bool) -> None:
        data: dict[str, Any] = {
            "url": NAV_PATH,
            "clickAction": NAV_PATH,
            "tag": TAG_CHIAMATA,
            "group": "videocitofono",
            "channel": "Videocitofono",
            "importance": "high",
            "priority": "high",
            "ttl": 0,
            "notification_icon": "mdi:doorbell-video",
            "actions": [
                {"action": "VC_APRI_PORTA", "title": "Apri porta"},
                {"action": "URI", "title": "Apri conversazione", "uri": NAV_PATH},
            ],
            "push": {
                "sound": "none" if with_photo else "default",
                "interruption-level": "time-sensitive",
            },
        }
        if with_photo:
            data["alert_once"] = True
            # Senza query (?v= / ?token=): su iOS evitiamo il 404 da %3F
            data["image"] = "/api/image_proxy/image.smartofono_visitatore"
        else:
            data["presentation_options"] = ["alert", "sound", "badge"]

        await self._call_notify(
            {
                "title": "Videocitofono",
                "message": f"Suonano alla porta. Cercano {self._caller}",
                "data": data,
            }
        )

    async def _clear_call(self) -> None:
        await self._call_notify(
            {
                "message": "clear_notification",
                "data": {"tag": TAG_CHIAMATA},
            }
        )

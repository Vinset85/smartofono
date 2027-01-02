"""Registro chiamate e audit persistente in HA .storage (mai in /config/www)."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Callable

from homeassistant.components import mqtt
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store

from .const import CONF_MQTT_PREFIX, DEFAULT_MQTT_PREFIX, DOMAIN

_LOGGER = logging.getLogger(__name__)
STORAGE_VERSION = 1
MAX_ENTRIES = 100


class SmartofonoHistory:
    """Raccoglie eventi di chiamata, apertura e audit da MQTT e li salva in .storage."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self._hass = hass
        self._entry = entry
        self._prefix = entry.options.get(
            CONF_MQTT_PREFIX, entry.data.get(CONF_MQTT_PREFIX, DEFAULT_MQTT_PREFIX)
        ).strip("/")
        self._store: Store[list[dict[str, Any]]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}_{entry.entry_id}_history"
        )
        self.entries: list[dict[str, Any]] = []
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[Any] = []

    def add_listener(self, cb: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(cb)

        def _remove() -> None:
            if cb in self._listeners:
                self._listeners.remove(cb)

        return _remove

    def _notify(self) -> None:
        for cb in list(self._listeners):
            try:
                cb()
            except Exception:
                pass

    async def async_start(self) -> None:
        loaded = await self._store.async_load()
        if isinstance(loaded, list):
            self.entries = loaded[-MAX_ENTRIES:]

        def _schedule_record(kind: str, payload: str) -> None:
            # HA segnala le callback MQTT fuori dall'event loop: salta sempre                                sul loop prima di scrivere stato e salvare.
            self._hass.loop.call_soon_threadsafe(self._record, kind, payload)

        for topic_suffix, kind in (
            ("chiamata", "chiamata"),
            ("apertura", "apertura"),
            ("audit", "audit"),
        ):
            @callback
            def _make_cb(k: str):
                def _cb(msg: mqtt.ReceiveMessage) -> None:
                    _schedule_record(k, msg.payload)
                return _cb

            self._unsubs.append(
                await mqtt.async_subscribe(
                    self._hass, f"{self._prefix}/{topic_suffix}", _make_cb(kind), qos=0
                )
            )
        self._notify()
        _LOGGER.info("Smartofono: registro eventi avviato (%d voci)", len(self.entries))

    def _record(self, kind: str, payload: str) -> None:
        """Registra un evento (solo event loop: qui async_create_task e' sicuro)."""
        raw = (payload or "").strip()
        detail: Any = raw
        if raw.startswith("{"):
            try:
                detail = json.loads(raw)
            except ValueError:
                pass
        self.entries.append(
            {
                "ts": datetime.now(timezone.utc).isoformat(),
                "tipo": kind,
                "dettaglio": detail,
            }
        )
        if len(self.entries) > MAX_ENTRIES:
            self.entries = self.entries[-MAX_ENTRIES:]
        self._notify()
        self._hass.async_create_task(self._store.async_save(self.entries))

    async def async_clear(self) -> None:
        self.entries = []
        await self._store.async_save(self.entries)
        self._notify()

    async def async_stop(self) -> None:
        for unsub in self._unsubs:
            try:
                unsub()
            except Exception:
                pass
        self._unsubs.clear()

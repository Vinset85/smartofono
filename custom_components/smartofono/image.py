"""Entità immagine visitatore (JPEG da MQTT) per Smartofono."""
from __future__ import annotations

from typing import Any

from homeassistant.components import mqtt
from homeassistant.components.image import ImageEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from . import build_device_info
from .const import CONF_MQTT_PREFIX, DEFAULT_MQTT_PREFIX


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    prefix = entry.options.get(
        CONF_MQTT_PREFIX, entry.data.get(CONF_MQTT_PREFIX, DEFAULT_MQTT_PREFIX)
    ).strip("/")
    async_add_entities([SmartofonoVisitatoreImage(hass, entry, prefix)])


class SmartofonoVisitatoreImage(ImageEntity):
    _attr_has_entity_name = True
    _attr_name = "Visitatore"
    _attr_icon = "mdi:account-box-outline"
    _attr_content_type = "image/jpeg"

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, prefix: str) -> None:
        super().__init__(hass)
        self._prefix = prefix
        self._attr_unique_id = f"{entry.entry_id}_visitatore"
        self._attr_device_info = build_device_info(entry)
        self._cached_image: bytes | None = None
        self._unsub: Any = None

    async def async_added_to_hass(self) -> None:
        @callback
        def _msg(msg: mqtt.ReceiveMessage) -> None:
            payload = msg.payload
            if isinstance(payload, (bytes, bytearray)) and payload:
                self._cached_image = bytes(payload)
                self._attr_image_last_updated = dt_util.utcnow()
                self.async_write_ha_state()

        self._unsub = await mqtt.async_subscribe(
            self.hass, f"{self._prefix}/visitatore/foto", _msg, qos=0, encoding=None
        )

    async def async_will_remove_from_hass(self) -> None:
        if self._unsub:
            self._unsub()
            self._unsub = None

    async def async_image(self) -> bytes | None:
        return self._cached_image

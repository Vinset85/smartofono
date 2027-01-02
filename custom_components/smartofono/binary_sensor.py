"""Sensore binario porta aperta (contatto magnetico GPIO22) per Smartofono."""
from __future__ import annotations

import json
from typing import Any

from homeassistant.components import mqtt
from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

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
    async_add_entities([SmartofonoPortaBinarySensor(entry, prefix)])


class SmartofonoPortaBinarySensor(BinarySensorEntity):
    _attr_has_entity_name = True
    _attr_name = "Porta"
    _attr_device_class = BinarySensorDeviceClass.DOOR

    def __init__(self, entry: ConfigEntry, prefix: str) -> None:
        self._prefix = prefix
        self._attr_unique_id = f"{entry.entry_id}_porta"
        self._attr_device_info = build_device_info(entry)
        self._attr_is_on: bool | None = None
        self._unsub: Any = None

    async def async_added_to_hass(self) -> None:
        @callback
        def _msg(msg: mqtt.ReceiveMessage) -> None:
            raw = (msg.payload or "").strip()
            if raw.startswith("{"):
                try:
                    d = json.loads(raw)
                    st = str(d.get("stato", "")).lower()
                    self._attr_is_on = st in ("aperta", "open", "on", "true", "1")
                except ValueError:
                    return
            else:
                self._attr_is_on = raw.lower() in ("aperta", "open", "on", "true", "1")
            self.async_write_ha_state()

        self._unsub = await mqtt.async_subscribe(
            self.hass, f"{self._prefix}/porta/stato", _msg, qos=0
        )

    async def async_will_remove_from_hass(self) -> None:
        if self._unsub:
            self._unsub()
            self._unsub = None

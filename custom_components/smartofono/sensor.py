"""Sensori MQTT di Smartofono (stato chiamata, ultimo campanello, salute pannello)."""
from __future__ import annotations

import json
from typing import Any

from homeassistant.components import mqtt
from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import build_device_info
from .const import CONF_MQTT_PREFIX, DEFAULT_MQTT_PREFIX, DOMAIN


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    prefix = entry.options.get(
        CONF_MQTT_PREFIX, entry.data.get(CONF_MQTT_PREFIX, DEFAULT_MQTT_PREFIX)
    ).strip("/")
    entities: list[SensorEntity] = [
        SmartofonoChiamataSensor(entry, prefix),
        SmartofonoCampanelloSensor(entry, prefix),
        SmartofonoHealthSensor(entry, prefix),
    ]
    history = hass.data.get(DOMAIN, {}).get(f"{entry.entry_id}_history")
    if history is not None:
        entities.append(SmartofonoRegistroSensor(entry, history))
    entities.append(SmartofonoGuestPinsSensor(entry, prefix))
    async_add_entities(entities)


def _parse_chiamata(payload: str) -> tuple[str, str | None]:
    raw = (payload or "").strip()
    if raw.startswith("{"):
        try:
            d = json.loads(raw)
            return str(d.get("stato", "idle")), d.get("campanello")
        except ValueError:
            pass
    return raw or "idle", None


class _BaseMqttSensor(SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, entry: ConfigEntry, prefix: str) -> None:
        self._entry = entry
        self._prefix = prefix
        self._attr_device_info = build_device_info(entry)
        self._unsub: Any = None

    async def async_will_remove_from_hass(self) -> None:
        if self._unsub:
            self._unsub()
            self._unsub = None


class SmartofonoChiamataSensor(_BaseMqttSensor):
    _attr_name = "Stato chiamata"
    _attr_icon = "mdi:phone-log"

    def __init__(self, entry: ConfigEntry, prefix: str) -> None:
        super().__init__(entry, prefix)
        self._attr_unique_id = f"{entry.entry_id}_stato_chiamata"
        self._attr_native_value = "idle"

    async def async_added_to_hass(self) -> None:
        @callback
        def _msg(msg: mqtt.ReceiveMessage) -> None:
            stato, _ = _parse_chiamata(msg.payload)
            self._attr_native_value = stato
            self.async_write_ha_state()

        self._unsub = await mqtt.async_subscribe(
            self.hass, f"{self._prefix}/chiamata", _msg, qos=0
        )


class SmartofonoCampanelloSensor(_BaseMqttSensor):
    _attr_name = "Ultimo campanello"
    _attr_icon = "mdi:doorbell"

    def __init__(self, entry: ConfigEntry, prefix: str) -> None:
        super().__init__(entry, prefix)
        self._attr_unique_id = f"{entry.entry_id}_ultimo_campanello"
        self._attr_native_value = ""

    async def async_added_to_hass(self) -> None:
        @callback
        def _msg(msg: mqtt.ReceiveMessage) -> None:
            _, camp = _parse_chiamata(msg.payload)
            if camp:
                self._attr_native_value = str(camp)
                self.async_write_ha_state()

        self._unsub = await mqtt.async_subscribe(
            self.hass, f"{self._prefix}/chiamata", _msg, qos=0
        )


class SmartofonoHealthSensor(_BaseMqttSensor):
    _attr_name = "Stato pannello"
    _attr_icon = "mdi:raspberry-pi"

    def __init__(self, entry: ConfigEntry, prefix: str) -> None:
        super().__init__(entry, prefix)
        self._attr_unique_id = f"{entry.entry_id}_health"
        self._attr_native_value = "unknown"
        self._attr_extra_state_attributes: dict[str, Any] = {}

    async def async_added_to_hass(self) -> None:
        @callback
        def _msg(msg: mqtt.ReceiveMessage) -> None:
            try:
                data = json.loads(msg.payload)
                self._attr_native_value = "ok" if data.get("ok", True) else "warning"
                self._attr_extra_state_attributes = data
            except ValueError:
                self._attr_native_value = str(msg.payload)[:64]
            self.async_write_ha_state()

        self._unsub = await mqtt.async_subscribe(
            self.hass, f"{self._prefix}/health", _msg, qos=0
        )


class SmartofonoRegistroSensor(SensorEntity):
    _attr_has_entity_name = True
    _attr_name = "Registro eventi"
    _attr_icon = "mdi:history"

    def __init__(self, entry: ConfigEntry, history: Any) -> None:
        self._history = history
        self._attr_unique_id = f"{entry.entry_id}_registro"
        self._attr_device_info = build_device_info(entry)
        self._unsub: Any = None

    @property
    def native_value(self) -> int:
        return len(self._history.entries)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"entries": list(reversed(self._history.entries[-20:]))}

    async def async_added_to_hass(self) -> None:
        self._unsub = self._history.add_listener(self.async_write_ha_state)

    async def async_will_remove_from_hass(self) -> None:
        if self._unsub:
            self._unsub()
            self._unsub = None


class SmartofonoGuestPinsSensor(_BaseMqttSensor):
    _attr_name = "PIN ospiti"
    _attr_icon = "mdi:key-variant"

    def __init__(self, entry: ConfigEntry, prefix: str) -> None:
        super().__init__(entry, prefix)
        self._attr_unique_id = f"{entry.entry_id}_guest_pins"
        self._attr_native_value = 0
        self._attr_extra_state_attributes: dict[str, Any] = {"items": []}

    async def async_added_to_hass(self) -> None:
        @callback
        def _msg(msg: mqtt.ReceiveMessage) -> None:
            try:
                data = json.loads(msg.payload)
                items = data.get("items", []) if isinstance(data, dict) else []
            except ValueError:
                items = []
            self._attr_native_value = len(items)
            self._attr_extra_state_attributes = {"items": items}
            self.async_write_ha_state()

        self._unsub = await mqtt.async_subscribe(
            self.hass, f"{self._prefix}/guest_pins/list", _msg, qos=0
        )

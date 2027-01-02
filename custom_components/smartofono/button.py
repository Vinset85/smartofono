"""Pulsanti rapidi Smartofono (Apri porta, Risveglia schermo, Riavvia pannello)."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import async_publish_cmd, build_device_info


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities(
        [
            SmartofonoButton(entry, "apri_porta", "Apri porta", "mdi:door-open"),
            SmartofonoButton(entry, "risveglia", "Risveglia schermo", "mdi:monitor-eye"),
            SmartofonoButton(entry, "restart_app", "Riavvia pannello", "mdi:restart"),
            SmartofonoButton(entry, "ota_update", "Aggiorna pannello (OTA)", "mdi:update"),
        ]
    )


class SmartofonoButton(ButtonEntity):
    _attr_has_entity_name = True

    def __init__(self, entry: ConfigEntry, action: str, name: str, icon: str) -> None:
        self._entry = entry
        self._action = action
        self._attr_name = name
        self._attr_icon = icon
        self._attr_unique_id = f"{entry.entry_id}_{action}"
        self._attr_device_info = build_device_info(entry)

    async def async_press(self) -> None:
        await async_publish_cmd(self.hass, self._entry, self._action)

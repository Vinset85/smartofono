"""Servizi HA per anagrafiche NFC/badge, volti e PIN ospiti su Smartofono."""
from __future__ import annotations

from typing import Any, Callable, Coroutine

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall

from .const import DOMAIN

PublishFn = Callable[
    [HomeAssistant, ConfigEntry, str, dict[str, Any] | None], Coroutine[Any, Any, None]
]

SERVICE_SPECS: tuple[tuple[str, str, vol.Schema], ...] = (
    (
        "nfc_iscrivi",
        "nfc_enroll",
        vol.Schema({vol.Required("nome"): str}),
    ),
    (
        "nfc_rimuovi",
        "nfc_delete",
        vol.Schema({vol.Required("uid"): str}),
    ),
    (
        "volto_iscrivi",
        "face_enroll",
        vol.Schema({vol.Required("nome"): str}),
    ),
    (
        "volto_rimuovi",
        "face_delete",
        vol.Schema({vol.Required("nome"): str}),
    ),
    (
        "pin_ospite_crea",
        "guest_pin_add",
        vol.Schema(
            {
                vol.Required("nome"): str,
                vol.Required("pin"): str,
                vol.Optional("ore", default=24): vol.All(int, vol.Range(min=1, max=720)),
            }
        ),
    ),
    (
        "pin_ospite_rimuovi",
        "guest_pin_delete",
        vol.Schema({vol.Required("pin_id"): str}),
    ),
)


def register_access_services(
    hass: HomeAssistant, entry: ConfigEntry, publish_cmd: PublishFn
) -> None:
    """Registra i servizi di gestione accessi (NFC, volti, PIN ospiti)."""
    for service_name, mqtt_action, schema in SERVICE_SPECS:
        if hass.services.has_service(DOMAIN, service_name):
            continue

        async def _handler(call: ServiceCall, _action: str = mqtt_action) -> None:
            await publish_cmd(hass, entry, _action, dict(call.data))

        hass.services.async_register(DOMAIN, service_name, _handler, schema=schema)

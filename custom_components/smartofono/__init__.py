"""Integrazione Home Assistant per Smartofono (plug & play)."""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from homeassistant.components import mqtt
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers.device_registry import DeviceInfo

from .const import (
    CARD_JS_URL,
    CONF_CMD_SECRET,
    CONF_HOST,
    CONF_MQTT_PREFIX,
    DEFAULT_HOST,
    DEFAULT_MQTT_PREFIX,
    DOMAIN,
    PLATFORMS,
    STATIC_URL_PREFIX,
)

from .access import register_access_services
from .history import SmartofonoHistory
from .notifications import SmartofonoNotifier

_LOGGER = logging.getLogger(__name__)


def build_device_info(entry: ConfigEntry) -> DeviceInfo:
    """Informazioni dispositivo condivise da tutte le entità Smartofono."""
    host = entry.options.get(CONF_HOST, entry.data.get(CONF_HOST, DEFAULT_HOST))
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name="Smartofono",
        manufacturer="Smartofono",
        model="Videocitofono Raspberry Pi",
        configuration_url=f"http://{host}",
    )


async def async_publish_cmd(
    hass: HomeAssistant,
    entry: ConfigEntry,
    action: str,
    extra: dict[str, Any] | None = None,
) -> None:
    """Pubblica un comando MQTT verso il pannello Raspberry Pi."""
    prefix = entry.options.get(
        CONF_MQTT_PREFIX, entry.data.get(CONF_MQTT_PREFIX, DEFAULT_MQTT_PREFIX)
    ).strip("/")
    secret = entry.options.get(
        CONF_CMD_SECRET, entry.data.get(CONF_CMD_SECRET, "")
    ).strip()
    payload: dict[str, Any] = {"cmd": action}
    if extra:
        payload.update(extra)
    if secret:
        payload["token"] = secret
    await mqtt.async_publish(
        hass, f"{prefix}/cmd/{action}", json.dumps(payload), qos=1, retain=False
    )


async def _async_register_frontend(hass: HomeAssistant) -> None:
    """Espone e registra automaticamente la card Lovelace senza copiarla in /config/www."""
    if hass.data.setdefault(DOMAIN, {}).get("_frontend_registered"):
        return
    www_dir = Path(__file__).parent / "www"
    if www_dir.is_dir():
        await hass.http.async_register_static_paths(
            [StaticPathConfig(STATIC_URL_PREFIX, str(www_dir), cache_headers=True)]
        )
        add_extra_js_url(hass, CARD_JS_URL)
        hass.data[DOMAIN]["_frontend_registered"] = True
        _LOGGER.info("Smartofono: card registrata su %s", CARD_JS_URL)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Configura Smartofono da ConfigEntry."""
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = entry
    await _async_register_frontend(hass)

    async def _handle_apri_porta(_call: ServiceCall) -> None:
        await async_publish_cmd(hass, entry, "apri_porta")

    async def _handle_risveglia(_call: ServiceCall) -> None:
        await async_publish_cmd(hass, entry, "risveglia")

    async def _handle_riavvia(_call: ServiceCall) -> None:
        await async_publish_cmd(hass, entry, "restart_app")

    history = SmartofonoHistory(hass, entry)
    await history.async_start()
    hass.data[DOMAIN][f"{entry.entry_id}_history"] = history

    async def _handle_pulisci_registro(_call: ServiceCall) -> None:
        await history.async_clear()

    if not hass.services.has_service(DOMAIN, "apri_porta"):
        hass.services.async_register(DOMAIN, "apri_porta", _handle_apri_porta)
    if not hass.services.has_service(DOMAIN, "risveglia"):
        hass.services.async_register(DOMAIN, "risveglia", _handle_risveglia)
    if not hass.services.has_service(DOMAIN, "riavvia"):
        hass.services.async_register(DOMAIN, "riavvia", _handle_riavvia)
    if not hass.services.has_service(DOMAIN, "pulisci_registro"):
        hass.services.async_register(DOMAIN, "pulisci_registro", _handle_pulisci_registro)
    register_access_services(hass, entry, async_publish_cmd)

    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))
    notifier = SmartofonoNotifier(hass, entry, async_publish_cmd)
    await notifier.async_start()
    hass.data[DOMAIN][f"{entry.entry_id}_notifier"] = notifier
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Scarica le piattaforme dell'integrazione."""
    notifier = hass.data.get(DOMAIN, {}).pop(f"{entry.entry_id}_notifier", None)
    if notifier:
        await notifier.async_stop()
    history = hass.data.get(DOMAIN, {}).pop(f"{entry.entry_id}_history", None)
    if history:
        await history.async_stop()
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    return ok

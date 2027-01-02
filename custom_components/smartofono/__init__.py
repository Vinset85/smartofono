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
    CONF_ASSETS_ENABLED,
    CONF_BACKUP_ENABLED,
    CONF_CMD_SECRET,
    CONF_GATE_SCRIPT,
    CONF_HOST,
    CONF_MQTT_PREFIX,
    CONF_NIGHT_VOICE_ENABLED,
    CONF_TV_PIP_ENABLED,
    DEFAULT_HOST,
    DEFAULT_MQTT_PREFIX,
    DOMAIN,
    PLATFORMS,
    STATIC_URL_PREFIX,
)

from .access import async_register_guest_pin_listener, register_access_services
from .assets import SmartofonoAssets, register_assets_services
from .backup import SmartofonoBackup
from .history import SmartofonoHistory
from .night_voice import SmartofonoNightVoice
from .notifications import SmartofonoNotifier
from .tv_pip import SmartofonoTvPip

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
    """Pubblica un comando MQTT verso il pannello Raspberry Pi.

    Protocollo reale del pannello: topic `{prefix}/cmd` con payload
    `{"action": ..., "token": ...}` (come `pyscript/mqtt_cmd.py` legacy).
    `apri_porta` non e' un'azione MQTT del Pi: si chiama lo script HA del
    cancello (opzione `gate_script`) e si pubblica `porta_aperta` su
    `{prefix}/chiamata`, come `script.videocitofono_apri_porta` legacy.
    """
    prefix = entry.options.get(
        CONF_MQTT_PREFIX, entry.data.get(CONF_MQTT_PREFIX, DEFAULT_MQTT_PREFIX)
    ).strip("/")
    secret = entry.options.get(
        CONF_CMD_SECRET, entry.data.get(CONF_CMD_SECRET, "")
    ).strip()
    if action == "apri_porta":
        gate = entry.options.get(
            CONF_GATE_SCRIPT, entry.data.get(CONF_GATE_SCRIPT, "")
        ).strip()
        if gate and "." in gate:
            g_domain, g_name = gate.split(".", 1)
            try:
                await hass.services.async_call(g_domain, g_name, {}, blocking=False)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Smartofono: gate script %s non chiamato: %s", gate, err)
        await mqtt.async_publish(hass, f"{prefix}/chiamata", "porta_aperta", qos=1, retain=False)
        return
    mqtt_action = {"risveglia": "wake"}.get(action, action)
    payload: dict[str, Any] = {"action": mqtt_action}
    if extra:
        payload.update(extra)
    if secret:
        payload["token"] = secret
    await mqtt.async_publish(
        hass, f"{prefix}/cmd", json.dumps(payload), qos=1, retain=False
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

    async def _handle_aggiorna_pannello(call: ServiceCall) -> None:
        branch = str(call.data.get("branch", "main")).strip() or "main"
        await async_publish_cmd(hass, entry, "ota_update", {"branch": branch})

    async def _handle_abbina_pannello(call: ServiceCall) -> None:
        from .pairing import claim_panel_sync, generate_cmd_secret

        code = str(call.data.get("code", "")).strip()
        host = str(
            call.data.get("host")
            or entry.options.get(CONF_HOST, entry.data.get(CONF_HOST, DEFAULT_HOST))
        ).strip()
        cmd_secret = str(
            call.data.get("cmd_secret")
            or entry.options.get(CONF_CMD_SECRET, entry.data.get(CONF_CMD_SECRET, ""))
            or generate_cmd_secret()
        ).strip()
        prefix = str(
            entry.options.get(
                CONF_MQTT_PREFIX, entry.data.get(CONF_MQTT_PREFIX, DEFAULT_MQTT_PREFIX)
            )
        ).strip("/")
        token_url = str(
            call.data.get("token_url")
            or entry.options.get(CONF_TOKEN_URL, entry.data.get(CONF_TOKEN_URL, ""))
        ).strip()
        token_secret = str(call.data.get("token_secret", "")).strip()
        if not token_secret:
            from .pairing import read_livekit_token_secret

            token_secret = await hass.async_add_executor_job(
                read_livekit_token_secret, hass.config.config_dir
            )
        if not token_secret:
            st = hass.states.get("input_text.videocitofono_lk_token")
            if st and st.state not in ("unknown", "unavailable", ""):
                token_secret = str(st.state).strip()
        ok, err = await hass.async_add_executor_job(
            lambda: claim_panel_sync(
                host,
                code,
                cmd_secret=cmd_secret,
                mqtt_prefix=prefix,
                token_url=token_url,
                token_secret=token_secret,
            )
        )
        if not ok:
            raise ValueError(f"Pairing fallito verso {host}: {err}")

    if not hass.services.has_service(DOMAIN, "apri_porta"):
        hass.services.async_register(DOMAIN, "apri_porta", _handle_apri_porta)
    if not hass.services.has_service(DOMAIN, "risveglia"):
        hass.services.async_register(DOMAIN, "risveglia", _handle_risveglia)
    if not hass.services.has_service(DOMAIN, "riavvia"):
        hass.services.async_register(DOMAIN, "riavvia", _handle_riavvia)
    if not hass.services.has_service(DOMAIN, "pulisci_registro"):
        hass.services.async_register(DOMAIN, "pulisci_registro", _handle_pulisci_registro)
    if not hass.services.has_service(DOMAIN, "aggiorna_pannello"):
        hass.services.async_register(
            DOMAIN, "aggiorna_pannello", _handle_aggiorna_pannello
        )
    if not hass.services.has_service(DOMAIN, "abbina_pannello"):
        hass.services.async_register(DOMAIN, "abbina_pannello", _handle_abbina_pannello)
    register_access_services(hass, entry, async_publish_cmd)
    entry.async_on_unload(await async_register_guest_pin_listener(hass, entry))

    def _opt(key: str, default: bool = False) -> bool:
        return bool(entry.options.get(key, entry.data.get(key, default)))

    cancels: list[Any] = []

    tv_pip = SmartofonoTvPip(hass, entry, async_publish_cmd)
    await tv_pip.async_start(auto=_opt(CONF_TV_PIP_ENABLED))
    cancels.append(tv_pip.async_stop)
    hass.data[DOMAIN][f"{entry.entry_id}_tv_pip"] = tv_pip

    if _opt(CONF_NIGHT_VOICE_ENABLED):
        night_voice = SmartofonoNightVoice(hass, entry)
        cancels.extend(await night_voice.async_start())
    if _opt(CONF_BACKUP_ENABLED):
        backup = SmartofonoBackup(hass, entry)
        cancels.extend(await backup.async_start())
    if _opt(CONF_ASSETS_ENABLED):
        assets = SmartofonoAssets(hass, entry, async_publish_cmd)
        cancels.extend(await assets.async_start())
    register_assets_services(hass, entry, async_publish_cmd)

    async def _stop_modules() -> None:
        for cancel in cancels:
            try:
                result = cancel()
                if result is not None:
                    await result
            except Exception:  # noqa: BLE001
                pass

    entry.async_on_unload(_stop_modules)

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
    tv_pip = hass.data.get(DOMAIN, {}).pop(f"{entry.entry_id}_tv_pip", None)
    if tv_pip:
        await tv_pip.async_stop()
    history = hass.data.get(DOMAIN, {}).pop(f"{entry.entry_id}_history", None)
    if history:
        await history.async_stop()
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    return ok

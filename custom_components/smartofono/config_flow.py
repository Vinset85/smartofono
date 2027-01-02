"""Config Flow e Zeroconf auto-discovery per Smartofono."""
from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult

from .const import (
    CONF_CMD_SECRET,
    CONF_GATE_SCRIPT,
    CONF_HOST,
    CONF_MQTT_PREFIX,
    CONF_NOTIFICATIONS_ENABLED,
    CONF_NOTIFY_SERVICE,
    CONF_TOKEN_URL,
    DEFAULT_HOST,
    DEFAULT_MQTT_PREFIX,
    DEFAULT_NOTIFY_SERVICE,
    DEFAULT_TOKEN_URL,
    DOMAIN,
)


def _schema(defaults: dict[str, Any] | None = None) -> vol.Schema:
    d = defaults or {}
    return vol.Schema(
        {
            vol.Required(CONF_HOST, default=d.get(CONF_HOST, DEFAULT_HOST)): str,
            vol.Required(
                CONF_MQTT_PREFIX, default=d.get(CONF_MQTT_PREFIX, DEFAULT_MQTT_PREFIX)
            ): str,
            vol.Optional(CONF_CMD_SECRET, default=d.get(CONF_CMD_SECRET, "")): str,
            vol.Optional(
                CONF_TOKEN_URL, default=d.get(CONF_TOKEN_URL, DEFAULT_TOKEN_URL)
            ): str,
            vol.Optional(
                CONF_NOTIFY_SERVICE,
                default=d.get(CONF_NOTIFY_SERVICE, DEFAULT_NOTIFY_SERVICE),
            ): str,
            vol.Optional(
                CONF_NOTIFICATIONS_ENABLED,
                default=d.get(CONF_NOTIFICATIONS_ENABLED, False),
            ): bool,
            vol.Optional(CONF_GATE_SCRIPT, default=d.get(CONF_GATE_SCRIPT, "")): str,
            vol.Optional(
                "night_voice_enabled", default=d.get("night_voice_enabled", False)
            ): bool,
            vol.Optional("backup_enabled", default=d.get("backup_enabled", False)): bool,
            vol.Optional("assets_enabled", default=d.get("assets_enabled", False)): bool,
            vol.Optional("tv_pip_enabled", default=d.get("tv_pip_enabled", False)): bool,
        }
    )


class SmartofonoConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Flusso di configurazione grafico per Smartofono."""

    VERSION = 1

    def __init__(self) -> None:
        self._discovered_host: str | None = None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        if user_input is not None:
            await self.async_set_unique_id(user_input[CONF_MQTT_PREFIX].strip("/"))
            self._abort_if_unique_id_configured()
            return self.async_create_entry(title="Smartofono", data=user_input)
        return self.async_show_form(step_id="user", data_schema=_schema())

    async def async_step_zeroconf(self, discovery_info: Any) -> FlowResult:
        """Auto-discovery mDNS (_smartofono._tcp.local.)."""
        host = str(getattr(discovery_info, "host", DEFAULT_HOST))
        self._discovered_host = host
        await self.async_set_unique_id(DEFAULT_MQTT_PREFIX)
        self._abort_if_unique_id_configured(updates={CONF_HOST: host})
        self.context["title_placeholders"] = {"host": host}
        return await self.async_step_zeroconf_confirm()

    async def async_step_zeroconf_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        host = self._discovered_host or DEFAULT_HOST
        errors: dict[str, str] = {}
        if user_input is not None:
            pairing_code = str(user_input.get("pairing_code", "")).strip()
            cmd_secret = str(user_input.get(CONF_CMD_SECRET, "")).strip()
            if pairing_code:
                from .pairing import claim_panel_sync, generate_cmd_secret

                if not cmd_secret:
                    cmd_secret = generate_cmd_secret()
                ok, err = await self.hass.async_add_executor_job(
                    lambda: claim_panel_sync(
                        host,
                        pairing_code,
                        cmd_secret=cmd_secret,
                        mqtt_prefix=DEFAULT_MQTT_PREFIX,
                        token_url=DEFAULT_TOKEN_URL,
                    )
                )
                if not ok:
                    errors["base"] = err
            if not errors:
                return self.async_create_entry(
                    title="Smartofono",
                    data={
                        CONF_HOST: host,
                        CONF_MQTT_PREFIX: DEFAULT_MQTT_PREFIX,
                        CONF_CMD_SECRET: cmd_secret,
                        CONF_TOKEN_URL: DEFAULT_TOKEN_URL,
                    },
                )
        return self.async_show_form(
            step_id="zeroconf_confirm",
            data_schema=vol.Schema(
                {
                    vol.Optional("pairing_code", default=""): str,
                    vol.Optional(CONF_CMD_SECRET, default=""): str,
                }
            ),
            errors=errors,
            description_placeholders={"host": host},
        )

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        return SmartofonoOptionsFlow(config_entry)


class SmartofonoOptionsFlow(config_entries.OptionsFlow):
    """Modifica delle impostazioni Smartofono da UI."""

    def __init__(self, entry: config_entries.ConfigEntry) -> None:
        self._entry = entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        current = {**self._entry.data, **self._entry.options}
        return self.async_show_form(step_id="init", data_schema=_schema(current))

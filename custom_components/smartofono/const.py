"""Costanti per l'integrazione Home Assistant Smartofono."""
from __future__ import annotations

DOMAIN = "smartofono"
PLATFORMS = ["sensor", "binary_sensor", "image", "button"]

CONF_HOST = "host"
CONF_MQTT_PREFIX = "mqtt_prefix"
CONF_CMD_SECRET = "cmd_secret"
CONF_TOKEN_URL = "token_url"
CONF_NOTIFY_SERVICE = "notify_service"
CONF_NOTIFICATIONS_ENABLED = "notifications_enabled"
CONF_GATE_SCRIPT = "gate_script"
CONF_NIGHT_VOICE_ENABLED = "night_voice_enabled"
CONF_BACKUP_ENABLED = "backup_enabled"
CONF_ASSETS_ENABLED = "assets_enabled"
CONF_TV_PIP_ENABLED = "tv_pip_enabled"

DEFAULT_HOST = "smartofono.local"
DEFAULT_MQTT_PREFIX = "videocitofono"
DEFAULT_TOKEN_URL = "http://localhost:8081/token"
DEFAULT_NOTIFY_SERVICE = "notify.videocitofono"

STATIC_URL_PREFIX = "/smartofono_static"
CARD_JS_URL = f"{STATIC_URL_PREFIX}/vc-livekit-call.js"

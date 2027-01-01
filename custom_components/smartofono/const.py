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

DEFAULT_HOST = "192.168.1.185"
DEFAULT_MQTT_PREFIX = "videocitofono"
DEFAULT_TOKEN_URL = "http://192.168.1.160:8081/token"
DEFAULT_NOTIFY_SERVICE = "notify.videocitofono"

STATIC_URL_PREFIX = "/smartofono_static"
CARD_JS_URL = f"{STATIC_URL_PREFIX}/vc-livekit-call.js"

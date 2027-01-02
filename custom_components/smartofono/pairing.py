"""Client di pairing zero-touch verso il Raspberry Pi Smartofono."""
from __future__ import annotations

import json
import logging
import os
import secrets
import socket
import urllib.error
import urllib.request
from typing import Any

_LOGGER = logging.getLogger(__name__)

PAIRING_PORT = 8765
PAIRING_TIMEOUT = 10


def generate_cmd_secret() -> str:
    """Genera una chiave condivisa crittograficamente sicura per i comandi MQTT."""
    return secrets.token_hex(32)


def read_livekit_token_secret(config_dir: str) -> str:
    """Legge il token_secret condiviso dall'add-on smartofono_livekit."""
    try:
        path = os.path.join(config_dir, ".smartofono_livekit.json")
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return str(data.get("token_secret") or "").strip()
    except Exception:  # noqa: BLE001
        pass
    return ""


def detect_ha_lan_ip(target_host: str = "1.1.1.1") -> str:
    """Rileva l'IP LAN dell'host Home Assistant senza inviare pacchetti."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect((target_host, 80))
        ip = sock.getsockname()[0]
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    finally:
        sock.close()
    return ""


def claim_panel_sync(
    host: str,
    code: str,
    *,
    cmd_secret: str,
    mqtt_prefix: str = "videocitofono",
    token_url: str = "",
    ws_url: str = "",
    token_secret: str = "",
    ha_base_url: str = "",
    ha_token: str = "",
    mqtt_host: str = "",
    mqtt_port: int | None = None,
    mqtt_user: str = "",
    mqtt_password: str = "",
    port: int = PAIRING_PORT,
    timeout: int = PAIRING_TIMEOUT,
) -> tuple[bool, str]:
    """Invia il payload di pairing al server HTTP locale del pannello."""
    url = f"http://{host}:{port}/pairing/claim"
    payload: dict[str, Any] = {
        "code": code.strip(),
        "mqtt_prefix": mqtt_prefix.strip("/"),
        "cmd_secret": cmd_secret,
    }
    if token_url:
        payload["token_url"] = token_url
    if ws_url:
        payload["ws_url"] = ws_url
    if token_secret:
        payload["token_secret"] = token_secret
    if ha_base_url:
        payload["ha_base_url"] = ha_base_url
    if ha_token:
        payload["ha_token"] = ha_token
    if mqtt_host:
        payload["mqtt_host"] = mqtt_host
    if mqtt_port:
        payload["mqtt_port"] = mqtt_port
    if mqtt_user:
        payload["mqtt_user"] = mqtt_user
    if mqtt_password:
        payload["mqtt_password"] = mqtt_password

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8") or "{}")
            if resp.status == 200 and body.get("ok"):
                return True, "ok"
            return False, str(body.get("error", f"http_{resp.status}"))
    except urllib.error.HTTPError as err:
        try:
            body = json.loads(err.read().decode("utf-8") or "{}")
            return False, str(body.get("error", f"http_{err.code}"))
        except Exception:
            return False, f"http_{err.code}"
    except Exception as err:
        _LOGGER.warning("Errore pairing verso %s: %s", url, err)
        return False, "cannot_connect"

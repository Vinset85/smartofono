"""Servizi HA per anagrafiche NFC/badge, volti e PIN ospiti su Smartofono.

Payload allineati al protocollo legacy pyscript (`pyscript/nfc.py`,
`volti.py`, `guest_pin.py`): azione MQTT + campi esatti attesi dal pannello.
"""
from __future__ import annotations

import base64
import binascii
import json
import logging
import re
from typing import Any, Callable, Coroutine

import voluptuous as vol
from homeassistant.components import mqtt
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError

from .const import CONF_MQTT_PREFIX, DEFAULT_MQTT_PREFIX, DOMAIN

_LOGGER = logging.getLogger(__name__)

PublishFn = Callable[
    [HomeAssistant, ConfigEntry, str, dict[str, Any] | None], Coroutine[Any, Any, None]
]

MAX_BYTES = 4 * 1024 * 1024


def _sanitize_name(nome: Any) -> str:
    s = str(nome or "").strip().replace(" ", "_")
    s = re.sub(r"[^A-Za-z0-9_\-]", "", s)
    return s[:64]


def _sanitize_uid(uid: Any) -> str:
    return re.sub(r"[^a-fA-F0-9]", "", str(uid or "")).lower()


def _norm_scope(scope: Any) -> str:
    s = str(scope or "porta").strip().lower()
    return s if s in ("porta", "cancello") else "porta"


def _normalize_genere(genere: Any) -> str:
    s = str(genere or "").strip().upper()
    if s in ("M", "MALE", "MASCHIO", "MASCHILE", "U", "UOMO"):
        return "M"
    if s in ("F", "FEMALE", "FEMMINA", "FEMMINILE", "D", "DONNA"):
        return "F"
    return ""


def _nome_required(data: dict[str, Any]) -> str:
    nome = _sanitize_name(data.get("nome"))
    if not nome:
        raise ServiceValidationError("Parametro 'nome' non valido", translation_key=None)
    return nome


def _build_nfc_iscrivi(data: dict[str, Any]) -> dict[str, Any]:
    timeout = data.get("timeout_sec", 30)
    try:
        timeout_val = float(timeout)
    except (TypeError, ValueError):
        timeout_val = 30.0
    return {
        "nome": _nome_required(data),
        "scope": _norm_scope(data.get("scope")),
        "label": str(data.get("label") or "").strip()[:64],
        "timeout_sec": max(5.0, min(120.0, timeout_val)),
    }


def _build_nfc_rimuovi(data: dict[str, Any]) -> dict[str, Any]:
    uid = _sanitize_uid(data.get("uid"))
    nome = _sanitize_name(data.get("nome"))
    if not uid and not nome:
        raise ServiceValidationError("Serve 'uid' oppure 'nome'", translation_key=None)
    payload: dict[str, Any] = {}
    if uid:
        payload["uid"] = uid
    if nome:
        payload["nome"] = nome
    return payload


def _build_volto_iscrivi(data: dict[str, Any]) -> dict[str, Any]:
    nome = _nome_required(data)
    content_b64 = str(data.get("content_b64") or "")
    if not content_b64:
        raise ServiceValidationError("Parametro 'content_b64' mancante", translation_key=None)
    try:
        raw = base64.b64decode(content_b64, validate=True)
    except (binascii.Error, ValueError):
        raise ServiceValidationError("content_b64 non è base64 valido", translation_key=None)
    if len(raw) > MAX_BYTES:
        raise ServiceValidationError("Foto troppo grande (max 4 MB)", translation_key=None)
    payload: dict[str, Any] = {
        "nome": nome,
        "image_b64": content_b64,
        "ext": str(data.get("ext") or ".jpg").lower(),
    }
    genere = _normalize_genere(data.get("genere"))
    if genere:
        payload["genere"] = genere
    return payload


def _build_volto_rimuovi(data: dict[str, Any]) -> dict[str, Any]:
    return {"nome": _nome_required(data)}


def _build_pin_ospite_crea(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "label": str(data.get("label") or ""),
        "valid_hours": float(data.get("valid_hours") or 24),
        "max_uses": int(data.get("max_uses") or 1),
        "scope": _norm_scope(data.get("scope")),
    }


def _build_pin_ospite_rimuovi(data: dict[str, Any]) -> dict[str, Any]:
    pin_id = str(data.get("pin_id") or "").strip()
    if not pin_id:
        raise ServiceValidationError("Parametro 'pin_id' mancante", translation_key=None)
    return {"id": pin_id}


# service -> (azione MQTT sul pannello, schema, builder payload)
SERVICE_SPECS: tuple[tuple[str, str, vol.Schema, Callable[[dict[str, Any]], dict[str, Any]]], ...] = (
    (
        "nfc_iscrivi",
        "nfc_enroll",
        vol.Schema(
            {
                vol.Required("nome"): str,
                vol.Optional("scope", default="porta"): vol.In(["porta", "cancello"]),
                vol.Optional("label", default=""): str,
                vol.Optional("timeout_sec", default=30): vol.All(
                    vol.Coerce(float), vol.Range(min=5, max=120)
                ),
            }
        ),
        _build_nfc_iscrivi,
    ),
    (
        "nfc_rimuovi",
        "nfc_delete",
        vol.Schema({vol.Optional("uid", default=""): str, vol.Optional("nome", default=""): str}),
        _build_nfc_rimuovi,
    ),
    (
        "volto_iscrivi",
        "enroll_face",
        vol.Schema(
            {
                vol.Required("nome"): str,
                vol.Required("content_b64"): str,
                vol.Optional("ext", default=".jpg"): str,
                vol.Optional("genere", default=""): vol.In(["", "M", "F"]),
            }
        ),
        _build_volto_iscrivi,
    ),
    (
        "volto_rimuovi",
        "delete_face",
        vol.Schema({vol.Required("nome"): str}),
        _build_volto_rimuovi,
    ),
    (
        "pin_ospite_crea",
        "guest_pin_create",
        vol.Schema(
            {
                vol.Optional("label", default=""): str,
                vol.Optional("valid_hours", default=24): vol.All(
                    vol.Coerce(float), vol.Range(min=0.1, max=720)
                ),
                vol.Optional("max_uses", default=1): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=100)
                ),
                vol.Optional("scope", default="porta"): vol.In(["porta", "cancello"]),
            }
        ),
        _build_pin_ospite_crea,
    ),
    (
        "pin_ospite_rimuovi",
        "guest_pin_revoke",
        vol.Schema({vol.Required("pin_id"): str}),
        _build_pin_ospite_rimuovi,
    ),
)


def register_access_services(
    hass: HomeAssistant, entry: ConfigEntry, publish_cmd: PublishFn
) -> None:
    """Registra i servizi di gestione accessi (NFC, volti, PIN ospiti)."""
    for service_name, mqtt_action, schema, builder in SERVICE_SPECS:
        if hass.services.has_service(DOMAIN, service_name):
            continue

        async def _handler(
            call: ServiceCall,
            _action: str = mqtt_action,
            _builder: Callable[[dict[str, Any]], dict[str, Any]] = builder,
        ) -> None:
            await publish_cmd(hass, entry, _action, _builder(dict(call.data)))

        hass.services.async_register(DOMAIN, service_name, _handler, schema=schema)


async def async_register_guest_pin_listener(
    hass: HomeAssistant, entry: ConfigEntry
) -> Callable[[], None]:
    """Notifica persistente quando il pannello genera un PIN ospite.

    Stesso `notification_id` del legacy pyscript: se entrambi attivi,
    Home Assistant sostituisce la notifica invece di duplicarla.
    """
    prefix = entry.options.get(
        CONF_MQTT_PREFIX, entry.data.get(CONF_MQTT_PREFIX, DEFAULT_MQTT_PREFIX)
    ).strip("/")

    @callback
    def _on_created(msg: mqtt.ReceiveMessage) -> None:
        try:
            d = json.loads(msg.payload)
        except (ValueError, TypeError):
            return
        text = (
            f"PIN ospite generato: **{d.get('pin', '?')}**\n\n"
            f"Etichetta: {d.get('label', '-')}\n"
            f"Scade: {d.get('expires_human', '-')}\n"
            f"Max usi: {d.get('max_uses', '?')}"
        )

        async def _create() -> None:
            await hass.services.async_call(
                "persistent_notification",
                "create",
                {
                    "title": "PIN ospite",
                    "message": text,
                    "notification_id": f"guest_pin_{d.get('id', 'x')}",
                },
                blocking=False,
            )

        hass.loop.call_soon_threadsafe(lambda: hass.async_create_task(_create()))

    return await mqtt.async_subscribe(
        hass, f"{prefix}/guest_pins/created", _on_created, qos=0
    )

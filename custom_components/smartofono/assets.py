"""Librerie icone/sfondi e ripristino helper di default (migrazione da pyscript/icone.py, sfondi.py, defaults.py)."""
from __future__ import annotations

import base64
import binascii
import json
import logging
import os
import re
from typing import Any, Callable, Coroutine

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.event import async_call_later

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

PublishFn = Callable[
    [HomeAssistant, ConfigEntry, str, dict[str, Any] | None], Coroutine[Any, Any, None]
]

ICONE_SKIP = {
    "icons8-fingerprint-100.png",
    "icons8-rfid-signal-100.png",
    "icons8-rfid-signal-500.png",
    "icons8-rfid-250.png",
}
ICONE_SELECTS = [
    "input_select.videocitofono_campanello1_icona",
    "input_select.videocitofono_campanello2_icona",
    "input_select.videocitofono_campanello3_icona",
    "input_select.videocitofono_campanello4_icona",
    "input_select.videocitofono_metodo_pin_icona",
    "input_select.videocitofono_metodo_face_icona",
    "input_select.videocitofono_metodo_nfc_icona",
]
SFONDO_SELECT = "input_select.videocitofono_sfondo"
ALLOWED_EXT = {".jpg", ".jpeg", ".png", ".webp"}


def _sanitize_name(filename: Any) -> str:
    base = os.path.basename(str(filename or "")).replace(" ", "_")
    base = re.sub(r"[^A-Za-z0-9._\-]", "", base)
    if not base:
        return ""
    name, ext = os.path.splitext(base)
    if ext.lower() not in ALLOWED_EXT:
        return ""
    return f"{name[:60]}{ext.lower()}"


def _scan(directory: str, skip: set[str], max_bytes: int) -> list[str]:
    os.makedirs(directory, exist_ok=True)
    names: list[str] = []
    for fn in sorted(os.listdir(directory)):
        ext = os.path.splitext(fn)[1].lower()
        if ext in ALLOWED_EXT and not fn.startswith(".") and fn not in skip:
            names.append(fn)
    return names


class _Library:
    """Gestione di una libreria immagini in /config/www (icone o sfondi)."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        publish_cmd: PublishFn,
        *,
        directory: str,
        selects: list[str],
        action: str,
        base_url: str,
        max_bytes: int,
        skip: set[str],
        label: str,
    ) -> None:
        self._hass = hass
        self._entry = entry
        self._publish = publish_cmd
        self._dir = directory
        self._selects = selects
        self._action = action
        self._base_url = base_url
        self._max = max_bytes
        self._skip = skip
        self._label = label

    async def _set_options(self, files: list[str]) -> None:
        opts = ["default"] + [o for o in files if o != "default"]
        for ent in self._selects:
            st = self._hass.states.get(ent)
            cur = st.state if st else "default"
            await self._hass.services.async_call(
                "input_select", "set_options", {"entity_id": ent, "options": opts}, blocking=False
            )
            if cur not in opts:
                await self._hass.services.async_call(
                    "input_select", "select_option", {"entity_id": ent, "option": "default"},
                    blocking=False,
                )

    async def refresh(self) -> None:
        files = await self._hass.async_add_executor_job(_scan, self._dir, self._skip, self._max)
        await self._set_options(files)
        await self._publish(
            self._hass, self._entry, self._action, {"base_url": self._base_url, "files": files}
        )
        _LOGGER.info("Smartofono: refresh %s: %d file", self._label, len(files))

    def _decode(self, content_b64: Any) -> bytes:
        try:
            raw = base64.b64decode(str(content_b64 or ""), validate=True)
        except (binascii.Error, ValueError):
            raise ServiceValidationError(f"content_b64 non valido per {self._label}", translation_key=None)
        if len(raw) > self._max:
            raise ServiceValidationError(f"File troppo grande per {self._label} (max {self._max} byte)", translation_key=None)
        return raw

    def _write_sync(self, safe: str, raw: bytes) -> None:
        os.makedirs(self._dir, exist_ok=True)
        dst = os.path.join(self._dir, safe)
        with open(dst, "wb") as f:
            f.write(raw)
        try:
            os.chmod(dst, 0o644)
        except OSError:
            pass

    async def upload(self, filename: Any, content_b64: Any) -> None:
        safe = _sanitize_name(filename)
        if not safe:
            raise ServiceValidationError("Nome file non valido", translation_key=None)
        raw = self._decode(content_b64)
        await self._hass.async_add_executor_job(self._write_sync, safe, raw)
        await self.refresh()

    async def delete(self, filename: Any) -> None:
        if not filename or filename == "default":
            raise ServiceValidationError("Nome file non valido o 'default'", translation_key=None)
        safe = _sanitize_name(filename)
        if not safe:
            raise ServiceValidationError("Nome file non valido", translation_key=None)
        path = os.path.join(self._dir, safe)

        def _remove() -> None:
            if os.path.exists(path):
                os.remove(path)

        await self._hass.async_add_executor_job(_remove)
        await self.refresh()
        for ent in self._selects:
            st = self._hass.states.get(ent)
            if st and st.state == safe:
                await self._hass.services.async_call(
                    "input_select", "select_option", {"entity_id": ent, "option": "default"},
                    blocking=False,
                )


class SmartofonoAssets:
    """Refresh iniziale di icone e sfondi + notifica librerie al pannello."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, publish_cmd: PublishFn) -> None:
        self._hass = hass
        self.icone = _Library(
            hass, entry, publish_cmd,
            directory=hass.config.path("www", "vc-icone"),
            selects=ICONE_SELECTS,
            action="set_icone_library",
            base_url="/local/vc-icone/",
            max_bytes=4 * 1024 * 1024,
            skip=ICONE_SKIP,
            label="icone",
        )
        self.sfondi = _Library(
            hass, entry, publish_cmd,
            directory=hass.config.path("www", "vc-sfondi"),
            selects=[SFONDO_SELECT],
            action="set_sfondi_library",
            base_url="/local/vc-sfondi/",
            max_bytes=8 * 1024 * 1024,
            skip=set(),
            label="sfondi",
        )

    async def async_start(self) -> list[Callable[[], None]]:
        async def _initial(_now: Any) -> None:
            await self.icone.refresh()
            await self.sfondi.refresh()

        return [async_call_later(self._hass, 8, _initial)]


async def _apply_default_entity(hass: HomeAssistant, entity_id: str, value: Any) -> None:
    domain = entity_id.split(".", 1)[0]
    if domain == "input_boolean":
        await hass.services.async_call(
            "input_boolean", "turn_on" if value else "turn_off", {"entity_id": entity_id}, blocking=False
        )
    elif domain == "input_number":
        await hass.services.async_call(
            "input_number", "set_value", {"entity_id": entity_id, "value": float(value)}, blocking=False
        )
    elif domain == "input_text":
        await hass.services.async_call(
            "input_text", "set_value", {"entity_id": entity_id, "value": str(value)}, blocking=False
        )
    elif domain == "input_select":
        await hass.services.async_call(
            "input_select", "select_option", {"entity_id": entity_id, "option": str(value)}, blocking=False
        )


def register_assets_services(
    hass: HomeAssistant, entry: ConfigEntry, publish_cmd: PublishFn
) -> None:
    """Registra i servizi icone/sfondi/default (sempre; l'auto-refresh richiede assets_enabled)."""
    holder: dict[str, Any] = hass.data.setdefault(DOMAIN, {})
    if "assets_obj" not in holder:
        holder["assets_obj"] = SmartofonoAssets(hass, entry, publish_cmd)
    assets: SmartofonoAssets = holder["assets_obj"]

    def _reg(name: str, coro_factory: Callable[[ServiceCall], Coroutine[Any, Any, None]], schema: Any = None) -> None:
        if hass.services.has_service(DOMAIN, name):
            return

        async def _handler(call: ServiceCall) -> None:
            await coro_factory(call)

        hass.services.async_register(DOMAIN, name, _handler, schema=schema)

    file_schema = vol.Schema({vol.Required("filename"): str})
    upload_schema = vol.Schema({vol.Required("filename"): str, vol.Required("content_b64"): str})

    _reg("refresh_icone", lambda c: assets.icone.refresh())
    _reg("upload_icona", lambda c: assets.icone.upload(c.data.get("filename"), c.data.get("content_b64")), upload_schema)
    _reg("delete_icona", lambda c: assets.icone.delete(c.data.get("filename")), file_schema)
    _reg("refresh_sfondi", lambda c: assets.sfondi.refresh())
    _reg("upload_sfondo", lambda c: assets.sfondi.upload(c.data.get("filename"), c.data.get("content_b64")), upload_schema)
    _reg("delete_sfondo", lambda c: assets.sfondi.delete(c.data.get("filename")), file_schema)

    async def _carica_defaults(_call: ServiceCall) -> None:
        path = hass.config.path("videocitofono_defaults.json")

        def _load() -> dict[str, Any]:
            with open(path, encoding="utf-8") as f:
                return json.load(f)

        try:
            defaults = await hass.async_add_executor_job(_load)
        except Exception as err:  # noqa: BLE001
            _LOGGER.error("Smartofono: impossibile leggere %s: %s", path, err)
            return
        ok = 0
        for entity_id, value in defaults.items():
            try:
                await _apply_default_entity(hass, entity_id, value)
                ok += 1
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Smartofono: skip default %s: %s", entity_id, err)
        _LOGGER.info("Smartofono: %d/%d helper impostati ai default", ok, len(defaults))

    _reg("carica_defaults", _carica_defaults)

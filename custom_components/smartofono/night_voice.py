"""Volume voce di benvenuto diverso di giorno e di notte (migrazione da pyscript/voce_notturna.py)."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Callable

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_interval,
)

_LOGGER = logging.getLogger(__name__)

VOLUME = "input_number.videocitofono_volume_tts"
GIORNO = "input_number.videocitofono_volume_tts_giorno"
NOTTE = "input_number.videocitofono_volume_tts_notte"
INIZIO = "input_datetime.videocitofono_voce_notte_inizio"
FINE = "input_datetime.videocitofono_voce_notte_fine"
ABILITA = "input_boolean.videocitofono_voce_notturna"

SEED_LIVELLI = {GIORNO: 70.0, NOTTE: 50.0}
SEED_ORARI = {INIZIO: "22:00:00", FINE: "07:30:00"}
LIVELLO_MINIMO = 10.0
ATTESA_AVVIO_SEC = 90


class SmartofonoNightVoice:
    """Porta lo slider volume TTS al livello della fascia (giorno/notte) corrente."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self._hass = hass
        self._ready = False
        self._written: float | None = None
        self._cancels: list[Callable[[], None]] = []

    def _valore(self, entity_id: str) -> float | None:
        st = self._hass.states.get(entity_id)
        if st is None or st.state in ("unknown", "unavailable", ""):
            return None
        try:
            return float(st.state)
        except (TypeError, ValueError):
            return None

    def _livello(self, entity_id: str) -> float | None:
        v = self._valore(entity_id)
        if v is None or v < LIVELLO_MINIMO:
            return None
        return v

    def _secondi(self, entity_id: str) -> int | None:
        st = self._hass.states.get(entity_id)
        if st is None or st.state in ("unknown", "unavailable", ""):
            return None
        ts = st.attributes.get("timestamp")
        return int(ts) if ts is not None else None

    def _attivo(self) -> bool:
        st = self._hass.states.get(ABILITA)
        return st is not None and st.state == "on"

    def _e_notte(self) -> bool:
        ini = self._secondi(INIZIO)
        fin = self._secondi(FINE)
        if ini is None or fin is None or ini == fin:
            return False
        now = datetime.now()
        ora = now.hour * 3600 + now.minute * 60 + now.second
        if ini > fin:
            return ora >= ini or ora < fin
        return ini <= ora < fin

    async def _set_number(self, entity_id: str, value: float) -> None:
        await self._hass.services.async_call(
            "input_number", "set_value", {"entity_id": entity_id, "value": value}, blocking=False
        )

    async def _seed(self) -> None:
        for entity_id, valore in SEED_LIVELLI.items():
            if self._livello(entity_id) is None:
                await self._set_number(entity_id, valore)
        for entity_id, orario in SEED_ORARI.items():
            if self._secondi(entity_id) in (None, 0):
                await self._hass.services.async_call(
                    "input_datetime",
                    "set_datetime",
                    {"entity_id": entity_id, "time": orario},
                    blocking=False,
                )

    async def _apply(self, _now: Any = None) -> None:
        if not self._attivo():
            return
        notte = self._e_notte()
        atteso = self._livello(NOTTE if notte else GIORNO)
        if atteso is None:
            return
        corrente = self._valore(VOLUME)
        if corrente is not None and abs(corrente - atteso) < 0.01:
            return
        self._written = atteso
        await self._set_number(VOLUME, atteso)
        _LOGGER.info("voce notturna: fascia %s, volume %s%%", "notturna" if notte else "diurna", atteso)

    @callback
    def _on_settings_change(self, _event: Event) -> None:
        self._hass.async_create_task(self._apply())

    @callback
    def _on_volume_change(self, event: Event) -> None:
        if not self._ready or not self._attivo():
            return
        new_state = event.data.get("new_state")
        if new_state is None:
            return
        try:
            v = float(new_state.state)
        except (TypeError, ValueError):
            return
        if self._written is not None and abs(v - self._written) < 0.01:
            return
        if v < LIVELLO_MINIMO:
            return
        bersaglio = NOTTE if self._e_notte() else GIORNO
        if self._valore(bersaglio) == v:
            return
        self._hass.async_create_task(self._set_number(bersaglio, v))

    async def async_start(self) -> list[Callable[[], None]]:
        async def _startup(_now: Any) -> None:
            await self._seed()
            await self._apply()

        async def _ready(_now: Any) -> None:
            self._ready = True

        self._cancels.append(async_call_later(self._hass, 20, _startup))
        self._cancels.append(async_call_later(self._hass, ATTESA_AVVIO_SEC, _ready))
        self._cancels.append(
            async_track_time_interval(self._hass, self._apply, timedelta(seconds=60))
        )
        self._cancels.append(
            async_track_state_change_event(
                self._hass,
                [GIORNO, NOTTE, INIZIO, FINE, ABILITA],
                self._on_settings_change,
            )
        )
        self._cancels.append(
            async_track_state_change_event(self._hass, [VOLUME], self._on_volume_change)
        )
        _LOGGER.info("Smartofono: voce notturna integrata attiva")
        return list(self._cancels)

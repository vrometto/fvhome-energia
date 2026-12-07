"""Plataforma time: horário de funcionamento de cada cômodo da climatização."""
from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .clima_entidades import HorarioClima


async def async_setup_entry(hass: HomeAssistant, entry, add: AddConfigEntryEntitiesCallback) -> None:
    add([HorarioClima(c, k) for c in entry.runtime_data.controladores.values()
         for k in ("horario_inicio", "horario_fim")])

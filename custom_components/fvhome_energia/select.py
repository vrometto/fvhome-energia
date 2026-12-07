"""Plataforma select: operação de cada cômodo da climatização."""
from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .clima_entidades import VENTILADORES, OperacaoClima, VentiladorClima


async def async_setup_entry(hass: HomeAssistant, entry, add: AddConfigEntryEntitiesCallback) -> None:
    add([e for c in entry.runtime_data.controladores.values()
         for e in (OperacaoClima(c), *(VentiladorClima(c, k) for k in VENTILADORES))])

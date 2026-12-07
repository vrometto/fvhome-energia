"""Plataforma number: seção Configuração de cada cômodo da climatização."""
from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .clima_entidades import NUMEROS, NumeroClima


async def async_setup_entry(hass: HomeAssistant, entry, add: AddConfigEntryEntitiesCallback) -> None:
    add([NumeroClima(c, *n) for c in entry.runtime_data.controladores.values() for n in NUMEROS])

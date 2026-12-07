"""Plataforma switch: só a climatização usa (chave de eficiência)."""
from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .clima_entidades import EficienciaClima


async def async_setup_entry(hass: HomeAssistant, entry, add: AddConfigEntryEntitiesCallback) -> None:
    add([EficienciaClima(c) for c in entry.runtime_data.controladores.values()])

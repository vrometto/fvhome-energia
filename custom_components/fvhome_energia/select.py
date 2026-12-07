"""Plataforma select: só a climatização usa."""
from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .clima_entidades import ModoClima


async def async_setup_entry(hass: HomeAssistant, entry, add: AddConfigEntryEntitiesCallback) -> None:
    add([ModoClima(c) for c in entry.runtime_data.controladores.values()])

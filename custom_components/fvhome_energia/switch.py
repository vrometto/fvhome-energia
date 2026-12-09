"""Plataforma switch: só a climatização usa (conforto, eficiência e chave geral)."""
from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .clima_entidades import ConfortoClima, DesligarFimHorario, EficienciaClima, GeralClima, SolarAtivo, SoComPresenca


async def async_setup_entry(hass: HomeAssistant, entry, add: AddConfigEntryEntitiesCallback) -> None:
    dados = entry.runtime_data
    ents = [GeralClima(entry.entry_id, dados)]
    for c in dados.controladores.values():
        ents += [ConfortoClima(c), EficienciaClima(c), DesligarFimHorario(c), SoComPresenca(c), SolarAtivo(c)]
    add(ents)

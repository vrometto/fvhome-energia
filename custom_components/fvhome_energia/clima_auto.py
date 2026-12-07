"""Cadastro rápido: escolhe os ares e a integração monta os ambientes sozinha.

Para cada ar-condicionado:
  * cômodo = área do ar no Home Assistant (ou o nome do próprio ar, se não tiver área);
  * ares na mesma área viram um ambiente só (o primeiro escolhido é o principal);
  * temperatura = sensor de temperatura da mesma área que não seja do próprio ar
    (sem sensor, usa a temperatura que o próprio ar informa);
  * janelas = binary_sensor de janela da mesma área;
  * presença = zone.home;
  * já nasce com Conforto e Eficiência ligados, nos padrões da FV Home.
"""
from __future__ import annotations

import uuid
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

PADRAO_RAPIDO = {"operacao": "automatico", "ligar_ao_criar": True}


def _area(hass: HomeAssistant, entity_id: str) -> str | None:
    ent = er.async_get(hass).async_get(entity_id)
    if ent is None:
        return None
    if ent.area_id:
        return ent.area_id
    if ent.device_id and (dev := dr.async_get(hass).async_get(ent.device_id)):
        return dev.area_id
    return None


def _device(hass: HomeAssistant, entity_id: str) -> str | None:
    ent = er.async_get(hass).async_get(entity_id)
    return ent.device_id if ent else None


def _na_area(hass: HomeAssistant, area_id: str, dominio: str, classe: str, evitar_device: set[str]) -> list[str]:
    """Entidades de um domínio/classe numa área (pela própria entidade ou pelo dispositivo dela)."""
    achados = []
    for ent in er.async_get(hass).entities.values():
        if ent.domain != dominio or ent.disabled_by or ent.device_id in evitar_device:
            continue
        if _area(hass, ent.entity_id) != area_id:
            continue
        st = hass.states.get(ent.entity_id)
        dc = (st.attributes.get("device_class") if st else None) or ent.device_class or ent.original_device_class
        if dc == classe:
            achados.append(ent.entity_id)
    return sorted(achados)


def montar_ambientes(hass: HomeAssistant, ares: list[str], existentes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Devolve a lista de ambientes com os ares novos encaixados (sem repetir ar já cadastrado)."""
    ambientes = [dict(a) for a in existentes]
    ja = {e for a in ambientes for e in a.get("ares", [])}
    areas = ar.async_get(hass)
    for eid in ares:
        if eid in ja:
            continue
        ja.add(eid)
        area_id = _area(hass, eid)
        # outro ar da mesma área, adicionado agora ou antes pelo cadastro rápido: entra no mesmo ambiente
        alvo = next((a for a in ambientes if area_id and a.get("area_id") == area_id), None)
        if alvo is not None:
            alvo["ares"] = [*alvo["ares"], eid]
            continue
        if area_id and (area := areas.async_get_area(area_id)):
            nome = area.name
        else:
            st = hass.states.get(eid)
            nome = (st.name if st else None) or eid.split(".", 1)[1].replace("_", " ").title()
        base, n = nome, 2
        while any(a["nome"].lower() == nome.lower() for a in ambientes):
            nome, n = f"{base} {n}", n + 1
        amb: dict[str, Any] = {"id": uuid.uuid4().hex[:8], "nome": nome, "ares": [eid], **PADRAO_RAPIDO}
        if area_id:
            amb["area_id"] = area_id
            evitar = {d for d in [_device(hass, eid)] if d}
            if temps := _na_area(hass, area_id, "sensor", "temperature", evitar):
                amb["temperatura"] = temps[0]
            if janelas := _na_area(hass, area_id, "binary_sensor", "window", evitar):
                amb["aberturas"] = janelas
        if hass.states.get("zone.home") is not None:
            amb["presenca"] = "zone.home"
        ambientes.append(amb)
    return ambientes

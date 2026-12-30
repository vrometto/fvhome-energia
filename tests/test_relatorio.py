"""Relatório: troca de medidor, início do histórico, aparelhos com o mesmo nome e fluxo de opções."""
import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.fvhome_energia.const import CONF_TROCAS, DOMAIN, VERSAO
from custom_components.fvhome_energia.montar import aplicar_trocas, itens_do_painel, meses_do_relatorio, montar_resumo
from custom_components.fvhome_energia.status import sensores_do_relatorio

TZ = ZoneInfo("America/Sao_Paulo")
PAINEL = {
    "energy_sources": [
        {"type": "grid", "stat_energy_from": "sensor.rede", "name": "Rede"},
        {"type": "grid", "stat_energy_from": "sensor.tomada", "name": "Filtro"},
        {"type": "solar", "stat_energy_from": "sensor.pv1"},
        {"type": "solar", "stat_energy_from": "sensor.pv2"}],
    "device_consumption": [{"stat_consumption": "sensor.tomada", "name": "Filtro"}]}
SOLAR = {"id": "s", "nome": "Geração", "novo": "sensor.pzem", "desde": "2026-12-12", "antigos": [
    {"stat": "sensor.pv1", "papel": "solar", "nome": ""}, {"stat": "sensor.pv2", "papel": "solar", "nome": ""}]}
FILTRO = {"id": "f", "nome": "Filtro", "novo": "sensor.medidor", "desde": "2026-12-14", "antigos_ate": "2026-12-23",
          "antigos": [{"stat": "sensor.tomada", "papel": "rede_importada", "nome": "Filtro"},
                      {"stat": "sensor.tomada", "papel": "aparelho", "nome": "Filtro"}]}


def _linhas(valores, passo=timedelta(days=1), ini=datetime(2026, 12, 1, tzinfo=TZ)):
    return [{"start": (ini + passo * n).timestamp(), "change": v} for n, v in enumerate(valores)]


def _resumo(painel, trocas, mes="2026-12", inicio=None, **extra):
    itens = aplicar_trocas(itens_do_painel(painel), trocas)
    um = _linhas([1.0] * 31)
    dias = {s: um for s in ("sensor.pv1", "sensor.pv2", "sensor.tomada", "sensor.medidor")} | {"sensor.pzem": _linhas([5.0] * 31)}
    hora = {s: _linhas([v["change"] / 24 for v in d for _ in range(24)], timedelta(hours=1)) for s, d in dias.items()}
    mensal = {"sensor.rede": _linhas([100.0]), **{s: _linhas([sum(r["change"] for r in d)]) for s, d in dias.items()}}
    return montar_resumo(
        casa="X", mes_ref=mes, meses=meses_do_relatorio(mes, inicio), itens=itens, nomes={}, st_mes=mensal, st_dia=dias,
        st_hora=hora, st_media={}, st_max={}, st_tensao={}, tz=TZ, agora=datetime(2027, 1, 1, 6, tzinfo=TZ),
        medidor_so_consumo=True, clima_cfg={}, bateria_cfg={}, tensao_cfg={}, **extra)


def test_sem_troca_continua_igual():
    r = _resumo(PAINEL, [])
    assert r["totais_por_mes"]["2026-12"]["solar"] == 62
    assert r["aparelhos"] == {"Filtro": {"2026-10": None, "2026-11": None, "2026-12": 31}}


def test_troca_usa_cada_medidor_no_seu_periodo():
    r = _resumo(PAINEL, [SOLAR, FILTRO])
    t = r["totais_por_mes"]["2026-12"]
    assert t["solar"] == 2 * 11 + 5 * 20                    # inversores até 11/12, PZEM de 12 a 31
    assert t["consumo_casa"] == 100 + 23 + 18               # tomada até 23/12 + medidor novo desde 14/12
    assert r["aparelhos"]["Filtro"]["2026-12"] == 23 + 18   # um aparelho só
    e = r["estat_hora"]["energia"]
    assert sum(e["solar"]["v"]) == pytest.approx(t["solar"], abs=0.1)
    assert e["solar"]["t"] == sorted(set(e["solar"]["t"]))


def test_painel_ja_atualizado_da_o_mesmo_resultado():
    novo = json.loads(json.dumps(PAINEL).replace("sensor.tomada", "sensor.medidor"))
    novo["energy_sources"][2:] = [{"type": "solar", "stat_energy_from": "sensor.pzem", "name": "Geração"}]
    a, b = _resumo(PAINEL, [SOLAR, FILTRO]), _resumo(novo, [SOLAR, FILTRO])
    assert a["totais_por_mes"] == b["totais_por_mes"] and a["aparelhos"] == b["aparelhos"]


def test_medidor_fora_do_periodo_sai_do_relatorio():
    stats = lambda r: {d["statistic_id"] for d in r["detalhe"]}  # noqa: E731
    assert "sensor.pzem" not in stats(_resumo(PAINEL, [SOLAR, FILTRO], mes="2026-09"))
    assert "sensor.pv1" not in stats(_resumo(PAINEL, [SOLAR, FILTRO], mes="2027-03"))


def test_alertas_da_troca_e_de_relatorio_retroativo():
    ids = lambda r: {a["statistic_id"] for a in r["alertas"]}  # noqa: E731
    parou = lambda r: {a["statistic_id"] for a in r["alertas"] if a["tipo"] == "parou"}  # noqa: E731
    assert "sensor.tomada" in parou(_resumo(PAINEL, [], mes="2027-01"))
    assert not parou(_resumo(PAINEL, [SOLAR, FILTRO], mes="2027-01")) & {"sensor.pv1", "sensor.pv2", "sensor.tomada"}
    painel = {**PAINEL, "device_consumption": [{"stat_consumption": "sensor.luz", "name": "Luz"}]}
    assert "sensor.luz" in ids(_resumo(painel, []))
    assert "sensor.luz" not in ids(_resumo(painel, [], mes_antigo=True))


def test_inicio_do_historico():
    assert meses_do_relatorio("2026-01") == ["2025-11", "2025-12", "2026-01"]
    assert meses_do_relatorio("2026-01", "2026-01") == ["2026-01"]
    assert meses_do_relatorio("2026-02", "2026-01") == ["2026-01", "2026-02"]


async def test_status_ignora_medidor_ja_trocado(hass, freezer):
    freezer.move_to("2026-12-29 12:00:00+00:00")
    entry = MockConfigEntry(domain=DOMAIN, options={CONF_TROCAS: [SOLAR, FILTRO]})
    assert {s for s, _ in sensores_do_relatorio(entry, PAINEL)} == {"sensor.rede", "sensor.pzem", "sensor.medidor"}


async def test_opcoes_registrar_e_remover_troca(hass, monkeypatch):
    from homeassistant.components.energy import data as energia

    class Gerente:
        data = PAINEL

    async def gerente(_hass):
        return Gerente()

    monkeypatch.setattr(energia, "async_get_manager", gerente)
    entry = MockConfigEntry(domain=DOMAIN, data={"tipo": "relatorio", "token": "x"}, options={"baterias_kwh": "5"})
    entry.add_to_hass(hass)
    fl = hass.config_entries.options
    r = await fl.async_init(entry.entry_id)
    assert "troca_remover" not in r["menu_options"]
    r = await fl.async_configure(r["flow_id"], {"next_step_id": "troca_nova"})
    dados = {"nome": "Filtro", "antigos": ["sensor.tomada"], "novo": "sensor.medidor", "desde": "2026-12-14"}
    r = await fl.async_configure(r["flow_id"], {**dados, "antigos_ate": "2026-12-01"})
    assert r["errors"] == {"antigos_ate": "data_invertida"}
    r = await fl.async_configure(r["flow_id"], {**dados, "antigos_ate": "2026-12-23"})
    assert r["type"] is FlowResultType.MENU and "14/12/2026" in r["description_placeholders"]["trocas"]
    r = await fl.async_configure(r["flow_id"], {"next_step_id": "geral"})
    r = await fl.async_configure(r["flow_id"], {"inicio_historico": "janeiro"})
    assert r["errors"] == {"inicio_historico": "mes_invalido"}
    r = await fl.async_configure(r["flow_id"], {"inicio_historico": "2026-01"})
    r = await fl.async_configure(r["flow_id"], {"next_step_id": "salvar"})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    op = r["data"]
    assert op["inicio_historico"] == "2026-01"
    assert {k: v for k, v in op[CONF_TROCAS][0].items() if k != "id"} == {k: v for k, v in FILTRO.items() if k != "id"}
    r = await fl.async_init(entry.entry_id)
    r = await fl.async_configure(r["flow_id"], {"next_step_id": "troca_remover"})
    r = await fl.async_configure(r["flow_id"], {"remover": [op[CONF_TROCAS][0]["id"]]})
    r = await fl.async_configure(r["flow_id"], {"next_step_id": "salvar"})
    assert r["data"][CONF_TROCAS] == []


def test_versao_igual_no_manifest():
    m = Path(__file__).parents[1] / "custom_components" / DOMAIN / "manifest.json"
    assert json.loads(m.read_text())["version"] == VERSAO

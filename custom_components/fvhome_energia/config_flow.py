"""Configuração pela interface: relatório (token do portal) ou climatização (livre, sem token)."""
from __future__ import annotations

import hashlib
import re
import uuid
from datetime import date
from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector as sel
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .clima_auto import montar_ambientes
from .const import (
    CONF_AMBIENTES_CLIMA, CONF_SENSOR_SOBRA, CONF_TIPO, CONF_TOKEN_CLIMA, PADROES_AMBIENTE, TIPO_CLIMA, TIPO_RELATORIO,
    normalizar_ambiente,
    CONF_AMBIENTES, CONF_BATERIAS, CONF_CASA, CONF_ENVIO_AUTOMATICO, CONF_INICIO_HISTORICO, CONF_STATUS_ONLINE,
    CONF_POTENCIA_CASA, CONF_SO_CONSUMO, CONF_TEMP_EXTERNA,
    CONF_TENSAO_FASES, CONF_TENSAO_NOMINAL, CONF_TOKEN, CONF_TROCAS, CONF_URL, DOMAIN, URL_PADRAO,
)
from .montar import itens_do_painel


async def _testar(hass, url: str, token: str) -> tuple[str | None, str | None]:
    """Confere o token no portal. Devolve (nome da casa no portal, erro)."""
    ping = url.rsplit("/relatorio", 1)[0] + "/ping"
    try:
        async with async_get_clientsession(hass).get(
                ping, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                timeout=aiohttp.ClientTimeout(total=15)) as r:
            if r.status == 401:
                return None, "token_invalido"
            if r.status == 200:
                j = await r.json(content_type=None)
                return (j or {}).get("cliente"), None
            return None, None   # portal sem /ping: segue sem confirmar o nome
    except (aiohttp.ClientError, TimeoutError):
        return None, "sem_conexao"


class FluxoFVHome(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, entrada: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="user", menu_options=[TIPO_RELATORIO, TIPO_CLIMA])

    async def async_step_clima(self, entrada: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Climatização: liberada, sem token. O campo de token fica reservado para o futuro."""
        await self.async_set_unique_id(TIPO_CLIMA)
        self._abort_if_unique_id_configured()
        if entrada is not None:
            data = {CONF_TIPO: TIPO_CLIMA}
            if (entrada.get(CONF_TOKEN_CLIMA) or "").strip():
                data[CONF_TOKEN_CLIMA] = entrada[CONF_TOKEN_CLIMA].strip()
            ambientes = montar_ambientes(self.hass, entrada.get("ares") or [], [])
            return self.async_create_entry(title="FV Home · Climatização", data=data,
                                           options={CONF_AMBIENTES_CLIMA: ambientes})
        esquema = vol.Schema({
            vol.Optional("ares", default=self.hass.states.async_entity_ids("climate")): _ent("climate", multiplo=True),
            vol.Optional(CONF_TOKEN_CLIMA): sel.TextSelector(sel.TextSelectorConfig(type=sel.TextSelectorType.PASSWORD)),
        })
        return self.async_show_form(step_id="clima", data_schema=esquema)

    async def async_step_relatorio(self, entrada: dict[str, Any] | None = None) -> ConfigFlowResult:
        erros: dict[str, str] = {}
        if entrada is not None:
            token = entrada[CONF_TOKEN].strip()
            url = (entrada.get(CONF_URL) or URL_PADRAO).strip()
            await self.async_set_unique_id(hashlib.sha256(token.encode()).hexdigest()[:16])
            self._abort_if_unique_id_configured()
            from homeassistant.components.energy.data import async_get_manager
            manager = await async_get_manager(self.hass)
            if not (manager.data or {}).get("energy_sources") and not (manager.data or {}).get("device_consumption"):
                erros["base"] = "sem_painel_energia"
            else:
                nome_portal, erro = await _testar(self.hass, url, token)
                if erro:
                    erros["base"] = erro
                else:
                    casa = entrada.get(CONF_CASA) or nome_portal or self.hass.config.location_name
                    return self.async_create_entry(
                        title=f"FV Home · {casa}",
                        data={CONF_TIPO: TIPO_RELATORIO, CONF_TOKEN: token, CONF_URL: url, CONF_CASA: casa},
                        options={CONF_ENVIO_AUTOMATICO: True, CONF_STATUS_ONLINE: True, CONF_BATERIAS: "5,10", CONF_TENSAO_NOMINAL: "127"},
                    )
        esquema = vol.Schema({
            vol.Required(CONF_TOKEN): sel.TextSelector(sel.TextSelectorConfig(type=sel.TextSelectorType.PASSWORD)),
            vol.Optional(CONF_CASA): str,
            vol.Optional(CONF_URL, default=URL_PADRAO): sel.TextSelector(sel.TextSelectorConfig(type=sel.TextSelectorType.URL)),
        })
        return self.async_show_form(step_id="relatorio", data_schema=esquema, errors=erros)

    @staticmethod
    @callback
    def async_get_options_flow(entry: ConfigEntry) -> OptionsFlow:
        return OpcoesClima() if entry.data.get(CONF_TIPO) == TIPO_CLIMA else OpcoesFVHome()


def _ent(dominio: str, classe: str | None = None, multiplo: bool = False) -> sel.EntitySelector:
    filtro = sel.EntityFilterSelectorConfig(domain=dominio, device_class=classe) if classe \
        else sel.EntityFilterSelectorConfig(domain=dominio)
    return sel.EntitySelector(sel.EntitySelectorConfig(filter=filtro, multiple=multiplo))


def _rotulo_troca(t: dict[str, Any]) -> str:
    return f"{t['nome']} (desde {date.fromisoformat(t['desde']).strftime('%d/%m/%Y')})"


class OpcoesFVHome(OptionsFlow):
    """Menu: opções gerais, ambientes de climatização (adicionar/remover) e salvar."""

    def __init__(self) -> None:
        self._op: dict[str, Any] | None = None

    @property
    def op(self) -> dict[str, Any]:
        if self._op is None:
            self._op = dict(self.config_entry.options)
            self._op[CONF_AMBIENTES] = [dict(a) for a in self._op.get(CONF_AMBIENTES, []) or []]
            self._op[CONF_TROCAS] = [dict(t) for t in self._op.get(CONF_TROCAS, []) or []]
        return self._op

    async def async_step_init(self, entrada: dict[str, Any] | None = None) -> ConfigFlowResult:
        amb = self.op[CONF_AMBIENTES]
        menu = ["geral", "ambiente_novo"] + (["ambiente_remover"] if amb else [])
        trocas = self.op[CONF_TROCAS]
        menu += ["troca_nova"] + (["troca_remover"] if trocas else []) + ["salvar"]
        nomes = ", ".join(a["nome"] for a in amb) or "nenhum"
        return self.async_show_menu(step_id="init", menu_options=menu, description_placeholders={
            "ambientes": nomes, "trocas": ", ".join(_rotulo_troca(t) for t in trocas) or "nenhuma"})

    async def async_step_geral(self, entrada: dict[str, Any] | None = None) -> ConfigFlowResult:
        erros: dict[str, str] = {}
        if entrada is not None:
            caps = str(entrada.get(CONF_BATERIAS, "")).replace(";", ",")
            try:
                [float(x) for x in caps.split(",") if x.strip()]
            except ValueError:
                erros[CONF_BATERIAS] = "baterias_invalidas"
            inicio = str(entrada.get(CONF_INICIO_HISTORICO) or "").strip()
            if inicio and not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", inicio):
                erros[CONF_INICIO_HISTORICO] = "mes_invalido"
            if not erros:
                for k in (CONF_TENSAO_FASES, CONF_POTENCIA_CASA, CONF_TEMP_EXTERNA, CONF_INICIO_HISTORICO):
                    self.op.pop(k, None)   # campo apagado no formulário = remover
                self.op.update({k: v for k, v in entrada.items() if k != CONF_INICIO_HISTORICO})
                if inicio:
                    self.op[CONF_INICIO_HISTORICO] = inicio
                return await self.async_step_init()
        o = {**self.op, **(entrada or {})}
        sug = lambda k: {"suggested_value": o.get(k)}  # noqa: E731
        esquema = vol.Schema({
            vol.Optional(CONF_ENVIO_AUTOMATICO, default=o.get(CONF_ENVIO_AUTOMATICO, True)): bool,
            vol.Optional(CONF_STATUS_ONLINE, default=o.get(CONF_STATUS_ONLINE, True)): bool,
            vol.Optional(CONF_SO_CONSUMO, default=o.get(CONF_SO_CONSUMO, False)): bool,
            vol.Optional(CONF_TENSAO_NOMINAL, default=str(o.get(CONF_TENSAO_NOMINAL, "127"))): sel.SelectSelector(
                sel.SelectSelectorConfig(options=["127", "220"], mode=sel.SelectSelectorMode.LIST)),
            vol.Optional(CONF_TENSAO_FASES, description=sug(CONF_TENSAO_FASES)): _ent("sensor", "voltage", True),
            vol.Optional(CONF_POTENCIA_CASA, description=sug(CONF_POTENCIA_CASA)): _ent("sensor", "power"),
            vol.Optional(CONF_BATERIAS, default=o.get(CONF_BATERIAS, "5,10")): str,
            vol.Optional(CONF_TEMP_EXTERNA, description=sug(CONF_TEMP_EXTERNA)): _ent("sensor", "temperature"),
            vol.Optional(CONF_INICIO_HISTORICO, description=sug(CONF_INICIO_HISTORICO)): str,
        })
        return self.async_show_form(step_id="geral", data_schema=esquema, errors=erros)

    async def async_step_ambiente_novo(self, entrada: dict[str, Any] | None = None) -> ConfigFlowResult:
        erros: dict[str, str] = {}
        if entrada is not None:
            nome = entrada["nome"].strip()
            if any(a["nome"].lower() == nome.lower() for a in self.op[CONF_AMBIENTES]):
                erros["nome"] = "ambiente_repetido"
            else:
                self.op[CONF_AMBIENTES].append({"nome": nome, **{k: v for k, v in entrada.items() if k != "nome" and v}})
                return await self.async_step_init()
        esquema = vol.Schema({
            vol.Required("nome"): str,
            vol.Required("potencia"): _ent("sensor", "power"),
            vol.Optional("temp_interna"): _ent("sensor", "temperature"),
            vol.Optional("climate"): _ent("climate"),
        })
        if entrada is not None:   # erro: devolve o formulário com o que já foi digitado
            esquema = self.add_suggested_values_to_schema(esquema, entrada)
        return self.async_show_form(step_id="ambiente_novo", data_schema=esquema, errors=erros)

    async def async_step_ambiente_remover(self, entrada: dict[str, Any] | None = None) -> ConfigFlowResult:
        if entrada is not None:
            tirar = set(entrada.get("remover", []))
            self.op[CONF_AMBIENTES] = [a for a in self.op[CONF_AMBIENTES] if a["nome"] not in tirar]
            return await self.async_step_init()
        nomes = [a["nome"] for a in self.op[CONF_AMBIENTES]]
        esquema = vol.Schema({vol.Optional("remover", default=[]): sel.SelectSelector(
            sel.SelectSelectorConfig(options=nomes, multiple=True, mode=sel.SelectSelectorMode.LIST))})
        return self.async_show_form(step_id="ambiente_remover", data_schema=esquema)

    async def async_step_troca_nova(self, entrada: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Troca de medidor: o antigo vale até a véspera e o novo a partir da data."""
        from homeassistant.components.energy.data import async_get_manager
        painel = itens_do_painel((await async_get_manager(self.hass)).data)
        erros: dict[str, str] = {}
        if entrada is not None:
            nome, novo, antigos = entrada["nome"].strip(), entrada["novo"], entrada["antigos"]
            desde, ate = entrada["desde"], entrada.get("antigos_ate")
            ja = {v["stat"] for t in self.op[CONF_TROCAS] for v in t["antigos"]}
            if not nome:
                erros["nome"] = "nome_vazio"
            elif not antigos:
                erros["antigos"] = "sem_antigos"
            elif novo in antigos:
                erros["novo"] = "medidor_igual"
            elif ja & set(antigos):
                erros["antigos"] = "medidor_ja_trocado"
            elif ate and date.fromisoformat(ate) < date.fromisoformat(desde):
                erros["antigos_ate"] = "data_invertida"
            else:
                troca = {"id": uuid.uuid4().hex[:8], "nome": nome, "novo": novo, "desde": desde,
                         "antigos": [i for i in painel if i["stat"] in antigos]}
                if ate:
                    troca["antigos_ate"] = ate
                self.op[CONF_TROCAS].append(troca)
                return await self.async_step_init()
        rotulos: dict[str, str] = {}
        for i in painel:
            st = self.hass.states.get(i["stat"])
            rotulos.setdefault(i["stat"], i["nome"] or (st.name if st else i["stat"]))
        esquema = vol.Schema({
            vol.Required("nome"): str,
            vol.Required("antigos", default=[]): sel.SelectSelector(sel.SelectSelectorConfig(
                options=[sel.SelectOptionDict(value=k, label=f"{v} ({k})") for k, v in rotulos.items()],
                multiple=True, mode=sel.SelectSelectorMode.DROPDOWN)),
            vol.Required("novo"): _ent("sensor", "energy"),
            vol.Required("desde"): sel.DateSelector(),
            vol.Optional("antigos_ate"): sel.DateSelector(),
        })
        if entrada is not None:
            esquema = self.add_suggested_values_to_schema(esquema, entrada)
        return self.async_show_form(step_id="troca_nova", data_schema=esquema, errors=erros)

    async def async_step_troca_remover(self, entrada: dict[str, Any] | None = None) -> ConfigFlowResult:
        if entrada is not None:
            tirar = set(entrada.get("remover", []))
            self.op[CONF_TROCAS] = [t for t in self.op[CONF_TROCAS] if t["id"] not in tirar]
            return await self.async_step_init()
        esquema = vol.Schema({vol.Optional("remover", default=[]): sel.SelectSelector(sel.SelectSelectorConfig(
            options=[sel.SelectOptionDict(value=t["id"], label=_rotulo_troca(t)) for t in self.op[CONF_TROCAS]],
            multiple=True, mode=sel.SelectSelectorMode.LIST))})
        return self.async_show_form(step_id="troca_remover", data_schema=esquema)

    async def async_step_salvar(self, entrada: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_create_entry(data=self.op)


# ============================== Climatização ==================================
def _form_ambiente(a: dict[str, Any]) -> vol.Schema:
    """Formulário de um ambiente (novo ou edição). `a` traz os valores atuais."""
    a = normalizar_ambiente(a)
    v = {**PADROES_AMBIENTE, **a}
    sug = lambda k: {"suggested_value": a.get(k)}  # noqa: E731
    temp = lambda mn, mx: sel.NumberSelector(sel.NumberSelectorConfig(  # noqa: E731
        min=mn, max=mx, step=0.5, unit_of_measurement="°C", mode=sel.NumberSelectorMode.BOX))
    minutos = lambda mx: sel.NumberSelector(sel.NumberSelectorConfig(  # noqa: E731
        min=0, max=mx, step=1, unit_of_measurement="min", mode=sel.NumberSelectorMode.BOX))
    return vol.Schema({
        vol.Required("nome", default=a.get("nome", "")): str,
        vol.Required("ares", description=sug("ares")): _ent("climate", multiplo=True),
        vol.Required("temperatura", description=sug("temperatura")): _ent("sensor", "temperature"),
        vol.Optional("aberturas", description=sug("aberturas")): sel.EntitySelector(sel.EntitySelectorConfig(
            filter=[sel.EntityFilterSelectorConfig(domain="binary_sensor", device_class=c)
                    for c in ("window", "door", "opening", "garage_door")], multiple=True)),
        vol.Required("operacao", default=v["operacao"]): sel.SelectSelector(sel.SelectSelectorConfig(
            options=["resfriar", "aquecer", "automatico"], translation_key="operacao", mode=sel.SelectSelectorMode.LIST)),
        vol.Required("frio_liga", default=v["frio_liga"]): temp(16, 35),
        vol.Required("frio_desliga", default=v["frio_desliga"]): temp(16, 35),
        vol.Required("ar_frio", default=v["ar_frio"]): temp(16, 30),
        vol.Required("quente_liga", default=v["quente_liga"]): temp(5, 30),
        vol.Required("quente_desliga", default=v["quente_desliga"]): temp(5, 30),
        vol.Required("ar_quente", default=v["ar_quente"]): temp(16, 30),
        vol.Required("limite_frio", default=v["limite_frio"]): temp(16, 30),
        vol.Required("limite_quente", default=v["limite_quente"]): temp(16, 30),
        vol.Required("tempo_aberta", default=v["tempo_aberta"]): minutos(60),
        vol.Required("pausa_manual", default=v["pausa_manual"]): minutos(480),
        vol.Optional("horario_inicio", description=sug("horario_inicio")): sel.TimeSelector(),
        vol.Optional("horario_fim", description=sug("horario_fim")): sel.TimeSelector(),
        vol.Required("desligar_fora_horario", default=v["desligar_fora_horario"]): bool,
        vol.Optional("presenca", description=sug("presenca")): sel.EntitySelector(sel.EntitySelectorConfig(
            filter=[sel.EntityFilterSelectorConfig(domain=d) for d in
                    ("zone", "person", "device_tracker", "binary_sensor", "input_boolean", "group")])),
        vol.Required("tempo_sem_presenca", default=v["tempo_sem_presenca"]): minutos(480),
    })


class OpcoesClima(OptionsFlow):
    """Menu: adicionar, editar e remover ambientes de climatização."""

    def __init__(self) -> None:
        self._amb: list[dict[str, Any]] | None = None
        self._editando: str | None = None

    @property
    def amb(self) -> list[dict[str, Any]]:
        if self._amb is None:
            self._amb = [dict(a) for a in self.config_entry.options.get(CONF_AMBIENTES_CLIMA, []) or []]
        return self._amb

    async def async_step_init(self, entrada: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self.async_step_clima_menu()

    async def async_step_clima_menu(self, entrada: dict[str, Any] | None = None) -> ConfigFlowResult:
        menu = (["clima_rapido", "clima_ambiente"] + (["clima_escolher", "clima_remover"] if self.amb else [])
                + ["clima_solar", "clima_salvar"])
        nomes = ", ".join(a["nome"] for a in self.amb) or "nenhum"
        self._editando = None
        return self.async_show_menu(step_id="clima_menu", menu_options=menu,
                                    description_placeholders={"ambientes": nomes})

    async def async_step_clima_rapido(self, entrada: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Adicionar ar: escolhe os ares e pronto — cômodo, sensor, janelas e presença vêm sozinhos."""
        if entrada is not None:
            self._amb = montar_ambientes(self.hass, entrada.get("ares") or [], self.amb)
            return await self.async_step_clima_salvar()
        usados = {e for a in self.amb for e in a.get("ares", [])}
        livres = [e for e in self.hass.states.async_entity_ids("climate") if e not in usados]
        esquema = vol.Schema({vol.Required("ares", default=livres): _ent("climate", multiplo=True)})
        return self.async_show_form(step_id="clima_rapido", data_schema=esquema)

    async def async_step_clima_escolher(self, entrada: dict[str, Any] | None = None) -> ConfigFlowResult:
        if entrada is not None:
            self._editando = entrada["ambiente"]
            return await self.async_step_clima_ambiente()
        esquema = vol.Schema({vol.Required("ambiente"): sel.SelectSelector(sel.SelectSelectorConfig(
            options=[sel.SelectOptionDict(value=a["id"], label=a["nome"]) for a in self.amb],
            mode=sel.SelectSelectorMode.LIST))})
        return self.async_show_form(step_id="clima_escolher", data_schema=esquema)

    async def async_step_clima_ambiente(self, entrada: dict[str, Any] | None = None) -> ConfigFlowResult:
        atual = next((a for a in self.amb if a["id"] == self._editando), {}) if self._editando else {}
        erros: dict[str, str] = {}
        if entrada is not None:
            nome = entrada["nome"].strip()
            outros = [a for a in self.amb if a["id"] != self._editando]
            usados = {e for a in outros for e in a.get("ares", [])}
            if not nome:
                erros["nome"] = "nome_vazio"
            elif any(a["nome"].lower() == nome.lower() for a in outros):
                erros["nome"] = "ambiente_repetido"
            elif usados & set(entrada.get("ares", [])):
                erros["ares"] = "ar_em_outro_ambiente"
            elif entrada["limite_quente"] < entrada["limite_frio"]:
                erros["limite_quente"] = "limites_invertidos"
            elif entrada["frio_desliga"] >= entrada["frio_liga"]:
                erros["frio_desliga"] = "frio_invertido"
            elif entrada["quente_desliga"] <= entrada["quente_liga"]:
                erros["quente_desliga"] = "quente_invertido"
            elif entrada["operacao"] == "automatico" and (entrada["quente_desliga"] >= entrada["frio_liga"]
                                                          or entrada["quente_liga"] >= entrada["frio_desliga"]):
                erros["quente_desliga"] = "faixas_cruzadas"

            else:
                novo = {"id": atual.get("id") or uuid.uuid4().hex[:8], **entrada, "nome": nome}
                if atual.get("area_id"):
                    novo["area_id"] = atual["area_id"]
                for k in ("aberturas", "presenca", "horario_inicio", "horario_fim"):
                    if not novo.get(k):
                        novo.pop(k, None)
                if atual:
                    self._amb = [novo if a["id"] == atual["id"] else a for a in self.amb]
                else:
                    self.amb.append(novo)
                return await self.async_step_clima_menu()
        return self.async_show_form(step_id="clima_ambiente", data_schema=_form_ambiente({**atual, **(entrada or {})}),
                                    errors=erros)

    async def async_step_clima_remover(self, entrada: dict[str, Any] | None = None) -> ConfigFlowResult:
        if entrada is not None:
            tirar = set(entrada.get("remover", []))
            self._amb = [a for a in self.amb if a["id"] not in tirar]
            return await self.async_step_clima_menu()
        esquema = vol.Schema({vol.Optional("remover", default=[]): sel.SelectSelector(sel.SelectSelectorConfig(
            options=[sel.SelectOptionDict(value=a["id"], label=a["nome"]) for a in self.amb],
            multiple=True, mode=sel.SelectSelectorMode.LIST))})
        return self.async_show_form(step_id="clima_remover", data_schema=esquema)

    async def async_step_clima_solar(self, entrada: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Aproveitamento solar: o sensor de sobra vale para a casa toda; o resto é por cômodo."""
        if entrada is not None:
            self._sobra = entrada.get(CONF_SENSOR_SOBRA) or ""
            return await self.async_step_clima_menu()
        atual = getattr(self, "_sobra", None)
        atual = self.config_entry.options.get(CONF_SENSOR_SOBRA) if atual is None else atual
        esquema = vol.Schema({vol.Optional(CONF_SENSOR_SOBRA, description={"suggested_value": atual or None}):
                              _ent("sensor", "power")})
        return self.async_show_form(step_id="clima_solar", data_schema=esquema)

    async def async_step_clima_salvar(self, entrada: dict[str, Any] | None = None) -> ConfigFlowResult:
        dados = {**self.config_entry.options, CONF_AMBIENTES_CLIMA: self.amb}
        sobra = getattr(self, "_sobra", None)
        if sobra is not None:
            if sobra:
                dados[CONF_SENSOR_SOBRA] = sobra
            else:
                dados.pop(CONF_SENSOR_SOBRA, None)
        return self.async_create_entry(data=dados)

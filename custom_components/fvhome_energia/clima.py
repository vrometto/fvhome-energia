"""Climatização FV Home: controle automático dos ares-condicionados por ambiente.

Independente do relatório de energia (não usa token nem o portal). Cada ambiente tem:
  * um ou mais ares (entidades climate), um sensor de temperatura e, opcionalmente, janelas/portas;
  * uma chave de conforto (switch): liga/desliga o ar pela temperatura do cômodo;
  * uma chave de eficiência (switch), independente do modo: corrige setpoints exagerados e
    desliga os ares com janela/porta aberta;
  * status (sensor) e botão para retomar o automático.
Uma chave geral (Climatização da casa) pausa todos os ambientes de uma vez.
"""
from __future__ import annotations

import asyncio
import logging
import math
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.climate import HVACMode
from homeassistant.const import ATTR_ENTITY_ID, ATTR_TEMPERATURE, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Context, Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_state_change_event, async_track_time_interval
from homeassistant.util import dt as dt_util

from .const import DOMAIN, PADROES_AMBIENTE, SINAL_CLIMA, VERSAO, normalizar_ambiente

_LOGGER = logging.getLogger(__name__)

INTERVALO = timedelta(seconds=60)
RELIGAR_MIN = timedelta(minutes=3)     # proteção do compressor: não religa antes disso
JANELA_PROPRIA = timedelta(seconds=90)  # mudança no ar logo após um comando nosso conta como nossa
INVALIDOS = (None, STATE_UNAVAILABLE, STATE_UNKNOWN)
ESPERA_MOD = timedelta(minutes=2)   # a sala precisa ficar 2 min na faixa antes de trocar ventilador/temperatura
EXTRA_TODOS = 1.5   # °C além do ponto de ligar: com mais de um ar no ambiente, liga todos


@dataclass
class DadosClima:
    controladores: dict[str, ControladorAmbiente] = field(default_factory=dict)
    geral: bool = True   # chave "Climatização da casa"
    sensor_sobra: str | None = None   # aproveitamento solar: sobra (W) mandada para a rede
    hass: HomeAssistant | None = None
    entry: Any = None
    salvando: bool = False   # mudança feita pela página do dispositivo: salva sem recarregar

    @callback
    def salvar(self, amb_id: str, mudancas: dict[str, Any]) -> None:
        """Grava um ajuste do cômodo nas opções da integração, sem recarregar (vale na hora)."""
        if self.hass is None or self.entry is None:
            return
        ambientes = []
        for a in self.entry.options.get("ambientes_clima", []) or []:
            if a.get("id") == amb_id:
                a = {**normalizar_ambiente(a), **mudancas}
                a.pop("ligar_ao_criar", None)
            ambientes.append(a)
        self.salvando = True
        self.hass.config_entries.async_update_entry(
            self.entry, options={**self.entry.options, "ambientes_clima": ambientes})

    async def definir_geral(self, ligada: bool) -> None:
        self.geral = ligada
        for c in self.controladores.values():
            c.agendar()


def device_geral(entry_id: str) -> DeviceInfo:
    return DeviceInfo(identifiers={(DOMAIN, entry_id)}, name="FV Home · Climatização", manufacturer="FV Home",
                      model="Climatização automática", sw_version=VERSAO)


def device_ambiente(entry_id: str, amb: dict) -> DeviceInfo:
    return DeviceInfo(identifiers={(DOMAIN, f"{entry_id}_{amb['id']}")}, name=f"Clima · {amb['nome']}",
                      manufacturer="FV Home", model="Climatização automática", sw_version=VERSAO,
                      suggested_area=amb["nome"])


def _num(st: State | None) -> float | None:
    if st is None or st.state in INVALIDOS:
        return None
    try:
        return float(st.state)
    except ValueError:
        return None


def validar_limites(c: dict[str, Any]) -> str | None:
    """Mesmas regras do formulário, em texto para o usuário."""
    f = lambda k: float(c[k])  # noqa: E731
    if f("frio_desliga") >= f("frio_liga"):
        return "O frio precisa desligar numa temperatura menor que a de ligar."
    if f("quente_desliga") <= f("quente_liga"):
        return "O quente precisa desligar numa temperatura maior que a de ligar."
    if c.get("operacao") == "automatico" and (f("quente_desliga") >= f("frio_liga") or f("quente_liga") >= f("frio_desliga")):
        return "No automático, o quente precisa desligar abaixo de onde o frio liga, e ligar abaixo de onde o frio desliga."
    if f("mod_frio_subiu") <= f("mod_frio_chegou"):
        return "Eficiência no frio: o 'se subir para' precisa ser maior que o 'ao chegar em'."
    if f("mod_quente_caiu") >= f("mod_quente_chegou"):
        return "Eficiência no quente: o 'se cair para' precisa ser menor que o 'ao chegar em'."
    if f("solar_sobra_sair") >= f("solar_sobra_min"):
        return "Aproveitamento solar: a sobra para sair precisa ser menor que a sobra para entrar."
    if f("limite_quente") < f("limite_frio"):
        return "O máximo do quente não pode ser menor que o mínimo do frio."
    return None


class ControladorAmbiente:
    """Decide e comanda os ares de um ambiente."""

    def __init__(self, hass: HomeAssistant, entry_id: str, cfg: dict[str, Any],
                 dados: DadosClima | None = None) -> None:
        self.hass = hass
        self.entry_id = entry_id
        self.dados = dados
        cfg = normalizar_ambiente(cfg)
        self.cfg = {**PADROES_AMBIENTE, **cfg}
        self.ef: dict[str, Any] = dict(self.cfg)   # cfg em uso agora (com o ajuste do modo sol, se ativo)
        self.solar = "desligado"                   # desligado | aguardando | aproveitando
        self._solar_desde: datetime | None = None
        self.id: str = cfg["id"]
        self.nome: str = cfg["nome"]
        self.ares: list[str] = list(cfg.get("ares") or [])
        self.sensor_temp: str | None = cfg.get("temperatura")
        self.aberturas: list[str] = list(cfg.get("aberturas") or [])
        self.operacao: str = self.cfg["operacao"]           # resfriar | aquecer | automatico
        self.sensor_presenca: str | None = cfg.get("presenca")
        self.sinal = -1 if self.operacao == "aquecer" else +1   # direção atual (+1 frio, -1 quente)

        ligar = bool(cfg.get("ligar_ao_criar"))          # cadastro rápido: já nasce funcionando
        self.modo = "conforto" if ligar else "desligado"
        self.eficiencia = ligar
        self.status = "desligado"
        self.temperatura: float | None = None
        self.detalhe: dict[str, Any] = {}
        self.pausa_ate: datetime | None = None

        self._lock = asyncio.Lock()
        self._unsubs: list = []
        self._meus_ctx: deque[str] = deque(maxlen=64)
        self._esperado: dict[str, tuple[str, float | None, datetime]] = {}
        self._desligado_em: dict[str, datetime] = {}
        self._aberta_desde: datetime | None = None
        self._desligados_por_abertura: dict[str, tuple[str, float | None]] = {}
        self._fase: dict[str, str] = {}                         # eficiência: "chegou" | "longe" por ar
        self._candidato: dict[str, tuple[str, datetime]] = {}
        self._modulado: dict[str, float] = {}                   # último setpoint posto pela eficiência
        self.do_conforto: set[str] = set()                      # ares que o Conforto ligou (só esses ele desliga)
        self.ultimo_manual: str | None = None                   # quem mexeu por último (mostrado no status)
        self._eram_do_conforto: set[str] = set()
        self._pronto = False
        self._visto: dict[str, tuple[str, Any]] = {}
        self._estava_no_horario: bool | None = None
        self._ausente_desde: datetime | None = None
        self._desligou_ausencia = False

    # ------------------------------------------------------------------ ciclo
    @callback
    def iniciar(self) -> None:
        if self._pronto:
            return
        self._pronto = True
        ids = [i for i in [self.sensor_temp, self.sensor_presenca, *self.aberturas] if i]
        if ids:
            self._unsubs.append(async_track_state_change_event(self.hass, ids, self._mudou_sensor))
        if self.ares:
            self._unsubs.append(async_track_state_change_event(self.hass, self.ares, self._mudou_ar))
        self._unsubs.append(async_track_time_interval(self.hass, self._tick, INTERVALO,
                                                      name=f"{DOMAIN}_clima_{self.id}"))
        if any(self._aberta(a) for a in self.aberturas):
            self._aberta_desde = dt_util.utcnow()
        self._atualizar_visto()
        self.agendar()

    @callback
    def parar(self) -> None:
        for u in self._unsubs:
            u()
        self._unsubs.clear()

    @callback
    def agendar(self) -> None:
        if self._pronto:
            self.hass.async_create_background_task(self.avaliar(), f"{DOMAIN}_clima_{self.id}")

    @callback
    def _tick(self, _agora: datetime) -> None:
        self.agendar()

    # ------------------------------------------------------- comandos externos
    async def definir_modo(self, modo: str) -> None:
        self.modo = modo
        self.pausa_ate = None
        if modo == "desligado":
            self._desligados_por_abertura.clear()
            # sem o Conforto, o ar que ele tinha ligado fica como está e passa a ser do usuário
            self.do_conforto.clear()
        self.agendar()

    async def definir_eficiencia(self, ligada: bool) -> None:
        self.eficiencia = ligada
        if not ligada and self.modo == "desligado":
            self._desligados_por_abertura.clear()
        self.agendar()

    async def definir_cfg(self, chave: str, valor: Any) -> None:
        """Ajuste feito na seção Configuração do dispositivo: valida, aplica na hora e salva."""
        novo = {**self.cfg, chave: valor}
        erro = validar_limites(novo)
        if erro:
            raise ServiceValidationError(erro)
        self.cfg = novo
        self.ef = self._cfg_efetiva()
        if chave == "operacao":
            self.operacao = valor
            self.sinal = -1 if valor == "aquecer" else +1
        if self.dados is not None:
            self.dados.salvar(self.id, {chave: valor})
        self.agendar()

    async def retomar(self) -> None:
        """Encerra a pausa e entrega ao Conforto os ares que estavam em uso manual."""
        self.pausa_ate = None
        self.do_conforto.update(self._ligados())
        self.agendar()

    # --------------------------------------------------------------- eventos
    def _aberta(self, eid: str) -> bool:
        st = self.hass.states.get(eid)
        return st is not None and st.state == STATE_ON

    @callback
    def _mudou_sensor(self, event: Event[EventStateChangedData]) -> None:
        if event.data["entity_id"] in self.aberturas:
            if any(self._aberta(a) for a in self.aberturas):
                if self._aberta_desde is None:
                    self._aberta_desde = dt_util.utcnow()
                    atraso = float(self.cfg["tempo_aberta"]) * 60 + 1
                    self._unsubs.append(async_call_later(self.hass, atraso, self._tick))
            else:
                self._aberta_desde = None
        self.agendar()

    @callback
    def _mudou_ar(self, event: Event[EventStateChangedData]) -> None:
        self.agendar()

    async def _origem(self, st: State) -> str:
        """Quem mudou o ar: automação/script (pelo contexto), usuário do HA (dash/app/Alexa) ou desconhecido."""
        ctx = st.context
        if ctx is not None:
            for dominio in ("automation", "script"):
                for outro in self.hass.states.async_all(dominio):
                    if outro.context is not None and outro.context.id in (ctx.id, ctx.parent_id):
                        return f"{'automação' if dominio == 'automation' else 'script'} {outro.name}"
            if ctx.user_id:
                usuario = await self.hass.auth.async_get_user(ctx.user_id)
                nome = usuario.name if usuario else ctx.user_id[:8]
                return f"usuário {nome}"
        return "origem desconhecida (fora do Home Assistant ou do próprio aparelho)"

    async def _detectar_manual(self) -> None:
        """Compara cada ar com o último estado visto: mudança que não veio de nós = controle remoto/app."""
        for eid in self.ares:
            st = self.hass.states.get(eid)
            if st is None or st.state in INVALIDOS:
                continue
            atual = (st.state, st.attributes.get(ATTR_TEMPERATURE))
            visto = self._visto.get(eid)
            self._visto[eid] = atual
            if visto is None or visto == atual or self._e_nosso(eid, st, visto):
                continue
            # alguém mexeu no ar: daqui em diante ele é "manual" e o Conforto não desliga nem ajusta
            origem = await self._origem(st)
            mudou = f"{visto[0]} {visto[1]}° → {atual[0]} {atual[1]}°".replace(" None°", "")
            self.ultimo_manual = f"{dt_util.now().strftime('%d/%m %H:%M')} · {st.name}: {mudou} · por {origem}"
            _LOGGER.info("Clima %s: %s mudado por %s (%s)", self.nome, eid, origem, mudou)
            try:
                from homeassistant.components.logbook import async_log_entry
                async_log_entry(self.hass, f"Clima · {self.nome}",
                                f"ar em uso manual — {mudou}, por {origem}", DOMAIN)
            except Exception:  # noqa: BLE001 - logbook é só um extra
                pass
            self.do_conforto.discard(eid)
            self._desligados_por_abertura.pop(eid, None)
            if self.dados is not None and not self.dados.geral:
                continue   # com a chave geral desligada, mexer no ar não gera pausa
            if self.modo == "conforto" and st.state == HVACMode.OFF:
                # desligou na mão: o Conforto espera antes de poder religar
                self.pausa_ate = dt_util.utcnow() + timedelta(minutes=float(self.cfg["pausa_manual"]))

    def _atualizar_visto(self) -> None:
        for eid in self.ares:
            st = self.hass.states.get(eid)
            if st is not None and st.state not in INVALIDOS:
                self._visto[eid] = (st.state, st.attributes.get(ATTR_TEMPERATURE))

    def _e_nosso(self, eid: str, novo: State, visto: tuple[str, Any] | None = None) -> bool:
        if novo.context and novo.context.id in self._meus_ctx:
            return True
        esp = self._esperado.get(eid)
        # aparelhos que atualizam por polling chegam sem o nosso contexto (e às vezes em etapas):
        # logo depois do comando, o modo que mandamos com o setpoint que mandamos (ou o anterior,
        # ainda não atualizado) conta como nosso; outro setpoint = alguém mexeu no controle
        if not (esp and dt_util.utcnow() < esp[2] and novo.state == esp[0]):
            return False
        t = novo.attributes.get(ATTR_TEMPERATURE)
        if esp[1] is None or t is None:
            return True
        return abs(float(t) - esp[1]) < 0.01 or (visto is not None and visto[1] == t)

    # -------------------------------------------------------------- comandos
    async def _chamar(self, servico: str, eid: str, **dados: Any) -> None:
        ctx = Context()
        self._meus_ctx.append(ctx.id)
        try:
            await self.hass.services.async_call("climate", servico, {ATTR_ENTITY_ID: eid, **dados},
                                                blocking=True, context=ctx)
        except Exception as err:  # noqa: BLE001 - um ar com problema não pode travar os outros
            _LOGGER.warning("Clima %s: falha em climate.%s para %s: %s", self.nome, servico, eid, err)

    async def _desligar(self, eid: str) -> None:
        self.do_conforto.discard(eid)
        self._esperado[eid] = (HVACMode.OFF, None, dt_util.utcnow() + JANELA_PROPRIA)
        self._desligado_em[eid] = dt_util.utcnow()
        await self._chamar("set_hvac_mode", eid, hvac_mode=HVACMode.OFF)

    def _pode_ligar(self, eid: str) -> bool:
        t = self._desligado_em.get(eid)
        return t is None or dt_util.utcnow() - t >= RELIGAR_MIN

    # ------------------------------------------------------ o que o ar aceita
    def passo_ar(self) -> float:
        """Incremento de temperatura que os ares do cômodo aceitam (o maior entre eles)."""
        passos = []
        for eid in self.ares:
            st = self.hass.states.get(eid)
            try:
                passos.append(float(st.attributes["target_temp_step"]))
            except (AttributeError, KeyError, TypeError, ValueError):
                continue
        return max(passos) if passos else 0.5

    def faixa_ar(self) -> tuple[float, float]:
        """Temperaturas mínima e máxima que todos os ares do cômodo aceitam."""
        mins, maxs = [], []
        for eid in self.ares:
            st = self.hass.states.get(eid)
            if st is None:
                continue
            for chave, lista in (("min_temp", mins), ("max_temp", maxs)):
                try:
                    lista.append(float(st.attributes[chave]))
                except (KeyError, TypeError, ValueError):
                    pass
        mn, mx = (max(mins) if mins else 16.0), (min(maxs) if maxs else 30.0)
        return (mn, mx) if mn < mx else (16.0, 30.0)

    def _arredondar(self, t: float, modo: str = "perto") -> float:
        """Põe a temperatura no passo do ar (ex.: 22,5 → 23 num ar de 1 em 1) e dentro da faixa dele."""
        passo = self.passo_ar()
        f = {"cima": math.ceil, "baixo": math.floor}.get(modo, lambda x: math.floor(x + 0.5))   # 22,5 → 23
        v = f(round(float(t) / passo, 6)) * passo
        mn, mx = self.faixa_ar()
        return round(min(max(v, mn), mx), 2)

    async def _ligar(self, eid: str, hvac: str, temp: float | None, conforto: bool = False) -> None:
        if temp is not None:
            temp = self._arredondar(temp)
        if conforto:
            self.do_conforto.add(eid)
        self._fase.pop(eid, None)
        self._candidato.pop(eid, None)
        self._esperado[eid] = (hvac, temp, dt_util.utcnow() + JANELA_PROPRIA)
        await self._chamar("set_hvac_mode", eid, hvac_mode=hvac)
        if temp is not None:
            await self._chamar("set_temperature", eid, temperature=temp)

    async def _ajustar(self, eid: str, hvac: str, temp: float) -> None:
        temp = self._arredondar(temp)
        self._esperado[eid] = (hvac, temp, dt_util.utcnow() + JANELA_PROPRIA)
        await self._chamar("set_temperature", eid, temperature=temp)

    # ---------------------------------------------------------------- lógica
    def _ligados(self) -> list[str]:
        out = []
        for eid in self.ares:
            st = self.hass.states.get(eid)
            if st is not None and st.state not in INVALIDOS and st.state != HVACMode.OFF:
                out.append(eid)
        return out

    def _disponiveis(self) -> list[str]:
        return [e for e in self.ares if (st := self.hass.states.get(e)) is not None and st.state not in INVALIDOS]

    async def avaliar(self) -> None:
        async with self._lock:
            try:
                await self._detectar_manual()
                await self._avaliar()
                self._atualizar_visto()
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Clima %s: erro na avaliação", self.nome)
                self.status = "erro"
            self._publicar()

    # ------------------------------------------------------- horário/presença
    def _no_horario(self) -> bool:
        # campo vazio vale como 00:00 — igual ao que a tela mostra (início 09:00 e fim vazio = 09:00 até meia-noite)
        ini = self.cfg.get("horario_inicio") or "00:00:00"
        fim = self.cfg.get("horario_fim") or "00:00:00"
        ini, fim = dt_util.parse_time(str(ini)), dt_util.parse_time(str(fim))
        if ini is None or fim is None or ini == fim:
            return True
        agora = dt_util.now().time()
        return ini <= agora < fim if ini < fim else (agora >= ini or agora < fim)   # 09:00–00:00 cruza a meia-noite

    def _presente(self) -> bool:
        """Sem sensor, ou sensor sem leitura: considera que tem gente (não desliga por engano)."""
        if not self.sensor_presenca:
            return True
        st = self.hass.states.get(self.sensor_presenca)
        if st is None or st.state in INVALIDOS:
            return True
        dominio = self.sensor_presenca.split(".", 1)[0]
        if dominio == "zone":
            return (_num(st) or 0) > 0
        if dominio in ("person", "device_tracker"):
            return st.state == "home"
        return st.state == STATE_ON

    # ------------------------------------------------------- aproveitamento solar
    FRIO_SOL = ("frio_liga", "frio_desliga", "ar_frio", "limite_frio", "mod_frio_chegou", "mod_frio_subiu",
                "mod_frio_chegou_ar", "mod_frio_subiu_ar")
    QUENTE_SOL = ("quente_liga", "quente_desliga", "ar_quente", "limite_quente", "mod_quente_chegou",
                  "mod_quente_caiu", "mod_quente_chegou_ar", "mod_quente_caiu_ar")

    def _cfg_efetiva(self) -> dict[str, Any]:
        """No modo sol, todos os limites do frio descem e os do quente sobem o 'ajuste' (a casa guarda o frio/calor)."""
        if self.solar != "aproveitando":
            return dict(self.cfg)
        d = float(self.cfg["solar_ajuste"])
        ef = dict(self.cfg)
        for k in self.FRIO_SOL:
            ef[k] = float(ef[k]) - d
        for k in self.QUENTE_SOL:
            ef[k] = float(ef[k]) + d
        return ef

    def _atualizar_solar(self, agora: datetime) -> None:
        sensor = getattr(self.dados, "sensor_sobra", None) if self.dados is not None else None
        if not self.cfg.get("solar_ativo") or not sensor:
            self.solar, self._solar_desde = "desligado", None
            return
        sobra = _num(self.hass.states.get(sensor))
        espera = timedelta(minutes=float(self.cfg["solar_tempo"]))
        if self.solar == "aproveitando":
            saindo = sobra is None or sobra <= float(self.cfg["solar_sobra_sair"])
            if not saindo:
                self._solar_desde = None
            else:
                self._solar_desde = self._solar_desde or agora
                if agora - self._solar_desde >= espera:
                    self.solar, self._solar_desde = "aguardando", None
        else:
            self.solar = "aguardando" if self.solar == "desligado" else self.solar
            entrando = sobra is not None and sobra >= float(self.cfg["solar_sobra_min"])
            if not entrando:
                self._solar_desde = None
            else:
                self._solar_desde = self._solar_desde or agora
                if agora - self._solar_desde >= espera:
                    self.solar, self._solar_desde = "aproveitando", None
        self.detalhe["sobra_solar"] = sobra

    def _temperatura(self) -> float | None:
        """Sensor do cômodo; sem sensor, a temperatura que o próprio ar informa (o principal disponível)."""
        if self.sensor_temp:
            return _num(self.hass.states.get(self.sensor_temp))
        for eid in self.ares:
            st = self.hass.states.get(eid)
            if st is not None and st.state not in INVALIDOS:
                try:
                    return float(st.attributes["current_temperature"])
                except (KeyError, TypeError, ValueError):
                    continue
        return None

    async def _avaliar(self) -> None:
        agora = dt_util.utcnow()
        temp = self._temperatura()
        abertas = [a for a in self.aberturas if self._aberta(a)]
        ligados = self._ligados()
        no_horario, presente = self._no_horario(), self._presente()
        exige_presenca = bool(self.cfg.get("so_com_presenca", True))
        self.temperatura = temp
        self.detalhe = {"temperatura": temp, "conforto": self.modo == "conforto", "eficiencia": self.eficiencia,
                        "ligados_pelo_conforto": sorted(self.do_conforto),
                        "operacao": self.operacao, "ares_ligados": ligados, "aberturas_abertas": abertas,
                        "no_horario": no_horario, "presenca": presente,
                        "pausa_ate": self.pausa_ate.isoformat() if self.pausa_ate else None}

        estava_no_sol = self.solar == "aproveitando"
        self._atualizar_solar(agora)
        saiu_do_sol = estava_no_sol and self.solar != "aproveitando"
        self.ef = self._cfg_efetiva()
        self.detalhe["solar"] = self.solar
        conforto = self.modo == "conforto"
        saiu_do_horario = self._estava_no_horario is True and not no_horario
        self._estava_no_horario = no_horario
        if self.dados is not None and not self.dados.geral:
            self.status = "geral_desligado"
            return
        if not conforto and not self.eficiencia:
            self.status = "desligado"
            return

        # 1) janela/porta aberta: vale sempre que houver alguma automação ligada
        tempo_aberta = timedelta(minutes=float(self.cfg["tempo_aberta"]))
        if abertas and self._aberta_desde is not None:
            if agora - self._aberta_desde >= tempo_aberta:
                for eid in ligados:
                    st = self.hass.states.get(eid)
                    self._desligados_por_abertura[eid] = (st.state, st.attributes.get(ATTR_TEMPERATURE))
                    if eid in self.do_conforto:
                        self._eram_do_conforto.add(eid)
                    await self._desligar(eid)
                self.status = "aberta"
            else:
                self.status = "aberta_aguardando"
            return
        if self._desligados_por_abertura:
            # fechou tudo: ar que estava em uso manual volta como estava; os do Conforto ele decide abaixo
            if conforto:
                for eid in [e for e in self._desligados_por_abertura if e in self._eram_do_conforto]:
                    self._desligados_por_abertura.pop(eid)
            if self._desligados_por_abertura:
                for eid, (hvac, t) in list(self._desligados_por_abertura.items()):
                    if self._pode_ligar(eid):
                        await self._ligar(eid, hvac, t)
                        self._desligados_por_abertura.pop(eid)
                if self._desligados_por_abertura:
                    self.status = "aguardando_religar"
                    return
                ligados = self._ligados()
            self._eram_do_conforto.clear()

        # 2) fim do horário: desliga uma vez só os ares que o Conforto ligou;
        #    ar ligado na mão é do usuário e continua como ele deixou
        if saiu_do_horario and self.cfg.get("desligar_fora_horario", True):
            alvo = [e for e in ligados if e in self.do_conforto]
            for eid in alvo:
                await self._desligar(eid)
            self.pausa_ate = None
            ligados = [e for e in ligados if e not in alvo]

        # 3) casa vazia: depois do tempo configurado desliga uma vez (0 = nunca desliga)
        if presente:
            self._ausente_desde, self._desligou_ausencia = None, False
        else:
            self._ausente_desde = self._ausente_desde or agora
            espera = float(self.cfg.get("tempo_sem_presenca", 0) or 0)
            if espera > 0 and not self._desligou_ausencia and agora - self._ausente_desde >= timedelta(minutes=espera):
                # com o conforto liberado para casa vazia, ele mantém os ares dele; desliga só os esquecidos na mão
                alvo = ligados if exige_presenca else [e for e in ligados if e not in self.do_conforto]
                for eid in alvo:
                    await self._desligar(eid)
                self._desligou_ausencia = True
                ligados = [e for e in ligados if e not in alvo]

        # 4) eficiência: corrige excessos, inclusive durante a pausa do conforto
        corrigiu = await self._eficiencia(ligados) if self.eficiencia else False
        if self.eficiencia:
            await self._modular(temp, self._ligados())
        if not conforto:
            if corrigiu:
                self.status = "corrigido"
            elif not presente and exige_presenca:
                self.status = "sem_presenca"
            elif not no_horario:
                self.status = "fora_horario"
            elif self.status != "corrigido" or not ligados:
                self.status = "eficiencia_ok"
            return

        # 5) conforto: só dentro do horário e com alguém em casa
        if not no_horario:
            self.status = "fora_horario"
            return
        if not presente and exige_presenca:
            self.status = "sem_presenca"
            return
        manuais = [e for e in ligados if e not in self.do_conforto]
        if manuais:
            # alguém está usando o ar na mão: respeita (só a eficiência age) até desligarem ou Retomar
            self.status = "manual"
            self.detalhe["em_uso_manual"] = manuais
            return
        if self.pausa_ate and agora < self.pausa_ate:
            self.status = "pausado_manual"
            return
        self.pausa_ate = None
        if temp is None:
            self.status = "sem_temperatura"
            return
        if saiu_do_sol:
            # a sobra acabou: ar que o Conforto ligou só por causa do sol (a sala ainda não passou
            # do limite normal de ligar) desliga, para não seguir gastando energia da rede
            for eid in [e for e in ligados if e in self.do_conforto and self._so_pelo_sol(e, temp)]:
                await self._desligar(eid)
            ligados = self._ligados()
        await self._conforto(temp, ligados)

    def _so_pelo_sol(self, eid: str, temp: float) -> bool:
        """Sem o ajuste solar, este ar não estaria ligado (a sala está aquém do limite normal de ligar)."""
        modo = self.hass.states.get(eid).state
        if modo == HVACMode.COOL:
            return temp < float(self.cfg["frio_liga"])
        if modo == HVACMode.HEAT:
            return temp > float(self.cfg["quente_liga"])
        return False

    def _setpoint(self, sinal: int) -> float:
        """Temperatura programada no ar; com a eficiência ligada respeita os limites (ex.: nunca abaixo de 23 °C)."""
        if sinal > 0:
            t = float(self.ef["ar_frio"])
            return max(t, float(self.ef["limite_frio"])) if self.eficiencia else t
        t = float(self.ef["ar_quente"])
        return min(t, float(self.ef["limite_quente"])) if self.eficiencia else t

    async def _eficiencia(self, ligados: list[str]) -> bool:
        corrigiu = False
        for eid in ligados:
            st = self.hass.states.get(eid)
            t = st.attributes.get(ATTR_TEMPERATURE)
            if t is None:
                continue
            if self._modulado.get(eid) is not None and abs(float(t) - self._modulado[eid]) < 0.01:
                continue   # foi a própria eficiência que pôs essa temperatura
            minimo = self._arredondar(self.ef["limite_frio"], "cima")     # nunca abaixo do mínimo
            maximo = self._arredondar(self.ef["limite_quente"], "baixo")  # nunca acima do máximo
            if st.state == HVACMode.COOL and float(t) < minimo:
                await self._ajustar(eid, st.state, minimo)
                corrigiu = True
            elif st.state == HVACMode.HEAT and float(t) > maximo:
                await self._ajustar(eid, st.state, maximo)
                corrigiu = True
        if corrigiu:
            self.detalhe["ultima_correcao"] = dt_util.utcnow().isoformat()
        return corrigiu

    async def _modular(self, temp: float | None, ligados: list[str]) -> None:
        """Eficiência com o ar ligado: perto do conforto, ventilador baixo; longe, ventilador forte."""
        for eid in list(self._fase):
            if eid not in ligados:
                self._fase.pop(eid, None)
                self._candidato.pop(eid, None)
        if temp is None:
            return
        agora = dt_util.utcnow()
        for eid in ligados:
            st = self.hass.states.get(eid)
            c = self.ef
            if st.state == HVACMode.COOL:
                lado, longe_nome = "frio", "subiu"
                fase = "chegou" if temp <= float(c["mod_frio_chegou"]) else "longe" if temp >= float(c["mod_frio_subiu"]) else None
            elif st.state == HVACMode.HEAT:
                lado, longe_nome = "quente", "caiu"
                fase = "chegou" if temp >= float(c["mod_quente_chegou"]) else "longe" if temp <= float(c["mod_quente_caiu"]) else None
            else:
                continue
            if fase is None or self._fase.get(eid) == fase:
                self._candidato.pop(eid, None)
                continue
            cand = self._candidato.get(eid)
            if cand is None or cand[0] != fase:
                cand = self._candidato[eid] = (fase, agora)
            if agora - cand[1] < ESPERA_MOD:
                continue
            chave = f"mod_{lado}_{'chegou' if fase == 'chegou' else longe_nome}"
            vent, setp = c[f"{chave}_vent"], self._arredondar(c[f"{chave}_ar"])
            if vent and vent != "manter" and st.attributes.get("fan_mode") != vent:
                await self._chamar("set_fan_mode", eid, fan_mode=vent)
            self._modulado[eid] = setp
            t = st.attributes.get(ATTR_TEMPERATURE)
            if t is None or abs(float(t) - setp) > 0.01:
                await self._ajustar(eid, st.state, setp)
            self._fase[eid] = fase
            self._candidato.pop(eid, None)
            self.detalhe["eficiencia_fase"] = fase

    def _direcao(self, temp: float, ligados: list[str]) -> int | None:
        """+1 resfriar, -1 aquecer, None = nada a fazer (só no automático, dentro da faixa de conforto)."""
        if self.operacao == "resfriar":
            return +1
        if self.operacao == "aquecer":
            return -1
        modos = {self.hass.states.get(e).state for e in ligados}
        if HVACMode.COOL in modos:
            return +1
        if HVACMode.HEAT in modos:
            return -1
        if temp >= float(self.ef["frio_liga"]):
            return +1
        if temp <= float(self.ef["quente_liga"]):
            return -1
        return None

    def _quantos(self, sinal: int, temp: float, ligados: list[str], disponiveis: list[str]) -> int:
        """Quantos ares devem ficar ligados, pelos limites de ligar/desligar do ambiente."""
        if sinal > 0:
            liga, desliga = float(self.ef["frio_liga"]), float(self.ef["frio_desliga"])
            d = temp                      # quanto maior, mais precisa de frio
        else:
            liga, desliga = -float(self.ef["quente_liga"]), -float(self.ef["quente_desliga"])
            d = -temp                     # espelha o quente para usar a mesma régua
        meio = (liga + desliga) / 2
        if d <= desliga:
            return 0                                  # chegou: desliga
        if d >= liga + EXTRA_TODOS:
            return len(disponiveis)                   # muito longe: todos
        if d >= liga:
            return max(1, len(ligados))               # passou do ponto de ligar: pelo menos um
        if d <= meio:
            return min(len(ligados), 1)               # já perto de desligar: só o principal
        return len(ligados)                           # no meio do caminho: mantém

    async def _conforto(self, temp: float, ligados: list[str]) -> None:
        sinal = self._direcao(temp, ligados)
        if sinal is None:
            # automático entre os limites: ninguém precisa de ar (desliga o que sobrou em outro modo)
            for eid in ligados:
                await self._desligar(eid)
            self.status = "conforto_ok"
            return
        self.sinal = sinal
        hvac = HVACMode.COOL if sinal > 0 else HVACMode.HEAT
        setp = self._arredondar(self._setpoint(sinal))
        self.detalhe["temperatura_no_ar"] = setp
        disponiveis = self._disponiveis()
        quero = self._quantos(sinal, temp, ligados, disponiveis)

        # liga na ordem cadastrada (o 1º ar é o principal), desliga do último para o primeiro
        for eid in [e for e in disponiveis if e not in ligados][: max(0, quero - len(ligados))]:
            if self._pode_ligar(eid):
                await self._ligar(eid, hvac, setp, conforto=True)
        for eid in list(reversed(ligados))[: max(0, len(ligados) - quero)]:
            await self._desligar(eid)
        # quem continua ligado fica no modo e na temperatura certos
        for eid in self._ligados():
            st = self.hass.states.get(eid)
            t = st.attributes.get(ATTR_TEMPERATURE)
            if st.state != hvac:
                await self._ligar(eid, hvac, setp, conforto=True)
            elif not self.eficiencia and (t is None or abs(float(t) - setp) > 0.01):
                await self._ajustar(eid, hvac, setp)   # com a eficiência ligada, quem ajusta é ela

        if quero == 0:
            self.status = "conforto_ok"
        else:
            self.status = "resfriando" if sinal > 0 else "aquecendo"

    @callback
    def _publicar(self) -> None:
        async_dispatcher_send(self.hass, SINAL_CLIMA.format(self.id))

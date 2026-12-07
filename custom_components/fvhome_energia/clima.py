"""Climatização FV Home: controle automático dos ares-condicionados por ambiente.

Independente do relatório de energia (não usa token nem o portal). Cada ambiente tem:
  * um ou mais ares (entidades climate), um sensor de temperatura e, opcionalmente, janelas/portas;
  * um modo (select): desligado (não mexe) ou conforto (segura a temperatura alvo);
  * uma chave de eficiência (switch), independente do modo: corrige setpoints exagerados e
    desliga os ares com janela/porta aberta;
  * temperatura alvo (number), status (sensor) e botão para retomar o automático.
"""
from __future__ import annotations

import asyncio
import logging
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.climate import HVACMode
from homeassistant.const import ATTR_ENTITY_ID, ATTR_TEMPERATURE, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Context, Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_state_change_event, async_track_time_interval
from homeassistant.util import dt as dt_util

from .const import DOMAIN, PADROES_AMBIENTE, SINAL_CLIMA, VERSAO

_LOGGER = logging.getLogger(__name__)

INTERVALO = timedelta(seconds=60)
RELIGAR_MIN = timedelta(minutes=3)     # proteção do compressor: não religa antes disso
JANELA_PROPRIA = timedelta(seconds=90)  # mudança no ar logo após um comando nosso conta como nossa
INVALIDOS = (None, STATE_UNAVAILABLE, STATE_UNKNOWN)


@dataclass
class DadosClima:
    controladores: dict[str, ControladorAmbiente] = field(default_factory=dict)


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


class ControladorAmbiente:
    """Decide e comanda os ares de um ambiente."""

    def __init__(self, hass: HomeAssistant, entry_id: str, cfg: dict[str, Any]) -> None:
        self.hass = hass
        self.entry_id = entry_id
        self.cfg = {**PADROES_AMBIENTE, **cfg}
        self.id: str = cfg["id"]
        self.nome: str = cfg["nome"]
        self.ares: list[str] = list(cfg.get("ares") or [])
        self.sensor_temp: str | None = cfg.get("temperatura")
        self.aberturas: list[str] = list(cfg.get("aberturas") or [])
        self.sinal = +1 if self.cfg["operacao"] == "resfriar" else -1
        self.hvac_alvo = HVACMode.COOL if self.sinal > 0 else HVACMode.HEAT

        self.modo = "desligado"
        self.eficiencia = False
        self.alvo = float(self.cfg["alvo"])
        self.status = "desligado"
        self.detalhe: dict[str, Any] = {}
        self.pausa_ate: datetime | None = None

        self._lock = asyncio.Lock()
        self._unsubs: list = []
        self._meus_ctx: deque[str] = deque(maxlen=64)
        self._esperado: dict[str, tuple[str, float | None, datetime]] = {}
        self._desligado_em: dict[str, datetime] = {}
        self._aberta_desde: datetime | None = None
        self._desligados_por_abertura: dict[str, tuple[str, float | None]] = {}
        self._pronto = False
        self._visto: dict[str, tuple[str, Any]] = {}

    # ------------------------------------------------------------------ ciclo
    @callback
    def iniciar(self) -> None:
        if self._pronto:
            return
        self._pronto = True
        ids = [i for i in [self.sensor_temp, *self.aberturas] if i]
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
        self.agendar()

    async def definir_eficiencia(self, ligada: bool) -> None:
        self.eficiencia = ligada
        if not ligada and self.modo == "desligado":
            self._desligados_por_abertura.clear()
        self.agendar()

    async def definir_alvo(self, alvo: float) -> None:
        self.alvo = alvo
        self.agendar()

    async def retomar(self) -> None:
        self.pausa_ate = None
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

    def _detectar_manual(self) -> None:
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
            if self.modo == "conforto":
                self.pausa_ate = dt_util.utcnow() + timedelta(minutes=float(self.cfg["pausa_manual"]))
                _LOGGER.debug("Clima %s: ajuste manual em %s, pausa até %s", self.nome, eid, self.pausa_ate)
            self._desligados_por_abertura.pop(eid, None)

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
        self._esperado[eid] = (HVACMode.OFF, None, dt_util.utcnow() + JANELA_PROPRIA)
        self._desligado_em[eid] = dt_util.utcnow()
        await self._chamar("set_hvac_mode", eid, hvac_mode=HVACMode.OFF)

    def _pode_ligar(self, eid: str) -> bool:
        t = self._desligado_em.get(eid)
        return t is None or dt_util.utcnow() - t >= RELIGAR_MIN

    async def _ligar(self, eid: str, hvac: str, temp: float | None) -> None:
        self._esperado[eid] = (hvac, temp, dt_util.utcnow() + JANELA_PROPRIA)
        await self._chamar("set_hvac_mode", eid, hvac_mode=hvac)
        if temp is not None:
            await self._chamar("set_temperature", eid, temperature=temp)

    async def _setpoint(self, eid: str, hvac: str, temp: float) -> None:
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
                self._detectar_manual()
                await self._avaliar()
                self._atualizar_visto()
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Clima %s: erro na avaliação", self.nome)
                self.status = "erro"
            self._publicar()

    async def _avaliar(self) -> None:
        agora = dt_util.utcnow()
        temp = _num(self.hass.states.get(self.sensor_temp)) if self.sensor_temp else None
        abertas = [a for a in self.aberturas if self._aberta(a)]
        ligados = self._ligados()
        self.detalhe = {"temperatura": temp, "alvo": self._alvo_efetivo(), "eficiencia": self.eficiencia, "ares_ligados": ligados,
                        "aberturas_abertas": abertas, "pausa_ate": self.pausa_ate.isoformat() if self.pausa_ate else None}

        conforto = self.modo == "conforto"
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
                    await self._desligar(eid)
                self.status = "aberta"
            else:
                self.status = "aberta_aguardando"
            return
        if self._desligados_por_abertura:
            # fechou tudo: sem conforto, devolve os ares como estavam; com conforto, ele decide abaixo
            if not conforto:
                for eid, (hvac, t) in list(self._desligados_por_abertura.items()):
                    if self._pode_ligar(eid):
                        await self._ligar(eid, hvac, t)
                        self._desligados_por_abertura.pop(eid)
                if self._desligados_por_abertura:
                    self.status = "aguardando_religar"
                    return
                ligados = self._ligados()
            else:
                self._desligados_por_abertura.clear()

        # 2) eficiência: corrige excessos, inclusive durante a pausa do conforto
        corrigiu = await self._eficiencia(ligados) if self.eficiencia else False
        if not conforto:
            if corrigiu:
                self.status = "corrigido"
            elif self.status != "corrigido" or not ligados:
                self.status = "eficiencia_ok"
            return

        # 3) conforto
        if self.pausa_ate and agora < self.pausa_ate:
            self.status = "pausado_manual"
            return
        self.pausa_ate = None
        if temp is None:
            self.status = "sem_temperatura"
            return
        await self._conforto(temp, ligados)

    def _alvo_efetivo(self) -> float:
        """Com a eficiência ligada, o alvo do conforto respeita os limites (ex.: nunca abaixo de 23 °C)."""
        if not self.eficiencia:
            return self.alvo
        if self.sinal > 0:
            return max(self.alvo, float(self.cfg["limite_frio"]))
        return min(self.alvo, float(self.cfg["limite_quente"]))

    async def _eficiencia(self, ligados: list[str]) -> bool:
        corrigiu = False
        for eid in ligados:
            st = self.hass.states.get(eid)
            t = st.attributes.get(ATTR_TEMPERATURE)
            if t is None:
                continue
            if st.state == HVACMode.COOL and float(t) < self.cfg["limite_frio"]:
                await self._setpoint(eid, st.state, float(self.cfg["limite_frio"]))
                corrigiu = True
            elif st.state == HVACMode.HEAT and float(t) > self.cfg["limite_quente"]:
                await self._setpoint(eid, st.state, float(self.cfg["limite_quente"]))
                corrigiu = True
        if corrigiu:
            self.detalhe["ultima_correcao"] = dt_util.utcnow().isoformat()
        return corrigiu

    async def _conforto(self, temp: float, ligados: list[str]) -> None:
        h = float(self.cfg["histerese"])
        alvo = self._alvo_efetivo()
        desvio = self.sinal * (temp - alvo)   # > 0: precisa climatizar
        disponiveis = self._disponiveis()
        if desvio >= 2 * h:
            quero = len(disponiveis)                          # muito longe: todos
        elif desvio >= h:
            quero = max(1, len(ligados))                      # longe: pelo menos um
        elif desvio > -h:
            # perto do alvo: segura com o que está ligado; já passou do alvo → deixa só um
            quero = min(len(ligados), 1) if desvio <= 0 else len(ligados)
        else:
            quero = 0                                         # passou da folga: desliga

        # liga na ordem cadastrada (o 1º ar é o principal), desliga do último para o primeiro
        for eid in [e for e in disponiveis if e not in ligados][: max(0, quero - len(ligados))]:
            if self._pode_ligar(eid):
                await self._ligar(eid, self.hvac_alvo, alvo)
        for eid in list(reversed(ligados))[: max(0, len(ligados) - quero)]:
            await self._desligar(eid)
        # quem continua ligado fica no modo e no alvo certos
        for eid in self._ligados():
            st = self.hass.states.get(eid)
            t = st.attributes.get(ATTR_TEMPERATURE)
            if st.state != self.hvac_alvo:
                await self._ligar(eid, self.hvac_alvo, alvo)
            elif t is None or abs(float(t) - alvo) > 0.01:
                await self._setpoint(eid, self.hvac_alvo, alvo)

        if quero == 0:
            self.status = "conforto_ok"
        else:
            self.status = "resfriando" if self.sinal > 0 else "aquecendo"

    @callback
    def _publicar(self) -> None:
        async_dispatcher_send(self.hass, SINAL_CLIMA.format(self.id))

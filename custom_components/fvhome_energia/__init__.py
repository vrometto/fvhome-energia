"""FV Home Energia: relatório mensal ao portal FV Home e, em entrada separada, a climatização automática."""
from __future__ import annotations

import logging
import zlib
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_time_change, async_track_time_interval
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.typing import ConfigType

from .coletor import ErroEnvio, enviar
from .const import (
    CONF_AMBIENTES_CLIMA, CONF_ENVIO_AUTOMATICO, CONF_STATUS_ONLINE, CONF_TIPO, DOMAIN, SERVICO_ENVIAR,
    SINAL_ENVIO, TIPO_CLIMA,
)
from .status import INTERVALO_STATUS, avisar_online

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.SENSOR, Platform.BUTTON]
PLATFORMS_CLIMA = [Platform.SWITCH, Platform.SENSOR, Platform.BUTTON, Platform.NUMBER, Platform.SELECT, Platform.TIME]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


@dataclass
class DadosFV:
    ultimo: dict[str, Any] = field(default_factory=dict)


type FVConfigEntry = ConfigEntry[DadosFV]


async def executar(hass: HomeAssistant, entry: FVConfigEntry, mes: str | None = None,
                   parcial: bool = False, tentativas: int = 3) -> dict[str, Any]:
    """Monta, envia e guarda o resultado (mostrado no sensor 'Último envio')."""
    try:
        res = await enviar(hass, entry, mes, parcial, tentativas)
    except ErroEnvio as err:
        res = {"ok": False, "erro": str(err), "mes": mes, "portal_status": None}
    except Exception as err:  # noqa: BLE001 - registrar qualquer falha no sensor
        _LOGGER.exception("FV Home: erro ao montar o relatório")
        res = {"ok": False, "erro": f"{type(err).__name__}: {err}", "mes": mes, "portal_status": None}
    entry.runtime_data.ultimo = res
    async_dispatcher_send(hass, SINAL_ENVIO.format(entry.entry_id))
    if not res.get("ok"):
        from homeassistant.components import persistent_notification
        persistent_notification.async_create(
            hass, f"Mês {res.get('mes')}: {res.get('erro') or res.get('portal_resposta')}",
            title="FV Home · falha ao enviar o relatório de energia", notification_id=f"{DOMAIN}_falha")
    return res


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    async def servico(call: ServiceCall) -> ServiceResponse:
        entradas = [e for e in hass.config_entries.async_loaded_entries(DOMAIN) if not _e_clima(e)]
        if not entradas:
            raise ServiceValidationError("A integração FV Home Energia não está configurada.")
        mes = call.data.get("mes") or None
        res = {}
        for e in entradas:
            res[e.title] = await executar(hass, e, mes, call.data.get("parcial", False), tentativas=1)
        return res if len(res) > 1 else next(iter(res.values()))

    hass.services.async_register(
        DOMAIN, SERVICO_ENVIAR, servico,
        schema=vol.Schema({vol.Optional("mes"): vol.Any(None, "", cv.matches_regex(r"^\d{4}-(0[1-9]|1[0-2])$")),
                           vol.Optional("parcial", default=False): cv.boolean}),
        supports_response=SupportsResponse.OPTIONAL,
    )
    return True


def _e_clima(entry: ConfigEntry) -> bool:
    return entry.data.get(CONF_TIPO) == TIPO_CLIMA


async def _setup_clima(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Climatização: sem token e sem portal — só controla os ares localmente."""
    from .clima import ControladorAmbiente, DadosClima

    dados = DadosClima(hass=hass, entry=entry, sensor_sobra=entry.options.get("sensor_sobra"))
    for amb in entry.options.get(CONF_AMBIENTES_CLIMA, []) or []:
        dados.controladores[amb["id"]] = ControladorAmbiente(hass, entry.entry_id, amb, dados)
    entry.runtime_data = dados

    # ambiente removido nas opções: apaga o dispositivo dele (e as entidades junto)
    from homeassistant.helpers import device_registry as dr
    dev_reg = dr.async_get(hass)
    validos = {(DOMAIN, f"{entry.entry_id}_{i}") for i in dados.controladores} | {(DOMAIN, entry.entry_id)}
    for dev in dr.async_entries_for_config_entry(dev_reg, entry.entry_id):
        if not dev.identifiers & validos:
            dev_reg.async_update_device(dev.id, remove_config_entry_id=entry.entry_id)

    # 0.4.2: "Modo do ar" (select) virou chave e a "Temperatura alvo" (number) saiu — apaga as antigas
    from homeassistant.helpers import entity_registry as er
    ent_reg = er.async_get(hass)
    for ent in er.async_entries_for_config_entry(ent_reg, entry.entry_id):
        if ent.unique_id.endswith(("_modo_clima", "_alvo_clima")):
            ent_reg.async_remove(ent.entity_id)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS_CLIMA)

    @callback
    def _iniciar(_hass: HomeAssistant) -> None:
        for c in dados.controladores.values():
            c.iniciar()

    entry.async_on_unload(async_at_started(hass, _iniciar))

    @callback
    def _parar() -> None:
        for c in dados.controladores.values():
            c.parar()

    entry.async_on_unload(_parar)
    entry.async_on_unload(entry.add_update_listener(_recarregar))
    return True


async def async_setup_entry(hass: HomeAssistant, entry: FVConfigEntry) -> bool:
    if _e_clima(entry):
        return await _setup_clima(hass, entry)
    entry.runtime_data = DadosFV()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # envio automático no dia 1, às 6h e um minuto fixo por instalação (espalha a carga no portal)
    minuto = zlib.crc32(entry.entry_id.encode()) % 60

    @callback
    def _agendado(agora: datetime) -> None:
        if agora.day == 1 and entry.options.get(CONF_ENVIO_AUTOMATICO, True):
            hass.async_create_background_task(executar(hass, entry), f"{DOMAIN}_envio_mensal")

    entry.async_on_unload(async_track_time_change(hass, _agendado, hour=6, minute=minuto, second=0))

    # "casa online": avisa o portal a cada 5 min (o painel marca offline após 15 min sem aviso)
    if entry.options.get(CONF_STATUS_ONLINE, True):
        async def _status(_agora: datetime | None = None) -> None:
            await avisar_online(hass, entry)

        @callback
        def _ao_iniciar(_hass: HomeAssistant) -> None:
            # 1 min depois de ligar: dá tempo dos sensores saírem de "desconhecido"
            entry.async_on_unload(async_call_later(hass, 60, _status))

        entry.async_on_unload(async_at_started(hass, _ao_iniciar))
        entry.async_on_unload(async_track_time_interval(hass, _status, INTERVALO_STATUS, name=f"{DOMAIN}_status"))
    entry.async_on_unload(entry.add_update_listener(_recarregar))
    return True


async def _recarregar(hass: HomeAssistant, entry: FVConfigEntry) -> None:
    dados = getattr(entry, "runtime_data", None)
    if getattr(dados, "salvando", False):
        dados.salvando = False   # ajuste feito na página do dispositivo: já está valendo, não recarrega
        return
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: FVConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS_CLIMA if _e_clima(entry) else PLATFORMS)

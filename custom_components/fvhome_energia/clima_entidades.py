"""Entidades da climatização: chaves (conforto, eficiência, geral), status (sensor) e retomar (botão)."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.components.switch import SwitchEntity
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.restore_state import RestoreEntity

from .clima import ControladorAmbiente, DadosClima, device_ambiente, device_geral
from .const import SINAL_CLIMA

STATUS = ["desligado", "conforto_ok", "resfriando", "aquecendo", "pausado_manual", "sem_temperatura",
          "aberta_aguardando", "aberta", "aguardando_religar", "eficiencia_ok", "corrigido", "fora_horario", "sem_presenca", "geral_desligado", "erro"]


class _Base(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, ctl: ControladorAmbiente, chave: str) -> None:
        self.ctl = ctl
        self._attr_translation_key = chave
        self._attr_unique_id = f"{ctl.entry_id}_{ctl.id}_{chave}"
        self._attr_device_info = device_ambiente(ctl.entry_id, {"id": ctl.id, "nome": ctl.nome})

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, SINAL_CLIMA.format(self.ctl.id),
                                                      self.async_write_ha_state))


class ConfortoClima(_Base, SwitchEntity, RestoreEntity):
    _attr_icon = "mdi:air-conditioner"

    def __init__(self, ctl: ControladorAmbiente) -> None:
        super().__init__(ctl, "conforto_clima")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        ultimo = await self.async_get_last_state()
        if ultimo and ultimo.state in ("on", "off"):
            self.ctl.modo = "conforto" if ultimo.state == "on" else "desligado"

    @property
    def is_on(self) -> bool:
        return self.ctl.modo == "conforto"

    async def async_turn_on(self, **kwargs) -> None:
        await self.ctl.definir_modo("conforto")
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs) -> None:
        await self.ctl.definir_modo("desligado")
        self.async_write_ha_state()


class EficienciaClima(_Base, SwitchEntity, RestoreEntity):
    _attr_icon = "mdi:leaf"

    def __init__(self, ctl: ControladorAmbiente) -> None:
        super().__init__(ctl, "eficiencia_clima")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        ultimo = await self.async_get_last_state()
        if ultimo and ultimo.state in ("on", "off"):
            self.ctl.eficiencia = ultimo.state == "on"

    @property
    def is_on(self) -> bool:
        return self.ctl.eficiencia

    async def async_turn_on(self, **kwargs) -> None:
        await self.ctl.definir_eficiencia(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs) -> None:
        await self.ctl.definir_eficiencia(False)
        self.async_write_ha_state()


class GeralClima(SwitchEntity, RestoreEntity):
    """Chave geral: desligada, nenhum ambiente é controlado (cada um volta como estava ao religar)."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "geral_clima"
    _attr_icon = "mdi:home-thermometer-outline"

    def __init__(self, entry_id: str, dados: DadosClima) -> None:
        self.dados = dados
        self._attr_unique_id = f"{entry_id}_geral_clima"
        self._attr_device_info = device_geral(entry_id)

    async def async_added_to_hass(self) -> None:
        ultimo = await self.async_get_last_state()
        if ultimo and ultimo.state in ("on", "off"):
            self.dados.geral = ultimo.state == "on"

    @property
    def is_on(self) -> bool:
        return self.dados.geral

    async def async_turn_on(self, **kwargs) -> None:
        await self.dados.definir_geral(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs) -> None:
        await self.dados.definir_geral(False)
        self.async_write_ha_state()


class StatusClima(_Base, SensorEntity):
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STATUS
    _attr_icon = "mdi:home-thermometer"

    def __init__(self, ctl: ControladorAmbiente) -> None:
        super().__init__(ctl, "status_clima")

    @property
    def native_value(self) -> str:
        return self.ctl.status

    @property
    def extra_state_attributes(self) -> dict:
        return {k: v for k, v in self.ctl.detalhe.items() if v not in (None, [])}


class RetomarClima(_Base, ButtonEntity):
    _attr_icon = "mdi:play-circle-outline"

    def __init__(self, ctl: ControladorAmbiente) -> None:
        super().__init__(ctl, "retomar_clima")

    async def async_press(self) -> None:
        await self.ctl.retomar()

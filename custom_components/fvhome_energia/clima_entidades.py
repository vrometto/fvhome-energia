"""Entidades da climatização: modo (select), alvo (number), status (sensor) e retomar (botão)."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.components.number import NumberMode, RestoreNumber
from homeassistant.components.select import SelectEntity
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.components.switch import SwitchEntity
from homeassistant.const import UnitOfTemperature
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.restore_state import RestoreEntity

from .clima import ControladorAmbiente, device_ambiente
from .const import MODOS_CLIMA, SINAL_CLIMA

STATUS = ["desligado", "conforto_ok", "resfriando", "aquecendo", "pausado_manual", "sem_temperatura",
          "aberta_aguardando", "aberta", "aguardando_religar", "eficiencia_ok", "corrigido", "fora_horario", "sem_presenca", "erro"]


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


class ModoClima(_Base, SelectEntity, RestoreEntity):
    _attr_options = MODOS_CLIMA
    _attr_icon = "mdi:air-conditioner"

    def __init__(self, ctl: ControladorAmbiente) -> None:
        super().__init__(ctl, "modo_clima")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        ultimo = await self.async_get_last_state()
        if ultimo and ultimo.state in MODOS_CLIMA:
            self.ctl.modo = ultimo.state
        elif ultimo and ultimo.state == "eficiencia":   # 0.4.0 tinha eficiência como modo
            self.ctl.modo = "desligado"
            self.ctl.eficiencia = True

    @property
    def current_option(self) -> str:
        return self.ctl.modo

    async def async_select_option(self, option: str) -> None:
        await self.ctl.definir_modo(option)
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


class AlvoClima(_Base, RestoreNumber):
    _attr_native_min_value = 16
    _attr_native_max_value = 30
    _attr_native_step = 0.5
    _attr_mode = NumberMode.BOX
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_icon = "mdi:thermometer-auto"

    def __init__(self, ctl: ControladorAmbiente) -> None:
        super().__init__(ctl, "alvo_clima")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        ultimo = await self.async_get_last_number_data()
        if ultimo and ultimo.native_value is not None:
            self.ctl.alvo = float(ultimo.native_value)

    @property
    def native_value(self) -> float:
        return self.ctl.alvo

    async def async_set_native_value(self, value: float) -> None:
        await self.ctl.definir_alvo(value)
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

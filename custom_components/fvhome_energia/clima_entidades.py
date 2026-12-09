"""Entidades da climatização: controles, sensores e a seção Configuração de cada cômodo (tudo no dispositivo)."""
from __future__ import annotations

from datetime import datetime, time

from homeassistant.components.button import ButtonEntity
from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.components.select import SelectEntity
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.components.switch import SwitchEntity
from homeassistant.components.time import TimeEntity
from homeassistant.const import EntityCategory, UnitOfPower, UnitOfTemperature, UnitOfTime
from homeassistant.util import dt as dt_util
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.restore_state import RestoreEntity

from .clima import ControladorAmbiente, DadosClima, device_ambiente, device_geral
from .const import SINAL_CLIMA

STATUS = ["desligado", "conforto_ok", "resfriando", "aquecendo", "pausado_manual", "sem_temperatura",
          "aberta_aguardando", "aberta", "aguardando_religar", "eficiencia_ok", "corrigido", "fora_horario", "sem_presenca", "geral_desligado", "manual", "erro"]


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


class StatusClima(_Base, SensorEntity, RestoreEntity):
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STATUS
    _attr_icon = "mdi:home-thermometer"

    def __init__(self, ctl: ControladorAmbiente) -> None:
        super().__init__(ctl, "status_clima")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        # pausa por ajuste manual sobrevive a reinício/recarga
        ultimo = await self.async_get_last_state()
        pausa = dt_util.parse_datetime(str(ultimo.attributes.get("pausa_ate"))) if ultimo else None
        if pausa and pausa > dt_util.utcnow() and self.ctl.pausa_ate is None:
            self.ctl.pausa_ate = pausa
        if ultimo and ultimo.attributes.get("ultimo_ajuste_manual") and self.ctl.ultimo_manual is None:
            self.ctl.ultimo_manual = str(ultimo.attributes["ultimo_ajuste_manual"])
        # quem o Conforto tinha ligado continua sendo dele depois de reiniciar
        if ultimo and isinstance(ultimo.attributes.get("ligados_pelo_conforto"), list):
            self.ctl.do_conforto.update(e for e in ultimo.attributes["ligados_pelo_conforto"] if e in self.ctl.ares)

    @property
    def native_value(self) -> str:
        return self.ctl.status

    @property
    def extra_state_attributes(self) -> dict:
        attrs = {k: v for k, v in self.ctl.detalhe.items() if v not in (None, [])}
        attrs["ligados_pelo_conforto"] = sorted(self.ctl.do_conforto)
        if self.ctl.ultimo_manual:
            attrs["ultimo_ajuste_manual"] = self.ctl.ultimo_manual
        return attrs


class RetomarClima(_Base, ButtonEntity):
    _attr_icon = "mdi:play-circle-outline"

    def __init__(self, ctl: ControladorAmbiente) -> None:
        super().__init__(ctl, "retomar_clima")

    async def async_press(self) -> None:
        await self.ctl.retomar()


class TemperaturaClima(_Base, SensorEntity):
    """A temperatura que o cômodo está usando (sensor do cômodo ou a do próprio ar)."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_suggested_display_precision = 1

    def __init__(self, ctl: ControladorAmbiente) -> None:
        super().__init__(ctl, "temperatura_clima")

    @property
    def native_value(self) -> float | None:
        return self.ctl.temperatura

    @property
    def extra_state_attributes(self) -> dict:
        return {"origem": self.ctl.sensor_temp or (self.ctl.ares[0] if self.ctl.ares else None)}


# ------------------------------------------------------------ Configuração
# (chave, mínimo, máximo, passo, unidade)
NUMEROS = [
    ("frio_liga", 16, 35, 0.5, "°C"),
    ("frio_desliga", 16, 35, 0.5, "°C"),
    ("ar_frio", 16, 30, 0.5, "°C"),
    ("quente_liga", 5, 30, 0.5, "°C"),
    ("quente_desliga", 5, 30, 0.5, "°C"),
    ("ar_quente", 16, 30, 0.5, "°C"),
    ("limite_frio", 16, 30, 0.5, "°C"),
    ("limite_quente", 16, 30, 0.5, "°C"),
    ("mod_frio_chegou", 16, 35, 0.1, "°C"),
    ("mod_frio_chegou_ar", 16, 30, 0.5, "°C"),
    ("mod_frio_subiu", 16, 35, 0.1, "°C"),
    ("mod_frio_subiu_ar", 16, 30, 0.5, "°C"),
    ("mod_quente_chegou", 5, 30, 0.1, "°C"),
    ("mod_quente_chegou_ar", 16, 30, 0.5, "°C"),
    ("mod_quente_caiu", 5, 30, 0.1, "°C"),
    ("mod_quente_caiu_ar", 16, 30, 0.5, "°C"),
    ("solar_sobra_min", 100, 20000, 50, "W"),
    ("solar_sobra_sair", 0, 20000, 50, "W"),
    ("solar_tempo", 1, 120, 1, "min"),
    ("solar_ajuste", 0.5, 5, 0.5, "°C"),
    ("tempo_aberta", 0, 60, 1, "min"),
    ("pausa_manual", 0, 480, 5, "min"),
    ("tempo_sem_presenca", 0, 480, 5, "min"),
]
ICONES = {"frio_liga": "mdi:snowflake-alert", "frio_desliga": "mdi:snowflake-off", "ar_frio": "mdi:snowflake-thermometer",
          "quente_liga": "mdi:fire-alert", "quente_desliga": "mdi:fire-off", "ar_quente": "mdi:sun-thermometer",
          "limite_frio": "mdi:leaf", "limite_quente": "mdi:leaf", "tempo_aberta": "mdi:window-open-variant",
          "pausa_manual": "mdi:hand-back-right",
          "solar_sobra_min": "mdi:solar-power-variant", "solar_sobra_sair": "mdi:solar-power-variant-outline",
          "solar_tempo": "mdi:timer-sand", "solar_ajuste": "mdi:sun-thermometer-outline",
          "mod_frio_chegou": "mdi:snowflake-check", "mod_frio_chegou_ar": "mdi:snowflake-thermometer",
          "mod_frio_subiu": "mdi:snowflake-alert", "mod_frio_subiu_ar": "mdi:snowflake-thermometer",
          "mod_quente_chegou": "mdi:fire-circle", "mod_quente_chegou_ar": "mdi:sun-thermometer",
          "mod_quente_caiu": "mdi:fire-alert", "mod_quente_caiu_ar": "mdi:sun-thermometer",
          "mod_frio_chegou_vent": "mdi:fan-chevron-down", "mod_frio_subiu_vent": "mdi:fan-chevron-up",
          "mod_quente_chegou_vent": "mdi:fan-chevron-down", "mod_quente_caiu_vent": "mdi:fan-chevron-up", "tempo_sem_presenca": "mdi:home-export-outline"}


class _Config(_Base):
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, ctl: ControladorAmbiente, chave: str) -> None:
        super().__init__(ctl, chave)
        self.chave = chave
        self._attr_icon = ICONES.get(chave)


# temperaturas que vão para o ar: usam o passo e a faixa do próprio aparelho
NO_AR = {"ar_frio", "ar_quente", "limite_frio", "limite_quente",
         "mod_frio_chegou_ar", "mod_frio_subiu_ar", "mod_quente_chegou_ar", "mod_quente_caiu_ar"}


class NumeroClima(_Config, NumberEntity):
    _attr_mode = NumberMode.BOX

    @property
    def native_step(self) -> float:
        return self.ctl.passo_ar() if self.chave in NO_AR else self._attr_native_step

    @property
    def native_min_value(self) -> float:
        return self.ctl.faixa_ar()[0] if self.chave in NO_AR else self._attr_native_min_value

    @property
    def native_max_value(self) -> float:
        return self.ctl.faixa_ar()[1] if self.chave in NO_AR else self._attr_native_max_value

    def __init__(self, ctl: ControladorAmbiente, chave: str, mn: float, mx: float, passo: float, un: str) -> None:
        super().__init__(ctl, chave)
        self._attr_native_min_value, self._attr_native_max_value, self._attr_native_step = mn, mx, passo
        if un == "°C" and chave == "solar_ajuste":
            self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS   # diferença, não temperatura
        elif un == "°C":
            self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
            self._attr_device_class = NumberDeviceClass.TEMPERATURE
        elif un == "W":
            self._attr_native_unit_of_measurement = UnitOfPower.WATT
            self._attr_device_class = NumberDeviceClass.POWER
        else:
            self._attr_native_unit_of_measurement = UnitOfTime.MINUTES

    @property
    def native_value(self) -> float:
        return float(self.ctl.cfg[self.chave])

    async def async_set_native_value(self, value: float) -> None:
        await self.ctl.definir_cfg(self.chave, value)
        self.async_write_ha_state()


class OperacaoClima(_Config, SelectEntity):
    _attr_options = ["resfriar", "aquecer", "automatico"]

    def __init__(self, ctl: ControladorAmbiente) -> None:
        super().__init__(ctl, "operacao")
        self._attr_icon = "mdi:thermostat-auto"

    @property
    def current_option(self) -> str:
        return self.ctl.cfg["operacao"]

    async def async_select_option(self, option: str) -> None:
        await self.ctl.definir_cfg("operacao", option)
        self.async_write_ha_state()


class HorarioClima(_Config, TimeEntity):
    """Início/fim do funcionamento. Início igual ao fim (padrão 00:00 e 00:00) = o dia todo."""

    def __init__(self, ctl: ControladorAmbiente, chave: str) -> None:
        super().__init__(ctl, chave)
        self._attr_icon = "mdi:clock-start" if chave == "horario_inicio" else "mdi:clock-end"

    @property
    def native_value(self) -> time:
        t = dt_util.parse_time(str(self.ctl.cfg.get(self.chave) or "00:00:00"))
        return t or time(0, 0)

    async def async_set_value(self, value: time) -> None:
        await self.ctl.definir_cfg(self.chave, value.strftime("%H:%M:%S"))
        self.async_write_ha_state()


class DesligarFimHorario(_Config, SwitchEntity):
    def __init__(self, ctl: ControladorAmbiente) -> None:
        super().__init__(ctl, "desligar_fora_horario")
        self._attr_icon = "mdi:power-sleep"

    @property
    def is_on(self) -> bool:
        return bool(self.ctl.cfg.get("desligar_fora_horario", True))

    async def async_turn_on(self, **kwargs) -> None:
        await self.ctl.definir_cfg("desligar_fora_horario", True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs) -> None:
        await self.ctl.definir_cfg("desligar_fora_horario", False)
        self.async_write_ha_state()


VENTILADORES = ["mod_frio_chegou_vent", "mod_frio_subiu_vent", "mod_quente_chegou_vent", "mod_quente_caiu_vent"]
VENT_PADRAO = ["auto", "quiet", "low", "medium", "high"]


class VentiladorClima(_Config, SelectEntity):
    """Ventilador que a eficiência põe no ar; as opções vêm do próprio ar (fan_modes) + 'manter'."""

    def __init__(self, ctl: ControladorAmbiente, chave: str) -> None:
        super().__init__(ctl, chave)

    @property
    def options(self) -> list[str]:
        modos: list[str] = []
        for eid in self.ctl.ares:
            st = self.hass.states.get(eid) if self.hass else None
            for m in (st.attributes.get("fan_modes") if st else None) or []:
                if m not in modos:
                    modos.append(m)
        modos = modos or list(VENT_PADRAO)
        atual = self.ctl.cfg.get(self.chave)
        if atual and atual not in modos and atual != "manter":
            modos.append(atual)
        return ["manter", *modos]

    @property
    def current_option(self) -> str:
        return self.ctl.cfg.get(self.chave) or "manter"

    async def async_select_option(self, option: str) -> None:
        await self.ctl.definir_cfg(self.chave, option)
        self.async_write_ha_state()


class SoComPresenca(_Config, SwitchEntity):
    """Ligado (padrão): o Conforto só liga com alguém em casa. Desligado: funciona com a casa vazia."""

    def __init__(self, ctl: ControladorAmbiente) -> None:
        super().__init__(ctl, "so_com_presenca")
        self._attr_icon = "mdi:home-account"

    @property
    def is_on(self) -> bool:
        return bool(self.ctl.cfg.get("so_com_presenca", True))

    async def async_turn_on(self, **kwargs) -> None:
        await self.ctl.definir_cfg("so_com_presenca", True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs) -> None:
        await self.ctl.definir_cfg("so_com_presenca", False)
        self.async_write_ha_state()


class SolarAtivo(_Config, SwitchEntity):
    """Aproveitamento solar neste cômodo (desligado por padrão)."""

    def __init__(self, ctl: ControladorAmbiente) -> None:
        super().__init__(ctl, "solar_ativo")
        self._attr_icon = "mdi:solar-power"

    @property
    def is_on(self) -> bool:
        return bool(self.ctl.cfg.get("solar_ativo"))

    async def async_turn_on(self, **kwargs) -> None:
        await self.ctl.definir_cfg("solar_ativo", True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs) -> None:
        await self.ctl.definir_cfg("solar_ativo", False)
        self.async_write_ha_state()


class SolarSituacao(_Base, SensorEntity):
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["desligado", "aguardando", "aproveitando", "sem_sensor"]
    _attr_icon = "mdi:white-balance-sunny"

    def __init__(self, ctl: ControladorAmbiente) -> None:
        super().__init__(ctl, "solar_situacao")

    @property
    def native_value(self) -> str:
        if self.ctl.cfg.get("solar_ativo") and not getattr(self.ctl.dados, "sensor_sobra", None):
            return "sem_sensor"
        return self.ctl.solar

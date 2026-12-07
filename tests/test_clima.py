"""Climatização: fluxo sem token, conforto, ajuste manual, janela aberta e eficiência."""
from homeassistant import config_entries
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.data_entry_flow import FlowResultType

from custom_components.fvhome_energia import clima as clima_mod
from custom_components.fvhome_energia.const import DOMAIN

AR1, AR2 = "climate.sala_ar_1", "climate.sala_ar_2"
TEMP, JANELA = "sensor.sala_temperatura", "binary_sensor.sala_janela"


def _ar(hass, eid, estado="off", temp=24.0, ctx=None):
    hass.states.async_set(eid, estado, {"temperature": temp, "hvac_modes": ["off", "cool", "heat"]}, context=ctx)


def _servicos(hass, chamadas):
    async def hvac(call: ServiceCall):
        for eid in call.data["entity_id"] if isinstance(call.data["entity_id"], list) else [call.data["entity_id"]]:
            chamadas.append(("hvac", eid, call.data["hvac_mode"]))
            st = hass.states.get(eid)
            _ar(hass, eid, call.data["hvac_mode"], st.attributes["temperature"], call.context)

    async def temp(call: ServiceCall):
        for eid in call.data["entity_id"] if isinstance(call.data["entity_id"], list) else [call.data["entity_id"]]:
            chamadas.append(("temp", eid, call.data["temperature"]))
            st = hass.states.get(eid)
            _ar(hass, eid, st.state, call.data["temperature"], call.context)

    hass.services.async_register("climate", "set_hvac_mode", hvac)
    hass.services.async_register("climate", "set_temperature", temp)


async def _montar(hass: HomeAssistant):
    _ar(hass, AR1); _ar(hass, AR2)
    hass.states.async_set(TEMP, "25.0", {"device_class": "temperature", "unit_of_measurement": "°C"})
    hass.states.async_set(JANELA, "off", {"device_class": "window"})
    chamadas = []
    _servicos(hass, chamadas)

    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert r["type"] is FlowResultType.MENU
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {"next_step_id": "clima"})
    assert r["type"] is FlowResultType.FORM
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    entry = r["result"]
    await hass.async_block_till_done()

    r = await hass.config_entries.options.async_init(entry.entry_id)
    assert r["type"] is FlowResultType.MENU and r["step_id"] == "clima_menu"
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "clima_ambiente"})
    r = await hass.config_entries.options.async_configure(r["flow_id"], {
        "nome": "Sala", "ares": [AR1, AR2], "temperatura": TEMP, "aberturas": [JANELA],
        "operacao": "resfriar", "alvo": 24, "histerese": 1, "limite_frio": 23, "limite_quente": 25,
        "tempo_aberta": 0, "pausa_manual": 60})
    assert r["step_id"] == "clima_menu"
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "clima_salvar"})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    return entry, chamadas


async def _avaliar(hass, entry):
    for c in entry.runtime_data.controladores.values():
        await c.avaliar()
    await hass.async_block_till_done()


async def test_fluxo_e_entidades(hass: HomeAssistant):
    entry, _ = await _montar(hass)
    assert "token" not in entry.data
    assert hass.states.get("select.clima_sala_modo_do_ar").state == "desligado"
    assert float(hass.states.get("number.clima_sala_temperatura_alvo").state) == 24
    assert hass.states.get("sensor.clima_sala_status_do_clima").state == "desligado"
    assert hass.states.get("button.clima_sala_retomar_automatico")
    assert hass.states.get("switch.clima_sala_ajuste_automatico_eficiencia").state == "off"
    assert hass.states.get("select.clima_sala_modo_do_ar").attributes["options"] == ["desligado", "conforto"]


async def test_conforto(hass: HomeAssistant, monkeypatch):
    monkeypatch.setattr(clima_mod, "RELIGAR_MIN", clima_mod.timedelta(0))
    entry, ch = await _montar(hass)
    await hass.services.async_call("select", "select_option",
                                   {"entity_id": "select.clima_sala_modo_do_ar", "option": "conforto"}, blocking=True)
    # 25 °C, alvo 24, folga 1 → liga só o principal
    await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "cool" and hass.states.get(AR2).state == "off"
    assert hass.states.get("sensor.clima_sala_status_do_clima").state == "resfriando"
    # 27 °C → liga os dois
    hass.states.async_set(TEMP, "27"); await _avaliar(hass, entry)
    assert hass.states.get(AR2).state == "cool"
    # 23.8 °C (abaixo do alvo) → fica só o principal
    hass.states.async_set(TEMP, "23.8"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "cool" and hass.states.get(AR2).state == "off"
    # 22.9 °C → desliga tudo
    hass.states.async_set(TEMP, "22.9"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "off"
    assert hass.states.get("sensor.clima_sala_status_do_clima").state == "conforto_ok"
    # nossos próprios comandos não pausaram
    assert entry.runtime_data.controladores[next(iter(entry.runtime_data.controladores))].pausa_ate is None

    # ajuste no controle remoto → pausa
    hass.states.async_set(TEMP, "26"); _ar(hass, AR1, "cool", 18); await hass.async_block_till_done()
    await _avaliar(hass, entry)
    assert hass.states.get("sensor.clima_sala_status_do_clima").state == "pausado_manual"
    assert hass.states.get(AR1).attributes["temperature"] == 18, ch[-4:]
    # retomar → volta a 24
    await hass.services.async_call("button", "press", {"entity_id": "button.clima_sala_retomar_automatico"}, blocking=True)
    await _avaliar(hass, entry)
    assert hass.states.get(AR1).attributes["temperature"] == 24


async def test_janela_e_eficiencia(hass: HomeAssistant, monkeypatch):
    monkeypatch.setattr(clima_mod, "RELIGAR_MIN", clima_mod.timedelta(0))
    entry, ch = await _montar(hass)
    await hass.services.async_call("switch", "turn_on",
                                   {"entity_id": "switch.clima_sala_ajuste_automatico_eficiencia"}, blocking=True)
    assert hass.states.get("select.clima_sala_modo_do_ar").state == "desligado"
    # morador liga em 17 °C → corrige para 23
    _ar(hass, AR1, "cool", 17); await hass.async_block_till_done(); await _avaliar(hass, entry)
    assert hass.states.get(AR1).attributes["temperature"] == 23
    assert hass.states.get("sensor.clima_sala_status_do_clima").state == "corrigido"
    # abre a janela → desliga
    hass.states.async_set(JANELA, "on", {"device_class": "window"}); await hass.async_block_till_done()
    await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "off"
    assert hass.states.get("sensor.clima_sala_status_do_clima").state == "aberta"
    # fecha → devolve como estava
    hass.states.async_set(JANELA, "off", {"device_class": "window"}); await hass.async_block_till_done()
    await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "cool" and hass.states.get(AR1).attributes["temperature"] == 23


async def test_desligado_nao_mexe(hass: HomeAssistant):
    entry, ch = await _montar(hass)
    hass.states.async_set(TEMP, "30"); hass.states.async_set(JANELA, "on", {"device_class": "window"})
    _ar(hass, AR1, "cool", 17)
    await _avaliar(hass, entry)
    assert ch == []


async def test_editar_remover_e_relatorio(hass: HomeAssistant):
    entry, _ = await _montar(hass)
    r = await hass.config_entries.options.async_init(entry.entry_id)
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "clima_escolher"})
    amb_id = entry.options["ambientes_clima"][0]["id"]
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"ambiente": amb_id})
    assert r["step_id"] == "clima_ambiente"
    r = await hass.config_entries.options.async_configure(r["flow_id"], {
        "nome": "Sala de estar", "ares": [AR1], "temperatura": TEMP, "operacao": "resfriar", "alvo": 23,
        "histerese": 1, "limite_frio": 22, "limite_quente": 25, "tempo_aberta": 2, "pausa_manual": 30})
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "clima_salvar"})
    await hass.async_block_till_done()
    a = entry.options["ambientes_clima"]
    assert len(a) == 1 and a[0]["id"] == amb_id and a[0]["nome"] == "Sala de estar" and a[0]["ares"] == [AR1]
    assert hass.states.get("select.clima_sala_modo_do_ar")  # entity_id mantido (mesmo unique_id)

    r = await hass.config_entries.options.async_init(entry.entry_id)
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "clima_remover"})
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"remover": [amb_id]})
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "clima_salvar"})
    await hass.async_block_till_done()
    assert hass.states.get("select.clima_sala_modo_do_ar") is None

    # segunda climatização não é permitida; relatório continua pedindo token
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    r2 = await hass.config_entries.flow.async_configure(r["flow_id"], {"next_step_id": "clima"})
    assert r2["type"] is FlowResultType.ABORT
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {"next_step_id": "relatorio"})
    assert r["type"] is FlowResultType.FORM and "token" in r["data_schema"].schema



async def test_conforto_com_eficiencia(hass: HomeAssistant, monkeypatch):
    monkeypatch.setattr(clima_mod, "RELIGAR_MIN", clima_mod.timedelta(0))
    entry, ch = await _montar(hass)
    await hass.services.async_call("select", "select_option",
                                   {"entity_id": "select.clima_sala_modo_do_ar", "option": "conforto"}, blocking=True)
    await hass.services.async_call("switch", "turn_on",
                                   {"entity_id": "switch.clima_sala_ajuste_automatico_eficiencia"}, blocking=True)
    # alvo 21 pedido no dashboard, mas a eficiência segura em 23 (limite_frio)
    await hass.services.async_call("number", "set_value",
                                   {"entity_id": "number.clima_sala_temperatura_alvo", "value": 21}, blocking=True)
    hass.states.async_set(TEMP, "24.5"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "cool" and hass.states.get(AR1).attributes["temperature"] == 23
    # alguém põe 17 no controle: conforto pausa, mas a eficiência corrige mesmo assim
    _ar(hass, AR1, "cool", 17); await hass.async_block_till_done(); await _avaliar(hass, entry)
    assert hass.states.get("sensor.clima_sala_status_do_clima").state == "pausado_manual"
    assert hass.states.get(AR1).attributes["temperature"] == 23
    # desligando a eficiência, o alvo volta a ser 21
    await hass.services.async_call("switch", "turn_off",
                                   {"entity_id": "switch.clima_sala_ajuste_automatico_eficiencia"}, blocking=True)
    await hass.services.async_call("button", "press", {"entity_id": "button.clima_sala_retomar_automatico"}, blocking=True)
    await _avaliar(hass, entry)
    assert hass.states.get(AR1).attributes["temperature"] == 21

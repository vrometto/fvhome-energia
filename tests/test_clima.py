"""Climatização: fluxo sem token, conforto, ajuste manual, janela, eficiência, horário, presença e chave geral."""
from homeassistant import config_entries
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.data_entry_flow import FlowResultType

from custom_components.fvhome_energia import clima as clima_mod
from custom_components.fvhome_energia.const import DOMAIN, normalizar_ambiente

AR1, AR2 = "climate.sala_ar_1", "climate.sala_ar_2"
TEMP, JANELA = "sensor.sala_temperatura", "binary_sensor.sala_janela"
CONFORTO = "switch.clima_sala_conforto_automatico"
EFICIENCIA = "switch.clima_sala_eficiencia"
GERAL = "switch.fv_home_climatizacao_climatizacao_da_casa"
STATUS = "sensor.clima_sala_status_do_clima"

AMBIENTE = {"nome": "Sala", "ares": [AR1, AR2], "temperatura": TEMP, "aberturas": [JANELA],
            "operacao": "resfriar", "frio_liga": 26, "frio_desliga": 24, "ar_frio": 23,
            "quente_liga": 15, "quente_desliga": 20, "ar_quente": 26, "limite_frio": 23, "limite_quente": 26,
            "tempo_aberta": 0, "pausa_manual": 60, "desligar_fora_horario": True, "tempo_sem_presenca": 30}


def _ar(hass, eid, estado="off", temp=24.0, ctx=None, fan=None):
    velho = hass.states.get(eid)
    fan = fan or (velho.attributes.get("fan_mode") if velho else None) or "auto"
    extra = {k: v for k, v in (velho.attributes.items() if velho else []) if k in ("target_temp_step", "min_temp", "max_temp")}
    hass.states.async_set(eid, estado, {"temperature": temp, "hvac_modes": ["off", "cool", "heat"], "fan_mode": fan,
                                        "fan_modes": ["quiet", "low", "med", "high", "auto"], **extra}, context=ctx)


def _servicos(hass, chamadas):
    def ids(call):
        e = call.data["entity_id"]
        return e if isinstance(e, list) else [e]

    async def hvac(call: ServiceCall):
        for eid in ids(call):
            chamadas.append(("hvac", eid, call.data["hvac_mode"]))
            _ar(hass, eid, call.data["hvac_mode"], hass.states.get(eid).attributes["temperature"], call.context)

    async def temp(call: ServiceCall):
        for eid in ids(call):
            chamadas.append(("temp", eid, call.data["temperature"]))
            _ar(hass, eid, hass.states.get(eid).state, call.data["temperature"], call.context)

    async def fan(call: ServiceCall):
        for eid in ids(call):
            chamadas.append(("fan", eid, call.data["fan_mode"]))
            st = hass.states.get(eid)
            _ar(hass, eid, st.state, st.attributes["temperature"], call.context, call.data["fan_mode"])

    hass.services.async_register("climate", "set_fan_mode", fan)
    hass.services.async_register("climate", "set_hvac_mode", hvac)
    hass.services.async_register("climate", "set_temperature", temp)


async def _montar(hass: HomeAssistant, **extra):
    _ar(hass, AR1); _ar(hass, AR2)
    hass.states.async_set(TEMP, "25.0", {"device_class": "temperature", "unit_of_measurement": "°C"})
    hass.states.async_set(JANELA, "off", {"device_class": "window"})
    chamadas = []
    _servicos(hass, chamadas)

    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert r["type"] is FlowResultType.MENU
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {"next_step_id": "clima"})
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {"ares": []})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    entry = r["result"]
    await hass.async_block_till_done()

    r = await hass.config_entries.options.async_init(entry.entry_id)
    assert r["type"] is FlowResultType.MENU and r["step_id"] == "clima_menu"
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "clima_ambiente"})
    r = await hass.config_entries.options.async_configure(r["flow_id"], {**AMBIENTE, **extra})
    assert r["step_id"] == "clima_menu", r.get("errors")
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "clima_salvar"})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    return entry, chamadas


async def _avaliar(hass, entry):
    for c in entry.runtime_data.controladores.values():
        await c.avaliar()
    await hass.async_block_till_done()


async def _ligar(hass, eid, ligar=True):
    await hass.services.async_call("switch", "turn_on" if ligar else "turn_off", {"entity_id": eid}, blocking=True)


async def test_fluxo_e_entidades(hass: HomeAssistant):
    entry, _ = await _montar(hass)
    assert "token" not in entry.data
    assert hass.states.get(CONFORTO).state == "off"
    assert hass.states.get(EFICIENCIA).state == "off"
    assert hass.states.get(GERAL).state == "on"
    assert hass.states.get(STATUS).state == "desligado"
    assert hass.states.get("button.clima_sala_retomar_automatico")
    # seção Configuração no próprio dispositivo
    assert float(hass.states.get("number.clima_sala_conforto_frio_liga_acima_de").state) == 26
    assert hass.states.get("select.clima_sala_conforto_operacao").state == "resfriar"
    assert hass.states.get("time.clima_sala_conforto_funciona_a_partir_de").state == "00:00:00"
    assert hass.states.get("switch.clima_sala_conforto_desligar_no_fim_do_horario").state == "on"
    assert float(hass.states.get("sensor.clima_sala_temperatura_do_comodo").state) == 25


async def test_conforto(hass: HomeAssistant, monkeypatch):
    monkeypatch.setattr(clima_mod, "RELIGAR_MIN", clima_mod.timedelta(0))
    entry, ch = await _montar(hass)
    await _ligar(hass, CONFORTO)
    await _avaliar(hass, entry)                                   # 25 °C: abaixo de 26, nada
    assert hass.states.get(AR1).state == "off"
    hass.states.async_set(TEMP, "26.2"); await _avaliar(hass, entry)   # passou de 26: liga o principal em 23
    assert hass.states.get(AR1).state == "cool" and hass.states.get(AR1).attributes["temperature"] == 23
    assert hass.states.get(AR2).state == "off"
    assert hass.states.get(STATUS).state == "resfriando"
    hass.states.async_set(TEMP, "27.6"); await _avaliar(hass, entry)   # 1,5 acima: liga os dois
    assert hass.states.get(AR2).state == "cool"
    hass.states.async_set(TEMP, "24.8"); await _avaliar(hass, entry)   # perto de desligar: só o principal
    assert hass.states.get(AR1).state == "cool" and hass.states.get(AR2).state == "off"
    hass.states.async_set(TEMP, "24"); await _avaliar(hass, entry)     # chegou a 24: desliga
    assert hass.states.get(AR1).state == "off"
    assert hass.states.get(STATUS).state == "conforto_ok"
    ctl = next(iter(entry.runtime_data.controladores.values()))
    assert ctl.pausa_ate is None                                  # nossos comandos não pausam

    # ligaram na mão → respeita (não mexe, não desliga mesmo com a sala fria)
    hass.states.async_set(TEMP, "26.5"); _ar(hass, AR1, "cool", 18); await hass.async_block_till_done()
    await _avaliar(hass, entry)
    assert hass.states.get(STATUS).state == "manual"
    assert hass.states.get(AR1).attributes["temperature"] == 18
    hass.states.async_set(TEMP, "22"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "cool"
    # retomar → o conforto assume: com a sala a 22, desliga
    await hass.services.async_call("button", "press", {"entity_id": "button.clima_sala_retomar_automatico"}, blocking=True)
    await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "off"
    # conforto ligou e alguém desligou na mão → espera antes de religar
    hass.states.async_set(TEMP, "26.5"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "cool"
    _ar(hass, AR1, "off", 23); await hass.async_block_till_done(); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "off" and hass.states.get(STATUS).state == "pausado_manual"
    await hass.services.async_call("button", "press", {"entity_id": "button.clima_sala_retomar_automatico"}, blocking=True)
    await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "cool" and hass.states.get(AR1).attributes["temperature"] == 23


async def test_janela_e_eficiencia(hass: HomeAssistant, monkeypatch):
    monkeypatch.setattr(clima_mod, "RELIGAR_MIN", clima_mod.timedelta(0))
    entry, ch = await _montar(hass)
    await _ligar(hass, EFICIENCIA)
    assert hass.states.get(CONFORTO).state == "off"
    _ar(hass, AR1, "cool", 17); await hass.async_block_till_done(); await _avaliar(hass, entry)
    assert hass.states.get(AR1).attributes["temperature"] == 23
    assert hass.states.get(STATUS).state == "corrigido"
    hass.states.async_set(JANELA, "on", {"device_class": "window"}); await hass.async_block_till_done()
    await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "off" and hass.states.get(STATUS).state == "aberta"
    hass.states.async_set(JANELA, "off", {"device_class": "window"}); await hass.async_block_till_done()
    await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "cool" and hass.states.get(AR1).attributes["temperature"] == 23


async def test_tudo_desligado_nao_mexe(hass: HomeAssistant):
    entry, ch = await _montar(hass)
    hass.states.async_set(TEMP, "30"); hass.states.async_set(JANELA, "on", {"device_class": "window"})
    _ar(hass, AR1, "cool", 17)
    await _avaliar(hass, entry)
    assert ch == []


async def test_chave_geral(hass: HomeAssistant, monkeypatch):
    monkeypatch.setattr(clima_mod, "RELIGAR_MIN", clima_mod.timedelta(0))
    entry, ch = await _montar(hass)
    await _ligar(hass, CONFORTO); await _ligar(hass, EFICIENCIA)
    await _ligar(hass, GERAL, False)
    hass.states.async_set(TEMP, "30")
    await _avaliar(hass, entry)
    assert ch == [] and hass.states.get(STATUS).state == "geral_desligado"
    assert hass.states.get(CONFORTO).state == "on"                # cada ambiente guarda o que estava
    await _ligar(hass, GERAL)
    await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "cool" and hass.states.get(AR2).state == "cool"


async def test_conforto_com_eficiencia(hass: HomeAssistant, monkeypatch):
    monkeypatch.setattr(clima_mod, "RELIGAR_MIN", clima_mod.timedelta(0))
    entry, _ = await _montar(hass, ar_frio=21)                    # pediu 21 no ar…
    await _ligar(hass, CONFORTO); await _ligar(hass, EFICIENCIA)
    hass.states.async_set(TEMP, "26.5"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).attributes["temperature"] == 23   # …a eficiência segura em 23
    _ar(hass, AR1, "cool", 17); await hass.async_block_till_done(); await _avaliar(hass, entry)
    assert hass.states.get(STATUS).state == "manual"
    assert hass.states.get(AR1).attributes["temperature"] == 23   # em uso manual, a eficiência corrige
    await _ligar(hass, EFICIENCIA, False)
    await hass.services.async_call("button", "press", {"entity_id": "button.clima_sala_retomar_automatico"}, blocking=True)
    await _avaliar(hass, entry)
    assert hass.states.get(AR1).attributes["temperature"] == 21


async def test_operacao_automatica(hass: HomeAssistant, monkeypatch):
    """Igual à automação antiga da sala: frio liga 26/desliga 24 (ar 23), quente liga 15/desliga 20 (ar 26)."""
    monkeypatch.setattr(clima_mod, "RELIGAR_MIN", clima_mod.timedelta(0))
    entry, _ = await _montar(hass, operacao="automatico", ares=[AR1])
    await _ligar(hass, CONFORTO)
    hass.states.async_set(TEMP, "22"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "off"
    hass.states.async_set(TEMP, "26.1"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "cool" and hass.states.get(AR1).attributes["temperature"] == 23
    hass.states.async_set(TEMP, "24"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "off"
    hass.states.async_set(TEMP, "14.8"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "heat" and hass.states.get(AR1).attributes["temperature"] == 26
    hass.states.async_set(TEMP, "19"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "heat"                   # ainda não chegou a 20
    hass.states.async_set(TEMP, "20"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "off"


async def test_horario_e_presenca(hass: HomeAssistant, monkeypatch, freezer):
    monkeypatch.setattr(clima_mod, "RELIGAR_MIN", clima_mod.timedelta(0))
    await hass.config.async_set_time_zone("America/Sao_Paulo")
    freezer.move_to("2026-12-07 23:50:00-03:00")
    hass.states.async_set("zone.home", "1")
    entry, _ = await _montar(hass, horario_inicio="09:00:00", horario_fim="00:00:00", presenca="zone.home")
    await _ligar(hass, CONFORTO)
    hass.states.async_set(TEMP, "27"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "cool"
    freezer.move_to("2026-12-08 00:01:00-03:00"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "off" and hass.states.get(STATUS).state == "fora_horario"
    await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "off"
    freezer.move_to("2026-12-08 10:00:00-03:00")
    hass.states.async_set("zone.home", "0"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "off" and hass.states.get(STATUS).state == "sem_presenca"
    hass.states.async_set("zone.home", "1"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "cool"
    hass.states.async_set("zone.home", "0"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "cool"
    freezer.move_to("2026-12-08 10:31:00-03:00"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "off"


async def test_fim_do_horario_respeita_ar_ligado_na_mao(hass: HomeAssistant, monkeypatch, freezer):
    """No fim do horário só sai o que o Conforto ligou; ar ligado na mão continua como o usuário deixou."""
    monkeypatch.setattr(clima_mod, "RELIGAR_MIN", clima_mod.timedelta(0))
    await hass.config.async_set_time_zone("America/Sao_Paulo")
    freezer.move_to("2026-12-17 20:50:00-03:00")
    entry, _ = await _montar(hass, horario_inicio="09:00:00", horario_fim="21:00:00")

    # Conforto desligado, só a Eficiência: ar ligado na mão passa das 21h ligado
    await _ligar(hass, EFICIENCIA)
    hass.states.async_set(TEMP, "25"); _ar(hass, AR1, "cool", 24); await hass.async_block_till_done()
    await _avaliar(hass, entry)
    freezer.move_to("2026-12-17 21:00:10-03:00"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "cool"

    # Conforto ligado: o ar que ele ligou sai no fim do horário; o ligado na mão fica
    _ar(hass, AR1, "off"); await hass.async_block_till_done()
    await _ligar(hass, CONFORTO)
    freezer.move_to("2026-12-18 20:50:00-03:00")
    hass.states.async_set(TEMP, "27"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "cool"                   # ligado pelo Conforto
    _ar(hass, AR2, "cool", 22); await hass.async_block_till_done()   # ligado na mão
    await _avaliar(hass, entry)
    freezer.move_to("2026-12-18 21:00:10-03:00"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "off"
    assert hass.states.get(AR2).state == "cool"

    # desligar o Conforto entrega ao usuário o ar que ele tinha ligado
    freezer.move_to("2026-12-19 19:00:00-03:00")
    _ar(hass, AR2, "off"); await hass.async_block_till_done()       # desligar na mão pausa o Conforto por 60 min
    freezer.move_to("2026-12-19 20:50:00-03:00")
    hass.states.async_set(TEMP, "27"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "cool"
    await _ligar(hass, CONFORTO, False)
    freezer.move_to("2026-12-19 21:00:10-03:00"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "cool"


async def test_validacoes_e_relatorio(hass: HomeAssistant):
    entry, _ = await _montar(hass)
    r = await hass.config_entries.options.async_init(entry.entry_id)
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "clima_ambiente"})
    r = await hass.config_entries.options.async_configure(r["flow_id"], {
        **AMBIENTE, "nome": "Quarto", "ares": ["climate.quarto"], "frio_liga": 24, "frio_desliga": 25})
    assert r["errors"] == {"frio_desliga": "frio_invertido"}
    r = await hass.config_entries.options.async_configure(r["flow_id"], {
        **AMBIENTE, "nome": "Quarto", "ares": ["climate.quarto"], "operacao": "automatico", "quente_desliga": 26.5})
    assert r["errors"] == {"quente_desliga": "faixas_cruzadas"}

    # editar mantém o id; remover apaga o dispositivo
    r = await hass.config_entries.options.async_init(entry.entry_id)
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "clima_escolher"})
    amb_id = entry.options["ambientes_clima"][0]["id"]
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"ambiente": amb_id})
    r = await hass.config_entries.options.async_configure(r["flow_id"], {**AMBIENTE, "nome": "Sala de estar", "ares": [AR1]})
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "clima_salvar"})
    await hass.async_block_till_done()
    a = entry.options["ambientes_clima"]
    assert len(a) == 1 and a[0]["id"] == amb_id and a[0]["nome"] == "Sala de estar"
    assert hass.states.get(CONFORTO)
    r = await hass.config_entries.options.async_init(entry.entry_id)
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "clima_remover"})
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"remover": [amb_id]})
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "clima_salvar"})
    await hass.async_block_till_done()
    assert hass.states.get(CONFORTO) is None and hass.states.get(GERAL)

    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert (await hass.config_entries.flow.async_configure(r["flow_id"], {"next_step_id": "clima"}))["type"] is FlowResultType.ABORT
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {"next_step_id": "relatorio"})
    assert r["type"] is FlowResultType.FORM and "token" in r["data_schema"].schema


def test_migracao_da_041():
    antigo = {"id": "x", "nome": "Sala", "operacao": "automatico", "alvo": 25, "alvo_aquecer": 16, "histerese": 1}
    novo = normalizar_ambiente(antigo)
    assert (novo["frio_liga"], novo["frio_desliga"], novo["ar_frio"]) == (26, 24, 25)
    assert (novo["quente_liga"], novo["quente_desliga"], novo["ar_quente"]) == (15, 17, 16)
    assert "alvo" not in novo and "histerese" not in novo


async def test_atualizacao_apaga_select_e_number(hass: HomeAssistant):
    from homeassistant.helpers import entity_registry as er
    entry, _ = await _montar(hass)
    reg = er.async_get(hass)
    velho1 = reg.async_get_or_create("select", DOMAIN, f"{entry.entry_id}_x_modo_clima", config_entry=entry).entity_id
    velho2 = reg.async_get_or_create("number", DOMAIN, f"{entry.entry_id}_x_alvo_clima", config_entry=entry).entity_id
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    ids = {e.entity_id for e in er.async_entries_for_config_entry(reg, entry.entry_id)}
    assert velho1 not in ids and velho2 not in ids
    assert "number.clima_sala_conforto_frio_liga_acima_de" in ids and "select.clima_sala_conforto_operacao" in ids



async def _casa(hass):
    """Sala com 2 ares + sensor + janela; Quarto com 1 ar sem sensor; ar da varanda sem área."""
    from homeassistant.helpers import area_registry as ar_reg, entity_registry as er
    areas, reg = ar_reg.async_get(hass), er.async_get(hass)
    sala, quarto = areas.async_create("Sala"), areas.async_create("Quarto")
    def ent(dominio, uid, area=None, classe=None):
        e = reg.async_get_or_create(dominio, "demo", uid, suggested_object_id=uid, original_device_class=classe)
        if area:
            reg.async_update_entity(e.entity_id, area_id=area.id)
        return e.entity_id
    ar1, ar2 = ent("climate", "sala_1", sala), ent("climate", "sala_2", sala)
    arq, arv = ent("climate", "quarto", quarto), ent("climate", "varanda")
    t = ent("sensor", "sala_temp", sala, "temperature")
    j = ent("binary_sensor", "sala_janela", sala, "window")
    ent("binary_sensor", "sala_porta", sala, "door")
    for e in (ar1, ar2, arq, arv):
        hass.states.async_set(e, "off", {"temperature": 24, "current_temperature": 27, "hvac_modes": ["off", "cool", "heat"],
                                         "friendly_name": "Ar " + e.split(".")[1]})
    hass.states.async_set(t, "27", {"device_class": "temperature"})
    hass.states.async_set(j, "off", {"device_class": "window"})
    hass.states.async_set("zone.home", "1")
    return ar1, ar2, arq, arv, t, j


async def test_cadastro_rapido_boom(hass: HomeAssistant, monkeypatch):
    monkeypatch.setattr(clima_mod, "RELIGAR_MIN", clima_mod.timedelta(0))
    ar1, ar2, arq, arv, t, j = await _casa(hass)
    _servicos(hass, [])
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {"next_step_id": "clima"})
    # já vem com todos os ares marcados
    padrao = next(k.default() for k in r["data_schema"].schema if k == "ares")
    assert set(padrao) == {ar1, ar2, arq, arv}
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {"ares": [ar1, ar2, arq]})
    entry = r["result"]
    await hass.async_block_till_done()
    amb = {a["nome"]: a for a in entry.options["ambientes_clima"]}
    assert set(amb) == {"Sala", "Quarto"}
    assert amb["Sala"]["ares"] == [ar1, ar2] and amb["Sala"]["temperatura"] == t
    assert amb["Sala"]["aberturas"] == [j]                       # só janela, porta não
    assert "temperatura" not in amb["Quarto"] and amb["Quarto"]["presenca"] == "zone.home"
    # já funcionando: conforto e eficiência ligados
    sw = [s for s in hass.states.async_entity_ids("switch") if s.endswith(("conforto_automatico", "_eficiencia"))]
    assert len(sw) == 4 and all(hass.states.get(s).state == "on" for s in sw)
    await _avaliar(hass, entry)
    assert hass.states.get(ar1).state == "cool"                  # sala a 27 °C (sensor)
    assert hass.states.get(arq).state == "cool"                  # quarto a 27 °C (temperatura do próprio ar)

    # depois: Configurar → Adicionar ar (rápido) já sugere só o que falta
    r = await hass.config_entries.options.async_init(entry.entry_id)
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "clima_rapido"})
    padrao = next(k.default() for k in r["data_schema"].schema if k == "ares")
    assert padrao == [arv]
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"ares": [arv]})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    nomes = [a["nome"] for a in entry.options["ambientes_clima"]]
    assert nomes == ["Sala", "Quarto", "Ar varanda"]



async def test_configuracao_na_pagina_do_dispositivo(hass: HomeAssistant, monkeypatch):
    import pytest
    from homeassistant.exceptions import ServiceValidationError
    monkeypatch.setattr(clima_mod, "RELIGAR_MIN", clima_mod.timedelta(0))
    entry, _ = await _montar(hass)
    ctl = next(iter(entry.runtime_data.controladores.values()))
    await _ligar(hass, CONFORTO)
    hass.states.async_set(TEMP, "25.5"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "off"                    # 25,5 < 26
    # baixa o ponto de ligar para 25 pela página do dispositivo: vale na hora, sem recarregar
    await hass.services.async_call("number", "set_value",
                                   {"entity_id": "number.clima_sala_conforto_frio_liga_acima_de", "value": 25}, blocking=True)
    await hass.async_block_till_done()
    assert next(iter(entry.runtime_data.controladores.values())) is ctl
    await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "cool"
    assert entry.options["ambientes_clima"][0]["frio_liga"] == 25   # ficou salvo
    # temperatura no ar
    await hass.services.async_call("number", "set_value",
                                   {"entity_id": "number.clima_sala_conforto_frio_temp_no_ar", "value": 24}, blocking=True)
    await _avaliar(hass, entry)
    assert hass.states.get(AR1).attributes["temperature"] == 24
    # valor que não faz sentido é recusado com mensagem
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call("number", "set_value",
                                       {"entity_id": "number.clima_sala_conforto_frio_desliga_em", "value": 30}, blocking=True)
    assert entry.options["ambientes_clima"][0]["frio_desliga"] == 24
    # operação e horário
    await hass.services.async_call("select", "select_option",
                                   {"entity_id": "select.clima_sala_conforto_operacao", "option": "automatico"}, blocking=True)
    await hass.services.async_call("time", "set_value",
                                   {"entity_id": "time.clima_sala_conforto_funciona_a_partir_de", "time": "09:00:00"}, blocking=True)
    await hass.async_block_till_done()
    a = entry.options["ambientes_clima"][0]
    assert a["operacao"] == "automatico" and a["horario_inicio"] == "09:00:00"


async def test_pausa_sobrevive_a_recarga(hass: HomeAssistant, monkeypatch):
    monkeypatch.setattr(clima_mod, "RELIGAR_MIN", clima_mod.timedelta(0))
    entry, _ = await _montar(hass)
    await _ligar(hass, CONFORTO)
    hass.states.async_set(TEMP, "24.5"); await _avaliar(hass, entry)
    _ar(hass, AR1, "cool", 22); await hass.async_block_till_done(); await _avaliar(hass, entry)   # ligou na mão
    assert hass.states.get(STATUS).state == "manual"
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "cool"                   # não desligou o ar de quem ligou na mão
    assert hass.states.get(STATUS).state == "manual"
    # e o que o conforto ligou continua sendo dele depois de recarregar
    await hass.services.async_call("button", "press", {"entity_id": "button.clima_sala_retomar_automatico"}, blocking=True)
    await _avaliar(hass, entry)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    hass.states.async_set(TEMP, "23.5"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "off"                    # chegou: desliga o que é dele


async def test_termometro_ignora_bateria_e_prefere_umidade(hass: HomeAssistant):
    from homeassistant.helpers import area_registry as ar_reg, device_registry as dr, entity_registry as er
    from homeassistant.helpers.device_registry import DeviceInfo
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    from custom_components.fvhome_energia.clima_auto import montar_ambientes
    cfg = MockConfigEntry(domain="demo"); cfg.add_to_hass(hass)
    areas, reg, dreg = ar_reg.async_get(hass), er.async_get(hass), dr.async_get(hass)
    sala = areas.async_create("Sala")
    def dev(nome):
        d = dreg.async_get_or_create(config_entry_id=cfg.entry_id, identifiers={("demo", nome)}, name=nome)
        dreg.async_update_device(d.id, area_id=sala.id)
        return d.id
    def ent(uid, classe, device):
        e = reg.async_get_or_create("sensor", "demo", uid, suggested_object_id=uid, original_device_class=classe,
                                    device_id=device, config_entry=cfg)
        hass.states.async_set(e.entity_id, "20", {"device_class": classe})
        return e.entity_id
    tablet, echo, termo, tomada = dev("tablet"), dev("echo"), dev("termo"), dev("tomada")
    ent("dashboard_battery_temperature", "temperature", tablet)
    ent("echo_temperatura", "temperature", echo)
    certo = ent("termo_temperatura", "temperature", termo)
    ent("termo_umidade", "humidity", termo)
    ent("tomada_temperatura", "temperature", tomada)
    ent("tomada_potencia", "power", tomada)
    e = reg.async_get_or_create("climate", "demo", "ar_sala", suggested_object_id="ar_sala")
    reg.async_update_entity(e.entity_id, area_id=sala.id)
    hass.states.async_set(e.entity_id, "off", {})
    amb = montar_ambientes(hass, [e.entity_id], [])
    assert amb[0]["temperatura"] == certo



async def test_eficiencia_ventilador_e_temperatura(hass: HomeAssistant, monkeypatch):
    """Como a automação antiga: frio chegou a 24 → quiet/24; subiu a 24,3 → auto/22. Quente: 24 → quiet/24; 22,5 → auto/26."""
    monkeypatch.setattr(clima_mod, "RELIGAR_MIN", clima_mod.timedelta(0))
    monkeypatch.setattr(clima_mod, "ESPERA_MOD", clima_mod.timedelta(0))
    entry, ch = await _montar(hass, operacao="automatico", ares=[AR1])
    await _ligar(hass, CONFORTO); await _ligar(hass, EFICIENCIA)
    assert hass.states.get("select.clima_sala_efic_frio_1_ventilador").state == "quiet"
    hass.states.async_set(TEMP, "26.5"); await _avaliar(hass, entry)        # conforto liga no frio, 23
    assert hass.states.get(AR1).state == "cool"
    st = hass.states.get(AR1)
    assert st.attributes["fan_mode"] == "auto" and st.attributes["temperature"] == 22   # longe: auto/22
    hass.states.async_set(TEMP, "24"); await _avaliar(hass, entry)          # chegou: quiet/24 (e não desliga no 24? desliga)
    # 24 é também o ponto de desligar do conforto: o ar desliga, então testamos o "chegou" com o desligar mais baixo
    await hass.services.async_call("number", "set_value",
                                   {"entity_id": "number.clima_sala_conforto_frio_desliga_em", "value": 23}, blocking=True)
    hass.states.async_set(TEMP, "26.5"); await _avaliar(hass, entry)
    hass.states.async_set(TEMP, "23.9"); await _avaliar(hass, entry)
    st = hass.states.get(AR1)
    assert st.state == "cool" and st.attributes["fan_mode"] == "quiet" and st.attributes["temperature"] == 24
    # o 22 que a eficiência põe não é "corrigido" pelo limite de 23
    hass.states.async_set(TEMP, "24.4"); await _avaliar(hass, entry)
    st = hass.states.get(AR1)
    assert st.attributes["fan_mode"] == "auto" and st.attributes["temperature"] == 22
    await _avaliar(hass, entry)
    assert hass.states.get(AR1).attributes["temperature"] == 22
    # quente
    hass.states.async_set(TEMP, "14"); _ar(hass, AR1, "off"); await hass.async_block_till_done()
    await hass.services.async_call("button", "press", {"entity_id": "button.clima_sala_retomar_automatico"}, blocking=True)
    await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "heat"
    st = hass.states.get(AR1)
    assert st.attributes["fan_mode"] == "auto" and st.attributes["temperature"] == 26     # longe no quente
    await hass.services.async_call("number", "set_value",
                                   {"entity_id": "number.clima_sala_conforto_quente_desliga_em", "value": 25}, blocking=True)
    hass.states.async_set(TEMP, "24.1"); await _avaliar(hass, entry)
    st = hass.states.get(AR1)
    assert st.attributes["fan_mode"] == "quiet" and st.attributes["temperature"] == 24
    # valor sem sentido é recusado
    import pytest
    from homeassistant.exceptions import ServiceValidationError
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call("number", "set_value",
                                       {"entity_id": "number.clima_sala_efic_frio_2_se_subir_para", "value": 23}, blocking=True)


async def test_janela_com_ar_manual_e_conforto(hass: HomeAssistant, monkeypatch):
    monkeypatch.setattr(clima_mod, "RELIGAR_MIN", clima_mod.timedelta(0))
    entry, _ = await _montar(hass)
    await _ligar(hass, CONFORTO)
    hass.states.async_set(TEMP, "22"); _ar(hass, AR1, "cool", 20); await hass.async_block_till_done()
    await _avaliar(hass, entry)
    assert hass.states.get(STATUS).state == "manual"
    hass.states.async_set(JANELA, "on", {"device_class": "window"}); await hass.async_block_till_done()
    await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "off"                    # janela aberta desliga até o manual
    hass.states.async_set(JANELA, "off", {"device_class": "window"}); await hass.async_block_till_done()
    await _avaliar(hass, entry)
    st = hass.states.get(AR1)
    assert st.state == "cool" and st.attributes["temperature"] == 20   # o manual volta como estava
    assert hass.states.get(STATUS).state == "manual"


async def test_casa_vazia_selecionavel(hass: HomeAssistant, monkeypatch, freezer):
    monkeypatch.setattr(clima_mod, "RELIGAR_MIN", clima_mod.timedelta(0))
    freezer.move_to("2026-12-08 10:00:00-03:00")
    hass.states.async_set("zone.home", "0")
    entry, _ = await _montar(hass, presenca="zone.home", ares=[AR1])
    await _ligar(hass, CONFORTO)
    hass.states.async_set(TEMP, "27"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "off" and hass.states.get(STATUS).state == "sem_presenca"
    # libera a casa vazia: o conforto liga e mantém, mesmo depois do tempo de casa vazia
    await _ligar(hass, "switch.clima_sala_conforto_so_ligar_com_alguem_em_casa", False)
    await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "cool" and hass.states.get(STATUS).state == "resfriando"
    freezer.move_to("2026-12-08 11:00:00-03:00"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "cool"
    assert entry.options["ambientes_clima"][0]["so_com_presenca"] is False


async def test_passo_e_faixa_do_ar(hass: HomeAssistant, monkeypatch):
    """Ar de 1 em 1 (18–30): campos 'no ar' seguem o aparelho e o que vai para o ar é arredondado."""
    monkeypatch.setattr(clima_mod, "RELIGAR_MIN", clima_mod.timedelta(0))
    entry, ch = await _montar(hass, ares=[AR1], ar_frio=22.5, limite_frio=16)
    st = hass.states.get(AR1)
    hass.states.async_set(AR1, st.state, {**st.attributes, "target_temp_step": 1, "min_temp": 18, "max_temp": 30})
    await hass.async_block_till_done()
    ent = "number.clima_sala_conforto_frio_temp_no_ar"
    # o número da tela passa a andar de 1 em 1, de 18 a 30 (o HA lê na próxima escrita)
    await hass.services.async_call("number", "set_value", {"entity_id": ent, "value": 22.5}, blocking=True)
    attrs = hass.states.get(ent).attributes
    assert (attrs["step"], attrs["min"], attrs["max"]) == (1, 18, 30)
    assert float(hass.states.get("number.clima_sala_conforto_frio_liga_acima_de").attributes["step"]) == 0.5  # sala: décimos
    await _ligar(hass, CONFORTO)
    hass.states.async_set(TEMP, "26.5"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).attributes["temperature"] == 23          # 22,5 → 23
    # eficiência: mínimo 23,5 num ar de 1 em 1 vira 24 (nunca abaixo do mínimo)
    await hass.services.async_call("number", "set_value",
                                   {"entity_id": "number.clima_sala_efic_frio_minimo_permitido", "value": 23.5}, blocking=True)
    await _ligar(hass, EFICIENCIA)
    _ar(hass, AR1, "cool", 18); await hass.async_block_till_done(); await _avaliar(hass, entry)
    assert hass.states.get(AR1).attributes["temperature"] == 24


async def test_aproveitamento_solar(hass: HomeAssistant, monkeypatch, freezer):
    """Com sobra ≥ 1000 W por 10 min, os limites do frio descem 1,5 °C; sem sobra por 10 min, voltam."""
    monkeypatch.setattr(clima_mod, "RELIGAR_MIN", clima_mod.timedelta(0))
    freezer.move_to("2026-12-09 12:00:00-03:00")
    SOBRA, SOL = "sensor.energiasobra", "sensor.clima_sala_solar_situacao"
    hass.states.async_set(SOBRA, "0", {"device_class": "power", "unit_of_measurement": "W"})
    entry, _ = await _montar(hass, ares=[AR1])
    # escolhe o sensor de sobra em Configurar
    r = await hass.config_entries.options.async_init(entry.entry_id)
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "clima_solar"})
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"sensor_sobra": SOBRA})
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "clima_salvar"})
    await hass.async_block_till_done()
    assert entry.options["sensor_sobra"] == SOBRA
    await _ligar(hass, CONFORTO)
    assert hass.states.get(SOL).state == "desligado"
    await _ligar(hass, "switch.clima_sala_solar_aproveitar_sobra")
    hass.states.async_set(TEMP, "25"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "off" and hass.states.get(SOL).state == "aguardando"
    hass.states.async_set(SOBRA, "1800"); await _avaliar(hass, entry)          # começou a sobrar
    assert hass.states.get(AR1).state == "off"                                 # ainda não deu 10 min
    freezer.move_to("2026-12-09 12:11:00-03:00"); await _avaliar(hass, entry)
    assert hass.states.get(SOL).state == "aproveitando"
    st = hass.states.get(AR1)
    assert st.state == "cool" and st.attributes["temperature"] == 21.5         # liga a 24,5 (26-1,5), ar 23-1,5
    # o ar consome a sobra, mas ainda sobra 300 W: continua aproveitando
    hass.states.async_set(SOBRA, "300"); await _avaliar(hass, entry)
    assert hass.states.get(SOL).state == "aproveitando"
    # nuvem: sobra some por 10 min → volta ao normal (desliga em 24, não em 22,5)
    hass.states.async_set(SOBRA, "0"); await _avaliar(hass, entry)
    freezer.move_to("2026-12-09 12:22:00-03:00")
    hass.states.async_set(TEMP, "23.5"); await _avaliar(hass, entry)
    assert hass.states.get(SOL).state == "aguardando"
    assert hass.states.get(AR1).state == "off"


async def test_fim_da_sobra_desliga_ar_ligado_so_pelo_sol(hass: HomeAssistant, monkeypatch, freezer):
    """Acabou a sobra: o ar que o Conforto ligou só por causa do sol desliga; se a sala já passou do limite normal, continua."""
    monkeypatch.setattr(clima_mod, "RELIGAR_MIN", clima_mod.timedelta(0))
    freezer.move_to("2026-12-09 12:00:00-03:00")
    SOBRA, SOL = "sensor.energiasobra", "sensor.clima_sala_solar_situacao"
    hass.states.async_set(SOBRA, "0", {"device_class": "power", "unit_of_measurement": "W"})
    entry, _ = await _montar(hass, ares=[AR1])
    r = await hass.config_entries.options.async_init(entry.entry_id)
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "clima_solar"})
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"sensor_sobra": SOBRA})
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "clima_salvar"})
    await hass.async_block_till_done()
    await _ligar(hass, CONFORTO)
    await _ligar(hass, "switch.clima_sala_solar_aproveitar_sobra")

    # sol: liga a 24,5 (26 - 1,5); a sala está em 25
    hass.states.async_set(TEMP, "25"); hass.states.async_set(SOBRA, "1800"); await _avaliar(hass, entry)
    freezer.move_to("2026-12-09 12:11:00-03:00"); await _avaliar(hass, entry)
    assert hass.states.get(SOL).state == "aproveitando" and hass.states.get(AR1).state == "cool"
    # nuvem por 10 min, sala ainda em 25 (abaixo dos 26 normais): desliga
    hass.states.async_set(SOBRA, "0"); await _avaliar(hass, entry)
    freezer.move_to("2026-12-09 12:22:00-03:00"); await _avaliar(hass, entry)
    assert hass.states.get(SOL).state == "aguardando"
    assert hass.states.get(AR1).state == "off"
    await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "off"                                 # e não religa sozinho

    # sol de novo; quando a sobra acaba a sala já está em 26,5 (acima dos 26 normais): continua
    hass.states.async_set(SOBRA, "1800"); await _avaliar(hass, entry)
    freezer.move_to("2026-12-09 12:33:00-03:00"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "cool"
    hass.states.async_set(SOBRA, "0"); hass.states.async_set(TEMP, "26.5"); await _avaliar(hass, entry)
    freezer.move_to("2026-12-09 12:44:00-03:00"); await _avaliar(hass, entry)
    assert hass.states.get(SOL).state == "aguardando"
    assert hass.states.get(AR1).state == "cool"


async def test_mostra_quem_mexeu(hass: HomeAssistant, monkeypatch, hass_admin_user):
    from homeassistant.core import Context
    monkeypatch.setattr(clima_mod, "RELIGAR_MIN", clima_mod.timedelta(0))
    entry, _ = await _montar(hass, ares=[AR1])
    await _ligar(hass, CONFORTO)
    hass.states.async_set(TEMP, "26.5"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "cool"
    # alguém pelo dash/app (usuário do HA) muda para 24
    _ar(hass, AR1, "cool", 24, Context(user_id=hass_admin_user.id)); await hass.async_block_till_done()
    await _avaliar(hass, entry)
    st = hass.states.get(STATUS)
    assert st.state == "manual"
    texto = st.attributes["ultimo_ajuste_manual"]
    assert f"usuário {hass_admin_user.name}" in texto and "cool 23.0° → cool 24°" in texto
    # automação: o contexto do ar é o mesmo da automação que rodou
    ctx = Context()
    hass.states.async_set("automation.aromatizador", "on", {"friendly_name": "Aromatizador"}, context=ctx)
    _ar(hass, AR1, "cool", 25, ctx); await hass.async_block_till_done()
    await _avaliar(hass, entry)
    assert "automação Aromatizador" in hass.states.get(STATUS).attributes["ultimo_ajuste_manual"]
    # os comandos da própria integração não aparecem como manual
    await hass.services.async_call("button", "press", {"entity_id": "button.clima_sala_retomar_automatico"}, blocking=True)
    antes = hass.states.get(STATUS).attributes["ultimo_ajuste_manual"]
    await _avaliar(hass, entry)
    assert hass.states.get(STATUS).state == "resfriando"
    assert hass.states.get(STATUS).attributes["ultimo_ajuste_manual"] == antes


async def test_horario_com_fim_vazio(hass: HomeAssistant, monkeypatch, freezer):
    """Início 09:00 e fim não gravado = 09:00 até meia-noite (como a tela mostra)."""
    monkeypatch.setattr(clima_mod, "RELIGAR_MIN", clima_mod.timedelta(0))
    await hass.config.async_set_time_zone("America/Sao_Paulo")
    freezer.move_to("2026-12-09 08:30:00-03:00")
    entry, _ = await _montar(hass, ares=[AR1], horario_inicio="09:00:00")
    await _ligar(hass, CONFORTO)
    hass.states.async_set(TEMP, "27"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "off" and hass.states.get(STATUS).state == "fora_horario"
    freezer.move_to("2026-12-09 09:01:00-03:00"); await _avaliar(hass, entry)
    assert hass.states.get(AR1).state == "cool"

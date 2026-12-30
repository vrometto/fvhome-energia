"""Constantes da integração FV Home Energia."""
DOMAIN = "fvhome_energia"
VERSAO = "0.7.0"

URL_PADRAO = "https://app.fvhome.com.br/api/relatorio"

CONF_URL = "url"
CONF_TOKEN = "token"
CONF_CASA = "casa"
CONF_SO_CONSUMO = "medidor_so_consumo"
CONF_TENSAO_NOMINAL = "tensao_nominal"
CONF_TENSAO_FASES = "tensao_fases"
CONF_TEMP_EXTERNA = "temp_externa"
CONF_AMBIENTES = "ambientes"          # climatização: [{nome, potencia, temp_interna, climate}]
CONF_POTENCIA_CASA = "potencia_casa"
CONF_BATERIAS = "baterias_kwh"
CONF_ENVIO_AUTOMATICO = "envio_automatico"
CONF_INICIO_HISTORICO = "inicio_historico"   # AAAA-MM: primeiro mês com dados completos
CONF_TROCAS = "trocas_medidor"   # [{id, nome, novo, desde, antigos_ate, antigos: [{stat, papel, nome}]}]
CONF_STATUS_ONLINE = "status_online"      # avisar o portal a cada 5 min (casa online no painel)

SERVICO_ENVIAR = "enviar_relatorio"
SINAL_ENVIO = f"{DOMAIN}_envio_{{}}"   # formatado com o entry_id

# ---- Climatização (entrada separada, sem token) ----
CONF_TIPO = "tipo"
TIPO_RELATORIO = "relatorio"
TIPO_CLIMA = "clima"
CONF_TOKEN_CLIMA = "token_clima"          # opcional; reservado para liberar o módulo no futuro
CONF_AMBIENTES_CLIMA = "ambientes_clima"
CONF_SENSOR_SOBRA = "sensor_sobra"           # potência de sobra (W) mandada para a rede — vale para a casa toda  # [{id, nome, ares, temperatura, aberturas, ...}]

PADROES_AMBIENTE = {
    "operacao": "resfriar",       # resfriar | aquecer | automatico (escolhe frio/quente pela temperatura)
    # quando ligar/desligar, pela temperatura do cômodo (°C)
    "frio_liga": 26.0,            # passou disso → liga o frio
    "frio_desliga": 24.0,         # chegou nisso → desliga o frio
    "quente_liga": 15.0,          # caiu para isso → liga o quente
    "quente_desliga": 20.0,       # chegou nisso → desliga o quente
    # temperatura programada no ar ao ligar (°C)
    "ar_frio": 23.0,
    "ar_quente": 26.0,
    # eficiência
    "limite_frio": 23.0,          # setpoint mínimo ao resfriar
    "limite_quente": 26.0,        # setpoint máximo ao aquecer
    # eficiência: com o ar ligado, troca ventilador e temperatura conforme a sala chega ou se afasta
    "mod_frio_chegou": 24.0,      # resfriando, a sala chegou aqui → …
    "mod_frio_chegou_vent": "quiet",
    "mod_frio_chegou_ar": 24.0,
    "mod_frio_subiu": 24.3,       # resfriando, a sala voltou a subir até aqui → …
    "mod_frio_subiu_vent": "auto",
    "mod_frio_subiu_ar": 22.0,
    "mod_quente_chegou": 24.0,    # aquecendo, a sala chegou aqui → …
    "mod_quente_chegou_vent": "quiet",
    "mod_quente_chegou_ar": 24.0,
    "mod_quente_caiu": 22.5,      # aquecendo, a sala voltou a cair até aqui → …
    "mod_quente_caiu_vent": "auto",
    "mod_quente_caiu_ar": 26.0,
    "tempo_aberta": 2,            # min com janela/porta aberta antes de desligar
    "pausa_manual": 60,           # min de pausa do conforto após ajuste no controle remoto
    "desligar_fora_horario": True,  # ao fim do horário de funcionamento, desliga os ares uma vez
    "tempo_sem_presenca": 30,     # min sem ninguém em casa antes de desligar (0 = nunca)
    "so_com_presenca": True,
    # aproveitamento solar (opcional): com sobra mandando energia para a rede, refresca/aquece um pouco mais
    "solar_ativo": False,
    "solar_sobra_min": 1000,      # W de sobra para entrar no modo sol
    "solar_sobra_sair": 100,      # W: abaixo disso sai do modo sol
    "solar_tempo": 10,            # min que a condição precisa durar para entrar/sair
    "solar_ajuste": 1.5,          # °C: no frio os limites descem isso; no quente, sobem      # conforto só liga com alguém em casa (desligado: funciona com a casa vazia)
}


def normalizar_ambiente(amb: dict) -> dict:
    """Converte ambientes da 0.4.0/0.4.1 (alvo + folga) para os limites diretos da 0.4.2."""
    a = dict(amb)
    if "alvo" in a and "frio_liga" not in a:
        alvo, h = float(a.pop("alvo")), float(a.pop("histerese", 1.0))
        aq = float(a.pop("alvo_aquecer", alvo))
        a.update(frio_liga=alvo + h, frio_desliga=alvo - h, ar_frio=alvo)
        if a.get("operacao") == "aquecer":
            a.update(quente_liga=alvo - h, quente_desliga=alvo + h, ar_quente=alvo)
        else:
            a.update(quente_liga=aq - h, quente_desliga=aq + h, ar_quente=aq)
    for k in ("alvo", "histerese", "alvo_aquecer"):
        a.pop(k, None)
    return a


SINAL_CLIMA = f"{DOMAIN}_clima_{{}}"     # formatado com o id do ambiente

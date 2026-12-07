"""Constantes da integração FV Home Energia."""
DOMAIN = "fvhome_energia"
VERSAO = "0.4.1"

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
CONF_STATUS_ONLINE = "status_online"      # avisar o portal a cada 5 min (casa online no painel)

SERVICO_ENVIAR = "enviar_relatorio"
SINAL_ENVIO = f"{DOMAIN}_envio_{{}}"   # formatado com o entry_id

# ---- Climatização (entrada separada, sem token) ----
CONF_TIPO = "tipo"
TIPO_RELATORIO = "relatorio"
TIPO_CLIMA = "clima"
CONF_TOKEN_CLIMA = "token_clima"          # opcional; reservado para liberar o módulo no futuro
CONF_AMBIENTES_CLIMA = "ambientes_clima"  # [{id, nome, ares, temperatura, aberturas, ...}]

MODOS_CLIMA = ["desligado", "conforto"]   # a eficiência é uma chave à parte (switch)
PADROES_AMBIENTE = {
    "operacao": "resfriar",       # resfriar | aquecer | automatico (escolhe frio/quente pela temperatura)
    "alvo": 24.0,                 # conforto: temperatura desejada (°C)
    "alvo_aquecer": 20.0,         # automático: alvo quando estiver aquecendo (°C)
    "histerese": 1.0,             # conforto: folga em volta do alvo (°C)
    "limite_frio": 23.0,          # eficiência: setpoint mínimo ao resfriar
    "limite_quente": 25.0,        # eficiência: setpoint máximo ao aquecer
    "tempo_aberta": 2,            # min com janela/porta aberta antes de desligar
    "pausa_manual": 60,           # min de pausa do conforto após ajuste no controle remoto
    "desligar_fora_horario": True,  # ao fim do horário de funcionamento, desliga os ares uma vez
    "tempo_sem_presenca": 30,     # min sem ninguém em casa antes de desligar (0 = nunca)
}
SINAL_CLIMA = f"{DOMAIN}_clima_{{}}"     # formatado com o id do ambiente

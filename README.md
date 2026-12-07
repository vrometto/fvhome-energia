# FV Home Energia

Integração para Home Assistant que envia, todo dia 1, o resumo de energia da casa ao portal
[FV Home](https://fvhome.com.br). Lá ele vira um relatório mensal com consumo, geração solar,
aparelhos, dia típico, simulação de bateria, clima e qualidade da tensão.

## O que precisa

* Home Assistant 2025.1 ou mais novo.
* **Painel de Energia configurado** (Configurações → Painéis → Energia), com pelo menos o consumo da rede.
  Solar, bateria e aparelhos que estiverem lá entram sozinhos no relatório.
* Um **token** do portal FV Home (começa com `fvh_`).

## Instalação

**HACS:** HACS → ⋮ → Repositórios personalizados → cole o endereço deste repositório (categoria *Integração*) → instale **FV Home Energia** → reinicie.

**Manual:** copie a pasta `custom_components/fvhome_energia` para `/config/custom_components/` e reinicie.

Depois: Configurações → Dispositivos e serviços → Adicionar integração → **FV Home Energia** → cole o token.

## Opções (todas opcionais)

Em **Configurar** na integração: sensores de tensão por fase (seção *Qualidade da energia*, faixas da ANEEL),
potência da casa (análise de bateria), temperatura externa e **ambientes de climatização** (um por ar-condicionado: nome, potência, temperatura do cômodo).
Se um sensor de tensão não grava estatísticas, a integração cria uma cópia que grava.

## Uso

* Envio automático no dia 1, por volta das 6h.
* Botões **Enviar prévia do mês atual** e **Reenviar mês anterior** no dispositivo *FV Home Energia*.
* Ação `fvhome_energia.enviar_relatorio` (`mes`, `parcial`), que devolve o resultado.
* Sensor **Último envio** mostra se deu certo e a resposta do portal.
* **Casa online e saúde da medição:** a cada 5 minutos a integração avisa o portal que o Home Assistant está no ar
  e se os sensores usados no relatório (Painel de Energia, tensão, potência, climatização) estão medindo.
  Se o aviso parar por 15 minutos, a FV Home vê a casa como *offline*; se um sensor do relatório ficar sem leitura,
  ela vê qual é e corrige antes que o relatório do mês saia com buraco. Dá para desligar em **Configurar → Opções gerais**.

Nada sai do Home Assistant além do resumo de energia do mês e, no aviso de casa online, a versão do HA,
a versão da integração e o nome dos sensores do relatório que estiverem sem leitura — nenhum valor medido nem outros dispositivos.
O token fica só nesta instalação.


## Climatização automática (sem token)

Entrada separada do relatório: **Adicionar integração → FV Home Energia → Climatização automática**.
Não precisa de token, de internet nem do Painel de Energia — tudo roda no próprio Home Assistant.
O campo *Token de climatização* é opcional e fica reservado para uso futuro.

Em **Configurar** cadastre os ambientes. Cada ambiente tem:

* um ou mais ares (`climate`) — o primeiro é o principal;
* o sensor de temperatura do cômodo;
* janelas e portas (opcional, `binary_sensor` de janela/porta/abertura);
* operação: resfriar, aquecer ou **automático** (frio acima do alvo + folga, quente abaixo do alvo de aquecer − folga);
* alvo inicial, folga, limites de setpoint e tempos;
* **horário de funcionamento** (opcional, pode cruzar a meia-noite, ex.: 09:00–00:00) — fora dele o conforto não liga
  o ar, e no fim do horário os ares são desligados uma vez (dá para desativar);
* **presença** (opcional: `zone.home`, pessoa, rastreador ou sensor) — sem ninguém em casa o conforto não liga,
  e depois do tempo configurado (padrão 30 min, 0 = nunca) os ares são desligados uma vez.

Para cada ambiente a integração cria o dispositivo **Clima · <ambiente>** com:

| Entidade | Para quê |
|---|---|
| **Modo do ar** (`select`) | *Desligado* (não mexe) ou *Conforto automático* |
| **Ajuste automático (eficiência)** (`switch`) | Liga/desliga a eficiência, independente do modo |
| **Temperatura alvo** (`number`) | Alvo do conforto, ajustável pelo dashboard |
| **Status do clima** (`sensor`) | O que está acontecendo agora (resfriando, pausado, janela aberta…) |
| **Retomar automático** (`button`) | Encerra a pausa após ajuste manual |

**Conforto:** liga quando o cômodo passa do alvo + folga e desliga quando passa do alvo − folga.
Com mais de um ar, acima de 2× a folga liga todos; perto do alvo fica só o principal.
Se alguém mexer no controle remoto, o conforto pausa pelo tempo configurado (padrão 60 min).

**Ajuste automático (eficiência)** — chave independente do modo: corrige excessos —
setpoint abaixo do mínimo ao resfriar (padrão 23 °C) ou acima do máximo ao aquecer volta ao limite.

| Modo | Eficiência | Resultado |
|---|---|---|
| Desligado | desligada | A integração não mexe em nada |
| Desligado | ligada | O morador manda no ar; a FV Home só corrige excessos e cuida de janela/porta |
| Conforto | desligada | Segura a temperatura alvo |
| Conforto | ligada | Segura o alvo, mas nunca além dos limites; corrige excessos mesmo durante a pausa manual |

**Janela/porta aberta** (com conforto ou eficiência ligados): depois do tempo configurado, desliga os ares do ambiente.
Ao fechar, sem conforto os ares voltam como estavam; com conforto, ele volta a decidir sozinho.
Por proteção do compressor, um ar desligado pela integração só é religado depois de 3 minutos.

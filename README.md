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

### Troca de medidor

Trocou uma tomada por um medidor, ou passou a medir a geração em outro ponto? Em **Configurar → Registrar troca de
medidor**, escolha os medidores antigos, o novo e a data. O relatório usa cada um só no seu período, sem somar a mesma
energia duas vezes, e junta aparelhos com o mesmo nome. Registre a troca **antes** de tirar o antigo do Painel de Energia:
depois disso o Painel pode ser atualizado, porque a troca guarda os antigos.

Se o Home Assistant começou a gravar no meio de um mês, informe em **Opções gerais** o primeiro mês com dados completos;
os meses anteriores ficam fora da comparação.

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

### Cadastro rápido — marque os ares e pronto

Ao adicionar a Climatização, a integração já pergunta **quais ares-condicionados** controlar (vêm todos marcados).
Para cada ar ela descobre sozinha:

* o **cômodo**, pela área do ar no Home Assistant — ares na mesma área ficam no mesmo cômodo;
* o **sensor de temperatura** da mesma área (sem sensor, usa a temperatura que o próprio ar informa);
* as **janelas** da mesma área (portas não entram sozinhas);
* a **presença** pela `zone.home`;

e o cômodo já nasce com **Conforto** e **Eficiência** ligados, em modo automático
(frio liga a 26 °C e desliga a 24 °C, programado em 23 °C; quente liga a 15 °C e desliga a 20 °C, programado em 26 °C).
Ar novo depois: **Configurar → Adicionar ar (rápido)** — já vêm marcados os ares que ainda não estão em nenhum cômodo.

Dica para o instalador: coloque cada ar e cada sensor na área certa do Home Assistant antes — é isso que faz o resto sair sozinho.

### Tudo na página do dispositivo

Cada cômodo vira o dispositivo **Clima · <cômodo>**, com tudo numa tela só (como o Fully Kiosk):

* **Controles:** Conforto automático, Eficiência, Retomar automático
* **Sensores:** Status do clima, Temperatura do cômodo (a que a integração está usando)
* **Configuração:** Operação, Frio: liga acima de / desliga em / temperatura no ar, Quente: liga abaixo de /
  desliga em / temperatura no ar, Eficiência: frio mínimo / quente máximo, Funciona a partir de / até
  (00:00 e 00:00 = o dia todo), Desligar no fim do horário, Janela aberta: desligar após,
  Pausa após ajuste manual, Casa vazia: desligar após

**Eficiência com o ar ligado** (todos os valores ajustáveis na seção Configuração): troca ventilador e temperatura
no ar conforme a sala chega perto ou se afasta do conforto, depois de 2 minutos na faixa.

| Lado | Quando | Ventilador | Temperatura no ar |
|---|---|---|---|
| Frio | ao chegar em 24 °C | quiet | 24 °C |
| Frio | se subir para 24,3 °C | auto | 22 °C |
| Quente | ao chegar em 24 °C | quiet | 24 °C |
| Quente | se cair para 22,5 °C | auto | 26 °C |

O ventilador pode ser qualquer um que o ar aceite, ou *Não mudar*. Com a Eficiência ligada, quem ajusta a
temperatura de um ar já ligado é ela (o Conforto só escolhe a temperatura ao ligar).

As temperaturas que vão para o ar (temp. no ar, mínimo e máximo permitidos) usam o **passo e a faixa do próprio
aparelho** (ex.: de 1 em 1, de 18 a 30); o que é enviado ao ar é sempre arredondado para o passo dele. Os gatilhos
pela temperatura da sala continuam com décimos.

Mudou ali, vale na hora e fica salvo. Valores que não fazem sentido (ex.: desligar o frio acima de onde ele liga)
são recusados com a explicação. A escolha dos sensores (temperatura, janelas, presença) fica em **Configurar**.

### Aproveitamento solar (opcional)

Em **Configurar → Aproveitamento solar** escolha o sensor da potência que **sobra e vai para a rede** (W).
Em cada cômodo, ligue **Solar · aproveitar sobra** e ajuste na seção Configuração:

| Premissa | Padrão |
|---|---|
| Solar · sobra para entrar | 1000 W |
| Solar · sobra para sair | 100 W |
| Solar · tempo para entrar/sair | 10 min |
| Solar · ajuste de temperatura | 1,5 °C |

Com sobra acima do valor de entrada pelo tempo configurado, o cômodo entra no **modo sol**: todos os limites
do frio (liga, desliga, temperatura no ar, eficiência, mínimo permitido) descem o ajuste — e os do quente sobem.
A casa usa a energia do sol para guardar frio. Quando a sobra cai abaixo do valor de saída pelo mesmo tempo,
volta ao normal; o ar que o Conforto ligou só por causa do sol (a sala ainda abaixo do limite normal de ligar)
é desligado, para não seguir gastando energia da rede. O sensor **Solar · situação** mostra *Desligado*, *Aguardando sobra* ou *Aproveitando o sol*.
Compensa mais para quem conectou o solar depois de 2023, tem bateria ou Tarifa Branca.

### Todas as opções

Em **Configurar → Ajustar um cômodo** (ou *Adicionar cômodo com todas as opções*) cada cômodo tem:

* um ou mais ares (`climate`) — o primeiro é o principal; os outros ligam quando a temperatura
  passa 1,5 °C do ponto de ligar;
* o sensor de temperatura do cômodo e, opcionalmente, janelas e portas;
* o que o ar faz: **só resfriar**, **só aquecer** ou **automático** (frio ou quente pela temperatura);
* quando ligar e desligar, em perguntas diretas:

  | Pergunta | Exemplo |
  |---|---|
  | Ligar o frio quando passar de | 26 °C |
  | Desligar o frio quando chegar a | 24 °C |
  | Temperatura programada no ar (frio) | 23 °C |
  | Ligar o quente quando cair para | 15 °C |
  | Desligar o quente quando chegar a | 20 °C |
  | Temperatura programada no ar (quente) | 26 °C |

* **horário de funcionamento** (opcional, pode passar da meia-noite, ex.: 09:00 até 00:00) — fora dele o
  conforto não liga o ar, e no fim do horário os ares que o Conforto ligou são desligados uma vez
  (ar ligado na mão continua como está; dá para desativar);
* **presença** (opcional: `zone.home`, pessoa, rastreador ou sensor) — sem ninguém em casa o conforto não liga,
  e depois do tempo configurado (padrão 30 min, 0 = nunca) os ares são desligados uma vez.

### Entidades

| Entidade | Onde | Para quê |
|---|---|---|
| **Climatização da casa** (`switch`) | FV Home · Climatização | Chave geral: desligada, nenhum ambiente é controlado |
| **Conforto automático** (`switch`) | Clima · <ambiente> | Liga/desliga o ar pela temperatura do cômodo |
| **Eficiência** (`switch`) | Clima · <ambiente> | Corrige setpoints exagerados e cuida de janela/porta |
| **Status do clima** (`sensor`) | Clima · <ambiente> | O que está acontecendo agora |
| **Retomar automático** (`button`) | Clima · <ambiente> | Encerra a pausa após ajuste manual |

| Conforto | Eficiência | Resultado |
|---|---|---|
| desligado | desligada | A integração não mexe em nada |
| desligado | ligada | O morador manda no ar; a FV Home só corrige excessos (ex.: 17 °C volta para 23 °C) e cuida de janela/porta |
| ligado | desligada | Liga e desliga pelos limites do ambiente |
| ligado | ligada | Idem, mas nunca programa além dos limites; corrige excessos mesmo durante a pausa manual |

**Ar usado na mão é respeitado.** Se alguém liga o ar (controle, app, dash, Alexa), o Conforto não desliga nem
muda a temperatura dele — só a Eficiência age. O Conforto só desliga o que ele mesmo ligou. Se alguém **desliga**
o ar na mão, o Conforto espera o tempo configurado (padrão 60 min) antes de poder religar.
**Conforto · só ligar com alguém em casa** (ligado por padrão): desligado, o Conforto funciona com a casa vazia
(ex.: casa climatizada para os animais) e mantém os ares dele; o "Casa vazia: desligar após" passa a desligar só
os ares esquecidos ligados na mão.
**Quem mexeu:** o atributo *ultimo_ajuste_manual* do Status (e o Diário de bordo do HA) mostram quando, o que mudou
e a origem — usuário do HA (dash, app, Alexa), automação/script ou origem desconhecida.
**Retomar automático** entrega ao Conforto os ares em uso manual. Ar esquecido ligado é desligado pelo fim do
horário, pela casa vazia ou pela janela aberta.
**Janela/porta aberta** (com conforto ou eficiência ligados): depois do tempo configurado, desliga os ares do ambiente;
ao fechar, sem conforto os ares voltam como estavam e, com conforto, ele volta a decidir sozinho.
Por proteção do compressor, um ar desligado pela integração só é religado depois de 3 minutos.

Na atualização da 0.4.1, os ambientes antigos (alvo + folga) são convertidos sozinhos, e as entidades
*Modo do ar* e *Temperatura alvo* dão lugar às chaves **Conforto automático** e **Eficiência**.

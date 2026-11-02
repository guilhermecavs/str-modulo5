# MÓDULO 5: CEP DE CAUSAS RAÍZES E GERADOR DE EVENTOS GEOGRÁFICOS

**Documento TR-05 · Versão 1.2 · Projeto da disciplina Sistemas em Tempo Real (STR)**
Graduação em Engenharia de Computação · Faculdade de Engenharia Elétrica · Universidade Federal de Uberlândia

| 1. Data versão original | 2. Data última atualização | 3. Data coberta |
|---|---|---|
| 26-10-2026 | 01-11-2026 | NOV/26 |

| Campo | Conteúdo |
|---|---|
| 4. Título deste documento | Reporte técnico do Módulo 5 (5a CEP de causas raízes + 5b gerador de eventos geográficos) |
| 5c. Etapa do projeto | Todas |
| 5d. Tipo de produto | Documentação técnica de software da disciplina STR |
| 6. Autor | Guilherme Carvalho Santos (UFU) |
| 7. Coordenador | Prof. Alan Petrônio Pinheiro (UFU/LRI) |
| 8. Número do documento | **TR-05** |
| 9. Distribuição | Aberta a todos os interessados |
| 11. Resumo | Este documento descreve a modelagem, os requisitos de tempo real, os algoritmos e os testes do Módulo 5 do sistema supervisório da disciplina: um detector de eventos complexos (CEP) que correlaciona a telemetria de ~300 mil unidades consumidoras de Uberlândia em alarmes de causa raiz, e o gerador de eventos geográficos que simula essa planta a partir da base pública da ANEEL (BDGD). |
| 12. Palavras-chave | Sistema em tempo real; complex event processing; causa raiz; BDGD; PRODIST Módulo 10; TCP; NDJSON; janela deslizante. |
| 13. Classificação | Aberta |

## Histórico de versões deste TR

*Tabela 1 – Histórico de versões deste reporte técnico.*

| Versão | Data | Modificações |
|---|---|---|
| 1.0 | outubro/2026 | Requisitos funcionais e de tempo real; arquitetura de execução; Contrato de Pacotes v1.0 + extensões v1.1; regras R1, R2 e R3; resultados de carga e robustez. |
| 1.1 | outubro/2026 | Página web do 5b; análise de tempo real por tarefas (tempo de execução, jitter, utilização, limite de resposta); simulador da rede de medição; modo último suspiro; painel ao vivo; base real da BDGD de Uberlândia. |
| 1.2 | novembro/2026 | Escalonador do 5b dividido em k threads, como na Prática 1; levantamento de speedup e comparação com o modelo de threads da prática (seção 3.10). |

## Sumário

- Resumo geral
- 1 – Introdução: visão geral da solução
  - 1.1 Propósito e escopo · 1.2 Produto: perspectivas e funções · 1.3 Restrições do produto e considerações
- 2 – Requisitos
  - 2.1 Cenários de uso · 2.2 Requisitos e validação · 2.3 Versionamento · 2.4 Elementos de projeto · 2.5 Interfaces de comunicação e infraestrutura de TIC
- 3 – Modelagem
  - 3.1 Blocos de elementos principais · 3.2 Tabela de objetos (tipos de pacote) · 3.3 Fluxo geral de mensagens · 3.4 Modelagem detalhada dos recursos · 3.5 Algoritmos · 3.6 Planos de testes e resultados · 3.7 Análise de tempo real · 3.8 Rede de medição ruim e último suspiro · 3.9 Base real de Uberlândia (BDGD) · 3.10 Divisão em threads e speedup (Prática 1)
- 4 – Reprodutibilidade
- Referências

---

# RESUMO GERAL

Este reporte técnico aborda o **Módulo 5** do sistema supervisório "mockup" da disciplina. Diferente dos demais módulos, que olham uma subestação, a planta do Módulo 5 é **a cidade de Uberlândia inteira**: cerca de 300 mil unidades consumidoras (UCs), cada uma enviando **uma telemetria por minuto**. Isso dá aproximadamente **5.000 pacotes por segundo**, todos os segundos.

O módulo é dividido em dois programas independentes que só conversam pela rede:

- **5b – Gerador de eventos geográficos.** Simula a cidade a partir da base pública da ANEEL (BDGD, PRODIST Módulo 10) ou de uma base sintética. Envia a telemetria de cada casa (pacote `103/1`) e permite **criar e apagar eventos** (códigos numéricos) em uma área geográfica: quadra, transformador, alimentador, subestação, círculo ou casas espalhadas.
- **5a – CEP de causas raízes.** Recebe o fluxo de `103/1`, correlaciona eventos no espaço e no tempo com uma **janela deslizante** e, quando muitas casas de uma mesma área relatam o mesmo evento, emite **um único** alarme `103/2` ao Módulo 3 com o ID de todas as casas afetadas. O alarme é acompanhado até o restabelecimento.

Todos os pacotes trafegam de verdade pela rede (TCP, NDJSON, Contrato de Pacotes v1.0 do grupo) e 5b e 5a podem rodar em máquinas diferentes.

# 1 – Introdução: visão geral da solução

## 1.1 – Propósito e escopo

O propósito do Módulo 5 é **transformar milhares de eventos básicos em poucos alarmes com significado**. Um exemplo: quando um transformador de distribuição falha, as 15 a 40 casas ligadas a ele relatam "falta de energia" ao longo do minuto seguinte. O operador não deve ver dezenas de alarmes. Deve ver *um* alarme dizendo "falta de energia na quadra Q-112, 37 casas, causa provável: transformador T-00412". Ao mesmo tempo, casas isoladas com problemas próprios (disjuntor do padrão, por exemplo) **não** devem gerar alarme.

*Figura 1.1.1 – Visão geral de escopo (Módulo 5 em destaque).*

```mermaid
flowchart LR
  subgraph SE["Subestação de energia"]
    M1["Módulo 1<br/>MUs"]; M2["Módulo 2<br/>Proteção 50/51"]; M4["Módulo 4<br/>Filtros"]; M6["Módulo 6<br/>Chaves"]
    SW1(("switch"))
    M1 --- SW1; M2 --- SW1; M4 --- SW1; M6 --- SW1
  end
  M3["Módulo 3<br/>Supervisório<br/>(mapa de Uberlândia)"]
  subgraph CID["Cidade de Uberlândia (~300 mil UCs)"]
    M5b["<b>Módulo 5b</b><br/>gerador de eventos<br/>geográficos (BDGD)"]
    M5a["<b>Módulo 5a</b><br/>CEP de causas raízes"]
    SW2(("switch"))
    M5b -- "103/1 + 1/1 → :5500" --> SW2 --> M5a
  end
  SW1 --- M3
  M5a -- "103/2 + 1/1 → :5300" --> M3
  style M5a fill:#ffe0b2,stroke:#e65100
  style M5b fill:#ffe0b2,stroke:#e65100
```

O escopo deste documento cobre os programas 5a e 5b, as ferramentas de apoio (mock do Módulo 3, preparação da BDGD, teste de carga) e a interface com o Módulo 3 pelo Contrato de Pacotes.

## 1.2 – Produto: perspectivas e funções

*Figura 1.2.1 – Principais elementos de projeto do Módulo 5.*

```mermaid
flowchart LR
  BDGD[("BDGD ANEEL<br/>.gdb Cemig-D")] -->|str5-bdgd<br/>offline| BASE[("base de casas<br/>CSV")]
  SINT["base sintética<br/>(grade de quadras)"] --> BASE
  subgraph G["5b · Gerador"]
    CLI["CLI interativa<br/>criar/apagar/listar"] --> EST["estado das casas<br/>+ eventos ativos"]
    CEN["cenários YAML"] --> EST
    EST --> ESC["escalonador<br/>N casas / 60 s"]
    ESC --> CT1["cliente TCP<br/>heartbeat · reconexão"]
  end
  BASE --> EST
  CT1 -- "103/1" --> SV["servidor TCP :5500<br/>1 thread por emissor"]
  subgraph A["5a · CEP"]
    SV -- put_nowait --> FILA[["fila limitada"]] --> MOT["motor CEP<br/>R1 · R2 · R3"]
    MOT --> CT2["cliente TCP<br/>buffer de alarmes"]
    MET["métricas de<br/>tempo real"]
  end
  BASE -. "população e árvore" .-> MOT
  CT2 -- "103/2" --> M3["Módulo 3<br/>(ou mock)"]
```

Principais funções:

1. **Simular a planta** (5b): telemetria de N casas (1 mil a 300 mil) a cada 60 s, espalhada uniformemente no minuto, com aceleração de tempo configurável para demonstração.
2. **Criar e apagar eventos geográficos** (5b): por código numérico e área (quadra, transformador, alimentador, subestação, círculo lat/lon + raio, casas isoladas), com percentual de casas afetadas, pela CLI ou por cenário roteirizado.
3. **Correlacionar eventos** (5a): regras CEP implementadas à mão com janela deslizante, em memória limitada.
4. **Emitir alarmes de causa raiz** (5a): R1 concentração (obrigatória), R2 restabelecimento, R3 causa raiz por topologia (extra), com centroide e raio para o mapa do Módulo 3.
5. **Ser robusto e mensurável**: pacote ruim não derruba nada; reconexão; nenhum alarme perdido com o Módulo 3 fora; métricas de latência, vazão, perda, fila e memória.
6. **Simular condições reais** (5b): rede de medição com perda, atraso e jitter; modo "último suspiro" (o medidor avisa no instante da falta); painel ao vivo das métricas do CEP na própria página.

## 1.3 – Restrições do produto e considerações

*Tabela 1.3.1 – Restrições e limitações previstas para o sistema.*

| Nº | Restrição/limitação | Descrição/detalhamento |
|---|---|---|
| 1 | Planta simulada sobre a rede real | As casas são simuladas pelo 5b, mas sobre a rede real: a base da BDGD da Cemig-D (2025) traz as 362.549 UCs de baixa tensão ativas de Uberlândia com o transformador, o alimentador e a subestação reais. A posição de cada UC é a do **poste** de conexão (`UCBT_tab.PN_CON → PONNOT`), com pequeno espalhamento em volta dele, e não a da fachada. |
| 2 | "Quadra" é uma célula de grade | A BDGD não traz quadras. A área de agregação padrão é uma célula de 100 m × 100 m (o mesmo tamanho da base sintética). A agregação também pode ser feita por transformador ou alimentador (`cep.area`). |
| 3 | Tempo de detecção limitado pela telemetria | Com uma telemetria por minuto, as casas de um equipamento que caiu reportam ao longo de até 60 s. A *latência de processamento* do CEP é de milissegundos, mas o *tempo de detecção* do evento depende do período da telemetria. O modo `envio_imediato_na_mudanca` (equivalente ao *last gasp* de medidores reais) o reduz para milissegundos. |
| 4 | Estado volátil | O 5a guarda o estado só em memória. Se reiniciar, ele redetecta os eventos em até 1 período de telemetria. O `idAlarme` inclui um identificador da execução, então ids não se repetem após reinício. |
| 5 | Sem confirmação de aplicação | O contrato não tem ACK de aplicação. Pacotes já entregues ao kernel quando o receptor cai podem se perder; os que ainda estão no buffer do 5a são reenviados. |
| 6 | Relógios | `ts` é epoch ms UTC (máquinas sincronizadas por NTP). A janela do CEP usa o relógio **local** de recepção do 5a, então não depende da sincronização. |
| 7 | Um emissor 5b por porta | O desenho prevê um gerador (idOrigem 1). Vários emissores funcionam (uma thread por emissor), mas as casas não podem se repetir entre eles. |

# 2 – Requisitos

## 2.1 – Cenários de uso

**a) Cenário 1 – operação normal.** Todas as casas mandam telemetria com `codigoEvento 0` (extensão v1.1) ou não mandam nada (v1.0). O CEP só atualiza a população aprendida, e nenhum alarme é emitido. Heartbeats `1/1` a cada 1 s mantêm as conexões vivas.

```mermaid
flowchart LR
  A["A) casa envia 103/1<br/>código 0 a cada 60 s"] --> B["B) 5a valida e<br/>enfileira"] --> C["C) motor: casa não<br/>afetada → nada"] --> D["D) heartbeat 1/1<br/>a cada 1 s"]
```

**b) Cenário 2 – evento localizado (ex.: transformador).** Uma área perde energia. As casas reportam `codigoEvento 1` ao longo do minuto. Quando a fração de casas afetadas da área passa do limiar dentro da janela, o 5a emite **um** `103/2` R1. Cada casa nova que entra reenvia o **mesmo** `idAlarme`, com no máximo 1 reenvio por segundo. Quando ≥ 90% das casas voltam (código 0 ou expiração), o 5a emite o `103/2` R2 de fim. Depois de 1 período estável, o R3 aponta o transformador como causa raiz.

**c) Cenário 3 – evento de grande porte (alimentador/subestação).** Dezenas de quadras alarmam por R1 (um alarme por quadra, que é a informação geográfica para o mapa). O R3 percebe que ≥ 60% dos transformadores de um alimentador caíram e emite **um** alarme de causa raiz `ALIMENTADOR`, listando os alarmes de transformador que ele substitui (`alarmesFilhos`).

**d) Cenário 4 – casas isoladas.** Casas espalhadas, cada uma numa área diferente, relatam falta. **Nenhum alarme** pode ser gerado (requisito do professor). O piso `n_min` e a fração `p_min` garantem isso.

**e) Cenário 5 – falhas de comunicação.** O 5a cai: o 5b tenta reconectar a cada 500 ms, sem travar. O Módulo 3 cai: o 5a guarda os alarmes num buffer e os entrega quando ele volta. Chegam JSON inválido ou campos desconhecidos: o pacote é descartado ou ignorado, registrado no log, e o sistema segue.

```mermaid
flowchart LR
  E1["5a fora"] --> R1["5b: reconecta<br/>a cada 500 ms"]
  E2["Módulo 3 fora"] --> R2["5a: alarmes no<br/>buffer, entrega ao voltar"]
  E3["JSON inválido"] --> R3["descarta + log<br/>conexão continua"]
  E4["3 s sem pacote"] --> R4["emissor perdido<br/>fecha e loga"]
```

## 2.2 – Requisitos e validação

*Tabela 2.2.1 – Mapa de requisitos. Prio 1 = obrigatório, 2 = desejável. "T-x" refere-se aos testes automatizados da seção 3.6.*

| Classe | Nº | Requisito | Origem | Prio | Tipo de validação |
|---|---|---|---|---|---|
| 1 – Funcional (5b) | RF-01 | O 5b tem gerador próprio de pacotes `103/1` com telemetria de cada casa a cada 60 s, espalhada uniformemente no período | Professor | 1 | T-gerador: 1 envio por casa por período; contagem por balde de 100 ms entre 70% e 130% da média |
| | RF-02 | Criar e apagar eventos por código numérico em uma área geográfica (quadra, transformador, alimentador, subestação, círculo, casas) com % opcional | Professor | 1 | Página web, CLI e cenários; T-gerador (sobreposição, % e isoladas); T-web (API e validação) |
| | RF-03 | Usar a BDGD (PRODIST Módulo 10) de Uberlândia como base; modo sintético equivalente sem a BDGD | Professor | 2 | Base real gerada da BDGD Cemig-D 2025 (seção 3.9); T-bdgd com `.gdb` de esquema V11; mesmo CSV nos dois modos |
| | RF-04 | Escala configurável (1 mil a 300 mil casas) e aceleração de tempo | Projeto | 1 | Teste de carga com 300 mil casas; demo com fator 10 |
| | RF-12 | Simular a rede de medição (perda, atraso e jitter dos 103/1), ajustável em execução | Projeto | 2 | T-rede-simulada; experimento da seção 3.8 |
| | RF-13 | Modo "último suspiro": a casa envia o 103/1 no instante em que muda de estado | Projeto | 2 | T-web; experimento da seção 3.8 |
| | RF-15 | Dividir a telemetria em k threads, estático ou um por núcleo, cada uma com uma faixa de casas (Prática 1) | Professor | 2 | T-gerador; seção 3.10 |
| | RF-14 | Painel ao vivo das métricas de tempo real do CEP na página | Projeto | 2 | Seção 2.4.3 (Figura 2.4.3.2) |
| 2 – Funcional (5a) | RF-05 | **R1:** muitos `103/1` do mesmo código na mesma área → **um** `103/2` ao Módulo 3 com o ID de todas as casas afetadas | Professor | 1 | T-motor (limiar, uma vez só), integração pela rede |
| | RF-06 | O limiar de "muitos" é configurável (absoluto ou proporcional) e justificado | Professor | 1 | T-motor nos dois modos; seção 3.5.2 |
| | RF-07 | Casas isoladas espalhadas **não** geram alarme | Professor | 1 | T-motor (50 casas em 50 quadras); cenários de demo e de carga |
| | RF-08 | **R2:** fim de alarme quando ≥ p% das casas voltam ao normal, com `idAlarmeOrigem` e duração | Projeto (segunda regra) | 1 | T-motor (código 0 e expiração), integração |
| | RF-09 | Alarme que cresce: casas novas reenviam o mesmo `idAlarme` | Contrato v1.1 | 2 | T-motor (agregação 1/s) |
| | RF-10 | `103/2` sempre com `latCentro`, `lonCentro`, `raioM` (mapa do Módulo 3) | Contrato | 1 | T-motor (centroide e raio com geometria conhecida) |
| | RF-11 | **R3 (extra):** apontar o equipamento mais alto da árvore que explica as casas afetadas | Projeto | 2 | T-topologia (trafo → alimentador → subestação) |
| 3 – Comunicação | RC-01 | Pacotes trafegam pela rede (5b → 5a → 3); 5b e 5a podem rodar em máquinas diferentes | Professor | 1 | Integração com 3 processos; docker-compose com 3 contêineres |
| | RC-02 | Contrato v1.0: JSON plano NDJSON, cabeçalho comum, TCP persistente, `TCP_NODELAY`, heartbeat 1 s, reconexão 500 ms, porta 5500 / 5300 | Grupo | 1 | T-contrato, T-rede |
| | RC-03 | Pacote ruim não derruba ninguém; tipo ou campo desconhecido é ignorado | Grupo | 1 | T-rede (lixo, linha gigante, tipo 999/1), T-robustez |
| | RC-04 | Extensões v1.1 isoladas e desligáveis; compatível 100% com a v1.0 | Projeto | 1 | `config/v10.yaml` rodado no cenário da demo |
| | RC-05 | Alternativa UDP broadcast do contrato, com divisão de `103/2` > 1.400 bytes | Grupo | 2 | T-rede (fragmentação), integração UDP |
| 4 – **Tempo real** | RT-01 | **Vazão:** sustentar 300 mil casas/min (≈ 5.000 `103/1`/s) **sem perda**, com folga ≥ 4x | Planta | 1 | Teste de carga 1x, 4x e 10x (seção 3.6.3) |
| | RT-02 | **Prazo do alarme:** o `103/2` deve ser entregue ao socket em **≤ 50 ms (p99)** após a chegada do `103/1` que completou a condição, sob carga nominal; limite absoluto de 100 ms | Projeto (derivado da meta de 200 ms de exibição do Módulo 3) | 1 | Métrica `lat_alarme_ms` medida no 5a com `perf_counter` |
| | RT-03 | **Ponta a ponta:** `ts` do `103/2` → chegada no Módulo 3 em ≤ 200 ms (p99) | Contrato (meta do Módulo 3) | 1 | Mock do 3 registra o instante de chegada |
| | RT-04 | **Perda zero e contabilizada:** 0 lacunas de `seq` e 0 descartes na carga nominal; toda perda observável (lacuna, descarte, inválido) é contada | Projeto | 1 | Teste de carga; `RastreadorSeq` |
| | RT-05 | **Leitura nunca bloqueia:** a thread de rede só faz `put_nowait`; o processamento nunca segura o socket | Projeto | 1 | Arquitetura (3.1); fila pico medida |
| | RT-06 | **Determinismo:** a mesma entrada produz o mesmo conjunto de alarmes, independente da carga | Projeto | 1 | Mesmo número de alarmes R1/R2/R3 em 1x, 4x e 10x |
| | RT-07 | **Detecção de falha de comunicação:** emissor perdido em ≤ 3 s; reconexão em ≤ 500 ms após o servidor voltar | Contrato | 1 | T-rede (timeout), T-robustez |
| | RT-08 | **Memória limitada:** estado proporcional às casas afetadas na janela; grupos vazios liberados; RSS < 256 MB com 300 mil casas | Projeto | 1 | T-motor (grupos liberados), RSS no teste de carga |
| | RT-09 | **Diagnóstico R3** em ≤ 1 período de telemetria + 1 tick após o conjunto estabilizar | Projeto | 2 | T-topologia (confirmação) |
| | RT-10 | **Escalonabilidade do 5a:** toda tarefa do 5a com limite de tempo de resposta (RTA com bloqueio do GIL) ≤ D e nenhuma perda de prazo medida | Projeto | 1 | Seção 3.7 (monitor de tarefas, 1,2 milhão de ativações) |
| | RT-11 | **Tarefa branda do 5b:** escalonador da telemetria com ≤ 0,1% de passos acima de 10 ms | Projeto | 2 | Seção 3.7: 1 em 24.001 (0,004%) |
| | RT-12 | **Degradação graciosa:** com até 50% de perda na rede de medição, toda falta de quadra inteira é detectada em ≤ 1 período (60 s), sem alarme indevido e sem fim prematuro | Projeto | 1 | Seção 3.8 (máx. 45 s; 0 indevidos; 0 prematuros) |
| | RT-13 | **Último suspiro:** com o aviso imediato, detecção da falta em ≤ 1 s | Projeto | 2 | Seção 3.8 (0,1 s) |
| 5 – Não funcional | RN-01 | Reprodutível: quem clona o repositório roda a demonstração só seguindo o README | Professor (40% do projeto) | 1 | README; `uv sync`; `docker compose up` |
| | RN-02 | Configuração em YAML, sem número mágico no código; log estruturado (JSON) | Projeto | 1 | `config/padrao.yaml`; `str5.log` |

## 2.3 – Versionamento

*Tabela 2.3.1 – Recursos do sistema por versão do Contrato de Pacotes.*

| Versão | Recursos |
|---|---|
| **1.0** | ■ Cabeçalho comum, NDJSON, TCP persistente, heartbeat, reconexão, portas 5500/5300 · ■ `103/1` básico · ■ R1 com um `103/2` por alarme · ■ restabelecimento detectado por expiração da janela (sem pacote de fim) |
| **1.1** (proposta, desligável em `contrato.extensoes_v11`) | ■ Tabela de `codigoEvento` com 0 = NORMAL (0–4; 5 sem uso) · ■ `idTransformador`/`idAlimentador` opcionais no `103/1` · ■ alarme que cresce (mesmo `idAlarme`) · ■ fim de alarme `R2_RESTABELECIMENTO` com `idAlarmeOrigem` · ■ (extra) `R3_CAUSA_RAIZ_TOPOLOGIA` com `nivelCausa`, `idCausa`, `alarmesFilhos` |

*Tabela 2.3.2 – Tabela de `codigoEvento` (arquivo `config/codigos_evento.yaml`).*

| Código | Nome | Observação |
|---|---|---|
| 0 | NORMAL | restabelecido: `103/1` da casa que voltou; `103/2` de fim (R2) · v1.1 |
| 1 | FALTA_ENERGIA | falta de energia |
| 2 | SUBTENSAO | subtensão |
| 3 | SOBRETENSAO | sobretensão |
| 4 | OSCILACAO | oscilação |
| 5 | (sem uso) | era "retorno" na v1.0; código desconhecido vira evento genérico + log |

## 2.4 – Elementos de projeto

### 2.4.1 – Máquina de estados de uma casa (visão do 5a)

```mermaid
stateDiagram-v2
  [*] --> Normal
  Normal --> Afetada: 103/1 código c ≠ 0<br/>entra no grupo (área, c)
  Afetada --> Afetada: 103/1 código c<br/>renova na janela (move_to_end)
  Afetada --> Afetada: 103/1 código c' ≠ c<br/>muda de grupo
  Afetada --> Normal: 103/1 código 0 (v1.1)
  Afetada --> Normal: sem confirmação há > janela_ms<br/>(expira na varredura)
```

### 2.4.2 – Máquina de estados de um alarme (R1/R2)

```mermaid
stateDiagram-v2
  [*] --> SemAlarme
  SemAlarme --> Ativo: n ≥ n_min e n/N ≥ p_min<br/>emite 103/2 R1 (idAlarme novo)
  Ativo --> Pendente: casa nova entra<br/>(v1.1 alarme_cresce)
  Pendente --> Ativo: passou atualizacao_min_ms<br/>reenvia 103/2 R1 (mesmo idAlarme)
  Ativo --> SemAlarme: restabelecidas/casas ≥ p_rest<br/>emite 103/2 R2 (idAlarmeOrigem)
  Pendente --> SemAlarme: restabelecidas/casas ≥ p_rest
```

### 2.4.3 – Interfaces de usuário

O 5b tem duas formas de criar e apagar eventos. As duas chamam as mesmas funções do motor do gerador, então o resultado é idêntico.

**Página web com mapa** (`str5-gerador --web`, em `http://localhost:8050`). É a interface para quem não conhece o sistema, usada na apresentação. O operador segue 3 passos:

1. **Onde vai acontecer:** clica numa quadra do mapa e escolhe o que falha: a quadra, um dos transformadores que a atendem, o alimentador ou a subestação. A área escolhida fica destacada em amarelo. Há também os modos **círculo** (clique marca o centro, com raio ajustável) e **casas soltas** (n casas, cada uma numa quadra diferente).
2. **O que vai acontecer:** falta de energia, subtensão, sobretensão ou oscilação, e o percentual de casas da área atingidas.
3. **Criar:** as casas afetadas aparecem no mapa com a cor do evento.

A lista "Acontecendo agora" mostra os eventos ativos com o botão **Restabelecer**, e o rodapé mostra se o envio para o 5a está conectado, os pacotes por segundo e o último `seq`. Há também um seletor para rodar os roteiros prontos.

![Figura 2.4.3.1 – Página web do 5b: uma sobretensão num círculo de 300 m (868 casas) e 5 casas soltas com falta de energia. Só a sobretensão gerou alarme no CEP.](img/interface_web_5b.jpg)

**A página fica fora do caminho de tempo real.** O servidor HTTP roda em threads próprias e só chama `criar`/`apagar` do motor, que seguram a trava por microssegundos. As leituras da página (eventos ativos, casas afetadas) são cópias feitas sob a trava. O escalonador da telemetria nunca espera a página. O teste `test_pagina_aberta_nao_atrapalha_a_telemetria` coloca 4 clientes fazendo requisições sem parar enquanto o gerador envia 1.000 pkt/s e verifica que todas as casas continuam enviando no período, com distribuição uniforme e atraso máximo do escalonador abaixo de 50 ms. Com a página em uso e o 5a real, o CEP manteve ~5.000 pkt/s, latência p99 de 3,3 ms e nenhuma perda.

Proteções da página: escuta só em `127.0.0.1` por padrão; corpo das requisições limitado a 64 KiB; código, alvo e percentual validados (erro 400 com mensagem); roteiros só da pasta `config/cenarios` (nada de caminho arbitrário vindo da rede); no navegador, todo texto é inserido com `textContent`.

**Painel ao vivo e condições da rede.** Sobre o mapa, o quadro "No CEP agora" mostra, segundo a segundo nos últimos 60 s, os pacotes que o 5a recebe, o pior tempo até um alarme (com a linha do prazo de 50 ms), o tamanho da fila e os pacotes perdidos. Os dados vêm do próprio 5a: ele publica uma série por segundo num endpoint só de leitura (`cep.painel`, porta 8055), e o servidor do 5b a repassa para a página. Na seção "Condições da rede de medição", o operador escolhe a perda (0–50%), o atraso e o jitter dos pacotes entre os medidores e o concentrador, e liga ou desliga o **último suspiro** (seção 3.8). Tudo isso pode ser mudado com o sistema rodando.

![Figura 2.4.3.2 – Alimentador inteiro (1.200 casas) caído com 20% de perda na rede de medição. O CEP passa a receber ~4.000 pacotes/s, o painel mostra ~1.000 perdidos por segundo e, mesmo assim, os 40 alarmes foram abertos com p99 de 3,4 ms.](img/painel_rede_ruim.jpg)

**CLI interativa** (`str5-gerador`). Útil para quem prefere o terminal e para roteiros. Comandos: `criar <código> <alvo> [pct]`, `apagar <id|todos>`, `listar`, `areas <nível> [n]`, `info <nível> <id>`, `codigos`, `status`, `cenario <arquivo>`, `rede <perda> <atraso> <jitter>`, `suspiro on|off`, `sair`. Alvos: `quadra Q-12`, `trafo T-00012`, `alim AL-003`, `se SE-01`, `circulo <lat> <lon> <raio>`, `isoladas <n>`, `casas 10,11,12`. A forma `#k` (k-ésima área em ordem alfabética) deixa os cenários válidos tanto na base sintética quanto na BDGD.

```
5b> criar 1 trafo #12
  criado E1: código 1 (FALTA_ENERGIA) em transformador T-00012, 15 casas
5b> listar
  E1   código 1 FALTA_ENERGIA      15 casas  transformador T-00012
5b> apagar E1
```

**Mock do Módulo 3** (`str5-mock3`). Imprime cada `103/2` no terminal (NOVO / ATUALIZADO / FIM, com área, casas, raio e latência) e mantém `resultados/mapa_alarmes.html`: um mapa Leaflet de Uberlândia com um círculo por alarme (centro e `raioM`), cor por código, R3 tracejado e alarmes encerrados em cinza. A página recarrega a cada 2 s. Na apresentação, as duas páginas ficam lado a lado: numa o evento é provocado, na outra o CEP o detecta.

## 2.5 – Interfaces de comunicação e infraestrutura de TIC

*Tabela 2.5.1 – Portas e papéis (Contrato de Pacotes).*

| Receptor | Porta | Papel | Recebe |
|---|---|---|---|
| 5a · CEP | **5500** | servidor TCP (1 thread por emissor) | `1/1`, `103/1` |
| 3 · Supervisório (ou mock) | **5300** | servidor TCP | `1/1`, `103/2` |
| 5b | — | só cliente | — |

Endereços e portas ficam em `config/padrao.yaml` (`enderecos.*`) e podem ser trocados por variáveis de ambiente (`STR5__enderecos__cep__host=192.168.0.20`), o que permite rodar 5b, 5a e o Módulo 3 em máquinas diferentes. O `docker-compose.yml` sobe os três em contêineres separados numa rede própria.

# 3 – Modelagem

## 3.1 – Blocos de elementos principais (arquitetura de execução)

*Figura 3.1.1 – Threads e filas do 5a e do 5b. Setas cheias: dados; tracejadas: controle.*

```mermaid
flowchart TB
  subgraph P5b["Processo 5b (str5-gerador)"]
    direction TB
    T_CLI["thread principal<br/>CLI (cmd)"] -. criar/apagar .-> ST[("codigo_casa[]<br/>eventos ativos")]
    T_CEN["thread cenário"] -. criar/apagar .-> ST
    T_ESC["k threads escalonadoras<br/>uma faixa de casas cada<br/>passo 10 ms"] -->|lê| ST
    T_ESC -->|103/1 sem seq| Q5b[["FilaSaida<br/>(deque limitada)"]]
    Q5b --> T_TX5b["thread cliente TCP<br/>carimba seq · heartbeat 1 s<br/>reconecta 500 ms"]
  end
  subgraph P5a["Processo 5a (str5-cep)"]
    direction TB
    T_ACC["thread accept :5500"] --> T_RX["1 thread por emissor<br/>recv · split NDJSON · valida<br/>RastreadorSeq · timeout 3 s"]
    T_RX -->|put_nowait| Q5a[["queue.Queue<br/>limitada (200k)"]]
    Q5a --> T_MOT["thread motor CEP<br/>processar() + tick() 100 ms"]
    T_MOT -->|103/2| Q5a2[["FilaSaida<br/>buffer alarmes"]]
    Q5a2 --> T_TX5a["thread cliente TCP → :5300"]
    T_MET["thread métricas 5 s"] -. lê contadores .-> T_MOT
  end
  T_TX5b == "TCP 5500" ==> T_ACC
  T_TX5a == "TCP 5300" ==> M3["Módulo 3"]
```

Decisões de arquitetura, com a justificativa de tempo real de cada uma:

| Decisão | Por quê |
|---|---|
| Uma thread por emissor no receptor | Exigência do contrato. Um emissor lento ou travado não atrasa os outros. |
| Fila limitada com `put_nowait` entre rede e motor | **RT-05:** a leitura do socket nunca espera o processamento. Se a fila encher, o descarte é medido e o buffer do TCP não incha sem controle. 200 mil posições ≈ 40 s de tráfego nominal. |
| Motor em uma única thread | Sem travas no caminho crítico, o que dá determinismo (RT-06). Custo medido: ~1 µs por pacote. |
| `seq` carimbado no envio (não na criação) | O heartbeat é gerado por outra thread. Carimbar na hora do envio garante `seq` estritamente crescente no fio, então uma lacuna de `seq` significa de fato pacote perdido. |
| Reenvio com o mesmo `seq` após falha | Um pacote devolvido ao buffer não "pula" números. No receptor, vira no máximo uma duplicata (contada como fora de ordem), nunca uma perda falsa. |
| `select` + `MSG_PEEK` no cliente | O cliente detecta FIN/RST do servidor antes de mandar alarmes para uma conexão morta. |
| Escalonador do 5b em k threads (`gerador.threads`) | Divisão do trabalho em faixas, como na Prática 1. O padrão é k = 1, pelos resultados da seção 3.10. |
| Lote de até 512 linhas por `sendall` | Menos chamadas de sistema com o mesmo `TCP_NODELAY`. É o que permite 50 mil pkt/s num único núcleo. |

## 3.2 – Tabela geral de objetos (tipos de pacote)

*Tabela 3.2.1 – Objetos do campo `tipo` usados pelo Módulo 5.*

| Objeto | Nível 1 | Significado | Emissor → Receptor |
|---|---|---|---|
| **1** · sistema | **1** heartbeat | Mantém a conexão viva; 3 s sem nenhum pacote = emissor perdido | 5b → 5a; 5a → 3 |
| **103** · eventos geográficos | **1** evento básico | Telemetria de uma casa (código atual) | 5b → 5a |
| | **2** alarme CEP | Alarme correlacionado (R1 abre/cresce, R2 fim, R3 causa raiz) | 5a → 3 |

*Tabela 3.2.2 – Cabeçalho comum (todo pacote).*

| Campo | Tipo | Valores / significado |
|---|---|---|
| `tipo` | string | `"1/1"`, `"103/1"`, `"103/2"` |
| `versao` | int | `1` (continua 1 em toda a v1.x) |
| `modulo` | string | `"5a"` ou `"5b"` |
| `idOrigem` | int | `1` |
| `seq` | long | contador crescente por emissor; lacuna = pacote perdido |
| `ts` | long | instante de geração, epoch ms UTC |

*Tabela 3.2.3 – Formato do pacote 103/1 (evento geográfico básico).*

| Campo | Tipo | Significado |
|---|---|---|
| `idEvento` | string | `"5b-<n>"`, contador de eventos do gerador |
| `codigoEvento` | int | tabela 2.3.2 (0 só com a extensão v1.1) |
| `idCasa` | int | unidade consumidora |
| `quadra` | string | área geográfica, ex.: `"Q-112"` (sintética) ou `"Q-61-140"` (grade sobre a BDGD) |
| `lat`, `lon` | float | WGS84, graus decimais |
| `idTransformador` | string (opc., v1.1) | código BDGD `UNI_TR_MT` / sintético `T-00012` |
| `idAlimentador` | string (opc., v1.1) | código BDGD `CTMT` / sintético `AL-003` |

*Tabela 3.2.4 – Formato do pacote 103/2 (alarme CEP).*

| Campo | Tipo | Significado |
|---|---|---|
| `idAlarme` | string | `"5a-<execução>-<n>"`, o mesmo em cada reenvio do alarme |
| `regra` | string | `R1_CONCENTRACAO` (abre/cresce) · `R2_RESTABELECIMENTO` (fim) · `R3_CAUSA_RAIZ_TOPOLOGIA` |
| `codigoEvento` | int | código correlacionado; 0 no fim (R2) |
| `quantidadeEventos` | int | quantos `103/1` entraram no alarme até agora (cresce); no R2, quantas casas voltaram |
| `casasAfetadas` | int[] | lista acumulada de IDs de casas |
| `quadra` / `idTransformador` / `idAlimentador` | string (opc.) | a área do alarme (conforme `cep.area`) ou o nó do R3 |
| `latCentro`, `lonCentro` | float | centroide das casas afetadas |
| `raioM` | float | maior distância (haversine) do centroide a uma casa afetada |
| `tsInicio`, `tsFim` | long | primeiro e último `103/1` do episódio |
| `idAlarmeOrigem` | string (R2, v1.1) | alarme que terminou |
| `duracaoMs` | int (R2) | `tsFim − tsInicio` |
| `nivelCausa`, `idCausa` | string (R3) | `TRANSFORMADOR` / `ALIMENTADOR` / `SUBESTACAO` e o código do equipamento |
| `alarmesFilhos` | string[] (R3) | alarmes R3 de nível inferior que esta causa raiz substitui |

Exemplo real capturado no mock do Módulo 3 (encurtado):

```json
{"tipo":"103/2","versao":1,"modulo":"5a","idOrigem":1,"seq":57,"ts":1792790405000,"idAlarme":"5a-tnj2za-1","regra":"R1_CONCENTRACAO","codigoEvento":1,"quantidadeEventos":9,"casasAfetadas":[31,32,33,34,35,36,37,38,40],"latCentro":-18.917017,"lonCentro":-48.2606312,"raioM":36.2,"tsInicio":1792790400000,"tsFim":1792790404800,"quadra":"Q-2"}
```

## 3.3 – Fluxo geral de mensagens

*Figura 3.3.1 – Sequência 5b → 5a → 3 para um transformador que cai e volta.*

```mermaid
sequenceDiagram
  autonumber
  participant G as 5b Gerador
  participant C as 5a CEP
  participant S as Módulo 3
  G->>C: conecta TCP :5500 (TCP_NODELAY)
  C->>S: conecta TCP :5300
  loop a cada 1 s
    G-->>C: 1/1 heartbeat
    C-->>S: 1/1 heartbeat
  end
  Note over G: operador: criar 1 trafo T-00012
  loop casas do trafo reportando ao longo do minuto
    G->>C: 103/1 codigoEvento=1 (casa k)
  end
  Note over C: n/N ≥ 30% e n ≥ 5 na janela
  C->>S: 103/2 R1 idAlarme=5a-x-7 (9 casas)
  G->>C: 103/1 codigoEvento=1 (casas novas)
  C->>S: 103/2 R1 idAlarme=5a-x-7 (15 casas) — mesmo id, ≤ 1/s
  Note over C: estável por 1 período
  C->>S: 103/2 R3 nivelCausa=TRANSFORMADOR idCausa=T-00012
  Note over G: operador: apagar E1
  loop casas voltando
    G->>C: 103/1 codigoEvento=0
  end
  Note over C: ≥ 90% das casas do alarme voltaram
  C->>S: 103/2 R2 idAlarmeOrigem=5a-x-7, duracaoMs
  C->>S: 103/2 R2 idAlarmeOrigem=(alarme R3)
```

## 3.4 – Modelagem detalhada dos recursos

### 3.4.1 – Envio da telemetria (5b)

As N casas são embaralhadas uma única vez (semente fixa) e a casa na posição j envia no instante `j · T / N`, com T = 60 s / fator de aceleração. O escalonador acorda a cada 10 ms e envia os `103/1` "devidos" desde o último passo (`devidos = ⌊(agora − t0)/T · N⌋`). Com 300 mil casas, isso dá ≈ 50 pacotes por passo, ou seja, 5.000 pkt/s constantes, sem rajada no segundo zero. Como a ordem é embaralhada, casas vizinhas não enviam juntas, como acontece com medidores reais. Se o processo atrasar, o passo seguinte compensa sem acumular "dívida de sono".

*Figura 3.4.1.1 – Diagrama temporal: 15 casas de um transformador reportando ao longo do período após a falha.*

```mermaid
gantt
  title Casas do trafo T-00012 após a falha em t=0 (T = 60 s, janela = 120 s)
  dateFormat ss
  axisFormat %S s
  section Falha
  trafo cai                         :milestone, 00, 0s
  section Casas reportando código 1
  casas 1-4                          :a1, 00, 16s
  casas 5-9 (9ª completa o limiar de 30%) :crit, a2, 16, 20s
  casas 10-15 (reenvios do mesmo idAlarme) :a3, 36, 24s
  section 5a
  103/2 R1 emitido (≤ 3 ms após a 9ª)   :milestone, 36, 0s
  R3 candidato → confirmado após 1 período :r3, 36, 24s
```

### 3.4.2 – Janela deslizante e expiração

Cada casa afetada fica num `OrderedDict` global, em ordem de última confirmação. Toda vez que a casa reporta o mesmo código, ela vai para o fim (`move_to_end`, O(1)). A varredura do `tick` (a cada 100 ms) olha só a **cabeça** da fila e remove enquanto `ultimo_ms < agora − janela`. O custo é proporcional às casas que expiraram, não ao total.

```mermaid
flowchart LR
  subgraph OD["afetadas (OrderedDict) — mais antiga → mais recente"]
    c7["casa 7<br/>t=10 s"] --> c3["casa 3<br/>t=31 s"] --> c9["casa 9<br/>t=58 s"] --> c1["casa 1<br/>t=119 s"]
  end
  T["tick em t=135 s<br/>limite = 135 − 120 = 15 s"] -->|remove| c7
  T -.->|para aqui: 31 ≥ 15| c3
```

## 3.5 – Algoritmos

### 3.5.1 – Motor CEP: estruturas de dados

| Estrutura | Conteúdo | Operações |
|---|---|---|
| `afetadas: OrderedDict[idCasa → (grupo, último_ms)]` | casas com código ≠ 0 dentro da janela | inserir, renovar, remover e expirar em O(1) amortizado |
| `grupos: dict[(área, código) → Grupo]` | casas do grupo `{id → (lat, lon)}`, nº de eventos, `tsInicio`/`tsFim`, alarme ativo | criado na 1ª casa; **apagado** quando fica vazio e sem alarme (memória limitada) |
| `Alarme` | casas acumuladas, `ainda_afetadas` (contador incremental), somas de lat/lon, `pendente` | centroide em O(1); raio O(n) só ao emitir |
| `Populacao` | N casas por área (base BDGD/sintética e/ou aprendida pela telemetria código 0) | O(1) |
| `TopologiaCEP` (R3) | `afetadas[(trafo, código)]`, árvore trafo → alimentador → subestação, candidatas a raiz | ganchos O(1); avaliação no tick só dos códigos que mudaram |

### 3.5.2 – R1_CONCENTRACAO (obrigatória) e justificativa do limiar

```text
procedimento PROCESSAR(p: 103/1, agora):
    área ← p[cep.area]                        # quadra (padrão) | idTransformador | idAlimentador
    se área ausente: ignorados++ ; retorna
    atual ← afetadas.get(p.idCasa)
    se atual ≠ nulo e atual.grupo ≠ (área, p.codigo):
        REMOVER(p.idCasa, atual)              # mudou de código / voltou ao normal
        atual ← nulo
    se p.codigo = 0: retorna                  # restabelecimento explícito (v1.1)
    g ← grupos[(área, p.codigo)] (cria se não existe; tsInicio ← p.ts)
    g.eventos++ ; g.tsFim ← máx(g.tsFim, p.ts)
    se atual = nulo:
        afetadas[p.idCasa] ← (g, agora) ; g.casas[p.idCasa] ← (p.lat, p.lon)
        se g.alarme ≠ nulo: ENTROU_NO_ALARME(g.alarme, p)    # alarme que cresce
    senão:
        atual.último ← agora ; afetadas.move_to_end(p.idCasa)
    se g.alarme ≠ nulo: TALVEZ_REENVIAR(g, agora)
    senão se CONDICAO_R1(|g.casas|, área):
        g.alarme ← novo Alarme(id = "5a-<execução>-<n>", casas = cópia de g.casas)
        EMITIR 103/2 {regra: R1, casasAfetadas, centroide, raioM, tsInicio, tsFim}

função CONDICAO_R1(n, área):
    se n < n_min: retorna FALSO                       # piso absoluto (casas isoladas)
    se modo = absoluto: retorna VERDADEIRO
    N ← populacao(área)
    se N desconhecido: retorna VERDADEIRO (loga uma vez: cai para o modo absoluto)
    retorna n / máx(N, n) ≥ p_min
```

**Parâmetros padrão:** modo proporcional, `p_min = 0,30`, `n_min = 5`, `janela = 120 s`.

**Por que proporcional.** O que caracteriza uma causa comum é a *fração* da área afetada, não o número absoluto. Um limiar absoluto de 9 casas seria 30% de uma quadra residencial de 30 casas, mas só 4% de uma quadra com prédio de 200 apartamentos. Nesse prédio, 9 casas com problemas individuais simultâneos seriam um falso positivo. O denominador N vem da própria base (BDGD ou sintética) ou é aprendido da telemetria das casas normais (extensão v1.1).

**Por que p_min = 30%.** Na base sintética, cada quadra tem 2 transformadores de 15 casas. A falha de um transformador afeta 50% da quadra, e a de um alimentador, 100%. Na BDGD, um transformador MT/BT urbano atende tipicamente de 10 a 40 UCs, e a célula de 100 m contém em geral 1 a 3 transformadores. Com 30%, qualquer falha de transformador cruza o limiar com folga. Além disso, o alarme dispara quando ~60% das casas do transformador já reportaram (0,30 × 30 / 15), ou seja, cerca de 36 s após a falha no pior caso, com telemetria de 60 s.

**Por que o piso n_min = 5 (casas isoladas não alarmam).** Suponha que cada casa tenha, de forma independente, probabilidade q de estar com um problema *individual* dentro da janela de 2 minutos. Mesmo com um q pessimista de 1% (um problema individual a cada 3 horas por casa, muito acima da realidade), a probabilidade de uma quadra de 30 casas cruzar o limiar só por acaso é

$$P(X \ge 9) = \sum_{k=9}^{30} \binom{30}{k} q^k (1-q)^{30-k} \approx \binom{30}{9}\,10^{-18} \approx 1{,}4 \times 10^{-11}.$$

Multiplicado pelas ~10 mil quadras de Uberlândia e por 720 janelas por dia, o resultado ainda é < 10⁻⁴ falsos alarmes por dia. Para quadras muito pequenas (N = 3, por exemplo), onde uma única casa já seria 33%, o piso de 5 casas impede o alarme. O teste "50 casas com falta em 50 quadras diferentes" garante isso na prática.

**Por que janela = 120 s (2 períodos).** A janela precisa cobrir pelo menos um período inteiro de telemetria, senão as primeiras casas expirariam antes das últimas reportarem. Dois períodos toleram **um** pacote perdido por casa sem que ela saia do alarme. No modo v1.0, sem código 0, isso também define o tempo máximo de detecção do restabelecimento: 2 min.

**Configuração.** Tudo isso está em `cep.r1.*` e `cep.janela_ms`, e pode ser mudado com `--set cep.r1.p_min=0.5` sem tocar no código.

### 3.5.3 – Alarme que cresce (v1.1)

```text
procedimento ENTROU_NO_ALARME(a, p):
    se p.idCasa ∉ a.casas: a.casas ∪= {p.idCasa} ; a.somas += (lat, lon) ; a.pendente ← VERDADEIRO
    a.ainda_afetadas++

procedimento TALVEZ_REENVIAR(g, agora):        # também chamado pelo tick a cada 100 ms
    se alarme_cresce e g.alarme.pendente e agora − g.alarme.último_envio ≥ atualizacao_min_ms:
        EMITIR 103/2 {R1, mesmo idAlarme, casasAfetadas acumuladas, quantidadeEventos, área atualizada}
```

A agregação (no máximo 1 reenvio por segundo por alarme) evita que um alimentador com 1.200 casas gere 1.200 pacotes. O Módulo 3 une as `casasAfetadas` pelo `idAlarme` e fica com os demais campos do maior `seq`.

### 3.5.4 – R2_RESTABELECIMENTO

```text
procedimento REMOVER(casa, estado):             # código 0, troca de código ou expiração
    afetadas.remove(casa) ; g ← grupos[estado.grupo] ; g.casas.remove(casa)
    se g.alarme ≠ nulo e casa ∈ g.alarme.casas:
        g.alarme.ainda_afetadas−−
        se (|g.alarme.casas| − ainda_afetadas) / |g.alarme.casas| ≥ p_restabelecimento:
            ENCERRAR(g)                           # 103/2 R2 {idAlarme novo, codigoEvento 0,
                                                  #   idAlarmeOrigem, duracaoMs, casasAfetadas}
    se g vazio e sem alarme: apaga g              # memória limitada
```

`p_restabelecimento = 0,90` cria **histerese**: o alarme abre com 30% e só fecha quando restam ≤ 10%. Assim ele não "pisca" se algumas casas oscilarem perto do limiar. Uma casa que continua sem energia depois do fim pode abrir um alarme novo se a condição voltar a valer.

### 3.5.5 – R3_CAUSA_RAIZ_TOPOLOGIA (extra)

```text
caído(trafo t, c)        ⟺ afetadas(t,c) ≥ mín(n_min, N_t)  e  afetadas(t,c)/N_t ≥ p_min
caído(alimentador a, c)  ⟺ |{t ∈ filhos(a) : caído(t,c)}| / |filhos(a)| ≥ p_min_filhos (0,6)
caída(subestação s, c)   ⟺ |{a ∈ filhos(s) : caído(a,c)}| / |filhos(s)| ≥ p_min_filhos
raiz(x)                  ⟺ caído(x) e nenhum ancestral de x está caído

a cada tick, para cada código c que mudou:
    para cada raiz x: candidata[x] ← candidata[x] ou agora
        se agora − candidata[x] ≥ confirmacao_ms (1 período):
            filhos ← alarmes R3 ativos de descendentes de x      # são "engolidos"
            EMITIR 103/2 R3 {nivelCausa, idCausa, casasAfetadas sob x, alarmesFilhos: filhos}
    candidatas que deixaram de ser raiz antes de confirmar: descartadas (nunca emitidas)
    alarme R3 cujo nó deixou de estar caído: EMITIR 103/2 R2 {idAlarmeOrigem}
```

**Confirmação de 1 período.** Quando um alimentador cai, as casas reportam ao longo de 60 s. Sem espera, cada transformador viraria "raiz" por alguns segundos antes de 60% deles caírem. O teste da demo mostrou isso: 60 alarmes R3 de transformador antes de 1 de alimentador. Esperar 1 período garante que todas as casas do equipamento já reportaram. O resultado é **um** diagnóstico, com um atraso que não afeta o alarme rápido (o R1 continua saindo em milissegundos).

### 3.5.6 – Complexidade

| Operação | Custo | Medido (Apple M5, Python 3.12) |
|---|---|---|
| Decodificar + validar `103/1` | O(campos) | 9,5 µs/pacote (com recodificação) |
| `processar()` no motor | O(1) amortizado | 1,1 µs/pacote |
| Expiração | O(casas expiradas) | — |
| Emitir `103/2` | O(n) n = casas do alarme (raio + ordenação) | ≤ 1 ms para 1.200 casas |
| R3 (tick) | O(trafos afetados) por código alterado | — |

## 3.6 – Planos de testes e resultados

### 3.6.1 – Testes automatizados (`uv run pytest`)

| Arquivo | O que verifica |
|---|---|
| `test_contrato.py` (T-contrato) | exemplos do contrato válidos; JSON inválido, cabeçalho incompleto, tipos errados, objeto aninhado → erro; tipo e campo desconhecidos aceitos; NDJSON em uma linha; `seq` crescente; lacunas, atrasos e reinício de `seq`; tabela de códigos; precedência da configuração |
| `test_rede.py` (T-rede) | TCP em ordem com heartbeat intercalado e `seq` crescente; cliente antes do servidor (buffer + reconexão); servidor cai e volta sem perder pacote; JSON inválido não derruba e timeout de 3 s fecha; linha gigante descartada; fragmentação UDP ≤ 1.400 B; UDP loopback |
| `test_gerador.py` (T-gerador) | divisão em faixas; 2, 4 e 8 threads sem repetir nem falhar casas; mutex nos contadores; base sintética e hierarquia; CSV ida e volta; sobreposição de eventos; % e casas isoladas; envio uniforme (baldes de 100 ms); modo v1.0; cenário roteirizado com passo inválido |
| `test_cep_motor.py` (T-motor) | R1 proporcional (dispara no limiar e uma vez só); R1 absoluto; piso; casas isoladas e códigos misturados não disparam; centroide e raio; alarme que cresce agregado; v1.0 sem reenvio; R2 por código 0 e por expiração; fim desligado; janela deslizante; troca de código; área por transformador; 103/2 válidos |
| `test_cep_topologia.py` (T-topologia) | escalada transformador → alimentador → subestação com `alarmesFilhos`; R2 do R3; confirmação evita trafos intermediários; trafo sozinho confirmado após 1 período |
| `test_web.py` (T-web) | página e rotas da API; clique escolhe a quadra mais próxima; condições da rede e último suspiro pela página; painel sem 5a não quebra; criar (trafo, círculo, isoladas), listar, casas afetadas (amostradas), restabelecer; entradas inválidas recusadas (código 0 ou fora da tabela, área inexistente, pct, JSON inválido, corpo > 64 KiB, roteiro fora da pasta); **4 clientes martelando a API não atrasam a telemetria** |
| `test_rede_simulada.py` (T-rede-simulada) | sem falhas repassa na hora; perda de ~20% vira lacuna de `seq` no receptor; atraso e jitter dentro da faixa; reconfiguração em execução; valores inválidos recusados |
| `test_tempo_real.py` (T-tempo-real) | registro de C, R e J; perda de prazo; utilização; histograma; limite de resposta com bloqueio do GIL convergindo para o valor calculado à mão |
| `test_bdgd.py` (T-bdgd) | leitura direto de dentro do `.gdb.zip` (sem extrair); `.gdb` com esquema V11 de 2025 (sem `COD_ID` nas UCs, `MUN` texto, SIRGAS 2000), filtro por município também nos postes e trafos: modo UC (poste), UC sem poste vai para o trafo, outro município e UC desligada filtrados; modo transformador usa a contagem de UCs; amostragem por transformador inteiro |
| `test_integracao.py` | **3 processos pela rede** (TCP e UDP): cenário com transformador, 5 isoladas e quadra com subtensão → exatamente 2 alarmes R1, R2 apontando para o alarme certo, R3 = transformador correto, 0 perdas |
| `test_mock3.py` | união de `casasAfetadas` pelo `idAlarme` e fim de alarme como o Módulo 3 deve fazer; mapa HTML não executa conteúdo vindo da rede (`idAlarme` malicioso é escapado) |
| `test_robustez.py` | 5a morto com SIGKILL e religado; lixo na porta 5500; mock do 3 fora durante um evento → alarme entregue do buffer quando ele volta; gerador sobrevive; `idAlarme` não colide entre execuções |

Resultado: **96 testes, todos passando** (`uv run pytest`, ~60 s).

### 3.6.2 – Teste de robustez (resumo)

| Situação | Comportamento observado |
|---|---|
| 5a morto (SIGKILL) com o 5b enviando | 5b detecta, loga `conexao_perdida`, tenta a cada 500 ms, guarda os pacotes no buffer e reconecta sozinho quando o 5a volta |
| Módulo 3 fora durante um evento novo | o alarme fica no buffer do 5a (`saida_pendentes` > 0) e é entregue ao reconectar |
| JSON inválido / bytes não UTF-8 / cabeçalho incompleto | `pacote_invalido_descartado` no log, a conexão segue, contador `invalidos` |
| Tipo `999/1` ou campo desconhecido | ignorado (contador `desconhecidos`), sem erro |
| Emissor silencioso por 3 s | `emissor_perdido motivo=timeout_sem_pacote`, socket fechado |
| Linha sem `\n` maior que 1 MiB | descartada (proteção de memória) |

### 3.6.3 – Teste de carga (`scripts/teste_carga.py`)

Configuração: 300 mil casas sintéticas, 5b, 5a e mock do 3 em processos separados no mesmo computador (localhost). Cenário `config/cenarios/carga.yaml`: um alimentador inteiro cai (40 quadras), 20 casas isoladas, 2 transformadores com sub e sobretensão; depois o alimentador é restabelecido. O "nível" multiplica a taxa de telemetria (fator de aceleração): 1x = 5.000 pkt/s nominais.

*Tabela 3.6.3.1 – Resultados do teste de carga (300 mil casas, Apple M5, Python 3.12, localhost). Cada nível dura 240 s de planta e recebe ~1,2 milhão de `103/1`.*

| Nível | Casas | Taxa nominal (pkt/s) | Recebidos | Taxa média (pkt/s) | Perdidos (seq) | Descartes fila | Fila pico | Lat. alarme p50/p99/máx (ms) | Ponta a ponta p99/máx (ms) | Alarmes R1 / R2 | RSS pico (MB) | CPU 5a |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1x TCP | 300.000 | 5.000 | 1.200.289 | 4.972 | 0 | 0 | 326 | 1.561/2.774/2.774 | 2/13 | 42 / 41 | 211.7 | 13.1% |
| 4x TCP | 300.000 | 20.000 | 1.200.290 | 19.720 | 0 | 0 | 439 | 2.206/4.27/4.27 | 1/3 | 42 / 41 | 206.8 | 22.0% |
| 10x TCP | 300.000 | 50.000 | 1.200.618 | 47.920 | 0 | 0 | 653 | 3.712/7.826/7.826 | 3/7 | 42 / 41 | 236.2 | 46.2% |
| 1x UDP | 300.000 | 5.000 | 1.200.284 | 4.982 | 0 | 0 | 115 | 1.002/3.157/3.157 | 2/4 | 42 / 46 | 210.5 | 28.9% |

Notas: "Lat. alarme" é medida dentro do 5a, do instante em que chegou o `103/1` que completou a condição R1 até o `103/2` ser entregue ao socket (`perf_counter`, mesmo relógio). "Ponta a ponta" vai do `ts` do `103/2` até a chegada no mock do Módulo 3. "Alarmes R2" conta pacotes: no UDP, o R2 do alimentador (1.200 casas) é dividido em vários datagramas de ≤ 1.400 bytes com o mesmo `idAlarme`. Nos três níveis TCP, o R3 apontou as mesmas 3 causas raízes (o alimentador e os 2 transformadores). A latência a 10x varia entre execuções: numa execução anterior, o p99 foi 54 ms, ainda abaixo do limite de 100 ms.

*Figura 3.6.3.1 – Latência p99 do alarme (ms) por carga recebida (mil pkt/s), TCP.*

```mermaid
xychart-beta
  title "Latência p99 do alarme × carga (TCP, 300 mil casas)"
  x-axis "carga recebida (mil pkt/s)" [5, 20, 48]
  y-axis "p99 (ms)" 0 --> 60
  bar [2.8, 4.3, 7.8]
  line [50, 50, 50]
```

(A linha em 50 ms é o requisito RT-02.)


**Leitura dos resultados:**

- **RT-01 (vazão sem perda):** atendido. Nenhuma lacuna de `seq` nem descarte em nenhum nível, até **10x** a carga nominal (~48 mil pkt/s).
- **RT-02 (≤ 50 ms p99):** atendido com folga na carga nominal (p99 = 2,8 ms). A 10x, o p99 ficou em 7,8 ms nesta execução e em 54 ms na pior execução observada, ainda abaixo do limite absoluto de 100 ms.
- **RT-03 (ponta a ponta ≤ 200 ms):** atendido em todos os níveis.
- **RT-06 (determinismo):** o mesmo número de alarmes R1, R2 e R3 em todos os níveis.
- **RT-08 (memória):** RSS de pico entre 207 e 236 MB com 300 mil casas, abaixo de 256 MB. A maior parte é a base de 300 mil casas carregada para a população e a árvore do R3. O estado dinâmico do motor volta a ~0 depois dos restabelecimentos (2 grupos no fim).
- **CPU:** na carga nominal o 5a usa ~13% de um núcleo, e ~46% a 10x. Python é suficiente com folga; não foi necessário trocar de linguagem.

## 3.7 – Análise de tempo real

Esta seção trata o 5a e o 5b como um conjunto de **tarefas de tempo real**, no modelo clássico da disciplina: cada tarefa τᵢ tem período (ou separação mínima) Tᵢ, prazo relativo Dᵢ e tempo de execução Cᵢ. O monitor de tarefas (`str5/tempo_real.py`) registra, em **todas as ativações**, a liberação r, o início s e o término f:

- **tempo de execução** C = f − s;
- **tempo de resposta** R = f − r, que inclui a espera na fila e a disputa pela CPU/GIL;
- **jitter de liberação** J = s − r, o atraso para começar;
- **perda de prazo** quando R > D.

O pior C observado é a estimativa de WCET por medição. Cada registro custa ~1 µs, e o monitor fica ligado em operação normal (`tempo_real.monitorar`).

*Tabela 3.7.1 – Tarefas do Módulo 5.*

| Tarefa | Processo | Tipo | Liberação | T | D | Por que esse prazo |
|---|---|---|---|---|---|---|
| `escalonador_5b` | 5b | periódica | a cada passo | 10 ms | 10 ms | precisa terminar antes do próximo passo, senão a telemetria acumula atraso |
| `heartbeat_5b` / `heartbeat_5a` | 5b / 5a | periódica | a cada 1 s | 1 s | 1 s | contrato: 1/1 a cada 1 s; 3 s sem pacote = emissor perdido |
| `processar_103_1` | 5a | esporádica | chegada do pacote no socket | 0,2 ms (5.000/s) | 50 ms | RT-02: o 103/1 que completa a regra precisa virar alarme em até 50 ms |
| `tick_cep` | 5a | periódica | a cada 100 ms | 100 ms | 100 ms | expiração da janela, reenvios e R3 não podem acumular |
| `cadeia_alarme` | 5a | esporádica | 103/1 que completa a R1 | — | 50 ms | medição de cadeia (RT-02): do gatilho ao 103/2 no socket |

**Resultados medidos** (`scripts/experimentos.py tempo_real`: 300 mil casas em tempo real, ~5.000 pkt/s, cenário de carga com um alimentador caindo e voltando):

#### Tarefas medidas (300 mil casas, carga nominal ≈ 5.000 pkt/s, 241 s, GIL padrão de 5 ms)

| Processo | Tarefa | Tipo | T (ms) | D (ms) | Ativações | C p50 / p99 / máx (ms) | J p99 / máx (ms) | R p99 / máx (ms) | Perdas de prazo | U medida |
|---|---|---|---|---|---|---|---|---|---|---|
| 5a | `cadeia_alarme` | esporadica | — | 50 | 82 | 1,689 / 3,006 / 3,01 | 0,00 / 0,00 | 3,01 / 3,01 | 0 | 0,06% |
| 5a | `heartbeat_5a` | periodica | 1.000,0 | 1.000 | 243 | 0,060 / 0,313 / 0,67 | 10,05 / 10,77 | 10,13 / 10,82 | 0 | 0,01% |
| 5a | `processar_103_1` | esporadica | 0,2 | 50 | 1.200.019 | 0,002 / 0,007 / 2,41 | 2,59 / 6,75 | 2,58 / 6,75 | 0 | 1,03% |
| 5a | `tick_cep` | periodica | 100,0 | 100 | 2.446 | 0,099 / 1,086 / 4,93 | 5,22 / 14,52 | 5,89 / 14,75 | 0 | 0,26% |
| 5b | `escalonador_5b` | periodica | 10,0 | 10 | 24.001 | 0,417 / 0,644 / 5,21 | 4,21 / 11,61 | 4,69 / 11,96 | 1 | 3,86% |
| 5b | `heartbeat_5b` | periodica | 1.000,0 | 1.000 | 239 | 0,056 / 0,921 / 1,32 | 3,10 / 3,39 | 3,31 / 3,97 | 0 | 0,01% |

Utilização medida total: **5a = 1,4%**, **5b = 3,9%** de um núcleo.

#### Limite de tempo de resposta (5a)

| Tarefa (5a) | C máx (ms) | B = (n−1)·GIL (ms) | Interferência | **Limite R (ms)** | R máx medido (ms) | D (ms) | Escalonável? |
|---|---|---|---|---|---|---|---|
| `heartbeat_5a` | 0,67 | 10,0 | 1,51 | **12,19** | 10,82 | 1.000 | sim |
| `processar_103_1` | 2,41 | 10,0 | 1,40 | **13,81** | 6,75 | 50 | sim |
| `tick_cep` | 4,93 | 10,0 | 0,87 | **15,81** | 14,75 | 100 | sim |

#### Distribuição do tempo de resposta de `processar_103_1`

```mermaid
xychart-beta
  title "processar 103/1: tempo de resposta (300 mil casas)"
  x-axis "tempo de resposta (ms)" ["0.1–0.2", "0.2–0.5", "0.5–1", "1–2", "2–5", "5–10"]
  y-axis "% das ativações" 0 --> 74
  bar [0.002, 2.6, 14.459, 64.631, 18.304, 0.004]
```

#### Efeito do intervalo de troca do GIL

| Intervalo do GIL | `processar_103_1` R p99 / máx (ms) | `tick_cep` J p99 / máx (ms) | `cadeia_alarme` R p99 / máx (ms) | U total 5a |
|---|---|---|---|---|
| 5 ms | 2,58 / 6,75 | 5,22 / 14,52 | 3,01 / 3,01 | 1,4% |
| 1 ms | 2,60 / 14,84 | 5,05 / 10,07 | 3,01 / 3,01 | 1,5% |

**Leitura dos resultados:**

- **Utilização.** O 5a ocupa só ~1,4% de um núcleo, e o 5b ~3,9%. Pela teoria de escalonamento, com utilização tão baixa o sistema tem folga enorme. O teste de carga (seção 3.6.3) confirma: sem perda até 10x a carga.
- **Limite de tempo de resposta (RTA).** Threads Python não têm prioridade fixa: o GIL passa de uma thread a outra em rodízio, a cada 5 ms. Por isso a análise usa um **bloqueio** B = (n − 1) × 5 ms, com n = 3 threads com trabalho contínuo no 5a (recepção, motor e envio), e soma a interferência de todas as outras tarefas: R = C + B + Σ ⌈R/Tⱼ⌉·Cⱼ, iterado até convergir. Para a própria tarefa usa-se o C máximo; para a interferência, o C p99 (um pico raro, como o coletor de lixo, multiplicado por 5.000 ativações/s não teria sentido físico). **Todas as tarefas do 5a têm limite abaixo do prazo**, e todos os máximos medidos ficaram abaixo do limite calculado. Isso confirma que o modelo é conservador.
- **Por que `processar_103_1` leva ~1–2 ms, se ele executa em 7 µs.** O C p99 é 7 µs, mas 64% das respostas ficam entre 1 e 2 ms. A diferença é **espera**, não execução: o 5b manda os pacotes em lotes a cada 10 ms. A thread de recepção decodifica o lote inteiro enquanto segura o GIL, e só então o motor processa a fila. O histograma mostra exatamente esse efeito do bloqueio B. Mesmo assim, o pior caso (6,75 ms) é 7 vezes menor que o prazo de 50 ms.
- **A perda de prazo do escalonador do 5b.** Em 24.001 ativações, o `escalonador_5b` passou do prazo de 10 ms **uma vez** (11,96 ms; 0,004%). A causa é o jitter de liberação: o sistema operacional ou o GIL acordaram a thread 11,6 ms atrasada. O escalonador é uma tarefa de **tempo real brando**: os envios devidos saem no passo seguinte, então uma casa envia ~12 ms depois do planejado num período de 60 s, sem efeito na detecção. A cadeia que importa, o caminho do evento ao alarme no 5a, não teve nenhuma perda de prazo. Esse é o tipo de distinção entre tempo real crítico e brando que o projeto precisa explicitar: o que é crítico (5a) foi provado escalonável, e o que é brando (5b) tem a taxa de perda medida.
- **Intervalo de troca do GIL.** Reduzir de 5 ms para 1 ms diminuiu o jitter máximo do `tick_cep` (14,5 → 10,1 ms), mas **piorou** o pior tempo do `processar_103_1` (6,8 → 14,8 ms), por causa de trocas de contexto mais frequentes, sem mudar o p99. O padrão de 5 ms foi mantido. O parâmetro continua configurável (`tempo_real.gil_switch_ms`) e entra na análise como B.


## 3.8 – Rede de medição ruim e último suspiro

**Rede de medição ruim.** Em medição inteligente real, os medidores falam com o concentrador por rádio (RF mesh) ou pela própria rede elétrica (PLC), e pacotes se perdem ou atrasam. O simulador (`str5/rede/simulacao.py`) fica entre as casas e o envio do 5b:

- **perda:** o 103/1 some, mas consome um número de `seq`, então o 5a vê a lacuna e contabiliza a perda;
- **atraso e jitter:** o 103/1 espera numa fila temporizada antes de sair.

Os parâmetros podem ser mudados com o sistema rodando, pela página ou pela CLI.

**Último suspiro (*last gasp*).** Medidores reais têm um capacitor que guarda energia suficiente para mandar um aviso no instante em que a energia cai. No 5b, esse modo (`gerador.envio_imediato_na_mudanca`, ou a chave na página) faz cada casa enviar o 103/1 assim que muda de estado. Ele vale também na volta da energia, o "primeiro suspiro", e não substitui a telemetria periódica.

**Experimento** (`scripts/experimentos.py deteccao`): 5 quadras inteiras caem juntas e voltam 240 s depois. Para cada condição, mede-se o tempo do evento até o primeiro R1 do alarme daquela quadra (detecção) e do restabelecimento até o R2 (restabelecimento). Também se contam os fins prematuros (R2 antes de a energia voltar) e os alarmes indevidos (R1 em quadras sem evento).

Tempos em **segundos de planta** (tempo real da cidade: o experimento roda acelerado 10x e os tempos medidos são multiplicados por 10). 30 mil casas; 5 quadras inteiras caem juntas e voltam 240 s depois. No caso de atraso, os 200 ± 100 ms acelerados equivalem a 2 ± 1 s de planta.

| Condição | Quadras detectadas | Detecção média / máx (s) | Restabelecimento médio / máx (s) | Fins prematuros | Alarmes indevidos | Pacotes perdidos (5a) | p99 do alarme (ms) |
|---|---|---|---|---|---|---|---|
| perda 0% | 5/5 | 15,1 / 21,5 | 50,7 / 55,4 | 0 | 0 | 0 | 3,02 |
| perda 10% | 5/5 | 15,7 / 21,5 | 60,0 / 65,9 | 0 | 0 | 23.938 | 2,77 |
| perda 20% | 5/5 | 19,1 / 31,4 | 77,9 / 97,2 | 0 | 0 | 48.193 | 3,08 |
| perda 30% | 5/5 | 19,6 / 29,2 | 91,1 / 102,7 | 0 | 0 | 72.269 | 2,47 |
| perda 50% | 5/5 | 26,4 / 45,0 | 100,8 / 117,2 | 0 | 0 | 120.149 | 2,00 |
| atraso 2 s ± 1 s | 5/5 | 17,2 / 23,3 | 52,8 / 56,9 | 0 | 0 | 0 | 0,89 |
| último suspiro | 5/5 | 0,0 / 0,1 | 0,0 / 0,1 | 0 | 0 | 0 | 4,33 |
| último suspiro + perda 20% | 5/5 | 0,0 / 0,0 | 28,6 / 46,2 | 0 | 0 | 48.259 | 2,72 |

**Leitura dos resultados:**

- **Sem perda**, a detecção leva em média 15 s, porque a R1 precisa de 30% das 30 casas (9 casas), e elas reportam espalhadas no minuto. O restabelecimento leva ~51 s, porque a R2 precisa de 90% das casas de volta. São tempos da **planta** (a telemetria de 1/min), não do processamento: o p99 do alarme ficou em ~3 ms em todos os casos.
- **Com perda, o sistema degrada de forma graciosa.** Mesmo com **50%** dos pacotes perdidos, as 5 quadras foram detectadas, no máximo em 45 s, dentro de um período de telemetria, sem nenhum alarme indevido e sem nenhum fim prematuro. A janela de 2 períodos (120 s) é o que segura isso: uma casa só sai do alarme se perder duas telemetrias seguidas. Com 50% de perda isso acontece com 25% das casas, mas a regra de fim exige 90% de volta. O restabelecimento fica mais lento (até 117 s), porque o pacote de "voltei" também se perde.
- **O contador de perdas bate exatamente com o simulador.** Em todas as condições, as lacunas de `seq` vistas pelo 5a são **idênticas** ao número de pacotes descartados pelo 5b (ex.: 120.149 e 120.149 com 50% de perda). Isso valida a detecção de perdas do contrato pelo `seq`.
- **Atraso de 2 ± 1 s** soma ~2 s à detecção, como esperado, sem outro efeito.
- **Último suspiro: detecção em 0,1 s em vez de 15 s**, e restabelecimento também imediato. É a diferença entre o tempo da planta e o tempo de processamento: com o aviso imediato, o tempo total vira só o tempo do CEP, que é de milissegundos. Com 20% de perda, o último suspiro ainda detecta tudo na hora, porque 80% dos avisos chegam e só 30% são necessários. Já os "voltei" perdidos são cobertos pela telemetria seguinte, e o restabelecimento médio fica em 29 s.


## 3.9 – Base real de Uberlândia (BDGD)

A base foi preparada com `str5-bdgd` a partir da BDGD da **Cemig-D, data-base 31/12/2025 (V11)**, baixada dos dados abertos da ANEEL (arquivo `Cemig-D_4950_2025-12-31_V11_20260821-0106.gdb.zip`, 3,97 GB compactado e ~16 GB descompactado). O geodatabase é lido **direto de dentro do zip** pelo sistema de arquivos virtual do GDAL (`/vsizip/`), sem extrair, e a preparação de Uberlândia levou cerca de 1 minuto.

*Tabela 3.9.1 – Base real gerada (`dados/base_uberlandia.csv`, 28 MB).*

| Item | Valor |
|---|---|
| UCs de baixa tensão de Uberlândia (`UCBT_tab`, `MUN = 3170206`) | 406.607 |
| UCs ativas usadas como casas | **362.549** (99,998% posicionadas pelo poste real) |
| Transformadores MT/BT (`UNTRMT`) | **11.486** com casas (12.517 no município) |
| Alimentadores (`CTMT`) | **73** |
| Subestações | **11** |
| Células de 100 m ("quadras") | 18.435 |
| Taxa de telemetria resultante | ~6.000 `103/1` por segundo |

Observações sobre o esquema real, que diferem do Manual da BDGD e foram tratadas no script: na versão de 2025 a tabela `UCBT_tab` **não tem `COD_ID`** (o `idCasa` é gerado na preparação); o código do município é texto; e, no driver OpenFileGDB, um filtro `MUN = '...'` só funciona se a coluna `MUN` também for lida. O teste `test_bdgd.py` reproduz esse esquema, incluindo a leitura de dentro do zip.

**Funcionamento com a base real.** Com a base real (362.549 casas, tempo real, sem aceleração) o 5a recebeu ~6.000 pacotes/s sem perda. Derrubando pela página o alimentador real **ULAS634** (1.276 casas, que atende o Jardim Inconfidência e o Jardim Karaíba), o CEP abriu 29 alarmes R1, um por célula, com p99 de 3,9 ms até o alarme. Depois de 1 período, o R3 emitiu **uma única** causa raiz: `ALIMENTADOR ULAS634`.

![Figura 3.9.1 – Base real: o alimentador ULAS634 da Cemig derrubado pela página. As casas aparecem ao longo das ruas reais do Jardim Inconfidência e do Jardim Karaíba; o painel mostra 29 alarmes ativos e p99 de 3,9 ms.](img/base_real_ulas634.jpg)

Na base real as células têm em média 20 casas, menos que as 30 da base sintética. O piso `n_min = 5` continua impedindo que células muito pequenas alarmem por casas isoladas, e as regras não precisaram de nenhum ajuste.

## 3.10 – Divisão em threads e speedup (Prática 1)

A Prática 1 da disciplina varre uma faixa de IPs com `Thread` e `Mutex`, dividindo a faixa entre as threads e medindo o ganho. O 5b segue o mesmo modelo, em Python:

*Tabela 3.10.1 – Prática 1 (C#) × Módulo 5 (Python).*

| Prática 1 | Módulo 5 |
|---|---|
| faixa de IPs a varrer | posições das casas, na ordem embaralhada (`faixas(total, k)` em `gerador/motor.py`) |
| `new Thread(...)`, `Name`, `Start()`, `IsBackground` | `threading.Thread(target=..., name="gerador.escalonador[i]", daemon=True)`, `start()` |
| 2 threads fixas (seção 3.4 da prática) | `gerador.threads: k` |
| uma thread por núcleo, `Environment.ProcessorCount` (seção 3.5) | `gerador.threads: auto`, `os.cpu_count()` |
| a última thread leva o resto da divisão | igual, em `faixas()` |
| vetor `resultadoBusca` compartilhado | vetor `codigo_casa` e contadores do motor |
| `Mutex.WaitOne()` / `ReleaseMutex()` | `threading.Lock` (`with trava:`), nos contadores e na rede simulada |
| `Timer` de 1 s atualizando a tela | página web consultando o estado a cada 1 s |
| `Stopwatch` | `time.perf_counter()` e monitor de tarefas (seção 3.7) |
| speedup (questão d) | `scripts/speedup.py` |

Cada thread acorda a cada 10 ms e envia os `103/1` devidos da sua faixa. As threads são defasadas em `passo/k` para não acordarem juntas. Como cada faixa é um pedaço da ordem embaralhada, a telemetria continua uniforme, e os testes confirmam que cada casa envia uma vez por período também com 2, 4 e 8 threads. O `seq` continua correto: quem o carimba é a única thread de envio, depois da fila.

**Levantamento de speedup.** O script varre todas as casas uma vez, o mais rápido possível, pelo código real de montar, carimbar e codificar o `103/1`, sem a rede. A medida é S(k) = T(1) / T(k), com a mediana de 5 repetições, numa máquina de 10 núcleos (4 de desempenho e 6 de eficiência), Python 3.12.

*Tabela 3.10.2 – Speedup da varredura: 300 mil casas nas séries de CPU; 2 mil casas com leitura de 2 ms por casa na série de E/S.*

| k | CPU, threads: T (s) | S | CPU, processos: T (s) | S | E/S, threads: T (s) | S |
|---|---|---|---|---|---|---|
| 1 | 1,21 | 1,00 | 1,26 | 1,00 | 5,05 | 1,00 |
| 2 | 1,27 | 0,96 | 0,79 | 1,59 | 2,52 | 2,00 |
| 4 | 2,00 | 0,61 | 0,56 | 2,24 | 1,26 | 4,00 |
| 8 | 2,76 | 0,44 | 0,40 | 3,18 | 0,63 | 7,98 |
| 10 | 2,54 | 0,48 | 0,37 | 3,40 | 0,51 | 9,95 |

**Leitura dos resultados:**

- **E/S com threads: speedup quase ideal.** Esta série reproduz a Prática 1. Lá, cada thread passa quase todo o tempo parada em `ping.Send`; aqui, numa leitura simulada de 2 ms. Durante a espera o GIL fica livre e o tempo cai na proporção do número de threads.
- **CPU com threads: nenhum ganho, e sim perda.** Montar e codificar pacotes é trabalho de CPU, e o GIL deixa uma thread executar por vez. Com 4 threads, a varredura ficou **65% mais lenta** do que com 1, pelo custo de disputar o GIL e os mutex.
- **CPU com processos: ganho real, limitado.** Cada processo tem o seu GIL e usa um núcleo de verdade: S = 3,40 com 10 processos. O ganho fica abaixo do ideal; a mistura de núcleos de desempenho e de eficiência é uma causa provável, mas não foi isolada neste experimento. Processos ficaram só na medição: no sistema real, exigiriam um único ponto para carimbar o `seq`, senão as lacunas deixariam de significar perda.

**Efeito no 5b real.** O speedup mede a vazão máxima, mas o 5b em operação tem taxa fixa. Foi medida também a execução com carga nominal (`scripts/experimentos.py threads`: 300 mil casas, ≈ 5.000 pkt/s, cenário de carga, uma rodada de 240 s por configuração).

*Tabela 3.10.3 – 5b em carga nominal com 1 e 4 threads.*

| Threads | Ativações | C p99 (ms) | R p99 / máx (ms) | Perdas de prazo | Atraso máx. (ms) | U 5b | Lacunas de seq | R1 / R2 |
|---|---|---|---|---|---|---|---|---|
| 1 | 24.002 | 0,83 | 5,53 / 11,46 | 2 | 14,8 | 5,1% | 0 | 42 / 41 |
| 4 | 95.993 | 0,22 | 5,05 / 44,44 | 10 | 48,0 | 5,4% | 0 | 42 / 41 |

O sistema funcionou igual nos dois casos: nenhuma lacuna de `seq`, os mesmos alarmes, e perdas de prazo dentro do limite de 0,1% do RT-11 (0,008% e 0,010%). Cada ativação ficou mais curta com 4 threads, mas há quatro vezes mais ativações e a utilização não caiu. O pior caso foi maior com 4 threads (44 ms contra 11 ms), embora uma única rodada não baste para afirmar que isso se repete.

**Decisão.** O padrão continua `gerador.threads: 1`, porque em Python a divisão não traz ganho para esta carga, que é quase toda de CPU e já usa só ~5% de um núcleo. A divisão fica disponível por configuração (`--set gerador.threads=4` ou `auto`). Em uma linguagem sem GIL, como o C# da prática, o mesmo desenho poderia usar os núcleos de verdade; isso não foi medido neste trabalho.

# 4 – Reprodutibilidade

Tudo o que está neste documento pode ser reproduzido a partir do repositório:

| O quê | Comando |
|---|---|
| Instalar | `uv sync --extra dev` |
| Todos os testes | `uv run pytest` |
| Demonstração (3 terminais, página web com `--web`, ou `scripts/demo.sh`) | ver `README.md` e `docs/roteiro_demonstracao.md` |
| Teste de carga | `uv run python scripts/teste_carga.py` |
| Base real (BDGD) | `uv sync --extra bdgd` e `uv run str5-bdgd <Cemig-D_…gdb.zip>` |
| Em contêineres | `docker compose up --build` |
| Análise de tempo real (seção 3.7) | `uv run python scripts/experimentos.py tempo_real` |
| Rede ruim e último suspiro (seção 3.8) | `uv run python scripts/experimentos.py deteccao` |
| Speedup e divisão em threads (seção 3.10) | `uv run python scripts/speedup.py` e `uv run python scripts/experimentos.py threads` |
| Este PDF | `scripts/gerar_pdf.sh` |

As figuras deste documento estão em Mermaid e são renderizadas pelo GitHub e pelo VS Code. O PDF é gerado com `scripts/gerar_pdf.sh` (pandoc + Chrome headless, que renderiza os diagramas e as fórmulas).

# Referências

1. ANEEL. *PRODIST – Módulo 10: Sistema de Informação Geográfica Regulatório* e *Manual de Instruções da BDGD*.
2. ANEEL. Dados abertos – Base de Dados Geográfica da Distribuidora (BDGD), Cemig-D (código 4950). https://dadosabertos-aneel.opendata.arcgis.com
3. Pinheiro, A. P. *Sugestões de trabalho para a disciplina de Sistemas em Tempo Real*, v1.0, UFU, 2023.
4. Pinheiro, A. P. *TR-01: Software mockup para Measurement Units (MUs) de subestações de energia*, UFU/LRI, 2024 (modelo deste reporte).
5. Grupo STR. *Contrato de Pacotes v1.0* e *v1.1 (em revisão)*.
6. Luckham, D. *The Power of Events: An Introduction to Complex Event Processing in Distributed Enterprise Systems*. Addison-Wesley, 2002.

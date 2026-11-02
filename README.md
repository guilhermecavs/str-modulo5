# Módulo 5 — CEP de causas raízes + gerador de eventos geográficos

Trabalho da disciplina **Sistemas em Tempo Real** (Prof. Alan Petrônio Pinheiro, Engenharia de Computação, FEELT/UFU).

O Módulo 5 tem como planta **a cidade de Uberlândia** (~300 mil unidades consumidoras, cada uma com 1 telemetria por minuto):

| Programa | Comando | O que faz |
|---|---|---|
| **5b** gerador | `str5-gerador` | simula as casas (base sintética ou **BDGD/ANEEL**), envia `103/1` e deixa **criar e apagar eventos** por área geográfica: **página web com mapa** (`--web`), CLI interativa ou cenário YAML |
| **5a** CEP | `str5-cep` | servidor na porta **5500**; correlaciona os eventos (regras R1, R2 e R3) e envia **um** alarme `103/2` por causa ao módulo 3 (porta **5300**) |
| mock do 3 | `str5-mock3` | servidor na 5300 que mostra os `103/2` no terminal e num mapa HTML (para testar sem o colega) |
| BDGD | `str5-bdgd` | preparação **offline** da BDGD da Cemig-D: filtra Uberlândia e gera `dados/base_uberlandia.csv` |

Os pacotes trafegam de verdade pela rede (TCP, NDJSON, Contrato de Pacotes v1.0). 5b, 5a e 3 podem rodar em máquinas diferentes.

Documentação técnica (requisitos, diagramas, algoritmos, resultados): [`docs/relatorio_tecnico.md`](docs/relatorio_tecnico.md) · Roteiro da apresentação: [`docs/roteiro_demonstracao.md`](docs/roteiro_demonstracao.md)

---

## 1. Instalação

Pré-requisito: [uv](https://docs.astral.sh/uv/) (ele baixa o Python 3.12 sozinho). Funciona em macOS, Linux e Windows (WSL).

```bash
git clone <url-do-repositorio> str-modulo5
cd str-modulo5
uv sync --extra dev          # cria .venv com Python 3.12 e as dependências fixadas (uv.lock)
uv run pytest                # todos os testes, ~1 min (sobe processos e usa sockets de verdade)
```

Sem uv: `python3.12 -m venv .venv && . .venv/bin/activate && pip install -e ".[dev]"`.

## 2. Demonstração rápida (3 terminais)

O tempo é acelerado 10x (`config/demo.yaml`: telemetria a cada 6 s, 30 mil casas).

### Com a página web (recomendado para apresentar)

```bash
# terminal 1 — mock do módulo 3 (mostra os alarmes)
uv run str5-mock3 --config config/demo.yaml

# terminal 2 — 5a CEP
uv run str5-cep --config config/demo.yaml --set log.formato=texto

# terminal 3 — 5b gerador com a página web (abre o navegador sozinho)
uv run str5-gerador --config config/demo.yaml --web --abrir
```

Na página `http://localhost:8050`:

1. **Onde:** clique numa quadra do mapa e escolha o que falha (a quadra, o transformador, o alimentador ou a subestação). Também dá para marcar um **círculo** ou escolher **casas soltas** espalhadas.
2. **O quê:** falta de energia, subtensão, sobretensão ou oscilação, e quantas casas da área são atingidas.
3. **Criar:** as casas afetadas ficam coloridas no mapa. Na lista "Acontecendo agora", o botão **Restabelecer** devolve a energia.

Os alarmes aparecem no terminal 1 e em `resultados/mapa_alarmes.html`. Deixe as duas páginas lado a lado: numa você provoca o evento, na outra vê o CEP detectando. A CLI `5b>` continua funcionando no terminal 3.

Também na página:
- **No CEP agora:** quadro sobre o mapa com os gráficos ao vivo do 5a (pacotes/s, pior tempo até o alarme com a linha do prazo de 50 ms, fila e pacotes perdidos).
- **Condições da rede de medição:** perda, atraso e jitter dos pacotes entre os medidores e o concentrador, ajustáveis com o sistema rodando. Na CLI: `rede 20 0 0`.
- **Último suspiro:** a casa avisa no instante em que a energia cai, em vez de esperar a telemetria do minuto. Na CLI: `suspiro on`.

### Só com a CLI

```bash
# terminal 1 — mock do módulo 3 (mostra os alarmes)
uv run str5-mock3 --config config/demo.yaml

# terminal 2 — 5a CEP
uv run str5-cep --config config/demo.yaml --set log.formato=texto

# terminal 3 — 5b gerador com CLI interativa
uv run str5-gerador --config config/demo.yaml
```

No terminal 3:

```text
5b> areas trafo 5              # lista transformadores
5b> criar 1 trafo #12          # falta de energia no 12º transformador -> 1 alarme R1 (+ R3 depois de 1 período)
5b> criar 1 isoladas 5         # 5 casas espalhadas -> NENHUM alarme
5b> criar 1 alim #2            # alimentador inteiro -> 1 alarme por quadra + R3 "ALIMENTADOR"
5b> criar 2 quadra #77 60      # subtensão em 60% de uma quadra
5b> listar
5b> apagar E1                  # restabelece -> 103/2 R2_RESTABELECIMENTO
5b> ajuda
```

Abra `resultados/mapa_alarmes.html` no navegador: é o mapa de Uberlândia com os alarmes, atualizado a cada 2 s.

**Atalhos:**
- `scripts/demo.sh` sobe o mock e o 5a em segundo plano (logs em `logs/`) e abre a CLI com a página web.
- `scripts/demo.sh --cenario` roda o roteiro automático `config/cenarios/demo.yaml`.

### Em contêineres

```bash
docker compose up --build    # mock3 + cep + gerador; página do 5b em http://localhost:8050, alarmes em resultados/
```

### Em máquinas diferentes

Endereços e portas ficam em `config/padrao.yaml` (`enderecos`). Para trocar sem editar o arquivo:

```bash
# máquina A (5a), escutando em todas as interfaces; módulo 3 em 192.168.0.30
STR5__enderecos__supervisorio__host=192.168.0.30 uv run str5-cep
# máquina B (5b), apontando para o 5a em 192.168.0.20
STR5__enderecos__cep__host=192.168.0.20 uv run str5-gerador
```

## 3. Configuração

Tudo está em [`config/padrao.yaml`](config/padrao.yaml), comentado. Há três formas de sobrescrever:

| Forma | Exemplo |
|---|---|
| YAML extra (mesclado) | `--config config/demo.yaml` |
| linha de comando | `--set cep.r1.p_min=0.5 --set gerador.sintetico.num_casas=300000` |
| variável de ambiente | `STR5__cep__janela_ms=60000` |

Perfis prontos:

| Arquivo | Para quê |
|---|---|
| `config/demo.yaml` | apresentação (fator 10, 30 mil casas, log em texto) |
| `config/v10.yaml` | **compatibilidade estrita com o Contrato v1.0** (todas as extensões v1.1 desligadas) |
| `config/bdgd.yaml` | usar a base real gerada da BDGD |

Parâmetros principais das regras (justificativa na seção 3.5.2 do relatório):

| Chave | Padrão | Significado |
|---|---|---|
| `gerador.threads` | `1` | threads do escalonador do 5b, cada uma com uma faixa de casas (Prática 1): número ou `auto` (1 por núcleo) |
| `cep.area` | `quadra` | área de agregação (`quadra`, `idTransformador`, `idAlimentador`) |
| `cep.r1.modo` | `proporcional` | `proporcional` (N_afetadas/N_área ≥ p_min) ou `absoluto` (N_afetadas ≥ n_min) |
| `cep.r1.p_min` / `n_min` | 0,30 / 5 | limiar proporcional / piso absoluto |
| `cep.janela_ms` | 120000 | janela deslizante (2 períodos de telemetria) |
| `cep.r2.p_restabelecimento` | 0,90 | fração das casas que precisa voltar para encerrar |
| `cep.r3.ativo` | `true` | causa raiz por topologia |
| `transporte.tipo` | `tcp` | `tcp` (contrato) ou `udp` (alternativa broadcast) |

## 4. Base real: BDGD (ANEEL / PRODIST Módulo 10)

1. Baixe a BDGD da Cemig-D nos dados abertos da ANEEL:
   <https://dadosabertos-aneel.opendata.arcgis.com> → busque **"Cemig-D"** → item `Cemig-D_4950_2025-12-31_V11_…` (File Geodatabase, **~4 GB** compactado).
2. Prepare só Uberlândia (código IBGE 3170206). Leva alguns minutos e é feito uma vez:

   ```bash
   uv sync --extra dev --extra bdgd
   uv run str5-bdgd ~/Downloads/Cemig-D_4950_2025-12-31_V11_*.gdb.zip --listar   # opcional: mostra camadas/campos
   uv run str5-bdgd ~/Downloads/Cemig-D_4950_2025-12-31_V11_*.gdb.zip           # gera dados/base_uberlandia.csv (+ .json com o resumo)
   ```

3. Rode tudo com a base real: acrescente `--config config/bdgd.yaml` aos três comandos da seção 2. Use o tempo normal (sem `config/demo.yaml`): são ~6.000 pacotes/s, o volume real da cidade.

O zip **não é extraído** (ele ocupa ~16 GB descompactado): o GDAL lê o geodatabase direto de dentro dele. Com a BDGD Cemig-D de 31/12/2025, a preparação leva ~1 minuto e gera **362.549 casas, 11.486 transformadores, 73 alimentadores e 11 subestações** de Uberlândia.

Como a base é montada (detalhes em `src/str5/bdgd/preparar.py`):
- Cada UC de baixa tensão ativa de Uberlândia (`UCBT_tab`) vira uma casa na posição do **poste** de conexão (`PN_CON → PONNOT`), com espalhamento de ~12 m entre as UCs do mesmo poste.
- `idTransformador = UNI_TR_MT`, `idAlimentador = CTMT`, `idSubestacao = SUB`.
- Quando a UC não tem poste válido, ela vai para a posição do transformador (`UNTRMT`).
- Se a base não trouxer UCs utilizáveis (`--modo transformador`), as casas são **geradas sinteticamente em volta de cada transformador**, na quantidade de UCs dele.
- A BDGD não tem quadras. A "quadra" é uma célula de 100 m × 100 m (`Q-<linha>-<coluna>`).
- Para testar com menos casas: `--max-casas 50000`, que amostra transformadores inteiros.

O resto do sistema não depende do modo usado: os dois geram o mesmo formato de CSV. A base sintética pode ser exportada no mesmo formato com `uv run str5-gerador --exportar-base dados/sintetica.csv`.

## 5. Teste de carga

```bash
uv run python scripts/teste_carga.py                  # 300 mil casas, níveis 1x, 4x e 10x (~6 min)
uv run python scripts/teste_carga.py --niveis 1 --transporte udp
```

Os resultados (JSON, CSV de métricas por segundo e tabela Markdown) ficam em `resultados/carga/`. Durante a execução, o 5a loga a cada 5 s uma linha `metricas` com pkt/s, fila, perdas por `seq`, descartes, latência p99/máxima dos alarmes, memória e alarmes ativos.

### Experimentos do relatório

```bash
uv run python scripts/experimentos.py tempo_real   # análise de tempo real por tarefas (~9 min)
uv run python scripts/experimentos.py deteccao     # rede ruim e último suspiro (~8 min)
uv run python scripts/experimentos.py threads      # 5b com 1 x 4 threads em carga nominal (~9 min)
uv run python scripts/speedup.py                   # speedup: threads x processos x E/S (~2 min)
```

As tabelas prontas ficam em `resultados/experimentos/*.md` e entram nas seções 3.7, 3.8 e 3.10 do relatório. O PDF é gerado com `scripts/gerar_pdf.sh`, e o Word com `uv run --with pillow --with lxml python scripts/gerar_docx.py` (precisa de Chrome e LibreOffice).

## 6. Estrutura do repositório

```
config/                 padrao.yaml (tudo configurável), perfis, tabela de codigoEvento, cenários
src/str5/
  contrato/             cabeçalho comum, NDJSON, validação, seq (Contrato de Pacotes)
  rede/                 TCP (servidor 1 thread/emissor, cliente com heartbeat/reconexão/buffer), UDP e simulador da rede de medição
  tempo_real.py         monitor de tarefas: tempo de execução, resposta, jitter, perdas de prazo, limite de resposta
  cidade.py             modelo da planta: casas + hierarquia SE → alimentador → trafo (sintética ou CSV)
  gerador/              5b: motor + escalonador, CLI interativa, página web (web.py + web/index.html), cenários
  cep/                  5a: motor CEP (R1/R2), topologia (R3), serviço (threads/fila), métricas
  mock3/                mock do módulo 3 (terminal + mapa Leaflet)
  bdgd/                 preparação offline da BDGD
tests/                  unitários, integração e robustez pela rede, BDGD com .gdb de teste
scripts/                demo.sh, teste_carga.py, experimentos.py, gerar_pdf.sh
docs/                   relatório técnico (modelo TR da disciplina) e roteiro da demonstração
```

## 7. Contrato de Pacotes (resumo)

- **Formato:** JSON plano, uma linha por pacote (NDJSON), UTF-8.
- **Cabeçalho:** `tipo, versao, modulo, idOrigem, seq, ts`.
- **TCP:** quem recebe é o servidor; conexão persistente; `TCP_NODELAY`; heartbeat `1/1` a cada 1 s; 3 s sem pacote = emissor perdido; reconexão a cada 500 ms.
- **Tipos usados:** `1/1` (heartbeat), `103/1` (evento geográfico 5b → 5a) e `103/2` (alarme 5a → 3). Os formatos campo a campo estão na seção 3.2 do relatório.
- **Extensões v1.1** (código 0, `idTransformador`/`idAlimentador`, alarme que cresce, fim de alarme) ficam em `contrato.extensoes_v11` e podem ser todas desligadas com `--config config/v10.yaml`.

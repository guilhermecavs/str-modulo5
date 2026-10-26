# Roteiro de demonstração — Módulo 5 (≈ 15–17 min)

**Preparação, antes da aula:**
- `uv sync --extra dev`
- `uv run pytest` (deixe o resultado na tela)
- 3 terminais e, no navegador, **duas páginas lado a lado**: `http://localhost:8050` (5b, onde se cria o evento) e `resultados/mapa_alarmes.html` (módulo 3, onde o alarme aparece)

Opcional: `uv run python scripts/teste_carga.py --niveis 1` rodado antes, com a tabela aberta.

| Tempo | Bloco | O que mostrar / falar |
|---|---|---|
| 0:00–2:00 | **Problema** | Planta = Uberlândia, ~300 mil casas, 1 telemetria/min ≈ 5.000 pkt/s. Um transformador que cai gera dezenas de eventos e o operador precisa ver **um** alarme. Casas isoladas não devem alarmar. Diagrama da Figura 1.1.1. |
| 2:00–4:00 | **Arquitetura** | Figura 3.1.1: 5b e 5a separados pela rede (TCP 5500 → 5300); uma thread por emissor; fila limitada com `put_nowait` (a rede nunca espera o processamento); motor em uma thread (determinismo); buffer de alarmes. Contrato v1.0 + extensões v1.1 desligáveis. |
| 4:00–5:00 | **Subir o sistema** | T1: `uv run str5-mock3 --config config/demo.yaml` · T2: `uv run str5-cep --config config/demo.yaml --set log.formato=texto` · T3: `uv run str5-gerador --config config/demo.yaml --web --abrir`. Mostrar no rodapé da página "Envio para o CEP: conectado" e ~5.000 pacotes/s, e no T2 a linha `metricas` (pkt/s, fila, perdas). |
| 5:00–7:00 | **R1: um transformador** | Na página: clicar numa quadra, escolher um **Transformador** (15 casas), deixar "Falta de energia" e clicar **Criar**. As casas ficam vermelhas. No mapa do módulo 3 aparece **um** círculo; no T1, o `NOVO` e depois os `ATUALIZADO` com o mesmo `idAlarme` (alarme que cresce). ~6 s depois, o `R3 … causa=TRANSFORMADOR`. Explicar o limiar: 30% da quadra e no mínimo 5 casas. |
| 7:00–8:00 | **Casas isoladas** | Aba **Casas soltas**, 5 casas, **Criar**: aparecem 5 pontos vermelhos espalhados na página do 5b e **nada** no mapa do módulo 3. Explicar o piso `n_min` e a conta binomial (seção 3.5.2). |
| 8:00–9:30 | **Evento grande** | Clicar numa quadra e escolher o **Alimentador** (1.200 casas): uma região inteira fica vermelha, dezenas de quadras alarmam no mapa do módulo 3 e, depois de 1 período, **um** R3 `ALIMENTADOR`. Explicar a confirmação de 1 período do R3. |
| 9:30–10:30 | **Limiar proporcional** | Escolher uma **Quadra**, "Subtensão" e **60%** das casas: gera alarme. Outra quadra, "Sobretensão" e **20%**: não gera (20% < 30%). |
| 10:30–11:30 | **R2** | Em "Acontecendo agora", clicar **Restabelecer** no transformador. Ver o `FIM … encerra 5a-…`, com duração, e o círculo ficando cinza no mapa do módulo 3. |
| 11:30–13:00 | **Robustez** | Ctrl+C no T1 (módulo 3 cai) e criar um evento novo pela página. O T2 mostra `conexao_perdida` e `saida_pendentes > 0`. Religar o T1: o alarme chega do buffer. Depois, Ctrl+C no T2 (5a cai): o rodapé da página mostra "sem conexão", o gerador continua e reconecta sozinho quando o 5a volta. Opcional: `echo lixo \| nc localhost 5500` gera `pacote_invalido_descartado` e nada cai. |
| 12:00–13:00 | **Rede ruim e último suspiro** | Na seção "Condições da rede", subir a perda para 20%: no painel "No CEP agora", os pacotes recebidos caem e os perdidos sobem, mas um transformador derrubado continua alarmando. Depois zerar a perda, ligar **Último suspiro** e derrubar outro transformador: o alarme sai em segundos, em vez de esperar as casas reportarem no minuto. Mostrar a tabela da seção 3.8. |
| 13:00–14:30 | **Tempo real e carga** | Tabela da seção 3.6.3: 300 mil casas sem perda até 10x a carga; latência do alarme p99 de poucos ms (requisito ≤ 50 ms). Seção 3.7: as tarefas como em aula (T, D, C, jitter, utilização) e o limite de resposta de cada uma abaixo do prazo. |
| 14:30–15:30 | **Uberlândia real (BDGD) e fechamento** | Reiniciar com `--config config/bdgd.yaml`: 362.549 casas reais da Cemig. Clicar no Jardim Karaíba, escolher o alimentador real **ULAS634** e derrubar: as casas aparecem nas ruas reais e o R3 aponta `ALIMENTADOR ULAS634`. O sistema não muda, só a base. Testes automatizados verdes e README reproduzível. |

**Plano B (sem interação):** o botão **Rodar roteiro** da página (com "demo" escolhido), ou `scripts/demo.sh --cenario`, roda o roteiro `config/cenarios/demo.yaml` sozinho, com os mesmos passos acima em ~100 s. Também dá para usar `docker compose up --build`.

**Perguntas prováveis e respostas curtas:**
- *Por que proporcional e não absoluto?* Porque o que caracteriza uma causa comum é a fração da área afetada. 9 casas são 30% de uma quadra, mas 4% de um prédio.
- *O tempo de detecção é de 36 s?* A latência de processamento é de ms. O que leva até ~1 min é a própria telemetria (1/min). Com `gerador.envio_imediato_na_mudanca=true` (*last gasp*), a detecção cai para ms.
- *E se o 5a reiniciar?* O estado é volátil, mas é redetectado em até 1 período. O `idAlarme` inclui o id da execução e não colide no módulo 3.
- *A página web não atrapalha o tempo real?* Não: ela só provoca eventos e fica fora da cadeia 103/1 → 5a → 103/2. Roda em threads próprias, e o teste com 4 clientes martelando a API mostra a telemetria intacta.
- *Python aguenta?* 9,5 µs + 1,1 µs por pacote: 5.000 pkt/s ≈ 12% de um núcleo; sem perda até ~48 mil pkt/s.

#!/usr/bin/env python3
"""Experimentos do relatório: análise de tempo real, rede de medição ruim e último suspiro.

    uv run python scripts/experimentos.py tempo_real   # 300 mil casas, carga nominal, GIL 5 ms x 1 ms (~9 min)
    uv run python scripts/experimentos.py deteccao     # perda/atraso/último suspiro (~8 min)
    uv run python scripts/experimentos.py threads      # 5b com 1 x 4 threads em carga nominal (~9 min)
    uv run python scripts/experimentos.py tudo

Cada execução sobe mock do 3, 5a e 5b como processos separados (pela rede, em localhost) e
grava em resultados/experimentos/<nome>/. As tabelas Markdown prontas para o relatório ficam em
resultados/experimentos/*.md.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "src"))
from str5.tempo_real import FAIXAS_MS, limite_resposta, rotulo_faixa  # noqa: E402

SAIDA = RAIZ / "resultados" / "experimentos"


def n(x, casas=0) -> str:
    if x is None:
        return "—"
    if isinstance(x, float) and casas:
        return f"{x:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{x:,.0f}".replace(",", ".") if isinstance(x, (int, float)) else str(x)


def executar(nome: str, sets: list[str], cenario: str, porta: int) -> dict:
    pasta = SAIDA / nome
    pasta.mkdir(parents=True, exist_ok=True)
    for f in pasta.glob("*"):
        f.unlink()
    comuns = [*sum((["--set", s] for s in sets), []),
              "--set", f"enderecos.cep.porta={porta}", "--set", f"enderecos.supervisorio.porta={porta + 1}",
              "--set", f"cep.painel.porta={porta + 2}", "--set", "log.formato=json"]
    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    py = [sys.executable, "-m"]
    mock = subprocess.Popen(py + ["str5.mock3.servidor", *comuns, "--set", f"mock3.log_alarmes={pasta / 'alarmes.ndjson'}",
                                  "--set", "mock3.mapa_html=null"], cwd=RAIZ, stdout=subprocess.DEVNULL,
                            stderr=open(pasta / "mock3.log", "w"), env=env)
    cep = subprocess.Popen(py + ["str5.cep.servico", *comuns, "--resumo-json", str(pasta / "resumo_cep.json")],
                           cwd=RAIZ, stdout=subprocess.DEVNULL, stderr=open(pasta / "cep.log", "w"), env=env)
    time.sleep(2.5)
    t0 = time.monotonic()
    ger = subprocess.Popen(py + ["str5.gerador.app", *comuns, "--cenario", cenario, "--sem-cli"],
                           cwd=RAIZ, stdout=subprocess.DEVNULL, stderr=open(pasta / "gerador.log", "w"), env=env)
    print(f"[{nome}] rodando...", flush=True)
    ger.wait()
    dur = time.monotonic() - t0
    time.sleep(2.0)
    for p in (cep, mock):
        p.send_signal(signal.SIGTERM)
    for p in (cep, mock):
        p.wait(15)
    gerador = {}
    eventos = []
    for linha in (pasta / "gerador.log").read_text().splitlines():
        try:
            d = json.loads(linha)
        except json.JSONDecodeError:
            continue
        if d.get("evento") == "gerador_encerrado":
            gerador = d
        elif d.get("evento") in ("evento_criado", "evento_apagado"):
            eventos.append(d)
    return {"pasta": pasta, "duracao_s": dur, "cep": json.loads((pasta / "resumo_cep.json").read_text()),
            "gerador": gerador, "eventos": eventos,
            "alarmes": [json.loads(x) for x in (pasta / "alarmes.ndjson").read_text().splitlines() if x.strip()]}


# ------------------------------------------------------------------ 1) análise de tempo real
def tabela_tarefas(tr5a: dict, tr5b: dict) -> str:
    linhas = ["| Processo | Tarefa | Tipo | T (ms) | D (ms) | Ativações | C p50 / p99 / máx (ms) | J p99 / máx (ms) "
              "| R p99 / máx (ms) | Perdas de prazo | U medida |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
    for proc, tr in (("5a", tr5a), ("5b", tr5b)):
        for t in tr["tarefas"]:
            c, j, r = t["C_ms"], t["J_ms"], t["R_ms"]
            linhas.append(
                f"| {proc} | `{t['nome']}` | {t['tipo']} | {n(t['T_ms'], 1) if t['T_ms'] else '—'} | {n(t['D_ms'], 0)} "
                f"| {n(t['ativacoes'])} | {n(c.get('p50'), 3)} / {n(c.get('p99'), 3)} / {n(c.get('max'), 2)} "
                f"| {n(j.get('p99'), 2)} / {n(j.get('max'), 2)} | {n(r.get('p99'), 2)} / {n(r.get('max'), 2)} "
                f"| {t['perdas_prazo']} | {n(t['U_medida'] * 100, 2)}% |")
    return "\n".join(linhas)


def analise_rta(tr5a: dict, n_threads: int) -> tuple[str, list[dict]]:
    gil = tr5a["gil_switch_ms"]
    tarefas = [t for t in tr5a["tarefas"] if t["T_ms"]]
    linhas = ["| Tarefa (5a) | C máx (ms) | B = (n−1)·GIL (ms) | Interferência | **Limite R (ms)** | R máx medido (ms) | D (ms) | Escalonável? |",
              "|---|---|---|---|---|---|---|---|"]
    res = []
    for t in tarefas:
        outras = [o for o in tarefas if o is not t]
        lim = limite_resposta(t, outras, gil, n_threads)
        b = max(0, n_threads - 1) * gil
        interf = lim - t["C_ms"].get("max", 0) - b
        ok = lim <= t["D_ms"]
        res.append({"nome": t["nome"], "limite": lim, "D": t["D_ms"], "ok": ok})
        linhas.append(f"| `{t['nome']}` | {n(t['C_ms'].get('max'), 2)} | {n(b, 1)} | {n(interf, 2)} | **{n(lim, 2)}** "
                      f"| {n(t['R_ms'].get('max'), 2)} | {n(t['D_ms'], 0)} | {'sim' if ok else '**não**'} |")
    return "\n".join(linhas), res


def histograma_mermaid(t: dict, titulo: str) -> str:
    rotulos = [rotulo_faixa(i) for i in range(len(FAIXAS_MS) + 1)]
    cont = [t["hist_R"].get(r, 0) for r in rotulos]
    # corta faixas vazias nas pontas
    ini = next((i for i, c in enumerate(cont) if c), 0)
    fim = len(cont) - next((i for i, c in enumerate(reversed(cont)) if c), 0)
    rot, cont = rotulos[ini:fim], cont[ini:fim]
    total = sum(cont) or 1
    pct = [round(100 * c / total, 3) for c in cont]
    return ("```mermaid\nxychart-beta\n"
            f'  title "{titulo}"\n'
            f'  x-axis "tempo de resposta (ms)" [{", ".join(json.dumps(r, ensure_ascii=False) for r in rot)}]\n'
            f'  y-axis "% das ativações" 0 --> {max(5, min(100, round(max(pct) * 1.15)))}\n'
            f"  bar [{', '.join(str(p) for p in pct)}]\n```")


def experimento_tempo_real() -> None:
    base = ["gerador.sintetico.num_casas=300000", "tempo.fator_aceleracao=1"]
    rodadas = {}
    for nome, extra, porta in (("tr_gil5", [], 31500), ("tr_gil1", ["tempo_real.gil_switch_ms=1"], 31510)):
        rodadas[nome] = executar(nome, base + extra, "config/cenarios/carga.yaml", porta)
    r5 = rodadas["tr_gil5"]
    tr5a, tr5b = r5["cep"]["tempo_real"], r5["gerador"]["tempo_real"]
    rta_md, rta = analise_rta(tr5a, n_threads=3)
    proc = next(t for t in tr5a["tarefas"] if t["nome"] == "processar_103_1")
    comp = ["| Intervalo do GIL | `processar_103_1` R p99 / máx (ms) | `tick_cep` J p99 / máx (ms) | `cadeia_alarme` R p99 / máx (ms) | U total 5a |",
            "|---|---|---|---|---|"]
    for nome, rod in rodadas.items():
        tr = rod["cep"]["tempo_real"]
        get = {t["nome"]: t for t in tr["tarefas"]}
        p, k, a = get["processar_103_1"], get["tick_cep"], get["cadeia_alarme"]
        comp.append(f"| {n(tr['gil_switch_ms'], 0)} ms | {n(p['R_ms'].get('p99'), 2)} / {n(p['R_ms'].get('max'), 2)} "
                    f"| {n(k['J_ms'].get('p99'), 2)} / {n(k['J_ms'].get('max'), 2)} "
                    f"| {n(a['R_ms'].get('p99'), 2)} / {n(a['R_ms'].get('max'), 2)} | {n(tr['U_medida_total'] * 100, 1)}% |")
    md = (f"### Tarefas medidas (300 mil casas, carga nominal ≈ 5.000 pkt/s, {n(r5['duracao_s'])} s, GIL padrão de "
          f"{n(tr5a['gil_switch_ms'], 0)} ms)\n\n{tabela_tarefas(tr5a, tr5b)}\n\n"
          f"Utilização medida total: **5a = {n(tr5a['U_medida_total'] * 100, 1)}%**, "
          f"**5b = {n(tr5b['U_medida_total'] * 100, 1)}%** de um núcleo.\n\n"
          f"### Limite de tempo de resposta (5a)\n\n{rta_md}\n\n"
          f"### Distribuição do tempo de resposta de `processar_103_1`\n\n"
          f"{histograma_mermaid(proc, 'processar 103/1: tempo de resposta (300 mil casas)')}\n\n"
          f"### Efeito do intervalo de troca do GIL\n\n" + "\n".join(comp) + "\n")
    (SAIDA / "tempo_real.md").write_text(md, encoding="utf-8")
    (SAIDA / "tempo_real.json").write_text(json.dumps({k: {"cep": v["cep"]["tempo_real"], "gerador": v["gerador"].get("tempo_real"),
                                                           "rta": rta if k == "tr_gil5" else None}
                                                       for k, v in rodadas.items()}, indent=2, ensure_ascii=False))
    print(md)


# ------------------------------------------------------------------ 2) rede ruim + último suspiro
def tempos_deteccao(r: dict, fator: float) -> dict:
    criados = {e["id"]: e for e in r["eventos"] if e["evento"] == "evento_criado"}
    apagados = {e["id"]: e for e in r["eventos"] if e["evento"] == "evento_apagado"}
    quadra_do = {eid: e["descricao"].split()[-1] for eid, e in criados.items()}
    det, rest = [], []
    falsos_fins = 0
    for eid, q in quadra_do.items():
        r1 = [a for a in r["alarmes"] if a["regra"] == "R1_CONCENTRACAO" and a.get("quadra") == q]
        if r1:
            det.append((min(a["_recebidoMs"] for a in r1) - criados[eid]["ts"]) / 1000 * fator)
        ids = {a["idAlarme"] for a in r1}
        r2 = [a for a in r["alarmes"] if a["regra"] == "R2_RESTABELECIMENTO" and a.get("idAlarmeOrigem") in ids]
        if eid in apagados:
            antes = [a for a in r2 if a["_recebidoMs"] < apagados[eid]["ts"]]
            falsos_fins += len(antes)
            depois = [a for a in r2 if a["_recebidoMs"] >= apagados[eid]["ts"]]
            if depois:
                rest.append((min(a["_recebidoMs"] for a in depois) - apagados[eid]["ts"]) / 1000 * fator)
    quadras = set(quadra_do.values())
    indevidos = {a["idAlarme"] for a in r["alarmes"] if a["regra"] == "R1_CONCENTRACAO" and a.get("quadra") not in quadras}
    return {"detectadas": len(det), "eventos": len(quadra_do), "det_med": sum(det) / len(det) if det else None,
            "det_max": max(det) if det else None, "rest_med": sum(rest) / len(rest) if rest else None,
            "rest_max": max(rest) if rest else None, "falsos_fins": falsos_fins, "indevidos": len(indevidos),
            "perdidos_seq": r["cep"]["perdidos_seq"], "descartados_5b": r["gerador"].get("rede_simulada", {}).get("descartados"),
            "lat_alarme_p99": r["cep"]["lat_alarme_ms"].get("p99")}


def experimento_deteccao() -> None:
    fator = 10.0
    base = ["gerador.sintetico.num_casas=30000", f"tempo.fator_aceleracao={fator}"]
    casos = [
        ("perda 0%", []),
        ("perda 10%", ["gerador.rede_simulada.perda_pct=10"]),
        ("perda 20%", ["gerador.rede_simulada.perda_pct=20"]),
        ("perda 30%", ["gerador.rede_simulada.perda_pct=30"]),
        ("perda 50%", ["gerador.rede_simulada.perda_pct=50"]),
        ("atraso 2 s ± 1 s", ["gerador.rede_simulada.atraso_ms=200", "gerador.rede_simulada.jitter_ms=100"]),
        ("último suspiro", ["gerador.envio_imediato_na_mudanca=true"]),
        ("último suspiro + perda 20%", ["gerador.envio_imediato_na_mudanca=true", "gerador.rede_simulada.perda_pct=20"]),
    ]
    linhas = ["| Condição | Quadras detectadas | Detecção média / máx (s) | Restabelecimento médio / máx (s) "
              "| Fins prematuros | Alarmes indevidos | Pacotes perdidos (5a) | p99 do alarme (ms) |",
              "|---|---|---|---|---|---|---|---|"]
    res = {}
    for k, (nome, extra) in enumerate(casos):
        r = executar(f"det_{k}", base + extra, "config/cenarios/deteccao.yaml", 32500 + 10 * k)
        m = tempos_deteccao(r, fator)
        res[nome] = m
        linhas.append(f"| {nome} | {m['detectadas']}/{m['eventos']} | {n(m['det_med'], 1)} / {n(m['det_max'], 1)} "
                      f"| {n(m['rest_med'], 1)} / {n(m['rest_max'], 1)} | {m['falsos_fins']} | {m['indevidos']} "
                      f"| {n(m['perdidos_seq'])} | {n(m['lat_alarme_p99'], 2)} |")
        print(linhas[-1], flush=True)
    md = ("Tempos em **segundos de planta** (tempo real da cidade: o experimento roda acelerado 10x e os tempos "
          "medidos são multiplicados por 10). 30 mil casas; 5 quadras inteiras caem juntas e voltam 240 s depois. "
          "No caso de atraso, os 200 ± 100 ms acelerados equivalem a 2 ± 1 s de planta.\n\n" + "\n".join(linhas) + "\n")
    (SAIDA / "deteccao.md").write_text(md, encoding="utf-8")
    (SAIDA / "deteccao.json").write_text(json.dumps(res, indent=2, ensure_ascii=False))
    print(md)


def experimento_threads() -> None:
    """O 5b real, em carga nominal: dividir em k threads muda o comportamento de tempo real?"""
    base = ["gerador.sintetico.num_casas=300000", "tempo.fator_aceleracao=1"]
    rodadas = {k: executar(f"threads_{k}", base + [f"gerador.threads={k}"], "config/cenarios/carga.yaml", 31600 + 10 * k)
               for k in (1, 4)}
    linhas = ["| Threads | Ativações | C p99 (ms) | R p99 / máx (ms) | Perdas de prazo | Atraso máx. (ms) | U 5b | Lacunas de seq | R1 / R2 |",
              "|---|---|---|---|---|---|---|---|---|"]
    for k, rod in rodadas.items():
        g = rod["gerador"]
        t = next(x for x in g["tempo_real"]["tarefas"] if x["nome"] == "escalonador_5b")
        # o alarme que cresce reenvia o mesmo idAlarme: conta alarmes distintos, não mensagens
        regras = {a["idAlarme"]: a.get("regra") for a in rod["alarmes"]}.values()
        linhas.append(f"| {k} | {n(t['ativacoes'])} | {n(t['C_ms'].get('p99'), 2)} "
                      f"| {n(t['R_ms'].get('p99'), 2)} / {n(t['R_ms'].get('max'), 2)} | {n(t['perdas_prazo'])} "
                      f"| {n(float(g['atraso_max_ms']), 1)} | {n(g['tempo_real']['U_medida_total'] * 100, 1)}% "
                      f"| {n(rod['cep']['perdidos_seq'])} "
                      f"| {sum(r == 'R1_CONCENTRACAO' for r in regras)} / {sum(r == 'R2_RESTABELECIMENTO' for r in regras)} |")
    md = "\n".join(linhas) + "\n"
    (SAIDA / "threads.md").write_text(md, encoding="utf-8")
    print(md)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("qual", choices=["tempo_real", "deteccao", "threads", "tudo"])
    a = ap.parse_args()
    SAIDA.mkdir(parents=True, exist_ok=True)
    if a.qual in ("deteccao", "tudo"):
        experimento_deteccao()
    if a.qual in ("tempo_real", "tudo"):
        experimento_tempo_real()
    if a.qual in ("threads", "tudo"):
        experimento_threads()
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Teste de carga: 5b (N casas) -> 5a -> mock do 3, processos separados, pela rede (localhost).

Para cada nível de carga, roda o cenário config/cenarios/carga.yaml e coleta:
throughput recebido, perdas por seq, descartes na fila, pico da fila, latência do alarme
(gatilho -> socket) e ponta a ponta (ts do 103/2 -> chegada no mock 3), memória e CPU.

Uso:
    uv run python scripts/teste_carga.py                       # 300k casas, 1x, 4x e 10x
    uv run python scripts/teste_carga.py --niveis 1 --casas 300000
Resultados em resultados/carga/ (JSON, CSV de métricas e tabela Markdown).
"""
from __future__ import annotations

import argparse
import json
import os
import resource
import signal
import subprocess
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
SAIDA = RAIZ / "resultados" / "carga"


def percentis(v: list[float]) -> dict:
    if not v:
        return {"n": 0}
    s = sorted(v)
    p = lambda q: round(s[min(len(s) - 1, int(q * len(s)))], 2)  # noqa: E731
    return {"n": len(s), "p50": p(0.5), "p95": p(0.95), "p99": p(0.99), "max": round(s[-1], 2)}


def cpu_s(pid: int) -> float | None:
    try:
        out = subprocess.run(["ps", "-o", "time=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
        m, s = out.split(":")[-2:]
        h = out.split(":")[0] if out.count(":") == 2 else 0
        return int(h) * 3600 + int(m) * 60 + float(s)
    except Exception:
        return None


def rodar(casas: int, fator: float, porta_base: int, transporte: str) -> dict:
    nome = f"{casas // 1000}k_x{fator:g}_{transporte}"
    pasta = SAIDA / nome
    pasta.mkdir(parents=True, exist_ok=True)
    for f in pasta.glob("*"):
        f.unlink()
    comuns = ["--set", f"gerador.sintetico.num_casas={casas}", "--set", f"tempo.fator_aceleracao={fator}",
              "--set", f"enderecos.cep.porta={porta_base}", "--set", f"enderecos.supervisorio.porta={porta_base + 1}",
              "--set", f"transporte.tipo={transporte}", "--set", "log.formato=json"]
    if transporte == "udp":
        comuns += ["--set", "transporte.udp.destino_broadcast=127.0.0.1"]
    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    abrir = lambda n: open(pasta / n, "w")  # noqa: E731
    py = [sys.executable, "-m"]
    mock = subprocess.Popen(py + ["str5.mock3.servidor", *comuns, "--set", f"mock3.log_alarmes={pasta / 'alarmes.ndjson'}",
                                  "--set", f"mock3.mapa_html={pasta / 'mapa.html'}"],
                            cwd=RAIZ, stdout=abrir("mock3.log"), stderr=subprocess.STDOUT, env=env)
    cep = subprocess.Popen(py + ["str5.cep.servico", *comuns, "--set", "cep.metricas.intervalo_ms=1000",
                                 "--set", f"cep.metricas.arquivo_csv={pasta / 'metricas_cep.csv'}",
                                 "--resumo-json", str(pasta / "resumo_cep.json")],
                           cwd=RAIZ, stdout=subprocess.DEVNULL, stderr=abrir("cep.log"), env=env)
    time.sleep(2.0)
    t0 = time.monotonic()
    ger = subprocess.Popen(py + ["str5.gerador.app", *comuns, "--cenario", "config/cenarios/carga.yaml", "--sem-cli"],
                           cwd=RAIZ, stdout=subprocess.DEVNULL, stderr=abrir("gerador.log"), env=env)
    print(f"[{nome}] rodando ({240 / fator:.0f} s)...", flush=True)
    ger.wait()
    dur = time.monotonic() - t0
    time.sleep(2.0)
    cpu = {"cep_s": cpu_s(cep.pid), "gerador_s": None, "mock3_s": cpu_s(mock.pid)}
    for p in (cep, mock):
        p.send_signal(signal.SIGTERM)
    for p in (cep, mock):
        p.wait(10)

    resumo = json.loads((pasta / "resumo_cep.json").read_text())
    final_ger = {}
    for linha in (pasta / "gerador.log").read_text().splitlines():
        try:
            d = json.loads(linha)
        except json.JSONDecodeError:
            continue
        if d.get("evento") == "gerador_encerrado":
            final_ger = d
    alarmes = [json.loads(x) for x in (pasta / "alarmes.ndjson").read_text().splitlines() if x.strip()]
    e2e = [a["_recebidoMs"] - a["ts"] for a in alarmes]
    r1 = {a["idAlarme"] for a in alarmes if a["regra"] == "R1_CONCENTRACAO"}
    r2 = [a for a in alarmes if a["regra"] == "R2_RESTABELECIMENTO"]
    enviados = final_ger.get("enviados", 0)
    r = {
        "nivel": nome, "casas": casas, "fator": fator, "transporte": transporte,
        "taxa_nominal_pps": round(casas / (60.0 / fator)), "duracao_s": round(dur, 1),
        "enviados_5b": enviados, "recebidos_5a": resumo["recebidos"],
        "taxa_media_recebida_pps": round(resumo["recebidos"] / dur, 1),
        "perdidos_seq": resumo["perdidos_seq"], "descartados_fila": resumo["descartados_fila"],
        "invalidos": resumo["invalidos"], "fila_pico": resumo["fila_pico"],
        "atraso_max_escalonador_ms": final_ger.get("atraso_max_ms"),
        "lat_alarme_ms": resumo["lat_alarme_ms"], "lat_motor_ms": resumo["lat_motor_ms"],
        "lat_ponta_a_ponta_ms": percentis(e2e),
        "alarmes_r1_distintos": len(r1), "alarmes_r2": len(r2), "pacotes_103_2": len(alarmes),
        "rss_pico_cep_mb": resumo["rss_pico_mb"], "cpu_cep_s": cpu["cep_s"],
        "cpu_cep_pct": round(100 * cpu["cep_s"] / dur, 1) if cpu["cep_s"] else None,
    }
    (pasta / "resultado.json").write_text(json.dumps(r, indent=2, ensure_ascii=False))
    print(json.dumps(r, ensure_ascii=False), flush=True)
    return r


def n(x) -> str:
    """Número no formato brasileiro (milhar com ponto)."""
    return f"{x:,.0f}".replace(",", ".") if isinstance(x, (int, float)) else str(x)


def tabela_md(rs: list[dict]) -> str:
    cab = ("| Nível | Casas | Taxa nominal (pkt/s) | Recebidos | Taxa média (pkt/s) | Perdidos (seq) | Descartes fila "
           "| Fila pico | Lat. alarme p50/p99/máx (ms) | Ponta a ponta p99/máx (ms) | Alarmes R1 / R2 | RSS pico (MB) | CPU 5a |\n"
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|\n")
    linhas = []
    for r in rs:
        la, e = r["lat_alarme_ms"], r["lat_ponta_a_ponta_ms"]
        linhas.append(f"| {r['fator']:g}x {r['transporte'].upper()} | {n(r['casas'])} | {n(r['taxa_nominal_pps'])} | "
                      f"{n(r['recebidos_5a'])} | {n(r['taxa_media_recebida_pps'])} | {r['perdidos_seq']} | "
                      f"{r['descartados_fila']} | {r['fila_pico']} | {la.get('p50')}/{la.get('p99')}/{la.get('max')} | "
                      f"{e.get('p99')}/{e.get('max')} | {r['alarmes_r1_distintos']} / {r['alarmes_r2']} | "
                      f"{r['rss_pico_cep_mb']} | {r['cpu_cep_pct']}% |")
    return cab + "\n".join(linhas)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--casas", type=int, default=300_000)
    ap.add_argument("--niveis", type=float, nargs="+", default=[1, 4, 10], help="fatores de aceleração (multiplicam a taxa)")
    ap.add_argument("--transporte", default="tcp", choices=["tcp", "udp"])
    ap.add_argument("--porta-base", type=int, default=25500)
    a = ap.parse_args()
    resource.setrlimit(resource.RLIMIT_NOFILE, (4096, resource.getrlimit(resource.RLIMIT_NOFILE)[1]))
    SAIDA.mkdir(parents=True, exist_ok=True)
    rs = [rodar(a.casas, f, a.porta_base + 10 * i, a.transporte) for i, f in enumerate(a.niveis)]
    md = tabela_md(rs)
    (SAIDA / f"tabela_{a.transporte}.md").write_text(md + "\n", encoding="utf-8")
    (SAIDA / f"resumo_{a.transporte}.json").write_text(json.dumps(rs, indent=2, ensure_ascii=False))
    print("\n" + md)
    return 0


if __name__ == "__main__":
    sys.exit(main())

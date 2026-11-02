#!/usr/bin/env python3
"""Levantamento de speedup da varredura do 5b (questão d da Prática 1): S(k) = T(1) / T(k).

Varre uma vez todas as casas, o mais rápido possível, dividindo-as em k faixas (motor.faixas) e
passando pelo código real de montar o 103/1 (_enviar_casa), mais o carimbo e a codificação NDJSON.

    cpu_threads     k threads, só trabalho de CPU: o GIL deixa uma executar por vez.
    cpu_processos   k processos, mesmo trabalho: cada um tem seu GIL e usa um núcleo de verdade.
    es_threads      k threads, com cada casa esperando uma leitura (E/S) antes de enviar. A espera
                    solta o GIL, como o ping.Send da Prática 1.

    uv run python scripts/speedup.py [--casas 300000] [--repeticoes 5]
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import statistics
import sys
import threading
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "src"))
from str5 import cidade as cid  # noqa: E402
from str5 import config  # noqa: E402
from str5.contrato import pacotes as pk  # noqa: E402
from str5.contrato.codigos import TabelaCodigos  # noqa: E402
from str5.gerador.motor import MotorGerador, faixas  # noqa: E402

SAIDA = RAIZ / "resultados" / "experimentos"


class SaidaCodificada:
    """No lugar do socket: faz o trabalho de CPU do envio (seq e NDJSON), sem a rede."""

    def __init__(self, carimbador: pk.Carimbador):
        self.carimbador = carimbador

    def enviar(self, p: dict) -> None:
        pk.codificar(self.carimbador.carimbar(p))


def montar(casas: int) -> MotorGerador:
    cfg = config.carregar(sets=[f"gerador.sintetico.num_casas={casas}"], ambiente={})
    carimbador = pk.Carimbador("5b")
    return MotorGerador(cfg, cid.carregar(cfg), SaidaCodificada(carimbador), carimbador, TabelaCodigos.de_config(cfg))


def varrer(motor: MotorGerador, faixa: range, espera_s: float, largada) -> None:
    largada.wait()
    for j in faixa:
        if espera_s:
            time.sleep(espera_s)
        motor._enviar_casa(motor.ordem[j])


def medir(motor: MotorGerador, k: int, modo: str, espera_s: float) -> float:
    divisao = faixas(len(motor.ordem), k)
    ctx = mp.get_context("fork")                 # herda a cidade pronta, sem recarregar em cada processo
    processos = modo == "processos"
    largada = ctx.Barrier(k + 1) if processos else threading.Barrier(k + 1)
    tipo = ctx.Process if processos else threading.Thread
    trabalhadores = [tipo(target=varrer, args=(motor, f, espera_s, largada)) for f in divisao]
    for t in trabalhadores:
        t.start()
    largada.wait()                               # criar threads/processos fica fora da medição
    t0 = time.perf_counter()
    for t in trabalhadores:
        t.join()
    return time.perf_counter() - t0


def serie(motor, ks, repeticoes, modo, espera_s=0.0) -> list[dict]:
    pontos = []
    for k in ks:
        tempos = [medir(motor, k, modo, espera_s) for _ in range(repeticoes)]
        t = statistics.median(tempos)
        t1 = pontos[0]["t_s"] if pontos else t
        pontos.append({"k": k, "t_s": round(t, 3), "min_s": round(min(tempos), 3), "max_s": round(max(tempos), 3),
                       "speedup": round(t1 / t, 2), "eficiencia": round(t1 / t / k, 2)})
        print(f"  k={k:<3} T={t:7.3f} s  S={t1 / t:5.2f}  E={t1 / t / k:4.2f}", flush=True)
    return pontos


def br(x: float, casas: int = 2) -> str:
    return f"{x:.{casas}f}".replace(".", ",")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--casas", type=int, default=300_000)
    ap.add_argument("--casas-es", type=int, default=2_000, help="casas na série com espera de E/S")
    ap.add_argument("--espera-ms", type=float, default=2.0, help="leitura simulada de cada casa")
    ap.add_argument("--repeticoes", type=int, default=5)
    ap.add_argument("--threads", type=int, nargs="+", default=[1, 2, 4, 8])
    a = ap.parse_args()
    ks = sorted({*a.threads, os.cpu_count() or 1})   # inclui o valor de gerador.threads=auto
    print(f"núcleos: {os.cpu_count()}; k = {ks}; {a.repeticoes} repetições (mediana)", flush=True)
    motor = montar(a.casas)
    resultado = {"nucleos": os.cpu_count(), "python": sys.version.split()[0], "repeticoes": a.repeticoes,
                 "casas": a.casas, "casas_es": a.casas_es, "espera_ms": a.espera_ms}
    print(f"CPU, threads ({a.casas} casas)", flush=True)
    resultado["cpu_threads"] = serie(motor, ks, a.repeticoes, "threads")
    print(f"CPU, processos ({a.casas} casas)", flush=True)
    resultado["cpu_processos"] = serie(motor, ks, a.repeticoes, "processos")
    print(f"E/S, threads ({a.casas_es} casas, {a.espera_ms:g} ms por casa)", flush=True)
    resultado["es_threads"] = serie(montar(a.casas_es), ks, a.repeticoes, "threads", a.espera_ms / 1000)

    linhas = ["| k | CPU, threads: T (s) | S | CPU, processos: T (s) | S | E/S, threads: T (s) | S |", "|---|---|---|---|---|---|---|"]
    for ct, cp, et in zip(resultado["cpu_threads"], resultado["cpu_processos"], resultado["es_threads"]):
        linhas.append(f"| {ct['k']} | {br(ct['t_s'])} | {br(ct['speedup'])} | {br(cp['t_s'])} | {br(cp['speedup'])} "
                      f"| {br(et['t_s'])} | {br(et['speedup'])} |")
    SAIDA.mkdir(parents=True, exist_ok=True)
    (SAIDA / "speedup.md").write_text("\n".join(linhas) + "\n", encoding="utf-8")
    (SAIDA / "speedup.json").write_text(json.dumps(resultado, indent=2, ensure_ascii=False), encoding="utf-8")
    print("\n".join(linhas))
    return 0


if __name__ == "__main__":
    sys.exit(main())

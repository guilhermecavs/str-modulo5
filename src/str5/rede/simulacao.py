"""Simulador da rede de medição (AMI) entre os medidores das casas e o concentrador do 5b.

Em medição inteligente real os medidores falam com o concentrador por rádio (RF mesh) ou pela
própria rede elétrica (PLC), e aí perda e atraso acontecem. O TCP entre 5b e 5a continua
confiável; o que se simula aqui é o trecho casa -> concentrador, ANTES do envio:

  perda_pct   o 103/1 da casa não chega. Ele consome um número de seq, então o 5a enxerga a
              lacuna e contabiliza a perda (mesma métrica que uma perda real no transporte).
  atraso_ms   cada 103/1 espera esse tempo numa fila temporizada antes de sair.
  jitter_ms   variação uniforme ± em torno do atraso (pacotes podem sair fora de ordem).

Os parâmetros podem ser mudados com o sistema rodando (página web, CLI `rede`).
"""
from __future__ import annotations

import heapq
import itertools
import random
import threading
import time

from str5.log import evento, obter


class RedeSimulada:
    def __init__(self, saida, carimbador, perda_pct: float = 0.0, atraso_ms: float = 0.0, jitter_ms: float = 0.0,
                 semente: int = 7):
        self.saida = saida
        self.carimbador = carimbador
        self.log = obter("gerador.rede_simulada")
        self._rnd = random.Random(semente)
        self._trava = threading.Lock()
        self._cond = threading.Condition(self._trava)
        self._fila: list[tuple[float, int, dict]] = []   # heap (instante de saída, desempate, pacote)
        self._ordem = itertools.count()
        self._parar = False
        self.descartados = 0
        self.atrasados = 0
        self.perda_pct = self.atraso_ms = self.jitter_ms = 0.0
        self.configurar(perda_pct, atraso_ms, jitter_ms)
        self._thread = threading.Thread(target=self._liberar, name="gerador.rede_simulada", daemon=True)
        self._thread.start()

    def configurar(self, perda_pct: float, atraso_ms: float, jitter_ms: float) -> dict:
        if not (0 <= perda_pct <= 100 and atraso_ms >= 0 and jitter_ms >= 0):
            raise ValueError("perda entre 0 e 100%; atraso e jitter >= 0")
        with self._trava:
            self.perda_pct, self.atraso_ms, self.jitter_ms = float(perda_pct), float(atraso_ms), float(jitter_ms)
        evento(self.log, "rede_simulada", perda_pct=perda_pct, atraso_ms=atraso_ms, jitter_ms=jitter_ms)
        return self.estado()

    def estado(self) -> dict:
        return {"perdaPct": self.perda_pct, "atrasoMs": self.atraso_ms, "jitterMs": self.jitter_ms,
                "descartados": self.descartados, "naFila": len(self._fila)}

    @property
    def ativa(self) -> bool:
        return bool(self.perda_pct or self.atraso_ms or self.jitter_ms)

    def enviar(self, p: dict) -> None:
        with self._trava:                 # várias threads do escalonador passam por aqui
            perdido = bool(self.perda_pct) and self._rnd.random() * 100 < self.perda_pct
            if perdido:
                self.descartados += 1
            espera = max(0.0, self.atraso_ms + self._rnd.uniform(-self.jitter_ms, self.jitter_ms)) / 1000.0
            imediato = not (self.atraso_ms or self.jitter_ms)
        if perdido:
            self.carimbador.carimbar(p)   # consome o seq: o 5a vê a lacuna = pacote perdido
            return
        if imediato:
            self.saida.enviar(p)
            return
        with self._cond:
            heapq.heappush(self._fila, (time.monotonic() + espera, next(self._ordem), p))
            self.atrasados += 1
            self._cond.notify()

    def _liberar(self) -> None:
        while True:
            with self._cond:
                while not self._parar and not self._fila:
                    self._cond.wait()
                if self._parar:
                    return
                quando = self._fila[0][0]
                agora = time.monotonic()
                if quando > agora:
                    self._cond.wait(quando - agora)
                    continue
                prontos = []
                while self._fila and self._fila[0][0] <= agora:
                    prontos.append(heapq.heappop(self._fila)[2])
            for p in prontos:
                self.saida.enviar(p)

    def parar(self) -> None:
        with self._cond:
            self._parar = True
            self._cond.notify_all()
        self._thread.join(timeout=2)

    # a interface de saída do resto do 5b (status, página) continua olhando a saída real
    def resumo(self) -> dict:
        return self.saida.resumo()

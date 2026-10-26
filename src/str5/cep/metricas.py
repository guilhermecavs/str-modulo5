"""Métricas de tempo real do 5a: latência, throughput, perdas, fila e memória."""
from __future__ import annotations

import csv
import random
import resource
import sys
import threading
from pathlib import Path


def rss_mb() -> float:
    """Pico de memória residente do processo (MB)."""
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return r / (1024 * 1024) if sys.platform == "darwin" else r / 1024  # macOS: bytes; Linux: KB


class Latencias:
    """Reservatório (amostragem uniforme, memória fixa) + máximo/contagem exatos."""

    def __init__(self, capacidade: int, semente: int = 1):
        self.capacidade = capacidade
        self.amostras: list[float] = []
        self.n = 0
        self.maximo = 0.0
        self.soma = 0.0
        self._rnd = random.Random(semente)
        self._trava = threading.Lock()

    def registrar(self, ms: float) -> None:
        with self._trava:
            self.n += 1
            self.soma += ms
            if ms > self.maximo:
                self.maximo = ms
            if len(self.amostras) < self.capacidade:
                self.amostras.append(ms)
            else:
                j = self._rnd.randrange(self.n)
                if j < self.capacidade:
                    self.amostras[j] = ms

    def percentis(self) -> dict:
        with self._trava:
            if not self.amostras:
                return {"n": 0}
            s = sorted(self.amostras)
            def p(q):
                return round(s[min(len(s) - 1, int(q * len(s)))], 3)
            return {"n": self.n, "media": round(self.soma / self.n, 3), "p50": p(0.50), "p95": p(0.95),
                    "p99": p(0.99), "max": round(self.maximo, 3)}


class RegistroCSV:
    def __init__(self, caminho: Path | None):
        self.caminho = caminho
        self._escritor = None
        self._arquivo = None

    def escrever(self, linha: dict) -> None:
        if not self.caminho:
            return
        if self._escritor is None:
            self.caminho.parent.mkdir(parents=True, exist_ok=True)
            novo = not self.caminho.exists()
            self._arquivo = open(self.caminho, "a", newline="", encoding="utf-8")
            self._escritor = csv.DictWriter(self._arquivo, fieldnames=list(linha), extrasaction="ignore")
            if novo:
                self._escritor.writeheader()
        self._escritor.writerow(linha)
        self._arquivo.flush()

    def fechar(self) -> None:
        if self._arquivo:
            self._arquivo.close()

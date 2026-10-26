"""Monitor de tarefas de tempo real: mede cada ativação de cada tarefa do 5a e do 5b.

Modelo clássico de STR (Liu & Layland / análise de tempo de resposta):
    tarefa τi = (Ti período ou separação mínima, Di prazo relativo, Ci tempo de execução)
    para cada ativação k:  liberação r_k   início s_k   término f_k
        tempo de execução   C = f_k − s_k
        tempo de resposta   R = f_k − r_k          (inclui espera na fila e disputa por CPU/GIL)
        jitter de liberação J = s_k − r_k          (atraso para começar)
        perda de prazo      R > D

O monitor guarda: percentis por reservatório (memória fixa), máximo exato (o pior tempo
OBSERVADO, que é a estimativa de WCET por medição) e um histograma de faixas logarítmicas com
contagem exata de todas as ativações. O custo por registro é de ~1 µs.
"""
from __future__ import annotations

import bisect
import math
import sys
import threading
from dataclasses import dataclass

from str5.cep.metricas import Latencias

# faixas do histograma (ms): [0, 0.01) [0.01, 0.02) ... [100, ∞)
FAIXAS_MS = [0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100]


def rotulo_faixa(i: int) -> str:
    if i == 0:
        return f"<{FAIXAS_MS[0]:g}"
    if i == len(FAIXAS_MS):
        return f"≥{FAIXAS_MS[-1]:g}"
    return f"{FAIXAS_MS[i - 1]:g}–{FAIXAS_MS[i]:g}"


@dataclass
class Definicao:
    nome: str
    tipo: str            # "periodica" | "esporadica"
    periodo_ms: float | None  # Ti (periódica) ou separação mínima de projeto (esporádica); None = medição de cadeia
    prazo_ms: float      # Di
    descricao: str = ""


class Tarefa:
    def __init__(self, d: Definicao, amostras: int = 20000):
        self.d = d
        self.execucao = Latencias(amostras, semente=1)
        self.resposta = Latencias(amostras, semente=2)
        self.jitter = Latencias(amostras, semente=3)
        self.hist_resposta = [0] * (len(FAIXAS_MS) + 1)
        self.ativacoes = 0
        self.perdas_prazo = 0
        self.soma_exec_ms = 0.0
        self._trava = threading.Lock()

    def registrar(self, liberacao: float, inicio: float, fim: float) -> None:
        """Instantes em segundos, todos do MESMO relógio (perf_counter ou monotonic)."""
        c = (fim - inicio) * 1000.0
        r = (fim - liberacao) * 1000.0
        j = max(0.0, (inicio - liberacao) * 1000.0)
        self.execucao.registrar(c)
        self.resposta.registrar(r)
        self.jitter.registrar(j)
        with self._trava:
            self.ativacoes += 1
            self.soma_exec_ms += c
            self.hist_resposta[bisect.bisect_right(FAIXAS_MS, r)] += 1
            if r > self.d.prazo_ms:
                self.perdas_prazo += 1

    def resumo(self, duracao_s: float) -> dict:
        with self._trava:
            ativ, soma, perdas, hist = self.ativacoes, self.soma_exec_ms, self.perdas_prazo, list(self.hist_resposta)
        taxa = ativ / duracao_s if duracao_s > 0 else 0.0
        # utilização medida: fração do tempo de CPU que a tarefa ocupou
        u_medida = (soma / 1000.0) / duracao_s if duracao_s > 0 else 0.0
        return {
            "nome": self.d.nome, "tipo": self.d.tipo, "descricao": self.d.descricao,
            "T_ms": self.d.periodo_ms, "D_ms": self.d.prazo_ms,
            "ativacoes": ativ, "taxa_por_s": round(taxa, 2),
            "C_ms": self.execucao.percentis(), "R_ms": self.resposta.percentis(), "J_ms": self.jitter.percentis(),
            "U_medida": round(u_medida, 5),
            "U_projeto": (round(self.execucao.percentis().get("p99", 0.0) / self.d.periodo_ms, 5)
                          if self.d.periodo_ms else None),
            "perdas_prazo": perdas, "hist_R": {rotulo_faixa(i): n for i, n in enumerate(hist) if n},
        }


class Registro:
    def __init__(self):
        self.tarefas: dict[str, Tarefa] = {}
        self._trava = threading.Lock()

    def tarefa(self, d: Definicao) -> Tarefa:
        with self._trava:
            if d.nome not in self.tarefas:
                self.tarefas[d.nome] = Tarefa(d)
            return self.tarefas[d.nome]

    def resumo(self, duracao_s: float) -> dict:
        tarefas = [t.resumo(duracao_s) for t in self.tarefas.values()]
        return {"duracao_s": round(duracao_s, 1), "gil_switch_ms": round(sys.getswitchinterval() * 1000, 3),
                "U_medida_total": round(sum(t["U_medida"] for t in tarefas), 4), "tarefas": tarefas}


_REGISTRO = Registro()


def registro() -> Registro:
    return _REGISTRO


def configurar(cfg) -> None:
    """Aplica tempo_real.gil_switch_ms (intervalo de troca do GIL: fonte de bloqueio B na análise)."""
    ms = cfg.caminho("tempo_real.gil_switch_ms", None)
    if ms:
        sys.setswitchinterval(float(ms) / 1000.0)


def limite_resposta(alvo: dict, outras: list[dict], gil_ms: float, n_threads: int) -> float:
    """Limite superior (conservador) do tempo de resposta de `alvo`, à moda da RTA.

        R = C_i + B + Σ_j ⌈R / T_j⌉ · C_j       (iterado até convergir)

    Threads Python não têm prioridade fixa: o GIL é passado em rodízio a cada `gil_ms`.
    Por isso: B = (n_threads − 1) · gil_ms (no pior caso a tarefa espera uma fatia de cada
    outra thread pronta) e a interferência inclui TODAS as outras tarefas. Para a própria
    tarefa usa o pior tempo de execução observado (máx.); para a interferência das outras usa o
    p99 de C (um pico raro, ex.: coletor de lixo, multiplicado por milhares de ativações por
    segundo daria um limite sem sentido físico). Tarefas com T = None (medições de cadeia, cujo
    trabalho já está dentro de outra tarefa) não entram como interferência.
    """
    c = alvo["C_ms"].get("max", 0.0)
    b = max(0, n_threads - 1) * gil_ms
    r = c + b
    for _ in range(100):
        novo = c + b + sum(math.ceil(r / o["T_ms"]) * o["C_ms"].get("p99", 0.0) for o in outras if o["T_ms"])
        if abs(novo - r) < 1e-6:
            break
        r = novo
        if r > 10 * alvo["D_ms"]:
            break  # não converge: não escalonável sob estas hipóteses
    return round(r, 3)

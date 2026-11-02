"""Motor do 5b: estado das casas, eventos ativos (criar/apagar por área) e escalonador da telemetria.

Escalonador: cada casa envia 1 telemetria por período (60 s / fator_aceleracao). As casas são
embaralhadas (semente) e distribuídas uniformemente ao longo do período: a casa na posição j
envia no instante j * período / N. Assim 300k casas geram ~5.000 pacotes/s constantes, sem rajada
no segundo zero, e casas vizinhas não enviam juntas (como medidores reais).

Com gerador.threads = k, as posições são divididas em k faixas e cada thread cuida da sua, como os
IPs na Prática 1: número de threads estático (k) ou dinâmico ("auto", um por núcleo) e a última faixa
leva o resto. As threads compartilham o vetor codigo_casa e os contadores, protegidos por mutex.
"""
from __future__ import annotations

import itertools
import logging
import os
import random
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field

from str5.cidade import Cidade, nivel_canonico
from str5.config import periodo_efetivo_ms
from str5.contrato import pacotes as pk
from str5.contrato.codigos import NORMAL, TabelaCodigos
from str5.log import evento, obter
from str5.tempo_real import Definicao, registro


@dataclass
class EventoGerador:
    id: str
    codigo: int
    descricao: str
    casas: list[int]           # índices na cidade
    criado_ms: int = field(default_factory=pk.agora_ms)


def faixas(total: int, k: int) -> list[range]:
    """Divide as posições [0, total) em k faixas iguais; a última leva o resto (Prática 1, seção 3.5)."""
    k = max(1, min(k, total))
    por_thread = total // k
    return [range(i * por_thread, total if i == k - 1 else (i + 1) * por_thread) for i in range(k)]


def num_threads(valor) -> int:
    """gerador.threads: inteiro >= 1 (estático) ou "auto" (dinâmico: um por núcleo)."""
    k = (os.cpu_count() or 1) if valor == "auto" else int(valor)
    if k < 1:
        raise ValueError(f"gerador.threads precisa ser >= 1 ou auto, veio {valor!r}")
    return k


class MotorGerador:
    def __init__(self, cfg, cidade: Cidade, saida, carimbador: pk.Carimbador, codigos: TabelaCodigos):
        self.cfg = cfg
        self.cidade = cidade
        self.saida = saida
        self.carimbador = carimbador
        self.codigos = codigos
        self.log = obter("gerador.motor")
        ext = cfg.caminho("contrato.extensoes_v11")
        self.envia_normal = bool(ext["codigo_normal"])
        self.envia_topologia = bool(ext["topologia"])
        self.envio_imediato = bool(cfg.caminho("gerador.envio_imediato_na_mudanca"))
        self.periodo_s = periodo_efetivo_ms(cfg) / 1000.0
        self.passo_s = cfg.caminho("gerador.passo_ms") / 1000.0
        self.rnd = random.Random(cfg.caminho("gerador.sintetico.semente"))
        self.codigo_casa = [NORMAL] * len(cidade)
        self.eventos: OrderedDict[str, EventoGerador] = OrderedDict()
        self._eventos_da_casa: dict[int, list[str]] = {}  # casa -> pilha de ids de eventos que a cobrem
        self._contador_eventos = itertools.count(1)
        self._contador_idevento = itertools.count(1)
        self._trava = threading.Lock()
        self._trava_contagem = threading.Lock()  # contadores atualizados por todas as threads
        self.ordem = list(range(len(cidade)))
        random.Random(cfg.caminho("gerador.sintetico.semente")).shuffle(self.ordem)
        self.enviados_por_codigo: dict[int, int] = {}
        self.atraso_max_s = 0.0
        self._parar = threading.Event()
        self.threads = num_threads(cfg.caminho("gerador.threads", 1))
        self._threads: list[threading.Thread] = []
        self._t0 = 0.0

    # ------------------------------------------------------------ eventos
    def selecionar(self, nivel: str, alvo: str) -> list[int]:
        areas = self.cidade.areas(nivel)
        if alvo not in areas:
            raise KeyError(f"{nivel_canonico(nivel)} {alvo!r} não existe na base")
        return list(areas[alvo])

    def selecionar_isoladas(self, quantidade: int) -> list[int]:
        """Casas espalhadas, cada uma numa quadra diferente (não devem gerar alarme)."""
        quadras = list(self.cidade.areas("quadra").values())
        escolhidas = self.rnd.sample(quadras, min(quantidade, len(quadras)))
        return [self.rnd.choice(q) for q in escolhidas]

    def criar(self, codigo: int, casas: list[int], descricao: str, pct: float = 100.0, id_evento: str | None = None) -> EventoGerador:
        if not self.codigos.conhecido(codigo) or codigo == NORMAL:
            evento(self.log, "codigo_fora_da_tabela", logging.WARNING, codigo=codigo)
        if pct < 100.0:
            casas = self.rnd.sample(casas, max(1, round(len(casas) * pct / 100.0)))
        with self._trava:
            eid = id_evento or f"E{next(self._contador_eventos)}"
            if eid in self.eventos:
                raise KeyError(f"já existe evento {eid}")
            ev = EventoGerador(eid, codigo, descricao, casas)
            self.eventos[eid] = ev
            for i in casas:
                self._eventos_da_casa.setdefault(i, []).append(eid)
                self.codigo_casa[i] = codigo
        evento(self.log, "evento_criado", id=eid, codigo=codigo, nome=self.codigos.nome(codigo), casas=len(casas),
               descricao=descricao)
        if self.envio_imediato:
            for i in casas:
                self._enviar_casa(i)
        return ev

    def apagar(self, eid: str) -> EventoGerador:
        with self._trava:
            ev = self.eventos.pop(eid)
            for i in ev.casas:
                pilha = self._eventos_da_casa.get(i, [])
                if eid in pilha:
                    pilha.remove(eid)
                if pilha:
                    self.codigo_casa[i] = self.eventos[pilha[-1]].codigo  # evento mais recente que ainda cobre
                else:
                    self._eventos_da_casa.pop(i, None)
                    self.codigo_casa[i] = NORMAL
        evento(self.log, "evento_apagado", id=eid, casas=len(ev.casas))
        if self.envio_imediato:
            for i in ev.casas:
                self._enviar_casa(i)
        return ev

    def apagar_todos(self) -> int:
        ids = list(self.eventos)
        for eid in ids:
            self.apagar(eid)
        return len(ids)

    def eventos_snapshot(self) -> list[EventoGerador]:
        """Cópia da lista de eventos ativos (leitura segura de outra thread, ex.: a interface web)."""
        with self._trava:
            return list(self.eventos.values())

    def afetadas_snapshot(self) -> list[tuple[int, int]]:
        """(índice da casa, código atual) de todas as casas afetadas, copiado sob a trava."""
        with self._trava:
            return [(i, self.codigo_casa[i]) for i in self._eventos_da_casa]

    def casas_afetadas(self) -> int:
        return len(self._eventos_da_casa)

    # ------------------------------------------------------------ telemetria
    def _enviar_casa(self, i: int) -> None:
        codigo = self.codigo_casa[i]
        if codigo == NORMAL and not self.envia_normal:
            return  # modo v1.0: só eventos != 0 trafegam
        c = self.cidade.casas[i]
        campos = {"idEvento": f"5b-{next(self._contador_idevento)}", "codigoEvento": codigo, "idCasa": c.idCasa,
                  "quadra": c.quadra, "lat": c.lat, "lon": c.lon}
        if self.envia_topologia:
            if c.idTransformador:
                campos["idTransformador"] = c.idTransformador
            if c.idAlimentador:
                campos["idAlimentador"] = c.idAlimentador
        self.saida.enviar(self.carimbador.novo(pk.EVENTO_GEO, **campos))
        with self._trava_contagem:
            self.enviados_por_codigo[codigo] = self.enviados_por_codigo.get(codigo, 0) + 1

    def iniciar(self) -> "MotorGerador":
        divisao = faixas(len(self.ordem), self.threads)
        evento(self.log, "escalonador_iniciado", casas=len(self.ordem), periodo_s=round(self.periodo_s, 3),
               taxa_media_pps=round(len(self.ordem) / self.periodo_s, 1), envia_normal=self.envia_normal,
               threads=len(divisao))
        self._t0 = time.monotonic()
        for i, faixa in enumerate(divisao):
            t = threading.Thread(target=self._escalonar, args=(i, len(divisao), faixa),
                                 name=f"gerador.escalonador[{i}]", daemon=True)
            t.start()
            self._threads.append(t)
        return self

    def parar(self) -> None:
        self._parar.set()
        for t in self._threads:
            t.join(timeout=2)

    def _escalonar(self, indice: int, total_threads: int, faixa: range) -> None:
        n = len(faixa)
        t0 = self._t0
        proximo = t0 + indice * self.passo_s / total_threads  # defasadas: não acordam todas juntas
        monitorar = bool(self.cfg.caminho("tempo_real.monitorar", False))
        tarefa = registro().tarefa(Definicao(
            "escalonador_5b", "periodica", self.passo_s * 1000, self.passo_s * 1000,
            "acorda a cada passo e envia os 103/1 devidos (telemetria espalhada no período)"))
        feitos = 0
        self._parar.wait(max(0.0, proximo - time.monotonic()))
        while not self._parar.is_set():
            liberacao = proximo                 # instante em que esta ativação deveria começar
            agora = time.monotonic()
            devidos = int((agora - t0) / self.periodo_s * n)  # quantos envios já deveriam ter acontecido
            atraso = (devidos - feitos) / n * self.periodo_s
            for j in range(feitos, devidos):
                self._enviar_casa(self.ordem[faixa.start + j % n])
            feitos = devidos
            with self._trava_contagem:
                self.atraso_max_s = max(self.atraso_max_s, atraso)
            if monitorar:
                tarefa.registrar(liberacao, agora, time.monotonic())
            proximo += self.passo_s
            espera = proximo - time.monotonic()
            if espera > 0:
                self._parar.wait(espera)
            else:
                proximo = time.monotonic()  # atrasado: não acumula dívida de sono

    def resumo(self) -> dict:
        return {"eventos_ativos": len(self.eventos), "casas_afetadas": self.casas_afetadas(),
                "enviados_por_codigo": dict(self.enviados_por_codigo), "threads": len(self._threads),
                "atraso_max_ms": round(self.atraso_max_s * 1000, 1)}

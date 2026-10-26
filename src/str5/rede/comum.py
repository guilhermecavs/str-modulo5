"""Partes comuns de recepção e envio, independentes do transporte (TCP ou UDP)."""
from __future__ import annotations

import collections
import logging
import threading
import time
from typing import Callable

from str5.contrato import pacotes as pk
from str5.log import evento, obter

# ao_pacote(pacote_validado, instante_recepcao_perf_counter)
AoPacote = Callable[[dict, float], None]
# ao_enviado(pacote_carimbado, instante_envio_perf_counter)
AoEnviado = Callable[[dict, float], None]


class ContabilidadeRecepcao:
    """Decodifica linhas, conta inválidos, rastreia seq e emissores. Thread-safe."""

    LOG_INVALIDOS_PRIMEIROS = 20     # registra os 20 primeiros inválidos em detalhe...
    LOG_INVALIDOS_A_CADA = 1000      # ...e depois 1 a cada 1000 (não inunda o log sob ataque)

    def __init__(self, nome: str, ao_pacote: AoPacote):
        self.log = obter(nome)
        self.ao_pacote = ao_pacote
        self.seq = pk.RastreadorSeq()
        self.recebidos = 0
        self.invalidos = 0
        self.heartbeats = 0
        self.desconhecidos = 0
        self.emissores_ativos: dict[str, float] = {}   # chave do emissor -> último instante (monotonic)
        self.emissores_perdidos = 0
        self._trava = threading.Lock()

    def tratar_linha(self, linha: bytes, origem: str, t: float) -> dict | None:
        try:
            p = pk.decodificar(linha)
        except pk.ErroPacote as e:
            with self._trava:
                self.invalidos += 1
                n = self.invalidos
            if n <= self.LOG_INVALIDOS_PRIMEIROS or n % self.LOG_INVALIDOS_A_CADA == 0:
                evento(self.log, "pacote_invalido_descartado", logging.WARNING, origem=origem, motivo=str(e),
                       amostra=linha[:120].decode("utf-8", "replace"), total_invalidos=n)
            return None
        perdidos = self.seq.registrar(p["modulo"], p["idOrigem"], p["seq"])
        if perdidos:
            evento(self.log, "lacuna_seq", logging.WARNING, emissor=f"{p['modulo']}#{p['idOrigem']}",
                   perdidos=perdidos, seq=p["seq"])
        with self._trava:
            self.recebidos += 1
            if p["tipo"] == pk.HEARTBEAT:
                self.heartbeats += 1
            elif p["tipo"] not in pk.ESQUEMAS:
                self.desconhecidos += 1
        if p["tipo"] not in pk.ESQUEMAS:
            evento(self.log, "tipo_desconhecido_ignorado", logging.DEBUG, tipo=p["tipo"], origem=origem)
            return p
        self.ao_pacote(p, t)
        return p

    def resumo(self) -> dict:
        with self._trava:
            return {"recebidos": self.recebidos, "invalidos": self.invalidos, "heartbeats": self.heartbeats,
                    "desconhecidos": self.desconhecidos, "perdidos_seq": self.seq.total_perdidos(),
                    "emissores_ativos": len(self.emissores_ativos), "emissores_perdidos": self.emissores_perdidos}


class FilaSaida:
    """Fila limitada de pacotes pendentes de envio (buffer enquanto o receptor está fora).

    Cheia -> descarta o mais antigo e contabiliza (memória limitada, nunca bloqueia quem produz).
    """

    def __init__(self, maximo: int):
        self.maximo = maximo
        self._fila: collections.deque[dict] = collections.deque()
        self.cond = threading.Condition()
        self.descartados = 0

    def colocar(self, p: dict) -> None:
        with self.cond:
            if len(self._fila) >= self.maximo:
                self._fila.popleft()
                self.descartados += 1
            self._fila.append(p)
            self.cond.notify()

    def devolver(self, lote: list[dict]) -> None:
        """Recoloca na frente (em ordem) um lote que não pôde ser enviado."""
        with self.cond:
            self._fila.extendleft(reversed(lote))

    def retirar_lote(self, maximo: int, espera_s: float) -> list[dict]:
        with self.cond:
            if not self._fila:
                self.cond.wait(espera_s)
            n = min(maximo, len(self._fila))
            return [self._fila.popleft() for _ in range(n)]

    def acordar(self) -> None:
        with self.cond:
            self.cond.notify_all()

    def __len__(self) -> int:
        return len(self._fila)


class EnvioBase:
    """Interface comum de saída (TCP cliente ou UDP)."""

    LOTE_MAX = 512

    def __init__(self, cfg, nome: str, carimbador: pk.Carimbador, ao_enviado: AoEnviado | None = None):
        self.cfg = cfg
        self.log = obter(nome)
        self.carimbador = carimbador
        self.ao_enviado = ao_enviado
        self.heartbeat_s = cfg.caminho("transporte.heartbeat_ms") / 1000.0
        self.fila = FilaSaida(int(cfg.caminho("transporte.buffer_saida_max")))
        self.enviados = 0
        self.heartbeats_enviados = 0
        self._parar = threading.Event()
        self._thread: threading.Thread | None = None
        self._ultimo_hb = 0.0

    def enviar(self, p: dict) -> None:
        """Enfileira um pacote (sem seq; o seq é carimbado no envio)."""
        self.fila.colocar(p)

    def iniciar(self) -> "EnvioBase":
        self._thread = threading.Thread(target=self._laco, name=self.log.name, daemon=True)
        self._thread.start()
        return self

    def parar(self, esvaziar_s: float = 0.0) -> None:
        fim = time.monotonic() + esvaziar_s
        while esvaziar_s and len(self.fila) and time.monotonic() < fim:
            time.sleep(0.01)
        self._parar.set()
        self.fila.acordar()
        if self._thread:
            self._thread.join(timeout=2)

    def _hora_do_heartbeat(self) -> bool:
        return time.monotonic() - self._ultimo_hb >= self.heartbeat_s

    def _espera_ate_heartbeat(self) -> float:
        return max(0.0, self.heartbeat_s - (time.monotonic() - self._ultimo_hb))

    def _laco(self) -> None:  # pragma: no cover - implementado nas subclasses
        raise NotImplementedError

    @property
    def conectado(self) -> bool:
        return True

    def resumo(self) -> dict:
        return {"enviados": self.enviados, "heartbeats": self.heartbeats_enviados, "pendentes": len(self.fila),
                "descartados_buffer": self.fila.descartados, "conectado": self.conectado}

"""Transporte UDP broadcast (alternativa prevista no contrato).

* Um datagrama = um pacote NDJSON (com o '\\n' final).
* 103/2 acima de transporte.udp.tamanho_max_bytes é dividido em vários 103/2 com o
  MESMO idAlarme, cada um com uma parte de casasAfetadas; o módulo 3 já une as listas
  pelo idAlarme (regra do contrato v1.1), então nenhum campo novo é necessário.
* Recepção: uma thread lê o socket; o timeout de 3 s por emissor é vigiado por outra thread.
"""
from __future__ import annotations

import logging
import socket
import threading
import time

from str5.contrato import pacotes as pk
from str5.log import evento
from str5.rede.comum import AoEnviado, AoPacote, ContabilidadeRecepcao, EnvioBase

TAM_DATAGRAMA_MAX = 65507


def fragmentar(p: dict, max_bytes: int) -> list[dict]:
    """Divide um 103/2 grande em vários (mesmo idAlarme), cada um cabendo em max_bytes.

    O seq ainda não foi carimbado; reservamos 20 bytes para ele.
    """
    if p.get("tipo") != pk.ALARME_CEP or len(pk.codificar({**p, "seq": 10**15})) <= max_bytes:
        return [p]
    casas = p["casasAfetadas"]
    base = len(pk.codificar({**p, "seq": 10**15, "casasAfetadas": []}))
    if base >= max_bytes:
        raise ValueError("cabeçalho do 103/2 não cabe em um datagrama")
    partes, atual, tam = [], [], base
    for c in casas:
        extra = len(str(c)) + 1
        if atual and tam + extra > max_bytes:
            partes.append(atual)
            atual, tam = [], base
        atual.append(c)
        tam += extra
    if atual:
        partes.append(atual)
    return [{**p, "casasAfetadas": parte} for parte in partes]


class EmissorUDP(EnvioBase):
    def __init__(self, cfg, host: str, porta: int, carimbador: pk.Carimbador, nome: str = "rede.udp",
                 ao_enviado: AoEnviado | None = None):
        super().__init__(cfg, nome, carimbador, ao_enviado)
        self.destino = (host, porta)
        self.max_bytes = int(cfg.caminho("transporte.udp.tamanho_max_bytes"))
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        self.fragmentados = 0
        self.erros_envio = 0

    def enviar(self, p: dict) -> None:
        partes = fragmentar(p, self.max_bytes)
        if len(partes) > 1:
            self.fragmentados += 1
        for parte in partes:
            self.fila.colocar(parte)

    def _mandar(self, p: dict) -> bool:
        try:
            self.sock.sendto(pk.codificar(p), self.destino)
            return True
        except OSError as e:
            self.erros_envio += 1
            if self.erros_envio <= 5:
                evento(self.log, "erro_envio_udp", logging.WARNING, destino=f"{self.destino[0]}:{self.destino[1]}",
                       erro=str(e))
            return False

    def _laco(self) -> None:
        evento(self.log, "emissor_udp_pronto", destino=f"{self.destino[0]}:{self.destino[1]}")
        while not self._parar.is_set():
            lote = self.fila.retirar_lote(self.LOTE_MAX, self._espera_ate_heartbeat())
            for p in lote:
                if p.get("seq") is None:
                    self.carimbador.carimbar(p)
                if self._mandar(p):
                    self.enviados += 1
                    if self.ao_enviado:
                        self.ao_enviado(p, time.perf_counter())
            if self._hora_do_heartbeat():
                self._mandar(self.carimbador.heartbeat(int(self.heartbeat_s * 1000)))
                self._ultimo_hb = time.monotonic()
                self.heartbeats_enviados += 1
        self.sock.close()


class ReceptorUDP:
    def __init__(self, cfg, host: str, porta: int, ao_pacote: AoPacote, nome: str = "rede.receptor_udp"):
        self.host, self.porta = host, porta
        self.conta = ContabilidadeRecepcao(nome, ao_pacote)
        self.log = self.conta.log
        self.timeout_s = cfg.caminho("transporte.timeout_emissor_ms") / 1000.0
        self._parar = threading.Event()
        self._threads: list[threading.Thread] = []
        self.sock: socket.socket | None = None

    def iniciar(self) -> "ReceptorUDP":
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 * 1024 * 1024)
        s.bind(("" if self.host in ("0.0.0.0", "") else self.host, self.porta))
        s.settimeout(0.2)
        self.sock = s
        self.porta = s.getsockname()[1]
        for alvo, nome in ((self._receber, "recv"), (self._vigiar, "vigia")):
            t = threading.Thread(target=alvo, name=f"{self.log.name}.{nome}", daemon=True)
            t.start()
            self._threads.append(t)
        evento(self.log, "servidor_escutando", host=self.host, porta=self.porta, transporte="udp")
        return self

    def parar(self) -> None:
        self._parar.set()
        for t in self._threads:
            t.join(timeout=2)
        if self.sock:
            self.sock.close()

    def _receber(self) -> None:
        conta = self.conta
        while not self._parar.is_set():
            try:
                dados, addr = self.sock.recvfrom(TAM_DATAGRAMA_MAX)
            except socket.timeout:
                continue
            except OSError:
                break
            t = time.perf_counter()
            origem = f"{addr[0]}:{addr[1]}"
            for linha in dados.split(b"\n"):
                if not linha.strip():
                    continue
                p = conta.tratar_linha(linha, origem, t)
                if p is not None:
                    chave = f"{p['modulo']}#{p['idOrigem']}@{origem}"
                    if chave not in conta.emissores_ativos:
                        evento(self.log, "emissor_conectado", emissor=chave)
                    conta.emissores_ativos[chave] = time.monotonic()

    def _vigiar(self) -> None:
        """3 s sem nenhum pacote de um emissor = emissor perdido."""
        conta = self.conta
        while not self._parar.wait(0.25):
            agora = time.monotonic()
            for chave, visto in list(conta.emissores_ativos.items()):
                if agora - visto > self.timeout_s:
                    conta.emissores_ativos.pop(chave, None)
                    conta.emissores_perdidos += 1
                    evento(self.log, "emissor_perdido", logging.WARNING, emissor=chave, motivo="timeout_sem_pacote")

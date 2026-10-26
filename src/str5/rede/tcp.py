"""Transporte TCP do contrato (seção 3.3).

ServidorTCP (quem recebe): porta fixa, UMA THREAD POR EMISSOR, NDJSON, TCP_NODELAY,
    3 s sem nenhum pacote (ou conexão fechada) = emissor perdido.
ClienteTCP (quem envia): conexão persistente, TCP_NODELAY, heartbeat 1/1 a cada 1 s,
    reconexão a cada 500 ms e buffer de pendentes enquanto o servidor está fora.
"""
from __future__ import annotations

import logging
import select
import socket
import threading
import time

from str5.contrato import pacotes as pk
from str5.log import evento
from str5.rede.comum import AoEnviado, AoPacote, ContabilidadeRecepcao, EnvioBase
from str5.tempo_real import Definicao, registro


def _nodelay(s: socket.socket) -> None:
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)


class ServidorTCP:
    TAM_RECV = 65536

    def __init__(self, cfg, host: str, porta: int, ao_pacote: AoPacote, nome: str = "rede.servidor"):
        self.cfg = cfg
        self.host, self.porta = host, porta
        self.conta = ContabilidadeRecepcao(nome, ao_pacote)
        self.log = self.conta.log
        self.timeout_s = cfg.caminho("transporte.timeout_emissor_ms") / 1000.0
        self.max_linha = int(cfg.caminho("transporte.tamanho_max_linha"))
        self._parar = threading.Event()
        self._sock: socket.socket | None = None
        self._threads: list[threading.Thread] = []
        self._conexoes: set[socket.socket] = set()
        self._trava = threading.Lock()

    def iniciar(self) -> "ServidorTCP":
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((self.host, self.porta))
        s.listen(64)
        s.settimeout(0.2)
        self._sock = s
        self.porta = s.getsockname()[1]  # permite porta 0 (efêmera) nos testes
        t = threading.Thread(target=self._aceitar, name=f"{self.log.name}.accept", daemon=True)
        t.start()
        self._threads.append(t)
        evento(self.log, "servidor_escutando", host=self.host, porta=self.porta, transporte="tcp")
        return self

    def parar(self) -> None:
        self._parar.set()
        with self._trava:
            for c in list(self._conexoes):
                try:
                    c.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                c.close()
        if self._sock:
            self._sock.close()
        for t in self._threads:
            t.join(timeout=2)

    def _aceitar(self) -> None:
        while not self._parar.is_set():
            try:
                conn, addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            _nodelay(conn)
            conn.settimeout(self.timeout_s)
            with self._trava:
                self._conexoes.add(conn)
            origem = f"{addr[0]}:{addr[1]}"
            # Uma thread por emissor (contrato, regra 5)
            t = threading.Thread(target=self._atender, args=(conn, origem), name=f"{self.log.name}[{origem}]",
                                 daemon=True)
            t.start()
            self._threads = [x for x in self._threads if x.is_alive()] + [t]

    def _atender(self, conn: socket.socket, origem: str) -> None:
        evento(self.log, "conexao_aceita", origem=origem)
        conta = self.conta
        buf = b""
        emissor = None
        motivo = "fechada_pelo_emissor"
        try:
            while not self._parar.is_set():
                try:
                    dados = conn.recv(self.TAM_RECV)
                except socket.timeout:
                    motivo = "timeout_sem_pacote"
                    break
                except OSError:
                    motivo = "erro_socket"
                    break
                if not dados:
                    break
                t = time.perf_counter()
                buf += dados
                if b"\n" not in buf:
                    if len(buf) > self.max_linha:
                        evento(self.log, "linha_muito_longa_descartada", logging.WARNING, origem=origem, bytes=len(buf))
                        conta.invalidos += 1
                        buf = b""
                    continue
                *linhas, buf = buf.split(b"\n")
                for linha in linhas:
                    if not linha.strip():
                        continue
                    p = conta.tratar_linha(linha, origem, t)
                    if p is not None and emissor is None:
                        emissor = f"{p['modulo']}#{p['idOrigem']}"
                        evento(self.log, "emissor_conectado", emissor=emissor, origem=origem)
                    if emissor:
                        conta.emissores_ativos[emissor + "@" + origem] = time.monotonic()
        finally:
            with self._trava:
                self._conexoes.discard(conn)
            conn.close()
            if emissor:
                conta.emissores_ativos.pop(emissor + "@" + origem, None)
            if not self._parar.is_set():
                conta.emissores_perdidos += 1
                evento(self.log, "emissor_perdido", logging.WARNING, emissor=emissor or "?", origem=origem,
                       motivo=motivo)


class ClienteTCP(EnvioBase):
    def __init__(self, cfg, host: str, porta: int, carimbador: pk.Carimbador, nome: str = "rede.cliente",
                 ao_enviado: AoEnviado | None = None):
        super().__init__(cfg, nome, carimbador, ao_enviado)
        self.host, self.porta = host, porta
        self.reconexao_s = cfg.caminho("transporte.reconexao_ms") / 1000.0
        self.reconexoes = 0
        self._conectado = False

    @property
    def conectado(self) -> bool:
        return self._conectado

    def _conectar(self) -> socket.socket | None:
        try:
            s = socket.create_connection((self.host, self.porta), timeout=max(self.reconexao_s, 0.5))
        except OSError:
            return None
        _nodelay(s)
        s.settimeout(None)
        return s

    def _laco(self) -> None:
        falhas = 0
        while not self._parar.is_set():
            s = self._conectar()
            if s is None:
                if falhas == 0:
                    evento(self.log, "servidor_indisponivel_tentando", logging.WARNING, destino=f"{self.host}:{self.porta}",
                           a_cada_ms=int(self.reconexao_s * 1000), pendentes=len(self.fila))
                falhas += 1
                self._parar.wait(self.reconexao_s)
                continue
            self._conectado = True
            self.reconexoes += 1
            evento(self.log, "conectado", destino=f"{self.host}:{self.porta}", tentativas=falhas + 1,
                   pendentes=len(self.fila))
            falhas = 0
            try:
                self._enviar_enquanto_conectado(s)
            finally:
                self._conectado = False
                s.close()
            if not self._parar.is_set():
                evento(self.log, "conexao_perdida", logging.WARNING, destino=f"{self.host}:{self.porta}",
                       pendentes=len(self.fila))

    def _servidor_fechou(self, s: socket.socket) -> bool:
        """O servidor nunca nos envia nada: se o socket ficou legível, é FIN/RST."""
        legivel, _, _ = select.select([s], [], [], 0)
        if not legivel:
            return False
        try:
            return s.recv(1, socket.MSG_PEEK) == b""
        except OSError:
            return True

    def _enviar_enquanto_conectado(self, s: socket.socket) -> None:
        self._ultimo_hb = 0.0  # heartbeat imediato ao conectar
        monitorar = bool(self.cfg.caminho("tempo_real.monitorar", False))
        prazo = float(self.cfg.caminho("tempo_real.prazo_heartbeat_ms", self.heartbeat_s * 1000))
        tarefa_hb = registro().tarefa(Definicao(f"heartbeat_{self.carimbador.modulo}", "periodica",
                                                self.heartbeat_s * 1000, prazo, "1/1 a cada 1 s (contrato)"))
        while not self._parar.is_set():
            if self._servidor_fechou(s):
                return
            lote = self.fila.retirar_lote(self.LOTE_MAX, self._espera_ate_heartbeat())
            if self._parar.is_set() and not lote:
                return
            liberacao_hb = self._ultimo_hb + self.heartbeat_s if self._ultimo_hb else time.monotonic()
            if self._hora_do_heartbeat():
                lote.append(None)  # marca: heartbeat no fim do lote (seq carimbado em ordem)
            if not lote:
                continue
            inicio_lote = time.monotonic()
            partes = []
            enviados = []
            for p in lote:
                if p is None:
                    hb = self.carimbador.heartbeat(int(self.heartbeat_s * 1000))
                    partes.append(pk.codificar(hb))
                    continue
                if p.get("seq") is None:  # pacote reenviado após falha mantém o seq original
                    self.carimbador.carimbar(p)
                partes.append(pk.codificar(p))
                enviados.append(p)
            try:
                s.sendall(b"".join(partes))
            except OSError:
                self.fila.devolver(enviados)  # nada se perde: volta para a frente da fila
                return
            t = time.perf_counter()
            if lote[-1] is None:
                fim_hb = time.monotonic()
                if monitorar and self._ultimo_hb:
                    tarefa_hb.registrar(liberacao_hb, inicio_lote, fim_hb)
                self._ultimo_hb = fim_hb
                self.heartbeats_enviados += 1
            self.enviados += len(enviados)
            if self.ao_enviado:
                for p in enviados:
                    self.ao_enviado(p, t)

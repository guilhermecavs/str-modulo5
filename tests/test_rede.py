import socket
import threading
import time

import pytest

from str5 import config
from str5.contrato import pacotes as pk
from str5.rede import criar_envio, criar_recepcao
from str5.rede.udp import fragmentar


def cfg_rapida(**extra):
    sets = ["transporte.timeout_emissor_ms=400", "transporte.reconexao_ms=50", "transporte.heartbeat_ms=100",
            "log.formato=texto", "log.nivel=WARNING"] + [f"{k}={v}" for k, v in extra.items()]
    return config.carregar(sets=sets, ambiente={})


def esperar(cond, timeout=5.0):
    fim = time.monotonic() + timeout
    while time.monotonic() < fim:
        if cond():
            return True
        time.sleep(0.01)
    return False


def porta_livre():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Coletor:
    def __init__(self):
        self.pacotes = []
        self.trava = threading.Lock()

    def __call__(self, p, t):
        with self.trava:
            self.pacotes.append(p)

    def de_tipo(self, tipo):
        with self.trava:
            return [p for p in self.pacotes if p["tipo"] == tipo]


def evento_geo(c: pk.Carimbador, i: int) -> dict:
    return c.novo(pk.EVENTO_GEO, idEvento=f"5b-{i}", codigoEvento=1, idCasa=i, quadra="Q-1", lat=-18.9, lon=-48.2)


@pytest.fixture
def cfg():
    return cfg_rapida()


def test_tcp_entrega_em_ordem_com_heartbeat(cfg):
    col = Coletor()
    srv = criar_recepcao(cfg, "127.0.0.1", 0, col, "t.srv").iniciar()
    c = pk.Carimbador("5b")
    cli = criar_envio(cfg, "127.0.0.1", srv.porta, c, "t.cli").iniciar()
    try:
        for i in range(1000):
            cli.enviar(evento_geo(c, i))
        assert esperar(lambda: len(col.de_tipo(pk.EVENTO_GEO)) == 1000)
        assert [p["idCasa"] for p in col.de_tipo(pk.EVENTO_GEO)] == list(range(1000))
        assert esperar(lambda: len(col.de_tipo(pk.HEARTBEAT)) >= 2)  # hb ao conectar + periódico
        seqs = [p["seq"] for p in col.pacotes]
        assert seqs == sorted(seqs)  # seq crescente no fio, mesmo com heartbeat intercalado
        assert srv.conta.seq.total_perdidos() == 0
    finally:
        cli.parar()
        srv.parar()


def test_tcp_cliente_antes_do_servidor_bufferiza_e_reconecta(cfg):
    porta = porta_livre()
    c = pk.Carimbador("5a")
    cli = criar_envio(cfg, "127.0.0.1", porta, c, "t.cli").iniciar()
    for i in range(50):
        cli.enviar(evento_geo(c, i))
    time.sleep(0.3)
    assert not cli.conectado and len(cli.fila) == 50
    col = Coletor()
    srv = criar_recepcao(cfg, "127.0.0.1", porta, col, "t.srv").iniciar()
    try:
        assert esperar(lambda: len(col.de_tipo(pk.EVENTO_GEO)) == 50)
    finally:
        cli.parar()
        srv.parar()


def test_tcp_servidor_cai_e_volta_nada_se_perde(cfg):
    porta = porta_livre()
    col1, col2 = Coletor(), Coletor()
    srv = criar_recepcao(cfg, "127.0.0.1", porta, col1, "t.srv").iniciar()
    c = pk.Carimbador("5a")
    cli = criar_envio(cfg, "127.0.0.1", porta, c, "t.cli").iniciar()
    try:
        cli.enviar(evento_geo(c, 0))
        assert esperar(lambda: len(col1.de_tipo(pk.EVENTO_GEO)) == 1)
        srv.parar()
        assert esperar(lambda: not cli.conectado, 3)
        for i in range(1, 20):
            cli.enviar(evento_geo(c, i))
        time.sleep(0.2)
        srv = criar_recepcao(cfg, "127.0.0.1", porta, col2, "t.srv2").iniciar()
        assert esperar(lambda: len(col2.de_tipo(pk.EVENTO_GEO)) >= 19)
        assert {p["idCasa"] for p in col2.de_tipo(pk.EVENTO_GEO)} == set(range(1, 20))
    finally:
        cli.parar()
        srv.parar()


def test_tcp_json_invalido_nao_derruba_e_timeout_de_3s(cfg):
    col = Coletor()
    srv = criar_recepcao(cfg, "127.0.0.1", 0, col, "t.srv").iniciar()
    try:
        s = socket.create_connection(("127.0.0.1", srv.porta))
        c = pk.Carimbador("5b")
        s.sendall(b"{lixo\n" + b'{"tipo":"103/1"}\n' + b'{"a":{"b":1}}\n'
                  + pk.codificar(c.carimbar(evento_geo(c, 7)))
                  + pk.codificar(c.carimbar(c.novo("999/1", qualquer=1))))
        assert esperar(lambda: len(col.de_tipo(pk.EVENTO_GEO)) == 1)
        assert srv.conta.invalidos == 3
        assert srv.conta.desconhecidos == 1 and not col.de_tipo("999/1")  # tipo desconhecido: ignorado
        # silêncio > timeout_emissor -> servidor fecha e marca emissor perdido
        assert esperar(lambda: srv.conta.emissores_perdidos == 1, 3)
        s.settimeout(1)
        assert s.recv(10) == b""
        s.close()
    finally:
        srv.parar()


def test_tcp_linha_gigante_descartada():
    cfg = cfg_rapida(**{"transporte.tamanho_max_linha": 1000})
    col = Coletor()
    srv = criar_recepcao(cfg, "127.0.0.1", 0, col, "t.srv").iniciar()
    try:
        s = socket.create_connection(("127.0.0.1", srv.porta))
        c = pk.Carimbador("5b")
        s.sendall(b"x" * 70000)
        s.sendall(b"\n" + pk.codificar(c.carimbar(evento_geo(c, 1))))
        assert esperar(lambda: len(col.de_tipo(pk.EVENTO_GEO)) == 1)
        assert srv.conta.invalidos >= 1
        s.close()
    finally:
        srv.parar()


def test_fragmentacao_udp_103_2():
    c = pk.Carimbador("5a")
    casas = list(range(100000, 100600))
    p = c.novo(pk.ALARME_CEP, idAlarme="5a-1", regra=pk.REGRA_R1, codigoEvento=1, quantidadeEventos=600,
               casasAfetadas=casas, latCentro=-18.9, lonCentro=-48.2, raioM=100.0, tsInicio=1, tsFim=2)
    partes = fragmentar(p, 1400)
    assert len(partes) > 1
    assert sum((x["casasAfetadas"] for x in partes), []) == casas
    for x in partes:
        x["seq"] = 10**15
        assert len(pk.codificar(x)) <= 1400 and x["idAlarme"] == "5a-1"
    assert fragmentar({**p, "casasAfetadas": [1, 2]}, 1400) == [{**p, "casasAfetadas": [1, 2]}]


def test_udp_loopback_com_fragmentacao_e_timeout():
    cfg = cfg_rapida(**{"transporte.tipo": "udp"})
    col = Coletor()
    rx = criar_recepcao(cfg, "127.0.0.1", 0, col, "t.rx").iniciar()
    c = pk.Carimbador("5a")
    tx = criar_envio(cfg, "127.0.0.1", rx.porta, c, "t.tx").iniciar()
    try:
        casas = list(range(500))
        tx.enviar(c.novo(pk.ALARME_CEP, idAlarme="5a-9", regra=pk.REGRA_R1, codigoEvento=1, quantidadeEventos=500,
                         casasAfetadas=casas, latCentro=-18.9, lonCentro=-48.2, raioM=1.0, tsInicio=1, tsFim=2))
        assert esperar(lambda: sorted(sum((p["casasAfetadas"] for p in col.de_tipo(pk.ALARME_CEP)), [])) == casas)
        assert esperar(lambda: len(col.de_tipo(pk.HEARTBEAT)) >= 1)
        tx.parar()
        assert esperar(lambda: rx.conta.emissores_perdidos == 1, 3)
    finally:
        tx.parar()
        rx.parar()

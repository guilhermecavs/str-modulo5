"""Simulador da rede de medição: perda (com lacuna de seq), atraso e jitter."""
import threading
import time

import pytest

from str5.contrato import pacotes as pk
from str5.rede.simulacao import RedeSimulada


class Saida:
    def __init__(self, car):
        self.car = car
        self.recebidos = []
        self.trava = threading.Lock()

    def enviar(self, p):
        with self.trava:
            self.car.carimbar(p)          # como o cliente TCP: seq carimbado na hora do envio
            self.recebidos.append((time.monotonic(), p))


def pacote(car, i):
    return car.novo(pk.EVENTO_GEO, idEvento=str(i), codigoEvento=0, idCasa=i, quadra="Q-1", lat=-18.9, lon=-48.2)


def test_sem_falhas_repassa_tudo_na_hora():
    car = pk.Carimbador("5b")
    saida = Saida(car)
    r = RedeSimulada(saida, car)
    for i in range(100):
        r.enviar(pacote(car, i))
    assert [p["idCasa"] for _, p in saida.recebidos] == list(range(100)) and not r.ativa
    r.parar()


def test_perda_proxima_da_taxa_e_vira_lacuna_de_seq():
    car = pk.Carimbador("5b")
    saida = Saida(car)
    r = RedeSimulada(saida, car, perda_pct=20, semente=3)
    for i in range(5000):
        r.enviar(pacote(car, i))
    assert 900 <= r.descartados <= 1100                   # ~20%
    rast = pk.RastreadorSeq()
    for _, p in saida.recebidos:
        rast.registrar("5b", 1, p["seq"])
    # cada pacote descartado aparece como perda no receptor (menos os do começo, antes do 1º visto)
    assert abs(rast.total_perdidos() - r.descartados) <= 5
    r.parar()


def test_atraso_e_jitter_e_reconfiguracao_em_execucao():
    car = pk.Carimbador("5b")
    saida = Saida(car)
    r = RedeSimulada(saida, car, atraso_ms=150, jitter_ms=50)
    t0 = time.monotonic()
    for i in range(20):
        r.enviar(pacote(car, i))
    assert saida.recebidos == []                           # ainda na fila temporizada
    time.sleep(0.35)
    atrasos = [t - t0 for t, _ in saida.recebidos]
    assert len(atrasos) == 20 and all(0.09 <= a <= 0.30 for a in atrasos)
    r.configurar(0, 0, 0)
    r.enviar(pacote(car, 99))
    assert saida.recebidos[-1][1]["idCasa"] == 99           # sem atraso: repassa na hora
    with pytest.raises(ValueError):
        r.configurar(120, 0, 0)
    r.parar()

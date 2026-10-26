import threading
import time
from collections import Counter

import pytest

from str5 import cidade as cid
from str5 import config
from str5.contrato import pacotes as pk
from str5.contrato.codigos import TabelaCodigos
from str5.gerador import cenario as cen
from str5.gerador.motor import MotorGerador


class SaidaFalsa:
    def __init__(self):
        self.pacotes = []
        self.instantes = []
        self.trava = threading.Lock()

    def enviar(self, p):
        with self.trava:
            self.pacotes.append(p)
            self.instantes.append(time.monotonic())


def montar(*sets):
    cfg = config.carregar(sets=list(sets), ambiente={})
    cidade = cid.carregar(cfg)
    saida = SaidaFalsa()
    m = MotorGerador(cfg, cidade, saida, pk.Carimbador("5b"), TabelaCodigos.de_config(cfg))
    return cfg, cidade, saida, m


def test_cidade_sintetica_hierarquia_e_csv(tmp_path):
    _, c, _, _ = montar("gerador.sintetico.num_casas=3000")
    assert len(c) == 3000 and c.origem == "sintetica"
    r = c.resumo()
    assert r["quadras"] == 100 and r["transformadors"] == 200
    assert all(len(v) == 30 for v in c.areas("quadra").values())
    # toda casa tem a cadeia completa e o trafo pertence a um único alimentador
    for t, idx in c.areas("transformador").items():
        assert len({c.casas[i].idAlimentador for i in idx}) == 1
    assert set(c.pai["alimentador"].values()) <= set(c.areas("subestacao"))
    # Uberlândia (bbox aproximada)
    assert all(-19.05 < x.lat < -18.80 and -48.40 < x.lon < -48.10 for x in c.casas)
    arq = tmp_path / "base.csv"
    c.exportar_csv(arq)
    c2 = cid.Cidade.de_csv(arq)
    assert c2.casas[10].idCasa == c.casas[10].idCasa and c2.resumo()["quadras"] == 100


def test_circulo_e_distancia():
    _, c, _, _ = montar()
    x = c.casas[0]
    dentro = c.no_circulo(x.lat, x.lon, 50)
    assert 0 in dentro and all(cid.distancia_m(x.lat, x.lon, c.casas[i].lat, c.casas[i].lon) <= 50 for i in dentro)
    assert cid.distancia_m(-18.9186, -48.2772, -18.9186, -48.2772) == 0


def test_criar_apagar_com_sobreposicao():
    _, c, _, m = montar()
    q1 = m.selecionar("quadra", "Q-1")
    e1 = m.criar(1, q1, "q1")
    e2 = m.criar(2, q1[:5], "parte")
    assert [m.codigo_casa[i] for i in q1[:5]] == [2] * 5 and m.codigo_casa[q1[6]] == 1
    m.apagar(e2.id)
    assert all(m.codigo_casa[i] == 1 for i in q1)  # volta para o evento que ainda cobre
    m.apagar(e1.id)
    assert all(m.codigo_casa[i] == 0 for i in q1) and m.casas_afetadas() == 0
    with pytest.raises(KeyError):
        m.apagar("nao-existe")


def test_pct_e_isoladas_em_quadras_distintas():
    _, c, _, m = montar()
    ev = m.criar(1, m.selecionar("quadra", "Q-2"), "q2", pct=50)
    assert len(ev.casas) == 15
    iso = m.selecionar_isoladas(5)
    assert len({c.casas[i].quadra for i in iso}) == 5


def test_resolver_alvo_por_indice():
    _, c, _, m = montar()
    casas, desc = cen.resolver_alvo(m, {"trafo": "#1"})
    assert desc == f"transformador {sorted(c.areas('transformador'))[0]}" and len(casas) == 15
    casas, _ = cen.resolver_alvo(m, {"casas": [1, 2, 3]})
    assert [c.casas[i].idCasa for i in casas] == [1, 2, 3]


def test_escalonador_espalha_uniforme_e_um_por_casa():
    # 1000 casas, período 1 s => 1000 pacotes/s, todas as casas exatamente 1 vez por período
    _, c, saida, m = montar("tempo.fator_aceleracao=60")
    m.iniciar()
    time.sleep(1.05)
    m.parar()
    ids = Counter(p["idCasa"] for p in saida.pacotes[:1000])
    assert len(ids) == 1000  # cada casa uma vez no primeiro período
    t0 = saida.instantes[0]
    baldes = Counter(int((t - t0) / 0.1) for t in saida.instantes[:1000])
    assert all(70 <= baldes[k] <= 130 for k in range(9)), baldes  # ~100 por 100 ms, sem rajada
    p = saida.pacotes[0]
    assert p["tipo"] == "103/1" and p["codigoEvento"] == 0 and "idTransformador" in p and p["seq"] is None


def test_modo_v10_so_envia_eventos_e_sem_topologia():
    _, c, saida, m = montar("tempo.fator_aceleracao=60", "contrato.extensoes_v11.codigo_normal=false",
                            "contrato.extensoes_v11.topologia=false")
    m.criar(1, m.selecionar("quadra", "Q-3"), "q3")
    m.iniciar()
    time.sleep(1.05)
    m.parar()
    assert saida.pacotes and all(p["codigoEvento"] == 1 for p in saida.pacotes)
    assert {p["quadra"] for p in saida.pacotes} == {"Q-3"}
    assert all("idTransformador" not in p for p in saida.pacotes)


def test_roteiro_executa_passos_no_tempo():
    cfg, c, _, m = montar()
    roteiro = cen.Roteiro(m, {"nome": "t", "passos": [
        {"t": 0.0, "acao": "criar", "id": "A", "codigo": 1, "alvo": {"quadra": "#1"}},
        {"t": 0.2, "acao": "criar", "id": "B", "codigo": 1, "alvo": {"alvo_ruim": 1}},  # falha, não derruba
        {"t": 0.3, "acao": "apagar", "id": "A"},
        {"t": 0.4, "acao": "fim"}]}, fator=1.0)
    roteiro.iniciar().thread.join(2)
    assert len(roteiro.executados) == 4 and not m.eventos

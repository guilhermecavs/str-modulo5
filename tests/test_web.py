"""Interface web do 5b: API, validação das entradas e prova de que ela não atrapalha a telemetria."""
import json
import threading
import time
import urllib.error
import urllib.request
from collections import Counter

import pytest

from str5 import cidade as cid
from str5 import config
from str5.contrato import pacotes as pk
from str5.contrato.codigos import TabelaCodigos
from str5.gerador.motor import MotorGerador
from str5.gerador.web import InterfaceWeb
from str5.rede.simulacao import RedeSimulada


class SaidaFalsa:
    def __init__(self):
        self.instantes = []
        self.ids = []
        self.trava = threading.Lock()

    def enviar(self, p):
        with self.trava:
            self.instantes.append(time.monotonic())
            self.ids.append(p["idCasa"])

    def resumo(self):
        return {"enviados": len(self.instantes), "conectado": True, "pendentes": 0}


class AppFalsa:
    """O mínimo do AppGerador que a interface usa (sem rede para o 5a)."""

    def __init__(self, *sets):
        self.cfg = config.carregar(sets=["log.nivel=ERROR", *sets], ambiente={})
        self.codigos = TabelaCodigos.de_config(self.cfg)
        self.cidade = cid.carregar(self.cfg)
        self.saida = SaidaFalsa()
        self.carimbador = pk.Carimbador("5b")
        self.rede = RedeSimulada(self.saida, self.carimbador)
        self.motor = MotorGerador(self.cfg, self.cidade, self.rede, self.carimbador, self.codigos)
        self.cenarios = []

    def rodar_cenario(self, arquivo):
        self.cenarios.append(arquivo)


@pytest.fixture
def web():
    app = AppFalsa()
    w = InterfaceWeb(app, "127.0.0.1", 0, 500).iniciar()
    yield w
    w.parar()


def chamar(w, metodo, rota, corpo=None, bruto=None):
    dados = bruto if bruto is not None else (json.dumps(corpo).encode() if corpo is not None else None)
    req = urllib.request.Request(f"http://127.0.0.1:{w.porta}{rota}", data=dados, method=metodo,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            corpo = r.read()
            tipo = r.headers["Content-Type"]
            return r.status, (json.loads(corpo) if "json" in tipo else corpo.decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_pagina_e_info(web):
    st, html = chamar(web, "GET", "/")
    assert st == 200 and "leaflet" in html and "Criar evento" in html
    st, info = chamar(web, "GET", "/api/info")
    assert [c["numero"] for c in info["codigos"]] == [1, 2, 3, 4]       # 0 (normal) não é um evento
    assert "config/cenarios/demo.yaml" in info["cenarios"]
    assert info["base"]["casas"] == 1000


def test_areas_e_quadra(web):
    st, quadras = chamar(web, "GET", "/api/areas?nivel=quadra")
    assert st == 200 and len(quadras) == web.cidade.resumo()["quadras"]
    q = quadras[0]
    assert q["b"][0] <= q["b"][2] and q["b"][1] <= q["b"][3] and q["n"] > 0
    st, info = chamar(web, "GET", "/api/quadra/Q-1")
    assert [t["n"] for t in info["transformadores"]] == [15, 15] and len(info["alimentadores"]) == 1
    assert chamar(web, "GET", "/api/areas?nivel=bairro")[0] == 400
    assert chamar(web, "GET", "/api/quadra/Q-99999")[0] == 404


def test_clique_escolhe_a_quadra_mais_proxima(web):
    c = web.cidade.casas[web.cidade.areas("quadra")["Q-7"][3]]
    st, r = chamar(web, "GET", f"/api/perto?lat={c.lat}&lon={c.lon}")
    assert st == 200 and r["id"] == "Q-7" and r["distanciaM"] < 60
    assert chamar(web, "GET", "/api/perto?lat=-10&lon=-40")[0] == 404        # longe de tudo
    assert chamar(web, "GET", "/api/perto?lat=abc&lon=1")[0] == 400


def test_criar_listar_afetadas_restabelecer(web):
    st, ev = chamar(web, "POST", "/api/eventos", {"codigo": 1, "alvo": {"transformador": "T-00012"}, "pct": 100})
    assert st == 201 and ev["casas"] == 15
    st, ev2 = chamar(web, "POST", "/api/eventos", {"codigo": 2, "alvo": {"circulo": [-18.92, -48.26, 150]}, "pct": 50})
    assert st == 201
    st, est = chamar(web, "GET", "/api/estado")
    assert [e["id"] for e in est["eventos"]] == [ev["id"], ev2["id"]] and est["conectado5a"]
    st, af = chamar(web, "GET", "/api/afetadas")
    assert af["total"] == est["casasAfetadas"] and {p[2] for p in af["pontos"]} <= {1, 2}
    assert chamar(web, "DELETE", f"/api/eventos/{ev['id']}")[1]["casas"] == 15
    assert chamar(web, "DELETE", "/api/eventos/todos")[1]["apagados"] == 1
    assert chamar(web, "GET", "/api/afetadas")[1]["total"] == 0


def test_isoladas_e_amostragem(web):
    st, ev = chamar(web, "POST", "/api/eventos", {"codigo": 1, "alvo": {"isoladas": 5}})
    assert st == 201 and ev["casas"] == 5
    chamar(web, "POST", "/api/eventos", {"codigo": 3, "alvo": {"alimentador": "#1"}})
    af = chamar(web, "GET", "/api/afetadas")[1]
    assert af["total"] > 500 and af["amostrado"] and len(af["pontos"]) <= 500   # max_pontos=500 na fixture


@pytest.mark.parametrize("corpo,status", [
    ({"codigo": 0, "alvo": {"quadra": "Q-1"}}, 400),             # 0 = normal, não é evento
    ({"codigo": 9, "alvo": {"quadra": "Q-1"}}, 400),             # fora da tabela
    ({"codigo": 1, "alvo": {"quadra": "nao-existe"}}, 400),
    ({"codigo": 1, "alvo": {"quadra": "Q-1", "trafo": "x"}}, 400),
    ({"codigo": 1, "alvo": {"quadra": "Q-1"}, "pct": 0}, 400),
    ({"codigo": "um", "alvo": {"quadra": "Q-1"}}, 400),
    ({"alvo": {"quadra": "Q-1"}}, 400),
])
def test_entradas_invalidas_sao_recusadas(web, corpo, status):
    st, r = chamar(web, "POST", "/api/eventos", corpo)
    assert st == status and r["erro"]
    assert web.motor.eventos_snapshot() == []


def test_protecoes(web):
    assert chamar(web, "POST", "/api/eventos", bruto=b"{nao json")[0] == 400
    assert chamar(web, "POST", "/api/eventos", bruto=b"[1,2]")[0] == 400
    assert chamar(web, "POST", "/api/eventos", bruto=b"x" * 70_000)[0] == 413
    assert chamar(web, "GET", "/api/nada")[0] == 404
    assert chamar(web, "DELETE", "/api/eventos/E999")[0] == 404
    # cenário: só os do repositório (nada de caminho arbitrário vindo da rede)
    assert chamar(web, "POST", "/api/cenario", {"arquivo": "/etc/passwd"})[0] == 400
    assert chamar(web, "POST", "/api/cenario", {"arquivo": "config/cenarios/demo.yaml"})[0] == 200
    assert web.app.cenarios == ["config/cenarios/demo.yaml"]


def test_pagina_aberta_nao_atrapalha_a_telemetria():
    """Requisito de tempo real: 4 clientes martelando a API não podem atrasar o escalonador."""
    app = AppFalsa("tempo.fator_aceleracao=60")   # 1000 casas em 1 s = 1000 pkt/s
    w = InterfaceWeb(app, "127.0.0.1", 0, 20000).iniciar()
    parar = threading.Event()
    chamadas = Counter()

    def martelar(k):
        rotas = ["/api/estado", "/api/afetadas", "/api/areas?nivel=quadra", "/api/quadra/Q-3"]
        while not parar.is_set():
            chamar(w, "GET", rotas[k % len(rotas)])
            chamadas[k] += 1

    chamar(w, "POST", "/api/eventos", {"codigo": 1, "alvo": {"alimentador": "#1"}})
    threads = [threading.Thread(target=martelar, args=(k,)) for k in range(4)]
    for t in threads:
        t.start()
    app.motor.iniciar()
    time.sleep(1.05)
    app.motor.parar()
    parar.set()
    for t in threads:
        t.join(5)
    w.parar()
    assert sum(chamadas.values()) > 50                       # a página realmente estava sendo usada
    ids = app.saida.ids[:1000]
    assert len(set(ids)) == 1000                             # todas as casas enviaram no período
    t0 = app.saida.instantes[0]
    baldes = Counter(int((t - t0) / 0.1) for t in app.saida.instantes[:1000])
    assert all(70 <= baldes[k] <= 130 for k in range(9)), baldes   # continua uniforme, sem travar
    assert app.motor.atraso_max_s < 0.05


def test_simulacao_de_rede_e_ultimo_suspiro_pela_pagina(web):
    st, r = chamar(web, "POST", "/api/simulacao", {"perdaPct": 10, "atrasoMs": 200, "jitterMs": 50, "ultimoSuspiro": True})
    assert st == 200 and r["rede"]["perdaPct"] == 10 and r["ultimoSuspiro"] is True
    est = chamar(web, "GET", "/api/estado")[1]
    assert est["rede"]["atrasoMs"] == 200 and est["ultimoSuspiro"] is True
    assert chamar(web, "POST", "/api/simulacao", {"perdaPct": 150})[0] == 400
    assert chamar(web, "POST", "/api/simulacao", {"atrasoMs": "muito"})[0] == 400
    # último suspiro: criar o evento já envia o 103/1 das casas, sem esperar o período
    antes = len(web.app.saida.ids)
    chamar(web, "POST", "/api/simulacao", {"perdaPct": 0, "atrasoMs": 0, "jitterMs": 0})
    chamar(web, "POST", "/api/eventos", {"codigo": 1, "alvo": {"transformador": "T-00001"}})
    assert len(web.app.saida.ids) - antes == 15


def test_painel_sem_5a_responde_sem_quebrar(web):
    st, r = chamar(web, "GET", "/api/painel")
    assert st == 200 and r["serie"] == [] and "erro" in r

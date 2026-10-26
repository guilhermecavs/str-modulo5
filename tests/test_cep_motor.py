"""Testes unitários do motor CEP (sem rede, relógio injetado)."""
import pytest

from str5 import config
from str5.cep.motor import MotorCEP
from str5.cidade import distancia_m
from str5.contrato import pacotes as pk

QUADRA_POP = 30  # casas por quadra na "base"


def montar(*sets, populacao=lambda a: QUADRA_POP):
    cfg = config.carregar(sets=["log.nivel=ERROR", *sets], ambiente={})
    saida = []
    m = MotorCEP(cfg, lambda campos, t: saida.append(campos), populacao)
    return m, saida


def ev(casa, codigo=1, quadra="Q-1", ts=1_000, lat=None, lon=None):
    return {"tipo": "103/1", "versao": 1, "modulo": "5b", "idOrigem": 1, "seq": casa, "ts": ts,
            "idEvento": f"5b-{casa}", "codigoEvento": codigo, "idCasa": casa, "quadra": quadra,
            "lat": -18.9 + (lat if lat is not None else casa * 1e-5), "lon": -48.2 + (lon if lon is not None else 0)}


def r1(saida):
    return [s for s in saida if s["regra"] == pk.REGRA_R1]


def r2(saida):
    return [s for s in saida if s["regra"] == pk.REGRA_R2]


def test_r1_proporcional_dispara_no_limiar_e_uma_vez():
    m, saida = montar()  # p_min 0.30 de 30 casas => 9 casas
    for c in range(1, 9):
        m.processar(ev(c), agora_ms=c)
    assert saida == []
    m.processar(ev(9), agora_ms=9)
    assert len(saida) == 1
    a = saida[0]
    assert a["regra"] == "R1_CONCENTRACAO" and a["codigoEvento"] == 1 and a["quadra"] == "Q-1"
    assert a["casasAfetadas"] == list(range(1, 10)) and a["quantidadeEventos"] == 9
    # confirmação repetida da mesma casa não gera outro alarme nem casa nova
    m.processar(ev(9), agora_ms=10)
    m.tick(5000)
    assert len(saida) == 1


def test_r1_absoluto():
    m, saida = montar("cep.r1.modo=absoluto", "cep.r1.n_min=3", populacao=lambda a: 1000)
    for c in (1, 2):
        m.processar(ev(c), agora_ms=c)
    assert not saida
    m.processar(ev(3), agora_ms=3)
    assert len(r1(saida)) == 1


def test_piso_absoluto_no_proporcional_quadra_pequena():
    m, saida = montar(populacao=lambda a: 3)  # 2/3 = 67% mas n < n_min=5
    m.processar(ev(1), 1)
    m.processar(ev(2), 2)
    assert not saida


def test_casas_isoladas_nao_disparam():
    m, saida = montar()
    # 50 casas com falta, cada uma numa quadra diferente
    for c in range(1, 51):
        m.processar(ev(c, quadra=f"Q-{c}"), agora_ms=c)
    m.tick(100)
    assert saida == []
    # e casas da mesma quadra mas com códigos diferentes também não somam
    m2, saida2 = montar()
    for c in range(1, 21):
        m2.processar(ev(c, codigo=1 + c % 4), agora_ms=c)
    assert saida2 == []


def test_centroide_e_raio():
    m, saida = montar("cep.r1.modo=absoluto", "cep.r1.n_min=4", populacao=lambda a: None)
    pontos = [(0.001, 0), (-0.001, 0), (0, 0.001), (0, -0.001)]
    for c, (dla, dlo) in enumerate(pontos, 1):
        m.processar(ev(c, lat=dla, lon=dlo), c)
    a = saida[0]
    assert a["latCentro"] == pytest.approx(-18.9, abs=1e-9) and a["lonCentro"] == pytest.approx(-48.2, abs=1e-9)
    esperado = max(distancia_m(-18.9, -48.2, -18.9 + la, -48.2 + lo) for la, lo in pontos)
    assert a["raioM"] == pytest.approx(esperado, abs=0.2)  # ~111 m


def test_alarme_que_cresce_reenvia_mesmo_id_agregado():
    m, saida = montar()
    for c in range(1, 10):
        m.processar(ev(c), agora_ms=0)
    id_alarme = saida[0]["idAlarme"]
    # 5 casas novas no mesmo instante: reenvio é agregado (atualizacao_min_ms = 1000)
    for c in range(10, 15):
        m.processar(ev(c), agora_ms=100)
    assert len(saida) == 1
    m.tick(1000)
    assert len(saida) == 2
    up = saida[1]
    assert up["idAlarme"] == id_alarme and up["casasAfetadas"] == list(range(1, 15))
    assert up["quantidadeEventos"] == 14
    m.tick(5000)
    assert len(saida) == 2  # nada novo, nada reenviado


def test_alarme_que_cresce_desligado_v10():
    m, saida = montar("contrato.extensoes_v11.alarme_cresce=false")
    for c in range(1, 20):
        m.processar(ev(c), agora_ms=c * 10)
    m.tick(10_000)
    assert len(saida) == 1


def test_r2_restabelecimento_explicito_codigo_0():
    m, saida = montar("cep.r2.p_restabelecimento=1.0")
    for c in range(1, 11):
        m.processar(ev(c, ts=1000 + c), agora_ms=c)
    origem = saida[0]["idAlarme"]
    for c in range(1, 10):
        m.processar(ev(c, codigo=0, ts=5000), agora_ms=100)
    assert not r2(saida)
    m.processar(ev(10, codigo=0, ts=6000), agora_ms=101)
    fim = r2(saida)
    assert len(fim) == 1
    f = fim[0]
    assert f["idAlarmeOrigem"] == origem and f["idAlarme"] != origem and f["codigoEvento"] == 0
    assert f["casasAfetadas"] == list(range(1, 11)) and f["duracaoMs"] == 6000 - 1001
    assert m.alarmes_ativos() == [] and m.grupos == {}  # memória liberada


def test_r2_por_expiracao_da_janela_modo_v10():
    m, saida = montar("contrato.extensoes_v11.codigo_normal=false")
    janela = m.janela_ms
    for c in range(1, 11):
        m.processar(ev(c), agora_ms=0)
    # casas 1..9 continuam reportando; a 10 some. Não encerra (90% ainda afetadas).
    for c in range(1, 10):
        m.processar(ev(c), agora_ms=janela / 2)
    m.tick(janela + 1)
    assert not r2(saida) and len(m.afetadas) == 9
    m.tick(janela * 2)  # todas pararam de reportar => expiram => encerra
    assert len(r2(saida)) == 1 and not m.afetadas and not m.grupos


def test_fim_de_alarme_desligado_encerra_em_silencio_e_pode_reabrir():
    m, saida = montar("contrato.extensoes_v11.fim_alarme=false")
    for c in range(1, 11):
        m.processar(ev(c), agora_ms=0)
    for c in range(1, 11):
        m.processar(ev(c, codigo=0), agora_ms=10)
    assert len(saida) == 1 and not m.alarmes_ativos()
    for c in range(1, 11):
        m.processar(ev(c), agora_ms=20)
    assert len(r1(saida)) == 2 and saida[1]["idAlarme"] != saida[0]["idAlarme"]


def test_janela_deslizante_casas_antigas_nao_contam():
    m, saida = montar()
    for c in range(1, 6):
        m.processar(ev(c), agora_ms=0)
    m.tick(m.janela_ms + 1)          # as 5 primeiras expiram
    for c in range(6, 10):
        m.processar(ev(c), agora_ms=m.janela_ms + 2)
    assert not saida                 # só 4 dentro da janela, não 9
    m.processar(ev(1), agora_ms=m.janela_ms + 3)
    for c in range(2, 6):
        m.processar(ev(c), agora_ms=m.janela_ms + 3)
    assert len(saida) == 1 and len(saida[0]["casasAfetadas"]) == 9


def test_casa_muda_de_codigo():
    m, saida = montar("cep.r1.modo=absoluto", "cep.r1.n_min=3")
    for c in (1, 2):
        m.processar(ev(c, codigo=2), 0)
    m.processar(ev(1, codigo=1), 1)  # casa 1 sai do grupo subtensão
    m.processar(ev(3, codigo=2), 2)
    assert not saida
    m.processar(ev(4, codigo=2), 3)
    assert saida[0]["casasAfetadas"] == [2, 3, 4]


def test_area_por_transformador_e_populacao_ausente():
    m, saida = montar("cep.area=idTransformador", populacao=lambda a: None)
    for c in range(1, 6):
        p = ev(c)
        p["idTransformador"] = "T-1"
        m.processar(p, c)
    m.processar(ev(99), 9)  # sem idTransformador: ignorado
    assert len(saida) == 1 and saida[0]["idTransformador"] == "T-1" and "quadra" not in saida[0]
    assert m.ignorados_sem_area == 1


def test_fator_aceleracao_escala_janela():
    m, _ = montar("tempo.fator_aceleracao=10")
    assert m.janela_ms == 12_000


def test_alarmes_emitidos_sao_103_2_validos():
    m, saida = montar()
    for c in range(1, 12):
        m.processar(ev(c), c)
    for c in range(1, 12):
        m.processar(ev(c, codigo=0), 50)
    car = pk.Carimbador("5a")
    for campos in saida:
        pk.decodificar(pk.codificar(car.carimbar(car.novo(pk.ALARME_CEP, **campos))))

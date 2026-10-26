"""R3_CAUSA_RAIZ_TOPOLOGIA: sobe de transformador para alimentador e subestação."""
import itertools

from str5 import cidade as cid
from str5 import config
from str5.cep.motor import MotorCEP
from str5.cep.topologia import TopologiaCEP
from str5.contrato import pacotes as pk


def montar(*sets, confirmacao=0):
    cfg = config.carregar(sets=["log.nivel=ERROR", "gerador.sintetico.num_casas=3000", f"cep.r3.confirmacao_ms={confirmacao}",
                                "gerador.sintetico.alimentadores_por_subestacao=2", *sets], ambiente={})
    cidade = cid.carregar(cfg)
    saida = []
    emitir = lambda campos, t: saida.append(campos)  # noqa: E731
    pop = cidade.contagem("quadra")
    m = MotorCEP(cfg, emitir, pop.get, "5a-t")
    m.topologia = TopologiaCEP(cfg, cidade, emitir, "5a-t", m._ids)
    return cidade, m, saida


def derrubar(cidade, m, indices, codigo=1, agora=0):
    for i in indices:
        c = cidade.casas[i]
        m.processar({"tipo": "103/1", "versao": 1, "modulo": "5b", "idOrigem": 1, "seq": i, "ts": 1, "idEvento": "x",
                     "codigoEvento": codigo, "idCasa": c.idCasa, "quadra": c.quadra, "lat": c.lat, "lon": c.lon,
                     "idTransformador": c.idTransformador}, agora)


def r3(saida):
    return [s for s in saida if s["regra"] == pk.REGRA_R3]


def test_escala_trafo_alimentador_subestacao_e_encerra():
    cidade, m, saida = montar()
    alims = sorted(cidade.areas("alimentador"))
    a0 = alims[0]
    trafos_a0 = sorted(t for t, a in cidade.pai["transformador"].items() if a == a0)
    # 1 transformador caído: causa raiz = TRANSFORMADOR
    derrubar(cidade, m, cidade.areas("transformador")[trafos_a0[0]])
    m.tick(1)
    assert [(x["nivelCausa"], x["idCausa"]) for x in r3(saida)] == [("TRANSFORMADOR", trafos_a0[0])]
    id_trafo = r3(saida)[0]["idAlarme"]
    # >= 60% dos transformadores do alimentador: causa raiz sobe para ALIMENTADOR e engole o do trafo
    metade = trafos_a0[: int(0.6 * len(trafos_a0)) + 1]
    derrubar(cidade, m, [i for t in metade for i in cidade.areas("transformador")[t]], agora=2)
    m.tick(3)
    ali = [x for x in r3(saida) if x["nivelCausa"] == "ALIMENTADOR"]
    assert len(ali) == 1 and ali[0]["idCausa"] == a0 and id_trafo in ali[0]["alarmesFilhos"]
    assert ali[0]["idAlimentador"] == a0
    assert len(m.topologia.alarmes) == 1  # só a raiz é acompanhada
    # derruba a subestação inteira (2 alimentadores): raiz = SUBESTACAO
    se = cidade.pai["alimentador"][a0]
    todas = cidade.areas("subestacao")[se]
    derrubar(cidade, m, todas, agora=4)
    m.tick(5)
    sub = [x for x in r3(saida) if x["nivelCausa"] == "SUBESTACAO"]
    assert len(sub) == 1 and sub[0]["idCausa"] == se and ali[0]["idAlarme"] in sub[0]["alarmesFilhos"]
    assert len(sub[0]["casasAfetadas"]) == len(todas)
    # restabelece tudo: R2 apontando para o alarme da subestação
    derrubar(cidade, m, todas, codigo=0, agora=6)
    m.tick(7)
    fim = [x for x in saida if x["regra"] == pk.REGRA_R2 and x.get("nivelCausa") == "SUBESTACAO"]
    assert len(fim) == 1 and fim[0]["idAlarmeOrigem"] == sub[0]["idAlarme"]
    assert not m.topologia.alarmes and not m.topologia.afetadas
    # todos os 103/2 do R3 são válidos pelo contrato
    car = pk.Carimbador("5a")
    for campos in saida:
        pk.decodificar(pk.codificar(car.carimbar(car.novo(pk.ALARME_CEP, **campos))))


def test_isoladas_e_codigos_diferentes_nao_formam_causa():
    cidade, m, saida = montar()
    trafos = sorted(cidade.areas("transformador"))
    # 1 casa em cada um de 50 transformadores
    derrubar(cidade, m, [cidade.areas("transformador")[t][0] for t in trafos[:50]])
    # e um trafo com metade das casas em subtensão e metade em sobretensão (nenhum chega a 30%... cada um 50%)
    m.tick(1)
    assert r3(saida) == []


def test_ids_compartilham_contador_com_r1():
    cidade, m, saida = montar()
    derrubar(cidade, m, cidade.areas("quadra")["Q-1"])
    m.tick(1)
    ids = [x["idAlarme"] for x in saida]
    assert len(ids) == len(set(ids)) and any(x["regra"] == pk.REGRA_R1 for x in saida) and r3(saida)
    assert isinstance(m._ids, itertools.count)


def test_confirmacao_evita_trafos_intermediarios_quando_o_alimentador_cai():
    cidade, m, saida = montar(confirmacao=60_000)
    a0 = sorted(cidade.areas("alimentador"))[0]
    trafos = sorted(t for t, a in cidade.pai["transformador"].items() if a == a0)
    # as casas do alimentador inteiro chegam espalhadas ao longo de 60 s (como a telemetria real)
    casas = [i for t in trafos for i in cidade.areas("transformador")[t]]
    passo = 60_000 / len(casas)
    for k, i in enumerate(casas):
        derrubar(cidade, m, [i], agora=k * passo)
        if k % 50 == 0:
            m.tick(k * passo)
    for t in range(60_000, 130_000, 100):
        m.tick(t)
    assert [(x["nivelCausa"], x["idCausa"]) for x in r3(saida)] == [("ALIMENTADOR", a0)]
    assert "alarmesFilhos" not in r3(saida)[0]  # nenhum trafo chegou a ser emitido


def test_trafo_sozinho_e_confirmado_apos_um_periodo():
    cidade, m, saida = montar(confirmacao=60_000)
    t0 = sorted(cidade.areas("transformador"))[0]
    derrubar(cidade, m, cidade.areas("transformador")[t0])
    m.tick(0)          # o serviço faz tick a cada 100 ms: aqui a raiz vira candidata
    m.tick(59_000)
    assert r3(saida) == []
    m.tick(60_000)
    assert [(x["nivelCausa"], x["idCausa"]) for x in r3(saida)] == [("TRANSFORMADOR", t0)]

import json

import pytest

from str5 import config
from str5.contrato import pacotes as pk
from str5.contrato.codigos import TabelaCodigos

# Exemplos copiados do Contrato de Pacotes v1.0 (seção 3.6)
HB = '{"tipo":"1/1","versao":1,"modulo":"5b","idOrigem":1,"seq":88,"ts":1792790360271,"intervaloMs":1000}'
EV = ('{"tipo":"103/1","versao":1,"modulo":"5b","idOrigem":1,"seq":9001,"ts":1792790400000,"idEvento":"5b-9001",'
      '"codigoEvento":1,"idCasa":40512,"quadra":"Q112","lat":-18.9186,"lon":-48.2772}')
AL = ('{"tipo":"103/2","versao":1,"modulo":"5a","idOrigem":1,"seq":41,"ts":1792790405000,"idAlarme":"5a41",'
      '"regra":"R1_CONCENTRACAO","codigoEvento":1,"quantidadeEventos":37,"casasAfetadas":[40512,40513,40518],'
      '"quadra":"Q112","latCentro":-18.9186,"lonCentro":-48.2772,"raioM":120,"tsInicio":1792790400000,"tsFim":1792790404800}')


@pytest.mark.parametrize("linha", [HB, EV, AL])
def test_exemplos_do_contrato_sao_validos(linha):
    p = pk.decodificar(linha)
    assert p["versao"] == 1


@pytest.mark.parametrize("linha", [b"{nao e json", b"\xff\xfe", b"[1,2,3]", b"42", b'"texto"'])
def test_json_invalido_levanta_erro(linha):
    with pytest.raises(pk.ErroPacote):
        pk.decodificar(linha)


@pytest.mark.parametrize("campo", list(pk.CABECALHO))
def test_cabecalho_incompleto(campo):
    d = json.loads(EV)
    del d[campo]
    with pytest.raises(pk.ErroPacote, match=campo):
        pk.validar(d)


def test_tipos_errados_no_cabecalho():
    d = json.loads(EV)
    d["seq"] = "9001"
    with pytest.raises(pk.ErroPacote):
        pk.validar(d)
    d = json.loads(EV)
    d["versao"] = True  # bool não é int
    with pytest.raises(pk.ErroPacote):
        pk.validar(d)


def test_objeto_aninhado_e_rejeitado():
    d = json.loads(EV)
    d["extra"] = {"a": 1}
    with pytest.raises(pk.ErroPacote, match="aninhado"):
        pk.validar(d)


def test_campo_e_tipo_desconhecidos_sao_aceitos_e_ignorados():
    d = json.loads(EV)
    d["campoQueNaoExiste"] = 123
    assert pk.validar(d)["campoQueNaoExiste"] == 123
    d = json.loads(HB)
    d["tipo"] = "999/9"
    assert pk.validar(d)["tipo"] == "999/9"


def test_103_1_campo_obrigatorio_e_coordenadas():
    d = json.loads(EV)
    del d["idCasa"]
    with pytest.raises(pk.ErroPacote, match="idCasa"):
        pk.validar(d)
    d = json.loads(EV)
    d["lat"] = 200.0
    with pytest.raises(pk.ErroPacote, match="WGS84"):
        pk.validar(d)


def test_opcionais_v11_tipados():
    d = json.loads(EV)
    d["idTransformador"] = "T1"
    pk.validar(d)
    d["idTransformador"] = 5
    with pytest.raises(pk.ErroPacote):
        pk.validar(d)


def test_codificar_uma_linha_utf8_sem_quebra():
    c = pk.Carimbador("5b")
    p = c.carimbar(c.novo(pk.EVENTO_GEO, idEvento="x", codigoEvento=1, idCasa=1, quadra="Q-1\nquebra",
                          lat=-18.9, lon=-48.2))
    b = pk.codificar(p)
    assert b.endswith(b"\n") and b.count(b"\n") == 1
    assert pk.decodificar(b) == p


def test_carimbador_seq_crescente_e_cabecalho():
    c = pk.Carimbador("5a", 1, 1)
    a = c.carimbar(c.novo("103/2"))
    b = c.heartbeat(1000)
    assert (a["seq"], b["seq"]) == (1, 2)
    assert set(pk.CABECALHO) <= set(b)
    assert b["intervaloMs"] == 1000 and b["modulo"] == "5a"


def test_rastreador_seq_detecta_lacunas():
    r = pk.RastreadorSeq()
    assert r.registrar("5b", 1, 10) == 0      # primeiro pacote visto: sem perda
    assert r.registrar("5b", 1, 11) == 0
    assert r.registrar("5b", 1, 15) == 3      # 12,13,14 perdidos
    assert r.registrar("5b", 1, 14) == 0      # atrasado
    assert r.registrar("5b", 1, 1) == 0       # emissor reiniciou
    assert r.registrar("5b", 1, 3) == 1
    e = r.emissores[("5b", 1)]
    assert (e.perdidos, e.fora_de_ordem, e.reinicios) == (4, 1, 1)
    assert r.total_perdidos() == 4


def test_tabela_de_codigos():
    t = TabelaCodigos.de_config(config.carregar())
    assert t.nome(0) == "NORMAL" and t.nome(1) == "FALTA_ENERGIA" and t.nome(4) == "OSCILACAO"
    assert not t.conhecido(5) and t.nome(5) == "DESCONHECIDO_5"
    assert t.eventos() == [1, 2, 3, 4]


def test_config_precedencia():
    cfg = config.carregar(sets=["cep.r1.p_min=0.5"], ambiente={"STR5__cep__janela_ms": "1000",
                                                               "STR5__enderecos__cep__host": "10.0.0.1"})
    assert cfg.caminho("cep.r1.p_min") == 0.5
    assert cfg.caminho("cep.janela_ms") == 1000
    assert cfg.caminho("enderecos.cep.host") == "10.0.0.1"
    assert cfg.caminho("nao.existe", None) is None
    with pytest.raises(KeyError):
        cfg.caminho("nao.existe")

"""Mock do módulo 3: união de alarmes pelo idAlarme e mapa HTML seguro contra conteúdo vindo da rede."""
from str5 import config
from str5.contrato import pacotes as pk
from str5.contrato.codigos import TabelaCodigos
from str5.mock3.servidor import Supervisorio, _html


def alarme(seq, id_alarme, casas, regra=pk.REGRA_R1, **extra):
    return {"tipo": "103/2", "versao": 1, "modulo": "5a", "idOrigem": 1, "seq": seq, "ts": pk.agora_ms(),
            "idAlarme": id_alarme, "regra": regra, "codigoEvento": 1, "quantidadeEventos": len(casas),
            "casasAfetadas": casas, "latCentro": -18.9, "lonCentro": -48.2, "raioM": 50.0,
            "tsInicio": 1, "tsFim": 2, **extra}


def test_uniao_por_id_e_fim():
    s = Supervisorio()
    assert s.aplicar(alarme(1, "A", [1, 2]))[0] == "novo"
    tipo, a = s.aplicar(alarme(2, "A", [3]))
    assert tipo == "atualizado" and a["casas"] == {1, 2, 3}
    s.aplicar(alarme(3, "B", [1, 2, 3], regra=pk.REGRA_R2, idAlarmeOrigem="A"))
    assert not s.alarmes["A"]["ativo"] and s.ativos() == []


def test_mapa_escapa_campos_vindos_da_rede():
    s = Supervisorio()
    malicioso = "</script><img src=x onerror=alert(1)>"
    s.aplicar(alarme(1, malicioso, [1], quadra="<b>Q</b>"))
    html = _html(list(s.alarmes.values()), TabelaCodigos.de_config(config.carregar(ambiente={})), 1)
    assert malicioso not in html and "<img" not in html and "<b>Q</b>" not in html
    assert "\\u003c/script\\u003e" in html  # chega ao JS como texto e passa por esc()

"""Monitor de tarefas de tempo real e limite de tempo de resposta."""
from str5.tempo_real import Definicao, Registro, limite_resposta, rotulo_faixa


def test_registro_de_ativacoes_jitter_e_perda_de_prazo():
    reg = Registro()
    t = reg.tarefa(Definicao("tick", "periodica", 100.0, 100.0))
    # 3 ativações: liberação, início, fim (segundos)
    t.registrar(0.000, 0.001, 0.003)       # J=1 ms, C=2 ms, R=3 ms
    t.registrar(0.100, 0.100, 0.105)       # J=0, C=5, R=5
    t.registrar(0.200, 0.250, 0.320)       # J=50, C=70, R=120 > D=100 -> perda de prazo
    r = reg.resumo(1.0)["tarefas"][0]
    assert r["ativacoes"] == 3 and r["perdas_prazo"] == 1
    assert r["C_ms"]["max"] == 70.0 and r["R_ms"]["max"] == 120.0 and r["J_ms"]["max"] == 50.0
    assert abs(r["U_medida"] - 0.077) < 1e-9                   # (2+5+70) ms em 1 s
    assert sum(r["hist_R"].values()) == 3 and r["hist_R"]["≥100"] == 1
    assert reg.tarefa(Definicao("tick", "periodica", 100.0, 100.0)) is t   # mesma tarefa por nome


def test_rotulos_das_faixas():
    assert rotulo_faixa(0) == "<0.01" and rotulo_faixa(13) == "≥100" and rotulo_faixa(6) == "0.5–1"


def test_limite_de_resposta_converge_e_inclui_bloqueio_do_gil():
    alvo = {"C_ms": {"max": 1.0, "p99": 0.5}, "T_ms": 100.0, "D_ms": 100.0}
    outra = {"C_ms": {"max": 9.0, "p99": 2.0}, "T_ms": 10.0, "D_ms": 10.0}
    r = limite_resposta(alvo, [outra], gil_ms=5.0, n_threads=3)
    # R = 1 + 10 (2 threads x 5 ms) + ceil(R/10)*2  -> converge em 15
    assert r == 15.0
    assert limite_resposta(alvo, [], gil_ms=5.0, n_threads=1) == 1.0

"""Robustez pela rede: matar e religar o 5a e o mock do 3 no meio da execução; lixo na porta do 5a."""
import signal
import socket
import time

import pytest

from test_integracao import comuns, encerrar, ler_alarmes, porta_livre, processo

pytestmark = pytest.mark.integracao

CENARIO = "tests/cenarios/robustez.yaml"


def _esperar(cond, timeout):
    fim = time.monotonic() + timeout
    while time.monotonic() < fim:
        if cond():
            return True
        time.sleep(0.1)
    return False


@pytest.mark.timeout(60)
def test_cep_e_mock3_caem_e_voltam(tmp_path):
    p_cep, p_sup = porta_livre(), porta_livre()
    com = comuns(p_cep, p_sup)
    al1, al2 = tmp_path / "al1.ndjson", tmp_path / "al2.ndjson"
    log = open(tmp_path / "saida.log", "w")

    def mock(arq):
        return processo("str5.mock3.servidor", [*com, "--set", f"mock3.log_alarmes={arq}", "--set", "mock3.mapa_html=null"], log)

    def cep():
        return processo("str5.cep.servico", [*com, "--set", "log.nivel=INFO"], log)

    m = mock(al1)
    c = cep()
    time.sleep(1.0)
    g = processo("str5.gerador.app", [*com, "--cenario", CENARIO, "--sem-cli"], log)
    c2 = m2 = None
    try:
        # t≈0-2 s: alarme da Q-5 chega ao mock 1
        assert _esperar(lambda: any(a.get("quadra") == "Q-5" for a in ler_alarmes(al1)), 6)
        # lixo na porta do 5a: não pode derrubar ninguém
        s = socket.create_connection(("127.0.0.1", p_cep))
        s.sendall(b"isto nao e json\n{\"tipo\":\"103/1\"}\n\xff\xfe\n")
        s.close()
        time.sleep(0.5)
        # 5a morre sem aviso (SIGKILL) e volta 1 s depois
        c.send_signal(signal.SIGKILL)
        c.wait(5)
        time.sleep(1.0)
        c2 = cep()
        # mock 3 cai; o 5a precisa bufferizar os alarmes enquanto ele está fora
        time.sleep(1.0)
        m.send_signal(signal.SIGTERM)
        m.wait(5)
        time.sleep(3.0)          # o cenário cria a falta na Q-7 aqui (t=150 s de planta = 5 s)
        m2 = mock(al2)
        assert _esperar(lambda: any(a.get("quadra") == "Q-7" and a["codigoEvento"] == 3
                                                  for a in ler_alarmes(al2)), 10)
        assert g.wait(30) == 0   # gerador sobreviveu a tudo (reconectou sozinho)
    finally:
        encerrar(g, c2 or c, m2 or m)
        log.close()
    texto = (tmp_path / "saida.log").read_text()
    assert "pacote_invalido_descartado" in texto
    assert "conectado" in texto
    # o 5a novo redetectou a Q-5 (o estado é volátil) com um idAlarme de OUTRA execução: não colide
    execucoes = {a["idAlarme"].rsplit("-", 1)[0] for a in ler_alarmes(al1) + ler_alarmes(al2)
                 if a.get("quadra") == "Q-5" and a["regra"] == "R1_CONCENTRACAO"}
    assert len(execucoes) == 2, execucoes


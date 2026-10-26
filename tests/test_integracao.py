"""Integração pela REDE: 5b -> 5a -> mock do 3, cada um num processo separado."""
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.integracao


def porta_livre():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def comuns(p_cep, p_sup, extra=()):
    return ["--set", f"enderecos.cep.porta={p_cep}", "--set", f"enderecos.supervisorio.porta={p_sup}",
            "--set", "tempo.fator_aceleracao=30", "--set", "log.formato=texto", "--set", "log.nivel=WARNING",
            "--set", "cep.metricas.intervalo_ms=500", *extra]


def processo(modulo, args, saida):
    return subprocess.Popen([sys.executable, "-m", modulo, *args], cwd=RAIZ, stdout=saida, stderr=subprocess.STDOUT,
                            env={**os.environ, "PYTHONUNBUFFERED": "1"})


def esperar_arquivo(cond, timeout):
    fim = time.monotonic() + timeout
    while time.monotonic() < fim:
        if cond():
            return True
        time.sleep(0.1)
    return False


def ler_alarmes(arq: Path):
    if not arq.exists():
        return []
    return [json.loads(x) for x in arq.read_text().splitlines() if x.strip()]


def encerrar(*procs):
    for p in procs:
        if p and p.poll() is None:
            p.send_signal(signal.SIGTERM)
    for p in procs:
        if p:
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()


@pytest.mark.timeout(60)
@pytest.mark.parametrize("transporte", ["tcp", "udp"])
def test_cenario_ponta_a_ponta(tmp_path, transporte):
    p_cep, p_sup = porta_livre(), porta_livre()
    alarmes = tmp_path / "alarmes.ndjson"
    extra = ["--set", f"transporte.tipo={transporte}"]
    if transporte == "udp":
        extra += ["--set", "enderecos.supervisorio.host=127.0.0.1", "--set", "transporte.udp.destino_broadcast=127.0.0.1"]
    com = comuns(p_cep, p_sup, extra)
    log = open(tmp_path / "saida.log", "w")
    mock = processo("str5.mock3.servidor", [*com, "--set", f"mock3.log_alarmes={alarmes}",
                                            "--set", f"mock3.mapa_html={tmp_path / 'mapa.html'}"], log)
    cep = processo("str5.cep.servico", [*com, "--resumo-json", str(tmp_path / "resumo.json")], log)
    time.sleep(1.0)
    ger = processo("str5.gerador.app", [*com, "--cenario", "tests/cenarios/integracao.yaml", "--sem-cli"], log)
    try:
        assert ger.wait(30) == 0  # cenário: 300 s de planta / 30 = 10 s
        time.sleep(1.0)
    finally:
        encerrar(ger, cep, mock)
        log.close()
    texto = (tmp_path / "saida.log").read_text()
    al = ler_alarmes(alarmes)
    r1 = [a for a in al if a["regra"] == "R1_CONCENTRACAO"]
    r2 = [a for a in al if a["regra"] == "R2_RESTABELECIMENTO"]
    ids_r1 = {a["idAlarme"] for a in r1}
    assert len(ids_r1) == 2, texto[-3000:]               # trafo #3 (quadra dele) e quadra Q-10
    assert {a["codigoEvento"] for a in r1} == {1, 2}
    assert {a["quadra"] for a in r1 if a["codigoEvento"] == 2} == {"Q-10"}
    # o alarme do trafo foi encerrado por um R2 que aponta para ele
    id_trafo = next(a["idAlarme"] for a in r1 if a["codigoEvento"] == 1)
    assert [a["idAlarmeOrigem"] for a in r2 if a["idAlarmeOrigem"] in ids_r1] == [id_trafo]
    # R3: a causa raiz da falta (código 1) é exatamente o transformador derrubado; as isoladas não aparecem
    r3 = [a for a in al if a["regra"] == "R3_CAUSA_RAIZ_TOPOLOGIA"]
    assert {(a["nivelCausa"], a["idCausa"]) for a in r3 if a["codigoEvento"] == 1} == {("TRANSFORMADOR", "T-00003")}
    assert {a["nivelCausa"] for a in r3 if a["codigoEvento"] == 2} == {"TRANSFORMADOR"}  # os 2 trafos da Q-10
    id_r3 = next(a["idAlarme"] for a in r3 if a["codigoEvento"] == 1)
    assert id_r3 in {a["idAlarmeOrigem"] for a in r2}  # e foi encerrada quando o trafo voltou
    # as 15 casas do transformador estão no alarme (união dos reenvios do mesmo idAlarme)
    casas = set().union(*(a["casasAfetadas"] for a in r1 if a["idAlarme"] == id_trafo))
    assert len(casas) >= 15
    resumo = json.loads((tmp_path / "resumo.json").read_text())
    assert resumo["perdidos_seq"] == 0 and resumo["descartados_fila"] == 0 and resumo["invalidos"] == 0
    assert (tmp_path / "mapa.html").exists()

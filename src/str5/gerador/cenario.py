"""Cenários roteirizados (YAML) para a demonstração e para o teste de integração.

Formato:
    nome: demo
    descricao: ...
    passos:
      - {t: 10, acao: criar, id: queda_trafo, codigo: 1, alvo: {transformador: T-00012}}
      - {t: 20, acao: criar, id: isoladas, codigo: 1, alvo: {isoladas: 5}}
      - {t: 30, acao: criar, id: sub, codigo: 2, alvo: {quadra: "#3"}, pct: 60}
      - {t: 40, acao: criar, id: area, codigo: 1, alvo: {circulo: [-18.92, -48.26, 250]}}
      - {t: 60, acao: apagar, id: queda_trafo}
      - {t: 90, acao: fim}

`t` é em segundos de tempo de PLANTA (o mesmo relógio da telemetria): é dividido por
tempo.fator_aceleracao. Um id de área "#k" significa "a k-ésima área daquele nível" (1-based, em
ordem alfabética), o que deixa o cenário válido tanto na base sintética quanto na BDGD.
"""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

import yaml

from str5.cidade import NIVEIS, APELIDOS, nivel_canonico
from str5.config import RAIZ
from str5.log import evento, obter

log = obter("gerador.cenario")


def resolver_alvo(motor, alvo: dict) -> tuple[list[int], str]:
    """dict do alvo -> (índices de casas, descrição)."""
    if len(alvo) != 1:
        raise ValueError(f"alvo deve ter exatamente uma chave: {alvo}")
    (tipo, valor), = alvo.items()
    if tipo == "isoladas":
        return motor.selecionar_isoladas(int(valor)), f"{valor} casas isoladas"
    if tipo == "circulo":
        lat, lon, raio = (float(x) for x in valor)
        return motor.cidade.no_circulo(lat, lon, raio), f"círculo ({lat:.5f}, {lon:.5f}) r={raio:.0f} m"
    if tipo == "casas":
        ids = [motor.cidade.por_id[int(x)] for x in valor]
        return ids, f"{len(ids)} casas"
    if tipo in NIVEIS or tipo in APELIDOS:
        nivel = nivel_canonico(tipo)
        valor = str(valor)
        if valor.startswith("#"):
            nomes = sorted(motor.cidade.areas(nivel))
            valor = nomes[(int(valor[1:]) - 1) % len(nomes)]
        return motor.selecionar(nivel, valor), f"{nivel} {valor}"
    raise ValueError(f"tipo de alvo desconhecido: {tipo}")


def carregar(caminho: str | Path) -> dict:
    p = Path(caminho)
    if not p.exists():
        p = RAIZ / p
    with open(p, encoding="utf-8") as f:
        c = yaml.safe_load(f)
    c["passos"] = sorted(c.get("passos", []), key=lambda s: float(s["t"]))
    return c


class Roteiro:
    def __init__(self, motor, cenario: dict, fator: float, ao_fim=None):
        self.motor = motor
        self.cenario = cenario
        self.fator = fator
        self.ao_fim = ao_fim
        self._parar = threading.Event()
        self.thread: threading.Thread | None = None
        self.executados: list[dict] = []

    def iniciar(self) -> "Roteiro":
        self.thread = threading.Thread(target=self._rodar, name="gerador.cenario", daemon=True)
        self.thread.start()
        return self

    def parar(self) -> None:
        self._parar.set()

    def _rodar(self) -> None:
        evento(log, "cenario_iniciado", nome=self.cenario.get("nome"), passos=len(self.cenario["passos"]),
               fator=self.fator)
        t0 = time.monotonic()
        for passo in self.cenario["passos"]:
            alvo_s = float(passo["t"]) / self.fator
            if self._parar.wait(max(0.0, alvo_s - (time.monotonic() - t0))):
                return
            try:
                self.executar(passo)
            except Exception as e:  # passo ruim não derruba o gerador
                evento(log, "passo_falhou", logging.ERROR, passo=passo, erro=str(e))
            self.executados.append(passo)
            if passo["acao"] == "fim":
                break
        evento(log, "cenario_concluido", nome=self.cenario.get("nome"))
        if self.ao_fim:
            self.ao_fim()

    def executar(self, passo: dict) -> None:
        acao = passo["acao"]
        evento(log, "passo", t=passo["t"], acao=acao, id=passo.get("id"), comentario=passo.get("comentario"))
        if acao == "criar":
            casas, desc = resolver_alvo(self.motor, passo["alvo"])
            self.motor.criar(int(passo["codigo"]), casas, desc, float(passo.get("pct", 100)), passo.get("id"))
        elif acao == "apagar":
            if passo.get("id") in (None, "todos"):
                self.motor.apagar_todos()
            else:
                self.motor.apagar(passo["id"])
        elif acao == "fim":
            pass
        else:
            raise ValueError(f"ação desconhecida {acao}")

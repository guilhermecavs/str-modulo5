"""Logging estruturado: cada linha é um JSON com ts, nível, componente, evento e campos extras.

Uso:
    log = obter("cep.rede")
    log.info("emissor_conectado", extra={"campos": {"modulo": "5b", "endereco": "1.2.3.4:5555"}})
ou, mais curto:
    evento(log, "emissor_conectado", modulo="5b")
"""
from __future__ import annotations

import json
import logging
import sys
import time
from pathlib import Path

_configurado = False


class FormatoJSON(logging.Formatter):
    def format(self, r: logging.LogRecord) -> str:
        d = {
            "ts": int(r.created * 1000),
            "nivel": r.levelname,
            "componente": r.name,
            "evento": r.getMessage(),
        }
        campos = getattr(r, "campos", None)
        if campos:
            d.update(campos)
        if r.exc_info:
            d["excecao"] = self.formatException(r.exc_info)
        return json.dumps(d, ensure_ascii=False, default=str)


class FormatoTexto(logging.Formatter):
    def format(self, r: logging.LogRecord) -> str:
        hora = time.strftime("%H:%M:%S", time.localtime(r.created)) + f".{int(r.msecs):03d}"
        campos = getattr(r, "campos", None) or {}
        resto = " ".join(f"{k}={v}" for k, v in campos.items())
        linha = f"{hora} {r.levelname:<7} {r.name:<14} {r.getMessage()} {resto}".rstrip()
        if r.exc_info:
            linha += "\n" + self.formatException(r.exc_info)
        return linha


def configurar(cfg) -> None:
    global _configurado
    raiz = logging.getLogger("str5")
    for h in list(raiz.handlers):
        raiz.removeHandler(h)
    formato = FormatoJSON() if cfg.caminho("log.formato", "json") == "json" else FormatoTexto()
    saida = logging.StreamHandler(sys.stderr)
    saida.setFormatter(formato)
    raiz.addHandler(saida)
    arquivo = cfg.arquivo("log.arquivo")
    if arquivo:
        arquivo.parent.mkdir(parents=True, exist_ok=True)
        fh = logging.FileHandler(arquivo, encoding="utf-8")
        fh.setFormatter(FormatoJSON())
        raiz.addHandler(fh)
    raiz.setLevel(cfg.caminho("log.nivel", "INFO"))
    raiz.propagate = False
    _configurado = True


def obter(nome: str) -> logging.Logger:
    return logging.getLogger(f"str5.{nome}")


def evento(logger: logging.Logger, nome: str, nivel: int = logging.INFO, /, **campos) -> None:
    # parâmetros só posicionais: campos podem se chamar "nome" ou "nivel" sem conflito
    if logger.isEnabledFor(nivel):
        logger.log(nivel, nome, extra={"campos": campos})

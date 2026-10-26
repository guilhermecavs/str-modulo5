"""Carregamento de configuração: YAML padrão + YAMLs extras + --set + variáveis de ambiente.

Ordem de precedência (a última vence):
    config/padrao.yaml  <  --config extra.yaml  <  STR5__a__b=valor  <  --set a.b=valor
"""
from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any, Iterable

import yaml

RAIZ = Path(__file__).resolve().parents[2]
PADRAO = RAIZ / "config" / "padrao.yaml"
PREFIXO_ENV = "STR5__"


class Config(dict):
    """dict com acesso por caminho pontilhado: cfg.get_caminho("cep.r1.p_min")."""

    def caminho(self, chave: str, padrao: Any = ...) -> Any:
        no: Any = self
        for parte in chave.split("."):
            if not isinstance(no, dict) or parte not in no:
                if padrao is ...:
                    raise KeyError(f"configuração ausente: {chave}")
                return padrao
            no = no[parte]
        return no

    def arquivo(self, chave: str) -> Path | None:
        """Resolve um caminho de arquivo relativo à raiz do repositório."""
        valor = self.caminho(chave, None)
        if not valor:
            return None
        p = Path(valor)
        return p if p.is_absolute() else RAIZ / p


def _mesclar(base: dict, extra: dict) -> dict:
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _mesclar(base[k], v)
        else:
            base[k] = copy.deepcopy(v)
    return base


def _atribuir(cfg: dict, caminho: list[str], valor_texto: str) -> None:
    valor = yaml.safe_load(valor_texto)  # "0.5" -> 0.5, "true" -> True, "abc" -> "abc"
    no = cfg
    for parte in caminho[:-1]:
        no = no.setdefault(parte, {})
    no[caminho[-1]] = valor


def carregar(extras: Iterable[str | Path] = (), sets: Iterable[str] = (), ambiente: dict | None = None) -> Config:
    with open(PADRAO, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    for extra in extras:
        p = Path(extra)
        if not p.is_absolute() and not p.exists():
            p = RAIZ / p
        with open(p, encoding="utf-8") as f:
            _mesclar(cfg, yaml.safe_load(f) or {})
    env = os.environ if ambiente is None else ambiente
    for nome, valor in env.items():
        if nome.startswith(PREFIXO_ENV):
            _atribuir(cfg, nome[len(PREFIXO_ENV):].split("__"), valor)
    for s in sets:
        chave, _, valor = s.partition("=")
        if not _:
            raise ValueError(f"--set precisa ser chave=valor, recebi {s!r}")
        _atribuir(cfg, chave.strip().split("."), valor)
    return Config(cfg)


def periodo_efetivo_ms(cfg: Config) -> float:
    return cfg.caminho("tempo.periodo_telemetria_ms") / float(cfg.caminho("tempo.fator_aceleracao"))


def adicionar_argumentos(parser) -> None:
    """Argumentos comuns a todos os executáveis."""
    parser.add_argument("--config", action="append", default=[], help="YAML extra mesclado sobre config/padrao.yaml")
    parser.add_argument("--set", action="append", default=[], metavar="CHAVE=VALOR", help="sobrescreve uma chave (ex.: cep.r1.p_min=0.5)")


def de_argumentos(args) -> Config:
    return carregar(args.config, args.set)

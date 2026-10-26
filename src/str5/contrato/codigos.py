"""Tabela de codigoEvento carregada de config/codigos_evento.yaml."""
from __future__ import annotations

from dataclasses import dataclass

import yaml

NORMAL = 0


@dataclass(frozen=True)
class Codigo:
    numero: int
    nome: str
    descricao: str
    v11: bool = False


class TabelaCodigos:
    def __init__(self, codigos: dict[int, Codigo]):
        self.codigos = codigos

    @classmethod
    def de_arquivo(cls, caminho) -> "TabelaCodigos":
        with open(caminho, encoding="utf-8") as f:
            bruto = yaml.safe_load(f)["codigos"]
        return cls({int(n): Codigo(int(n), d["nome"], d.get("descricao", ""), bool(d.get("v11", False)))
                    for n, d in bruto.items()})

    @classmethod
    def de_config(cls, cfg) -> "TabelaCodigos":
        return cls.de_arquivo(cfg.arquivo("contrato.arquivo_codigos"))

    def conhecido(self, numero: int) -> bool:
        return numero in self.codigos

    def nome(self, numero: int) -> str:
        c = self.codigos.get(numero)
        return c.nome if c else f"DESCONHECIDO_{numero}"

    def eventos(self) -> list[int]:
        """Códigos que representam anormalidade (todos menos o NORMAL)."""
        return sorted(n for n in self.codigos if n != NORMAL)

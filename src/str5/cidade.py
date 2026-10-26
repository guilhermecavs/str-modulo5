"""Modelo da cidade (planta do módulo 5): casas + hierarquia subestação -> alimentador -> transformador -> casas.

Duas origens com o MESMO formato de saída (o resto do sistema não sabe qual foi usada):
  * sintética: grade de quadras sobre Uberlândia, determinística pela semente;
  * arquivo:   CSV gerado por `str5-bdgd` (BDGD/ANEEL) ou exportado da sintética.

Formato do CSV (cabeçalho obrigatório):
    idCasa,lat,lon,quadra,idTransformador,idAlimentador,idSubestacao
"""
from __future__ import annotations

import csv
import math
import random
from collections import defaultdict
from pathlib import Path
from typing import NamedTuple

M_POR_GRAU_LAT = 111_320.0
COLUNAS = ["idCasa", "lat", "lon", "quadra", "idTransformador", "idAlimentador", "idSubestacao"]

NIVEIS = {  # nome usado na CLI/cenários -> atributo da casa
    "quadra": "quadra",
    "transformador": "idTransformador",
    "alimentador": "idAlimentador",
    "subestacao": "idSubestacao",
}
APELIDOS = {"trafo": "transformador", "alim": "alimentador", "se": "subestacao"}


class Casa(NamedTuple):
    idCasa: int
    lat: float
    lon: float
    quadra: str
    idTransformador: str
    idAlimentador: str
    idSubestacao: str


def distancia_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Haversine (m)."""
    r = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def nivel_canonico(nome: str) -> str:
    nome = APELIDOS.get(nome.lower(), nome.lower())
    if nome not in NIVEIS:
        raise ValueError(f"nível desconhecido {nome!r}; use {', '.join(list(NIVEIS) + list(APELIDOS))}")
    return nome


class Cidade:
    def __init__(self, casas: list[Casa], origem: str):
        self.casas = casas
        self.origem = origem
        self.por_id: dict[int, int] = {c.idCasa: i for i, c in enumerate(casas)}
        # índices: nível -> id da área -> lista de índices de casas
        self.indice: dict[str, dict[str, list[int]]] = {n: defaultdict(list) for n in NIVEIS}
        self.pai: dict[str, dict[str, str]] = {"quadra": {}, "transformador": {}, "alimentador": {}}
        for i, c in enumerate(casas):
            for nivel, attr in NIVEIS.items():
                v = getattr(c, attr)
                if v:
                    self.indice[nivel][v].append(i)
            if c.idTransformador and c.idAlimentador:
                self.pai["transformador"][c.idTransformador] = c.idAlimentador
            if c.idAlimentador and c.idSubestacao:
                self.pai["alimentador"][c.idAlimentador] = c.idSubestacao
        self.indice = {n: dict(d) for n, d in self.indice.items()}

    def __len__(self) -> int:
        return len(self.casas)

    def areas(self, nivel: str) -> dict[str, list[int]]:
        return self.indice[nivel_canonico(nivel)]

    def contagem(self, atributo: str) -> dict[str, int]:
        """Número de casas por área, pelo nome do atributo do 103/1 (quadra, idTransformador, ...)."""
        for nivel, attr in NIVEIS.items():
            if attr == atributo:
                return {k: len(v) for k, v in self.indice[nivel].items()}
        raise ValueError(atributo)

    def no_circulo(self, lat: float, lon: float, raio_m: float) -> list[int]:
        dlat = raio_m / M_POR_GRAU_LAT
        dlon = raio_m / (M_POR_GRAU_LAT * max(0.01, math.cos(math.radians(lat))))
        return [i for i, c in enumerate(self.casas)
                if abs(c.lat - lat) <= dlat and abs(c.lon - lon) <= dlon
                and distancia_m(lat, lon, c.lat, c.lon) <= raio_m]

    def resumo(self) -> dict:
        return {"origem": self.origem, "casas": len(self), **{f"{n}s": len(v) for n, v in self.indice.items()}}

    # ---------- persistência ----------
    def exportar_csv(self, caminho: str | Path) -> None:
        caminho = Path(caminho)
        caminho.parent.mkdir(parents=True, exist_ok=True)
        with open(caminho, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(COLUNAS)
            for c in self.casas:
                w.writerow([c.idCasa, f"{c.lat:.7f}", f"{c.lon:.7f}", c.quadra, c.idTransformador,
                            c.idAlimentador, c.idSubestacao])

    @classmethod
    def de_csv(cls, caminho: str | Path) -> "Cidade":
        casas = []
        with open(caminho, newline="", encoding="utf-8") as f:
            r = csv.DictReader(f)
            faltam = set(COLUNAS) - set(r.fieldnames or [])
            if faltam:
                raise ValueError(f"CSV de base sem colunas {sorted(faltam)}")
            for linha in r:
                casas.append(Casa(int(linha["idCasa"]), float(linha["lat"]), float(linha["lon"]), linha["quadra"],
                                  linha["idTransformador"], linha["idAlimentador"], linha["idSubestacao"]))
        return cls(casas, f"arquivo:{Path(caminho).name}")

    # ---------- base sintética ----------
    @classmethod
    def sintetica(cls, num_casas: int, semente: int, centro_lat: float, centro_lon: float, lado_quadra_m: float,
                  casas_por_quadra: int, casas_por_transformador: int, quadras_por_alimentador: int,
                  alimentadores_por_subestacao: int) -> "Cidade":
        rnd = random.Random(semente)
        n_quadras = math.ceil(num_casas / casas_por_quadra)
        colunas = math.ceil(math.sqrt(n_quadras))
        linhas = math.ceil(n_quadras / colunas)
        dlat = lado_quadra_m / M_POR_GRAU_LAT
        dlon = lado_quadra_m / (M_POR_GRAU_LAT * math.cos(math.radians(centro_lat)))
        lat0 = centro_lat + dlat * linhas / 2   # canto noroeste
        lon0 = centro_lon - dlon * colunas / 2
        # alimentador = bloco retangular de quadras (bx x by ~ quadras_por_alimentador)
        bx = max(1, round(math.sqrt(quadras_por_alimentador * 1.6)))
        by = max(1, math.ceil(quadras_por_alimentador / bx))
        blocos_x = math.ceil(colunas / bx)
        lado_grade = math.ceil(math.sqrt(casas_por_quadra))
        casas: list[Casa] = []
        id_casa = 1
        n_trafo = 0
        for q in range(n_quadras):
            lin, col = divmod(q, colunas)
            n_alim = (lin // by) * blocos_x + (col // bx)
            alim = f"AL-{n_alim + 1:03d}"
            se = f"SE-{n_alim // alimentadores_por_subestacao + 1:02d}"
            quadra = f"Q-{q + 1}"
            nesta = min(casas_por_quadra, num_casas - len(casas))
            for k in range(nesta):
                if k % casas_por_transformador == 0:
                    n_trafo += 1
                gl, gc = divmod(k, lado_grade)
                fy = (gl + 0.5 + rnd.uniform(-0.3, 0.3)) / lado_grade * 0.8 + 0.1  # 10% de rua em volta
                fx = (gc + 0.5 + rnd.uniform(-0.3, 0.3)) / lado_grade * 0.8 + 0.1
                casas.append(Casa(id_casa, round(lat0 - (lin + fy) * dlat, 7), round(lon0 + (col + fx) * dlon, 7),
                                  quadra, f"T-{n_trafo:05d}", alim, se))
                id_casa += 1
        return cls(casas, "sintetica")


def carregar(cfg, para_cep: bool = False) -> Cidade:
    """Carrega a cidade pela configuração.

    5b: gerador.base.modo (sintetico | arquivo).
    5a: cep.arquivo_base, se definido; senão a mesma base que o 5b usaria (mesma semente/arquivo).
    """
    if para_cep and cfg.arquivo("cep.arquivo_base"):
        return Cidade.de_csv(cfg.arquivo("cep.arquivo_base"))
    if cfg.caminho("gerador.base.modo") == "arquivo":
        arquivo = cfg.arquivo("gerador.base.arquivo")
        if not arquivo:
            raise ValueError("gerador.base.modo=arquivo exige gerador.base.arquivo")
        return Cidade.de_csv(arquivo)
    s = cfg.caminho("gerador.sintetico")
    return Cidade.sintetica(int(s["num_casas"]), int(s["semente"]), float(s["centro_lat"]), float(s["centro_lon"]),
                            float(s["lado_quadra_m"]), int(s["casas_por_quadra"]), int(s["casas_por_transformador"]),
                            int(s["quadras_por_alimentador"]), int(s["alimentadores_por_subestacao"]))

"""Preparação OFFLINE da BDGD (PRODIST Módulo 10 / ANEEL) para o gerador 5b: `str5-bdgd`.

Entrada: o File Geodatabase da distribuidora (Cemig-D), baixado dos dados abertos da ANEEL
(https://dadosabertos-aneel.opendata.arcgis.com, item "Cemig-D_4950_<data>_V11_*.gdb.zip").
Saída: CSV leve no formato da base do sistema (ver str5.cidade):
    idCasa,lat,lon,quadra,idTransformador,idAlimentador,idSubestacao

Tabelas usadas (nomes do Manual de Instruções da BDGD):
  UCBT_tab  unidades consumidoras de baixa tensão (sem geometria e sem COD_ID na V11 de 2025):
            PN_CON (ponto de conexão), UNI_TR_MT (transformador), CTMT (circuito MT = alimentador),
            SUB (subestação), MUN (código IBGE do município, texto), SIT_ATIV (situação)
  PONNOT    pontos notáveis (postes) com geometria: COD_ID -> coordenada
  UNTRMT    transformadores de média tensão com geometria (fallback de posição / modo por transformador)

Modos:
  uc             cada UC vira uma casa na posição do poste (PN_CON -> PONNOT), com pequeno espalhamento
                 em volta do poste (várias UCs no mesmo poste);
  transformador  a base não traz UCs utilizáveis: casas SINTÉTICAS em volta de cada UNTRMT, na
                 quantidade de UCs daquele transformador (ou um padrão), dentro de um raio configurável;
  auto           uc se UCBT_tab+PONNOT existirem; senão transformador.

"Quadra": a BDGD não tem quadras. Usamos células de uma grade regular de `lado_quadra_m` (100 m,
mesmo tamanho da base sintética) ancorada no canto sudoeste do município: id "Q-<linha>-<coluna>".
Isso mantém a semântica de "área geográfica" das regras CEP e independe da distribuidora.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
import time
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

from str5 import config
from str5.cidade import M_POR_GRAU_LAT, Casa, Cidade

MUN_UBERLANDIA = "3170206"
# Caixa envolvente do município de Uberlândia (graus, inclui zona rural) para ler só o necessário.
BBOX_UBERLANDIA = (-48.70, -19.40, -47.75, -18.50)


def _log(msg: str) -> None:
    print(f"[bdgd {time.strftime('%H:%M:%S')}] {msg}", flush=True)


def localizar_gdb(caminho: Path) -> str:
    """Aceita a pasta .gdb ou o .gdb.zip.

    O zip NÃO é extraído: a BDGD da Cemig-D tem ~4 GB compactada e ~16 GB extraída. O GDAL lê
    o geodatabase direto de dentro do zip pelo sistema de arquivos virtual /vsizip/.
    """
    if caminho.is_dir():
        return str(caminho)
    if caminho.suffix == ".zip":
        with zipfile.ZipFile(caminho) as z:
            nomes = {n.split("/")[0] for n in z.namelist() if ".gdb" in n.split("/")[0]}
        if len(nomes) != 1:
            raise ValueError(f"esperava 1 .gdb dentro do zip, achei {sorted(nomes)}")
        # texto, não Path: Path juntaria a barra dupla de "/vsizip//Users/..." que o GDAL exige
        return f"/vsizip/{caminho.resolve()}/{nomes.pop()}"
    raise FileNotFoundError(caminho)


def _camadas(gdb: Path) -> dict[str, str]:
    import pyogrio
    return {nome.upper(): nome for nome, _ in pyogrio.list_layers(gdb)}


def _ler(gdb: Path, camada: str, colunas: list[str], geometria: bool, where: str | None = None, bbox=None):
    import pyogrio
    if where and "MUN" in where and "MUN" not in colunas:
        colunas = colunas + ["MUN"]  # o filtro só funciona se a coluna filtrada também for lida
    info = pyogrio.read_info(gdb, layer=camada)
    existentes = {c.upper(): c for c in info["fields"]}
    faltam = [c for c in colunas if c.upper() not in existentes]
    if faltam:
        raise KeyError(f"camada {camada} sem os campos {faltam}; campos disponíveis: {sorted(existentes)[:40]}")
    cols = [existentes[c.upper()] for c in colunas]
    df = pyogrio.read_dataframe(gdb, layer=camada, columns=cols, read_geometry=geometria, where=where, bbox=bbox)
    df.columns = [c.upper() if c != "geometry" else c for c in df.columns]
    return df


def _para_wgs84(gdf):
    if gdf.crs is not None and gdf.crs.to_epsg() not in (4326,):
        gdf = gdf.to_crs(4326)  # BDGD vem em SIRGAS 2000 (EPSG:4674): diferença < 1 m, mas convertemos
    return gdf


def _filtro_mun(gdb: Path, camada: str, mun: str) -> str:
    """WHERE do município respeitando o tipo do campo MUN (texto em algumas versões, inteiro em outras)."""
    import pyogrio
    info = pyogrio.read_info(gdb, layer=camada)
    tipos = {f.upper(): str(t) for f, t in zip(info["fields"], info["dtypes"])}
    if tipos.get("MUN", "object").startswith(("int", "float")):
        return f"MUN = {int(mun)}"
    return f"MUN = '{mun}'"


def ler_ucs(gdb: Path, camadas: dict[str, str], mun: str):
    uc = camadas["UCBT_TAB"]
    cols = ["PN_CON", "UNI_TR_MT", "CTMT", "SUB", "MUN"]   # COD_ID não existe na V11 de 2025 nem é necessário
    try:
        df = _ler(gdb, uc, cols + ["SIT_ATIV"], False, where=_filtro_mun(gdb, uc, mun))
        antes = len(df)
        df = df[df["SIT_ATIV"].astype(str).str.upper().isin(["AT", "ATIVO", ""]) | df["SIT_ATIV"].isna()]
        _log(f"UCBT_tab: {antes} UCs no município, {len(df)} ativas")
    except KeyError:
        df = _ler(gdb, uc, cols, False, where=_filtro_mun(gdb, uc, mun))
        _log(f"UCBT_tab: {len(df)} UCs no município (sem SIT_ATIV)")
    return df


def _filtro_local(gdb, camada: str, mun: str, bbox) -> dict:
    """Filtra pelo campo MUN quando a camada o tem (preciso); senão pela caixa envolvente."""
    import pyogrio
    campos = {f.upper() for f in pyogrio.read_info(gdb, layer=camada)["fields"]}
    return {"where": _filtro_mun(gdb, camada, mun)} if "MUN" in campos else {"bbox": bbox}


def ler_pontos(gdb: Path, camada: str, bbox, mun: str = MUN_UBERLANDIA) -> dict[str, tuple[float, float]]:
    gdf = _para_wgs84(_ler(gdb, camada, ["COD_ID"], True, **_filtro_local(gdb, camada, mun, bbox)))
    gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty]
    pts = gdf.geometry.representative_point()
    return {str(k): (round(p.y, 7), round(p.x, 7)) for k, p in zip(gdf["COD_ID"], pts)}


def ler_trafos(gdb: Path, camadas: dict[str, str], bbox, mun: str = MUN_UBERLANDIA) -> dict[str, dict]:
    camada = camadas["UNTRMT"]
    gdf = _para_wgs84(_ler(gdb, camada, ["COD_ID", "CTMT", "SUB"], True, **_filtro_local(gdb, camada, mun, bbox)))
    gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty]
    pts = gdf.geometry.representative_point()
    return {str(r.COD_ID): {"lat": round(p.y, 7), "lon": round(p.x, 7), "ctmt": str(r.CTMT), "sub": str(r.SUB)}
            for r, p in zip(gdf.itertuples(), pts)}


def espalhar(lat: float, lon: float, k: int, total: int, raio_m: float, rnd: random.Random) -> tuple[float, float]:
    """k-ésima de `total` casas em volta de um ponto (espiral de Vogel + ruído): sem empilhar."""
    if total <= 1:
        return lat, lon
    r = raio_m * math.sqrt((k + 0.5) / total)
    ang = k * 2.399963229728653 + rnd.uniform(-0.2, 0.2)  # ângulo áureo
    dlat = r * math.cos(ang) / M_POR_GRAU_LAT
    dlon = r * math.sin(ang) / (M_POR_GRAU_LAT * math.cos(math.radians(lat)))
    return round(lat + dlat, 7), round(lon + dlon, 7)


class Grade:
    def __init__(self, lat_min: float, lon_min: float, lado_m: float):
        self.lat_min, self.lon_min, self.lado = lat_min, lon_min, lado_m
        self.dlat = lado_m / M_POR_GRAU_LAT
        self.dlon = lado_m / (M_POR_GRAU_LAT * math.cos(math.radians(lat_min)))

    def quadra(self, lat: float, lon: float) -> str:
        return f"Q-{int((lat - self.lat_min) / self.dlat)}-{int((lon - self.lon_min) / self.dlon)}"


def montar_por_uc(ucs, postes: dict, trafos: dict, raio_poste_m: float, rnd: random.Random) -> tuple[list[dict], Counter]:
    stats = Counter()
    por_ponto: dict[tuple, list] = defaultdict(list)
    for r in ucs.itertuples(index=False):
        pos = postes.get(str(r.PN_CON))
        if pos is None:
            t = trafos.get(str(r.UNI_TR_MT))
            if t is None:
                stats["sem_posicao_descartadas"] += 1
                continue
            pos = (t["lat"], t["lon"])
            stats["posicao_pelo_transformador"] += 1
        else:
            stats["posicao_pelo_poste"] += 1
        por_ponto[pos].append(r)
    linhas = []
    for (lat, lon), grupo in por_ponto.items():
        for k, r in enumerate(grupo):
            la, lo = espalhar(lat, lon, k, len(grupo), raio_poste_m, rnd)
            linhas.append({"lat": la, "lon": lo, "trafo": str(r.UNI_TR_MT or ""), "alim": str(r.CTMT or ""),
                           "sub": str(r.SUB or "")})
    return linhas, stats


def montar_por_transformador(trafos: dict, contagem: Counter | None, padrao: int, raio_m: float,
                             rnd: random.Random) -> tuple[list[dict], Counter]:
    stats = Counter()
    linhas = []
    for cod, t in trafos.items():
        n = (contagem or {}).get(cod) or padrao
        stats["casas_sinteticas"] += n
        for k in range(n):
            la, lo = espalhar(t["lat"], t["lon"], k, n, raio_m, rnd)
            linhas.append({"lat": la, "lon": lo, "trafo": cod, "alim": t["ctmt"], "sub": t["sub"]})
    return linhas, stats


def preparar(gdb: Path, saida: Path, mun: str, modo: str, lado_quadra_m: float, raio_poste_m: float,
             raio_trafo_m: float, casas_por_trafo: int, max_casas: int | None, semente: int,
             bbox=BBOX_UBERLANDIA) -> dict:
    rnd = random.Random(semente)
    camadas = _camadas(gdb)
    _log(f"{Path(str(gdb)).name}: {len(camadas)} camadas")
    tem_uc = "UCBT_TAB" in camadas and "PONNOT" in camadas
    if modo == "auto":
        modo = "uc" if tem_uc else "transformador"
    if "UNTRMT" not in camadas:
        raise KeyError("a BDGD precisa da camada UNTRMT")
    trafos = ler_trafos(gdb, camadas, bbox, mun)
    _log(f"UNTRMT: {len(trafos)} transformadores no município")
    if modo == "uc":
        ucs = ler_ucs(gdb, camadas, mun)
        postes = ler_pontos(gdb, camadas["PONNOT"], bbox, mun)
        _log(f"PONNOT: {len(postes)} pontos no município")
        linhas, stats = montar_por_uc(ucs, postes, trafos, raio_poste_m, rnd)
    else:
        contagem = None
        if "UCBT_TAB" in camadas:
            try:
                contagem = Counter(str(x) for x in ler_ucs(gdb, camadas, mun)["UNI_TR_MT"])
            except KeyError:
                contagem = None
        linhas, stats = montar_por_transformador(trafos, contagem, casas_por_trafo, raio_trafo_m, rnd)
    if not linhas:
        raise ValueError("nenhuma casa gerada: confira o código do município e a caixa envolvente")
    if max_casas and len(linhas) > max_casas:
        # amostra por transformador inteiro (mantém a topologia completa de cada trafo escolhido)
        por_trafo = defaultdict(list)
        for x in linhas:
            por_trafo[x["trafo"]].append(x)
        ids = sorted(por_trafo)
        rnd.shuffle(ids)
        linhas = []
        for t in ids:
            if len(linhas) + len(por_trafo[t]) > max_casas:
                continue
            linhas.extend(por_trafo[t])
        stats["amostrado_para"] = len(linhas)
    lat_min = min(x["lat"] for x in linhas)
    lon_min = min(x["lon"] for x in linhas)
    grade = Grade(lat_min, lon_min, lado_quadra_m)
    linhas.sort(key=lambda x: (x["alim"], x["trafo"], x["lat"], x["lon"]))
    casas = [Casa(i, x["lat"], x["lon"], grade.quadra(x["lat"], x["lon"]), x["trafo"], x["alim"], x["sub"])
             for i, x in enumerate(linhas, 1)]
    cidade = Cidade(casas, f"bdgd:{Path(str(gdb)).name}:{modo}")
    cidade.exportar_csv(saida)
    resumo = {"modo": modo, "municipio": mun, "gdb": Path(str(gdb)).name, **cidade.resumo(), **dict(stats),
              "lado_quadra_m": lado_quadra_m}
    saida.with_suffix(".json").write_text(json.dumps(resumo, indent=2, ensure_ascii=False), encoding="utf-8")
    _log(f"base gerada em {saida}: {json.dumps(resumo, ensure_ascii=False)}")
    return resumo


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="str5-bdgd", description="Prepara a BDGD (ANEEL) de Uberlândia para o 5b")
    config.adicionar_argumentos(ap)
    ap.add_argument("gdb", type=Path, help="pasta .gdb ou arquivo .gdb.zip da BDGD (lido sem extrair)")
    ap.add_argument("--saida", type=Path, default=config.RAIZ / "dados" / "base_uberlandia.csv")
    ap.add_argument("--municipio", default=MUN_UBERLANDIA, help="código IBGE (Uberlândia = 3170206)")
    ap.add_argument("--modo", choices=["auto", "uc", "transformador"], default="auto")
    ap.add_argument("--raio-poste-m", type=float, default=12.0, help="espalhamento das UCs de um mesmo poste")
    ap.add_argument("--raio-trafo-m", type=float, default=60.0, help="raio das casas sintéticas em volta do trafo")
    ap.add_argument("--casas-por-trafo", type=int, default=20, help="modo transformador sem contagem de UCs")
    ap.add_argument("--max-casas", type=int, help="limita a base (amostra por transformador inteiro)")
    ap.add_argument("--listar", action="store_true", help="só lista as camadas e campos do .gdb")
    args = ap.parse_args(argv)
    cfg = config.de_argumentos(args)
    gdb = localizar_gdb(args.gdb)
    if args.listar:
        import pyogrio
        for nome, geom in pyogrio.list_layers(gdb):
            campos = pyogrio.read_info(gdb, layer=nome)["fields"]
            print(f"{nome:<14} {str(geom):<12} {', '.join(campos[:20])}{' ...' if len(campos) > 20 else ''}")
        return 0
    preparar(gdb, args.saida, args.municipio, args.modo, float(cfg.caminho("gerador.sintetico.lado_quadra_m")),
             args.raio_poste_m, args.raio_trafo_m, args.casas_por_trafo, args.max_casas,
             int(cfg.caminho("gerador.sintetico.semente")))
    print(f"\nPronto. Para usar no 5b:\n  uv run str5-gerador --set gerador.base.modo=arquivo "
          f"--set gerador.base.arquivo={args.saida}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

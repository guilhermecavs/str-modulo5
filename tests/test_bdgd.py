"""Testa a preparação da BDGD com um File Geodatabase de mentira com o mesmo esquema da V11."""
import csv
import random

import pytest

gpd = pytest.importorskip("geopandas")
pyogrio = pytest.importorskip("pyogrio")
import pandas as pd  # noqa: E402
from shapely.geometry import Point  # noqa: E402

from str5.bdgd.preparar import MUN_UBERLANDIA, preparar  # noqa: E402
from str5.cidade import Cidade, distancia_m  # noqa: E402


@pytest.fixture(scope="module")
def gdb(tmp_path_factory):
    d = tmp_path_factory.mktemp("bdgd") / "Cemig-D_teste.gdb"
    rnd = random.Random(1)
    trafos, postes, ucs = [], [], []
    for t in range(20):
        lat, lon = -18.92 + rnd.uniform(-0.03, 0.03), -48.27 + rnd.uniform(-0.03, 0.03)
        ctmt = f"CTMT{t // 5}"
        trafos.append({"COD_ID": f"TR{t}", "CTMT": ctmt, "SUB": "SUB1", "MUN": MUN_UBERLANDIA, "geometry": Point(lon, lat)})
        for p in range(4):
            pid = f"P{t}_{p}"
            postes.append({"COD_ID": pid, "MUN": MUN_UBERLANDIA, "geometry": Point(lon + p * 3e-4, lat)})
            for u in range(3):
                ucs.append({"PN_CON": pid, "UNI_TR_MT": f"TR{t}", "CTMT": ctmt,
                            "SUB": "SUB1", "MUN": MUN_UBERLANDIA, "SIT_ATIV": "AT"})
    ucs.append({"PN_CON": "SEM", "UNI_TR_MT": "TR0", "CTMT": "CTMT0", "SUB": "SUB1",
                "MUN": MUN_UBERLANDIA, "SIT_ATIV": "AT"})          # sem poste: cai no trafo
    ucs.append({"PN_CON": "P0_0", "UNI_TR_MT": "TR0", "CTMT": "CTMT0", "SUB": "SUB1",
                "MUN": "3106200", "SIT_ATIV": "AT"})                # outro município: fora
    ucs.append({"PN_CON": "P0_0", "UNI_TR_MT": "TR0", "CTMT": "CTMT0", "SUB": "SUB1",
                "MUN": MUN_UBERLANDIA, "SIT_ATIV": "DS"})           # desligada: fora
    # poste e trafo de OUTRO município (devem ser ignorados pelo filtro MUN)
    postes.append({"COD_ID": "PX", "MUN": "3106200", "geometry": Point(-43.9, -19.9)})
    trafos.append({"COD_ID": "TRX", "CTMT": "CTMTX", "SUB": "SUBX", "MUN": "3106200", "geometry": Point(-43.9, -19.9)})
    crs = "EPSG:4674"
    pyogrio.write_dataframe(gpd.GeoDataFrame(trafos, crs=crs), d, layer="UNTRMT", driver="OpenFileGDB")
    pyogrio.write_dataframe(gpd.GeoDataFrame(postes, crs=crs), d, layer="PONNOT", driver="OpenFileGDB", append=True)
    pyogrio.write_dataframe(pd.DataFrame(ucs), d, layer="UCBT_tab", driver="OpenFileGDB", append=True)
    return d


def test_zip_e_lido_sem_extrair(gdb, tmp_path):
    import zipfile
    from str5.bdgd.preparar import localizar_gdb
    z = tmp_path / "Cemig-D_teste.gdb.zip"
    with zipfile.ZipFile(z, "w") as f:
        for arq in gdb.rglob("*"):
            f.write(arq, arq.relative_to(gdb.parent))
    caminho = localizar_gdb(z)
    assert caminho.startswith("/vsizip//") and caminho.endswith("Cemig-D_teste.gdb")
    r = preparar(caminho, tmp_path / "b.csv", MUN_UBERLANDIA, "uc", 100.0, 12.0, 60.0, 20, None, 42)
    assert r["casas"] == 241 and not (tmp_path / "Cemig-D_teste.gdb").exists()


def test_modo_uc(gdb, tmp_path):
    saida = tmp_path / "base.csv"
    r = preparar(gdb, saida, MUN_UBERLANDIA, "auto", 100.0, 12.0, 60.0, 20, None, 42)
    assert r["modo"] == "uc" and r["casas"] == 20 * 4 * 3 + 1
    assert r["posicao_pelo_transformador"] == 1
    c = Cidade.de_csv(saida)
    assert len(c.areas("transformador")) == 20 and len(c.areas("alimentador")) == 4
    assert c.pai["transformador"]["TR7"] == "CTMT1"
    assert all(q.startswith("Q-") for q in c.areas("quadra"))
    # UCs do mesmo poste são espalhadas (nenhuma empilhada) e ficam a poucos metros dele
    p0 = c.casas[0]
    assert all(distancia_m(p0.lat, p0.lon, c.casas[i].lat, c.casas[i].lon) < 300 for i in c.areas("transformador")[p0.idTransformador])
    with open(saida) as f:
        linhas = list(csv.DictReader(f))
    assert len({(x["lat"], x["lon"]) for x in linhas}) == len(linhas)  # nenhuma empilhada


def test_modo_transformador_usa_contagem(gdb, tmp_path):
    saida = tmp_path / "base_t.csv"
    r = preparar(gdb, saida, MUN_UBERLANDIA, "transformador", 100.0, 12.0, 60.0, 20, None, 42)
    c = Cidade.de_csv(saida)
    assert r["modo"] == "transformador" and len(c.areas("transformador")["TR3"]) == 12
    assert len(c.areas("transformador")["TR0"]) == 13  # 12 + a UC sem poste


def test_max_casas_amostra_por_trafo_inteiro(gdb, tmp_path):
    r = preparar(gdb, tmp_path / "b.csv", MUN_UBERLANDIA, "uc", 100.0, 12.0, 60.0, 20, 100, 42)
    c = Cidade.de_csv(tmp_path / "b.csv")
    assert r["casas"] <= 100
    assert all(len(v) in (12, 13) for v in c.areas("transformador").values())

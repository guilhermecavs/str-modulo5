#!/usr/bin/env python3
"""Gera docs/relatorio_tecnico.docx: mesmo conteúdo do PDF, com capa, sumário e listas em ABNT.

Os diagramas Mermaid viram imagens pelo Chrome e o resto sai do pandoc; depois ajusta o XML (estilos,
larguras das tabelas, sumário, cabeçalho). Os números de página do sumário vêm de uma renderização no
LibreOffice e ficam como campos: o Word recalcula ao abrir, se você aceitar atualizar os campos.

    uv run --with pillow --with lxml python scripts/gerar_docx.py
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from lxml import etree
from PIL import Image, ImageChops

RAIZ = Path(__file__).resolve().parents[1]
MD = RAIZ / "docs" / "relatorio_tecnico.md"
SAIDA = RAIZ / "docs" / "relatorio_tecnico.docx"
CHROME = os.environ.get("CHROME", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
SOFFICE = os.environ.get("SOFFICE", shutil.which("soffice") or "/Applications/LibreOffice.app/Contents/MacOS/soffice")
LARGURA = 9071                 # 16 cm em dxa
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = {"w": W}
q = lambda t: f"{{{W}}}{t}"
TITULO_CURTO = "TR-05 – Módulo 5: CEP de causas raízes e gerador de eventos geográficos"
SECAO_FRONTAL = ('<w:p><w:pPr><w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
                 '<w:pgMar w:top="1701" w:right="1134" w:bottom="1134" w:left="1701" w:header="1020" w:footer="567" w:gutter="0"/>'
                 '<w:pgNumType w:start="0"/></w:sectPr></w:pPr></w:p>')

MERMAID = """<!doctype html><meta charset="utf-8"><body style="margin:20px;background:#fff">
<div class="mermaid" id="d"></div>
<script src="https://cdn.jsdelivr.net/npm/mermaid@10.9.1/dist/mermaid.min.js"
  integrity="sha384-WmdflGW9aGfoBdHc4rRyWzYuAjEmDwMdGdiPNacbwfGKxBW/SO6guzuQ76qjnSlr" crossorigin="anonymous"></script>
<script>document.getElementById("d").textContent = {texto};
mermaid.initialize({{startOnLoad:false, theme:"neutral", securityLevel:"strict", fontFamily:"Helvetica, Arial, sans-serif",
 themeVariables:{{xyChart:{{plotColorPalette:"#333333", backgroundColor:"#ffffff"}}}},
 flowchart:{{htmlLabels:true,useMaxWidth:false}}, state:{{useMaxWidth:false}}, sequence:{{useMaxWidth:false}},
 gantt:{{useMaxWidth:false}}, xyChart:{{useMaxWidth:false}}}});
mermaid.run({{querySelector:".mermaid"}});</script>"""


def diagrama(texto: str, png: Path) -> None:
    import json
    html = png.with_suffix(".html")
    html.write_text(MERMAID.format(texto=json.dumps(texto)), encoding="utf-8")
    subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=2",
                    "--window-size=1500,2400", "--virtual-time-budget=9000", f"--screenshot={png}", html.as_uri()],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    im = Image.open(png).convert("RGB")
    caixa = ImageChops.difference(im, Image.new("RGB", im.size, "white")).getbbox()
    if caixa is None:
        raise SystemExit(f"diagrama em branco: {texto[:60]}")
    im.crop((max(caixa[0] - 8, 0), max(caixa[1] - 8, 0), caixa[2] + 8, caixa[3] + 8)).save(png)


def imagem(png: Path, escala_px_cm: float, alt_max_cm: float = 19.0) -> str:
    l, a = Image.open(png).size
    largura = min(16.0, l / escala_px_cm)
    if a * largura / l > alt_max_cm:
        largura = alt_max_cm * l / a
    return f'![]({png}){{width={largura:.2f}cm}}'


def bloco(estilo: str, texto: str) -> str:
    return f'\n::: {{custom-style="{estilo}"}}\n{texto}\n:::\n'


def preparar(pasta: Path) -> str:
    md = MD.read_text(encoding="utf-8")
    versao = re.search(r"Versão ([\d.]+)", md)[1]
    md = re.sub(r"\A# .*?\n\n\*\*Documento TR-05.*?\n.*?\n", "", md, flags=re.S)
    md = re.sub(r"^---\s*$", "", md, flags=re.M)

    n = [0]
    def trocar_mermaid(m):
        n[0] += 1
        png = pasta / f"diagrama_{n[0]}.png"
        diagrama(m[1], png)
        return bloco("Figura", imagem(png, 75))
    md = re.sub(r"```mermaid\n(.*?)```", trocar_mermaid, md, flags=re.S)

    def trocar_imagem(m):
        png = (RAIZ / "docs" / m[2]).resolve()
        return (bloco("Legenda", legenda(m[1])) + bloco("Figura", imagem(png, 40, 14)) +
                bloco("Fonte da figura", "Fonte: elaborado pelo autor, com mapa base do OpenStreetMap."))
    md = re.sub(r"^!\[((?:Figura).*?)\]\((.*?)\)(\{.*?\})?\s*$", trocar_imagem, md, flags=re.M)

    md = re.sub(r"^\*((?:Figura|Tabela) .*?)\*\s*$", lambda m: bloco("Legenda", legenda(m[1])), md, flags=re.M)
    md = re.sub(r'(custom-style="Legenda"\}\n\*\*Figura.*?:::\n\s*::: \{custom-style="Figura"\}\n.*?\n:::\n)(?!\s*::: \{custom-style="Fonte)',
                lambda m: m[1] + bloco("Fonte da figura", "Fonte: elaborado pelo autor."), md, flags=re.S)

    capa = "".join([
        bloco("Capa logo", f"![]({RAIZ / 'docs/img/logo_ufu.png'}){{width=6.2cm}}"),
        bloco("Capa instituicao", "UNIVERSIDADE FEDERAL DE UBERLÂNDIA"),
        bloco("Capa unidade", "Faculdade de Engenharia Elétrica"),
        bloco("Capa unidade", "Curso de Graduação em Engenharia de Computação"),
        bloco("Capa titulo", "Módulo 5: CEP de causas raízes e gerador de eventos geográficos"),
        bloco("Capa subtitulo", f"Reporte técnico TR-05, versão {versao}"),
        bloco("Capa autoria", "Relatório do trabalho final da disciplina de Sistemas em Tempo Real."),
        bloco("Capa autor", "**Autor:** Guilherme Carvalho Santos – 12421ECP020"),
        bloco("Capa autor", "**Professor:** Prof. Alan Petrônio Pinheiro"),
        bloco("Capa local", "Uberlândia, novembro de 2026"),
        bloco("Titulo pre", "Folha de dados do documento"),
    ])
    frente, resto = md.split("# RESUMO GERAL", 1)
    frente = re.sub(r"^## (.*)$", lambda m: bloco("Subtitulo ficha", m[1]), frente, flags=re.M)  # fora do sumário
    secao = f"\n```{{=openxml}}\n{SECAO_FRONTAL}\n```\n"
    return (capa + frente + bloco("Titulo pre", "Sumário") + "\n@@SUMARIO@@\n" +
            bloco("Titulo pre", "Lista de figuras") + "\n@@FIGURAS@@\n" +
            bloco("Titulo pre", "Lista de tabelas") + "\n@@TABELAS@@\n" + secao + "# RESUMO GERAL" + resto)


def legenda(t: str) -> str:
    tipo, _, resto = t.partition(" – ")
    return f"**{tipo}** – {resto}"


ESTILOS = {
    "BodyText": ('paragraph', 'Body Text', '<w:spacing w:before="0" w:after="100" w:line="360" w:lineRule="auto"/><w:ind w:firstLine="709"/><w:jc w:val="both"/>', ''),
    "FirstParagraph": ('paragraph', 'First Paragraph', '<w:spacing w:before="0" w:after="100" w:line="360" w:lineRule="auto"/><w:ind w:firstLine="709"/><w:jc w:val="both"/>', ''),
    "Compact": ('paragraph', 'Compact', '<w:spacing w:before="40" w:after="40" w:line="360" w:lineRule="auto"/><w:jc w:val="both"/>', ''),
    "Heading1": ('paragraph', 'heading 1', '<w:keepNext/><w:pageBreakBefore/><w:pBdr><w:bottom w:val="single" w:sz="12" w:space="6" w:color="000000"/></w:pBdr><w:spacing w:before="0" w:after="360"/><w:outlineLvl w:val="0"/>', '<w:b/><w:caps/><w:color w:val="000000"/><w:sz w:val="30"/>'),
    "Heading2": ('paragraph', 'heading 2', '<w:keepNext/><w:spacing w:before="400" w:after="140"/><w:outlineLvl w:val="1"/>', '<w:b/><w:color w:val="000000"/><w:sz w:val="26"/>'),
    "Heading3": ('paragraph', 'heading 3', '<w:keepNext/><w:spacing w:before="300" w:after="100"/><w:outlineLvl w:val="2"/>', '<w:b/><w:color w:val="000000"/><w:sz w:val="24"/>'),
    "Heading4": ('paragraph', 'heading 4', '<w:keepNext/><w:spacing w:before="240" w:after="100"/><w:outlineLvl w:val="3"/>', '<w:i/><w:color w:val="000000"/><w:sz w:val="24"/>'),
    "SourceCode": ('paragraph', 'Source Code', '<w:keepLines/><w:pBdr><w:left w:val="single" w:sz="12" w:space="8" w:color="000000"/></w:pBdr><w:shd w:val="clear" w:color="auto" w:fill="F4F4F4"/><w:spacing w:before="120" w:after="200" w:line="264" w:lineRule="auto"/>', '<w:rFonts w:ascii="Courier New" w:hAnsi="Courier New" w:cs="Courier New"/><w:sz w:val="17"/>'),
    "Legenda": ('paragraph', 'Legenda', '<w:keepNext/><w:spacing w:before="280" w:after="80" w:line="252" w:lineRule="auto"/>', '<w:sz w:val="21"/>'),
    "Figura": ('paragraph', 'Figura', '<w:keepNext/><w:spacing w:before="60" w:after="60"/><w:jc w:val="center"/>', ''),
    "Fontedafigura": ('paragraph', 'Fonte da figura', '<w:spacing w:before="60" w:after="280"/>', '<w:sz w:val="20"/>'),
    "TabelaTexto": ('paragraph', 'Tabela texto', '<w:spacing w:before="0" w:after="0" w:line="240" w:lineRule="auto"/>', '<w:sz w:val="19"/>'),
    "TabelaLarga": ('paragraph', 'Tabela larga', '<w:spacing w:before="0" w:after="0" w:line="240" w:lineRule="auto"/>', '<w:sz w:val="16"/>'),
    "Subtituloficha": ('paragraph', 'Subtitulo ficha', '<w:keepNext/><w:spacing w:before="320" w:after="100"/>', '<w:b/><w:sz w:val="26"/>'),
    "Capalogo": ('paragraph', 'Capa logo', '<w:spacing w:before="0" w:after="360"/><w:jc w:val="center"/>', ''),
    "Capainstituicao": ('paragraph', 'Capa instituicao', '<w:spacing w:before="0" w:after="60"/><w:jc w:val="center"/>', '<w:b/><w:sz w:val="26"/>'),
    "Capaunidade": ('paragraph', 'Capa unidade', '<w:spacing w:before="0" w:after="0"/><w:jc w:val="center"/>', ''),
    "Capatitulo": ('paragraph', 'Capa titulo', '<w:pBdr><w:top w:val="single" w:sz="12" w:space="16" w:color="000000"/></w:pBdr><w:spacing w:before="2200" w:after="120"/><w:jc w:val="center"/>', '<w:b/><w:sz w:val="40"/>'),
    "Capasubtitulo": ('paragraph', 'Capa subtitulo', '<w:pBdr><w:bottom w:val="single" w:sz="4" w:space="16" w:color="000000"/></w:pBdr><w:spacing w:before="0" w:after="2000"/><w:jc w:val="center"/>', '<w:sz w:val="26"/>'),
    "Capaautoria": ('paragraph', 'Capa autoria', '<w:spacing w:before="0" w:after="120"/><w:ind w:left="3969"/>', '<w:sz w:val="23"/>'),
    "Capaautor": ('paragraph', 'Capa autor', '<w:spacing w:before="0" w:after="120"/><w:ind w:left="3969"/>', '<w:sz w:val="23"/>'),
    "Capalocal": ('paragraph', 'Capa local', '<w:spacing w:before="2200" w:after="0"/><w:jc w:val="center"/>', ''),
    "Titulopre": ('paragraph', 'Titulo pre', '<w:keepNext/><w:pageBreakBefore/><w:spacing w:before="0" w:after="360"/><w:jc w:val="center"/>', '<w:b/><w:caps/><w:sz w:val="28"/>'),
    "TOC1": ('paragraph', 'toc 1', f'<w:tabs><w:tab w:val="right" w:leader="dot" w:pos="{LARGURA}"/></w:tabs><w:spacing w:before="110" w:after="0"/>', '<w:b/><w:sz w:val="23"/>'),
    "TOC2": ('paragraph', 'toc 2', f'<w:tabs><w:tab w:val="right" w:leader="dot" w:pos="{LARGURA}"/></w:tabs><w:spacing w:before="20" w:after="0"/><w:ind w:left="340"/>', '<w:sz w:val="23"/>'),
    "TOC3": ('paragraph', 'toc 3', f'<w:tabs><w:tab w:val="right" w:leader="dot" w:pos="{LARGURA}"/></w:tabs><w:spacing w:before="0" w:after="0"/><w:ind w:left="680"/>', '<w:sz w:val="21"/>'),
    "ListaItem": ('paragraph', 'Lista item', f'<w:tabs><w:tab w:val="right" w:leader="dot" w:pos="{LARGURA}"/></w:tabs><w:spacing w:before="80" w:after="0"/><w:ind w:right="567"/>', '<w:sz w:val="22"/>'),
}


def ajustar_estilos(xml: bytes) -> bytes:
    raiz = etree.fromstring(xml)
    padroes = raiz.find("w:docDefaults/w:rPrDefault/w:rPr", NS)
    for f in padroes.findall("w:rFonts", NS) + padroes.findall("w:sz", NS) + padroes.findall("w:szCs", NS):
        padroes.remove(f)
    padroes.insert(0, etree.fromstring(f'<w:rFonts xmlns:w="{W}" w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:eastAsia="Times New Roman" w:cs="Times New Roman"/>'))
    padroes.append(etree.fromstring(f'<w:sz xmlns:w="{W}" w:val="24"/>'))
    for ident, (tipo, nome, ppr, rpr) in ESTILOS.items():
        velho = raiz.find(f"w:style[@w:styleId='{ident}']", NS)
        if velho is not None:
            raiz.remove(velho)
        rpr = rpr or ""
        raiz.append(etree.fromstring(
            f'<w:style xmlns:w="{W}" w:type="{tipo}" w:styleId="{ident}"><w:name w:val="{nome}"/><w:basedOn w:val="Normal"/>'
            f'<w:qFormat/><w:pPr>{ppr}</w:pPr><w:rPr>{rpr}</w:rPr></w:style>'))
    for ident, cor in (("Hyperlink", "000000"), ("VerbatimChar", None)):
        e = raiz.find(f"w:style[@w:styleId='{ident}']", NS)
        if e is None:
            continue
        r = e.find("w:rPr", NS)
        for c in list(r):
            r.remove(c)
        if ident == "VerbatimChar":
            r.append(etree.fromstring(f'<w:rFonts xmlns:w="{W}" w:ascii="Courier New" w:hAnsi="Courier New" w:cs="Courier New"/>'))
            r.append(etree.fromstring(f'<w:sz xmlns:w="{W}" w:val="20"/>'))
        else:
            r.append(etree.fromstring(f'<w:color xmlns:w="{W}" w:val="{cor}"/>'))
    return etree.tostring(raiz, xml_declaration=True, encoding="UTF-8", standalone=True)


def texto_de(e) -> str:
    return "".join(t.text or "" for t in e.iter(q("t")))


def ajustar_tabela(t, larga_min: int = 9) -> None:
    linhas = t.findall("w:tr", NS)
    n = len(linhas[0].findall("w:tc", NS))
    tam, palavra = [0] * n, [1] * n
    for tr in linhas:
        for i, tc in enumerate(tr.findall("w:tc", NS)):
            s = texto_de(tc)
            tam[i] += len(s)
            palavra[i] = max(palavra[i], min(max((len(p) for p in re.split(r"[\s/]+", s)), default=1), 24))
    larga = n >= larga_min
    letra = 72 if larga else 96
    minimo = [p * letra + 170 for p in palavra]
    sobra = LARGURA - sum(minimo)
    if sobra >= 0:
        soma = sum(x ** .75 for x in tam) or 1
        col = [m + sobra * x ** .75 / soma for m, x in zip(minimo, tam)]
    else:
        col = [m * LARGURA / sum(minimo) for m in minimo]
    col = [int(c) for c in col]
    col[-1] += LARGURA - sum(col)

    pr = t.find("w:tblPr", NS)
    for c in list(pr):
        pr.remove(c)
    for x in (f'<w:tblW xmlns:w="{W}" w:w="{LARGURA}" w:type="dxa"/>',
              f'<w:tblBorders xmlns:w="{W}"><w:top w:val="single" w:sz="12" w:space="0" w:color="000000"/>'
              '<w:bottom w:val="single" w:sz="12" w:space="0" w:color="000000"/>'
              '<w:insideH w:val="single" w:sz="2" w:space="0" w:color="BDBDBD"/></w:tblBorders>',
              f'<w:tblLayout xmlns:w="{W}" w:type="fixed"/>',
              f'<w:tblCellMar xmlns:w="{W}"><w:top w:w="50" w:type="dxa"/><w:left w:w="70" w:type="dxa"/>'
              '<w:bottom w:w="50" w:type="dxa"/><w:right w:w="70" w:type="dxa"/></w:tblCellMar>'):
        pr.append(etree.fromstring(x))
    grade = t.find("w:tblGrid", NS)
    for c in list(grade):
        grade.remove(c)
    for c in col:
        etree.SubElement(grade, q("gridCol")).set(q("w"), str(c))
    for li, tr in enumerate(linhas):
        tp = tr.find("w:trPr", NS)
        if tp is None:
            tp = etree.Element(q("trPr"))
            tr.insert(0, tp)
        etree.SubElement(tp, q("cantSplit"))
        for i, tc in enumerate(tr.findall("w:tc", NS)):
            tcp = tc.find("w:tcPr", NS)
            if tcp is None:
                tcp = etree.Element(q("tcPr"))
                tc.insert(0, tcp)
            for c in list(tcp):
                tcp.remove(c)
            w = etree.SubElement(tcp, q("tcW"))
            w.set(q("w"), str(col[i]))
            w.set(q("type"), "dxa")
            if li == 0:
                tcp.append(etree.fromstring(f'<w:tcBorders xmlns:w="{W}"><w:bottom w:val="single" w:sz="6" w:space="0" w:color="000000"/></w:tcBorders>'))
            for p in tc.iter(q("p")):
                ppr = p.find("w:pPr", NS)
                if ppr is None:
                    ppr = etree.Element(q("pPr"))
                    p.insert(0, ppr)
                for c in ppr.findall("w:pStyle", NS):
                    ppr.remove(c)
                s = etree.Element(q("pStyle"))
                s.set(q("val"), "TabelaLarga" if larga else "TabelaTexto")
                ppr.insert(0, s)
                for r in p.iter(q("r")):
                    rp = r.find("w:rPr", NS)
                    if rp is None:
                        rp = etree.Element(q("rPr"))
                        r.insert(0, rp)
                    codigo = rp.find("w:rStyle", NS) is not None
                    if li == 0 and rp.find("w:b", NS) is None:
                        etree.SubElement(rp, q("b"))
                    if codigo:
                        etree.SubElement(rp, q("sz")).set(q("val"), "14" if larga else "16")
    prox = t.getnext()
    if prox is not None and prox.tag == q("p"):
        ppr = prox.find("w:pPr", NS)
        if ppr is None:
            ppr = etree.Element(q("pPr"))
            prox.insert(0, ppr)
        if ppr.find("w:pStyle", NS) is None or ppr.find("w:pStyle", NS).get(q("val")) in ("BodyText", "FirstParagraph", "Compact"):
            sp = etree.SubElement(ppr, q("spacing"))
            sp.set(q("before"), "240")


def item(estilo: str, ancora: str, rotulo: str, pagina, ini: str = "", fim: str = "", campo: bool = False) -> str:
    rotulo = escape(rotulo)
    if campo:
        num = (f'<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText xml:space="preserve"> PAGEREF {ancora} \\h </w:instrText></w:r>'
               f'<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>{pagina}</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r>')
    else:
        num = f"<w:r><w:t>{pagina}</w:t></w:r>"
    return (f'<w:p xmlns:w="{W}"><w:pPr><w:pStyle w:val="{estilo}"/></w:pPr>{ini}'
            f'<w:hyperlink w:anchor="{ancora}" w:history="1"><w:r><w:t xml:space="preserve">{rotulo}</w:t></w:r><w:r><w:tab/></w:r>{num}</w:hyperlink>{fim}</w:p>')


def ajustar_documento(xml: bytes, pags: dict[str, int] | None) -> tuple[bytes, list[tuple[str, str, int]]]:
    raiz = etree.fromstring(xml)
    corpo = raiz.find("w:body", NS)
    for t in corpo.iter(q("tbl")):
        ajustar_tabela(t)
    titulos, figuras, tabelas = [], [], []
    ids = iter(range(9000, 10000))
    def marcar(p, nome: str) -> None:
        i = str(next(ids))
        ini = etree.Element(q("bookmarkStart")); ini.set(q("id"), i); ini.set(q("name"), nome)
        fim = etree.Element(q("bookmarkEnd")); fim.set(q("id"), i)
        p.insert(1, ini); p.append(fim)
    for p in corpo.iter(q("p")):
        est = p.find("w:pPr/w:pStyle", NS)
        est = est.get(q("val")) if est is not None else ""
        m = re.fullmatch(r"Heading([123])", est)
        if m:
            nome = f"tit_{len(titulos) + 1}"
            titulos.append((int(m[1]), nome, texto_de(p)))
            marcar(p, nome)
        elif est == "Legenda":
            s = texto_de(p)
            lista = figuras if s.startswith("Figura") else tabelas
            nome = f"leg_{'f' if lista is figuras else 't'}{len(lista) + 1}"
            lista.append((nome, re.sub(r"(?<=[\w)])\.(\s.*)?$", "", s, count=1, flags=re.S)))
            marcar(p, nome)
    pg = lambda a: (pags or {}).get(a, 0)
    def trocar(marca: str, novos: list[str]) -> None:
        alvo = next(p for p in corpo.iter(q("p")) if texto_de(p).strip() == marca)
        pai = alvo.getparent()
        i = pai.index(alvo)
        pai.remove(alvo)
        for k, x in enumerate(novos):
            pai.insert(i + k, etree.fromstring(x))
    ini = ('<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText xml:space="preserve"> TOC \\o "1-3" \\h \\z \\u </w:instrText></w:r>'
           '<w:r><w:fldChar w:fldCharType="separate"/></w:r>')
    fim = '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
    trocar("@@SUMARIO@@", [item(f"TOC{n}", a, t, pg(a), ini if k == 0 else "", fim if k == len(titulos) - 1 else "")
                           for k, (n, a, t) in enumerate(titulos)])
    trocar("@@FIGURAS@@", [item("ListaItem", a, t, pg(a), campo=True) for a, t in figuras])
    trocar("@@TABELAS@@", [item("ListaItem", a, t, pg(a), campo=True) for a, t in tabelas])
    sec = corpo.findall("w:sectPr", NS)[-1]
    for c in list(sec):
        sec.remove(c)
    for x in (f'<w:headerReference xmlns:w="{W}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" w:type="default" r:id="rIdCabecalho"/>',
              f'<w:pgSz xmlns:w="{W}" w:w="11906" w:h="16838"/>',
              f'<w:pgMar xmlns:w="{W}" w:top="1701" w:right="1134" w:bottom="1134" w:left="1701" w:header="1020" w:footer="567" w:gutter="0"/>'):
        sec.append(etree.fromstring(x))
    marcas = [(a, t, 0) for _, a, t in titulos] + [(a, t, 0) for a, t in figuras + tabelas]
    return etree.tostring(raiz, xml_declaration=True, encoding="UTF-8", standalone=True), marcas


CABECALHO = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:hdr xmlns:w="{W}"><w:p><w:pPr><w:pBdr><w:bottom w:val="single" w:sz="4" w:space="3" w:color="000000"/></w:pBdr>
<w:tabs><w:tab w:val="right" w:pos="{LARGURA}"/></w:tabs><w:spacing w:before="0" w:after="0"/></w:pPr>
<w:r><w:rPr><w:sz w:val="19"/></w:rPr><w:t>{TITULO_CURTO}</w:t></w:r><w:r><w:tab/></w:r>
<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>
<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>1</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r></w:p></w:hdr>'''


def montar(origem: Path, destino: Path, pags: dict[str, int] | None) -> list[tuple[str, str, int]]:
    with zipfile.ZipFile(origem) as z, zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as s:
        marcas = []
        for nome in z.namelist():
            dados = z.read(nome)
            if nome == "word/styles.xml":
                dados = ajustar_estilos(dados)
            elif nome == "word/document.xml":
                dados, marcas = ajustar_documento(dados, pags)
            elif nome == "word/_rels/document.xml.rels":
                dados = dados.replace(b"</Relationships>", b'<Relationship Id="rIdCabecalho" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="cabecalho.xml"/></Relationships>')
            elif nome == "[Content_Types].xml":
                for ext, tipo in ((b"png", b"image/png"), (b"jpg", b"image/jpeg")):
                    if b'Extension="%s"' % ext not in dados:
                        dados = re.sub(rb"(<Types[^>]*>)", rb'\1<Default Extension="%s" ContentType="%s"/>' % (ext, tipo), dados, count=1)
                dados = dados.replace(b"</Types>", b'<Override PartName="/word/cabecalho.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/></Types>')
            elif nome == "word/settings.xml":
                # a ordem dos elementos é fixada pelo esquema: updateFields vem antes de footnotePr/compat
                dados = re.sub(rb"(<w:footnotePr|<w:endnotePr|<w:compat)", rb'<w:updateFields w:val="true"/>\1', dados, count=1)
            s.writestr(nome, dados)
        s.writestr("word/cabecalho.xml", CABECALHO)
    return marcas


def paginas(docx: Path, marcas, pasta: Path) -> dict[str, int]:
    subprocess.run([SOFFICE, "--headless", "--convert-to", "pdf", "--outdir", str(pasta), str(docx)],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    pdf = pasta / (docx.stem + ".pdf")
    folhas = subprocess.run(["pdftotext", "-layout", str(pdf), "-"], capture_output=True, text=True).stdout.split("\f")
    norm = lambda s: re.sub(r"\s+", " ", s).casefold()
    folhas = [norm(f) for f in folhas]
    inicio = next(i for i, f in enumerate(folhas) if "resumo geral" in f and "lista de" not in f and "...." not in f)
    pags = {}
    for ancora, rotulo, _ in marcas:
        chave = norm(rotulo)[:45]
        for i in [*range(inicio, len(folhas)), *range(1, inicio)]:
            if chave in folhas[i]:
                pags[ancora] = i          # a capa é a folha 0
                break
        else:
            print(f"aviso: não achei {rotulo!r}", file=sys.stderr)
    return pags


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        pasta = Path(tmp)
        md = pasta / "relatorio.md"
        md.write_text(preparar(pasta), encoding="utf-8")
        bruto = pasta / "bruto.docx"
        subprocess.run(["pandoc", str(md), "-f", "markdown-yaml_metadata_block-implicit_figures+raw_attribute", "-t", "docx",
                        "--syntax-highlighting=none", f"--resource-path={RAIZ / 'docs'}", "-o", str(bruto)], check=True)
        pags = None
        for _ in range(3):
            marcas = montar(bruto, SAIDA, pags)
            novas = paginas(SAIDA, marcas, pasta)
            if novas == pags:
                break
            pags = novas
        montar(bruto, SAIDA, pags)
        shutil.copy(pasta / f"{SAIDA.stem}.pdf", Path(os.environ.get("PREVIA", pasta)) / "previa.pdf") if os.environ.get("PREVIA") else None
    print(f"gerado: {SAIDA} ({len(pags)} marcas com página)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

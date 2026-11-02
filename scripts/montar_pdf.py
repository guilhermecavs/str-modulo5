#!/usr/bin/env python3
"""Monta o PDF do relatório a partir do HTML do pandoc: capa, sumário, listas e cabeçalho.

O Chrome não numera páginas nem resolve referências de página, então são duas passagens: a primeira
imprime com sumário sem números e lê em que página caiu cada âncora; a segunda imprime com os
números certos. Depois carimba o cabeçalho (a capa não conta, como na ABNT) e adiciona os marcadores.

    python scripts/montar_pdf.py entrada.html saida.pdf
"""
from __future__ import annotations

import html
import io
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

CHROME = os.environ["CHROME"]
TITULO_CURTO = "TR-05 – Módulo 5: CEP de causas raízes e gerador de eventos geográficos"
FONTES_TIMES = ["/System/Library/Fonts/Supplemental/Times New Roman.ttf",
                "/usr/share/fonts/truetype/msttcorefonts/Times_New_Roman.ttf"]
FONTE_FIGURA = "Fonte: elaborado pelo autor."
FONTE_MAPA = "Fonte: elaborado pelo autor, com mapa base do OpenStreetMap."

CAPA = """<section class="capa">
  <img src="img/logo_ufu.png" alt="Logo da UFU">
  <div class="instituicao">UNIVERSIDADE FEDERAL DE UBERLÂNDIA</div>
  <div class="unidade">Faculdade de Engenharia Elétrica<br>Curso de Graduação em Engenharia de Computação</div>
  <div class="titulo"><strong>Módulo 5: CEP de causas raízes e gerador de eventos geográficos</strong>
    <span>Reporte técnico TR-05, versão {versao}</span></div>
  <div class="autoria">
    <p>Relatório do trabalho final da disciplina de Sistemas em Tempo Real.</p>
    <p><b>Autor:</b> Guilherme Carvalho Santos – 12421ECP020</p>
    <p><b>Professor:</b> Prof. Alan Petrônio Pinheiro</p>
  </div>
  <div class="local">Uberlândia, {data}</div>
</section>
"""


def texto(fragmento: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", fragmento)).strip()


def titulo_curto(legenda: str) -> str:
    """Só o título da legenda, sem as frases explicativas que vêm depois."""
    return re.sub(r"(?<=[\w)])\.(\s.*)?$", "", legenda, count=1, flags=re.S)


class Documento:
    def __init__(self, fonte_html: str):
        cabeca, corpo = fonte_html.split("<body>")
        corpo, self.rodape = corpo.split("</header>", 1)[1].rsplit("</body>", 1)
        self.cabeca = cabeca
        self.versao = re.search(r"Versão ([\d.]+)", corpo).group(1)
        corpo = re.sub(r"<h1[^>]*>.*?</h1>", "", corpo, count=1, flags=re.S)     # vai para a capa
        corpo = re.sub(r"<p><strong>Documento TR-05.*?</p>", "", corpo, count=1, flags=re.S)
        self.figuras: list[tuple[str, str]] = []
        self.tabelas: list[tuple[str, str]] = []
        corpo = self._legendas(self._imagens(corpo))
        corpo = re.sub(r"\b(R[FCTN])-(\d\d)\b", "\\1\u2011\\2", corpo)      # hífen que não quebra (RF-01)
        corpo = re.sub(r"<table.*?</table>", self._tabela, corpo, flags=re.S)
        inicio = corpo.index('<h1 id="resumo-geral"')
        self.ficha, self.texto = corpo[:inicio], corpo[inicio:]
        self.titulos = [(int(n), i, texto(t)) for n, i, t in
                        re.findall(r'<h([123]) id="([^"]+)"[^>]*>(.*?)</h\1>', self.texto, re.S)]

    @staticmethod
    def _tabela(m) -> str:
        """Tabela com muitas colunas: letra menor e quebra depois de "/" (ex.: 2.206/4.27/4.27)."""
        tabela = m[0]
        if tabela.count("<th") < 9:
            return tabela
        tabela = re.sub(r"(?<=[\d\s])/(?=[\d\s])", "/<wbr>", tabela)
        return tabela.replace("<table", '<table class="larga"', 1)

    @staticmethod
    def _imagens(corpo: str) -> str:
        """Legenda acima da imagem e fonte abaixo, como nas figuras do Mermaid."""
        def trocar(m):
            return (f'<p><em>{m[2]}</em></p><figure>{m[1]}</figure><p class="fonte">{FONTE_MAPA}</p>')
        return re.sub(r"<figure[^>]*>\s*(<img[^>]*>)\s*<figcaption[^>]*>(.*?)</figcaption>\s*</figure>",
                      trocar, corpo, flags=re.S)

    def _legendas(self, corpo: str) -> str:
        def trocar(m):
            tipo, resto = m[1], m[2]
            lista = self.figuras if tipo == "Figura" else self.tabelas
            ident = f"{tipo.lower()}-{len(lista) + 1}"
            completo = f"{tipo} {resto}"
            lista.append((ident, titulo_curto(texto(completo))))
            numero, _, descricao = resto.partition(" – ")
            return f'<p class="legenda" id="{ident}"><b>{tipo} {numero}</b> – {descricao}</p>'
        corpo = re.sub(r"<p><em>(Figura|Tabela) (.*?)</em></p>", trocar, corpo, flags=re.S)
        # figuras do Mermaid: a fonte vem logo depois do diagrama
        return re.sub(r'(<p class="legenda" id="figura-\d+">.*?</p>\s*<pre class="mermaid">.*?</pre>)',
                      rf'\1<p class="fonte">{FONTE_FIGURA}</p>', corpo, flags=re.S)

    def _sumario(self, pags: dict[str, int]) -> str:
        def item(ident, rotulo, classe):
            return (f'<li class="{classe}"><a href="#{ident}">{html.escape(rotulo)}</a><span class="pontos"></span>'
                    f'<span class="pag">{pags.get(ident, "")}</span></li>')
        s = ['<section class="pre"><div class="pre-titulo">Sumário</div><ul class="sumario">']
        s += [item(i, t, f"n{n}") for n, i, t in self.titulos]
        s.append("</ul></section>")
        for nome, itens in (("Lista de figuras", self.figuras), ("Lista de tabelas", self.tabelas)):
            s.append(f'<section class="pre"><div class="pre-titulo">{nome}</div><ul class="sumario lista">')
            s += [item(i, t, "n2") for i, t in itens]
            s.append("</ul></section>")
        return "\n".join(s)

    def montar(self, pags: dict[str, int], data: str) -> str:
        ficha = f'<section class="pre ficha"><div class="ficha-titulo">Folha de dados do documento</div>{self.ficha}</section>'
        return (f"{self.cabeca}<body>{CAPA.format(versao=self.versao, data=data)}{ficha}"
                f"{self._sumario(pags)}{self.texto}</body>{self.rodape}")


def imprimir(arquivo_html: Path, pdf: Path) -> None:
    subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                    "--virtual-time-budget=20000", "--run-all-compositor-stages-before-draw",
                    f"--print-to-pdf={pdf}", arquivo_html.resolve().as_uri()],
                   check=True, stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL)


def paginas_das_ancoras(pdf: Path) -> dict[str, int]:
    """Página de cada âncora, na numeração impressa (a capa é a folha 0)."""
    leitor = PdfReader(pdf)
    return {unquote(nome.lstrip("/")): leitor.get_destination_page_number(d)
            for nome, d in leitor.named_destinations.items()}


def cabecalhos(pdf: Path, primeira: int, marcadores: list[tuple[int, str, int]], titulo: str) -> None:
    fonte = next((f for f in FONTES_TIMES if Path(f).exists()), None)
    nome = "Times-Roman"
    if fonte:
        pdfmetrics.registerFont(TTFont("Times", fonte))
        nome = "Times"
    leitor = PdfReader(pdf)
    saida = PdfWriter(clone_from=leitor)
    largura, altura = A4
    for i, pagina in enumerate(saida.pages):
        if i < primeira:
            continue
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=A4)
        y = altura - 20 * mm
        c.setFont(nome, 9.5)
        c.drawString(30 * mm, y, TITULO_CURTO)
        c.setFont(nome, 12)
        c.drawRightString(largura - 20 * mm, y, str(i))
        c.setLineWidth(.5)
        c.line(30 * mm, y - 2 * mm, largura - 20 * mm, y - 2 * mm)
        c.save()
        buf.seek(0)
        pagina.merge_page(PdfReader(buf).pages[0])
    pais: dict[int, object] = {}
    for nivel, rotulo, folha in marcadores:
        pais[nivel] = saida.add_outline_item(rotulo, folha, parent=pais.get(nivel - 1))
    saida.add_metadata({"/Title": titulo, "/Author": "Guilherme Carvalho Santos"})
    saida.write(pdf)


def main() -> int:
    entrada, pdf = Path(sys.argv[1]), Path(sys.argv[2])
    doc = Documento(entrada.read_text(encoding="utf-8"))
    data = sys.argv[3] if len(sys.argv) > 3 else "novembro de 2026"
    pags: dict[str, int] = {}
    for _ in range(3):      # o número de páginas do sumário não muda, mas confere até estabilizar
        entrada.write_text(doc.montar(pags, data), encoding="utf-8")
        imprimir(entrada, pdf)
        novas = paginas_das_ancoras(pdf)
        if novas == pags:
            break
        pags = novas
    else:
        raise SystemExit("o sumário não estabilizou")
    faltando = [i for _, i, _ in doc.titulos if i not in pags] + [i for i, _ in doc.figuras + doc.tabelas if i not in pags]
    if faltando:
        raise SystemExit(f"âncoras sem página: {faltando}")
    marcadores = [(n, t, pags[i]) for n, i, t in doc.titulos]
    cabecalhos(pdf, pags["resumo-geral"], marcadores, "TR-05 – Módulo 5: CEP de causas raízes e gerador de eventos geográficos")
    print(f"{len(PdfReader(pdf).pages)} páginas, {len(doc.titulos)} títulos, {len(doc.figuras)} figuras, {len(doc.tabelas)} tabelas")
    return 0


if __name__ == "__main__":
    sys.exit(main())

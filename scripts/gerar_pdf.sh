#!/usr/bin/env bash
# Gera docs/relatorio_tecnico.pdf a partir de docs/relatorio_tecnico.md.
# Precisa de: pandoc e Google Chrome (ou Chromium). Diagramas Mermaid e fórmulas (KaTeX)
# são renderizados pelo próprio Chrome antes de imprimir.
# Uso: scripts/gerar_pdf.sh [arquivo.md]   (o .md precisa estar em docs/, ao lado de estilo_pdf.css)
set -euo pipefail
cd "$(dirname "$0")/.."
MD="${1:-docs/relatorio_tecnico.md}"
BASE="${MD%.md}"
HTML="$BASE.html"
PDF="$BASE.pdf"
CHROME="${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"
command -v "$CHROME" >/dev/null 2>&1 || CHROME="$(command -v google-chrome || command -v chromium || true)"
[[ -x "$CHROME" ]] || { echo "Chrome/Chromium não encontrado (defina CHROME=...)"; exit 1; }

pandoc "$MD" -f markdown-yaml_metadata_block -t html5 --standalone \
  --metadata title="TR-05 · Módulo 5 · CEP de causas raízes" \
  --katex=https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/ \
  --css estilo_pdf.css \
  --include-after-body docs/mermaid_pdf.html \
  -o "$HTML"

"$CHROME" --headless=new --disable-gpu --no-pdf-header-footer \
  --virtual-time-budget=20000 --run-all-compositor-stages-before-draw \
  --print-to-pdf="$PDF" "file://$PWD/$HTML" 2>/dev/null
echo "PDF gerado: $PDF"

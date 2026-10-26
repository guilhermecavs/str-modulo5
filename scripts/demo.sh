#!/usr/bin/env bash
# Sobe mock do 3 e o 5a em segundo plano (logs em logs/) e abre a CLI do 5b no terminal.
# Uso: scripts/demo.sh [--cenario]      (--cenario roda o roteiro config/cenarios/demo.yaml)
#      CONFIG=config/demo.yaml scripts/demo.sh
set -euo pipefail
cd "$(dirname "$0")/.."
CONFIG="${CONFIG:-config/demo.yaml}"
mkdir -p logs resultados
uv run str5-mock3 --config "$CONFIG" > logs/mock3.log 2>&1 &
MOCK=$!
uv run str5-cep --config "$CONFIG" --set log.formato=texto > logs/cep.log 2>&1 &
CEP=$!
trap 'kill $CEP $MOCK 2>/dev/null; wait 2>/dev/null' EXIT
sleep 1.5
echo "mock3 (pid $MOCK) e 5a (pid $CEP) rodando. Acompanhe em outro terminal:"
echo "  tail -f logs/mock3.log      # alarmes 103/2 chegando no módulo 3"
echo "  tail -f logs/cep.log        # métricas e decisões do CEP"
echo "  open resultados/mapa_alarmes.html   # alarmes (módulo 3)"
echo "  página do 5b: http://localhost:8050"
if [[ "${1:-}" == "--cenario" ]]; then
  uv run str5-gerador --config "$CONFIG" --web --abrir --cenario config/cenarios/demo.yaml
else
  uv run str5-gerador --config "$CONFIG" --web --abrir
fi

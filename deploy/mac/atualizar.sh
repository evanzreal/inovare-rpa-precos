#!/bin/bash
# Atualiza o codigo e reinicia SO o Python. O Chrome dedicado (e o login) NAO e tocado.
# Se pegar um ciclo em andamento, ele retoma do plano salvo (saidas/plano_localiza.csv).
set -euo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$REPO"
git pull --ff-only
.venv/bin/pip install -q -r requirements.txt
launchctl kickstart -k "gui/$(id -u)/com.inovare.precos-localiza"
echo "Atualizado. O login no Chrome dedicado continua de pe."

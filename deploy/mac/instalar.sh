#!/bin/bash
# Instala o servico da Localiza como LaunchAgent (sobe no login e reinicia sozinho se cair).
# Rodar UMA vez, no PC onde o servico vai viver -- nunca no Mac de desenvolvimento.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
ALVO="$HOME/Library/LaunchAgents/com.inovare.precos-localiza.plist"
[ -x "$REPO/.venv/bin/python" ] || { echo "Falta o venv: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt"; exit 1; }
[ -f "$REPO/.env" ] || { echo "Falta $REPO/.env (copie de .env.example e preencha)"; exit 1; }
mkdir -p "$REPO/saidas" "$HOME/Library/LaunchAgents"
sed "s|__REPO__|$REPO|g" "$REPO/deploy/mac/com.inovare.precos-localiza.plist" > "$ALVO"
launchctl bootout "gui/$(id -u)/com.inovare.precos-localiza" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$ALVO"
echo "Servico instalado. Acompanhe: tail -f $REPO/saidas/servico.log"

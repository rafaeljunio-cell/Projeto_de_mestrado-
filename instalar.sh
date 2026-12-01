#!/usr/bin/env bash
# Instala o pipeline (uma vez só) no Mac ou Linux.
set -e
cd "$(dirname "$0")/pipeline"
python3 -m pip install -r requirements.txt
command -v ollama >/dev/null || { echo "Instale o Ollama: https://ollama.com/download"; exit 1; }
ollama pull llama3.1:8b
echo "Pronto. Edite pipeline/config.yaml com a pasta do Google Drive e rode ./rodar_extracao.sh"

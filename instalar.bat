@echo off
chcp 65001 >nul
echo === Instalando o pipeline de extracao (uma vez so) ===
cd /d "%~dp0pipeline"
where py >nul 2>nul && (set PY=py) || (set PY=python)
%PY% -m pip install -r requirements.txt
if errorlevel 1 (
  echo.
  echo Nao consegui instalar. Confira se o Python esta instalado: https://www.python.org/downloads/
  echo Na instalacao, marque a opcao "Add Python to PATH".
  pause & exit /b 1
)
echo.
echo === Baixando os modelos Llama e Qwen (cerca de 10 GB, so na primeira vez) ===
where ollama >nul 2>nul || (
  echo O Ollama nao esta instalado. Baixe em https://ollama.com/download e rode este arquivo de novo.
  pause & exit /b 1
)
ollama pull llama3.1:8b
ollama pull qwen2.5:7b
echo.
echo Pronto. Agora edite pipeline\config.yaml com a pasta do Google Drive e use rodar_extracao.bat
pause

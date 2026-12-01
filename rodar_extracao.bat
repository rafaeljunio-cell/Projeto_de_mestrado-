@echo off
chcp 65001 >nul
cd /d "%~dp0pipeline"
where py >nul 2>nul && (set PY=py) || (set PY=python)
%PY% -m sorf_pipeline run %*
echo.
pause

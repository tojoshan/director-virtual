@echo off
cd /d "%~dp0"
echo Iniciando Director Virtual con acceso en LAN (compatible mobile)...
uv run director-virtual serve --lan --port 8765
pause

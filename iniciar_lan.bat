@echo off
setlocal
cd /d "%~dp0"
if "%DIRECTOR_PORT%"=="" set "DIRECTOR_PORT=8765"
echo Iniciando Director Virtual con acceso en LAN (compatible mobile) en puerto %DIRECTOR_PORT%...
uv run director-virtual serve --lan --port %DIRECTOR_PORT%
pause

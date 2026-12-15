@echo off
setlocal
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
cd /d "%ROOT%"
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$root = $env:ROOT;" ^
  "$envFile = Join-Path $root '.env';" ^
  "if (Test-Path $envFile) { Get-Content $envFile | ForEach-Object { if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)=(.*)$') { if (-not (Test-Path ('Env:' + $matches[1]))) { Set-Item ('Env:' + $matches[1]) $matches[2].Trim() } } } };" ^
  "$port = if ($env:DIRECTOR_PORT -match '^\d+$') { [int]$env:DIRECTOR_PORT } else { 8765 };" ^
  "$stopped = @();" ^
  "$pidFile = Join-Path $root 'out\director_web.pid';" ^
  "if (Test-Path $pidFile) { $wpid = (Get-Content $pidFile -Raw).Trim(); if ($wpid -match '^\d+$') { $pr = Get-Process -Id ([int]$wpid) -ErrorAction SilentlyContinue; if ($pr) { Stop-Process -Id $pr.Id -Force; $stopped += ('director-virtual:' + $pr.Id) } }; Remove-Item $pidFile -Force -ErrorAction SilentlyContinue };" ^
  "$owner = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty OwningProcess;" ^
  "if ($owner) { Stop-Process -Id $owner -Force -ErrorAction SilentlyContinue; $stopped += ('port' + $port + ':' + $owner) };" ^
  "Get-Process llama-server -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.Id -Force; $stopped += ('llama-server:' + $_.Id) };" ^
  "if ($stopped.Count -eq 0) { Write-Output 'ALREADY_STOPPED' } else { Write-Output ('STOPPED ' + ($stopped -join ', ')) }"

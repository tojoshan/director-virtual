@echo off
setlocal
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
cd /d "%ROOT%"
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ErrorActionPreference = 'Stop';" ^
  "$root = $env:ROOT;" ^
  "$envFile = Join-Path $root '.env';" ^
  "if (Test-Path $envFile) { Get-Content $envFile | ForEach-Object { if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)=(.*)$') { if (-not (Test-Path ('Env:' + $matches[1]))) { Set-Item ('Env:' + $matches[1]) $matches[2].Trim() } } } };" ^
  "$port = if ($env:DIRECTOR_PORT -match '^\d+$') { [int]$env:DIRECTOR_PORT } else { 8765 };" ^
  "$lanIp = $env:DIRECTOR_LAN_HOST;" ^
  "if (-not $lanIp) { $lanIp = (Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' -and $_.PrefixOrigin -ne 'WellKnown' } | Select-Object -First 1 -ExpandProperty IPAddress) };" ^
  "if (-not $lanIp) { $lanIp = '127.0.0.1' };" ^
  "$existing = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1;" ^
  "if ($existing) { Write-Output ('ALREADY_RUNNING http://' + $lanIp + ':' + $port); exit 0 };" ^
  "$exe = Join-Path $root '.venv\Scripts\director-virtual.exe';" ^
  "if (-not (Test-Path $exe)) { throw 'No se encontro ' + $exe };" ^
  "$outDir = Join-Path $root 'out';" ^
  "New-Item -ItemType Directory -Force -Path $outDir | Out-Null;" ^
  "$p = Start-Process -FilePath $exe -ArgumentList 'serve','--lan','--port',\"$port\" -WorkingDirectory $root -WindowStyle Hidden -RedirectStandardOutput (Join-Path $outDir 'director_web.log') -RedirectStandardError (Join-Path $outDir 'director_web.err.log') -PassThru;" ^
  "Set-Content -Path (Join-Path $outDir 'director_web.pid') -Value $p.Id -Encoding ASCII;" ^
  "$ok = $false;" ^
  "for ($i = 0; $i -lt 20; $i++) { try { $r = Invoke-WebRequest ('http://127.0.0.1:' + $port + '/') -UseBasicParsing -TimeoutSec 1; if ($r.StatusCode -eq 200) { $ok = $true; break } } catch { Start-Sleep -Milliseconds 500 } };" ^
  "if ($ok) { Write-Output ('READY http://' + $lanIp + ':' + $port + ' (PID ' + $p.Id + ')'); exit 0 } else { Write-Output 'TIMEOUT'; exit 1 }"

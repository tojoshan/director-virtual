@echo off
setlocal
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ErrorActionPreference = 'Stop';" ^
  "$port = 8765;" ^
  "$existing = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1;" ^
  "if ($existing) { Write-Output ('ALREADY_RUNNING http://192.168.100.4:' + $port); exit 0 };" ^
  "$exe = 'X:\director\.venv\Scripts\director-virtual.exe';" ^
  "if (-not (Test-Path $exe)) { throw 'No se encontro ' + $exe };" ^
  "New-Item -ItemType Directory -Force -Path 'X:\director\out' | Out-Null;" ^
  "$p = Start-Process -FilePath $exe -ArgumentList 'serve','--lan','--port',\"$port\" -WorkingDirectory 'X:\director' -WindowStyle Hidden -RedirectStandardOutput 'X:\director\out\director_web.log' -RedirectStandardError 'X:\director\out\director_web.err.log' -PassThru;" ^
  "Set-Content -Path 'X:\director\out\director_web.pid' -Value $p.Id -Encoding ASCII;" ^
  "$ok = $false;" ^
  "for ($i = 0; $i -lt 20; $i++) { try { $r = Invoke-WebRequest ('http://127.0.0.1:' + $port + '/') -UseBasicParsing -TimeoutSec 1; if ($r.StatusCode -eq 200) { $ok = $true; break } } catch { Start-Sleep -Milliseconds 500 } };" ^
  "if ($ok) { Write-Output ('READY http://192.168.100.4:' + $port + ' (PID ' + $p.Id + ')'); exit 0 } else { Write-Output 'TIMEOUT'; exit 1 }"

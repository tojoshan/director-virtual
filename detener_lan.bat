@echo off
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$stopped = @();" ^
  "$pidFile = 'X:\director\out\director_web.pid';" ^
  "if (Test-Path $pidFile) { $wpid = (Get-Content $pidFile -Raw).Trim(); if ($wpid -match '^\d+$') { $pr = Get-Process -Id ([int]$wpid) -ErrorAction SilentlyContinue; if ($pr) { Stop-Process -Id $pr.Id -Force; $stopped += ('director-virtual:' + $pr.Id) } }; Remove-Item $pidFile -Force -ErrorAction SilentlyContinue };" ^
  "$owner = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty OwningProcess;" ^
  "if ($owner) { Stop-Process -Id $owner -Force -ErrorAction SilentlyContinue; $stopped += ('port8765:' + $owner) };" ^
  "Get-Process llama-server -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.Id -Force; $stopped += ('llama-server:' + $_.Id) };" ^
  "if ($stopped.Count -eq 0) { Write-Output 'ALREADY_STOPPED' } else { Write-Output ('STOPPED ' + ($stopped -join ', ')) }"

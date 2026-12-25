@echo off
rem Ask the running native SlimeVR server (Rebocap integration) to dump raw dongle frames.
rem Move a tracker right after starting this; dump goes to %TEMP%\rebocap_dump.txt
powershell -NoProfile -Command "try { Invoke-WebRequest -UseBasicParsing -Method Post 'http://127.0.0.1:21111/rebocap/dump?seconds=15' | Select-Object -ExpandProperty Content } catch { Write-Output $_.Exception.Message }"
echo Dump running for 15 seconds - move a tracker now.
timeout /t 16 >nul
echo Done. Raw dump: %TEMP%\rebocap_dump.txt

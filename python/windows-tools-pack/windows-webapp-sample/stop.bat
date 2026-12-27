@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

if not exist server.pid (
  echo サーバは起動していません（server.pid がありません）。
  pause
  exit /b 0
)

set /p PID=<server.pid
tasklist /FI "PID eq %PID%" 2>nul | find "%PID%" >nul
if errorlevel 1 (
  echo サーバは既に停止しています（古い server.pid を削除します）。
  del server.pid >nul 2>&1
  pause
  exit /b 0
)

echo サーバを停止しています（PID: %PID%）...
taskkill /PID %PID% /T /F >nul 2>&1
timeout /t 1 /nobreak >nul
del server.pid >nul 2>&1
echo 停止しました。
pause
exit /b 0

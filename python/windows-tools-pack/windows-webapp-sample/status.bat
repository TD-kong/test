@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
if not exist server.pid (
  echo 状態: 停止中（server.pid なし）
  pause
  exit /b 0
)
set /p PID=<server.pid
tasklist /FI "PID eq %PID%" 2>nul | find "%PID%" >nul
if errorlevel 1 (
  echo 状態: 停止中（古い server.pid が残っています）
) else (
  echo 状態: 起動中（PID: %PID%）
  powershell -NoProfile -Command "try { (Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 'http://127.0.0.1:8000/api/health').Content } catch { 'ヘルスチェック失敗' }"
)
pause
exit /b 0

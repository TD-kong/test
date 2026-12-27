@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set PORT=8001
set URL=http://127.0.0.1:%PORT%/

rem 既に起動しているか確認
if exist server.pid (
  set /p OLDPID=<server.pid
  tasklist /FI "PID eq %OLDPID%" 2>nul | find "%OLDPID%" >nul
  if not errorlevel 1 (
    echo サーバは既に起動しています（PID: %OLDPID%）。
    echo ブラウザを開きます: %URL%
    start "" "%URL%"
    pause
    exit /b 0
  )
  del server.pid >nul 2>&1
)

rem Python の確認（py ランチャー優先、なければ python）
set PYCMD=
where py >nul 2>&1 && set PYCMD=py -3
if not defined PYCMD (
  where python >nul 2>&1 && set PYCMD=python
)
if not defined PYCMD (
  echo [エラー] Python が見つかりません。
  echo Python 3.10 以上をインストールし、PATH に追加してください。
  pause
  exit /b 1
)

if not exist data mkdir data
if not exist uploads mkdir uploads
if not exist logs mkdir logs

echo サーバを起動しています...
powershell -NoProfile -Command "$p = Start-Process -FilePath 'cmd.exe' -ArgumentList '/c %PYCMD% app.py --port %PORT% >> logs\server.log 2>&1' -WindowStyle Minimized -PassThru; $p.Id | Out-File -Encoding ascii server.pid"

rem 起動待ち（最大10秒、ヘルスチェック）
set /a TRIES=0
:waitloop
set /a TRIES+=1
powershell -NoProfile -Command "try { (Invoke-WebRequest -UseBasicParsing -TimeoutSec 1 '%URL%api/health').StatusCode } catch { exit 1 }" >nul 2>&1
if not errorlevel 1 goto started
if %TRIES% geq 10 goto failed
timeout /t 1 /nobreak >nul
goto waitloop

:started
echo 起動しました: %URL%
echo 停止するには stop.bat を実行してください。
start "" "%URL%"
pause
exit /b 0

:failed
echo [エラー] サーバが起動しませんでした。
echo logs\server.log を確認してください（ポート %PORT% が使用中の可能性もあります）。
pause
exit /b 1

@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 両方のサーバを停止します...
start "stop windows-webapp-sample" cmd /c "windows-webapp-sample\stop.bat"
timeout /t 1 /nobreak >nul
start "stop sqlite-viewer" cmd /c "sqlite-viewer\stop.bat"
echo 停止指示を出しました。各ウィンドウを確認してください。
pause

@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo タスク管理サンプル（8000）とDBビューア（8001）を起動します...
start "windows-webapp-sample" cmd /c "windows-webapp-sample\start.bat"
timeout /t 2 /nobreak >nul
start "sqlite-viewer" cmd /c "sqlite-viewer\start.bat"
echo 起動指示を出しました。各ウィンドウとブラウザを確認してください。
pause

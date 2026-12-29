@echo off
chcp 65001 >nul
cd /d %~dp0
where pyw >nul 2>nul
if %errorlevel%==0 (
  start "" pyw -3 app.py
) else (
  where pythonw >nul 2>nul
  if %errorlevel%==0 (
    start "" pythonw app.py
  ) else (
    echo Python が見つかりません。Python 3.10 以上をインストールしてください。
    pause
  )
)

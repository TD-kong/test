@echo off
chcp 65001 >nul
cd /d %~dp0
if not exist logs mkdir logs

rem コンソール付きで起動する（起動できないときの原因確認用）。
where py >nul 2>nul
if errorlevel 1 goto try_python
py -3 app.py
set RC=%errorlevel%
if not "%RC%"=="0" pause
exit /b %RC%

:try_python
where python >nul 2>nul
if errorlevel 1 goto no_python
python app.py
set RC=%errorlevel%
if not "%RC%"=="0" pause
exit /b %RC%

:no_python
echo Python が見つかりません。Python 3.10 以上（tkinter 付き）をインストールしてください。
pause
exit /b 1

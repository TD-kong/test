@echo off
chcp 65001 >nul
cd /d %~dp0
if not exist logs mkdir logs

rem ---------------------------------------------------------------
rem コンソールなし起動 (pyw / pythonw) を試す。
rem ただし「コマンドが見つかる」だけでは不十分で、選ばれた
rem Python に tkinter が無い場合などは無言で失敗する。
rem そのため起動前に import tkinter が通るか実際に確認し、
rem 通らなければ次の候補、最後はコンソール起動へ切り替える。
rem 失敗理由は logs\run-error.log に残す。
rem ---------------------------------------------------------------

where pyw >nul 2>nul
if errorlevel 1 goto try_pythonw
echo [%date% %time%] pyw -3 で tkinter 確認 >> logs\run-error.log
pyw -3 -c "import tkinter" >> logs\run-error.log 2>&1
if errorlevel 1 goto try_pythonw
start "" pyw -3 app.py
exit /b 0

:try_pythonw
where pythonw >nul 2>nul
if errorlevel 1 goto fallback_console
echo [%date% %time%] pythonw で tkinter 確認 >> logs\run-error.log
pythonw -c "import tkinter" >> logs\run-error.log 2>&1
if errorlevel 1 goto fallback_console
start "" pythonw app.py
exit /b 0

:fallback_console
echo コンソールなし起動が使えないため、コンソール付きで起動します。
echo 理由は logs\run-error.log と logs\app.log を確認してください。
echo [%date% %time%] コンソール起動へフォールバック >> logs\run-error.log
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

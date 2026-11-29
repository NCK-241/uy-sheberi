@echo off
setlocal
pushd "%~dp0" || goto failed
set "PYTHONUTF8=1"
set "VENV_PY=.venv\Scripts\python.exe"

if exist "%VENV_PY%" goto run
where py >nul 2>nul
if not errorlevel 1 (
    py -3 -m venv .venv
    if not errorlevel 1 goto run
)
python -m venv .venv
if errorlevel 1 goto failed

:run
"%VENV_PY%" -c "import sys; assert sys.version_info >= (3, 10)" >nul 2>nul
if errorlevel 1 goto failed
"%VENV_PY%" start.py --install %*
if errorlevel 1 goto failed
popd
exit /b 0

:failed
echo.
echo Uy Sheberi could not start. Check Python 3.10+ and the message above.
pause
exit /b 1

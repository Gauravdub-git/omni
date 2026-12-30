@echo off
rem Installs or repairs Omni in this folder. Safe to run again.
setlocal
cd /d "%~dp0"
where python >nul 2>nul || (echo Python 3.11 or newer is needed. & pause & exit /b 1)
where npm >nul 2>nul || (echo Node.js is needed to build the dashboard. & pause & exit /b 1)
if not exist ".venv\Scripts\python.exe" python -m venv .venv || goto :failed
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt || goto :failed
pushd ui
call npm ci --no-fund --no-audit || (popd & goto :failed)
call npm run build || (popd & goto :failed)
popd
".venv\Scripts\python.exe" scripts\make_shortcut.py || goto :failed
echo.
echo Omni is ready. Double-click Omni in this folder.
if not "%1"=="/quiet" pause
exit /b 0
:failed
echo.
echo Setup did not finish. The message above says why.
if not "%1"=="/quiet" pause
exit /b 1

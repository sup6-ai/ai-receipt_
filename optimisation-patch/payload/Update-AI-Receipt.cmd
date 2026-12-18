@echo off
setlocal
cd /d "%~dp0"
set "WORKSPACE=%~1"
if not defined WORKSPACE set "WORKSPACE=%CD%"
echo Updating AI Receipt without changing device pairing or deleting database volumes...
where docker >nul 2>nul
if errorlevel 1 goto failed
where py >nul 2>nul
if errorlevel 1 goto failed
where code >nul 2>nul
if errorlevel 1 goto failed
py -3.12 integration\repair_workspace.py "%WORKSPACE%"
if errorlevel 1 goto failed
docker compose up -d --build
if errorlevel 1 goto failed
call code --install-extension "%~dp0ai-receipt-connect-0.2.5.vsix" --force
if errorlevel 1 goto failed
echo Update complete. Open VS Code in the repaired workspace normally.
exit /b 0
:failed
echo Update did not complete. Read the first error above. Docker Desktop and Python 3.12 must be available.
exit /b 1

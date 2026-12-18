@echo off
setlocal
cd /d "%~dp0backend"
if not exist ".venv\Scripts\python.exe" (
  py -3.12 -m venv .venv
  if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -m pip install -r requirements-local.txt
if errorlevel 1 goto failed
set "POSTGRES_PASSWORD="
set "REFERENCE_REFRESH=1"
set "REFERENCE_CACHE=%LOCALAPPDATA%\AIReceipt\reference\fx.json"
set "DATABASE_URL=sqlite:///./receipt.db"
echo Dashboard http://127.0.0.1:8000/
echo Swagger   http://127.0.0.1:8000/docs
".venv\Scripts\python.exe" -m uvicorn main:app --host 127.0.0.1 --port 8000
if errorlevel 1 goto failed
exit /b 0
:failed
echo Check the error above. Python 3.12 and the Windows py launcher are required.
pause
exit /b 1

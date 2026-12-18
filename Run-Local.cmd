@echo off
REM ============================================================================
REM File: Run-Local.cmd
REM Purpose in project:
REM   Local non-Docker development launcher for the AI Receipt backend on Windows.
REM Responsibilities:
REM   1. Ensure a Python 3.12 virtual environment exists inside backend\.venv.
REM   2. Install the lightweight local Python dependencies from requirements-local.txt.
REM   3. Configure environment variables so the backend uses local SQLite instead of PostgreSQL.
REM   4. Start the FastAPI/Uvicorn web server on 127.0.0.1:8000 and surface errors cleanly.
REM ============================================================================
REM Scope environment variable changes (POSTGRES_PASSWORD, DATABASE_URL) to this script only so the user's shell stays clean.
setlocal
REM Switch the working directory to the backend folder relative to this script's own directory so relative paths resolve reliably.
cd /d "%~dp0backend"
REM Check whether the isolated Python virtual environment already exists before trying to recreate it.
if not exist ".venv\Scripts\python.exe" (
  REM Create a new virtual environment using the Windows py launcher targeting Python 3.12.
  py -3.12 -m venv .venv
  REM Abort and jump to the error handler if virtual environment creation failed.
  if errorlevel 1 goto failed
)
REM Install or update all Python packages needed for local SQLite execution inside the virtual environment.
".venv\Scripts\python.exe" -m pip install -r requirements-local.txt
REM Abort and jump to the error handler if pip failed to install dependencies.
if errorlevel 1 goto failed
REM Clear any inherited PostgreSQL password so the backend does not attempt a Postgres connection.
set "POSTGRES_PASSWORD="
REM Point SQLAlchemy/the backend database layer to a local SQLite file inside the backend directory.
set "DATABASE_URL=sqlite:///./receipt.db"
REM Print the local web dashboard URL so the developer knows where to open the UI.
echo Dashboard http://127.0.0.1:8000/
REM Print the interactive OpenAPI/Swagger documentation URL for API testing.
echo Swagger   http://127.0.0.1:8000/docs
REM Launch the FastAPI application (`main:app`) via Uvicorn bound strictly to loopback port 8000.
".venv\Scripts\python.exe" -m uvicorn main:app --host 127.0.0.1 --port 8000
REM Jump to the error handler if Uvicorn exited with a non-zero error code.
if errorlevel 1 goto failed
REM Exit cleanly with status code 0 when the server stops normally.
exit /b 0
REM Error handling label reached whenever Python setup, pip install, or Uvicorn startup fails.
:failed
REM Inform the user about the most common prerequisites required to run locally.
echo Check the error above. Python 3.12 and the Windows py launcher are required.
REM Keep the console window open so the user can read the error output before closing.
pause
REM Return a non-zero exit code to signal failure to any caller.
exit /b 1

@echo off
REM ============================================================================
REM File: Start-AI-Receipt.cmd
REM Purpose in project:
REM   Convenience Windows entry point that runs the desktop/VS Code integration wizard.
REM Responsibilities:
REM   1. Move into the repository root directory.
REM   2. Prefer the backend virtual environment Python if available, otherwise fall back to Python 3.12.
REM   3. Execute integration\desktop_setup.py and pause on failure so errors remain visible.
REM ============================================================================
REM Change directory to the repository root folder where this script resides.
cd /d "%~dp0"
REM Check if the local backend virtual environment Python interpreter exists so we can reuse it without requiring global packages.
if exist "backend\.venv\Scripts\python.exe" (
  REM Run the desktop setup script using the virtual environment's Python executable.
  "backend\.venv\Scripts\python.exe" integration\desktop_setup.py
) else (
  REM Fall back to the system-wide Python 3.12 interpreter via the Windows py launcher when no venv exists.
  py -3.12 integration\desktop_setup.py
)
REM Pause the console window if the setup script exited with an error so the user can inspect the traceback or message.
if errorlevel 1 pause

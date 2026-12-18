@echo off
REM ============================================================================
REM File: Start-Server.bat
REM Purpose in project:
REM   One-click Docker Compose launcher for running the full AI Receipt stack.
REM Responsibilities:
REM   1. Build and start all Docker services in detached background mode.
REM   2. Pause and exit with code 1 if Docker Compose fails.
REM   3. Open the AI Receipt web dashboard at http://localhost:8000 in the default browser.
REM ============================================================================
REM Ensure commands run from the project root directory containing docker-compose.yml.
cd /d "%~dp0"
REM Build updated container images if needed and start all services in detached mode.
docker compose up -d --build
REM If Docker Compose fails, pause so the user sees the error and return exit code 1.
if errorlevel 1 (pause & exit /b 1)
REM Launch the default web browser to the local dashboard URL; the empty quotes set an empty window title required by start.
start "" http://localhost:8000

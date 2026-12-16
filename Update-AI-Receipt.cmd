@echo off
REM ============================================================================
REM File: Update-AI-Receipt.cmd
REM Purpose in project:
REM   Non-destructive updater for an existing AI Receipt deployment and workspace.
REM Responsibilities:
REM   1. Verify required CLI tools (docker, py, code) are installed on PATH.
REM   2. Repair workspace hook integrations without resetting paired devices or database volumes.
REM   3. Rebuild and restart Docker containers, then force-install the updated VS Code VSIX extension.
REM ============================================================================
REM Keep temporary variables such as WORKSPACE local to this script execution.
setlocal
REM Switch to the repository root folder so relative paths to scripts and VSIX files resolve accurately.
cd /d "%~dp0"
REM Read the optional first command-line argument as the target VS Code workspace path.
set "WORKSPACE=%~1"
REM Default the target workspace to the current directory if no path argument was passed.
if not defined WORKSPACE set "WORKSPACE=%CD%"
REM Inform the user that device pairings and stored database volumes will be preserved during this update.
echo Updating AI Receipt without changing device pairing or deleting database volumes...
REM Verify that the Docker CLI is available on PATH before attempting container rebuilds.
where docker >nul 2>nul
REM Abort if Docker was not found.
if errorlevel 1 goto failed
REM Verify that the Windows Python launcher is available on PATH for running the repair script.
where py >nul 2>nul
REM Abort if Python launcher was not found.
if errorlevel 1 goto failed
REM Verify that the VS Code CLI (`code`) is available on PATH for installing the VSIX package.
where code >nul 2>nul
REM Abort if VS Code CLI was not found.
if errorlevel 1 goto failed
REM Run the Python workspace repair utility against the target workspace to refresh hook files safely.
py -3.12 integration\repair_workspace.py "%WORKSPACE%"
REM Abort if workspace repair reported an error.
if errorlevel 1 goto failed
REM Rebuild and restart the Docker Compose services in detached mode while keeping persistent volumes intact.
docker compose up -d --build
REM Abort if Docker Compose failed to build or start the services.
if errorlevel 1 goto failed
REM Reinstall the bundled VSIX extension into VS Code (`--force` overwrites the same or older version).
call code --install-extension "%~dp0ai-receipt-connect-0.2.5.vsix" --force
REM Abort if the VS Code extension installation failed.
if errorlevel 1 goto failed
REM Confirm that all update steps succeeded and instruct the user to reopen VS Code normally.
echo Update complete. Open VS Code in the repaired workspace normally.
REM Exit cleanly with status code 0.
exit /b 0
REM Error handler label reached if any prerequisite check, repair step, build, or extension install fails.
:failed
REM Guide the user to inspect the first error message and check Docker Desktop and Python 3.12 availability.
echo Update did not complete. Read the first error above. Docker Desktop and Python 3.12 must be available.
REM Exit with non-zero status code 1 to indicate the update failed.
exit /b 1

@echo off
REM CardSignal AI — hourly capture trigger.
REM Task Scheduler runs this every hour; the scheduler itself decides what is due
REM and skips jobs already completed today, so a missed run catches up safely.
setlocal
set "ROOT=%~dp0.."
cd /d "%ROOT%"
if not exist "data\logs" mkdir "data\logs"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -m services.workers.scheduler --once >> "data\logs\task.log" 2>&1
) else (
  echo %DATE% %TIME% ERROR: venv missing at %ROOT%\.venv >> "data\logs\task.log"
)
endlocal

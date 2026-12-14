@echo off
rem ShotSync: opens the launcher in the browser. The portable version uses its own Python (folder "python");
rem otherwise, the Python installed in the system.
cd /d "%~dp0"
if exist "python\python.exe" (
  "python\python.exe" -m shotsync.launcher
) else (
  python -m shotsync.launcher
)
if errorlevel 1 pause

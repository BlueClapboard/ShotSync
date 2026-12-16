@echo off
rem ShotSync: opens the program window, without a console window (pythonw). The portable version uses its
rem own Python (folder "python"); otherwise, the Python installed in the system. If pythonw is not there,
rem it opens as before, with its console.
cd /d "%~dp0"
if exist "python\pythonw.exe" (
  start "" "python\pythonw.exe" -m shotsync.launcher
  exit /b
)
if exist "python\python.exe" (
  "python\python.exe" -m shotsync.launcher
  if errorlevel 1 pause
  exit /b
)
where pythonw >nul 2>nul
if not errorlevel 1 (
  start "" pythonw -m shotsync.launcher
  exit /b
)
python -m shotsync.launcher
if errorlevel 1 pause

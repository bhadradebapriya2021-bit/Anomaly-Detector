@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto venv
if exist ".runtime\python.exe" goto portable
where py >nul 2>nul
if not errorlevel 1 goto launcher
where python >nul 2>nul
if not errorlevel 1 goto python
echo Python was not found. Install Python 3.12 and run the setup in README.md.
pause
exit /b 1
:venv
".venv\Scripts\python.exe" app.py --open %*
goto done
:portable
".runtime\python.exe" app.py --open %*
goto done
:launcher
py -3.12 app.py --open %*
goto done
:python
python app.py --open %*
:done
if errorlevel 1 pause

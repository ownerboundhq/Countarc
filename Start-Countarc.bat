@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    py -3 -m venv .venv || goto fail
)
fc /b requirements.txt .venv\countarc-installed.txt >nul 2>&1
if errorlevel 1 (
    .venv\Scripts\python.exe -m pip install -r requirements.txt || goto fail
    copy /y requirements.txt .venv\countarc-installed.txt >nul
)
.venv\Scripts\python.exe desktop.py || goto fail
exit /b 0
:fail
echo Countarc could not start. Check the message above and make sure Python 3.11 or 3.12 is installed.
pause
exit /b 1

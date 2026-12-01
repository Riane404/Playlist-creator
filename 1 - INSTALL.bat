@echo off
cd /d "%~dp0"
echo Installing ytmusicapi...
py -m pip install -r requirements.txt
if errorlevel 1 (echo Installation failed. Check Python and pip.& pause & exit /b 1)
echo.
echo Installation complete.
pause

@echo off
cd /d "%~dp0"
echo Installing dependencies...
python -m pip install --upgrade pip
if errorlevel 1 goto error
python -m pip install -r requirements.txt
if errorlevel 1 goto error
echo.
echo Installation complete.
pause
exit /b 0

:error
echo.
echo Installation failed. Check that Python is installed and added to PATH.
pause
exit /b 1

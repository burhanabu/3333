@echo off
REM Local build (the GitHub workflow does the same thing). Run inside the virtual environment.
setlocal
cd /d "%~dp0"
pyinstaller --noconfirm --clean --windowed --name MYDESK --icon assets\mydesk.ico ^
  --exclude-module PySide6.QtWebEngineCore --exclude-module PySide6.QtWebEngineWidgets ^
  --exclude-module PySide6.Qt3DCore --exclude-module PySide6.QtQuick --exclude-module PySide6.QtQml ^
  --exclude-module PySide6.QtMultimedia --exclude-module PySide6.QtCharts --exclude-module PySide6.QtDataVisualization ^
  main.py
if errorlevel 1 ( echo Build FAILED. & exit /b 1 )
echo.
echo Done: dist\MYDESK\MYDESK.exe  (keep the whole MYDESK folder together)
echo Optional installer: install Inno Setup 6, then run:  ISCC installer\mydesk.iss
endlocal

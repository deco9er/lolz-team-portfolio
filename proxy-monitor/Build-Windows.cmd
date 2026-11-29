@echo off
setlocal
cd /d "%~dp0"
if not exist "build\windows\" mkdir "build\windows"
python -m PyInstaller --noconfirm --onefile --console --hide-console hide-early --noupx --name ProxyMonitor --distpath "." --workpath "build\windows" --specpath "build\windows" "app.py"
exit /b %errorlevel%

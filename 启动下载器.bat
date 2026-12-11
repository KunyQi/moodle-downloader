@echo off
chcp 65001 >nul
setlocal
pushd "%~dp0"
python -c "import PySide6, tomlkit" >nul 2>nul
if errorlevel 1 (
  echo Install desktop dependencies: python -m pip install -r requirements-gui.txt
  pause
  exit /b 1
)
start "" pythonw -m moodle_scraper.gui %*
popd
endlocal

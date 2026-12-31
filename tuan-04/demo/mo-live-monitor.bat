@echo off
chcp 65001 >nul
python "%~dp0live_probe_ui.py" --interactive
if errorlevel 1 pause

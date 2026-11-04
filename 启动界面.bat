@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo  地下管线跟踪测量成果 质检工具 v3.0（界面版）
echo ============================================
start "" pythonw gui_app.py
if errorlevel 1 python gui_app.py

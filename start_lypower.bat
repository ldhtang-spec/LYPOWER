@echo off
chcp 65001 >nul
cd /d "%~dp0"

set "PY_EXE="
if exist "%LOCALAPPDATA%\Python\bin\python.exe" set "PY_EXE=%LOCALAPPDATA%\Python\bin\python.exe"
if not defined PY_EXE (
    where python >nul 2>nul && set "PY_EXE=python"
)
if not defined PY_EXE (
    where py >nul 2>nul && set "PY_EXE=py"
)
if not defined PY_EXE (
    echo 未检测到 Python，请先安装 Python 3.10+ 并安装依赖：pip install -r requirements.txt
    pause
    exit /b 1
)

start "" /b "%PY_EXE%" main.py

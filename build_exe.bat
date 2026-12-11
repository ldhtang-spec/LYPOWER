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
    echo 未检测到 Python，请先安装 Python 3.10+ 并安装 PyInstaller：pip install pyinstaller
    pause
    exit /b 1
)

echo 正在打包 乐游指纹浏览器 (LYPOWER)...
"%PY_EXE%" -m PyInstaller --noconfirm --clean LYPOWER.spec
echo 打包完成，输出目录：dist\LYPOWER\LYPOWER.exe
pause

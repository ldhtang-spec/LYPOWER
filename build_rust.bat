@echo off
chcp 65001 >nul
cd /d "%~dp0"

set "PATH=%USERPROFILE%\.cargo\bin;%PATH%"
for /f "delims=" %%i in ('powershell -NoProfile -Command "(Get-ChildItem \"$env:LOCALAPPDATA\Microsoft\WinGet\Packages\" -Filter gcc.exe -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1).DirectoryName"') do set "MINGW_BIN=%%i"
if defined MINGW_BIN set "PATH=%MINGW_BIN%;%PATH%"

echo 正在编译 乐游指纹浏览器 (LYPOWER Rust 版)...
cargo build --release
if errorlevel 1 (
    echo 编译失败，请检查上方错误信息。
    pause
    exit /b 1
)

if not exist "dist\LYPOWER" mkdir "dist\LYPOWER"
copy /Y "target\release\LYPOWER.exe" "dist\LYPOWER\LYPOWER.exe" >nul
for /f "delims=" %%d in ('powershell -NoProfile -Command "(Get-ChildItem target\release\build -Filter WebView2Loader.dll -Recurse | Where-Object { $_.FullName -like '*x64*' } | Select-Object -First 1).FullName"') do copy /Y "%%d" "dist\LYPOWER\WebView2Loader.dll" >nul

echo 编译完成！输出位置：dist\LYPOWER\LYPOWER.exe
pause

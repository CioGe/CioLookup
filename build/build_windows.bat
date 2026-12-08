@echo off
chcp 65001 >nul
setlocal
title CioLookup 打包

cd /d "%~dp0.."
echo.
echo  === CioLookup 打包（单文件 exe）===
echo  工作目录: %CD%
echo.

where python >nul 2>nul
if errorlevel 1 (
  echo  [!] 未找到 python，请先安装 Python 3.9+ 并加入 PATH
  pause & exit /b 1
)

echo  [1/4] 安装依赖...
python -m pip install --upgrade pip -q
python -m pip install -q -r requirements-build.txt
if errorlevel 1 ( echo  [!] 依赖安装失败 & pause & exit /b 1 )

echo  [2/4] 刷新图标（无源图则沿用现有）...
python tools\make_logo.py

echo  [3/4] 打包...
if exist dist\CioLookup.exe del /q dist\CioLookup.exe
python -m PyInstaller --noconfirm --clean --distpath dist --workpath build\_work build\CioLookup.spec
if errorlevel 1 ( echo  [!] 打包失败 & pause & exit /b 1 )

echo  [4/4] 完成
echo.
for %%F in (dist\CioLookup.exe) do echo   产物: %%~fF  (%%~zF 字节)
echo.
echo  把 dist\CioLookup.exe 单独拷走即可运行，无需安装 Python。
echo  启动后为独立原生窗口；若系统缺 WebView2 会自动回退为浏览器界面。
echo.
pause

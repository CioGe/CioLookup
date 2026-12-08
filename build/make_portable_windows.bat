@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
title CioLookup 便携版构建

cd /d "%~dp0.."
set PYVER=3.11.9
set OUT=dist\CioLookup-Portable
set ZIP=build\_python-embed.zip

echo.
echo  === CioLookup 便携版构建（内置 Python 运行时）===
echo.

where curl >nul 2>nul
if errorlevel 1 ( echo  [!] 需要 curl（Win10 1803+ 自带） & pause & exit /b 1 )

if exist "%OUT%" rmdir /s /q "%OUT%"
mkdir "%OUT%\runtime" 2>nul
mkdir "%OUT%\app" 2>nul

echo  [1/5] 下载 Python %PYVER% 嵌入式运行时...
curl -L --fail -o "%ZIP%" "https://www.python.org/ftp/python/%PYVER%/python-%PYVER%-embed-amd64.zip"
if errorlevel 1 ( echo  [!] 下载失败，请检查网络或手动下载后放到 build\_python-embed.zip & pause & exit /b 1 )

echo  [2/5] 解压运行时...
tar -xf "%ZIP%" -C "%OUT%\runtime"
if errorlevel 1 ( echo  [!] 解压失败 & pause & exit /b 1 )

echo  [3/5] 安装依赖到 runtime\Lib\site-packages ...
curl -L --fail -o "build\_pip.pyz" "https://bootstrap.pypa.io/pip/pip.pyz"
"%OUT%\runtime\python.exe" "build\_pip.pyz" install --no-warn-script-location --disable-pip-version-check --target "%OUT%\runtime\Lib\site-packages" -r requirements.txt -q
if errorlevel 1 ( echo  [!] 依赖安装失败 & pause & exit /b 1 )

echo  [4/5] 配置运行时搜索路径...
> "%OUT%\runtime\python311._pth" echo python311.zip
>>"%OUT%\runtime\python311._pth" echo .
>>"%OUT%\runtime\python311._pth" echo Lib\site-packages
>>"%OUT%\runtime\python311._pth" echo import site

echo  [5/5] 拷贝程序文件...
xcopy /E /I /Y /Q app.py "%OUT%\app\" >nul
xcopy /E /I /Y /Q core "%OUT%\app\core\" >nul
xcopy /E /I /Y /Q web "%OUT%\app\web\" >nul
xcopy /E /I /Y /Q assets "%OUT%\app\assets\" >nul
xcopy /E /I /Y /Q samples "%OUT%\app\samples\" >nul
copy /Y index.html "%OUT%\app\" >nul

> "%OUT%\启动 CioLookup.bat" echo @echo off
>>"%OUT%\启动 CioLookup.bat" echo cd /d "%%~dp0"
>>"%OUT%\启动 CioLookup.bat" echo start "" "runtime\pythonw.exe" "app\app.py"

del /q "%ZIP%" 2>nul
del /q "build\_pip.pyz" 2>nul

echo.
echo   完成: %CD%\%OUT%
echo   分发时把整个 CioLookup-Portable 文件夹压缩成 zip，
echo   用户解压后双击「启动 CioLookup.bat」即可，无需安装 Python。
echo.
pause

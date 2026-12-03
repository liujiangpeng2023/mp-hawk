@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo [1/3] 构建前端...
call npm --prefix frontend run build
if errorlevel 1 (
  echo 前端构建失败，已中止。
  exit /b 1
)

echo [2/3] 打包客户端...
python -m PyInstaller --noconfirm --clean mp-hawk.spec
if errorlevel 1 (
  echo 打包失败，已中止。
  exit /b 1
)

echo [3/3] 完成
echo 产物目录：%cd%\dist\mp-hawk
echo 可执行文件：%cd%\dist\mp-hawk\mp-hawk.exe
endlocal

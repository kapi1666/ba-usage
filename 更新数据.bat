@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 更新出场率数据

set "PY="
where python >nul 2>nul && set "PY=python"
if not defined PY (
  where py >nul 2>nul && set "PY=py"
)
if not defined PY goto :nopy

%PY% -c "import duckdb" >nul 2>nul
if errorlevel 1 (
  echo 正在安装数据依赖 duckdb / brotli ...
  %PY% -m pip install --quiet --disable-pip-version-check duckdb brotli
)

echo.
echo 正在向 Plana Stats 核对并下载最新期次...
echo.
%PY% updater.py --update
echo.
echo 完成。回到网页按 Ctrl+F5 或点右上角「刷新」即可看到新数据。
pause
goto :eof

:nopy
echo.
echo 没有检测到 Python，无法自动更新。
echo 直接双击 index.html 仍可查看现有数据。
pause

@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 碧蓝档案 · 学生出场率查询

set "PY="
where python >nul 2>nul && set "PY=python"
if not defined PY (
  where py >nul 2>nul && set "PY=py"
)
if not defined PY goto :nopy

%PY% -c "import duckdb" >nul 2>nul
if errorlevel 1 (
  echo 首次运行，正在安装数据依赖 duckdb / brotli ...
  %PY% -m pip install --quiet --disable-pip-version-check duckdb brotli
)

echo 正在启动本地服务，浏览器会自动打开...
%PY% server.py
goto :eof

:nopy
echo.
echo 没有检测到 Python，无法启动「自动更新」模式。
echo 你仍然可以直接双击 index.html 查看数据（只是不能联网检查更新）。
echo.
echo 想用完整功能：装一个 Python 3（https://www.python.org/downloads/），
echo 安装时勾选 "Add python.exe to PATH"，再双击本文件。
echo.
pause

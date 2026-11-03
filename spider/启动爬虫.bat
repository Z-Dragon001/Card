@echo off
chcp 65001 >nul
title 制卡申请单爬虫
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

rem 双击本文件即可启动图形界面版（需要本机已装 Python 及 pandas/selenium/openpyxl）

echo 正在查找 Python ...
set "PY="
where py >nul 2>nul && (
    for /f "delims=" %%i in ('py -3 -c "import sys;print(sys.executable)" 2^>nul') do (
        if not defined PY set "PY=%%i"
    )
)
if not defined PY (
    for /f "delims=" %%i in ('where python 2^>nul') do (
        if not defined PY set "PY=%%i"
    )
)

if not defined PY (
    echo.
    echo [错误] 本机没有找到 python 命令。
    echo        请确认已安装 Python 并已加入 PATH，然后在命令行手动运行：
    echo        python 制卡爬虫.py
    echo.
    pause
    exit /b 1
)

echo 使用解释器: %PY%
echo 正在启动图形界面 ...
"%PY%" "%~dp0制卡爬虫.py"
if errorlevel 1 (
    echo.
    echo [提示] 程序异常退出，请把上面的报错信息反馈给技术人员。
    pause
)

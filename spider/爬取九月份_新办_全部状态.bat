@echo off
chcp 65001 >nul
title 九月新办业务 - 按状态逐个爬取
cd /d "%~dp0"

set "TYPE=新办"
set "FROM=2026-09-01"
set "TO=2026-09-30"

echo ============================================================
echo  九月新办业务爬取（申请时间 %FROM% 至 %TO%）
echo  共 9 个状态，逐个爬取；每个状态会单独生成一个 Excel
echo ============================================================
echo.

python -c "import spider_core,sys; print('当前版本:', spider_core.VERSION); sys.exit(0 if spider_core.VERSION.startswith('3.') else 1)" 2>nul
if errorlevel 1 (
    echo [警告] 版本检查未通过，请确认 spider_core.py 为 3.x 版本
    echo.
)

for %%S in (已处理 受理中 已提交 制卡中 需提供介质 暂存 导入中 退单 强制办结) do (
    echo.
    echo ============================================================
    echo  正在爬取状态：%%S
    echo  请在浏览器里插卡登录，登录后回到本窗口按回车
    echo ============================================================
    python spider_0.py --type %TYPE% --status %%S --date %FROM%:%TO%
    echo.
    echo [%%S] 已完成，文件：%TYPE%_%%S_20260901-20260930.xlsx
    echo.
    pause
)

echo.
echo ============================================================
echo  全部 9 个状态执行完毕
echo  结果文件位于本目录：
echo    %TYPE%_已处理_20260901-20260930.xlsx
echo    %TYPE%_受理中_20260901-20260930.xlsx
echo    %TYPE%_已提交_20260901-20260930.xlsx
echo    %TYPE%_制卡中_20260901-20260930.xlsx
echo    %TYPE%_需提供介质_20260901-20260930.xlsx
echo    %TYPE%_暂存_20260901-20260930.xlsx
echo    %TYPE%_导入中_20260901-20260930.xlsx
echo    %TYPE%_退单_20260901-20260930.xlsx
echo    %TYPE%_强制办结_20260901-20260930.xlsx
echo ============================================================
pause

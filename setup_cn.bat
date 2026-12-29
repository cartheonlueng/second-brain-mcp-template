@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================
echo   Second Brain MCP - 中国境内免代理版一键初始化
echo ============================================================
echo.
where python >nul 2>nul
if errorlevel 1 (
    echo [错误] 未检测到 Python，请先安装 Python 3.10+ (https://www.python.org/downloads/) 并勾选 Add to PATH。
    pause
    exit /b 1
)
python -u scripts\setup_cn.py
echo.
pause

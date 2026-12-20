@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

if not exist "%~dp0auto_player.py" (
    echo [错误] 未找到 auto_player.py！
    echo 请确认已将整个压缩包完整解压到文件夹后再运行 start.bat。
    echo.
    pause
    exit /b 1
)

set "PY_EXE="
set "PY_ARG="
set "FOUND_OLD_PY=0"

call :try_py "python" "" && goto :run_app
call :try_py "py" "-3" && goto :run_app
call :try_py "python3" "" && goto :run_app

for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do (
    if exist "%%~fD\python.exe" call :try_py "%%~fD\python.exe" "" && goto :run_app
)
for /d %%D in ("%ProgramFiles%\Python3*") do (
    if exist "%%~fD\python.exe" call :try_py "%%~fD\python.exe" "" && goto :run_app
)
set "PF86=%ProgramFiles(x86)%"
if defined PF86 (
    for /d %%D in ("%PF86%\Python3*") do (
        if exist "%%~fD\python.exe" call :try_py "%%~fD\python.exe" "" && goto :run_app
    )
)
for /d %%D in ("%SystemDrive%\Python3*") do (
    if exist "%%~fD\python.exe" call :try_py "%%~fD\python.exe" "" && goto :run_app
)

echo ============================================================
if "%FOUND_OLD_PY%"=="1" (
    echo [错误] 检测到的 Python 版本过低，本程序需要 Python 3.7 及以上版本。
) else (
    echo [错误] 未检测到可用的 Python 3.7+ 环境！
    echo        （常见原因：未安装 Python、安装时未勾选 Add python.exe to PATH，
    echo          或命中了 Windows 自带的 Microsoft Store 占位程序）
)
echo ============================================================
echo.
echo 解决方法:
echo   1. 前往 https://www.python.org/downloads/ 下载并安装 Python（推荐 3.9+）。
echo   2. 安装界面底部请务必勾选 [Add python.exe to PATH] 后再点击 Install Now。
echo   3. 若已安装 Python 仍提示此错误，请在 Windows「设置 - 应用 - 高级应用设置
echo      - 应用执行别名」中关闭 python.exe 与 python3.exe，或重新运行 start.bat。
echo.
pause
exit /b 1

:run_app
if defined PY_ARG (
    "%PY_EXE%" %PY_ARG% "%~dp0auto_player.py"
) else (
    "%PY_EXE%" "%~dp0auto_player.py"
)
set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" (
    echo.
    echo [错误] 程序异常退出（退出码: %EXIT_CODE%），请查看上方报错信息。
)
echo.
pause
exit /b %EXIT_CODE%

:try_py
set "CAND=%~1"
set "CAND_ARG=%~2"
if defined CAND_ARG (
    "%CAND%" %CAND_ARG% -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 7) else 2)" >nul 2>nul
) else (
    "%CAND%" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 7) else 2)" >nul 2>nul
)
if "%ERRORLEVEL%"=="0" (
    set "PY_EXE=%CAND%"
    set "PY_ARG=%CAND_ARG%"
    exit /b 0
)
if "%ERRORLEVEL%"=="2" (
    set "FOUND_OLD_PY=1"
)
exit /b 1

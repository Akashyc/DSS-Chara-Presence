@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0" || exit /b 1
set "UV=tools\uv.exe"
if not exist "%UV%" set "UV=uv.exe"
set "PY=.runtime\venv\Scripts\python.exe"
set "UV_PYTHON_INSTALL_DIR=%CD%\.runtime\python"
set "UV_CACHE_DIR=%CD%\.runtime\cache\uv"
set "UV_VENV_CLEAR="
set "VIRTUAL_ENV="
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONNOUSERSITE=1"
set "PYTHONUTF8=1"
set "PYTHONDONTWRITEBYTECODE=1"
if not exist "modules\voice\server\app.py" goto incomplete
if not exist "modules\voice\profile.json" goto incomplete
if exist "tools\python\" goto portable
if exist "licenses\python-packages.txt" goto portable
if exist "%PY%" goto check

echo [1/3] 正在准备独立的 Python 3.12 环境…
set "VERSION=cpython-3.12-windows-x86_64-none"
set "SOURCE=--managed-python"
"%UV%" python find %VERSION% --system --no-managed-python --offline --no-config >nul 2>nul
if not errorlevel 1 set "SOURCE=--no-managed-python --no-python-downloads"
"%UV%" venv .runtime\venv --python %VERSION% %SOURCE% --no-project --no-config || goto failed

:check
"%PY%" -B -c "import sys; sys.exit(sys.version_info[:2] != (3,12) or sys.maxsize < 2**32)" || goto failed
"%PY%" -B -c "import importlib.util,importlib.metadata,sys; sys.exit(not all(importlib.util.find_spec(m) for m in ('kittenml','torch','psutil','pynvml','soundfile','soxr','numpy','mcp','mcp_types')) or importlib.metadata.version('mcp')!='2.4.0')" && goto serve
echo [2/3] 正在联网安装语音依赖。首次启动需要一些时间，请保持窗口开启。
"%UV%" pip install --python "%PY%" --no-config --no-python-downloads -r modules\voice\requirements.txt || goto failed
goto serve

:portable
set "PY=tools\python\python.exe"
if not exist "%PY%" goto incomplete
if not exist "tools\python\python312._pth" goto incomplete
if not exist "tools\kitten-requirements.txt" goto incomplete
"%PY%" -B -c "import importlib.util,sys; sys.exit(not all(importlib.util.find_spec(m) for m in ('psutil','pynvml','soundfile','soxr','numpy','mcp','mcp_types')))" || goto incomplete

:serve
echo 正在启动艺术工坊的语音室与音乐室。关闭此窗口将停止服务。
set "OPEN=--open"
if /i "%~1"=="--no-open" set "OPEN="
"%PY%" -B -X utf8 -m modules.voice.server.app %OPEN%
if not errorlevel 1 exit /b 0
goto failed

:incomplete
echo 请先完整解压 ZIP，再从解压后的文件夹启动。
if /i not "%~1"=="--no-open" pause
exit /b 1

:failed
echo 启动未完成。请检查上方错误、网络、目录写入权限和端口占用。
if /i not "%~1"=="--no-open" pause
exit /b 1

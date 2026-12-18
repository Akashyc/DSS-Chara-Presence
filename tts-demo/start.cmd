@echo off
setlocal
cd /d "%~dp0.."
set "UV_PYTHON_INSTALL_DIR=%CD%\.runtime\python"
set "UV_CACHE_DIR=%CD%\.runtime\uv-cache"
set "PY=.runtime\venv\Scripts\python.exe"
set "PYTHONUTF8=1"
set "PYTHONDONTWRITEBYTECODE=1"
if exist "%PY%" (
  "%PY%" -c "import importlib.util,sys; sys.exit(not all(importlib.util.find_spec(name) for name in ['kittenml','psutil','pynvml','soundfile','soxr','mcp','sounddevice']))" && goto serve
) else (
  uv venv .runtime\venv --python 3.12 --managed-python --no-config || goto failed
)
echo Installing local speech dependencies. Choose models in the browser.
uv pip install --python "%PY%" -r tts-demo\requirements.txt || goto failed
:serve
"%PY%" tts-demo\server.py --open
if not errorlevel 1 exit /b 0
:failed
pause
exit /b 1

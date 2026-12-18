@echo off
setlocal
cd /d "%~dp0.."
set "UV_PYTHON_INSTALL_DIR=%CD%\.runtime\python"
set "UV_CACHE_DIR=%CD%\.runtime\uv-cache"
set "PY=.runtime\venv\Scripts\python.exe"
set "PYTHONUTF8=1"
set "PYTHONDONTWRITEBYTECODE=1"
if exist ".runtime\estella.json" if exist ".runtime\estella.wav" if exist "%PY%" goto serve
echo Preparing the local speech model. This first run needs an internet connection.
if not exist "%PY%" (
  uv venv .runtime\venv --python 3.12 --managed-python --no-config || goto failed
)
uv pip install --python "%PY%" -r tts-demo\requirements.txt || goto failed
"%PY%" tts-demo\prepare.py || goto failed
"%PY%" tts-demo\speech.py || goto failed
:serve
"%PY%" tts-demo\server.py --open
if not errorlevel 1 exit /b 0
:failed
pause
exit /b 1

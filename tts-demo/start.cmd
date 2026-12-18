@echo off
setlocal
cd /d "%~dp0.."
set "UV_PYTHON_INSTALL_DIR=%CD%\.runtime\python"
set "UV_CACHE_DIR=%CD%\.runtime\uv-cache"
set "PY=.runtime\venv\Scripts\python.exe"
set "PYTHONUTF8=1"
set "PYTHONDONTWRITEBYTECODE=1"
if not exist "%PY%" goto prepare
for %%F in (libbreeze.dll breeze-tts-2-q8_0.gguf breeze-tts-2-q6_k.gguf) do if not exist ".runtime\breeze\%%F" goto prepare
for %%F in (estella estella-breeze-q8 estella-breeze-q6) do (
  if not exist ".runtime\%%F.json" goto samples
  if not exist ".runtime\%%F.wav" goto samples
)
goto serve
:prepare
echo Preparing the local speech models. This first run needs an internet connection.
if not exist "%PY%" (
  uv venv .runtime\venv --python 3.12 --managed-python --no-config || goto failed
)
uv pip install --python "%PY%" -r tts-demo\requirements.txt || goto failed
"%PY%" tts-demo\prepare.py || goto failed
:samples
"%PY%" tts-demo\speech.py || goto failed
:serve
"%PY%" tts-demo\server.py --open
if not errorlevel 1 exit /b 0
:failed
pause
exit /b 1

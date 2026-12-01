@echo off
setlocal
pushd "%~dp0"
set "PYTHONPATH=%~dp0src"
if not defined YOLO_CONFIG_DIR set "YOLO_CONFIG_DIR=%LOCALAPPDATA%\ClashRoyaleElixirTracker\detector"
set "PYTHONUTF8=1"
set "TRACKER_PYTHON=%~dp0.venv\Scripts\python.exe"
if not "%~1"=="" set "TRACKER_PYTHON=%~1"
"%TRACKER_PYTHON%" -B -m cr_elixir_tracker.manual_mvp --config-dir configs --katacr-model-dir models
set "TRACKER_EXIT=%ERRORLEVEL%"
popd
exit /b %TRACKER_EXIT%

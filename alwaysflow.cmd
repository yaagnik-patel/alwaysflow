@echo off
setlocal
set "HERE=%~dp0"
cd /d "%HERE%"
if exist "%HERE%alwaysflow-ui\node_modules\electron\dist\electron.exe" if exist "%HERE%alwaysflow-ui\dist\index.html" (
  start "" /D "%HERE%alwaysflow-ui" "%HERE%alwaysflow-ui\node_modules\electron\dist\electron.exe" "%HERE%alwaysflow-ui"
  exit /b 0
)
if exist "%HERE%.venv\Scripts\pythonw.exe" (
  start "" /D "%HERE%" "%HERE%.venv\Scripts\pythonw.exe" -m alwaysflow.cli pill --foreground %*
) else (
  "%HERE%.venv\Scripts\python.exe" -m alwaysflow.cli pill %*
)

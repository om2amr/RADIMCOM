@echo off
rem Makes the voice decoder of the TETRA page from the C code of ETSI (not part of the RADIMCOM package, see install_tetra.py).
cd /d "%~dp0"
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if exist "python\python.exe" set "PY=python\python.exe"
"%PY%" install_tetra.py %*
pause

@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0"
python -X utf8 demo.py --open
popd
pause

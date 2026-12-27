@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0"
python -X utf8 owner.py
if errorlevel 1 pause
popd

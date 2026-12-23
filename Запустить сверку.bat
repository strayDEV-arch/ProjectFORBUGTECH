@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist "release\Сверка ЭОМ\SverkaEOM.exe" (echo Сначала запустите «Собрать программу.bat».& pause & exit /b 1)
start "" "release\Сверка ЭОМ\SverkaEOM.exe"

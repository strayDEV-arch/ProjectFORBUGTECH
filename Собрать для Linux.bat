@echo off
chcp 65001 >nul
rem Нужен WSL с Ubuntu. Окружения Debian и Arch скачиваются при первом запуске в ~/sverka-build.
wsl.exe -d Ubuntu --cd "%~dp0." -- bash tools/linux/build.sh
if errorlevel 1 echo Сборка не удалась.
pause

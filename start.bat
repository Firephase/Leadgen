@echo off
title TG LeadGen
echo ================================
echo   TG LeadGen - запуск сервера
echo ================================
echo.
cd /d "%~dp0"
python main.py
echo.
echo Сервер остановлен. Нажмите любую клавишу...
pause >nul

@echo off
chcp 65001 >nul
title CopyShift — Конвертер для копицентра
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo [CopyShift] Создаю виртуальное окружение и ставлю зависимости...
  python -m venv .venv
  .venv\Scripts\python.exe -m pip install --upgrade pip
  .venv\Scripts\python.exe -m pip install -r requirements.txt
)

echo.
echo  ==================================================
echo   CopyShift запущен: http://127.0.0.1:8795
echo   Закройте это окно, когда закончите работу.
echo  ==================================================
echo.

start "" cmd /c "timeout /t 2 /nobreak >nul & start http://127.0.0.1:8795"
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8795
pause

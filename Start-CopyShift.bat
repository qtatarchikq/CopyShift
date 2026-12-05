@echo off
chcp 65001 >nul
title CopyShift v2.0 — Нативный запуск
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo [CopyShift] Создаю виртуальное окружение и ставлю зависимости...
  python -m venv .venv
  .venv\Scripts\python.exe -m pip install --upgrade pip
  .venv\Scripts\python.exe -m pip install -r requirements.txt
)

start "" ".venv\Scripts\pythonw.exe" desktop_app.py

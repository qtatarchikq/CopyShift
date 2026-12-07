@echo off
chcp 65001 >nul
title Сборка CopyShift.exe
cd /d "%~dp0"

echo [CopyShift] Собираю автономный CopyShift.exe...
".venv\Scripts\python.exe" -m PyInstaller --clean --noconfirm CopyShift.spec

if errorlevel 1 (
  echo.
  echo [ОШИБКА] Сборка не удалась.
  pause
  exit /b 1
)

if exist "models\*.onnx" (
  if not exist "dist\CopyShift_Fast\models" mkdir "dist\CopyShift_Fast\models"
  xcopy /Y /Q "models\*.onnx" "dist\CopyShift_Fast\models\" >nul
)

echo.
echo ==================================================
echo  Готово! Собраны оба варианта:
echo   1) Быстрый запуск (без распаковки): %~dp0dist\CopyShift_Fast\CopyShift.exe
echo   2) Один файл (.exe):                %~dp0dist\CopyShift.exe
echo ==================================================
pause

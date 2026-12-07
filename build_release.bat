@echo off
chcp 65001 >nul
title Сборка релиза CopyShift (EXE + Установщик)
cd /d "%~dp0"

for /f "delims=" %%v in ('".venv\Scripts\python.exe" -c "from app.meta import APP_VERSION; print(APP_VERSION)"') do set APP_VER=%%v
echo [CopyShift] Сборка версии %APP_VER%...

echo [1/3] Проверяю и загружаю предустановленные ИИ-модели (ONNX)...
".venv\Scripts\python.exe" scripts\fetch_models.py
if errorlevel 1 (
  echo [ОШИБКА] Не удалось подготовить ИИ-модели ONNX.
  pause
  exit /b 1
)

echo [2/3] Собираю CopyShift через PyInstaller...
".venv\Scripts\python.exe" -m PyInstaller --clean --noconfirm CopyShift.spec
if errorlevel 1 (
  echo [ОШИБКА] Сборка PyInstaller не удалась.
  pause
  exit /b 1
)

if not exist "dist\CopyShift_Fast\models" mkdir "dist\CopyShift_Fast\models"
xcopy /Y /Q "models\*.onnx" "dist\CopyShift_Fast\models\" >nul

set "ISCC="
if exist "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" set "ISCC=C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "C:\Program Files\Inno Setup 6\ISCC.exe" set "ISCC=C:\Program Files\Inno Setup 6\ISCC.exe"

if not defined ISCC (
  echo [ОШИБКА] Не найден Inno Setup 6 (ISCC.exe). Установите его: winget install JRSoftware.InnoSetup
  pause
  exit /b 1
)

echo [3/4] Собираю полный русский установщик CopyShift_Setup_%APP_VER%.exe...
"%ISCC%" "/DMyAppVersion=%APP_VER%" "/DIncludeModels=1" "installer\CopyShift.iss"
if errorlevel 1 (
  echo [ОШИБКА] Сборка полного установщика не удалась.
  pause
  exit /b 1
)

echo [4/4] Собираю лёгкий установщик обновления CopyShift_Update_%APP_VER%.exe...
"%ISCC%" "/DMyAppVersion=%APP_VER%" "/DIncludeModels=0" "installer\CopyShift.iss"
if errorlevel 1 (
  echo [ОШИБКА] Сборка установщика обновления не удалась.
  pause
  exit /b 1
)

powershell -NoProfile -Command "$files = @('dist\CopyShift_Setup_%APP_VER%.exe','dist\CopyShift_Update_%APP_VER%.exe','dist\CopyShift.exe'); $lines = foreach ($f in $files) { if (Test-Path $f) { '{0}  {1}' -f (Get-FileHash $f -Algorithm SHA256).Hash.ToLower(), (Split-Path $f -Leaf) } }; $lines | Set-Content 'dist\SHA256SUMS.txt' -Encoding ascii"

echo.
echo ============================================================
echo  РЕЛИЗ ГОТОВ!
echo   Полный установщик: %~dp0dist\CopyShift_Setup_%APP_VER%.exe
echo   Быстрое обн. (~60М): %~dp0dist\CopyShift_Update_%APP_VER%.exe
echo   Быстрая папка:     %~dp0dist\CopyShift_Fast\CopyShift.exe
echo   Один файл (.exe):  %~dp0dist\CopyShift.exe
echo   Контрольные суммы: %~dp0dist\SHA256SUMS.txt
echo ============================================================
pause

@echo off
chcp 65001 >nul
rem Добавляет Zapret++ в исключения Microsoft Defender. Класть рядом с exe.
rem Исключаются только exe этой папки (panel.exe и ZapretPlusPlus-*.exe),
rem а не папка целиком: иначе проверка отключилась бы для всего, что в неё
rem скачают. Нужны права администратора, запрос появится сам.

net session >nul 2>&1
if errorlevel 1 (
    echo Запрашиваю права администратора...
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)

set "DIR=%~dp0"
echo Добавляю в исключения Defender: %DIR%panel.exe и %DIR%ZapretPlusPlus-*.exe
powershell -NoProfile -Command "try { Add-MpPreference -ExclusionPath '%DIR%panel.exe','%DIR%ZapretPlusPlus-*.exe' -ErrorAction Stop; Write-Host 'Готово.' } catch { Write-Host ('Не получилось: ' + $_.Exception.Message); exit 1 }"
echo.
echo Если Defender уже удалил exe, скачайте его заново: теперь он не тронет файл.
pause

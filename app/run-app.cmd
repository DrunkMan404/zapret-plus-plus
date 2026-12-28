@echo off
rem Панель управления. Окно не закрывать: в нём живёт сервер.
rem PYTHONUTF8 обязателен: имена профилей приходят с эмодзи-флагами,
rem а консоль Windows по умолчанию cp1251 и падает на них с UnicodeEncodeError.
set PYTHONUTF8=1
cd /d "%~dp0"
python server.py
pause

@echo off
chcp 65001 >nul
cd /d "%~dp0"
where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" pythonw "%~dp0app.py"
) else (
    where python >nul 2>nul
    if %errorlevel%==0 (
        start "" python "%~dp0app.py"
    ) else (
        echo Python не найден в PATH. Установите Python 3.10+ или запустите: C:\Python315\python.exe app.py
        pause
    )
)

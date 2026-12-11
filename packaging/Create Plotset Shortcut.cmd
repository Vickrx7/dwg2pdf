@echo off
setlocal
set "PLOTSET_TARGET=%~dp0Plotset.exe"
if not exist "%PLOTSET_TARGET%" (
    echo Extract this file and Plotset.exe into the same folder first.
    pause
    exit /b 1
)
powershell.exe -NoProfile -Command "$ErrorActionPreference='Stop'; $exe=$env:PLOTSET_TARGET; $desktop=[Environment]::GetFolderPath('DesktopDirectory'); $shell=New-Object -ComObject WScript.Shell; $link=$shell.CreateShortcut((Join-Path $desktop 'Plotset.lnk')); $link.TargetPath=$exe; $link.WorkingDirectory=[IO.Path]::GetDirectoryName($exe); $link.IconLocation=$exe+',0'; $link.Save()"
if errorlevel 1 (
    echo Windows could not save the shortcut.
    pause
    exit /b 1
)
echo The Plotset shortcut is on your desktop.
pause

@echo off
rem nova-bot: build the desktop app and add it to the Desktop and Start menu. Run again after git pull.
setlocal
cd /d "%~dp0"
title nova-bot install

for %%c in (claude npm cargo) do (
  where %%c >nul 2>nul || (echo Missing "%%c". See "Install on Windows" in README.md. & pause & exit /b 1)
)

echo Building the UI...
cd web
if not exist node_modules (call npm ci || goto fail)
call npm run build || goto fail
cd ..

echo Building the app...
cargo build --release --manifest-path server\Cargo.toml || goto fail

echo Adding shortcuts...
powershell -NoProfile -Command ^
  "$ws = New-Object -ComObject WScript.Shell;" ^
  "foreach ($d in [Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs')) {" ^
  "  $s = $ws.CreateShortcut((Join-Path $d 'nova-bot.lnk'));" ^
  "  $s.TargetPath = '%~dp0server\target\release\nova-app.exe';" ^
  "  $s.WorkingDirectory = '%~dp0';" ^
  "  $s.IconLocation = '%~dp0nova-bot.ico';" ^
  "  $s.Description = 'nova-bot';" ^
  "  $s.Save() }" || goto fail

echo Done. Open nova-bot from your Desktop or Start menu.
pause
exit /b

:fail
echo Install failed. See the error above.
pause
exit /b 1

@echo off
rem nova-bot: build the UI and server, start it, open the browser. Double-click me.
setlocal
cd /d "%~dp0"
title nova-bot

for %%c in (claude npm cargo) do (
  where %%c >nul 2>nul || (echo Missing "%%c". See "Install on Windows" in README.md. & pause & exit /b 1)
)

echo Building the UI...
cd web
if not exist node_modules (call npm ci || goto fail)
call npm run build || goto fail
cd ..

echo Building the server...
cargo build --release --manifest-path server\Cargo.toml || goto fail

set "NOVA_DATA=%~dp0data"
set "NOVA_WEB=%~dp0web\dist"
if not defined NOVA_ADDR set "NOVA_ADDR=127.0.0.1:8080"
start "" "http://%NOVA_ADDR%"
echo nova-bot is running at http://%NOVA_ADDR%  -  close this window to stop it.
server\target\release\nova-server.exe
pause
exit /b

:fail
echo Build failed. See the error above.
pause
exit /b 1

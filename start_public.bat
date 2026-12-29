@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem Mo app va tao link cong khai tam thoi qua Cloudflare Tunnel (link doi moi lan chay).

set "CF=C:\Program Files (x86)\cloudflared\cloudflared.exe"
if not exist "%CF%" set "CF=cloudflared"
where "%CF%" >nul 2>nul
if errorlevel 1 if not exist "%CF%" (
    echo Chua cai cloudflared. Mo PowerShell va chay: winget install Cloudflare.cloudflared
    pause
    exit /b 1
)

findstr /r /b /c:"APP_PASSWORD=..*" .env >nul
if errorlevel 1 (
    echo [CANH BAO] Chua dat APP_PASSWORD trong .env - ai co link cung vao duoc app!
    pause
)

echo Dang mo app (cua so rieng)...
start "PromptReel app" cmd /k python app.py
timeout /t 8 >nul

echo.
echo Dang tao link Cloudflare. Tim dong co dang  https://....trycloudflare.com  ben duoi
echo va gui link do cho nguoi dung. Dong cua so nay = tat link.
echo.
"%CF%" tunnel --no-autoupdate --url http://127.0.0.1:7860
pause

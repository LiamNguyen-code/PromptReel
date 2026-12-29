@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === Cai dat Video AI to Prompt ===
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [LOI] Chua cai Python. Tai Python 3.11+ tai https://www.python.org/downloads/
    echo       Khi cai, NHO TICK o "Add python.exe to PATH".
    pause
    exit /b 1
)
python --version

where ffmpeg >nul 2>nul
if errorlevel 1 (
    echo.
    echo [CANH BAO] Chua co ffmpeg. App van chay duoc nhung nen cai de doc video chinh xac hon:
    echo            mo PowerShell va chay:  winget install Gyan.FFmpeg
    echo            roi dong cua so nay, mo lai.
    echo.
)

echo Dang cai thu vien Python (lan dau mat vai phut)...
python -m pip install --upgrade -r requirements.txt
if errorlevel 1 (
    echo [LOI] Cai thu vien that bai. Xem thong bao loi o tren.
    pause
    exit /b 1
)

if not exist .env (
    copy .env.example .env >nul
    echo Da tao file .env (cau hinh mac dinh).
)

echo.
echo === Cai dat xong. Bam dup run.bat de mo app. ===
echo Khi mo app, nhap Gemini API key cua ban vao o "Gemini API key" tren trang.
echo Tao key mien phi tai https://aistudio.google.com  (Get API key). Key khong duoc luu lai.
pause

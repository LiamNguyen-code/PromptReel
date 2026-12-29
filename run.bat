@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist .env (
    if exist .env.example copy .env.example .env >nul
)
python -c "import gradio, google.genai" 2>nul
if errorlevel 1 (
    echo Chua cai dat. Hay bam dup install.bat truoc.
    pause
    exit /b 1
)
echo Dang mo app tai http://127.0.0.1:7860  (dong cua so nay de tat app)
python app.py
pause

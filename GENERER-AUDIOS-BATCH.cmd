@echo off
cd /d "%~dp0"
if "%~1"=="" (
  python scripts\produce_voice.py --plan voice-data\production_plans\J01-1-FR.json
) else (
  python scripts\produce_voice.py --plan "%~1"
)
pause

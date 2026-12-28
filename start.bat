@echo off
setlocal
cd /d "%~dp0"
set "ENVDIR=%USERPROFILE%\ClippingCuts\venv"
if not exist "%ENVDIR%\ready.txt" (
  echo Pehli baar setup ho raha hai, thoda ruko...
  python -m venv "%ENVDIR%" || goto fail
  "%ENVDIR%\Scripts\python" -m pip install -q -r requirements.txt || goto fail
  echo ok> "%ENVDIR%\ready.txt"
)
start "" /min powershell -NoProfile -Command "Start-Sleep 3; Start-Process http://localhost:8765"
"%ENVDIR%\Scripts\python" app.py %*
pause
exit /b
:fail
echo Setup nahi ho paya. Upar ka error dekho.
pause

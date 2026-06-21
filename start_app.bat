@echo off
setlocal

echo [1/4] Installing Python dependencies...
pip install -r requirements.txt

echo [2/4] Installing Frontend dependencies...
cd webapp
call npm install
cd ..

echo [3/4] Launching Backend Server...
start "Backend Server" cmd /k "python server/main.py"

echo [4/4] Launching Frontend Server...
cd webapp
start "Frontend Server" cmd /k "npm run dev"
cd ..

echo.
echo ========================================================
echo   WhatsApp Automation Dashboard is Launching!
echo   Backend: http://localhost:8000
echo   Frontend: http://localhost:5173
echo ========================================================
echo.
pause

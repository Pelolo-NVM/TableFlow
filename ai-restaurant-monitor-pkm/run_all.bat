@echo off
setlocal
title TableFlow PKM Launcher

set "ROOT_DIR=%~dp0"
set "BACKEND_DIR=%ROOT_DIR%backend"
set "FRONTEND_DIR=%ROOT_DIR%frontend"

if exist "%BACKEND_DIR%\.venv\Scripts\python.exe" (
    set "PY_EXE=%BACKEND_DIR%\.venv\Scripts\python.exe"
) else if exist "%BACKEND_DIR%\venv\Scripts\python.exe" (
    set "PY_EXE=%BACKEND_DIR%\venv\Scripts\python.exe"
) else (
    echo [ERROR] Python virtual environment not found in backend\.venv or backend\venv.
    echo Please follow README.md to create the venv and install backend\requirements.txt.
    pause
    exit /b 1
)

if not exist "%FRONTEND_DIR%\node_modules" (
    echo [INFO] Installing frontend dependencies...
    pushd "%FRONTEND_DIR%"
    call npm install
    popd
)

echo [0/2] Stopping any previous TableFlow instances on ports 8001 and 5174...
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":8001 " ^| findstr "LISTENING"') do taskkill /F /PID %%a >nul 2>&1
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":5174 " ^| findstr "LISTENING"') do taskkill /F /PID %%a >nul 2>&1

echo [1/2] Starting FastAPI Backend on http://127.0.0.1:8001 ...
start "TableFlow Backend (FastAPI :8001)" cmd /k "cd /d "%BACKEND_DIR%" && "%PY_EXE%" -m uvicorn app.main:app --host 127.0.0.1 --port 8001"

echo [2/2] Starting React + Vite Frontend on http://127.0.0.1:5174 ...
start "TableFlow Frontend (Vite :5174)" cmd /k "cd /d "%FRONTEND_DIR%" && npm run dev"

timeout /t 3 /nobreak >nul
start "" "http://127.0.0.1:5174"

echo.
echo TableFlow PKM is launching!
echo - Frontend: http://127.0.0.1:5174
echo - Backend : http://127.0.0.1:8001/api/health
endlocal

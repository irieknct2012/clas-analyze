@echo off
setlocal
rem CLAS analysis launcher (Windows).
rem Drag and drop .bin (SBF) / .nmea / .pos files onto this file.
rem The truth coordinate is read from config.bat (copy config_example.bat to config.bat and edit it).
cd /d "%~dp0"

if not exist "%~dp0config.bat" (
  echo config.bat not found.
  echo Copy config_example.bat to config.bat and set LAT, LON, HGT.
  pause
  exit /b
)
call "%~dp0config.bat"

if "%~1"=="" (
  echo Drag and drop .bin, .nmea or .pos files onto this batch file.
  pause
  exit /b
)

python --version >nul 2>&1
if errorlevel 1 (
  echo Python not found. Install it from https://www.python.org/downloads/
  echo and check "Add python.exe to PATH" in the installer.
  pause
  exit /b
)

echo Checking pandas, numpy and matplotlib ...
python -m pip install --quiet -r "%~dp0requirements.txt"

:loop
if "%~1"=="" goto end
echo.
echo ===== %~nx1 =====
set MODE=--sbf
if /i "%~x1"==".nmea" set MODE=--nmea
if /i "%~x1"==".txt" set MODE=--nmea
if /i "%~x1"==".pos" set MODE=--pos
set STATOPT=
if /i "%~x1"==".pos" if exist "%~1.stat" set STATOPT=--stat "%~1.stat"
python clas_analyze.py %MODE% "%~1" %STATOPT% --truth %LAT% %LON% %HGT% --th %TH% --merge %MERGE% --out "%~dpn1_result"
shift
goto loop

:end
echo.
echo Done.
pause

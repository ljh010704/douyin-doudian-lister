@echo off
setlocal enabledelayedexpansion
REM ============================================================
REM Start Chrome (or Edge) with remote debugging port 9222
REM for the auto_listing script (douyin -> doudian auto fill).
REM
REM It AUTO-DETECTS the browser at these locations:
REM   1. C:\Program Files\Google\Chrome\Application\chrome.exe
REM   2. C:\Program Files (x86)\Google\Chrome\Application\chrome.exe
REM   3. %LOCALAPPDATA%\Google\Chrome\Application\chrome.exe
REM   4. Microsoft Edge (same Chromium engine, works the same)
REM
REM HOW TO USE:
REM   1. Close ALL Chrome/Edge windows first (profile copy needs unlocked files).
REM   2. Double-click this file. First run copies your browser profile
REM      (may take a few minutes, several GB).
REM   3. In the opened browser: login douyin.com and fxg.jinritemai.com,
REM      then open the product create page:
REM      https://fxg.jinritemai.com/ffa/g/create?version=old
REM   4. Run: python main.py "your douyin share link"
REM ============================================================

REM ---- detect browser ----
set "CHROME="
set "PROFILE_SRC=%LOCALAPPDATA%\Google\Chrome\User Data"

if exist "C:\Program Files\Google\Chrome\Application\chrome.exe" (
  set "CHROME=C:\Program Files\Google\Chrome\Application\chrome.exe"
)
if not defined CHROME if exist "C:\Program Files (x86)\Google\Chrome\Application\chrome.exe" (
  set "CHROME=C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"
)
if not defined CHROME if exist "%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe" (
  set "CHROME=%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"
)

if not defined CHROME if exist "C:\Program Files\Microsoft\Edge\Application\msedge.exe" (
  set "CHROME=C:\Program Files\Microsoft\Edge\Application\msedge.exe"
  set "PROFILE_SRC=%LOCALAPPDATA%\Microsoft\Edge\User Data"
)
if not defined CHROME if exist "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" (
  set "CHROME=C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
  set "PROFILE_SRC=%LOCALAPPDATA%\Microsoft\Edge\User Data"
)

if not defined CHROME (
  echo [ERROR] Neither Chrome nor Edge was found on this computer.
  echo Please install Google Chrome first:
  echo   https://www.google.com/chrome/
  echo Or edit this file and set CHROME manually to your chrome.exe path.
  pause
  exit /b 1
)

echo Found browser: !CHROME!

REM ---- copy profile on first run ----
set "PROFILE=%USERPROFILE%\chrome-cdp-profile"

set NEEDCOPY=0
if not exist "!PROFILE!\Local State" set NEEDCOPY=1
if not exist "!PROFILE!\Default\Network\Cookies" set NEEDCOPY=1

if "!NEEDCOPY!"=="1" (
  echo Creating profile copy, please wait -- this can take several minutes...
  echo Note: locked or missing files ^(open browser^) are skipped automatically.
  robocopy "!PROFILE_SRC!" "!PROFILE!" /E ^
    /XD Cache "Code Cache" GPUCache Sessions "Service Worker" SharedStorage Crashpad GraphiteDawnCache SwReporter component_crx_cache Temp ^
    /XF lockfile ^
    /NFL /NDL /NJH /NJS

  REM robocopy exit codes 0-7 are fine; >=8 just means some locked files
  REM were skipped - acceptable as long as the key files are present.
  if not exist "!PROFILE!\Local State" (
    echo [ERROR] Profile copy failed - key file Local State is missing.
    echo Close ALL Chrome/Edge windows and run this file again.
    pause
    exit /b 1
  )
  if not exist "!PROFILE!\Default\Network\Cookies" (
    echo [WARN] Cookies file was not copied ^(locked by a running browser^).
    echo The debug browser may start without your login state -
    echo just login douyin.com / fxg.jinritemai.com inside it once.
  ) else (
    echo Profile copy done.
  )
)

REM ---- start with debug port ----
REM NOTE: do NOT add --no-sandbox on Windows. Native Chrome + sandbox is
REM required; running without sandbox causes renderer kills
REM (RESULT_CODE_KILLED_BAD_MESSAGE) on the doudian publish page.
echo Starting browser with debug port 9222...
start "" "!CHROME!" --remote-debugging-port=9222 --disable-gpu --user-data-dir="%PROFILE%" https://www.douyin.com

echo.
echo Done. Next steps:
echo   1. Login douyin.com and fxg.jinritemai.com in this browser.
echo   2. Open https://fxg.jinritemai.com/ffa/g/create?version=old
echo   3. Run: python main.py "your douyin share link"
pause

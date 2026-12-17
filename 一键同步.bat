@echo off
chcp 936 >nul
setlocal enabledelayedexpansion
set "GIT_PAGER=cat"
set "PAGER=cat"
title 同步到 GitHub - GF300
cd /d "%~dp0"

set "API_PUSH=%~dp0tools\push_api.py"

echo ==========================================
echo    同步到 GitHub   tjuchq/GF300
echo ==========================================
echo.

rem ---------- 0. 找 git ----------
git --version >nul 2>nul
if errorlevel 1 (
  set "GITDIR="
  if exist "C:/Program Files/Git/cmd/git.exe" set "GITDIR=C:/Program Files/Git/cmd"
  if not defined GITDIR if exist "C:/Program Files (x86)/Git/cmd/git.exe" set "GITDIR=C:/Program Files (x86)/Git/cmd"
  if not defined GITDIR if exist "%LOCALAPPDATA%\Programs\Git\cmd\git.exe" set "GITDIR=%LOCALAPPDATA%\Programs\Git\cmd"
  if not defined GITDIR if exist "%LOCALAPPDATA%\Programs\Git\bin\git.exe" set "GITDIR=%LOCALAPPDATA%\Programs\Git\bin"
  if not defined GITDIR if exist "D:/workbuddy/resources/vendor/PortableGit/cmd/git.exe" set "GITDIR=D:/workbuddy/resources/vendor/PortableGit/cmd"
  if not defined GITDIR if exist "D:/workbuddy/resources/vendor/PortableGit/mingw64/bin/git.exe" set "GITDIR=D:/workbuddy/resources/vendor/PortableGit/mingw64/bin"
  if not defined GITDIR if exist "%USERPROFILE%\.qoder-cn\bin\git\cmd\git.exe" set "GITDIR=%USERPROFILE%\.qoder-cn\bin\git\cmd"
  if not defined GITDIR if exist "%USERPROFILE%\.qoder-cn\bin\git\mingw64\bin\git.exe" set "GITDIR=%USERPROFILE%\.qoder-cn\bin\git\mingw64\bin"
  if not defined GITDIR (
    echo [FAIL] 找不到 git.exe，请先装 Git for Windows 或把 git 加进 PATH。
    goto fail
  )
  set "PATH=!GITDIR!;!PATH!"
  echo 使用 git：!GITDIR!
)

rem ---------- 0b. 找 python ----------
set "PY="
python -c "import sys" >nul 2>nul
if not errorlevel 1 set "PY=python"
if not defined PY if exist "D:/python38/python/python.exe" set "PY=D:/python38/python/python.exe"
if not defined PY (
  echo [FAIL] 找不到 python。
  goto fail
)

rem ---------- 1. 确认是仓库 ----------
git rev-parse --is-inside-work-tree >nul 2>nul
if errorlevel 1 (
  echo [FAIL] 当前目录不是 git 仓库：
  echo        %CD%
  goto fail
)
if not exist "%API_PUSH%" (
  echo [FAIL] 找不到推送脚本：
  echo        %API_PUSH%
  goto fail
)

rem ---------- 2. 查状态：以 GitHub API 的远端 tree 为准，不看本地 origin 引用 ----------
"%PY%" "%API_PUSH%" "%CD%" --status
set "ST=%ERRORLEVEL%"
if "%ST%"=="0" (
  echo.
  echo [OK] 线上已是最新，无需同步。
  goto done
)
if not "%ST%"=="2" (
  echo.
  echo [FAIL] 查询线上状态失败，请看上面的报错。
  goto fail
)

if /i "%~1"=="--check" (
  echo.
  echo [CHECK] 只检查不推送。去掉 --check 再运行即可同步。
  goto done
)

rem ---------- 3. 提交 ----------
set "MSG=%~1"
if /i "%MSG%"=="--check" set "MSG="
if /i "%MSG%"=="--yes" set "MSG="
if "%MSG%"=="" set "MSG=一键同步"
set "NOPAUSE=0"
if /i "%~1"=="--yes" set "NOPAUSE=1"
if /i "%~2"=="--yes" set "NOPAUSE=1"

set "CHANGES=0"
for /f "delims=" %%i in ('git status --porcelain') do set /a CHANGES+=1
if "%NOPAUSE%"=="0" (
  echo.
  if "%CHANGES%"=="0" (
    echo 按任意键开始同步到线上，要取消请直接关窗口 ...
  ) else (
    echo 按任意键开始提交并同步到线上，要取消请直接关窗口 ...
  )
  pause >nul
)
if not "%CHANGES%"=="0" (
  git add -A
  git commit -q -m "!MSG!"
  if errorlevel 1 (
    echo [FAIL] 提交失败，请看上面的 git 报错。
    goto fail
  )
  echo [OK] 已提交：!MSG!
)

rem ---------- 4. 推送并复核（GitHub Git Data API；本机 git push 连不上 GitHub，直接走 API）----------
echo.
"%PY%" "%API_PUSH%" "%CD%" --align
if errorlevel 1 (
  echo.
  echo [FAIL] 推送失败，请看上面的报错。
  goto fail
)

echo.
echo GitHub Pages 约 60-90 秒后生效，浏览器请按 Ctrl+Shift+R 强刷。
goto done

:fail
echo.
pause
exit /b 1

:done
echo.
pause
exit /b 0

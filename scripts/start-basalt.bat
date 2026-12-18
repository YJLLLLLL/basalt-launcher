@echo off
REM Basalt 引擎启动脚本模板（Windows）
REM
REM 用法：
REM   1. 复制成 start-basalt.bat，按你的部署改下面的 BASALT_BIN / MODEL / PORT / API_KEY
REM   2. 双击运行
REM   3. 想让启动器界面直接拉起引擎，就在 basalt-launcher.json 里写：
REM        "engine_cmd": "D:\\basalt\\start-basalt.bat",
REM        "engine_cwd": "D:\\basalt"
REM      之后在启动器顶栏点「启动引擎 / 停止引擎」即可。
REM
REM 注意：脚本里的 API_KEY 是敏感信息，不要提交到公开仓库。
REM 建议用环境变量传入：set BASALT_API_KEY=xxx

setlocal
if "%BASALT_BIN%"=="" set "BASALT_BIN=D:\basalt\bin\basalt.exe"
if "%BASALT_MODEL%"=="" set "BASALT_MODEL=D:\basalt\models\your-model.basalt"
if "%BASALT_HOST%"=="" set "BASALT_HOST=127.0.0.1"
if "%BASALT_PORT%"=="" set "BASALT_PORT=8080"
if "%BASALT_MAX_RUNNING%"=="" set "BASALT_MAX_RUNNING=3"

if not exist "%BASALT_BIN%" (
  echo 找不到引擎可执行文件：%BASALT_BIN% ^(用 BASALT_BIN 环境变量指定^)
  exit /b 1
)

echo 启动 Basalt：%BASALT_BIN% serve --host %BASALT_HOST% --port %BASALT_PORT% --max-running %BASALT_MAX_RUNNING% --model %BASALT_MODEL%

if "%BASALT_API_KEY%"=="" (
  "%BASALT_BIN%" serve --host %BASALT_HOST% --port %BASALT_PORT% --max-running %BASALT_MAX_RUNNING% --model "%BASALT_MODEL%"
) else (
  "%BASALT_BIN%" serve --host %BASALT_HOST% --port %BASALT_PORT% --max-running %BASALT_MAX_RUNNING% --model "%BASALT_MODEL%" --api-key "%BASALT_API_KEY%"
)
endlocal

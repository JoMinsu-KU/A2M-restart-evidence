@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
set "MODE=%~1"
set "DOUBLECLICK="
if not defined MODE set "DOUBLECLICK=1"
if not defined MODE set "MODE=live"
if /i "%MODE%"=="help" goto help
if /i "%MODE%"=="--help" goto help
if /i "%MODE%"=="/?" goto help
if /i "%MODE%"=="viewer" goto viewer
if /i "%MODE%"=="live" goto python
if /i "%MODE%"=="inspection" goto python
if /i "%MODE%"=="meters" goto python
if /i "%MODE%"=="meters-gpt" goto python
if /i "%MODE%"=="meters-capture" goto python
if /i "%MODE%"=="lines" goto python
if /i "%MODE%"=="lines-gpt" goto python
if /i "%MODE%"=="lines-capture" goto python
if /i "%MODE%"=="reconfig" goto python
if /i "%MODE%"=="adaptive" goto python
if /i "%MODE%"=="confirmatory" goto python
if /i "%MODE%"=="bridge" goto python
if /i "%MODE%"=="all" goto python
echo Unknown mode. Type start.cmd help.
set "RESULT=2"
goto finish

:python
if defined DIECAST_PYTHON goto explicit
if exist "%USERPROFILE%\anaconda3\python.exe" goto anaconda
where.exe python.exe >nul 2>nul || goto missing
set "RUNNER=python.exe"
goto dispatch

:explicit
if not exist "%DIECAST_PYTHON%" goto missing
set "RUNNER=%DIECAST_PYTHON%"
goto dispatch

:anaconda
set "RUNNER=%USERPROFILE%\anaconda3\python.exe"

:dispatch
if /i "%MODE%"=="adaptive" goto adaptive
if /i "%MODE%"=="confirmatory" goto confirmatory
if /i "%MODE%"=="bridge" goto bridge
if /i "%MODE%"=="reconfig" goto reconfig
if /i "%MODE%"=="meters" goto meters
if /i "%MODE%"=="meters-gpt" goto meters_gpt
if /i "%MODE%"=="meters-capture" goto meters_capture
if /i "%MODE%"=="lines" goto lines
if /i "%MODE%"=="lines-gpt" goto lines_gpt
if /i "%MODE%"=="lines-capture" goto lines_capture
if /i "%MODE%"=="inspection" goto inspection
if /i "%MODE%"=="all" goto all
echo Starting the simulated casting cycle in NVIDIA Isaac Sim ...
"%RUNNER%" "tools\pipeline.py" physics --case normal --show
goto status

:inspection
"%RUNNER%" "tools\pipeline.py" open
goto status

:reconfig
"%RUNNER%" "tools\verify_reconfig_study.py"
goto status

:adaptive
"%RUNNER%" "tools\verify_adapt_study.py"
goto status

:meters
"%RUNNER%" "tools\pipeline.py" compare-meters
goto status

:meters_gpt
"%RUNNER%" "tools\pipeline.py" compare-meters --gpt
goto status

:meters_capture
"%RUNNER%" "tools\pipeline.py" capture-meters
goto status

:lines
"%RUNNER%" "tools\pipeline.py" compare-lines
goto status

:lines_gpt
"%RUNNER%" "tools\pipeline.py" compare-lines --gpt
goto status

:lines_capture
"%RUNNER%" "tools\pipeline.py" capture-lines
goto status

:all
"%RUNNER%" "tools\pipeline.py" all
goto status

:viewer
if not exist "evidence\viewer.html" goto no_viewer
start "" "%CD%\evidence\viewer.html"
goto status

:no_viewer
echo Missing evidence\viewer.html. Rebuild it with python tools\pipeline.py viewer.
set "RESULT=1"
goto finish

:confirmatory
"%RUNNER%" tools\summarize_confirm_study.py "%~2"
set "RESULT=%ERRORLEVEL%"
goto finish

:bridge
"%RUNNER%" tools\run_bridge_study.py --mode audit --run "%~2"
set "RESULT=%ERRORLEVEL%"
goto finish

:missing
echo Cannot find Python. Set DIECAST_PYTHON to a Python executable, or use start.cmd viewer.
set "RESULT=1"
goto finish

:help
echo start.cmd             Run the live casting cycle in Isaac Sim.
echo start.cmd inspection  Open the maintenance and operator review controls.
echo start.cmd meters      Run the rule checklist on both recorded meter cases.
echo start.cmd meters-gpt  Compare the rule checklist with live GPT (uses the API key).
echo start.cmd meters-capture  Reacquire the paired meter cases in Isaac Sim.
echo start.cmd lines       Compare two casting lines with and without IBM maintenance evidence.
echo start.cmd lines-gpt   Run the paired line study with live GPT and graph rules.
echo start.cmd lines-capture  Record normal supply, low pressure and the missing handover in Isaac Sim.
echo start.cmd reconfig    Verify the recorded AAS, valve challenge results and PhysX films offline.
echo start.cmd adaptive    Recheck the alternate inspection study and replay stored agent evidence offline.
echo start.cmd confirmatory RUN_ID    Verify the held-out AssetOpsBench and die-casting study offline.
echo start.cmd bridge RUN_ID          Verify real measurement replay and simulated evidence checks offline.
echo start.cmd viewer      Open the recorded offline viewer without Python.
echo start.cmd all         Rebuild the scene, test cases, physics, film and viewer.
set "RESULT=0"
goto finish

:status
set "RESULT=%ERRORLEVEL%"
:finish
if not "%RESULT%"=="0" if defined DOUBLECLICK pause
popd
exit /b %RESULT%

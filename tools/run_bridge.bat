@echo off
rem Rebocap dongle -> stock SlimeVR Server bridge (close the Rebocap app first)
cd /d "%~dp0"
python rebocap_slimevr_bridge.py %*
pause

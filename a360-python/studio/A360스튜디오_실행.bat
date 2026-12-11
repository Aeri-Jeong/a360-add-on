@echo off
rem A360 Studio: double-click to open the app window. Closing this black window stops the studio.
chcp 65001 > nul
python -m a360studio app
if errorlevel 1 pause

@echo off
net session >nul 2>&1
if errorlevel 1 (echo Run as administrator. & pause & exit /b 1)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_mirrored_firewall.ps1"

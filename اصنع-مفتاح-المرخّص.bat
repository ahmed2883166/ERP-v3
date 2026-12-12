@echo off
rem ERP-v3 license: create vendor key + license this machine (once)
powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0tools\license_wizard.ps1" -Action Keygen

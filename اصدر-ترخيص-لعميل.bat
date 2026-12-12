@echo off
rem ERP-v3 license: issue a customer license from a fingerprint file
powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0tools\license_wizard.ps1" -Action Issue

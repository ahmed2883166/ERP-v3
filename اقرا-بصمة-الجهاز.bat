@echo off
rem ERP-v3 license: read this machine fingerprint into a JSON file
powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0tools\license_wizard.ps1" -Action Fingerprint

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
Push-Location $root
try {
    $venv = Join-Path $PSScriptRoot '.venv'
    $python = Join-Path $venv 'Scripts\python.exe'
    if (-not (Test-Path $python)) {
        & py -3.12 -m venv $venv
        if ($LASTEXITCODE -ne 0) { throw 'Install 64-bit Python 3.12 and its Python Launcher first.' }
    }
    & $python -c "import struct,sys; sys.exit(0 if sys.version_info[:2] == (3,12) and struct.calcsize('P') == 8 else 1)"
    if ($LASTEXITCODE -ne 0) { throw 'This build requires 64-bit Python 3.12.' }
    & $python -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Could not install project dependencies.' }
    & $python -m pip install nuitka==4.4.3 ordered-set zstandard tzdata
    if ($LASTEXITCODE -ne 0) { throw 'Could not install compiler dependencies.' }
    & $python 'build\nuitka\build_backend.py' --jobs 2 --vendor-pyc
    if ($LASTEXITCODE -ne 0) { throw 'Build failed. Keep the error log; do not distribute any output.' }
    Write-Host 'Build complete. Check build\nuitka\out\erp_entry.dist\erp-backend.exe. Run the Windows verification before distribution.'
} finally {
    Pop-Location
}

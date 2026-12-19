param(
    [ValidateSet('mingw64', 'msvc')]
    [string]$Compiler = 'mingw64'
)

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
    & $python -c "import platform,struct,sys; sys.exit(0 if sys.version_info[:2] == (3,12) and struct.calcsize('P') == 8 and platform.machine().lower() in ('amd64', 'x86_64') else 1)"
    if ($LASTEXITCODE -ne 0) { throw 'This build requires x64 Python 3.12 (Windows AMD64).' }
    & $python -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Could not install project dependencies.' }
    & $python -m pip install nuitka==4.4.3 ordered-set zstandard tzdata
    if ($LASTEXITCODE -ne 0) { throw 'Could not install compiler dependencies.' }
    Write-Host "Building with $Compiler. The first MinGW64 build can download the compiler."
    & $python 'build\nuitka\build_backend.py' --jobs 2 --vendor-pyc --windows-compiler $Compiler
    if ($LASTEXITCODE -ne 0) {
        if ($Compiler -eq 'mingw64') {
            throw 'MinGW64 build failed. Keep the error log. If the compiler is the problem and MSVC is installed, rerun with -Compiler msvc. Do not distribute any output from the failed run.'
        }
        throw 'MSVC build failed. Keep the error log; do not distribute any output from the failed run.'
    }
    Write-Host 'Build complete. Check build\nuitka\out\erp_entry.dist\erp-backend.exe. Run the Windows verification before distribution.'
} finally {
    Pop-Location
}

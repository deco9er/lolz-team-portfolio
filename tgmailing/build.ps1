$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    py -3.10 -m venv .venv
    if ($LASTEXITCODE) { throw 'Python 3.10 x64 is required' }
    $python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    & $python -m pip install -r requirements.txt
    if ($LASTEXITCODE) { throw 'Dependency installation failed' }
    & $python -m PyInstaller --noconfirm --clean --onefile --windowed --hidden-import python_socks.async_.asyncio --name TgMailing app.py
    if ($LASTEXITCODE) { throw 'Build failed' }
} finally {
    Pop-Location
}

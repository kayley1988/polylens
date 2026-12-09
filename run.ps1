Set-Location -LiteralPath $PSScriptRoot

$py = "python"
if (Test-Path ".venv\Scripts\python.exe") {
    $py = ".venv\Scripts\python.exe"
} else {
    & python -m venv .venv
    $py = ".venv\Scripts\python.exe"
}

& $py -m pip install -q --disable-pip-version-check -r requirements.txt

Write-Host ""
Write-Host "  多语镜 PolyLens" -ForegroundColor DarkYellow
Write-Host "  http://127.0.0.1:8765" -ForegroundColor Green
Write-Host ""

& $py -m uvicorn app.main:app --host 0.0.0.0 --port 8765
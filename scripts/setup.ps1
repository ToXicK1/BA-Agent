# First-time setup on Windows. Safe to run again: it never overwrites .env.
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
foreach ($tool in "uv", "npm") {
  if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { throw "$tool is not installed. See README.md." }
}
Push-Location (Join-Path $root "backend")
try {
  uv sync
  if ($LASTEXITCODE) { throw "uv sync failed" }
  $envFile = Join-Path $root ".env"
  if (-not (Test-Path $envFile)) {
    $key = uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    $password = uv run python -c "import secrets; print(secrets.token_urlsafe(24))"
    $text = (Get-Content (Join-Path $root ".env.example") -Raw) -replace "(?m)^BIP_ENCRYPTION_KEY=.*$", "BIP_ENCRYPTION_KEY=$key" -replace "(?m)^POSTGRES_PASSWORD=.*$", "POSTGRES_PASSWORD=$password"
    [IO.File]::WriteAllText($envFile, $text)
    Write-Host "Created .env with new keys. Back it up: without BIP_ENCRYPTION_KEY, saved API keys cannot be read."
  }
} finally { Pop-Location }
Push-Location (Join-Path $root "frontend")
try {
  npm ci
  if ($LASTEXITCODE) { throw "npm ci failed" }
  npm run build
  if ($LASTEXITCODE) { throw "frontend build failed" }
} finally { Pop-Location }
Write-Host "Ready. Start with scripts\start.ps1 and open http://localhost:8400"

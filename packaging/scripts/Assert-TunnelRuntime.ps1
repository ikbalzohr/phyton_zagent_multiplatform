param(
  [Parameter(Mandatory=$true)][string]$PythonRoot
)
$ErrorActionPreference = "Stop"
$python = Join-Path $PythonRoot "python.exe"
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
  throw "Missing portable Tunnel Python: $python"
}
& $python -c "import fastapi, uvicorn, httpx, jsonschema; from jsonschema import Draft202012Validator; import referencing, rpds, attrs, jsonschema_specifications"
if ($LASTEXITCODE -ne 0) {
  throw "Tunnel runtime dependencies incomplete. Rebuild with current agents/tunnel/engine/requirements.txt and matching hashed lock/wheelhouse."
}

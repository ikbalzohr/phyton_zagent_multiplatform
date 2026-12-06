param([Parameter(Mandatory=$true)][string]$VendorRoot)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath $VendorRoot).Path
$required = @(
  'pywin32.pth','win32/lib/pywin32_bootstrap.py','win32com/client/__init__.py',
  'win32/lib/pywintypes.py','pythoncom.py','pywin32_system32/pythoncom27.dll',
  'pywin32_system32/pywintypes27.dll','comtypes/client/__init__.py',
  'pywin32-228.dist-info/METADATA','comtypes-1.2.1.dist-info/METADATA'
)
foreach ($p in $required) {
  if (-not (Test-Path -LiteralPath (Join-Path $root $p) -PathType Leaf)) {
    throw "Missing ArcMap Python 2.7 COM dependency: $p"
  }
}
$inventory = Get-Content -LiteralPath (Join-Path $root 'vendor27-manifest.json') -Raw | ConvertFrom-Json
$lock = (Get-FileHash -LiteralPath (Join-Path $PSScriptRoot 'arcmap-vendor27.requirements.lock')).Hash
if ($inventory.lock_sha256 -ne $lock -or $inventory.python -ne 'cp27-win32' -or $inventory.compatibility_revision -ne 'comtypes-1.2.1-py27-arcobjects-v1') { throw 'ArcMap vendor27 lock/ABI mismatch' }
$entries = @{}
foreach ($entry in $inventory.files) {
  $p = [string]$entry.path
  if ($p -notmatch '^[A-Za-z0-9_. /-]+$' -or $p.StartsWith('/') -or ($p.Split('/') -contains '..') -or $entries.ContainsKey($p)) { throw 'Invalid vendor inventory path' }
  $entries[$p] = $entry
}
$actual = @(Get-ChildItem -LiteralPath $root -Recurse -File | Where-Object {$_.FullName -ne (Join-Path $root 'vendor27-manifest.json')})
if ($actual.Count -ne $entries.Count -or $actual.Count -lt $required.Count) { throw 'ArcMap vendor27 inventory count mismatch' }
foreach ($f in $actual) {
  $p = $f.FullName.Substring($root.Length).TrimStart('\').Replace('\','/')
  if ($p -match '(^|/)__pycache__/|^comtypes/gen/|\.py[co]$' -or -not $entries.ContainsKey($p) -or $entries[$p].size -ne $f.Length -or (Get-FileHash -LiteralPath $f.FullName).Hash -ne $entries[$p].sha256) {
    throw "ArcMap vendor27 inventory mismatch: $p"
  }
}
foreach ($dll in @('pythoncom27.dll','pywintypes27.dll')) {
  $bytes = [IO.File]::ReadAllBytes((Join-Path $root ('pywin32_system32/' + $dll)))
  $pe = [BitConverter]::ToInt32($bytes,60)
  if ([BitConverter]::ToUInt32($bytes,$pe) -ne 0x4550 -or [BitConverter]::ToUInt16($bytes,$pe+4) -ne 0x014c) { throw "ArcMap vendor27 DLL is not x86: $dll" }
}
Write-Output "ARCMAP_VENDOR27_VALIDATED files=$($actual.Count) abi=cp27-win32"

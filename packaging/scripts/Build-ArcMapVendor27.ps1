[CmdletBinding()]
param(
  [Parameter(Mandatory=$true)][string]$BootstrapPython,
  [Parameter(Mandatory=$true)][string]$Wheelhouse,
  [Parameter(Mandatory=$true)][string]$OutputRoot
)
$ErrorActionPreference = 'Stop'
$python = (Get-Command $BootstrapPython -CommandType Application -ErrorAction Stop).Source
$wheels = (Resolve-Path -LiteralPath $Wheelhouse).Path
$out = [IO.Path]::GetFullPath($OutputRoot)
if (Test-Path -LiteralPath $out) {
  & (Join-Path $PSScriptRoot 'Assert-ArcMapVendor27.ps1') -VendorRoot $out
  return
}
$parent = Split-Path $out -Parent
New-Item -ItemType Directory -Path $parent -Force | Out-Null
$stage = $out + '.candidate-' + [guid]::NewGuid().ToString('N')
$lock = Join-Path $PSScriptRoot 'arcmap-vendor27.requirements.lock'
# The modern build interpreter only extracts pinned foreign-platform wheels.
# Never run Python 2 pip, post-install hooks, or register COM globally.
& $python -m pip install --disable-pip-version-check --no-index --find-links $wheels --no-deps --no-compile --require-hashes --only-binary=:all: --platform win32 --python-version 27 --implementation cp --abi cp27m --target $stage -r $lock
if ($LASTEXITCODE -ne 0) { throw 'ArcMap vendor27 offline wheel install failed; candidate not published.' }
& $python (Join-Path $PSScriptRoot 'Patch-ArcMapVendor27.py') $stage
if ($LASTEXITCODE -ne 0) { throw 'ArcMap vendor27 compatibility patch failed; candidate not published.' }
$entries = @(Get-ChildItem -LiteralPath $stage -Recurse -File | Sort-Object FullName | ForEach-Object {
  [pscustomobject]@{path=$_.FullName.Substring($stage.Length).TrimStart('\').Replace('\','/');size=$_.Length;sha256=(Get-FileHash -LiteralPath $_.FullName).Hash}
})
$inventory = [pscustomobject]@{python='cp27-win32';compatibility_revision='comtypes-1.2.1-py27-arcobjects-v1';lock_sha256=(Get-FileHash -LiteralPath $lock).Hash;files=$entries}
[IO.File]::WriteAllText((Join-Path $stage 'vendor27-manifest.json'),(($inventory|ConvertTo-Json -Depth 5)+[Environment]::NewLine),[Text.UTF8Encoding]::new($false))
& (Join-Path $PSScriptRoot 'Assert-ArcMapVendor27.ps1') -VendorRoot $stage
[IO.Directory]::Move($stage,$out)
Write-Output "ARCMAP_VENDOR27_BUILD_PASS $out"

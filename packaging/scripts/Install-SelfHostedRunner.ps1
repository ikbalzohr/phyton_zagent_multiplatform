# Install-SelfHostedRunner.ps1 — install (configure only) the GitHub Actions
# self-hosted runner for ikbalzohr/phyton_zagent_multiplatform on Windows.
#
# This script DOWNLOADS the runner, extracts it and registers it with the
# one-time token from GitHub Settings > Actions > Runners. It does NOT start
# the runner and does NOT install it as a Windows service: the runner must
# run interactively in the owner's session (run.cmd), because Zagent has
# no Session0 service as default and ArcMap/Desktop/dashboard need the
# interactive session. See docs/SELF_HOSTED_RUNNER_WINDOWS.md.
#
# Token handling: -Token is passed on the command line / in the owner's
# interactive session only. It is NEVER written to disk by this script,
# NEVER written to any log, and NEVER printed. (The runner's own config.cmd
# stores its own credentials file under the runner folder, as designed by
# GitHub — that is the runner's storage, not this script writing the token.)
param(
    [Parameter(Mandatory = $true)][string]$Token,
    [string]$RunnerRoot = (Join-Path $env:LOCALAPPDATA 'Zagent-Runner'),
    [string]$Labels = 'windows,zagent'
)

$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') { throw 'This installer is Windows-only.' }
if (-not $Token) { throw 'A runner registration token is required. Get it from GitHub Settings > Actions > Runners > New self-hosted runner (it is shown once).' }
if ($RunnerRoot -match '^[A-Za-z]:\\Users\\[^\\]+$') {
    # RunnerRoot must be a dedicated folder, never a user profile root.
    throw 'RunnerRoot must be a dedicated folder (default is %LOCALAPPDATA%\Zagent-Runner).'
}

$RunnerRoot = [IO.Path]::GetFullPath($RunnerRoot)
if (Test-Path -LiteralPath (Join-Path $RunnerRoot 'config.cmd') -PathType Leaf) {
    throw "A runner is already configured in $RunnerRoot. Remove that folder first if you really want to re-register, or use the existing runner."
}
New-Item -ItemType Directory -Force -Path $RunnerRoot | Out-Null

# Resolve the latest runner release from GitHub (public API, no token needed).
# Download URL pattern: https://github.com/actions/runner/releases/download/<tag>/actions-runner-win-x64-<version>.zip
Write-Output 'Resolving the latest GitHub Actions runner release...'
$latest = Invoke-RestMethod -Uri 'https://api.github.com/repos/actions/runner/releases/latest' -TimeoutSec 30
$tag = [string]$latest.tag_name
if (-not $tag) { throw 'Could not resolve the latest runner release from api.github.com.' }
$version = $tag.TrimStart('v')
$downloadUrl = "https://github.com/actions/runner/releases/download/$tag/actions-runner-win-x64-$version.zip"
$zipPath = Join-Path $env:TEMP ("actions-runner-win-x64-$version.zip")
Write-Output "Downloading runner $version ..."
try {
    Invoke-WebRequest -Uri $downloadUrl -OutFile $zipPath -TimeoutSec 300
}
catch {
    throw "Runner download failed from $downloadUrl : $($_.Exception.Message)"
}
if (-not (Test-Path -LiteralPath $zipPath -PathType Leaf)) { throw "Runner download produced no file: $zipPath" }

Write-Output "Extracting runner to $RunnerRoot ..."
Expand-Archive -LiteralPath $zipPath -DestinationPath $RunnerRoot -Force
Remove-Item -LiteralPath $zipPath -Force

# Register the runner. The token is passed only as a process argument to
# config.cmd (GitHub's own tool) and is never echoed, logged or stored here.
Push-Location $RunnerRoot
try {
    & .\config.cmd --url 'https://github.com/ikbalzohr/phyton_zagent_multiplatform' --token $Token --labels $Labels --work '_work' --unattended
    if ($LASTEXITCODE -ne 0) { throw "Runner registration failed (exit code $LASTEXITCODE). The token is single-use and may have expired — generate a new one in GitHub Settings > Actions > Runners." }
}
finally {
    Pop-Location
}

Write-Output ''
Write-Output 'Runner registered. It is NOT running yet and NOT installed as a service.'
Write-Output 'Start it interactively in the owner session with:'
Write-Output "  cd /d $RunnerRoot"
Write-Output '  .\run.cmd'
Write-Output 'Keep that window open while you want auto-deploy to work. Closing it stops deploys; it does not stop Zagent Core.'

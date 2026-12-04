# Deploy-ZagentMultiPlatform.ps1 — apply a published Core/Launcher/Setup
# payload to an existing owner install of Zagent Multi Platform.
#
# What this script DOES:
#   - Verifies the publish output and the existing install (paths only).
#   - Refuses to proceed while Core/Tunnel is running (never force-kills).
#   - Backs up every file it is about to overwrite, with a SHA256 manifest.
#   - Copies ONLY the published files over the install; never deletes the
#     install root, never touches data/, config/ or credentials.
#   - Verifies every copied file by SHA256 against the publish output.
#   - Writes INSTALLED_VERSION.json in the install root when -InstalledCommit
#     is given, so the dashboard check-update endpoint can compare the
#     installed commit with origin/zagent-v1 without guessing from dates.
#   - On a copy/verify failure BEFORE Core is started, restores the backup.
#   - Optionally starts Core again via the repo's own
#     packaging/scripts/Start-OwnerCore.ps1, then health-checks the dashboard.
#
# What it does NOT do (fail-closed, by design):
#   - No stop command exists in this repo: there is no Stop script under
#     packaging/scripts. The only verified stop/start mechanism in the repo
#     docs is the owner dashboard management API at https://localhost:19444
#     (see docs/ARCMAP_INSTALLED_DEPLOYMENT_20261107.md and
#     maintenance/owner_task_reconcile.py), which needs the owner's live
#     dashboard session/cookie. This script therefore NEVER calls
#     Stop-Process and NEVER guesses a stop command: if Core/Tunnel is
#     running, it fails and tells the owner to stop it via the dashboard.
#   - After Core has been started with the new payload, a failed health
#     check is NOT auto-rolled-back (Core is running, files are locked).
#     It reports the failure and tells the owner how to restore manually.
#
# Copy layout (mirrors packaging/scripts/Build-ProductionPayload.ps1):
#   PublishRoot\core\*            -> InstallRoot\  (recursive)
#   PublishRoot\launcher\Zagent.Launcher.exe -> InstallRoot\Zagent.Launcher.exe
#   PublishRoot\setup\Zagent.Setup.exe       -> InstallRoot\Zagent.Setup.exe
# PublishRoot is the common -OutputRoot passed to Publish-Core/Launcher/Setup:
# Publish-ZagentProject writes each project to <OutputRoot>\<name>.
param(
    [Parameter(Mandatory = $true)][string]$InstallRoot,
    [Parameter(Mandatory = $true)][string]$PublishRoot,
    [Parameter(Mandatory = $true)][string]$BackupRoot,
    [switch]$StartCore,
    [string]$InstalledCommit = '',
    [string]$DotnetRoot = '',
    [string]$DashboardUrl = 'https://localhost:19444',
    [int]$HealthCheckRetries = 12,
    [int]$HealthCheckDelaySeconds = 10
)

$ErrorActionPreference = 'Stop'

function Get-FileSha256([string]$Path) {
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
}

function Test-Dashboard([string]$Url) {
    # The dashboard uses the owner's enrolled (self-signed) certificate, so
    # accept any certificate here. This is a reachability probe only: no
    # credentials are sent and nothing is logged from the response body.
    $handler = New-Object System.Net.Http.HttpClientHandler
    $handler.ServerCertificateCustomValidationCallback = { $true }
    $client = New-Object System.Net.Http.HttpClient($handler)
    $client.Timeout = [TimeSpan]::FromSeconds(10)
    try {
        $response = $client.GetAsync($Url).GetAwaiter().GetResult()
        return ($null -ne $response)
    }
    catch {
        return $false
    }
    finally {
        $client.Dispose()
        $handler.Dispose()
    }
}

$InstallRoot = [IO.Path]::GetFullPath($InstallRoot).TrimEnd('\')
$PublishRoot = [IO.Path]::GetFullPath($PublishRoot).TrimEnd('\')
$BackupRoot = [IO.Path]::GetFullPath($BackupRoot).TrimEnd('\')
$sourceRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
if ($BackupRoot.Equals($InstallRoot, [StringComparison]::OrdinalIgnoreCase) -or
    $BackupRoot.StartsWith($InstallRoot + '\', [StringComparison]::OrdinalIgnoreCase) -or
    $BackupRoot.Equals($PublishRoot, [StringComparison]::OrdinalIgnoreCase) -or
    $BackupRoot.StartsWith($PublishRoot + '\', [StringComparison]::OrdinalIgnoreCase)) {
    throw 'BackupRoot must be outside both InstallRoot and PublishRoot.'
}
if (Test-Path -LiteralPath $BackupRoot) { throw "BackupRoot must not exist: $BackupRoot" }

# --- 1. Verify publish output and install (paths only, never secrets) ---
$coreExe = Join-Path $PublishRoot 'core\Zagent.Core.exe'
$launcherExe = Join-Path $PublishRoot 'launcher\Zagent.Launcher.exe'
$setupExe = Join-Path $PublishRoot 'setup\Zagent.Setup.exe'
foreach ($file in @($coreExe, $launcherExe, $setupExe)) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "Published file missing: $file" }
}
if (-not (Test-Path -LiteralPath $InstallRoot -PathType Container)) { throw "InstallRoot does not exist: $InstallRoot" }
$dashboardConfig = @(
    (Join-Path $InstallRoot 'data\config\dashboard.json'),
    (Join-Path $InstallRoot 'dev\data\config\dashboard.json')
) | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf }
if ($dashboardConfig.Count -eq 0) {
    throw "InstallRoot has no data/config/dashboard.json (checked data\ and dev\data\). Refusing to deploy to an unknown install: $InstallRoot"
}

# --- 2. Refuse while Core/Tunnel is running. Never force-kill. ---
$running = Get-Process -Name @('Zagent.Core', 'Zagent.Tunnel') -ErrorAction SilentlyContinue
if ($running) {
    $names = ($running | ForEach-Object { "$($_.ProcessName) ($($_.Id))" }) -join ', '
    throw "Core/Tunnel is still running ($names). Stop it via the owner dashboard at $DashboardUrl (#agents, stop system.tunnel / Core) and re-run this script. This script never force-kills a process."
}

# --- 3. Build the copy plan and back up what will be overwritten ---
$coreFiles = @(Get-ChildItem -LiteralPath (Join-Path $PublishRoot 'core') -Recurse -File)
$plan = @()
foreach ($file in $coreFiles) {
    $relative = $file.FullName.Substring((Join-Path $PublishRoot 'core').Length + 1)
    $plan += [pscustomobject]@{ Source = $file.FullName; Target = (Join-Path $InstallRoot $relative); Relative = $relative }
}
$plan += [pscustomobject]@{ Source = $launcherExe; Target = (Join-Path $InstallRoot 'Zagent.Launcher.exe'); Relative = 'Zagent.Launcher.exe' }
$plan += [pscustomobject]@{ Source = $setupExe; Target = (Join-Path $InstallRoot 'Zagent.Setup.exe'); Relative = 'Zagent.Setup.exe' }

New-Item -ItemType Directory -Path $BackupRoot | Out-Null
$backupManifest = @()
foreach ($item in $plan) {
    if (Test-Path -LiteralPath $item.Target -PathType Leaf) {
        $backupPath = Join-Path $BackupRoot $item.Relative
        $backupDir = Split-Path -Parent $backupPath
        if ($backupDir) { New-Item -ItemType Directory -Force -Path $backupDir | Out-Null }
        Copy-Item -LiteralPath $item.Target -Destination $backupPath -Force
        $backupManifest += [pscustomobject]@{ relative = $item.Relative; sha256 = (Get-FileSha256 $backupPath); length = (Get-Item -LiteralPath $backupPath).Length }
        $item | Add-Member -NotePropertyName HadBackup -NotePropertyValue $true
        $item | Add-Member -NotePropertyName BackupPath -NotePropertyValue $backupPath
    }
    else {
        $item | Add-Member -NotePropertyName HadBackup -NotePropertyValue $false
        $item | Add-Member -NotePropertyName BackupPath -NotePropertyValue $null
    }
}
$backupManifest | ConvertTo-Json -Depth 3 | Set-Content -LiteralPath (Join-Path $BackupRoot 'backup-manifest.json') -Encoding utf8
Write-Output "Backup complete: $($backupManifest.Count) existing files backed up to $BackupRoot"

$copied = $false
$started = $false
try {
    # --- 4. Copy the published payload (never delete, never touch data/config) ---
    foreach ($item in $plan) {
        $targetDir = Split-Path -Parent $item.Target
        if ($targetDir) { New-Item -ItemType Directory -Force -Path $targetDir | Out-Null }
        Copy-Item -LiteralPath $item.Source -Destination $item.Target -Force
    }
    $copied = $true

    # --- 5. Verify every copied file by SHA256 ---
    foreach ($item in $plan) {
        if ((Get-FileSha256 $item.Target) -ne (Get-FileSha256 $item.Source)) {
            throw "Hash mismatch after copy: $($item.Relative)"
        }
    }
    Write-Output "Copy verified: $($plan.Count) files match the publish output."

    # --- 5b. Record the installed commit for the dashboard check-update ---
    if ($InstalledCommit) {
        if ($InstalledCommit -notmatch '^[a-fA-F0-9]{40}$') { throw "InstalledCommit must be a 40-hex git commit: $InstalledCommit" }
        $manifestPath = Join-Path $InstallRoot 'payload-manifest.json'
        if (-not (Test-Path -LiteralPath $manifestPath -PathType Leaf)) { throw "payload-manifest.json missing in install root; cannot record installed version." }
        $version = [pscustomobject]@{
            installed_commit = $InstalledCommit.ToLowerInvariant()
            installed_at = [DateTimeOffset]::UtcNow.ToString('o')
            payload_manifest_sha256 = (Get-FileHash -LiteralPath $manifestPath -Algorithm SHA256).Hash.ToLowerInvariant()
            suite_version = '1.0.0'
        }
        $version | ConvertTo-Json -Depth 3 | Set-Content -LiteralPath (Join-Path $InstallRoot 'INSTALLED_VERSION.json') -Encoding utf8
        Write-Output "Installed version recorded: $($version.installed_commit)"
    }

    if (-not $StartCore) {
        Write-Output 'DEPLOYED_NOT_STARTED: payload copied and verified. Start Core via the owner dashboard.'
        Write-Output "Dashboard: $DashboardUrl"
        return
    }

    # --- 6. Start Core again, only via the repo's own Start-OwnerCore.ps1 ---
    if (-not $DotnetRoot) { throw 'StartCore requires -DotnetRoot (folder containing dotnet.exe). Set repository variable ZAGENT_DOTNET_ROOT or omit -StartCore.' }
    $DotnetRoot = (Resolve-Path -LiteralPath $DotnetRoot).Path
    if (-not (Test-Path -LiteralPath (Join-Path $DotnetRoot 'dotnet.exe') -PathType Leaf)) { throw "Portable dotnet.exe missing in DotnetRoot: $DotnetRoot" }
    $installedCoreExe = Join-Path $InstallRoot 'Zagent.Core.exe'
    if (-not (Test-Path -LiteralPath $installedCoreExe -PathType Leaf)) { throw "Installed Core exe missing after copy: $installedCoreExe" }
    & (Join-Path $PSScriptRoot 'Start-OwnerCore.ps1') -InstallRoot $InstallRoot -DotnetRoot $DotnetRoot -CoreExecutable $installedCoreExe
    $started = $true

    # --- 7. Health-check the dashboard (reachability only, bounded retry) ---
    $up = $false
    for ($attempt = 1; $attempt -le $HealthCheckRetries; $attempt++) {
        if (Test-Dashboard $DashboardUrl) { $up = $true; break }
        Write-Output "Dashboard not reachable yet (attempt $attempt/$HealthCheckRetries), waiting ${HealthCheckDelaySeconds}s..."
        Start-Sleep -Seconds $HealthCheckDelaySeconds
    }
    if (-not $up) {
        throw "Dashboard did not respond at $DashboardUrl after $HealthCheckRetries attempts. Core was started with the new payload. Do NOT auto-restore while Core is running: stop Core via the dashboard, restore the files listed in $BackupRoot\backup-manifest.json from $BackupRoot, then start Core again."
    }
    Write-Output "DEPLOYED_AND_HEALTHY: payload copied, verified, Core started, dashboard reachable at $DashboardUrl"
}
catch {
    if ($copied -and -not $started) {
        # Safe to roll back: Core is not running, files are not locked.
        Write-Output "Deploy failed after copy; restoring backup from $BackupRoot ..."
        foreach ($item in $plan) {
            if ($item.HadBackup) {
                Copy-Item -LiteralPath $item.BackupPath -Destination $item.Target -Force
                if ((Get-FileSha256 $item.Target) -ne (Get-FileSha256 $item.BackupPath)) {
                    Write-Output "WARNING: restored file hash still mismatches backup: $($item.Relative)"
                }
            }
            elseif (Test-Path -LiteralPath $item.Target -PathType Leaf) {
                Remove-Item -LiteralPath $item.Target -Force
            }
        }
        Write-Output 'Rollback complete: previous files restored from backup.'
    }
    throw
}

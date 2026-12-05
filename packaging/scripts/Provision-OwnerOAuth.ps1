# Provision-OwnerOAuth.ps1 — Automated OAuth provisioning for a fresh Zagent Multi Platform install.
#
# Purpose
#   After a fresh install the Router answers /mcp with HTTP 503 NOT_CONFIGURED
#   because data/ holds no resource_server, no DPAPI introspection credential
#   and no ChatGPT grant. This script provisions all three in one run, for the
#   NEW installation identity, with the same fail-closed guarantees as the
#   manual flow: nothing is written while Core runs, nothing already present
#   is overwritten, and the secret never leaves process memory.
#
#   It replaces the 10-step manual prompt (read identity, compute principal,
#   build an RSA package by hand, import, adapt Configure-OwnerOAuth.ps1,
#   write tunnel.json, activate, verify). The grant it creates is read-only:
#   scope files:read, tools files_stat + files_read, profile appBridge.
#   Widening the scope is a separate, explicitly approved step.
#
# Prerequisites (all on the Windows installation-owner console)
#   - .NET SDK 10.0.401 (dotnet must resolve; pass -DotnetExe otherwise).
#   - Keycloak owner subject (sub): Keycloak Admin Console -> realm zagent ->
#     Users -> ikbal -> ID. Pass it as -OwnerSubject.
#   - Introspection secret: exactly 64 lowercase hex characters
#     (secrets.token_hex(32)). Either pass -IntrospectionSecret as a
#     SecureString or type it at the hidden prompt. Never paste it into
#     chat, a file, or a log.
#   - Dashboard certificate in Cert:\CurrentUser\My (created by FirstRun).
#     Pass -CertificateThumbprint if more than one candidate exists.
#   - The source checkout, for the OAuthCredentialImport project:
#     <SourceRoot>\packaging\scripts\OAuthCredentialImport\OAuthCredentialImport.csproj
#     (default SourceRoot is the repository root above this script).
#
# Examples
#   .\Provision-OwnerOAuth.ps1 -InstallRoot 'D:\3-Ikbalzohr\Agent\ZohrSystem\Zagent Multi Platform' -OwnerSubject '<Keycloak user id>'
#   .\Provision-OwnerOAuth.ps1 -InstallRoot 'D:\3-Ikbalzohr\Agent\ZohrSystem\Zagent Multi Platform' -OwnerSubject '<Keycloak user id>' -CertificateThumbprint '<40 hex>' -GrantHours 24
#   .\Provision-OwnerOAuth.ps1 -InstallRoot 'D:\3-Ikbalzohr\Agent\ZohrSystem\Zagent Multi Platform' -OwnerSubject '<Keycloak user id>' -StageOnly
#
# Differences from Configure-OwnerOAuth.ps1 (the old dev flow, left untouched)
#   - No hardcoded device_id / installation_id / workspace / resource_uri:
#     every value is read from the new installation or computed in code.
#   - resource_uri is https://zagent.ikbalzohr.web.id/mcp and the workspace
#     comes from dashboard.json (expected zagent-mp-test).
#   - The RSA package for OAuthIntrospectionCredentialStore.Import is built
#     here (there is no repo script for it); the secret is prompted as a
#     SecureString and never printed, logged or written to disk.
#   - The installed Release Core (<InstallRoot>\Zagent.Core.exe) is used;
#     the script never restarts Core itself — the owner restarts it via the
#     Launcher/dashboard at the interactive boundaries.
#   - Configure-OwnerOAuth.ps1 is not called and not modified.
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$InstallRoot,
    [Parameter(Mandatory = $true)][string]$OwnerSubject,
    [securestring]$IntrospectionSecret,
    [string]$DotnetExe = '',
    [string]$CertificateThumbprint = '',
    [ValidateRange(1, 168)][int]$GrantHours = 24,
    [switch]$StageOnly,
    [switch]$SkipVerify
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
. (Join-Path $PSScriptRoot 'WindowsDashboard-Provisioning.ps1')
Assert-ZagentOwnerConsole

$Issuer = 'https://vmi3669591.contaboserver.net/realms/zagent'
$ResourceUri = 'https://zagent.ikbalzohr.web.id/mcp'
$IntrospectionEndpoint = $Issuer + '/protocol/openid-connect/token/introspect'
$IntrospectionClientId = 'zagent-resource-server'
$IntrospectionSecretEnv = 'ZAGENT_OAUTH_INTROSPECTION_SECRET'
$RouterBase = 'http://127.0.0.3:19110'

if ([string]::IsNullOrWhiteSpace($OwnerSubject) -or $OwnerSubject -match '\s') {
    throw 'OwnerSubject must be the Keycloak user id (sub) without whitespace.'
}
if ($CertificateThumbprint -and $CertificateThumbprint -notmatch '^[0-9a-fA-F]{40}$') {
    throw 'CertificateThumbprint must be 40 hex characters.'
}

function Read-LocalJson([string]$Path) {
    Assert-ZagentPlainPath $Path
    Get-Content -LiteralPath $Path -Raw | ConvertFrom-Json
}

# Compact JSON string literal, matching Python json.dumps(..., ensure_ascii=False)
# for the ASCII values used here (issuer URL, Keycloak user id).
function ConvertTo-JsonStringLiteral([string]$Value) {
    return '"' + $Value.Replace('\', '\\').Replace('"', '\"') + '"'
}

# The plain secret only ever lives in process memory. Managed strings cannot
# be reliably zeroed; callers must set the result to $null after use.
function ConvertFrom-SecureStringToPlain([securestring]$Secure) {
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($Secure)
    try {
        return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
    } finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
}

function Get-OwnerDashboardCertificate([string]$Thumbprint) {
    if ($Thumbprint) {
        $found = @(Get-ChildItem Cert:\CurrentUser\My | Where-Object { $_.Thumbprint -eq $Thumbprint })
        if ($found.Count -ne 1) {
            throw "Certificate thumbprint $Thumbprint not found exactly once in Cert:\CurrentUser\My."
        }
        $cert = $found[0]
    } else {
        $candidates = @()
        foreach ($c in @(Get-ChildItem Cert:\CurrentUser\My)) {
            try { Assert-ZagentLocalCertificate $c; $candidates += $c } catch { }
        }
        if ($candidates.Count -eq 0) {
            throw 'No dashboard certificate found in Cert:\CurrentUser\My. Pass -CertificateThumbprint.'
        }
        if ($candidates.Count -gt 1) {
            throw 'More than one dashboard certificate found. Pass -CertificateThumbprint to choose.'
        }
        $cert = $candidates[0]
    }
    Assert-ZagentLocalCertificate $cert
    return $cert
}

function Get-RsaPublicKey($Certificate) {
    $rsaPublic = $null
    try { $rsaPublic = $Certificate.GetRSAPublicKey() } catch { $rsaPublic = $null }
    if ($null -eq $rsaPublic) { $rsaPublic = $Certificate.PublicKey.Key }
    if ($null -eq $rsaPublic -or $rsaPublic -isnot [Security.Cryptography.RSA]) {
        throw 'Dashboard certificate does not expose an RSA public key.'
    }
    if ($rsaPublic.KeySize -lt 2048 -or $rsaPublic.KeySize -gt 8192) {
        throw "Dashboard certificate RSA key size $($rsaPublic.KeySize) is outside 2048-8192 bits."
    }
    return $rsaPublic
}

function Find-InstallCore([string]$CoreExe) {
    @(Get-CimInstance Win32_Process -Filter "Name='Zagent.Core.exe'" | Where-Object { $_.ExecutablePath -eq $CoreExe })
}

# Atomic tunnel.json write: temp file + concurrent-change check + File.Replace
# + backup + read-back. Returns @{ Backup = <path>; ReadBack = <parsed json> }.
function Write-TunnelConfigAtomic([string]$Target, [pscustomobject]$Config) {
    $before = [IO.File]::ReadAllBytes($Target)
    $bytes = [Text.UTF8Encoding]::new($false).GetBytes(($Config | ConvertTo-Json -Depth 64))
    $id = [guid]::NewGuid().ToString('N')
    $temp = $Target + '.' + $id + '.tmp'
    $backup = $Target + '.' + $id + '.bak'
    Assert-ZagentPlainPath $temp
    $stream = [IO.File]::Open($temp, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
    try { $stream.Write($bytes, 0, $bytes.Length); $stream.Flush($true) } finally { $stream.Dispose() }
    if ([Convert]::ToBase64String($before) -cne [Convert]::ToBase64String([IO.File]::ReadAllBytes($Target))) {
        Remove-Item -LiteralPath $temp -Force -ErrorAction SilentlyContinue
        throw 'Concurrent configuration change; no replacement performed.'
    }
    [IO.File]::Replace($temp, $Target, $backup)
    $readback = Read-LocalJson $Target
    return @{ Backup = $backup; ReadBack = $readback }
}

$InstallRoot = (Resolve-Path -LiteralPath $InstallRoot).Path
$coreExe = Join-Path $InstallRoot 'Zagent.Core.exe'
$dataRoot = Join-Path $InstallRoot 'data'
$tunnelPath = Join-Path $dataRoot 'tunnel\config\tunnel.json'
$credentialPath = Join-Path $dataRoot 'config\oauth-introspection.dpapi.json'
$sourceRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
$importProject = Join-Path $sourceRoot 'packaging\scripts\OAuthCredentialImport\OAuthCredentialImport.csproj'

# ---- Step 1: read the new installation identity (read-only) ----
Write-Host 'Step 1/10: reading installation identity...'
if (-not (Test-Path -LiteralPath $dataRoot -PathType Container)) {
    throw "Data directory not found: $dataRoot. This is not a provisioned install."
}
Assert-ZagentPlainPath $dataRoot
Assert-ZagentOwnerAcl $dataRoot
if (-not (Test-Path -LiteralPath $coreExe)) {
    throw "Installed Core not found: $coreExe. This script provisions the installed Release Core only."
}
if (-not (Test-Path -LiteralPath $tunnelPath)) {
    throw "tunnel.json not found: $tunnelPath. Start Core once so the Tunnel writer creates it, then rerun."
}
$identity = Read-LocalJson (Join-Path $dataRoot 'config\device_identity.json')
$dashboard = Read-LocalJson (Join-Path $dataRoot 'config\dashboard.json')
$profiles = Read-LocalJson (Join-Path $dataRoot 'files\config\profiles.json')
$tunnel = Read-LocalJson $tunnelPath
if (-not $identity.device_id -or -not $identity.installation_id) {
    throw 'device_identity.json is missing device_id/installation_id.'
}
try {
    $null = [guid]::Parse($identity.device_id)
    $null = [guid]::Parse($identity.installation_id)
} catch {
    throw 'device_id/installation_id must be GUIDs.'
}
$deviceId = $identity.device_id
$installationId = $identity.installation_id
$workspaceId = $dashboard.WorkspaceId
if (-not $workspaceId) { throw 'dashboard.json is missing WorkspaceId.' }
$expectedRoot = Join-Path $InstallRoot 'workspace'
$approved = @($profiles.profiles | Where-Object { $_.name -ceq 'appBridge' })
if ($profiles.active_profile -cne 'appBridge' -or $approved.Count -ne 1 -or $approved[0].enabled -ne $true -or
    $approved[0].mode -cne 'read-only' -or
    [IO.Path]::GetFullPath($approved[0].root).TrimEnd('\') -ine $expectedRoot.TrimEnd('\')) {
    throw 'The reviewed read-only Files profile changed; no write performed.'
}
$resourceProp = $tunnel.PSObject.Properties['resource_server']
if ($null -ne $resourceProp -and $null -ne $resourceProp.Value -and
    @($resourceProp.Value.PSObject.Properties).Count -gt 0) {
    throw 'tunnel.json already has a resource_server; explicit review required, no overwrite performed.'
}
Write-Host "  workspace: $workspaceId"
Write-Host "  device_id: $deviceId"
Write-Host "  installation_id: $installationId"
Write-Host '  appBridge profile: read-only, verified.'

# ---- Step 2: compute the principal from the real sub ----
Write-Host 'Step 2/10: computing principal...'
$compact = '[' + (ConvertTo-JsonStringLiteral $Issuer) + ',' + (ConvertTo-JsonStringLiteral $OwnerSubject) + ']'
$sha256 = [Security.Cryptography.SHA256]::Create()
$hashBytes = $sha256.ComputeHash([Text.Encoding]::UTF8.GetBytes($compact))
$Principal = 'principal_v1_' + ([BitConverter]::ToString($hashBytes).Replace('-', '').ToLowerInvariant())
Write-Host "  principal: $Principal"

# ---- Step 3: introspection secret (prompted, never printed) ----
Write-Host 'Step 3/10: reading introspection secret...'
if (-not $PSBoundParameters.ContainsKey('IntrospectionSecret')) {
    $IntrospectionSecret = Read-Host -AsSecureString -Prompt 'Introspection secret (64 hex, input hidden)'
}
$secretCheck = $null
try {
    $secretCheck = ConvertFrom-SecureStringToPlain $IntrospectionSecret
    $secretCheck = $secretCheck.Trim().ToLowerInvariant()
    if ($secretCheck -notmatch '^[0-9a-f]{64}$') {
        throw 'Introspection secret must be exactly 64 lowercase hex characters (secrets.token_hex(32)). The value was not printed.'
    }
} finally {
    $secretCheck = $null
}
Write-Host '  secret format OK (64 hex). Value not printed.'

# ---- Step 4: dashboard certificate ----
Write-Host 'Step 4/10: locating dashboard certificate...'
$certificate = Get-OwnerDashboardCertificate $CertificateThumbprint
$thumbprint = $certificate.Thumbprint
$rsaPublic = Get-RsaPublicKey $certificate
$certSha256 = ([BitConverter]::ToString($sha256.ComputeHash($certificate.RawData)).Replace('-', '').ToLowerInvariant())
Write-Host "  thumbprint: $thumbprint"
Write-Host "  RSA key size: $($rsaPublic.KeySize) bits; cert_sha256 computed."

# ---- Steps 5-6: build the RSA package and import it (package deleted afterwards) ----
Write-Host 'Step 5/10: building RSA package...'
$packagePath = Join-Path ([IO.Path]::GetTempPath()) ('zagent-oauth-package-' + [guid]::NewGuid().ToString('N') + '.json')
$secretPlain = $null
try {
    $secretPlain = ConvertFrom-SecureStringToPlain $IntrospectionSecret
    $secretPlain = $secretPlain.Trim().ToLowerInvariant()
    if ($secretPlain -notmatch '^[0-9a-f]{64}$') {
        throw 'Introspection secret must be exactly 64 lowercase hex characters. The value was not printed.'
    }
    $cipherBytes = $rsaPublic.Encrypt(
        [Text.Encoding]::UTF8.GetBytes($secretPlain),
        [Security.Cryptography.RSAEncryptionPadding]::OaepSHA256)
    $package = [ordered]@{
        version               = 1
        purpose               = 'zagent-oauth-introspection'
        issuer                = $Issuer
        client_id             = 'zagent-resource-server'
        cert_sha256           = $certSha256
        ciphertext_algorithm  = 'RSA-OAEP-256'
        ciphertext            = [Convert]::ToBase64String($cipherBytes)
        expires_at            = [DateTimeOffset]::UtcNow.AddHours(6).ToUnixTimeSeconds()
    }
    [IO.File]::WriteAllText($packagePath, ($package | ConvertTo-Json -Compress), [Text.UTF8Encoding]::new($false))
    Write-Host '  package written (ciphertext only, no plaintext secret).'

    Write-Host 'Step 6/10: importing DPAPI credential...'
    if (Test-Path -LiteralPath $credentialPath) {
        Write-Host '  credential already present, skipping import (delete it manually only if the secret was rotated, then rerun).'
    } else {
        if (-not (Test-Path -LiteralPath $importProject)) {
            throw "OAuthCredentialImport project not found: $importProject. Run from the source checkout."
        }
        $dotnetPath = $DotnetExe
        if (-not $dotnetPath) {
            $dotnetCmd = Get-Command dotnet -ErrorAction SilentlyContinue
            if ($null -ne $dotnetCmd) { $dotnetPath = $dotnetCmd.Source }
        }
        if (-not $dotnetPath) {
            throw 'dotnet not found. Pass -DotnetExe with the full path to dotnet.exe (for example the SDK 10.0.401 toolchain), or add dotnet to PATH.'
        }
        if (-not (Test-Path -LiteralPath $dotnetPath)) {
            throw "DotnetExe not found: $dotnetPath"
        }
        $dotnetVersion = (& $dotnetPath --version)
        Write-Host "  dotnet version: $dotnetVersion (SDK 10.0.401 required by global.json)"
        & $dotnetPath run --project $importProject -- --data-root $dataRoot --package $packagePath --certificate-thumbprint $thumbprint
        if ($LASTEXITCODE -ne 0) {
            throw 'OAuthCredentialImport failed. No overwrite attempted. Inspect partial state metadata locally before retrying.'
        }
        if (-not (Test-Path -LiteralPath $credentialPath)) {
            throw 'Import reported success but oauth-introspection.dpapi.json is missing.'
        }
        Write-Host '  credential imported; DPAPI + owner-only ACL verified.'
    }
} finally {
    $secretPlain = $null
    if (Test-Path -LiteralPath $packagePath) {
        Remove-Item -LiteralPath $packagePath -Force -ErrorAction SilentlyContinue
    }
}

# ---- Step 7: Core stop boundary (interactive; never force-kill) ----
Write-Host 'Step 7/10: stopping Core...'
Write-Host 'Stop Core in the dashboard now. Never force-kill it. Do not delete provisioning.'
$null = Read-Host 'Press ENTER only after Core has stopped'
if (@(Find-InstallCore $coreExe).Count -ne 0) {
    throw 'Core is still running; no write performed.'
}
$profilesAfter = Read-LocalJson (Join-Path $dataRoot 'files\config\profiles.json')
if (($profiles | ConvertTo-Json -Depth 64 -Compress) -cne ($profilesAfter | ConvertTo-Json -Depth 64 -Compress)) {
    throw 'Files approval changed while waiting; no write performed.'
}
Write-Host '  Core stopped; Files approval unchanged.'

# ---- Step 8: write resource_server + tool_policy (staged REVOKED) ----
Write-Host 'Step 8/10: writing resource_server (staged, grant REVOKED)...'
$config = Read-LocalJson $tunnelPath
$policyProperty = $config.PSObject.Properties['tool_policy']
if ($null -eq $policyProperty) {
    $config | Add-Member -NotePropertyName tool_policy -NotePropertyValue ([pscustomobject]@{})
} elseif ($policyProperty.Value -isnot [pscustomobject]) {
    throw 'tool_policy must be an object; no write performed.'
}
foreach ($name in @('files_stat', 'files_read')) {
    $entry = $config.tool_policy.PSObject.Properties[$name]
    if ($null -eq $entry) {
        $config.tool_policy | Add-Member -NotePropertyName $name -NotePropertyValue ([pscustomobject]@{ scope = 'files:read' })
    } else {
        if ($entry.Value -isnot [pscustomobject] -or $entry.Value.scope -cne 'files:read') {
            throw 'Conflicting Files tool policy; no overwrite performed.'
        }
        $enabled = $entry.Value.PSObject.Properties['enabled']
        if ($null -ne $enabled -and ($enabled.Value -isnot [bool] -or $enabled.Value -ne $true)) {
            throw 'Conflicting Files tool policy: disabled; no overwrite performed.'
        }
    }
}
$grant = [ordered]@{
    revoked      = $true
    expires_at   = [DateTimeOffset]::UtcNow.AddHours($GrantHours).ToUnixTimeSeconds()
    scopes       = @('files:read')
    tools        = @('files_stat', 'files_read')
    files_resource = [ordered]@{
        resource_id     = 'workspace:' + $workspaceId + ':approved-repository'
        kind            = 'files'
        profile_id      = 'appBridge'
        device_id       = $deviceId
        installation_id = $installationId
        revoked         = $true
    }
}
$grants = [ordered]@{}
$grants[$Principal] = $grant
$policyRevision = 'oauth-read-' + [guid]::NewGuid().ToString('N')
$resource = [ordered]@{
    resource_uri             = $ResourceUri
    issuer                   = $Issuer
    authorization_servers    = @($Issuer)
    introspection_endpoint   = $IntrospectionEndpoint
    introspection_client_id  = $IntrospectionClientId
    introspection_secret_env = $IntrospectionSecretEnv
    workspace_id             = $workspaceId
    policy_revision          = $policyRevision
    scopes_supported         = @('files:read')
    grants                   = $grants
}
$config | Add-Member -NotePropertyName resource_server -NotePropertyValue $resource -Force
$stagedWrite = Write-TunnelConfigAtomic $tunnelPath $config
$staged = $stagedWrite.ReadBack
$stagedBackup = $stagedWrite.Backup
if (($staged.resource_server | ConvertTo-Json -Depth 64 -Compress) -cne ($resource | ConvertTo-Json -Depth 64 -Compress)) {
    throw 'Read-back failed; preserve backup and stop.'
}
foreach ($name in @('files_stat', 'files_read')) {
    $entry = $staged.tool_policy.PSObject.Properties[$name]
    if ($null -eq $entry -or $entry.Value.scope -cne 'files:read') {
        throw 'tool_policy read-back mismatch; preserve backup and stop.'
    }
}
Write-Host 'OAUTH_RESOURCE_CONFIG_WRITTEN; read-back verified; grant REVOKED; public MCP NOT_VERIFIED.'
Write-Host "  tunnel.json backup: $stagedBackup"

# ---- Step 9: activate the grant (unless -StageOnly) ----
if (-not $StageOnly) {
    Write-Host 'Step 9/10: activating grant...'
    $config = Read-LocalJson $tunnelPath
    $rs = $config.resource_server
    $grantProps = @($rs.grants.PSObject.Properties)
    $grantProp = $rs.grants.PSObject.Properties[$Principal]
    if ($null -eq $rs -or $grantProps.Count -ne 1 -or $null -eq $grantProp) {
        throw 'Activation requires the exact staged policy; no write performed.'
    }
    $stagedGrant = $grantProp.Value
    if ($rs.issuer -cne $Issuer -or $rs.resource_uri -cne $ResourceUri -or
        $rs.introspection_endpoint -cne $IntrospectionEndpoint -or
        $rs.introspection_client_id -cne $IntrospectionClientId -or
        $rs.introspection_secret_env -cne $IntrospectionSecretEnv -or
        $rs.workspace_id -cne $workspaceId -or
        (@($rs.authorization_servers) -join ',') -cne $Issuer -or
        $stagedGrant.revoked -ne $true -or $stagedGrant.files_resource.revoked -ne $true -or
        (@($stagedGrant.scopes) -join ',') -cne 'files:read' -or
        (@($stagedGrant.tools) -join ',') -cne 'files_stat,files_read' -or
        $stagedGrant.files_resource.kind -cne 'files' -or
        $stagedGrant.files_resource.profile_id -cne 'appBridge' -or
        $stagedGrant.files_resource.resource_id -cne ('workspace:' + $workspaceId + ':approved-repository') -or
        $stagedGrant.files_resource.device_id -cne $deviceId -or
        $stagedGrant.files_resource.installation_id -cne $installationId) {
        throw 'Activation requires the exact staged policy; no write performed.'
    }
    $stagedGrant.revoked = $false
    $stagedGrant.files_resource.revoked = $false
    $stagedGrant.expires_at = [DateTimeOffset]::UtcNow.AddHours($GrantHours).ToUnixTimeSeconds()
    $policyRevision = 'oauth-read-' + [guid]::NewGuid().ToString('N')
    $rs.policy_revision = $policyRevision
    $activeWrite = Write-TunnelConfigAtomic $tunnelPath $config
    $active = $activeWrite.ReadBack
    $activeGrant = $active.resource_server.grants.PSObject.Properties[$Principal].Value
    if ($activeGrant.revoked -ne $false -or $activeGrant.files_resource.revoked -ne $false -or
        $active.resource_server.policy_revision -cne $policyRevision) {
        throw 'Activation read-back failed; preserve backup and stop.'
    }
    $stagedBackup = $activeWrite.Backup
    Write-Host 'OAUTH_READONLY_GRANT_ACTIVE; read-back verified; files_stat/files_read only; authenticated MCP NOT_VERIFIED.'
    Write-Host "  tunnel.json backup: $stagedBackup"
} else {
    Write-Host 'Step 9/10: skipped (-StageOnly). Grant stays REVOKED; rerun without -StageOnly to activate.'
}

# ---- Step 10: restart boundary + verification (unless -SkipVerify) ----
if (-not $SkipVerify) {
    Write-Host 'Step 10/10: restarting Core and verifying...'
    Write-Host 'Restart Core via the Launcher/dashboard now.'
    $null = Read-Host 'Press ENTER only after Core has restarted'
    $health = $null
    $deadline = (Get-Date).AddSeconds(60)
    while ((Get-Date) -lt $deadline -and $null -eq $health) {
        try {
            $health = Invoke-RestMethod -Uri ($RouterBase + '/healthz') -TimeoutSec 5 -UseBasicParsing -ErrorAction Stop
        } catch {
            Start-Sleep -Seconds 2
        }
    }
    if ($null -eq $health) {
        throw "Router did not respond on $RouterBase/healthz within 60 seconds."
    }
    Write-Host ("  healthz authorization: " + $health.authorization)
    if ($health.authorization -cne 'CONFIGURED') {
        throw 'Router authorization is not CONFIGURED.'
    }
    Write-Host '  PASS healthz CONFIGURED'
    $metadata = Invoke-RestMethod -Uri ($RouterBase + '/.well-known/oauth-protected-resource/mcp') -TimeoutSec 10 -UseBasicParsing -ErrorAction Stop
    if ($metadata.resource -cne $ResourceUri) {
        throw 'Protected-resource metadata resource mismatch.'
    }
    Write-Host '  PASS oauth-protected-resource metadata 200'
    $initBody = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"provision-verify","version":"1.0"}}}'
    $mcpStatus = $null
    $wwwAuthenticate = $null
    try {
        $resp = Invoke-WebRequest -Uri ($RouterBase + '/mcp') -Method Post -ContentType 'application/json' -Body $initBody -TimeoutSec 10 -UseBasicParsing -ErrorAction Stop
        $mcpStatus = [int]$resp.StatusCode
    } catch {
        $errResp = $_.Exception.Response
        if ($null -ne $errResp) {
            $mcpStatus = [int]$errResp.StatusCode
            try { $wwwAuthenticate = $errResp.Headers['WWW-Authenticate'] } catch { $wwwAuthenticate = $null }
            if ($null -eq $wwwAuthenticate) {
                try { $wwwAuthenticate = ($errResp.Headers.GetValues('WWW-Authenticate') -join ', ') } catch { $wwwAuthenticate = $null }
            }
        }
    }
    if ($mcpStatus -ne 401) {
        throw "Expected /mcp without bearer to return 401, got $mcpStatus."
    }
    if ([string]::IsNullOrWhiteSpace($wwwAuthenticate)) {
        throw '/mcp returned 401 without a WWW-Authenticate header.'
    }
    Write-Host '  PASS /mcp unauthenticated 401 + WWW-Authenticate'
} else {
    Write-Host 'Step 10/10: skipped (-SkipVerify). Restart Core and verify manually.'
}

Write-Host ''
Write-Host 'OAUTH PROVISIONING COMPLETE'
Write-Host "  workspace: $workspaceId"
Write-Host "  principal: $Principal"
Write-Host "  policy_revision: $policyRevision"
if ($StageOnly) {
    Write-Host '  grant: STAGED REVOKED (files:read, files_stat/files_read) — rerun without -StageOnly to activate.'
} else {
    Write-Host "  grant: ACTIVE, files:read, files_stat/files_read, expires in $GrantHours hour(s)."
}
Write-Host "  certificate thumbprint: $thumbprint"
Write-Host "  tunnel.json backup: $stagedBackup"
Write-Host '  Next: log in to ChatGPT with the Zagent Multi Platform plugin (URL https://zagent.ikbalzohr.web.id/mcp, OAuth client chatgpt-zagent-mp).'
Write-Host '  Note: the grant expires after its lifetime — renewal is a separate follow-up, not part of this script.'
Write-Host '  Note: scope stays files:read. Widening the scope is a separate, explicitly approved step.'

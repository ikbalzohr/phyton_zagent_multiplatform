[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$InstallRoot,
    [Parameter(Mandatory=$true)][string]$OwnerSubject
)
# Existing owner enrollment only. Scope expansion does not change Files roots,
# command policy, OAuth client settings, credentials, expiry or revocation.
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
. (Join-Path $PSScriptRoot 'WindowsDashboard-Provisioning.ps1')
. (Join-Path $PSScriptRoot 'Owner-PrivateConfig.ps1')
Assert-ZagentOwnerConsole
# Elevated Windows tokens can create objects owned by BUILTIN\Administrators.
# Reject that mode before creating any private staging files.
$windowsIdentity = [Security.Principal.WindowsIdentity]::GetCurrent()
$windowsPrincipal = [Security.Principal.WindowsPrincipal]::new($windowsIdentity)
if ($windowsPrincipal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Run in normal non-elevated PowerShell as the installation owner, not Run as administrator.'
}
$InstallRoot = (Resolve-Path -LiteralPath $InstallRoot).Path.TrimEnd('\')
Assert-ZagentPlainPath $InstallRoot
if ($OwnerSubject -notmatch '^[0-9a-fA-F-]{36}$') { throw 'Expected Keycloak owner UUID.' }
$cores = @(Find-Core)
if ($cores.Count -ne 1 -or $cores[0].ExecutablePath -ine (Join-Path $InstallRoot 'Zagent.Core.exe')) { throw 'Start exactly one installed Multi Platform Core first.' }
if ((Read-OneArgument $cores[0].CommandLine '--root').TrimEnd('\') -ine $InstallRoot) { throw 'Core root mismatch.' }
$data = Read-OneArgument $cores[0].CommandLine '--data-root'
if ($data.TrimEnd('\') -ine (Join-Path $InstallRoot 'data')) { throw 'Expected existing installation-local DataRoot.' }
Assert-ZagentOwnerAcl $data
$tunnelPath = Join-Path $data 'tunnel\config\tunnel.json'
$profilePath = Join-Path $data 'files\config\profiles.json'
$identityPath = Join-Path $data 'config\device_identity.json'
$dashboardPath = Join-Path $data 'config\dashboard.json'
$before = Read-BoundedBytes $tunnelPath
$profileBefore = Read-BoundedBytes $profilePath
$identityBefore = Read-BoundedBytes $identityPath
$dashboardBefore = Read-BoundedBytes $dashboardPath
$tunnel = (Read-StrictJson $before).Object
$profiles = (Read-StrictJson $profileBefore).Object
$identity = (Read-StrictJson $identityBefore).Object
$dashboard = (Read-StrictJson $dashboardBefore).Object
$issuer = 'https://vmi3669591.contaboserver.net/realms/zagent'
$resourceUri = 'https://zagent.ikbalzohr.web.id/mcp'
$rs = $tunnel.resource_server
if ($rs.issuer -cne $issuer -or $rs.resource_uri -cne $resourceUri -or
    $rs.introspection_client_id -cne 'zagent-resource-server' -or
    $rs.introspection_endpoint -cne ($issuer + '/protocol/openid-connect/token/introspect') -or
    $rs.introspection_secret_env -cne 'ZAGENT_OAUTH_INTROSPECTION_SECRET' -or
    (@($rs.authorization_servers) -join ',') -cne $issuer -or
    $rs.workspace_id -cne $dashboard.WorkspaceId) { throw 'Existing OAuth identity mismatch.' }
$sha = [Security.Cryptography.SHA256]::Create()
try {
    $principal = 'principal_v1_' + [BitConverter]::ToString($sha.ComputeHash($utf8.GetBytes(('["' + $issuer + '","' + $OwnerSubject + '"]')))).Replace('-','').ToLowerInvariant()
} finally { $sha.Dispose() }
$gp = $rs.grants.PSObject.Properties[$principal]
if ($null -eq $gp -or @($rs.grants.PSObject.Properties).Count -ne 1) { throw 'Expected exactly one existing owner grant.' }
$g = $gp.Value
$b = $g.files_resource
if ($g.revoked -isnot [bool] -or $g.revoked -ne $false -or $b.revoked -isnot [bool] -or $b.revoked -ne $false -or
    $g.expires_at -le [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() -or
    $b.kind -cne 'files' -or $b.profile_id -cne 'appBridge' -or
    $b.resource_id -cne ('workspace:'+$rs.workspace_id+':approved-repository') -or
    $b.device_id -cne $identity.device_id -or $b.installation_id -cne $identity.installation_id) { throw 'Existing active grant or installation binding invalid; no renewal or activation attempted.' }
$approved = @($profiles.profiles | Where-Object {$_.name -ceq 'appBridge'})
if ($approved.Count -ne 1 -or $profiles.active_profile -cne 'appBridge' -or
    $approved[0].authorized_by_user -ne $true -or $approved[0].enabled -ne $true -or
    [IO.Path]::GetFullPath($approved[0].root).TrimEnd('\') -ine (Join-Path $InstallRoot 'workspace')) { throw 'Existing approved Files workspace mismatch.' }
$scopes = @('zagent:read','files:read','files:write','files:execute','web:control','arcmap:inspect','arcmap:execute','artifacts:read')
foreach ($s in @($rs.scopes_supported)+@($g.scopes)) { if ($s -cnotin $scopes) { throw 'Existing unrelated scope requires review.' } }
if (@(@($g.tools) | Where-Object {$_ -cnotin @('files_stat','files_read','*')}).Count -gt 0) { throw 'Existing unrelated tool grant requires review.' }
$catalog = $tunnel.PSObject.Properties['catalog_exposure']
if ($null -ne $catalog -and ($catalog.Value -isnot [pscustomobject] -or $catalog.Value.mode -cne 'all_discovered')) { throw 'Existing catalogue policy requires review.' }
Write-Host ('Workspace: ' + $rs.workspace_id)
Write-Host ('Scopes: ' + ($scopes -join ' '))
Write-Host 'Enable all supported discovered tools for this existing owner; existing tool policies and backend approvals remain enforced.'
Write-Host ('Files profile mode remains: ' + $approved[0].mode)
Write-Host 'No command policy, credential, profile root, grant expiry or other installation will change.'
if ((Read-Host 'Type ALLOW ALL OAUTH SCOPES to approve') -cne 'ALLOW ALL OAUTH SCOPES') { throw 'Cancelled; no write performed.' }
Write-Host 'Stop only Multi Platform Core via Dashboard Overview > Stop Core.'
$null = Read-Host 'Press ENTER after Multi Platform Core has stopped'
Assert-CoreStopped
Assert-SnapshotUnchanged $tunnelPath $before
Assert-SnapshotUnchanged $profilePath $profileBefore
Assert-SnapshotUnchanged $identityPath $identityBefore
Assert-SnapshotUnchanged $dashboardPath $dashboardBefore
if ($g.expires_at -le [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()) { throw 'Grant expired; no renewal performed.' }
$rs.scopes_supported = $scopes
$g.scopes = $scopes
$g.tools = @('*')
$rs.policy_revision = 'oauth-full-' + [guid]::NewGuid().ToString('N')
if ($null -eq $catalog) { $tunnel | Add-Member -NotePropertyName catalog_exposure -NotePropertyValue ([pscustomobject]@{mode='all_discovered'}) }
$next = $utf8.GetBytes((ConvertTo-Json -InputObject $tunnel -Depth 64))
$null = Read-StrictJson $next
$tag = [guid]::NewGuid().ToString('N')
$temp = $tunnelPath + '.' + $tag + '.tmp'
$backup = $tunnelPath + '.' + $tag + '.bak'
Assert-ZagentPlainPath $temp
Assert-ZagentPlainPath $backup
try {
    $stream = [IO.File]::Open($temp,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
    try { $stream.Write($next,0,$next.Length); $stream.Flush($true) } finally { $stream.Dispose() }
    Set-ZagentOwnerAcl $temp
    Assert-CoreStopped
    Assert-SnapshotUnchanged $tunnelPath $before
    Assert-SnapshotUnchanged $profilePath $profileBefore
    Assert-SnapshotUnchanged $identityPath $identityBefore
    Assert-SnapshotUnchanged $dashboardPath $dashboardBefore
    [IO.File]::Replace($temp,$tunnelPath,$backup)
    Assert-SnapshotUnchanged $backup $before
    Assert-SnapshotUnchanged $tunnelPath $next
    Assert-CoreStopped
    Write-Host ('Private backup: ' + $backup)
    Write-Host 'OAUTH_FULL_SCOPES_CONFIGURED; read-back verified; expiry unchanged; remote authorization NOT_VERIFIED.'
    Write-Host 'Start Multi Platform Core; reconnect ChatGPT requesting all listed scopes. Backend approvals still apply.'
} catch {
    Write-Host 'INCOMPLETE: keep Multi Platform Core stopped; preserve backup/temp artifacts and inspect the error.'
    throw
}
# Fresh-install profile administration recovery

Fresh installation intentionally creates only the approved read-only default
profile. Do not package live owner grants, identities, tokens, credentials or
profiles.json in a release. Profile administration is opt-in after OAuth
provisioning and full-scope consent; creation of the other profiles is a
separate authenticated owner operation.

## 1. Provision capability

Inspect the new installation identity and workspace, existing owner grant,
expiry, files_resource, tool policy and approved default. Confirm read/write
scopes are already granted, grant is active and profile_management is absent.
If any gate fails, stop. Never use identity or config from another installation.

The owner-local capability bootstrap is
packaging/scripts/Enable-OwnerProfileAdministration.ps1. The optional
-RefreshGrantMetadata switch is the explicit fresh-install recovery mode:
it generates a new oauth-full policy revision, extends an active grant to
seven days only if less than 24 hours remain, and rejects existing
profile_management or expired/revoked grants. Default invocation is unchanged
(capability-only, no expiry or policy revision change). Supply current
InstallRoot, DataRoot, OwnerPrincipal, WorkspaceId, DeviceId and InstallationId
as explicit inputs. Use a normal non-elevated interactive owner PowerShell for
the refresh option. Keep the original owner-only ACL, snapshot, private backup,
atomic replacement and exact readback gates.

The existing bootstrap conservatively rejects all running Core or ambiguous
dotnet hosts. This source update does not relax that gate. For side-by-side
installations, do not stop the other installation or circumvent its policy;
use the separately reviewed owner maintenance procedure for the target, or
stop and report the blocker. Do not launch or stop Core by force.

Restart the target through its approved Dashboard/Launcher only after
successful readback. Verify the Workspaces & approvals page is no longer
read-only and the live catalog advertises all six files_profile_admin_* tools.
Refresh the MCP connector if its callable inventory is stale. Require a
successful direct files_profile_admin_list result and valid 64-hex revision.

## 2. Restore only explicitly approved profiles

For the owner's six-profile recovery scenario, the following paths are
relative to the owner-selected existing workspace base directory. Do not
guess the base directory, grant additional roots or automatically create
these profiles during install. Verify the real roots before each operation.

| Profile | Relative root | Mode | Execution access |
| --- | --- | --- | --- |
| projectMapping | Project | read-write | disabled |
| agent | Agent | read-only | disabled |
| shpMaster | Master Data SHP | read-only | disabled |
| Content_Creator | Content Creator | read-write | disabled |
| agent-dev | Agent/phyton_zagent_multiplatform | read-write | full |
| programming | Programming | read-write | disabled |

The full execution mode is an explicit owner decision, not a default.
Do not change appBridge. Use the existing owner-authorized direct MCP APIs
rather than editing profiles.json. For each profile, in table order:
1. Call files_profile_admin_list and retrieve its durable task result.
2. Require a committed catalog, unique absent target and current 64-hex revision.
3. Call files_profile_admin_create with target_profile_id, verified absolute
   root, mode, enabled=true, explicit execution_access, expected_revision and
   unique idempotency_key. Retrieve the domain result via zagent_task_result.
4. Require succeeded, committed, access_sync=committed, correct profile
   fields and approved membership. Require files_list(path=".", profile_id)
   to succeed before continuing.

On any failed gate stop and report the exact error, revision and idempotency
key. Never reuse a stale revision. If files_list fails after creation, first
inspect authorized_by_user and enabled, then allowed_profile_ids. Report both
before further changes; use the approved owner workflow, not manual catalog
writes. Missing membership is not permission to silently expand a grant.

## 3. Acceptance evidence

The final list must have the original default and all six expected profiles,
all enabled and owner-authorized, seven matching resource memberships, and
a successful files_list result for every profile. Confirm the Dashboard
visually and check zagent_access_status. Report final catalog/policy revisions,
expiry, any blockers and the scope of tests.

Live recovery on 6 December 2026 WITA: six create operations committed with
access sync committed and seven files_list checks succeeded; appBridge
remained default and unchanged. The user confirmed the Dashboard was no
longer read-only before creation; the final seven-profile Dashboard display
was not visually verified. No command execution smoke test was performed.
This is evidence of the live owner-admin workflow, not proof that the new
optional bootstrap switch was run against the live installation.

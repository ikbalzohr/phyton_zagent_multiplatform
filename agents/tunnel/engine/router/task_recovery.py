"""Narrow immediate control for interrupted read-only Files searches and stale Files writers.

No executor call, console prerequisite, alternate DB connection or WAL handling.
Recovery only marks the historical row failed; it never replays the original
tool. Stale ArcMap/QGIS writers are NOT recoverable here: they are auto-failed
on Router startup (see orchestration.TaskJournal.recover_incomplete).
"""
import json
import time

from .access import AuthorizationError, digest
from .execution_context import policy_resources
from .files_policy import scope_for_files_tool, validate_files_tool_scope
from .orphan_conflicts import is_safe_read_orphan, is_stale_orphan, nonblocking_probe

TOOL = 'zagent_task_recover'
ORIGINAL = 'files_search'
SCHEMA = {'type': 'object', 'properties': {
    'task_id': {'type': 'string', 'pattern': '^tsk_[0-9a-f]{32}$'},
    'plan_only': {'type': 'boolean', 'default': True},
    'expected_plan': {'type': 'string', 'pattern': '^[0-9a-f]{64}$'}},
    'required': ['task_id'], 'additionalProperties': False,
    'allOf': [{'if': {'properties': {'plan_only': {'const': False}}, 'required': ['plan_only']},
               'then': {'required': ['expected_plan']}}]}


def require_available(auth, authorizer, policy_lookup, original_tool=ORIGINAL, original_scope='files:read'):
    """Gate recovery of one original tool class.

    Defaults preserve the historical read-only search gate (files_search must
    be granted). For a stale writer, pass its own tool/scope instead:
    files_search is NOT required for that class, but files:read, files:write
    and the original scope are, and the original tool must be granted.
    """
    # Like owned receipts, original-tool membership is the authority. Requiring
    # a new grant tool here would make recovery inaccessible to existing owners.
    auth.require('files:read')
    auth.require('files:write')
    if original_tool == ORIGINAL:
        auth.require('files:read', ORIGINAL)
    else:
        auth.require(original_scope, original_tool)
    grant = authorizer.current_grant(auth)
    if not {'files:read', 'files:write', original_scope} <= set(grant.get('scopes', [])) or (original_tool not in grant.get('tools', []) and '*' not in grant.get('tools', [])):
        raise AuthorizationError('TOOL_NOT_AUTHORIZED', 403)
    for name, scope in ((original_tool, original_scope), (TOOL, 'files:write')):
        policy = policy_lookup(name)
        if policy.get('scope') != scope or policy.get('enabled', True) is not True:
            raise AuthorizationError('TOOL_NOT_AUTHORIZED', 403)


def classify_orphan(row, now=None):
    """Diagnostic-only classification of an orphaned row.

    'review_stale_writer_recovery_plan' is Files-only. Stale ArcMap/QGIS
    writers are auto-failed on Router startup, not through this tool.
    """
    if nonblocking_probe(row):
        return 'nonblocking_observation_no_action_required'
    try:
        context = json.loads(row.get('execution_context_json') or '{}')
    except (ValueError, TypeError):
        context = {}
    if not isinstance(context, dict):
        context = {}
    is_search = (
        row.get('service_id') in {'zagent_files', 'zagent_files_v3'}
        and row.get('tool_name') == ORIGINAL
        and context.get('public_tool') == ORIGINAL
        and context.get('required_scope') == 'files:read'
        and context.get('effective_access') == 'read'
    )
    if is_search:
        return 'review_read_only_recovery_plan'
    if is_safe_read_orphan(row):
        # A reviewed safe read never blocks (see blocks_service) and needs no
        # recovery plan; only the canonical files_search is plan-recoverable.
        return 'nonblocking_observation_no_action_required'
    if (row.get('service_id') in {'zagent_files', 'zagent_files_v3'}
            and row.get('tool_name') != ORIGINAL
            and context.get('public_tool') == row.get('tool_name')
            and is_stale_orphan(row, now)):
        return 'review_stale_writer_recovery_plan'
    return 'manual_owner_reconciliation_required'


async def reconciliation_status(orch, auth, limit=50):
    """List only authenticated owner's quarantine blockers without Files access.

    No private file paths, arguments, task contexts, external grants or other
    principals' task IDs. This is diagnostic only; no repair/replay/unlock.
    """
    auth.require('files:read')
    limit = max(1, min(int(limit), 100))
    async with orch.journal._lock:
        rows = orch.journal.conn.execute(
            """SELECT task_id, resource_key, service_id, tool_name, execution_context_json,
                        arguments_json, target_device_id, executed_on,
                        updated_at, started_at, created_at
                 FROM tasks
                 WHERE session_id=? AND state='orphaned'
                   AND started_at IS NOT NULL
                 ORDER BY created_at DESC, task_id DESC LIMIT ?""",
            (auth.owner, limit + 1)).fetchall()
    blockers = []
    for row in rows[:limit]:
        blockers.append({
            'task_id': row['task_id'],
            'tool': row['tool_name'],
            'recovery': classify_orphan(dict(row))
        })
    return {
        'ok': True,
        'diagnostic_only': True,
        'owner_task_count': len(blockers),
        'truncated': len(rows) > limit,
        'tasks': blockers,
        'guidance': ('For read-only search candidates, request a zagent_task_recover '
                     'plan and inspect it before apply. Stale Files writers (older than '
                     '1 hour) can also be cleared with zagent_task_recover plan/apply; '
                     'the write itself is never replayed. For other orphaned tasks '
                     'verify external side effects manually; never blindly replay, '
                     'delete the task journal, or disable resource quarantine. '
                     'Stale ArcMap/QGIS writers are auto-failed on Router startup, '
                     'not through this tool.')
    }

def _conflict():
    raise AuthorizationError('RESOURCE_RECONCILIATION_REQUIRED', 409)


def _classify_row(row):
    """Light, unauthenticated classification for recover(): 'search', 'stale_writer' or None.

    Full authorization/identity checks still happen in _candidate(); this only
    decides which recovery gate applies.
    """
    if row is None or row.get('state') != 'orphaned' or row.get('started_at') is None:
        return None
    if row.get('service_id') not in {'zagent_files', 'zagent_files_v3'}:
        return None
    try:
        context = json.loads(row.get('execution_context_json') or '{}')
    except (ValueError, TypeError):
        return None
    if not isinstance(context, dict):
        return None
    if (row.get('tool_name') == ORIGINAL
            and context.get('public_tool') == ORIGINAL
            and type(context.get('context_version')) is int and context['context_version'] == 1
            and isinstance(context.get('scopes'), list) and 'files:read' in context['scopes']
            and context.get('required_scope') == 'files:read'
            and context.get('effective_access') == 'read'):
        return 'search'
    if is_stale_orphan(row) and context.get('public_tool') == row.get('tool_name'):
        return 'stale_writer'
    return None


def _original_scope(row, kind):
    if kind == 'search':
        return ORIGINAL, 'files:read'
    context = json.loads(row.get('execution_context_json') or '{}')
    return row['tool_name'], context.get('required_scope')


def _candidate(row, auth, placement, authorizer):
    """Validate a recoverable orphan; return (context, kind, original_tool, original_scope).

    'search' keeps the exact historical read-only files_search checks.
    'stale_writer' covers only stale Files writers: the row is marked failed,
    its arguments are never replayed, and no profile/args are validated.
    """
    if row is None or row['session_id'] != auth.owner:
        raise KeyError('TASK_NOT_FOUND')
    try:
        context = json.loads(row['execution_context_json'])
        args = json.loads(row['arguments_json'])
    except (ValueError, TypeError):
        _conflict()
    if not isinstance(context, dict) or not isinstance(args, dict):
        _conflict()
    if row['state'] != 'orphaned' or row['started_at'] is None:
        _conflict()
    if row['service_id'] not in {'zagent_files', 'zagent_files_v3'}:
        _conflict()
    placement.validate(row['target_device_id'])
    if (context.get('principal_id') != auth.principal_id or context.get('workspace_id') != auth.workspace_id
            or context.get('device_id') != placement.device_id
            or context.get('installation_id') != placement.installation_id
            or row['executed_on'] != placement.device_id
            or context.get('policy_revision') != auth.policy_revision
            or context.get('task_id') != row['task_id']
            or context.get('request_id') != row['request_id'] or context.get('trace_id') != row['trace_id']
            or row['resource_key'] != 'installation:'+placement.installation_id
            or row['access_mode'] not in {'read', 'write'}):
        raise AuthorizationError('AUTHORIZATION_CHANGED', 403)
    if row['tool_name'] == ORIGINAL:
        # Historical read-only search path, behaviour unchanged.
        if (context.get('public_tool') != ORIGINAL
                or type(context.get('context_version')) is not int or context.get('context_version') != 1
                or not isinstance(context.get('scopes'), list) or 'files:read' not in context['scopes']
                or context.get('required_scope') != 'files:read'
                or context.get('effective_access') != 'read'):
            _conflict()
        # Scheduler uses an installation WRITE lease even for read-only Files
        # searches. Read-only classification comes from canonical tool/context,
        # never the scheduler's access_mode column.
        validate_files_tool_scope(ORIGINAL, 'files:read', auth.scopes)
        resources = context.get('effective_resources')
        if not isinstance(resources, list) or len(resources) != 1 or not isinstance(resources[0], dict):
            raise AuthorizationError('AUTHORIZATION_CHANGED', 403)
        selected = resources[0].get('profile_id')
        if (args.get('profile_id', selected) != selected
                or set(args) - {'path', 'profile_id', 'query', 'max_results', 'case_sensitive', 'glob'}
                or not isinstance(args.get('path'), str) or not isinstance(args.get('query'), str)):
            _conflict()
        # Recovery changes only the owner's historical read-task state, not Files
        # data or profile grants. Bind current local grant placement/membership; do
        # not require a live backend or today's historical generation token. Every
        # future Files operation still performs its normal live generation check.
        if set(resources[0]) - {'resource_id', 'kind', 'profile_id', 'profile_generation'}:
            raise AuthorizationError('AUTHORIZATION_CHANGED', 403)
        current = policy_resources(auth, placement, 'files:read', authorizer,
                                   selected_profile_id=selected)
        historical = [{k: v for k, v in resources[0].items() if k != 'profile_generation'}]
        if historical != current:
            raise AuthorizationError('AUTHORIZATION_CHANGED', 403)
        return context, 'search', ORIGINAL, 'files:read'
    # Stale Files writer path: mark failed only, never replay the write.
    if not is_stale_orphan(row):
        _conflict()
    if (context.get('public_tool') != row['tool_name']
            or type(context.get('context_version')) is not int or context.get('context_version') != 1
            or not isinstance(context.get('scopes'), list)
            or context.get('required_scope') not in context['scopes']):
        _conflict()
    try:
        canonical = scope_for_files_tool(row['tool_name'])
    except AuthorizationError:
        _conflict()
    if context.get('required_scope') != canonical:
        _conflict()
    validate_files_tool_scope(row['tool_name'], canonical, auth.scopes)
    return context, 'stale_writer', row['tool_name'], canonical


def _idle(orch, row):
    key = row['resource_key']
    # Actual ResourceLockManager lease state, not heartbeat guesses.
    if key in orch.locks._writers or orch.locks._readers.get(key, 0):
        _conflict()
    conn = orch.journal.conn
    if conn.execute("SELECT 1 FROM tasks WHERE resource_key=? AND state NOT IN ('succeeded','failed','cancelled','orphaned') LIMIT 1", (key,)).fetchone():
        _conflict()
    for task_id, runner in orch._active_tasks.items():
        if not runner.done():
            active = conn.execute('SELECT resource_key FROM tasks WHERE task_id=?', (task_id,)).fetchone()
            if active is None or active['resource_key'] == key:
                _conflict()
    for queue in (orch.interactive_queue, orch.background_queue):
        for item in queue._queue:
            queued = conn.execute('SELECT resource_key FROM tasks WHERE task_id=?', (item.task_id,)).fetchone()
            if queued is None or queued['resource_key'] == key:
                _conflict()


async def recover(orch, arguments, auth, placement, get_authorizer, policy_lookup):
    # Same lock order as a scheduler lease release followed by journal access.
    # Holding the condition prevents new resource leases during validation/CAS.
    async with orch.locks._cond:
        async with orch.journal._lock:
            conn = orch.journal.conn
            row = conn.execute('SELECT * FROM tasks WHERE task_id=?', (arguments['task_id'],)).fetchone()
            row = dict(row) if row else None
            if row is None or row['session_id'] != auth.owner:
                raise KeyError('TASK_NOT_FOUND')
            # No backend/network awaits while holding scheduler/journal locks.
            authorizer = get_authorizer()
            # Minimal gate first: unauthenticated callers learn nothing about
            # whether this row is recoverable at all.
            auth.require('files:read')
            auth.require('files:write')
            conn.execute('BEGIN IMMEDIATE')
            try:
                latest = dict(conn.execute('SELECT * FROM tasks WHERE task_id=?', (row['task_id'],)).fetchone())
                # The same immediate control provides authenticated readback,
                # even when ordinary owned receipts still need a broken backend.
                if latest['state'] == 'failed' and arguments.get('plan_only', True):
                    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='task_recovery_audit'").fetchone():
                        _conflict()
                    audit = conn.execute('SELECT * FROM task_recovery_audit WHERE task_id=?', (latest['task_id'],)).fetchone()
                    if not audit:
                        _conflict()
                    before = json.loads(audit['before_json'])
                    after = json.loads(audit['after_json'])
                    kind = _classify_row(before)
                    if kind is None:
                        _conflict()
                    original_tool, original_scope = _original_scope(before, kind)
                    require_available(auth, authorizer, policy_lookup, original_tool, original_scope)
                    _candidate(before, auth, placement, authorizer)
                    expected = dict(before, state='failed', updated_at=audit['recovered_at'], recovered_at=audit['recovered_at'])
                    if (after != latest or after != expected or audit['actor_id'] != auth.principal_id
                            or audit['workspace_id'] != auth.workspace_id):
                        _conflict()
                    remaining = conn.execute("SELECT COUNT(*) FROM tasks WHERE resource_key=? AND state='orphaned' AND started_at IS NOT NULL", (latest['resource_key'],)).fetchone()[0]
                    conn.rollback()
                    return {'ok': True, 'task_id': latest['task_id'], 'plan_only': True, 'state': 'failed',
                            'expected_plan': audit['plan_digest'], 'audit_verified': True,
                            'remaining_resource_orphans': remaining}
                kind = _classify_row(latest)
                if kind is None:
                    _conflict()
                original_tool, original_scope = _original_scope(latest, kind)
                require_available(auth, authorizer, policy_lookup, original_tool, original_scope)
                context, kind2, original_tool2, original_scope2 = _candidate(latest, auth, placement, authorizer)
                if kind2 != kind or original_tool2 != original_tool or original_scope2 != original_scope:
                    _conflict()
                _idle(orch, latest)
                action = 'orphaned_read_search_to_failed' if kind == 'search' else 'orphaned_stale_writer_to_failed'
                classification = 'read_only_search_no_replay' if kind == 'search' else 'stale_uncertain_writer_no_replay'
                plan = digest({'version': 1, 'action': action,
                    'row': latest, 'grant': authorizer.current_grant(auth),
                    'original_policy': policy_lookup(original_tool), 'control_policy': policy_lookup(TOOL)})
                result = {'ok': True, 'task_id': latest['task_id'], 'plan_only': arguments.get('plan_only', True),
                          'expected_plan': plan, 'from_state': 'orphaned', 'state': 'failed',
                          'classification': classification}
                if result['plan_only']:
                    conn.rollback()
                    return result
                if arguments.get('expected_plan') != plan:
                    _conflict()
                conn.execute('''CREATE TABLE IF NOT EXISTS task_recovery_audit (
                    task_id TEXT PRIMARY KEY, plan_digest TEXT NOT NULL, actor_id TEXT NOT NULL,
                    workspace_id TEXT NOT NULL, recovered_at REAL NOT NULL,
                    before_json TEXT NOT NULL, after_json TEXT NOT NULL)''')
                stamp = time.time()
                # Full-row CAS, including original evidence and every nullable field.
                where = ' AND '.join('"'+column+'" IS ?' for column in latest)
                changed = conn.execute('UPDATE tasks SET state=\'failed\', updated_at=?, recovered_at=? WHERE '+where,
                                       (stamp, stamp, *latest.values()))
                if changed.rowcount != 1:
                    _conflict()
                after = dict(conn.execute('SELECT * FROM tasks WHERE task_id=?', (latest['task_id'],)).fetchone())
                expected = dict(latest, state='failed', updated_at=stamp, recovered_at=stamp)
                if after != expected:
                    _conflict()
                conn.execute('INSERT INTO task_recovery_audit VALUES (?,?,?,?,?,?,?)', (
                    latest['task_id'], plan, context['principal_id'], context['workspace_id'], stamp,
                    json.dumps(latest, sort_keys=True), json.dumps(after, sort_keys=True)))
                # Exact same quarantine predicate used by server._executor.
                remaining = conn.execute("SELECT COUNT(*) FROM tasks WHERE resource_key=? AND state='orphaned' AND started_at IS NOT NULL", (latest['resource_key'],)).fetchone()[0]
                conn.commit()
                persisted = dict(conn.execute('SELECT * FROM tasks WHERE task_id=?', (latest['task_id'],)).fetchone())
                if persisted != after:
                    _conflict()
                return {**result, 'audit_recorded': True, 'remaining_resource_orphans': remaining}
            except BaseException:
                conn.rollback()
                raise

'use strict';
const base = '/api/management/v1/';
// Match only the static administrator hint; never display upstream exception/title/detail text.
const profileDependencyHint = 'Use authenticated local-owner diagnostics with this request ID to check owner profile authorization, private management connectivity, and catalog validation. This response does not identify the failed check or prove Files is stopped. Do not bypass authorization. For uncertain mutations, retain the same payload and idempotency key.';
const profileBindingReasons = new Set(['BINDING_IDENTIFIERS', 'CAPABILITY_ACTIONS', 'CAPABILITY_AMBIGUOUS', 'CAPABILITY_DEVICE', 'CAPABILITY_INSTALLATION', 'CAPABILITY_MISSING', 'CAPABILITY_REVISION', 'CAPABILITY_SCHEMA', 'CAPABILITY_VERSION', 'CAPABILITY_WORKSPACE', 'CONFIG_ACL', 'CONFIG_CHANGED', 'CONFIG_DUPLICATE_KEY', 'CONFIG_IDENTITY', 'CONFIG_JSON', 'CONFIG_PATH', 'CONFIG_PLATFORM', 'CONFIG_PRIVATE_PATH', 'CONFIG_READ', 'CONFIG_REPARSE', 'CONFIG_SCHEMA', 'CONFIG_SIZE', 'GRANTS_SCHEMA', 'GRANT_EXPIRY', 'GRANT_REVOKED', 'GRANT_SCOPES', 'GRANT_TOOLS', 'RESOURCE_DEFAULT', 'RESOURCE_DEVICE', 'RESOURCE_ID', 'RESOURCE_INSTALLATION', 'RESOURCE_KIND', 'RESOURCE_MEMBERSHIP', 'RESOURCE_PROFILE_ID', 'RESOURCE_REVOKED', 'RESOURCE_SCHEMA', 'TOOL_POLICY', 'WORKSPACE_MISMATCH', 'UNKNOWN']);
let csrf, profileRevision, page = '', generation = 0, timer, busy = false;
let shutdownPhase = 'idle';
const $ = id => document.getElementById(id);
const node = (tag, text) => { const n = document.createElement(tag); if (text !== undefined) n.textContent = String(text); return n; };
const display = value => value == null ? 'unknown' : typeof value === 'object' ? JSON.stringify(value) : String(value);
const executionAccessLabel = value => ({ disabled: 'Disabled', developer: 'Developer', full: 'Full', legacy: 'Legacy (local policy)', unknown: 'Unknown' })[value] || (value == null ? 'Legacy (local policy)' : 'Unknown');
const visualMetadata = (value) => value ? { source: value.source, label: value.label, mimeType: value.mimeType, bytes: value.bytes, capturedAtUtc: value.capturedAtUtc } : null;
async function request(path, options = {}) {
  const response = await fetch(path.startsWith('/') ? path : base + path, { credentials: 'same-origin', cache: 'no-store', ...options });
  if (response.status === 401) { const error = new Error('Local Windows owner authentication unavailable; no success is assumed.'); error.status = 401; throw error; }
  if (!response.ok) {
    const failure = await response.json().catch(() => null);
    const code = typeof failure?.code === 'string' && /^[A-Z0-9_]{1,80}$/.test(failure.code) ? ` ${failure.code}` : '';
    const requestId = typeof failure?.requestId === 'string' && /^[A-Za-z0-9_.:-]{1,128}$/.test(failure.requestId) ? ` Request ID: ${failure.requestId}.` : '';
    const hint = failure?.hint === profileDependencyHint ? ` ${profileDependencyHint}` : '';
    // Administrator profile envelope only; a boundary is not a diagnosis or health claim.
    const stage = hint && ['OWNER_BINDING', 'PRIVATE_REQUEST', 'RESPONSE_VALIDATION', 'UNKNOWN'].includes(failure?.stage) ? ` Failure stage: ${failure.stage}.` : '';
    const reason = hint && failure?.stage === 'OWNER_BINDING' && profileBindingReasons.has(failure?.reason) ? ` Failure reason: ${failure.reason}.` : '';
    const error = new Error(`Request unavailable (${response.status})${code}; no success is assumed.${requestId}${stage}${reason}${hint}`); error.status = response.status; throw error;
  }
  return response.status === 204 ? null : response.json();
}
async function mutate(path, body, method = 'POST') {
  if (!csrf) csrf = (await request('csrf')).token;
  return request(path, { method, headers: { 'Content-Type': 'application/json', 'X-CSRF-TOKEN': csrf,
    'Idempotency-Key': crypto.randomUUID(), ...(profileRevision ? { 'If-Match': profileRevision } : {}) }, body: body === undefined ? undefined : JSON.stringify(body) });
}
function notice(text, error = false) { $('notice').textContent = text; $('notice').classList.toggle('error', error); }
function button(label, action, danger = false) {
  const b = node('button', label); b.type = 'button'; if (danger) b.className = 'danger';
  b.addEventListener('click', async () => { b.disabled = true; try { await action(); } catch (e) { if (!e.profileUncertain) notice(e.message, true); } finally { b.disabled = false; } }); return b;
}
function table(target, rows, fields, actions) {
  target.replaceChildren();
  if (!rows?.length) { target.append(node('p', 'No records in the current bounded snapshot.')); return; }
  const wrapper = node('div'); wrapper.className = 'table-scroll'; const t = node('table'), head = node('tr');
  fields.forEach(f => head.append(node('th', f === 'execution_access' ? 'Execution Access' : f))); if (actions) head.append(node('th', 'Actions')); t.append(head);
  rows.slice(0, 200).forEach(row => { const tr = node('tr'); fields.forEach(f => tr.append(node('td', f === 'execution_access' ? executionAccessLabel(row[f]) : display(row[f]))));
    if (actions) { const td = node('td'); actions(row).forEach(b => td.append(b)); tr.append(td); } t.append(tr); });
  wrapper.append(t); target.append(wrapper);
}
function record(target, data) {
  const dl = node('dl'); dl.className = 'record';
  Object.entries(data || {}).forEach(([key, value]) => { dl.append(node('dt', key), node('dd', display(value))); }); target.replaceChildren(dl);
}
function fillChromeProfileOptions(d) {
  const select = $('chrome-profile');
  if (!select) return;
  const previous = select.value;
  const options = Array.isArray(d?.chromeProfileOptions) ? d.chromeProfileOptions : [];
  select.replaceChildren();
  select.append(node('option', ''));
  options.forEach(value => { const option = node('option', value); option.value = value; select.append(option); });
  select.value = options.includes(previous) ? previous : options.includes(d?.chromeProfile) ? d.chromeProfile : '';
}
async function command(path, body, method) {
  const result = await mutate(path, body, method);
  if (!result.operationId) { notice(result.message || 'Request acknowledged.'); return; }
  notice(`Operation ${result.operationId}: ${result.state}. Request disconnect does not cancel it.`);
  // Poll the SAME operation ID; never replay the command on missing response or unknown outcome.
  for (let n = 0; n < 45; n++) {
    await new Promise(resolve => setTimeout(resolve, 1000));
    const op = await request('operations/' + encodeURIComponent(result.operationId));
    notice(`Operation ${op.operationId}: ${op.state}${op.method === 'task.cancel' && op.state === 'succeeded' ? ' — cancel requested; refresh job state to confirm.' : ''}`, ['failed','unknown','conflict'].includes(op.state));
    if (!['accepted', 'running'].includes(op.state)) { await refresh(); return; }
  }
  notice('Operation still pending. Do not replay it; inspect its operation ID later.', true);
}
let pendingProfileCommand;
async function profileCommand(path, body, method = 'POST') {
  if (pendingProfileCommand) {
    notice('Resolve the previous uncertain profile command before submitting another.', true);
    $('notice').append(button('Retry exact command', sendProfileCommand));
    const error = new Error('Previous profile outcome unresolved.'); error.profileUncertain = true; throw error;
  }
  pendingProfileCommand = { path, body: JSON.stringify(body), method, key: crypto.randomUUID(), revision: profileRevision };
  return sendProfileCommand();
}
async function sendProfileCommand() {
  const cmd = pendingProfileCommand;
  try {
    if (!csrf) csrf = (await request('csrf')).token;
    const result = await request(cmd.path, { method: cmd.method, headers: {
      'Content-Type': 'application/json', 'X-CSRF-TOKEN': csrf, 'Idempotency-Key': cmd.key, 'If-Match': cmd.revision
    }, body: cmd.body });
    if (result.status !== 'committed' || result.access_sync !== 'committed') throw new Error('No committed backend outcome.');
    pendingProfileCommand = null; notice(`Profile committed · access synchronized · revision ${result.revision}`); await refresh();
  } catch (error) {
    if ([400,403,409,428,429].includes(error.status)) { pendingProfileCommand = null; await refresh(); throw error; }
    notice(error.message + ' Outcome not assumed. Same actor/key/payload is retained.', true);
    $('notice').append(button('Retry exact command', sendProfileCommand));
    error.profileUncertain = true;
    throw error;
  }
}
function profileEditor(row, target) {
  if (target.querySelector('form')) { notice('Resolve the current edit before starting another.', true); return; }
  const form = node('form'); form.className = 'form-row';
  const root = node('input'); root.value = row.root; root.required = true;
  const mode = node('select'); ['read-only','read-write'].forEach(value => { const option = node('option',value); option.value = value; mode.append(option); }); mode.value = row.mode;
  const execution = node('select'); const executionModes = row.execution_access ? ['disabled','developer','full'] : ['legacy','disabled','developer','full'];
  executionModes.forEach(value => { const option = node('option', value === 'legacy' ? 'Legacy (current local policy)' : value); option.value = value; execution.append(option); });
  execution.value = row.execution_access || 'legacy';
  const enabled = node('input'); enabled.type = 'checkbox'; enabled.checked = row.enabled;
  const description = node('input'); description.value = row.description || ''; description.maxLength = 512;
  [['Root',root],['Mode',mode],['Execution Access',execution],['Enabled',enabled],['Description',description]].forEach(([text,input]) => { const label = node('label',text); label.append(input); form.append(label); });
  form.append(button('Save profile', async () => { await profileCommand('workspaces/profiles/' + encodeURIComponent(row.name),
    { changes: { root: root.value, mode: mode.value, enabled: enabled.checked, description: description.value,
      ...(execution.value === 'legacy' ? {} : { execution_access: execution.value }) } }, 'PUT'); form.remove(); }));
  form.append(button('Cancel edit', () => form.remove()));
  form.addEventListener('submit', e => e.preventDefault());
  return form;
}
let diagnosticEvents = [], diagnosticFilters = '';
function diagnosticQuery() {
  const values = new FormData($('diagnostics-form')), query = new URLSearchParams({ limit: '200' });
  ['component','severity','requestId'].forEach(key => { const value = values.get(key); if (value) query.set(key, value); });
  return query.toString();
}
function diagnosticTable() {
  const text = $('diagnostics-search').value.toLowerCase();
  const rows = diagnosticEvents.filter(row => ['timestampUtc','requestId','component','stage','code','severity','message'].some(key => String(row[key] || '').toLowerCase().includes(text)));
  table($('diagnostics-events'), rows, ['timestampUtc','requestId','component','stage','code','severity','message']);
}
const data = async path => (await request(path)).data;
async function render(current, stamp) {
  // Fetch everything needed for a page before touching DOM; old-page requests cannot overwrite a newer page.
  const apply = fn => { if (stamp === generation && current === page) fn(); };
  if (current === 'overview') { const d = await data('overview'); apply(() => record($('overview-content'), d)); }
  if (current === 'agents') {
    const [agents, capabilities] = await Promise.all([data('agents'), data('capabilities')]);
    apply(() => { table($('agents-content'), agents, ['agentId','version','health','processState','processTreeOwned','lastError'], row =>
      ['start','stop','restart','refresh'].map(operation => button(operation, () => command('agents/' + encodeURIComponent(row.agentId) + '/actions', { operation }), operation === 'stop')));
      table($('capabilities-content'), capabilities, ['agentId','capability','access','execution','supportsCancel','supportsResume']); });
  }
  if (current === 'workspaces') {
    let d, localOnly = false;
    try { d = await data('workspaces'); }
    catch (error) {
      if (error.status !== 503) throw error;
      // Read-only owner inventory, never an administrative grant or fallback
      // for create/update/default/delete operations.
      d = await data('workspaces/local-profiles');
      localOnly = true;
    }
    apply(() => {
      profileRevision = localOnly ? undefined : d.revision;
      $('profile-form').hidden = localOnly;
      const target = $('workspaces-content');
      target.replaceChildren(node('p', localOnly
        ? 'Local profile configuration (READ ONLY). Profile administration is not provisioned or reachable; no create, edit, default change or delete permission is assumed.'
        : `Workspace: ${d.workspaceId} · default profile: ${d.defaultProfile} · unavailable dependencies: ${display(d.unavailableDependencies)}`));
      const profiles = node('div'); target.append(profiles);
      if (localOnly) {
        target.append(node('p', `Configured default: ${d.defaultProfile || 'none'} · This is not a validated backend authorization catalog.`));
        table(profiles, d.profiles, ['name','root','mode','execution_access','enabled','active','authorized_by_user']);
        return;
      }
      table(profiles, d.profiles, ['name','root','mode','execution_access','enabled','description','authorized_by_user'], row => [
        button('Edit', () => { const editor = profileEditor(row, target); if (!editor) return; target.append(editor); editor.querySelector('input').focus(); }),
        button('Set default', () => profileCommand('workspaces/profiles/' + encodeURIComponent(row.name) + '/default', {})),
        button('Remove', async () => { let replacement_default_id;
          if (row.name === d.defaultProfile) { replacement_default_id = prompt('Exact replacement default profile ID (required)', ''); if (!replacement_default_id) return; }
          await profileCommand('workspaces/profiles/' + encodeURIComponent(row.name), replacement_default_id ? { replacement_default_id } : {}, 'DELETE'); }, true)]);
      target.append(node('h2','Action approvals')); const approvals = node('div'); target.append(approvals);
      table(approvals, d.pendingApprovals, ['requestId','kind','source','status','summary'], row => row.source === 'Files' && row.canResolveLocally ?
        ['approve','deny'].map(action => button(action, async () => { if (confirm(`${action} this exact Files request?`)) await command('approvals/' + encodeURIComponent(row.requestId) + '/decision', { requestId: row.requestId, action, source: 'Files' }); })) : [node('span','Use the owning agent consent UI; no dashboard grant.')]);
    });
  }
  if (current === 'connections') { const [d, routes] = await Promise.all([data('connections'), data('routes')]); apply(() => { record($('connections-content'), d); fillChromeProfileOptions(d); table($('routes-content'), routes.services, ['name','namespace','agentStatus','mcpStatus','routing','tools','lastError']); }); }
  if (current === 'jobs') { const d = await data('jobs'); apply(() => table($('jobs-content'), d.tasks, ['taskId','principalId','workspaceId','agent','tool','state','progress','stopMode'], row => row.canStop ? [button('Request cancel', () => command('jobs/' + encodeURIComponent(row.taskId) + '/cancel', {}), true)] : [])); }
  if (current === 'artifacts') { const visual = await request('visuals').catch(() => ({ available: false })); const d = await request('artifacts'); apply(() => { record($('artifacts-content'), { latest: visualMetadata(visual), download: d.available ? d.contentUrl : null }); if (d.available && d.contentUrl?.startsWith(base + 'artifacts/')) { const a = node('a', 'Download verified artifact'); a.href = d.contentUrl; a.download = ''; $('artifacts-content').append(a); } }); }
  if (current === 'diagnostics') {
    const filters = diagnosticFilters || 'limit=200';
    const d = await request('diagnostics?' + filters);
    apply(() => {
      diagnosticEvents = d.events || [];
      $('diagnostics-status').textContent = `Diagnostics: ${d.status}. Captured: ${d.capturedAtUtc}. ${d.coverage}`;
      $('diagnostics-export').href = base + 'diagnostics/export?' + filters;
      record($('diagnostics-runtime'), d.runtime);
      table($('diagnostics-sources'), d.sources, ['component','status','accepted','ignored','truncated']);
      diagnosticTable();
    });
  }
  if (current === 'logs') { const d = await request('logs'); apply(() => table($('logs-content'), d.technical, ['timestampUtc','level','source','event','message'])); }
  if (current === 'settings') { const d = await request('settings'); apply(() => record($('settings-content'), d)); }
  // 'updates' has no bounded polling: its content is driven only by the
  // Check for updates / Update & Install buttons below, because a check
  // runs git fetch in the source checkout and must not repeat every 3s.
}
async function refresh() {
  if (shutdownPhase !== 'idle' || busy || document.hidden) return;
  if (page === 'workspaces' && $('workspaces-content').querySelector('form')) { clearTimeout(timer); timer = setTimeout(refresh, 3000); return; }
  busy = true; const current = page, stamp = generation;
  try { await render(current, stamp); if (stamp === generation && current !== 'updates') { $('freshness').textContent = `Last successful response: ${new Date().toLocaleTimeString()} · bounded polling · installation scope`; $('freshness').classList.remove('offline'); } }
  catch (e) { if (stamp === generation) { $('freshness').textContent = 'OFFLINE / UNAVAILABLE — previous data is stale. ' + e.message; $('freshness').classList.add('offline'); } }
  finally { busy = false; clearTimeout(timer); if (shutdownPhase === 'idle') timer = setTimeout(refresh, $('freshness').classList.contains('offline') ? 10000 : 3000); }
}
function navigate() {
  if (shutdownPhase !== 'idle') return;
  const allowed = ['overview','agents','workspaces','connections','jobs','artifacts','diagnostics','logs','settings','updates'];
  page = allowed.includes(location.hash.slice(1)) ? location.hash.slice(1) : 'overview'; generation++;
  document.querySelectorAll('.page').forEach(s => { s.hidden = s.id !== page; });
  document.querySelectorAll('nav a').forEach(a => a.classList.toggle('active', a.hash === '#' + page));
  $('heading').textContent = document.querySelector(`nav a[href="#${page}"]`).textContent;
  $('freshness').textContent = 'Refreshing; no current snapshot yet…'; clearTimeout(timer); refresh();
}
document.querySelectorAll('[data-runtime]').forEach(b => b.addEventListener('click', () => { if (confirm(`Request ${b.dataset.runtime}?`)) command('runtime/actions', { operation: b.dataset.runtime }).catch(e => notice(e.message, true)); }));
document.querySelectorAll('[data-integration]').forEach(b => b.addEventListener('click', () => {
  const action = b.dataset.integration;
  if (action === 'chrome.request_access') {
    const profile = $('chrome-profile')?.value || '';
    if (!profile) { notice('Select a Chrome profile before requesting access.', true); return; }
    command('connections/actions', { action, chromeProfile: profile }).catch(e => notice(e.message, true));
    return;
  }
  if (action === 'chrome.disconnect') {
    if (!confirm('Disconnect the trusted Chrome profile? Persistent access and the durable reconnect secret will be removed.')) return;
    command('connections/actions', { action }).catch(e => notice(e.message, true));
    return;
  }
  command('connections/actions', { action }).catch(e => notice(e.message, true));
}));
function bindShutdownDialog() {
  const dialog = $('shutdown-dialog'), trigger = $('shutdown');
  const confirmButton = $('shutdown-confirm'), cancelButton = $('shutdown-cancel');
  trigger.addEventListener('click', () => {
    if (shutdownPhase !== 'idle' || dialog.open) return;
    $('shutdown-status').textContent = '';
    dialog.showModal(); cancelButton.focus();
  });
  cancelButton.addEventListener('click', () => { if (shutdownPhase === 'idle') dialog.close(); });
  dialog.addEventListener('cancel', event => { if (shutdownPhase !== 'idle') event.preventDefault(); });
  confirmButton.addEventListener('click', async () => {
    if (shutdownPhase !== 'idle' || !dialog.open) return;
    shutdownPhase = 'requesting'; generation++; clearTimeout(timer);
    trigger.disabled = confirmButton.disabled = cancelButton.disabled = true;
    $('shutdown-status').textContent = 'Mengirim permintaan Stop Core…';
    try {
      // Keep the existing authenticated/CSRF-protected endpoint and server confirmation contract.
      // Shutdown is not a queued management operation; never poll it or replay it automatically.
      const result = await mutate('runtime/shutdown', { confirmation: 'STOP CORE' });
      if (result?.state !== 'accepted') throw new Error('shutdown_outcome_unknown');
      shutdownPhase = 'accepted'; dialog.close();
      document.querySelectorAll('button, input, select').forEach(control => { control.disabled = true; });
      notice('Permintaan Stop Core diterima. Core dan agen sedang berhenti; dashboard akan terputus. Gunakan launcher untuk memulai kembali.');
      $('freshness').textContent = 'Shutdown diterima — pemantauan dihentikan. Ini bukan verifikasi bahwa proses sudah keluar.';
    } catch (error) {
      if ([400, 401, 403, 409, 428, 429].includes(error.status)) {
        shutdownPhase = 'idle'; trigger.disabled = confirmButton.disabled = cancelButton.disabled = false;
        $('shutdown-status').textContent = 'Permintaan Stop Core ditolak. Periksa otorisasi sebelum mencoba kembali.';
        notice('Permintaan Stop Core ditolak; tidak ada keberhasilan yang diasumsikan.', true);
        cancelButton.focus(); refresh();
      } else {
        shutdownPhase = 'uncertain'; dialog.close();
        document.querySelectorAll('button, input, select').forEach(control => { control.disabled = true; });
        notice('Status penghentian Core belum terkonfirmasi. Koneksi mungkin terputus saat shutdown; periksa proses di laptop. Permintaan tidak dikirim ulang otomatis.', true);
        $('freshness').textContent = 'Status shutdown belum terkonfirmasi — pemantauan dihentikan.';
        $('freshness').classList.add('offline');
      }
    }
  });
}
bindShutdownDialog();

// Source updates: check only reads (git fetch + rev-parse in the owner's
// local checkout). Apply is a deliberate owner click, never automatic, and
// Core shuts down for it, so a lost connection after apply is expected.
let sourceUpdateLatest = null;
async function checkSourceUpdates() {
  const status = $('updates-status'), content = $('updates-content'), apply = $('source-updates-apply');
  status.textContent = 'Checking origin/zagent-v1…'; apply.disabled = true; sourceUpdateLatest = null;
  try {
    const d = await request('source-updates/check');
    sourceUpdateLatest = d.update_available ? d.latest_commit : null;
    apply.disabled = !d.update_available;
    status.textContent = d.update_available
      ? `Update available: ${d.behind_count} commit(s) behind origin/zagent-v1.`
      : 'Already up to date with origin/zagent-v1.';
    const rows = { installed_commit: d.installed_commit || 'unknown (INSTALLED_VERSION.json not found)',
      source_head: d.source_head, latest_commit: d.latest_commit, branch: d.branch,
      behind_count: d.behind_count, changed_files: (d.changed_files || []).join(', ') || 'none',
      commits: (d.commits || []).join('\n') || 'none' };
    content.replaceChildren(); const dl = node('dl'); dl.className = 'record';
    Object.entries(rows).forEach(([k, v]) => { dl.append(node('dt', k), node('dd', String(v))); });
    content.append(dl);
  } catch (e) { status.textContent = 'Check failed: ' + e.message; notice(e.message, true); }
}
// Source updates: the confirmation is an in-page <dialog>, not window.confirm().
// A native confirm() is auto-dismissed (or never surfaces) under browser
// automation, so an automated click silently aborted the apply; a <dialog> is
// part of the DOM, so both a human and automation can click its buttons.
// The dialog is built here (not in Index.cshtml) so this fix works on the
// running install without a rebuild; it reuses the shutdown dialog styling.
function sourceUpdatesDialog() {
  let dialog = $('source-updates-dialog');
  if (dialog) return dialog;
  dialog = document.createElement('dialog');
  dialog.id = 'source-updates-dialog';
  dialog.className = 'shutdown-dialog';
  dialog.setAttribute('aria-labelledby', 'source-updates-title');
  const title = document.createElement('h2');
  title.id = 'source-updates-title'; title.textContent = 'Install update?';
  const text = document.createElement('p');
  text.id = 'source-updates-description';
  const actions = document.createElement('div');
  actions.className = 'shutdown-actions';
  const cancel = document.createElement('button');
  cancel.id = 'source-updates-cancel'; cancel.type = 'button'; cancel.className = 'secondary'; cancel.textContent = 'Cancel';
  const confirmButton = document.createElement('button');
  confirmButton.id = 'source-updates-confirm'; confirmButton.type = 'button'; confirmButton.textContent = 'Update & Install';
  actions.append(cancel, confirmButton);
  dialog.append(title, text, actions);
  document.body.append(dialog);
  cancel.addEventListener('click', () => { dialog.close(); });
  confirmButton.addEventListener('click', () => { if (!dialog.open) return; dialog.close(); applySourceUpdates().catch(e => notice(e.message, true)); });
  return dialog;
}
function bindSourceUpdatesDialog() {
  const apply = $('source-updates-apply');
  apply.addEventListener('click', () => {
    if (!sourceUpdateLatest) { $('updates-status').textContent = 'Run Check for updates first.'; return; }
    const dialog = sourceUpdatesDialog();
    if (dialog.open) return;
    $('source-updates-description').textContent = `Install ${sourceUpdateLatest} from origin/zagent-v1? Core will shut down; the dashboard will disconnect while the update runs.`;
    dialog.showModal();
    $('source-updates-cancel').focus();
  });
}
async function applySourceUpdates() {
  const status = $('updates-status'), apply = $('source-updates-apply');
  if (!sourceUpdateLatest) { status.textContent = 'Run Check for updates first.'; return; }
  apply.disabled = true;
  const updateId = 'src-' + crypto.randomUUID().slice(0, 8);
  try {
    const result = await mutate('source-updates/apply', { updateId, expectedLatestCommit: sourceUpdateLatest });
    status.textContent = 'Update accepted (worker ' + result.workerPid + '). Core is shutting down; the dashboard will disconnect. Reopen it in a few minutes and run Check for updates again.';
    notice('Update worker started. Do not replay the apply request; the worker owns pull, tests, validation, publish, deploy, restart and rollback.');
    // Poll the result journal while Core is still up; a disconnect here is
    // expected, not a failure, and is not replayed.
    for (let n = 0; n < 30; n++) {
      await new Promise(resolve => setTimeout(resolve, 2000));
      try {
        const outcome = await request('source-updates/' + encodeURIComponent(updateId));
        status.textContent = 'Update ' + outcome.state + (outcome.reason ? ': ' + outcome.reason : '') + (outcome.installed_commit ? ' · installed ' + outcome.installed_commit : '');
        if (['succeeded', 'failed', 'rolled_back', 'manual_recovery_required'].includes(outcome.state)) return;
      } catch (e) { status.textContent = 'Core is shutting down for the update. Reopen the dashboard in a few minutes and run Check for updates again.'; return; }
    }
    status.textContent = 'Update still running after 60s. Do not replay it; reopen the dashboard later and run Check for updates again.';
  } catch (e) { status.textContent = 'Update was not accepted: ' + e.message; notice(e.message, true); apply.disabled = false; }
}
$('source-updates-check').addEventListener('click', () => { checkSourceUpdates().catch(e => notice(e.message, true)); });
bindSourceUpdatesDialog();

$('profile-form').addEventListener('submit', async e => { e.preventDefault(); try {
  const values = Object.fromEntries(new FormData(e.target)); values.enabled = e.target.elements.enabled.checked;
  await profileCommand('workspaces/profiles', values); e.target.reset();
} catch (err) { if (!err.profileUncertain) notice(err.message, true); } });
$('workflow-form').addEventListener('submit', async e => { e.preventDefault(); const values = Object.fromEntries(new FormData(e.target));
  try { const path = values.runId ? 'workflows/' + encodeURIComponent(values.runId) + '/evidence' : 'workflows'; const result = await request(path + '?principalId=' + encodeURIComponent(values.principalId)); record($('workflows-content'), result); }
  catch (err) { notice(err.message, true); } });
$('diagnostics-form').addEventListener('submit', async e => { e.preventDefault(); diagnosticFilters = diagnosticQuery(); generation++; await refresh(); });
$('diagnostics-search').addEventListener('input', diagnosticTable);
addEventListener('hashchange', navigate); document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); }); navigate();

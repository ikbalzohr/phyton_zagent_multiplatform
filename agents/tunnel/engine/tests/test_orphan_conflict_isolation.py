"""Regression: a stale ArcMap ping must not quarantine Files development.

All rows and execution contexts are synthetic. No live journal is touched.
"""
import json
import time
import unittest

from router.orphan_conflicts import blocks_service, is_safe_read_orphan, is_stale_orphan, nonblocking_probe


def orphan(service, tool, *, canonical=False):
    context = {
        'context_version': 1, 'public_tool': tool,
        'required_scope': 'arcmap:inspect', 'installation_id': 'install',
        'device_id': 'device',
        'effective_resources': [{'kind': 'arcmap', 'resource_id': 'installation:install'}],
    } if canonical else {}
    return {
        'service_id': service, 'tool_name': tool,
        'resource_key': 'installation:install',
        'arguments_json': '{}',
        'execution_context_json': json.dumps(context),
        'target_device_id': 'device', 'executed_on': 'device',
    }


class OrphanConflictsTests(unittest.TestCase):
    def test_canonical_arcmap_ping_does_not_block_any_service(self):
        row = orphan('zagent_arcmap', 'arcmap_ping', canonical=True)
        self.assertTrue(nonblocking_probe(row))
        for target in ('zagent_files', 'zagent_files_v3', 'zagent_arcmap',
                       'zagent_web', 'zagent_qgis', '__workflow__'):
            with self.subTest(target=target):
                self.assertFalse(blocks_service(row, target))

    def test_live_legacy_ping_uses_execute_scope_but_is_still_no_effect(self):
        # Actual 2026-11-06 orphaned arcmap_ping used arcmap:execute.
        # The operation itself, not the coarse OAuth scope, is read-only.
        row = orphan('zagent_arcmap', 'arcmap_ping', canonical=True)
        context = json.loads(row['execution_context_json'])
        context['required_scope'] = 'arcmap:execute'
        row['execution_context_json'] = json.dumps(context)
        self.assertTrue(nonblocking_probe(row))
        for target in ('zagent_files', 'zagent_arcmap', 'zagent_web'):
            self.assertFalse(blocks_service(row, target))

    def test_uncertain_arcmap_writer_quarantines_only_arcmap_family(self):
        row = orphan('zagent_arcmap', 'arcmap_set_title')
        self.assertFalse(nonblocking_probe(row))
        self.assertTrue(blocks_service(row, 'zagent_arcmap'))
        for target in ('zagent_files', 'zagent_files_v3', 'zagent_web', 'zagent_qgis'):
            with self.subTest(target=target):
                self.assertFalse(blocks_service(row, target))

    def test_files_command_orphan_blocks_files_and_qgis_not_arcmap_or_browser(self):
        row = orphan('zagent_files', 'files_exec_command')
        for target in ('zagent_files', 'zagent_files_v3', 'zagent_qgis'):
            self.assertTrue(blocks_service(row, target))
        for target in ('zagent_arcmap', 'zagent_web'):
            self.assertFalse(blocks_service(row, target))

    def test_mutating_browser_orphan_is_scoped_to_browser(self):
        row = orphan('zagent_web', 'web_click')
        self.assertTrue(blocks_service(row, 'zagent_web'))
        self.assertFalse(blocks_service(row, 'zagent_files'))
        self.assertFalse(blocks_service(row, 'zagent_arcmap'))

    def test_workflow_and_unknown_services_fail_closed(self):
        for source in ('__workflow__', 'unknown_service'):
            row = orphan(source, 'arcmap_goal_execute')
            for target in ('zagent_files', 'zagent_arcmap', 'zagent_web'):
                self.assertTrue(blocks_service(row, target))
        row = orphan('zagent_arcmap', 'arcmap_set_title')
        for target in ('__workflow__', 'unknown_service'):
            self.assertTrue(blocks_service(row, target))

    def test_spoofed_or_corrupt_ping_context_does_not_bypass_quarantine(self):
        base = orphan('zagent_arcmap', 'arcmap_ping', canonical=True)
        mutations = [
            {'execution_context_json': '{}'},
            {'arguments_json': '{"unexpected":true}'},
            {'execution_context_json': 'not-json'},
            {'target_device_id': 'different'},
            {'service_id': 'zagent_files'},
        ]
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                row = dict(base, **mutation)
                self.assertFalse(nonblocking_probe(row))
                self.assertTrue(blocks_service(row, 'zagent_arcmap'))

    def test_canonical_current_mxd_status_is_nonblocking(self):
        for scope in ("arcmap:inspect", "arcmap:execute"):
            row = orphan("zagent_arcmap", "arcmap_get_status", canonical=True)
            context = json.loads(row["execution_context_json"])
            context["required_scope"] = scope
            row["execution_context_json"] = json.dumps(context)
            self.assertTrue(nonblocking_probe(row))
            self.assertFalse(blocks_service(row, "zagent_arcmap"))
            for mutation in ({"arguments_json": "{\"unexpected\":true}"},
                             {"target_device_id": "other"},
                             {"execution_context_json": "{}"},
                             {"resource_key": "installation:other"}):
                invalid = dict(row, **mutation)
                self.assertFalse(nonblocking_probe(invalid))
                self.assertTrue(blocks_service(invalid, "zagent_arcmap"))

    def test_explicit_inspection_not_blanket_whitelist(self):
        row = orphan('zagent_arcmap', 'arcmap_list_layers', canonical=True)
        self.assertFalse(nonblocking_probe(row))
        self.assertTrue(blocks_service(row, 'zagent_arcmap'))

    def test_stale_orphan_threshold(self):
        now = time.time()
        recent = orphan('zagent_files', 'files_exec_command')
        recent.update({'updated_at': now, 'started_at': now, 'created_at': now})
        self.assertFalse(is_stale_orphan(recent, now))
        old = orphan('zagent_files', 'files_exec_command')
        old.update({'updated_at': now - 3601, 'started_at': now - 3601, 'created_at': now - 3601})
        self.assertTrue(is_stale_orphan(old, now))
        boundary = orphan('zagent_files', 'files_exec_command')
        boundary.update({'updated_at': now - 3600, 'started_at': now - 3600, 'created_at': now - 3600})
        self.assertFalse(is_stale_orphan(boundary, now))

    def test_stale_orphan_missing_or_corrupt_timestamp_fails_closed(self):
        for row in (orphan('zagent_files', 'files_exec_command'),
                    dict(orphan('zagent_files', 'files_exec_command'), updated_at='soon'),
                    dict(orphan('zagent_files', 'files_exec_command'),
                         updated_at=None, started_at='x', created_at=None)):
            with self.subTest(row=row):
                self.assertFalse(is_stale_orphan(row, time.time()))

    def test_stale_writer_does_not_block_but_recent_writer_does(self):
        now = time.time()
        old = orphan('zagent_files', 'files_exec_command')
        old.update({'updated_at': now - 7200, 'started_at': now - 7200, 'created_at': now - 7200})
        self.assertFalse(blocks_service(old, 'zagent_files', now=now))
        recent = orphan('zagent_files', 'files_exec_command')
        recent.update({'updated_at': now, 'started_at': now, 'created_at': now})
        self.assertTrue(blocks_service(recent, 'zagent_files', now=now))

    def test_safe_read_orphan_does_not_block(self):
        context = {'context_version': 1, 'public_tool': 'files_read', 'required_scope': 'files:read',
                   'effective_access': 'read', 'installation_id': 'install', 'device_id': 'device'}
        row = {'service_id': 'zagent_files', 'tool_name': 'files_read', 'resource_key': 'installation:install',
               'arguments_json': '{}', 'execution_context_json': json.dumps(context),
               'target_device_id': 'device', 'executed_on': 'device',
               'updated_at': time.time(), 'started_at': time.time(), 'created_at': time.time()}
        self.assertTrue(is_safe_read_orphan(row))
        self.assertFalse(blocks_service(row, 'zagent_files'))
        self.assertFalse(blocks_service(row, 'zagent_arcmap'))


if __name__ == '__main__':
    unittest.main()

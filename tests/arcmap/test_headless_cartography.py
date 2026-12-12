"""Headless cartography fixtures; no ArcPy or live bridge required.

The ArcObjects edit itself is proven live on a real MXD (Lab Dinkes
GEOLOGI, 2026-12-12); these tests pin the pure logic and the wiring so
the tools cannot silently disappear from the catalog again.
"""
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / 'agents/arcmap/engine'


def _load_module():
    spec = importlib.util.spec_from_file_location(
        'headless_cartography',
        ENGINE / 'stage2/headless_cartography.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


hc = _load_module()


class PhantomValuesTest(unittest.TestCase):
    def test_geologi_phantom_classes(self):
        renderer = ['Alluvium', 'Batuan Terobosan', 'Batuan gunungapi',
                    'Formasi Lokodidi', 'Formasi Tinombo',
                    'Lamprofir Tak bernama']
        data = ['Alluvium', 'Lamprofir Tak bernama']
        self.assertEqual(
            hc.phantom_values(renderer, data),
            ['Batuan Terobosan', 'Batuan gunungapi',
             'Formasi Lokodidi', 'Formasi Tinombo'])

    def test_numeric_renderer_strings_match_numeric_data(self):
        self.assertEqual(hc.phantom_values(['1', '2.0', '3'], [1, 2]), ['3'])
        self.assertEqual(hc.phantom_values(['1.5', '2.50'], [1.5, 2.5]), [])

    def test_whitespace_and_empty(self):
        self.assertEqual(hc.phantom_values(['A', ' B '], ['A', 'B']), [])
        self.assertEqual(hc.phantom_values([], ['a']), [])


class FrameGeometryTest(unittest.TestCase):
    def test_overflow_all_sides(self):
        self.assertEqual(
            hc.overflow_sides((0, 0, 100, 100), (10, 10, 90, 90)),
            {'west': 10.0, 'south': 10.0, 'east': 10.0, 'north': 10.0})

    def test_no_overflow_when_inside(self):
        self.assertEqual(
            hc.overflow_sides((10, 10, 90, 90), (0, 0, 100, 100)),
            {'west': 0.0, 'south': 0.0, 'east': 0.0, 'north': 0.0})

    def test_union_extents(self):
        self.assertEqual(
            hc.union_extents([(0, 0, 10, 10), (5, -5, 20, 8), None]),
            (0, -5, 20, 10))
        self.assertIsNone(hc.union_extents([]))


class WiringTest(unittest.TestCase):
    def test_worker_operations_registered(self):
        worker = (ENGINE / 'orchestrator/adapters/file_worker/worker27.py'
                  ).read_text(encoding='utf-8', errors='replace')
        self.assertIn('op=="legend_trim"', worker)
        self.assertIn('op=="frame_qa"', worker)

    def test_tools_in_manifest_and_snapshot(self):
        manifest = (ROOT / 'src/Zagent.Core/Agents/ArcMap'
                    / 'ArcMapAgentManifestFactory.cs').read_text(
                        encoding='utf-8', errors='replace')
        snapshot = (ROOT / 'agents/arcmap/runtime-tools.snapshot.json'
                    ).read_text(encoding='utf-8', errors='replace')
        for name in ('arcmap_headless_legend_trim',
                     'arcmap_headless_frame_qa'):
            self.assertIn(name, manifest)
            self.assertIn(name, snapshot)

    def test_server_registers_module(self):
        server = (ENGINE / 'mcp_server/server.py').read_text(
            encoding='utf-8', errors='replace')
        self.assertIn('headless_cartography', server)


if __name__ == '__main__':
    unittest.main()

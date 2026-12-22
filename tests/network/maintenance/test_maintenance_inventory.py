"""Offline tests for scripts/maintainer.py and maintenance/inventory.json."""
from contextlib import redirect_stdout
import copy
import importlib.util
import io
from unittest.mock import patch
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[3]
CHECKER = ROOT / 'scripts/maintainer.py'
REAL_INVENTORY = ROOT / 'maintenance/inventory.json'
REAL_SOURCES = ROOT / 'system/config/network/maintenance/sources.json'
FIXTURE_REV = 'a' * 40

FIXTURE_INVENTORY = {
    'schema': 1,
    'network_sources': 'system/config/network/maintenance/sources.json',
    'items': [
        {
            'id': 'flake-example',
            'owner': 'lfour',
            'kind': 'nix-flake-pin',
            'upstream': 'example flake input',
            'update_mode': 'update the input and review the lock diff',
            'current': {'summary': 'locked fixture revision'},
            'signature': 'fixture revision',
            'fallback': 'restore the previous lock file',
            'max_patch_delay_days': 14,
            'review_command': 'nix flake metadata example',
            'pins': [],
            'flake': {'input': 'nixpkgs', 'rev': FIXTURE_REV},
        },
        {
            'id': 'extension-example',
            'owner': 'lfour',
            'kind': 'extension-auto-update',
            'upstream': 'example extension',
            'update_mode': 'policy install from the extension store',
            'current': {'summary': 'fixture extension mode'},
            'signature': 'store signature',
            'fallback': 'disable the extension',
            'max_patch_delay_days': 7,
            'review_command': 'inspect the extension pin',
            'pins': [{'file': 'config/example.nix', 'pattern': 'example-version = "1.0";'}],
        },
        {
            'id': 'network-alpha',
            'owner': 'lfour',
            'kind': 'nix-flake-pin',
            'upstream': 'example network component',
            'update_mode': 'review sources.json and update its baseline',
            'current': {'summary': 'version data stays in sources.json'},
            'signature': 'source fingerprint in sources.json',
            'fallback': 'revert the package update',
            'max_patch_delay_days': 7,
            'review_command': 'run upgrades.py check',
            'pins': [],
            'network_ref': 'alpha',
        },
    ],
}

FIXTURE_SOURCES = {
    'schema': 1,
    'sources': {'alpha': {'version': '1.0', 'source': 'sha256-fixture', 'dependencies': None, 'recipe': '0' * 64}},
    'components': {'alpha': {'sources': ['alpha'], 'checks': ['alpha-check'],
                            'entrypoints': ['src/alpha'], 'invariants': ['fixture invariant']}},
}

FIXTURE_LOCK = {
    'nodes': {
        'root': {'inputs': {'nixpkgs': 'nixpkgs'}},
        'nixpkgs': {'locked': {'rev': FIXTURE_REV, 'type': 'github'}},
    },
    'root': 'root',
    'version': 7,
}


class MaintenanceInventoryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.write_repo()

    def write_repo(self):
        (self.root / 'scripts').mkdir(parents=True)
        (self.root / 'maintenance').mkdir()
        (self.root / 'system/config/network/maintenance').mkdir(parents=True)
        shutil.copy2(CHECKER, self.root / 'scripts/maintainer.py')
        self.write_json('maintenance/inventory.json', FIXTURE_INVENTORY)
        self.write_json('system/config/network/maintenance/sources.json', FIXTURE_SOURCES)
        self.write_json('flake.lock', FIXTURE_LOCK)
        self.write_text('config/example.nix', '{ example-version = "1.0"; }\n')

    def write_json(self, relative, data):
        self.write_text(relative, json.dumps(data, indent=2) + '\n')

    def write_text(self, relative, text):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')

    def inventory(self):
        return json.loads((self.root / 'maintenance/inventory.json').read_text())

    def save_inventory(self, inventory):
        self.write_json('maintenance/inventory.json', inventory)

    def run_checker(self, *arguments):
        result = subprocess.run(
            [sys.executable, str(self.root / 'scripts/maintainer.py'), '--json', *arguments],
            capture_output=True, text=True, timeout=30,
        )
        return result, json.loads(result.stdout) if result.stdout.strip() else None

    def assert_error(self, outcome, code):
        self.assertFalse(outcome['ok'])
        self.assertIn(code, [error['code'] for error in outcome['errors']])

    def test_valid_inventory_passes(self):
        result, outcome = self.run_checker()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(outcome['ok'])
        self.assertEqual(outcome['stats']['items'], 3)
        self.assertEqual(outcome['stats']['pins'], 1)
        self.assertEqual(outcome['stats']['network_components'], 1)
        self.assertEqual(outcome['stats']['network_refs'], 1)
        self.assertEqual(outcome['stats']['flake_inputs'], 1)

    def test_stale_pin_fails(self):
        inventory = self.inventory()
        inventory['items'][1]['pins'][0]['pattern'] = 'example-version = "2.0";'
        self.save_inventory(inventory)
        result, outcome = self.run_checker()
        self.assertEqual(result.returncode, 1)
        self.assert_error(outcome, 'pin-stale')
        self.assertIn('extension-example', result.stdout)

    def test_missing_network_ref_fails(self):
        inventory = self.inventory()
        inventory['items'] = [item for item in inventory['items'] if 'network_ref' not in item]
        self.save_inventory(inventory)
        result, outcome = self.run_checker()
        self.assertEqual(result.returncode, 1)
        self.assert_error(outcome, 'network-ref-missing')
        self.assertIn('alpha', result.stdout)

    def test_network_item_cannot_duplicate_version_or_source_data(self):
        inventory = self.inventory()
        item = next(item for item in inventory['items'] if 'network_ref' in item)
        item['current']['version'] = '1.0'
        item['pins'] = [{'file': 'system/config/network/maintenance/sources.json', 'pattern': '"version": "1.0"'}]
        self.save_inventory(inventory)
        result, outcome = self.run_checker()
        self.assertEqual(result.returncode, 1)
        self.assert_error(outcome, 'network-duplicate-version')
        self.assert_error(outcome, 'network-duplicate-pin')

    def test_network_defaults_fill_shared_fields(self):
        inventory = self.inventory()
        item = next(item for item in inventory['items'] if 'network_ref' in item)
        fields = ('owner', 'kind', 'update_mode', 'signature', 'fallback', 'review_command', 'pins')
        inventory['network_defaults'] = {field: item.pop(field) for field in fields}
        self.save_inventory(inventory)

        result, outcome = self.run_checker()
        self.assertEqual(result.returncode, 0, outcome['errors'])
        self.assertEqual(outcome['stats']['network_refs'], 1)

        inventory['items'][1].pop('review_command')
        self.save_inventory(inventory)
        result, outcome = self.run_checker()
        self.assertEqual(result.returncode, 1)
        self.assert_error(outcome, 'required')

    def test_failed_nix_eval_reports_one_blocker_and_preserves_pins(self):
        spec = importlib.util.spec_from_file_location('checker', self.root / 'scripts/maintainer.py')
        checker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(checker)
        inventory = self.inventory()
        inventory['lock_graph_sha256'] = checker.lock_graph_digest(FIXTURE_LOCK)
        self.save_inventory(inventory)
        lock = copy.deepcopy(FIXTURE_LOCK)
        lock['nodes']['nixpkgs']['locked']['rev'] = 'b' * 40
        self.write_json('flake.lock', lock)
        sources = self.root / inventory['network_sources']
        original = sources.read_bytes()

        failure = subprocess.CalledProcessError(1, ['nix', 'eval'])
        with patch.object(checker.subprocess, 'check_output', side_effect=failure):
            for mode in ('--plan-pins', '--sync-pins'):
                with self.subTest(mode=mode), redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(checker.main([mode, '--json']), 1)
                    errors = json.loads(output.getvalue())['errors']
                    self.assertEqual([e['code'] for e in errors], ['pin-update'])
                    self.assertIn('nix eval', errors[0]['message'])
        self.assertEqual(self.inventory(), inventory)
        self.assertEqual(sources.read_bytes(), original)
        _, outcome = self.run_checker('--check')
        self.assertEqual({e['code'] for e in outcome['errors']}, {'flake-graph', 'flake-mismatch'})

    def test_pin_update_previews_then_refreshes_only_changed_records(self):
        spec = importlib.util.spec_from_file_location('checker', CHECKER)
        checker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(checker)
        inventory = self.inventory()
        inventory['lock_graph_sha256'] = checker.lock_graph_digest(FIXTURE_LOCK)
        self.save_inventory(inventory)
        lock = copy.deepcopy(FIXTURE_LOCK)
        new_revision = 'b' * 40
        lock['nodes']['nixpkgs']['locked']['rev'] = new_revision
        self.write_json('flake.lock', lock)
        sources = copy.deepcopy(FIXTURE_SOURCES['sources'])
        sources['alpha']['version'] = '1.1'
        sources['alpha']['source'] = 'sha256-new-fixture'
        sources_path = self.root / inventory['network_sources']

        def plan(review, selected):
            changed = review['sources'] != selected
            return {'changed': ['alpha'] if changed else [], 'checks': ['alpha-check'] if changed else []}

        with patch.object(checker, '__file__', str(self.root / 'scripts/maintainer.py')), \
                patch.object(checker.subprocess, 'check_output', return_value=json.dumps(sources)), \
                patch.object(checker.runpy, 'run_path', return_value={'plan': plan}):
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(checker.main(['--plan-pins', '--json']), 0)
            preview = json.loads(output.getvalue())['pin_update']
            self.assertEqual(preview['flake_inputs'], ['nixpkgs'])
            self.assertEqual(preview['network_checks'], ['alpha-check'])
            diff = preview['diff']
            self.assertIn(f'-        "rev": "{FIXTURE_REV}"', diff)
            self.assertIn(f'+        "rev": "{new_revision}"', diff)
            self.assertIn('-      "source": "sha256-fixture"', diff)
            self.assertIn('+      "source": "sha256-new-fixture"', diff)
            self.assertEqual(self.inventory(), inventory)
            self.assertEqual(json.loads(sources_path.read_text()), FIXTURE_SOURCES)

            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(checker.main([]), 0)
            self.assertIn(diff, output.getvalue())
            self.assertIn('Updated: ', output.getvalue())
            self.assertEqual(self.inventory()['items'][0]['flake']['rev'], new_revision)
            self.assertEqual(self.inventory()['items'][1:], inventory['items'][1:])
            self.assertEqual(self.inventory()['lock_graph_sha256'], checker.lock_graph_digest(lock))
            self.assertEqual(json.loads(sources_path.read_text()), {**FIXTURE_SOURCES, 'sources': sources})

            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(checker.main(['--sync-pins', '--json']), 0)
            repeat = json.loads(output.getvalue())['pin_update']
            self.assertEqual(repeat['files'], [])
            self.assertFalse(repeat['written'])

    def test_nix_release_tracks_overlay_upgrades(self):
        inventory = self.inventory()
        item = copy.deepcopy(inventory['items'][1])
        item.update(id='nix-release-example', kind='appimage-pin', pins=[])
        overlay = 'overlays/example.nix'
        item['nix_release'] = {'file': overlay, 'hash_count': 2}
        inventory['items'].append(item)
        self.save_inventory(inventory)

        first_hash = 'sha256-' + 'A' * 43 + '='
        for version, second_hash in (('1.0', first_hash), ('1.1', 'sha256-' + 'B' * 42 + 'A=')):
            with self.subTest(version=version):
                self.write_text(
                    overlay,
                    f'{{\n  version = "{version}";\n'
                    f'  x86_64-linux = {{\n    hash = "{first_hash}";\n  }};\n'
                    f'  aarch64-linux = {{\n    hash = "{second_hash}";\n  }};\n}}\n',
                )
                result, outcome = self.run_checker()
                self.assertEqual(result.returncode, 0, outcome['errors'])
                self.assertEqual(outcome['nix_releases']['nix-release-example'], {
                    'file': overlay, 'version': version, 'hashes': [first_hash, second_hash],
                })

        self.write_text(overlay, f'{{\n  version = "1.1";\n  hash = "{first_hash}";\n}}\n')
        result, outcome = self.run_checker()
        self.assertEqual(result.returncode, 1)
        self.assert_error(outcome, 'nix-release')

    def test_duplicate_ids_fail(self):
        inventory = self.inventory()
        inventory['items'].append(copy.deepcopy(inventory['items'][1]))
        self.save_inventory(inventory)
        result, outcome = self.run_checker()
        self.assertEqual(result.returncode, 1)
        self.assert_error(outcome, 'duplicate-id')
        self.assertIn('extension-example', result.stdout)

    def test_unknown_schema_fails(self):
        inventory = self.inventory()
        inventory['schema'] = 2
        self.save_inventory(inventory)
        result, outcome = self.run_checker()
        self.assertEqual(result.returncode, 1)
        self.assert_error(outcome, 'schema')
        self.assertIn('unsupported inventory schema', result.stdout)

    def test_real_inventory_passes(self):
        result = subprocess.run(
            [sys.executable, str(CHECKER), '--json'],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        outcome = json.loads(result.stdout)
        self.assertTrue(outcome['ok'])
        inventory = json.loads(REAL_INVENTORY.read_text())
        sources = json.loads(REAL_SOURCES.read_text())
        self.assertEqual(outcome['stats']['items'], len(inventory['items']))
        self.assertEqual(outcome['stats']['network_components'], len(sources['components']))
        self.assertEqual(outcome['stats']['network_refs'], len(sources['components']))

    def test_plugin_snapshot_tracks_noctalia_packages_and_commits(self):
        spec = importlib.util.spec_from_file_location("checker", CHECKER)
        checker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(checker)
        plugin = '.config/noctalia/plugins/example'
        package = {'version': '1.0', 'dependencies': {'helper': '^1'}}
        self.write_json(f'{plugin}/package.json', package)
        (self.root / plugin / '.git').mkdir()
        commit = {'status': 'observed', 'value': FIXTURE_REV}
        with patch.object(checker, 'command', side_effect=lambda args:
                          commit if args[0] == 'git' else {'status': 'unavailable'}):
            observed = checker.observe(self.root)
        self.assertEqual(observed['plugins'], {'noctalia': {'example': {**package, 'commit': commit}}})

    def test_online_observations_use_official_metadata(self):
        spec = importlib.util.spec_from_file_location("checker", CHECKER)
        checker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(checker)
        class Response:
            url = "https://addons.mozilla.org/api/v5/addons/addon/fixture/"
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self, limit):
                return json.dumps({"current_version": {"version": "1.2", "file": {
                    "hash": "sha256:fixture", "permissions": ["tabs"], "is_mozilla_signed": True}}}).encode()
        with patch.object(checker.urllib.request, 'urlopen', return_value=Response()):
            observed = checker.online_observations()
        self.assertEqual(observed['ublock-origin']['permissions'], ['tabs'])
        self.assertEqual(observed['kiss-translator']['version'], '1.2')


if __name__ == '__main__':
    unittest.main(verbosity=2)

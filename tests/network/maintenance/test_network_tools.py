"""Offline contracts for operator preparation and validation artifacts."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


def script(name):
    path = Path(sys.argv[1]) / 'scripts' / (name + '.py')
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ToolsTests(unittest.TestCase):
    def test_component_plan_is_complete_and_does_not_build(self):
        root = Path(sys.argv[1])
        result = subprocess.run([sys.executable, str(root / 'scripts/verify-network.py'),
                                 '--component', 'dns', '--component', 'firewall', '--plan'],
                                capture_output=True, text=True, check=True)
        plan = json.loads(result.stdout)
        self.assertIn('proxy-regressions', plan['checks'])
        self.assertIn('proxy-network-vm', plan['checks'])
        self.assertEqual(plan['checks'], sorted(set(plan['checks'])))

    def test_benchmark_percentiles_and_sample_count(self):
        benchmark = script('network-benchmark')
        result = benchmark.distribution([.001, .002, .003, .004, .005])
        self.assertEqual(result, {'samples':5, 'p50_ms':3, 'p95_ms':5,
                                  'max_ms':5, 'stdev_ms':1.414})

    def test_validation_evaluates_and_checks_store_validity_in_batches(self):
        verify = script('verify-network')
        root = Path(sys.argv[1])
        names = ['proxy-control', 'proxy-regressions']
        metadata = {name: dict(derivation=f'/nix/store/{name}.drv', output_path=f'/nix/store/{name}',
                               outputs=['out'], output_paths=[f'/nix/store/{name}']) for name in names}
        with patch.object(verify, 'evaluate_checks', return_value=(metadata, '')) as evaluate, \
                patch.object(verify, 'capture', return_value='/nix/store/proxy-regressions') as validity:
            result, errors = verify.check_metadata(root, names, ['--offline'], 30)
        evaluate.assert_called_once_with(root, names, ['--offline'], 30)
        validity.assert_called_once_with(['nix-store', '--check-validity', '--print-invalid',
                                         '/nix/store/proxy-control', '/nix/store/proxy-regressions'], root, 30)
        self.assertTrue(result['proxy-control']['output_was_valid_before'])
        self.assertFalse(result['proxy-regressions']['output_was_valid_before'])
        self.assertEqual(errors, {})

    def test_validation_builds_the_evaluated_derivation_and_keeps_per_check_logs(self):
        verify = script('verify-network')
        name = 'proxy-control'
        metadata = dict(derivation='/nix/store/control.drv', output_path='/nix/store/control',
                        outputs=['out'], output_was_valid_before=True)
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory)
            result = subprocess.CompletedProcess([], 0, b'[{"drvPath":"/nix/store/control.drv",'
                                                        b'"outputs":{"out":"/nix/store/control"}}]')
            with patch.object(verify.subprocess, 'run', return_value=result) as run:
                record = verify.build_check(archive, archive, name, metadata, '', ['--offline'], 30, 1)
            self.assertEqual(run.call_args.args[0][-1], '/nix/store/control.drv^out')
            self.assertNotIn('checks.', ' '.join(run.call_args.args[0]))
            self.assertEqual(record['status'], 'passed')
            self.assertEqual(record['build_kind'], 'already-valid')
            self.assertTrue((archive / 'proxy-control.log').is_file())

    def test_validation_limits_light_jobs_under_memory_pressure(self):
        verify = script('verify-network')
        with tempfile.TemporaryDirectory() as directory, patch.object(verify.os, 'sched_getaffinity', return_value={0, 1}):
            meminfo = Path(directory) / 'meminfo'
            meminfo.write_text('MemAvailable: 3145728 kB\n')
            self.assertEqual(verify.light_workers(meminfo), 1)
            meminfo.write_text('MemAvailable: 5242880 kB\n')
            self.assertEqual(verify.light_workers(meminfo), 2)


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0]], verbosity=2)

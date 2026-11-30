"""Only NEW instrumentation tests. No browser, worker, database or network run."""
from pathlib import Path
import ast
import os
import subprocess
import sys
import time
import unittest
from process_resources import ProcessTreeSampler


class MeasurementTests(unittest.TestCase):
    def test_cards_only_bounds_before_live_run(self):
        source = (Path(__file__).parent / 'run_once.py').read_text(encoding='utf-8')
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                options = {k.arg: k.value for k in node.keywords}
                if getattr(node.func, 'attr', '') == 'enqueue':
                    self.assertIs(options['detail_fetch_enabled'].value, False)
                    self.assertEqual(options['max_posts'].value, 250)
                if getattr(node.func, 'id', '') == 'Limits':
                    self.assertEqual(options['max_posts_per_job'].value, 250)
            if isinstance(node, ast.With):
                for item in node.items:
                    self.assertNotIsInstance(item.context_expr, ast.UnaryOp)
        self.assertIn("side_effect=AssertionError('Details OFF')", source)
        self.assertIn('max_attempts = 1', source)

    def test_owned_child_memory_and_cpu_are_measured(self):
        sampler = ProcessTreeSampler()
        try:
            first = sampler.sample()
            self.assertGreater(first['private_bytes_sum_mib'], 0)
            child = subprocess.Popen([sys.executable, '-c',
                'import time; data=bytearray(32*1024*1024); end=time.monotonic()+3; exec("while time.monotonic()<end: pass")'])
            try:
                time.sleep(.3)
                second = sampler.sample()
                time.sleep(.5)
                third = sampler.sample()
                self.assertGreaterEqual(second['live_process_count'], 2)
                self.assertGreater(second['private_bytes_sum_mib'], first['private_bytes_sum_mib'] + 20)
                self.assertGreater(third['cpu_seconds_cumulative'], second['cpu_seconds_cumulative'])
                self.assertGreater(third['cpu_percent_one_core'], 0)
                self.assertFalse(third['memory_read_failed_pids'])
            finally:
                child.wait(timeout=10)
        finally:
            sampler.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)

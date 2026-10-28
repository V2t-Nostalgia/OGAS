import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from headless_validation import Measurements, WatchStageTimings


class StageTimingTests(unittest.TestCase):
    def test_cpu_and_unknown_wait_are_not_conflated(self):
        client = SimpleNamespace(request_diagnostics=[])
        stages = WatchStageTimings(client)
        with patch('headless_validation.time.perf_counter', side_effect=[10, 14]), \
                patch('headless_validation.time.process_time', side_effect=[2, 3]):
            stages.finish('plan', stages.start())
        row = stages.details['plan']
        self.assertEqual((row['wall_seconds'], row['process_cpu_seconds'], row['non_cpu_wall_seconds']), (4, 1, 3))
        self.assertIsNone(row['queue_wait_sum_seconds'])
        self.assertEqual(row['queue_wait_scope'], 'unavailable')

    def test_batch_waits_are_deduplicated_and_have_union_separate_from_sum(self):
        client = SimpleNamespace(request_diagnostics=[dict(lifecycle=dict(known=True,
            request_id='old', enqueued_ns=1, dequeued_ns=9_000_000_000))])
        stages = WatchStageTimings(client)
        mark = stages.start()
        for request, begin, end in [('a', 1, 3), ('b', 2, 4), ('a', 1, 3)]:
            client.request_diagnostics.append(dict(lifecycle=dict(known=True, request_id=request,
                enqueued_ns=begin*10**9, dequeued_ns=end*10**9)))
        stages.finish('validate', mark)
        row = stages.details['validate']
        self.assertEqual(row['lifecycle_request_ids'], ['a', 'b'])
        self.assertEqual(row['queue_wait_sum_seconds'], 4)
        self.assertEqual(row['queue_wait_union_seconds'], 3)

    def test_stage_cpu_is_persisted_even_on_exception(self):
        with tempfile.TemporaryDirectory() as folder:
            measurements = Measurements(Path(folder))
            with self.assertRaises(ValueError), measurements.stage('probe'):
                raise ValueError('fixture')
            self.assertGreaterEqual(measurements.rows[0]['process_cpu_seconds'], 0)
            self.assertIn('ValueError', measurements.rows[0]['error'])


if __name__ == '__main__':
    unittest.main()

import unittest
from probe_timeline import weighted_stats


class ElapsedMetrics(unittest.TestCase):
    def test_quantiles_use_elapsed_duration_instead_of_retained_row_count(self):
        result=weighted_stats([(1.,1),(20.,99)])
        self.assertEqual(result['weight_us'],100)
        self.assertEqual(result['p50'],20.)
        self.assertEqual(result['p95'],20.)

    def test_no_usable_intervals_are_missing_accuracy_not_zero_error(self):
        result=weighted_stats([])
        self.assertEqual(result['weight_us'],0)
        self.assertIsNone(result['p50']);self.assertIsNone(result['p95'])


if __name__=='__main__':unittest.main()

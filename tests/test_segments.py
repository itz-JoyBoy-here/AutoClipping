import unittest
import segments

class SegmentPlanTests(unittest.TestCase):
    def test_short_video_one_segment(self):
        self.assertEqual(segments.plan(3600), [(0.0, 3600.0)])
        self.assertEqual(segments.plan(7200), [(0.0, 7200.0)])
    def test_four_hour_stream_two_segments_with_overlap(self):
        self.assertEqual(segments.plan(4*3600), [(0.0, 7200.0), (6900.0, 14400.0)])
    def test_six_hour_stream(self):
        self.assertEqual(segments.plan(6*3600),
                         [(0.0,7200.0),(6900.0,14400.0),(14100.0,21600.0)])
    def test_partial_last_segment(self):
        parts = segments.plan(5*3600)
        self.assertEqual(parts[-1], (14100.0, 18000.0))
    def test_label(self):
        self.assertEqual(segments.label(2,3,6900,14400), "Segment 2/3 (1:55-4:00)")

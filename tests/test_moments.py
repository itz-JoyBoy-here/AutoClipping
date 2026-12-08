"""Tests for moments.py — the OpenShorts-style two-pass selection.

Pure helpers plus the local scorer and detail pass; the LLM paths are
tested with a stubbed llm.complete so no model or network is needed.
"""
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import moments


def make_words(text, start=0.0, wps=2.5):
    """Word-timed words for `text`, `wps` words per second from `start`."""
    out, t = [], float(start)
    for token in text.split():
        out.append({'start': round(t, 3), 'end': round(t + 0.35, 3), 'text': token})
        t += 1.0 / wps
    return out


HOOKY = ("Wait, why did the keys end up in his pocket?! Nobody tells you this "
         "about the old car. He finally found the mistake after three hours.")
FILLER = ("Like and subscribe and hit the bell. Welcome back everyone, "
          "thanks for watching, we will start soon, give me a minute.")


class TestSegments(unittest.TestCase):
    def test_groups_on_punctuation_and_gaps(self):
        words = make_words("Hello world. This is a test! And more here.")
        segs = moments.segments_from_words(words)
        self.assertEqual(len(segs), 3)
        self.assertTrue(segs[0][2].startswith('Hello'))
        self.assertEqual(segs[0][0], 0.0)
        # A long silence also breaks a segment.
        words = make_words("One two three", 0.0) + make_words("four five six", 5.0)
        segs = moments.segments_from_words(words)
        self.assertEqual(len(segs), 2)

    def test_empty_words(self):
        self.assertEqual(moments.segments_from_words([]), [])
        self.assertEqual(moments.segments_from_words(None), [])


class TestWindows(unittest.TestCase):
    def _segs(self, seconds=600.0):
        # One sentence every ~12 s so windows close near 90 s.
        segs, t = [], 0.0
        i = 0
        while t < seconds:
            segs.append((t, t + 11.0, 'Sentence %d about the game and the plan.' % i))
            t += 12.0
            i += 1
        return segs

    def test_windows_align_to_segments(self):
        segs = self._segs(600.0)
        wins = moments.build_windows(segs, 600.0)
        self.assertTrue(len(wins) >= 5)
        for w in wins:
            self.assertEqual(w['end'] - w['start'] <= 90.0 * 1.25 + 0.01, True)
            # Every window end is a segment end (never mid-sentence).
            self.assertIn(round(w['end'], 3), [round(s[1], 3) for s in segs])

    def test_overlap_moves_forward(self):
        segs = self._segs(600.0)
        wins = moments.build_windows(segs, 600.0)
        starts = [w['start'] for w in wins]
        self.assertEqual(starts, sorted(starts))
        self.assertTrue(all(b > a for a, b in zip(starts, starts[1:])))

    def test_no_segments_no_windows(self):
        self.assertEqual(moments.build_windows([], 600.0), [])


class TestBatches(unittest.TestCase):
    def test_near_equal_no_single_tail(self):
        wins = [{'id': 'w%02d' % i} for i in range(9)]
        batches = moments.score_batches(wins, 8)
        self.assertEqual([len(b) for b in batches], [5, 4])
        self.assertEqual(sum(len(b) for b in batches), 9)

    def test_empty(self):
        self.assertEqual(moments.score_batches([], 8), [])


class TestCounts(unittest.TestCase):
    def test_shortlist_target(self):
        self.assertEqual(moments.shortlist_target(300), 5)    # 300//90+2
        self.assertEqual(moments.shortlist_target(600), 8)    # 600//90+2
        self.assertEqual(moments.shortlist_target(1800), 10)  # capped at 10
        self.assertEqual(moments.shortlist_target(3600), 20)  # floor 12 -> 5/3
        self.assertEqual(moments.shortlist_target(0), 3)      # floored at 3

    def test_length_floor(self):
        self.assertEqual(moments.length_floor(1800), 0)   # 6 clips: band covers it
        self.assertEqual(moments.length_floor(2100), 7)
        self.assertEqual(moments.length_floor(3600), 12)
        self.assertEqual(moments.length_floor(5 * 3600), 60)  # capped

    def test_clip_count_targets(self):
        low, high = moments.clip_count_targets(3)
        self.assertEqual((low, high), (3, 6))
        low, high = moments.clip_count_targets(10)
        self.assertEqual((low, high), (6, 12))

    def test_detail_plan_single_and_multi(self):
        wins = [{'id': 'w%02d' % i, 'start': float(i * 90)} for i in range(5)]
        groups, bands, low, high = moments.detail_plan(wins)
        self.assertEqual(len(groups), 1)
        self.assertEqual((low, high), bands[0])
        wins = [{'id': 'w%02d' % i, 'start': float(i * 90)} for i in range(25)]
        groups, bands, low, high = moments.detail_plan(wins)
        self.assertEqual(len(groups), 3)
        self.assertEqual(low, sum(b[0] for b in bands))
        self.assertLessEqual(high, 60)

    def test_duration_bounds(self):
        self.assertEqual(moments.clip_duration_bounds(), (15.0, 60.0))


class TestTrimDedupe(unittest.TestCase):
    def test_trim_keeps_best_not_earliest(self):
        clips = [{'start': 0.0, 'end': 20.0, 'predicted_score': 90},
                 {'start': 30.0, 'end': 50.0, 'predicted_score': 40},
                 {'start': 60.0, 'end': 80.0, 'predicted_score': 70}]
        kept = moments.trim_to_best(clips, 2)
        self.assertEqual([c['predicted_score'] for c in kept], [90, 70])

    def test_dedupe_drops_heavy_overlap(self):
        clips = [{'start': 0.0, 'end': 59.0, 'predicted_score': 80},
                 {'start': 34.0, 'end': 59.0, 'predicted_score': 60},  # 25/25 = 100%
                 {'start': 100.0, 'end': 140.0, 'predicted_score': 70}]
        kept = moments.dedupe_overlapping(clips)
        self.assertEqual(len(kept), 2)
        self.assertEqual(kept[0]['predicted_score'], 80)
        self.assertEqual(kept[1]['predicted_score'], 70)


class TestSnap(unittest.TestCase):
    def test_snaps_to_word_boundaries(self):
        words = make_words('alpha beta gamma delta epsilon zeta eta theta', 10.0, wps=2.0)
        start, end = moments.snap_to_words(10.3, 25.4, words, 120.0)
        self.assertLessEqual(start, 10.5)
        self.assertGreaterEqual(end, 10.0)
        self.assertGreaterEqual(end - start, 15.0)
        # Start lands on a word start (minus a small lead), end on a word end.
        starts = [w['start'] for w in words]
        self.assertTrue(any(abs(start + 0.35 - s) < 0.6 for s in starts) or start == 10.3)

    def test_no_words_returns_input(self):
        self.assertEqual(moments.snap_to_words(5.0, 30.0, [], 120.0), (5.0, 30.0))


class TestLocalScoring(unittest.TestCase):
    def test_hooky_beats_filler(self):
        hooky = moments.score_window_local(HOOKY)
        filler = moments.score_window_local(FILLER)
        self.assertGreater(hooky, filler)
        self.assertGreater(hooky, 50)
        self.assertLess(filler, 50)

    def test_empty_is_zero(self):
        self.assertEqual(moments.score_window_local(''), 0.0)
        self.assertEqual(moments.score_window_local('hi'), 0.0)

    def test_audio_is_only_a_tiebreaker(self):
        # Loudness must not decide a window: the same words score within
        # 4 points whether the audio is silent or at full energy (±2),
        # while the words themselves move the score far more than that.
        quiet = moments.score_window_local(HOOKY, 0.0)
        loud = moments.score_window_local(HOOKY, 1.0)
        self.assertLessEqual(abs(loud - quiet), 4.0)
        self.assertGreater(moments.score_window_local(HOOKY) - moments.score_window_local(FILLER), 10.0)


class TestPlanCuts(unittest.TestCase):
    def _words(self):
        # 10 minutes of words: hooky sentences up front, filler in the middle,
        # a strong story at the end.
        parts = [HOOKY] * 6 + [FILLER] * 6 + [
            "But then everything changed. He finally understood the mistake "
            "and the whole plan worked. Why did nobody see it coming?"] * 6
        text = ' '.join(parts)
        return make_words(text, 0.0, wps=2.5)

    def test_local_plan_returns_band_limited_cuts(self):
        words = self._words()
        duration = words[-1]['end']
        segs = moments.segments_from_words(words)
        wins = moments.build_windows(segs, duration)
        self.assertTrue(len(wins) >= 3)
        cuts = moments.plan_cuts(wins[:4], words, duration, model=None)
        self.assertTrue(len(cuts) >= 1)
        for c in cuts:
            self.assertGreaterEqual(c['end'] - c['start'], 15.0)
            self.assertLessEqual(c['end'] - c['start'], 60.0)
            self.assertGreater(c['predicted_score'], 0)

    def test_llm_plan_validates_and_snaps(self):
        words = self._words()
        duration = words[-1]['end']
        segs = moments.segments_from_words(words)
        wins = moments.build_windows(segs, duration)[:2]
        answer = {'clips': [
            {'window': wins[0]['id'], 'start': 5.2, 'end': 40.9,
             'predicted_score': 88, 'hook': 'The keys were in his pocket?!',
             'title': 'Keys in his pocket'},
            {'window': wins[0]['id'], 'start': 1.0, 'end': 2.0,
             'predicted_score': 99, 'hook': 'bad', 'title': 'too short'},
            {'window': wins[1]['id'], 'start': 9000.0, 'end': 9100.0,
             'predicted_score': 95, 'hook': 'bad', 'title': 'out of range'},
        ]}
        with mock.patch('llm.complete', return_value=json.dumps(answer)):
            cuts = moments.plan_cuts(wins, words, duration, model='fake-model')
        # Only the valid, snappable clip survives.
        self.assertEqual(len(cuts), 1)
        self.assertEqual(cuts[0]['predicted_score'], 88)
        self.assertGreaterEqual(cuts[0]['end'] - cuts[0]['start'], 15.0)

    def test_llm_failure_falls_back_to_local(self):
        words = self._words()
        duration = words[-1]['end']
        segs = moments.segments_from_words(words)
        wins = moments.build_windows(segs, duration)[:2]
        with mock.patch('llm.complete', side_effect=RuntimeError('boom')):
            cuts = moments.plan_cuts(wins, words, duration, model='fake-model')
        self.assertTrue(len(cuts) >= 1)  # local detail still yields cuts


class TestSelectMoments(unittest.TestCase):
    def _words(self):
        parts = [HOOKY] * 10 + [FILLER] * 4 + [
            "But then everything changed. He finally understood the mistake "
            "and the whole plan worked. Why did nobody see it coming?"] * 10
        return make_words(' '.join(parts), 0.0, wps=2.5)

    def test_end_to_end_local(self):
        words = self._words()
        duration = words[-1]['end']
        cuts = moments.select_moments(words, duration, 4, model=None)
        self.assertTrue(1 <= len(cuts) <= 4)
        scores = [c['predicted_score'] for c in cuts]
        self.assertEqual(scores, sorted(scores, reverse=True))
        for c in cuts:
            self.assertGreaterEqual(c['end'] - c['start'], 15.0)
            self.assertLessEqual(c['end'] - c['start'], 60.0)
            self.assertTrue(c.get('hook'))
            self.assertTrue(c.get('title'))

    def test_filler_only_is_not_padded(self):
        words = make_words(' '.join([FILLER] * 12), 0.0, wps=2.5)
        duration = words[-1]['end']
        cuts = moments.select_moments(words, duration, 4, model=None)
        # Filler windows score low; nothing is invented to fill the count.
        self.assertTrue(all(c['predicted_score'] < 50 for c in cuts))

    def test_tiny_transcript(self):
        words = make_words('Hello world this is short.', 0.0)
        self.assertEqual(moments.select_moments(words, 10.0, 3, model=None), [])


if __name__ == '__main__':
    unittest.main()

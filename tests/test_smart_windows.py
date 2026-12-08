"""Integration test: smart.find() picks up two-pass transcript moments.

highlights.rank is stubbed (no video file needed); the words are synthetic
with a hooky stretch and a filler stretch. The window candidates must
survive judging (no model) and selection, and carry the 'window' feature
so learn.score can use them.
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import smart

HOOKY = ("Wait, why did the keys end up in his pocket?! Nobody tells you this "
         "about the old car. He finally found the mistake after three hours.")
FILLER = ("Like and subscribe and hit the bell. Welcome back everyone, "
          "thanks for watching, we will start soon, give me a minute.")


def make_words(text, start=0.0, wps=2.5):
    out, t = [], float(start)
    for token in text.split():
        out.append({'start': round(t, 3), 'end': round(t + 0.35, 3), 'text': token})
        t += 1.0 / wps
    return out


class TestFindWindows(unittest.TestCase):
    def _words(self):
        parts = [HOOKY] * 12 + [FILLER] * 6 + [
            "But then everything changed. He finally understood the mistake "
            "and the whole plan worked. Why did nobody see it coming?"] * 12
        return make_words(' '.join(parts), 0.0, wps=2.5)

    def test_window_candidates_reach_selection(self):
        words = self._words()
        duration = words[-1]['end']
        # rank must return at least min(pool, count) clips or find()'s
        # shrink-the-window loop never breaks (the real rank returns more
        # candidates as the window shrinks).
        peaks = [{'start': 5.0 + 40.0 * i, 'end': 35.0 + 40.0 * i,
                  'title': 'Loud peak %d' % i, 'score': 40,
                  'reason': 'loud', 'status': 'done', 'features': {}}
                 for i in range(3)]
        with mock.patch('smart.rank', return_value=list(peaks)):
            with mock.patch('smart._model', return_value=None):
                clips, engine = smart.find(
                    'fake.mp4', duration, 3, 30, lambda f, m: None,
                    words=words)
        self.assertTrue(len(clips) >= 1)
        kinds = [c.get('proposal_kind') for c in clips]
        self.assertIn('window', kinds)
        windowed = [c for c in clips if c.get('proposal_kind') == 'window']
        for c in windowed:
            self.assertIn('window', c.get('features') or {})
            self.assertGreater(c['score'], 0)
            self.assertGreaterEqual(c['end'] - c['start'], 15.0)
            self.assertLessEqual(c['end'] - c['start'], 60.0)
        # The best clip should come from the hooky part, not the filler.
        best = clips[0]
        self.assertIn('window', best.get('features') or {})

    def test_no_words_no_window_candidates(self):
        peaks = [{'start': 5.0 + 40.0 * i, 'end': 35.0 + 40.0 * i,
                  'title': 'Loud peak %d' % i, 'score': 40,
                  'reason': 'loud', 'status': 'done', 'features': {}}
                 for i in range(3)]
        with mock.patch('smart.rank', return_value=list(peaks)):
            with mock.patch('smart._model', return_value=None):
                clips, _ = smart.find(
                    'fake.mp4', 120.0, 3, 30, lambda f, m: None, words=None)
        self.assertFalse(any(c.get('proposal_kind') == 'window' for c in clips))

    def test_find_passes_the_cloud_model_to_window_selection(self):
        # With Cloud AI on, find() must hand the model to select_moments so
        # the windows are scored by the LLM's content judgment (and the
        # cuts planned by it), not by the local heuristic. Without a model
        # the local scorer is the fallback (covered by the test above).
        import moments
        words = self._words()
        duration = words[-1]['end']
        peaks = [{'start': 5.0 + 40.0 * i, 'end': 35.0 + 40.0 * i,
                  'title': 'Loud peak %d' % i, 'score': 40,
                  'reason': 'loud', 'status': 'done', 'features': {}}
                 for i in range(3)]
        seen = {}
        real_select = moments.select_moments

        def spy(words_, duration_, count_, model=None, audio=None):
            seen['model'] = model
            return real_select(words_, duration_, count_, model=model, audio=audio)

        with mock.patch('smart.rank', return_value=list(peaks)):
            with mock.patch('smart._model', return_value=None):
                with mock.patch('smart.llm.model_name', return_value='cloud:test-model'):
                    with mock.patch('moments.select_moments', side_effect=spy):
                        clips, engine = smart.find(
                            'fake.mp4', duration, 3, 30, lambda f, m: None,
                            words=words)
        self.assertEqual(seen.get('model'), 'cloud:test-model')
        self.assertIn('LLM windows', engine)
        self.assertTrue(any(c.get('proposal_kind') == 'window' for c in clips))


if __name__ == '__main__':
    unittest.main()
